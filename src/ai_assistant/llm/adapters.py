"""Locked Pydantic AI adapters with a mock-only HTTP boundary in P1-05."""

import asyncio
from _thread import RLock
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from inspect import isawaitable
from json import dumps, loads
from re import fullmatch
from typing import Any

import httpx
from pydantic import JsonValue, TypeAdapter, ValidationError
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

from ai_assistant.llm.contracts import (
    Destination,
    GatewayError,
    Meter,
    ModelReply,
    ModelRequest,
    Shape,
    ToolProposal,
)
from ai_assistant.llm.privacy import contains_credential

type Disclosed = tuple[str | None, tuple[str, ...], str | None]
type Delta = Callable[[str], Awaitable[None]]
type MockHandler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]
type BeforeSend = Callable[[int], None]

FIXTURE_TEXT = "Offline fixture reply. Your message was saved. Live generation is disabled."
_JSON = TypeAdapter(dict[str, JsonValue])


@dataclass
class WireEvidence:
    started: bool = False
    request_id: str | None = field(default=None, repr=False)
    billing_month: str | None = None
    pre_send_transient: bool = False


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
    return Meter(
        input_tokens=value.input_tokens,
        output_tokens=value.output_tokens,
        cached_input_tokens=value.cache_read_tokens,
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


@asynccontextmanager
async def _model(destination: Destination, client: httpx.AsyncClient) -> AsyncIterator[Model[Any]]:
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
                api_key="fixture-only",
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
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.ollama import OllamaProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    openai = AsyncOpenAI(
        api_key="fixture-only",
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
    else:
        yield OpenAIChatModel(destination.model, provider=OpenAIProvider(openai_client=openai))


def _endpoint_matches(request: httpx.Request, destination: Destination) -> bool:
    path = "/chat/completions"
    paths = [httpx.URL(destination.endpoint + path)]
    if destination.provider == "gemini":
        prefix = destination.endpoint + "/models/" + destination.model
        paths = [
            httpx.URL(prefix + ":generateContent"),
            httpx.URL(prefix + ":streamGenerateContent?alt=sse"),
        ]
    return request.method == "POST" and request.url in paths


def _wire_limit(destination: Destination, body: str, output_tokens: int) -> None:
    data = _JSON.validate_python(loads(body), strict=True)
    if destination.provider == "gemini":
        config = data.get("generationConfig")
        limit = config.get("maxOutputTokens") if isinstance(config, dict) else None
        forbidden = {"cachedContent", "fileData", "groundingConfig"}
    else:
        limit = data.get("max_completion_tokens", data.get("max_tokens"))
        if data.get("model") != destination.model or (
            destination.provider == "openai" and data.get("service_tier") != "default"
        ):
            raise GatewayError("PROFILE_MISMATCH")
        forbidden = {"web_search_options", "modalities", "audio", "background"}
    if type(limit) is not int or limit != output_tokens or forbidden.intersection(data):
        raise GatewayError("UNBOUNDED_REQUEST")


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
) -> ModelResponse:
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
    if handler is None or before_send is None or evidence is None or gate is None:
        raise GatewayError("REAL_TRANSPORT_DISABLED")

    async def send(outbound: httpx.Request) -> httpx.Response:
        if evidence.started or not _endpoint_matches(outbound, destination):
            raise GatewayError("DESTINATION_DENIED")
        body = await outbound.aread()
        payload = body.decode("utf-8")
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
        request_id = response.headers.get("x-request-id") or response.headers.get(
            "x-goog-request-id"
        )
        if (
            request_id
            and fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_id)
            and not contains_credential(request_id)
        ):
            evidence.request_id = request_id
        evidence.billing_month = response.headers.get("x-fixture-billing-month")
        evidence.pre_send_transient = (
            response.status_code in {429, 503}
            and response.headers.get("x-fixture-no-send") == "proven"
        )
        if 300 <= response.status_code < 400:
            raise GatewayError("REDIRECT_DENIED")
        return response

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(send), trust_env=False, follow_redirects=False
    ) as client:
        settings: ModelSettings = ModelSettings(max_tokens=output_tokens)
        if destination.provider == "openai":
            from pydantic_ai.models.openai import OpenAIChatModelSettings

            settings = OpenAIChatModelSettings(
                max_tokens=output_tokens, openai_service_tier="default"
            )
        async with _model(destination, client) as model:
            return await _response(model, messages, parameters, settings, delta)


async def _await_fixture(reply: Awaitable[httpx.Response]) -> httpx.Response:
    return await reply


async def _response(
    model: Model[Any],
    messages: list[ModelMessage],
    parameters: ModelRequestParameters,
    settings: ModelSettings,
    delta: Delta | None,
) -> ModelResponse:
    if delta is None:
        return await model.request(messages, settings, parameters)
    # Buffer non-fixture text until the full response can be checked for credential
    # patterns spanning chunks. Structured/tool parts and reasoning are never streamed.
    fragments: list[str] = []
    size = 0
    async with model.request_stream(messages, settings, parameters) as stream:
        async for event in stream:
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
                else:
                    fragments.append(piece)
        response = stream.get()
    if fragments and not contains_credential("".join(fragments)):
        for fragment in fragments:
            await delta(fragment)
    return response
