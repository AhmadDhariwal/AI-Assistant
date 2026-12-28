"""Locked Pydantic AI adapters with guarded mock and opt-in live HTTP boundaries."""

import asyncio
from _thread import RLock
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import import_module
from inspect import isawaitable
from json import dumps, loads
from re import IGNORECASE, fullmatch
from re import compile as re_compile
from threading import Lock
from typing import Any, Literal, get_args

import httpx
from pydantic import BaseModel, JsonValue, SecretStr, TypeAdapter, ValidationError
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    SystemPromptPart,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.messages import (
    ModelRequest as FrameworkRequest,
)
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition

from ai_assistant.config import is_ci_environment, valid_live_api_key
from ai_assistant.llm.contracts import (
    Destination,
    GatewayError,
    Meter,
    ModelReply,
    ModelRequest,
    Shape,
    ToolProposal,
)
from ai_assistant.llm.local_isolation import (
    APPROVED_OLLAMA_HOST,
    GuardedLocalTransport,
    LocalIsolationBoundary,
    validate_local_endpoint,
    validate_local_model_tag,
)
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.secrets import reject_secret, secret_values

type Disclosed = tuple[str | None, tuple[str, ...], str | None]
type Delta = Callable[[str], Awaitable[None]]
type MockHandler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]
type BeforeSend = Callable[[int], None]

FIXTURE_TEXT = "Offline fixture reply. Your message was saved. Live generation is disabled."
_JSON = TypeAdapter(dict[str, JsonValue])
_REQUEST_ID_PATTERN = r"[A-Za-z0-9_.:-]{1,128}"
_RESPONSES_PREFIXES = (
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6.2-sol",
    "gpt-6.2-astra",
    "gpt-6-astra",
)
_REASONING_NONE_PREFIXES = ("gpt-6-luna", "gpt-6-sol", "gpt-6.1-terra", "gpt-5.6")
# Never two ``\s*`` around an optional quote: a long run of spaces would then take quadratic time.
_STREAM_SUSPICIOUS_TAIL = re_compile(
    r"(?:"
    r"-{1,5}[A-Za-z ]{0,40}|"
    r"(?<![\w.-])\.(?:e(?:n(?:v)?)?)?|"
    r"\b(?:bearer(?:\s++\S*+)?|"
    r"sk-[a-z0-9_-]*+|"
    r"AIza[a-z0-9_-]*+|"
    r"tvly-[a-z0-9_-]*+|"
    r"(?:[a-z0-9_]*(?:api[_-]?key|password|token|secret)|authorization|cookie)"
    r"\s*+(?:[\"']\s*+)?(?:[:=]\s*+\S*+)?)"
    r")$",
    IGNORECASE,
)


def _safe_stream_flush_index(text: str, secret: str) -> int:
    """Return the furthest index in text safe to emit without splitting a credential or secret."""
    limit = len(text)
    last_ws = max(text.rfind(" "), text.rfind("\n"), text.rfind("\t"), text.rfind("\r"))
    limit = min(limit, last_ws + 1 if last_ws >= 0 else 0)
    if limit > 0:
        match = _STREAM_SUSPICIOUS_TAIL.search(text)
        if match is not None:
            limit = min(limit, match.start())
    if secret:
        max_overlap = min(len(text), len(secret))
        for length in range(max_overlap, 0, -1):
            if secret.startswith(text[-length:]):
                limit = min(limit, len(text) - length)
                break
    return max(0, limit)


@dataclass
class WireEvidence:
    started: bool = False
    request_id: str | None = field(default=None, repr=False)
    billing_month: str | None = None
    pre_send_transient: bool = False
    http_status: int | None = None


def _definition(shape: Shape) -> ToolDefinition:
    if not fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", shape.name):
        raise GatewayError("INVALID_SCHEMA")
    schema = shape.schema.model_json_schema()
    if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
        raise GatewayError("INVALID_SCHEMA")
    return ToolDefinition(name=shape.name, parameters_json_schema=schema)


def _framework_input(
    request: ModelRequest, disclosed: Disclosed
) -> tuple[list[ModelMessage], ModelRequestParameters]:
    instructions, history, result = disclosed
    messages: list[ModelMessage] = []
    if instructions is not None:
        messages.append(FrameworkRequest(parts=[SystemPromptPart(instructions)]))
    for message, text in zip(request.messages, history, strict=True):
        if message.role == "user":
            messages.append(FrameworkRequest(parts=[UserPromptPart(text)]))
        else:
            messages.append(ModelResponse(parts=[TextPart(text)]))

    tools = [_definition(shape) for shape in request.tools]
    outputs = [_definition(request.output)] if request.output else []
    names = [item.name for item in (*tools, *outputs)]
    if len(tools) > 10 or len(set(names)) != len(names):
        raise GatewayError("INVALID_SCHEMA")
    if request.continuation is not None:
        proposal = request.continuation.proposal
        _validated(request.tools, proposal.name, proposal.arguments)
        if result is None:
            raise GatewayError("INVALID_CONTINUATION")
        messages.extend(
            [
                ModelResponse(
                    parts=[ToolCallPart(proposal.name, proposal.arguments, proposal.call_id)]
                ),
                FrameworkRequest(parts=[ToolReturnPart(proposal.name, result, proposal.call_id)]),
            ]
        )
    return messages, ModelRequestParameters(
        function_tools=tools,
        output_tools=outputs,
        output_mode="tool" if outputs else "text",
        allow_text_output=not outputs,
    )


def _validated(shapes: tuple[Shape, ...], name: str, arguments: object) -> dict[str, JsonValue]:
    shape = next((entry for entry in shapes if entry.name == name), None)
    if shape is None:
        raise GatewayError("UNKNOWN_PROPOSAL")
    try:
        # Revalidate against the application-owned schema and return only its fields.
        values = _JSON.validate_python(arguments, strict=True)
        document = shape.schema.model_validate(values, strict=True)
        result = _JSON.validate_python(document.model_dump(mode="json"), strict=True)
        if contains_credential(dumps(result, ensure_ascii=False, allow_nan=False)):
            raise GatewayError("RESPONSE_REDACTED")
        return result
    except (ValueError, ValidationError, TypeError):
        raise GatewayError("INVALID_PROPOSAL") from None


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values: dict[str, object] = {}
    for name, value in pairs:
        if name in values:
            raise ValueError("Duplicate JSON field.")
        values[name] = value
    return values


def usage(response: ModelResponse) -> Meter:
    value = response.usage
    cached = value.cache_read_tokens
    if response.provider_name == "deepseek" and "prompt_cache_hit_tokens" in value.details:
        cached = value.details["prompt_cache_hit_tokens"]
        missed = value.details.get("prompt_cache_miss_tokens", value.input_tokens - cached)
        if (
            type(cached) is not int
            or type(missed) is not int
            or cached < 0
            or missed < 0
            or cached + missed != value.input_tokens
        ):
            raise GatewayError("BILLING_UNCERTAIN")
    return Meter(
        input_tokens=value.input_tokens,
        output_tokens=value.output_tokens,
        cached_input_tokens=cached,
        cache_write_tokens=value.cache_write_tokens,
        reasoning_output_tokens=max(
            value.output_reasoning_tokens, value.details.get("thoughts_tokens", 0)
        ),
    )


def normalize(request: ModelRequest, response: ModelResponse, meter: Meter) -> ModelReply:
    text = "".join(part.content for part in response.parts if isinstance(part, TextPart))
    if len(text) > 65536 or contains_credential(text):
        raise GatewayError("RESPONSE_REDACTED")
    proposals: list[ToolProposal] = []
    seen: set[str] = set()
    structured = None
    for part in response.parts:
        if not isinstance(part, ToolCallPart):
            continue
        if part.tool_call_id in seen or len(seen) >= 10 or contains_credential(part.tool_call_id):
            raise GatewayError("INVALID_PROPOSAL")
        seen.add(part.tool_call_id)
        try:
            args = (
                loads(part.args, object_pairs_hook=_unique_pairs)
                if isinstance(part.args, str)
                else part.args or {}
            )
        except (ValueError, TypeError, AssertionError):
            raise GatewayError("INVALID_PROPOSAL") from None
        if request.output and part.tool_name == request.output.name:
            if structured is not None:
                raise GatewayError("INVALID_OUTPUT")
            structured = _validated((request.output,), part.tool_name, args)
        else:
            proposals.append(
                ToolProposal(
                    name=part.tool_name,
                    arguments=_validated(request.tools, part.tool_name, args),
                    call_id=part.tool_call_id,
                )
            )
    if response.finish_reason in {"length", "content_filter", "error"}:
        raise GatewayError("INCOMPLETE_RESPONSE")
    if request.output and structured is None:
        raise GatewayError("INVALID_OUTPUT")
    return ModelReply(text=text, structured=structured, proposals=tuple(proposals), usage=meter)


def _mock_function(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    return ModelResponse(parts=[TextPart(FIXTURE_TEXT)])


async def _mock_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    yield "Offline fixture reply. "
    yield "Your message was saved. Live generation is disabled."


def _uses_openai_responses(destination: Destination) -> bool:
    return destination.provider == "openai" and destination.model.startswith(_RESPONSES_PREFIXES)


def _extract_request_id(response: httpx.Response, *, secret: str | None = None) -> str | None:
    request_id = response.headers.get("x-request-id") or response.headers.get("x-goog-request-id")
    if (
        isinstance(request_id, str)
        and fullmatch(_REQUEST_ID_PATTERN, request_id)
        and not contains_credential(request_id)
        and (secret is None or secret not in request_id)
    ):
        return request_id
    return None


# Everything that ``_model`` and the provider libraries themselves load only on first use.
_GOOGLE = (
    "genai_prices.data",
    "genai_prices.data_units",
    "google.auth.aio.credentials",
    "google.genai.models",
    "google.genai.types",
    "pydantic_ai.models.google",
    "pydantic_ai.providers.google",
)
_OPENAI = (
    "genai_prices.data",
    "genai_prices.data_units",
    "jiter",
    "openai.lib._chat_completion_resources",
    "openai.lib._response_resources",
    "openai.lib.streaming.chat",
    "openai.lib.streaming.responses",
    "openai.resources.chat.chat",
    "openai.resources.chat.completions.completions",
    "openai.resources.responses.responses",
    "openai.types.responses",
    "pydantic_ai.models.openai",
    "pydantic_ai.providers.deepseek",
    "pydantic_ai.providers.ollama",
    "pydantic_ai.providers.openai",
)
_LIBRARIES = {"google": _GOOGLE, "openai": _OPENAI, "openai_responses": _OPENAI}
_loading = Lock()
_loaded: set[str] = set()


def _library(destination: Destination) -> str:
    if destination.provider == "gemini":
        return "google"
    return "openai_responses" if _uses_openai_responses(destination) else "openai"


def _replies(library: str) -> tuple[type[BaseModel], ...]:
    if library == "google":
        from google.genai.types import GenerateContentResponse

        return (GenerateContentResponse,)
    if library == "openai":
        from openai.types.chat import ChatCompletionChunk

        return (ChatCompletionChunk,)
    from openai.types.responses import ResponseStreamEvent

    return get_args(get_args(ResponseStreamEvent)[0])


def load_provider_modules(only: str | None = None) -> None:
    """Load every provider library now, or ``only`` one. The first message would stop the event
    loop for longer than remote access allows between two heartbeats.

    Never load them anywhere else for the first time. Two threads that do it at the same moment
    leave a library half loaded, and every later message fails until Studio starts again.
    """
    with _loading:
        for library in _LIBRARIES if only is None else (only,):
            if library in _loaded:
                continue
            for name in _LIBRARIES[library]:
                import_module(name)
            # The libraries build the checks for a reply only when the first one arrives. For the
            # Responses interface of OpenAI that alone takes one to two seconds.
            for reply in _replies(library):
                reply.model_rebuild()
            _loaded.add(library)


@asynccontextmanager
async def _model(
    destination: Destination,
    client: httpx.AsyncClient,
    *,
    api_key: str = "fixture-only",
) -> AsyncIterator[Model[Any]]:
    if destination.provider == "gemini":
        from google.genai import Client
        from google.genai.types import HttpOptions, HttpRetryOptions
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        def deny_sync(request: httpx.Request) -> httpx.Response:
            raise GatewayError("SYNC_TRANSPORT_DISABLED")

        with httpx.Client(
            transport=httpx.MockTransport(deny_sync), trust_env=False, follow_redirects=False
        ) as sync_client:
            google = Client(
                vertexai=False,
                api_key=api_key,
                http_options=HttpOptions(
                    base_url="https://generativelanguage.googleapis.com",
                    api_version="v1beta",
                    httpx_client=sync_client,
                    httpx_async_client=client,
                    retry_options=HttpRetryOptions(attempts=1),
                ),
            )
            async with google.aio:
                yield GoogleModel(destination.model, provider=GoogleProvider(client=google))
        return

    from openai import AsyncOpenAI
    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
    from pydantic_ai.providers.ollama import OllamaProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    openai = AsyncOpenAI(
        api_key=api_key,
        admin_api_key="",
        organization="",
        project="",
        webhook_secret="",
        base_url=destination.endpoint,
        max_retries=0,
        # This locked SDK accepts legacy httpx clients at runtime.
        http_client=client,  # type: ignore[arg-type]
    )
    if destination.provider == "ollama":
        yield OpenAIChatModel(destination.model, provider=OllamaProvider(openai_client=openai))
    elif destination.provider == "deepseek":
        from pydantic_ai.providers.deepseek import DeepSeekProvider

        yield OpenAIChatModel(destination.model, provider=DeepSeekProvider(openai_client=openai))
    elif _uses_openai_responses(destination):
        yield OpenAIResponsesModel(destination.model, provider=OpenAIProvider(openai_client=openai))
    else:
        yield OpenAIChatModel(destination.model, provider=OpenAIProvider(openai_client=openai))


def _endpoint_matches(request: httpx.Request, destination: Destination) -> bool:
    if _uses_openai_responses(destination):
        paths = [httpx.URL(destination.endpoint + "/responses")]
    elif destination.provider == "gemini":
        prefix = destination.endpoint + "/models/" + destination.model
        paths = [
            httpx.URL(prefix + ":generateContent"),
            httpx.URL(prefix + ":streamGenerateContent?alt=sse"),
        ]
    else:
        paths = [httpx.URL(destination.endpoint + "/chat/completions")]
    return request.method == "POST" and request.url in paths


def _wire_limit(destination: Destination, body: str, output_tokens: int) -> None:
    data = _JSON.validate_python(loads(body), strict=True)
    if destination.provider == "gemini":
        config = data.get("generationConfig")
        limit = config.get("maxOutputTokens") if isinstance(config, dict) else None
        forbidden = {"cachedContent", "fileData", "groundingConfig"}
        if "tools" in data:
            tools = data.get("tools")
            if not isinstance(tools, list) or not all(
                isinstance(item, dict) and set(item.keys()) <= {"functionDeclarations"}
                for item in tools
            ):
                raise GatewayError("UNBOUNDED_REQUEST")
    else:
        limit = (
            data.get("max_output_tokens")
            if _uses_openai_responses(destination)
            else data.get("max_completion_tokens", data.get("max_tokens"))
        )
        if data.get("model") != destination.model or (
            destination.provider == "openai"
            and (data.get("service_tier") != "default" or data.get("store") is not False)
        ):
            raise GatewayError("PROFILE_MISMATCH")
        if (
            destination.provider in {"openai", "deepseek"}
            and not _uses_openai_responses(destination)
            and data.get("stream") is True
            and data.get("stream_options") != {"include_usage": True}
        ):
            raise GatewayError("UNBOUNDED_REQUEST")
        forbidden = {
            "web_search_options",
            "modalities",
            "audio",
            "background",
            "previous_response_id",
            "conversation",
        }
        if destination.provider == "deepseek" and (
            data.get("thinking") != {"type": "disabled"}
            or data.get("max_tokens") != output_tokens
            or "max_completion_tokens" in data
        ):
            raise GatewayError("PROFILE_MISMATCH")
        if "tools" in data:
            tools = data.get("tools")
            if not isinstance(tools, list) or not all(
                isinstance(item, dict) and item.get("type") == "function" for item in tools
            ):
                raise GatewayError("UNBOUNDED_REQUEST")
    if type(limit) is not int or limit != output_tokens or forbidden.intersection(data):
        raise GatewayError("UNBOUNDED_REQUEST")


def _model_settings(destination: Destination, output_tokens: int) -> ModelSettings:
    if destination.provider == "deepseek":
        return ModelSettings(
            max_tokens=output_tokens,
            max_retries=0,
            extra_body={"thinking": {"type": "disabled"}},
        )
    if destination.provider == "ollama":
        from ai_assistant.llm.runtime_admission import LOCAL_TEMPERATURE, LOCAL_TOP_P

        return ModelSettings(
            max_tokens=output_tokens,
            temperature=LOCAL_TEMPERATURE,
            top_p=LOCAL_TOP_P,
            max_retries=0,
        )
    if destination.provider == "openai":
        if _uses_openai_responses(destination):
            from pydantic_ai.models.openai import OpenAIResponsesModelSettings

            effort: Literal["none", "low"] = (
                "none" if destination.model.startswith(_REASONING_NONE_PREFIXES) else "low"
            )
            return OpenAIResponsesModelSettings(
                max_tokens=output_tokens,
                max_retries=0,
                openai_service_tier="default",
                openai_store=False,
                openai_reasoning_effort=effort,
            )
        from pydantic_ai.models.openai import OpenAIChatModelSettings

        if destination.model.startswith(_REASONING_NONE_PREFIXES):
            return OpenAIChatModelSettings(
                max_tokens=output_tokens,
                max_retries=0,
                openai_service_tier="default",
                openai_store=False,
                openai_reasoning_effort="none",
            )
        return OpenAIChatModelSettings(
            max_tokens=output_tokens,
            max_retries=0,
            openai_service_tier="default",
            openai_store=False,
        )
    return ModelSettings(max_tokens=output_tokens)


class _GuardedLiveTransport(httpx.AsyncBaseTransport):
    """Single-send HTTPS transport that enforces endpoint, egress, and bounds before dispatch."""

    def __init__(
        self,
        *,
        destination: Destination,
        output_tokens: int,
        secret: str,
        before_send: BeforeSend,
        evidence: WireEvidence,
        gate: RLock,
        inner: httpx.AsyncBaseTransport,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self._destination = destination
        self._output_tokens = output_tokens
        self._secret = secret
        self._before_send = before_send
        self._evidence = evidence
        self._gate = gate
        self._inner = inner
        self._secrets = secrets

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._evidence.started or not _endpoint_matches(request, self._destination):
            raise GatewayError("DESTINATION_DENIED")
        body = await request.aread()
        payload = body.decode("utf-8")
        reject_secret(payload + str(request.url), self._secrets)
        for name, value in request.headers.multi_items():
            if name.lower() == "authorization" and value == "Bearer " + self._secret:
                continue
            if (
                self._destination.provider == "gemini"
                and name.lower() == "x-goog-api-key"
                and value == self._secret
            ):
                continue
            reject_secret(value, self._secrets)
        if (
            contains_credential(payload)
            or self._secret in payload
            or self._secret in str(request.url)
        ):
            raise GatewayError("EGRESS_DENIED")
        _wire_limit(self._destination, payload, self._output_tokens)
        verified_request = httpx.Request(
            method=request.method,
            url=request.url,
            headers=request.headers,
            content=body,
            extensions=request.extensions,
        )
        with self._gate:
            self._before_send(len(body))
            self._evidence.started = True
        response = await self._inner.handle_async_request(verified_request)
        self._evidence.http_status = response.status_code
        self._evidence.request_id = _extract_request_id(response, secret=self._secret)
        if self._evidence.request_id and any(
            value in self._evidence.request_id for value in self._secrets
        ):
            self._evidence.request_id = None
        self._evidence.billing_month = None
        self._evidence.pre_send_transient = False
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise GatewayError("REDIRECT_DENIED")
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


class _GuardedLocalExchangeTransport(httpx.AsyncBaseTransport):
    """Single-send loopback transport enforcing local endpoint, header, egress, and bounds."""

    def __init__(
        self,
        *,
        destination: Destination,
        output_tokens: int,
        before_send: BeforeSend,
        evidence: WireEvidence,
        gate: RLock,
        inner: httpx.AsyncBaseTransport,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self._destination = destination
        self._output_tokens = output_tokens
        self._before_send = before_send
        self._evidence = evidence
        self._gate = gate
        self._inner = inner
        self._secrets = secrets

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._evidence.started or not _endpoint_matches(request, self._destination):
            raise GatewayError("LOCAL_ENDPOINT_DENIED")
        body = await request.aread()
        payload = body.decode("utf-8")
        reject_secret(payload + str(request.url) + str(request.headers), self._secrets)
        if contains_credential(payload):
            raise GatewayError("EGRESS_DENIED")
        _wire_limit(self._destination, payload, self._output_tokens)
        verified_request = httpx.Request(
            method=request.method,
            url=request.url,
            headers=request.headers,
            content=body,
            extensions=request.extensions,
        )
        with self._gate:
            self._before_send(len(body))
            self._evidence.started = True
        response = await self._inner.handle_async_request(verified_request)
        self._evidence.http_status = response.status_code
        self._evidence.request_id = _extract_request_id(response)
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise GatewayError("REDIRECT_DENIED")
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


async def exchange(
    destination: Destination,
    request: ModelRequest,
    disclosed: Disclosed,
    output_tokens: int,
    *,
    handler: MockHandler | None = None,
    before_send: BeforeSend | None = None,
    evidence: WireEvidence | None = None,
    delta: Delta | None = None,
    gate: RLock | None = None,
    credential: SecretStr | None = None,
    live: bool = False,
    local_live: bool = False,
    local_policy: LocalIsolationBoundary | None = None,
    stream_live: bool = False,
    timeout_seconds: float = 30.0,
    inner_transport: httpx.AsyncBaseTransport | None = None,
    protected_credentials: tuple[SecretStr, ...] = (),
) -> ModelResponse:
    secrets = secret_values(protected_credentials)
    reject_secret("\n".join((disclosed[0] or "", *disclosed[1], disclosed[2] or "")), secrets)
    messages, parameters = _framework_input(request, disclosed)
    if destination.provider == "mock":

        async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            assert gate is not None and before_send is not None
            with gate:
                before_send(0)
                return _mock_function(messages, info)

        async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            assert gate is not None and before_send is not None
            with gate:
                before_send(0)
            async for fragment in _mock_stream(messages, info):
                yield fragment

        fixture_model = FunctionModel(respond, stream_function=stream)
        return await _response(
            fixture_model, messages, parameters, ModelSettings(max_tokens=output_tokens), delta
        )
    if before_send is None or evidence is None or gate is None:
        raise GatewayError("REAL_TRANSPORT_DISABLED")
    if live:
        if (
            local_live
            or handler is not None
            or destination.provider not in {"openai", "gemini", "deepseek"}
        ):
            raise GatewayError("REAL_TRANSPORT_DISABLED")
        if is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if not valid_live_api_key(credential):
            raise GatewayError("CREDENTIAL_UNAVAILABLE")
        assert credential is not None
        secret = credential.get_secret_value()
        real_transport = (
            inner_transport
            if inner_transport is not None
            else httpx.AsyncHTTPTransport(verify=True, trust_env=False, proxy=None, retries=0)
        )
        transport: httpx.AsyncBaseTransport = _GuardedLiveTransport(
            destination=destination,
            output_tokens=output_tokens,
            secret=secret,
            before_send=before_send,
            evidence=evidence,
            gate=gate,
            inner=real_transport,
            secrets=secrets,
        )
        api_key = secret
        bounded_timeout = max(1.0, min(timeout_seconds, 120.0))
        client_timeout = httpx.Timeout(bounded_timeout, connect=min(10.0, bounded_timeout))
    elif local_live:
        if handler is not None or destination.provider != "ollama":
            raise GatewayError("REAL_TRANSPORT_DISABLED")
        if credential is not None:
            raise GatewayError("LOCAL_ENV_VIOLATION")
        if is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        validate_local_endpoint(destination.endpoint)
        validate_local_model_tag(destination.model)
        base_local = (
            inner_transport
            if inner_transport is not None
            else httpx.AsyncHTTPTransport(verify=False, trust_env=False, proxy=None, retries=0)
        )
        guarded_local = GuardedLocalTransport(policy=local_policy, inner=base_local)
        transport = _GuardedLocalExchangeTransport(
            destination=destination,
            output_tokens=output_tokens,
            before_send=before_send,
            evidence=evidence,
            gate=gate,
            inner=guarded_local,
            secrets=secrets,
        )
        secret = ""
        api_key = "fixture-only"
        bounded_timeout = max(1.0, min(timeout_seconds, 180.0))
        client_timeout = httpx.Timeout(bounded_timeout, connect=min(10.0, bounded_timeout))
    else:
        if handler is None:
            raise GatewayError("REAL_TRANSPORT_DISABLED")
        if destination.provider == "ollama":
            validate_local_endpoint(destination.endpoint)
            validate_local_model_tag(destination.model)
            if credential is not None:
                raise GatewayError("LOCAL_ENV_VIOLATION")
        secret = ""
        api_key = "fixture-only"
        client_timeout = httpx.Timeout(5.0)

        async def send(outbound: httpx.Request) -> httpx.Response:
            if evidence.started or not _endpoint_matches(outbound, destination):
                raise GatewayError("DESTINATION_DENIED")
            if destination.provider == "ollama":
                validate_local_endpoint(str(outbound.url), allow_chat_path=True)
                if outbound.headers.get("host") != APPROVED_OLLAMA_HOST:
                    raise GatewayError("LOCAL_ENDPOINT_DENIED")
                for hdr in (
                    "proxy-authorization",
                    "proxy-connection",
                    "forwarded",
                    "x-forwarded-for",
                    "x-forwarded-host",
                ):
                    if hdr in outbound.headers:
                        raise GatewayError("LOCAL_PROXY_DENIED")
            body = await outbound.aread()
            payload = body.decode("utf-8")
            reject_secret(payload + str(outbound.url) + str(outbound.headers), secrets)
            if contains_credential(payload):
                raise GatewayError("EGRESS_DENIED")
            _wire_limit(destination, payload, output_tokens)
            with gate:
                before_send(len(body))
                evidence.started = True
                # The in-process fixture is invoked at the admitted boundary. Async
                # fixtures start eagerly here and complete outside the gate.
                fixture_reply = handler(outbound)
                pending = (
                    asyncio.Task(
                        _await_fixture(fixture_reply),
                        loop=asyncio.get_running_loop(),
                        eager_start=True,
                    )
                    if isawaitable(fixture_reply)
                    else None
                )
            response = await pending if pending is not None else fixture_reply
            assert isinstance(response, httpx.Response)
            evidence.http_status = response.status_code
            evidence.request_id = _extract_request_id(response)
            if evidence.request_id and any(value in evidence.request_id for value in secrets):
                evidence.request_id = None
            evidence.billing_month = response.headers.get("x-fixture-billing-month")
            evidence.pre_send_transient = (
                response.status_code in {429, 503}
                and response.headers.get("x-fixture-no-send") == "proven"
            )
            if 300 <= response.status_code < 400:
                raise GatewayError("REDIRECT_DENIED")
            return response

        transport = httpx.MockTransport(send)

    if (library := _library(destination)) not in _loaded:
        await asyncio.to_thread(load_provider_modules, library)
    async with httpx.AsyncClient(
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        max_redirects=0,
        proxy=None,
        timeout=client_timeout,
    ) as client:
        settings = _model_settings(destination, output_tokens)
        async with _model(destination, client, api_key=api_key) as model:
            model_response = await _response(
                model,
                messages,
                parameters,
                settings,
                delta,
                stream_live=stream_live and (live or local_live),
                secret=secret if live else "",
                protected=secrets,
            )
    if (
        live
        and evidence.request_id is None
        and isinstance(model_response.provider_response_id, str)
        and fullmatch(_REQUEST_ID_PATTERN, model_response.provider_response_id)
        and not contains_credential(model_response.provider_response_id)
        and secret not in model_response.provider_response_id
        and not any(value in model_response.provider_response_id for value in secrets)
    ):
        evidence.request_id = model_response.provider_response_id
    return model_response


async def _await_fixture(reply: Awaitable[httpx.Response]) -> httpx.Response:
    return await reply


async def _response(
    model: Model[Any],
    messages: list[ModelMessage],
    parameters: ModelRequestParameters,
    settings: ModelSettings,
    delta: Delta | None,
    *,
    stream_live: bool = False,
    secret: str = "",
    protected: tuple[str, ...] = (),
) -> ModelResponse:
    protected = tuple(dict.fromkeys((*protected, *((secret,) if secret else ()))))
    if delta is None:
        return await model.request(messages, settings, parameters)
    # Buffer non-fixture text unless live streaming is explicitly enabled with rolling
    # cross-chunk credential/secret holdback. Tool parts and reasoning are never streamed.
    fragments: list[str] = []
    accumulated = ""
    emitted = 0
    size = 0
    async with model.request_stream(messages, settings, parameters) as stream:
        async for event in stream:
            if (
                stream_live
                and isinstance(event, PartStartEvent)
                and isinstance(event.part, ToolCallPart)
                and not parameters.function_tools
                and not parameters.output_tools
            ):
                raise GatewayError("UNKNOWN_PROPOSAL")
            piece = ""
            if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                piece = event.part.content
            if isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                piece = event.delta.content_delta
            if piece:
                size += len(piece)
                if size > 65536:
                    raise GatewayError("RESPONSE_TOO_LARGE")
                if isinstance(model, FunctionModel):
                    await delta(piece)
                elif stream_live:
                    accumulated += piece
                    reject_secret(accumulated, protected, "RESPONSE_REDACTED")
                    if contains_credential(accumulated) or (secret and secret in accumulated):
                        raise GatewayError("RESPONSE_REDACTED")
                    safe_end = _safe_stream_flush_index(accumulated, secret)
                    for value in protected:
                        safe_end = min(safe_end, _safe_stream_flush_index(accumulated, value))
                    if safe_end > emitted:
                        chunk = accumulated[emitted:safe_end]
                        emitted = safe_end
                        await delta(chunk)
                else:
                    fragments.append(piece)
        response = stream.get()
    if stream_live:
        reject_secret(accumulated, protected, "RESPONSE_REDACTED")
        if contains_credential(accumulated) or (secret and secret in accumulated):
            raise GatewayError("RESPONSE_REDACTED")
        if emitted < len(accumulated):
            await delta(accumulated[emitted:])
    elif fragments and not contains_credential("".join(fragments)):
        reject_secret("".join(fragments), protected, "RESPONSE_REDACTED")
        for fragment in fragments:
            await delta(fragment)
    return response
