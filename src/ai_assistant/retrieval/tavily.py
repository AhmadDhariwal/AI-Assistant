"""Tavily Search API adapter (Researcher Free Tier, basic-only, pinned HTTPS, zero SDK)."""

from __future__ import annotations

import json
import ssl
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import monotonic
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ai_assistant.config import is_ci_environment, valid_tavily_api_key
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.admission import AdmittedLiveResearchLease, is_admitted_lease
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import (
    NetworkLimits,
    PinnedIpHttpTransport,
    PublicNetworkPolicy,
    ValidatedTarget,
    is_public_global_ip,
    read_bounded_body,
    validate_url_and_resolve,
)
from ai_assistant.retrieval.search_adapter import (
    SearchFailure,
    SearchProviderCapability,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

TAVILY_SEARCH_ENDPOINT = "https://api.tavily.com/search"
TAVILY_USAGE_ENDPOINT = "https://api.tavily.com/usage"
TAVILY_ALLOWED_ORIGIN = "https://api.tavily.com"
TAVILY_PROVIDER_ID = "tavily"

_RESOLVER_TYPE = Callable[[str, int], Sequence[str]]


class _TavilyKeyUsage(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    usage: int = Field(ge=0)
    limit: int | None = Field(default=None, ge=0)


class _TavilyAccountUsage(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    current_plan: str = Field(min_length=1, max_length=64)
    plan_usage: int = Field(ge=0)
    plan_limit: int = Field(ge=0)
    paygo_usage: int | None = Field(default=0, ge=0)
    paygo_limit: int | None = Field(default=0, ge=0)


class _TavilyUsageWireResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    key: _TavilyKeyUsage
    account: _TavilyAccountUsage


class TavilyAccountStatus(Contract):
    """Verified Tavily Researcher Free Tier account and credit status."""

    verified: bool
    plan: str = Field(min_length=1, max_length=64)
    plan_usage: int = Field(ge=0)
    plan_limit: int = Field(ge=0)
    key_usage: int = Field(ge=0)
    key_limit: int | None = Field(default=None, ge=0)
    remaining_credits: int = Field(ge=0)
    paygo_usage: int = Field(ge=0)
    paygo_limit: int = Field(ge=0)
    free_tier_eligible: bool
    ineligible_reason: str | None = Field(default=None, max_length=256)
    checked_at: datetime


def verify_tavily_free_tier_account(
    api_key: SecretStr | None,
    *,
    required_credits: int = 1,
    resolver: _RESOLVER_TYPE | None = None,
    ssl_context: ssl.SSLContext | None = None,
    transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    timeout_seconds: float = 10.0,
) -> TavilyAccountStatus:
    """Query GET https://api.tavily.com/usage to confirm free Researcher plan and PAYG off."""
    if required_credits < 1:
        raise RetrievalError("RETRIEVAL_QUERY_INVALID")
    if not valid_tavily_api_key(api_key):
        raise RetrievalError("RETRIEVAL_AUTH_FAILED")
    if transport_factory is None and is_ci_environment():
        raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")

    assert api_key is not None
    key_raw = api_key.get_secret_value()
    now = clock().astimezone(UTC)
    deadline = monotonic() + timeout_seconds

    policy = PublicNetworkPolicy(
        allowed_origins=(TAVILY_ALLOWED_ORIGIN,),
        allow_http_public=False,
        limits=NetworkLimits(
            max_redirects=0,
            timeout_seconds=timeout_seconds,
            max_transferred_bytes=65_536,
            max_decompressed_bytes=65_536,
            max_aggregate_bytes=65_536,
            max_requests=1,
            max_retries=0,
        ),
    )
    target = validate_url_and_resolve(TAVILY_USAGE_ENDPOINT, policy, resolver=resolver)
    # Hard check before attaching Tavily bearer credential.
    if target.url != TAVILY_USAGE_ENDPOINT or target.origin != TAVILY_ALLOWED_ORIGIN:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")

    transport = (
        transport_factory(target)
        if transport_factory is not None
        else PinnedIpHttpTransport(target, ssl_context=ssl_context)
    )
    headers = {
        "Authorization": f"Bearer {key_raw}",
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "User-Agent": "AI-Assistant-ReadOnly/0.1",
    }
    try:
        remaining_timeout = max(0.05, deadline - monotonic())
        with httpx.Client(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(remaining_timeout),
        ) as client:
            with client.stream("GET", target.url, headers=headers) as response:
                status = response.status_code
                if status in {301, 302, 303, 307, 308}:
                    raise RetrievalError("RETRIEVAL_REDIRECT_DENIED")
                if status in {401, 403}:
                    raise RetrievalError("RETRIEVAL_AUTH_FAILED")
                if status in {429, 434}:
                    raise RetrievalError("RETRIEVAL_QUOTA_OR_RATE_LIMITED")
                if status != 200:
                    raise RetrievalError("RETRIEVAL_PROVIDER_ERROR")
                raw_bytes, _, _ = read_bounded_body(
                    response,
                    limits=policy.limits,
                    aggregate_bytes_used=0,
                    cancel=None,
                    deadline=deadline,
                )
    except RetrievalError:
        raise
    except httpx.TimeoutException:
        raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED") from None
    except httpx.HTTPError:
        raise RetrievalError("RETRIEVAL_NETWORK_ERROR") from None

    try:
        decoded = raw_bytes.decode("utf-8")
        data = json.loads(
            decoded,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NaN forbidden")),
        )
        wire = _TavilyUsageWireResponse.model_validate(data)
    except (UnicodeDecodeError, ValueError, ValidationError):
        raise RetrievalError("RETRIEVAL_PROVIDER_ERROR") from None

    paygo_usage = wire.account.paygo_usage or 0
    paygo_limit = wire.account.paygo_limit or 0
    plan_remaining = max(0, wire.account.plan_limit - wire.account.plan_usage)
    key_remaining = (
        max(0, wire.key.limit - wire.key.usage) if wire.key.limit is not None else plan_remaining
    )
    remaining_credits = min(plan_remaining, key_remaining)
    plan_lower = wire.account.current_plan.strip().lower()

    ineligible_reason: str | None = None
    if plan_lower not in {"researcher", "free"}:
        ineligible_reason = f"Plan '{wire.account.current_plan}' is not the free Researcher plan."
    elif paygo_limit != 0 or paygo_usage != 0:
        ineligible_reason = "Pay-as-you-go billing is enabled or non-zero on this Tavily account."
    elif remaining_credits < required_credits:
        ineligible_reason = "Insufficient remaining Tavily free-tier credits."

    return TavilyAccountStatus(
        verified=True,
        plan=wire.account.current_plan,
        plan_usage=wire.account.plan_usage,
        plan_limit=wire.account.plan_limit,
        key_usage=wire.key.usage,
        key_limit=wire.key.limit,
        remaining_credits=remaining_credits,
        paygo_usage=paygo_usage,
        paygo_limit=paygo_limit,
        free_tier_eligible=ineligible_reason is None,
        ineligible_reason=ineligible_reason,
        checked_at=now,
    )


class _TavilyWireResult(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    title: str = Field(min_length=1, max_length=512)
    url: str = Field(min_length=1, max_length=2048)
    content: str = Field(default="", max_length=8192)
    score: float | None = None


class _TavilyWireUsage(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    credits: int = Field(strict=True, ge=0)


class _TavilyWireResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    results: tuple[_TavilyWireResult, ...] = ()
    request_id: str | None = Field(default=None, max_length=128)
    usage: _TavilyWireUsage | None = None


def _is_safe_public_https_url(url: str) -> bool:
    if not url or not url.isascii() or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal", ".home.arpa", ".lan"))
    ):
        return False
    if parsed.port not in {None, 443}:
        return False
    try:
        import ipaddress

        addr = ipaddress.ip_address(host)
    except ValueError:
        return True
    return is_public_global_ip(str(addr))


class TavilySearchAdapter:
    """Basic-only Tavily Search REST adapter reusing locked httpx and PinnedIpHttpTransport.

    Disables auto_parameters, advanced depth escalation, answers, raw content, and images.
    Sends Authorization: Bearer only to exact https://api.tavily.com/search.
    """

    def __init__(
        self,
        api_key: SecretStr | None,
        *,
        live_lease: AdmittedLiveResearchLease | None = None,
        resolver: _RESOLVER_TYPE | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        limits: NetworkLimits | None = None,
        configured_secrets: tuple[str, ...] = (),
    ) -> None:
        self._api_key = api_key
        self._live_lease = live_lease
        self._resolver = resolver
        self._ssl_context = ssl_context
        self._transport_factory = transport_factory
        self._clock = clock
        self._limits = limits or NetworkLimits(
            max_redirects=0,
            timeout_seconds=10.0,
            max_transferred_bytes=262_144,
            max_decompressed_bytes=262_144,
            max_aggregate_bytes=262_144,
            max_requests=1,
            max_retries=0,
        )
        self._secrets = configured_secrets

    def capability(self) -> SearchProviderCapability:
        has_key = valid_tavily_api_key(self._api_key)
        if self._transport_factory is not None:
            mode: str = "mock_fixture"
            available = has_key
            enabled = has_key
        elif has_key and is_admitted_lease(self._live_lease) and not is_ci_environment():
            mode = "live_public"
            available = True
            enabled = True
        else:
            mode = "disabled"
            available = False
            enabled = False
        return SearchProviderCapability(
            provider_id=TAVILY_PROVIDER_ID,
            mode=mode,  # type: ignore[arg-type]
            available=available,
            enabled=enabled,
            requires_consent=True,
            max_results=5,
            max_timeout_seconds=10.0,
            description=(
                "Tavily Search API (Researcher Free Tier, basic depth only, "
                "zero auto-parameters/answers/raw content)."
            ),
        )

    def _build_payload(self, request: SearchRequest) -> dict[str, object]:
        payload: dict[str, object] = {
            "query": request.query.text,
            "search_depth": "basic",
            "topic": "general",
            "max_results": min(request.limits.max_results, 5),
            "auto_parameters": False,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_image_descriptions": False,
        }
        if request.query.allowed_domains:
            payload["include_domains"] = list(request.query.allowed_domains)
        return payload

    def search(
        self,
        request: SearchRequest,
        *,
        cancel: Event | None = None,
        configured_secrets: tuple[str, ...] = (),
    ) -> SearchResponse:
        now = self._clock().astimezone(UTC)
        if request.provider_id != TAVILY_PROVIDER_ID:
            raise RetrievalError("RETRIEVAL_QUERY_INVALID")
        if now >= request.expires_at:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if not request.explicit_intent or not request.egress_approved:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")

        key_raw = self._api_key.get_secret_value() if self._api_key is not None else ""
        all_secrets = tuple(
            dict.fromkeys((*self._secrets, *configured_secrets, *((key_raw,) if key_raw else ())))
        )
        try:
            reject_secret(request.query.text, all_secrets, code="RETRIEVAL_CONTENT_DENIED")
            reject_secret(request.owner, all_secrets, code="RETRIEVAL_CONTENT_DENIED")
        except GatewayError:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None

        query_sha = sha256(request.query.text.encode()).hexdigest()
        if cancel is not None and cancel.is_set():
            return SearchResponse(
                status="cancelled",
                provider_id=TAVILY_PROVIDER_ID,
                query_sha256=query_sha,
                failure=SearchFailure(
                    code="RETRIEVAL_CANCELLED",
                    message="Tavily search was cancelled before dispatch.",
                ),
                retrieved_at=now,
            )

        if not valid_tavily_api_key(self._api_key):
            raise RetrievalError("RETRIEVAL_AUTH_FAILED")

        deadline = monotonic() + min(request.limits.timeout_seconds, self._limits.timeout_seconds)

        # Live admission strictly requires a sealed lease outside CI.
        if self._transport_factory is None:
            if is_ci_environment():
                raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")
            if self._live_lease is None:
                raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")
        if self._live_lease is not None:
            if not is_admitted_lease(self._live_lease):
                raise RetrievalError("RETRIEVAL_AUTH_INVALID")
            remaining_lease = self._live_lease.claim_search(
                request.query,
                max_results=request.limits.max_results,
                provider_id=TAVILY_PROVIDER_ID,
                now=now,
            )
            deadline = min(deadline, monotonic() + remaining_lease)

        policy = PublicNetworkPolicy(
            allowed_origins=(TAVILY_ALLOWED_ORIGIN,),
            allow_http_public=False,
            limits=NetworkLimits(
                max_redirects=0,
                timeout_seconds=self._limits.timeout_seconds,
                max_transferred_bytes=self._limits.max_transferred_bytes,
                max_decompressed_bytes=self._limits.max_decompressed_bytes,
                max_aggregate_bytes=self._limits.max_aggregate_bytes,
                max_requests=1,
                max_retries=0,
            ),
        )
        target = validate_url_and_resolve(TAVILY_SEARCH_ENDPOINT, policy, resolver=self._resolver)
        # Hard check before attaching Tavily bearer credential.
        if target.url != TAVILY_SEARCH_ENDPOINT or target.origin != TAVILY_ALLOWED_ORIGIN:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if cancel is not None and cancel.is_set():
            return SearchResponse(
                status="cancelled",
                provider_id=TAVILY_PROVIDER_ID,
                query_sha256=query_sha,
                failure=SearchFailure(
                    code="RETRIEVAL_CANCELLED",
                    message="Tavily search was cancelled before dispatch.",
                ),
                retrieved_at=now,
            )

        headers = {
            "Authorization": f"Bearer {key_raw}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
            "User-Agent": "AI-Assistant-ReadOnly/0.1",
        }
        body_payload = json.dumps(
            self._build_payload(request), ensure_ascii=True, separators=(",", ":")
        ).encode("utf-8")
        if cancel is not None and cancel.is_set():
            return SearchResponse(
                status="cancelled",
                provider_id=TAVILY_PROVIDER_ID,
                query_sha256=query_sha,
                failure=SearchFailure(
                    code="RETRIEVAL_CANCELLED",
                    message="Tavily search was cancelled before dispatch.",
                ),
                retrieved_at=now,
            )
        remaining_timeout = max(0.05, deadline - monotonic())
        transport = (
            self._transport_factory(target)
            if self._transport_factory is not None
            else PinnedIpHttpTransport(target, ssl_context=self._ssl_context, cancel=cancel)
        )

        send_started = False
        credit_recorded = False
        try:
            with httpx.Client(
                transport=transport,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(remaining_timeout),
            ) as client:
                if cancel is not None and cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                send_started = True
                if self._live_lease is not None:
                    self._live_lease.mark_search_dispatched()
                with client.stream(
                    "POST", target.url, headers=headers, content=body_payload
                ) as response:
                    status = response.status_code
                    if status in {301, 302, 303, 307, 308}:
                        if self._live_lease is not None:
                            self._live_lease.record_search_uncertain(1)
                            credit_recorded = True
                        raise RetrievalError("RETRIEVAL_REDIRECT_DENIED")
                    if status in {401, 403}:
                        if self._live_lease is not None:
                            self._live_lease.record_search_not_used()
                        credit_recorded = True
                        raise RetrievalError("RETRIEVAL_AUTH_FAILED")
                    if status in {429, 434}:
                        if self._live_lease is not None:
                            self._live_lease.record_search_not_used()
                        credit_recorded = True
                        raise RetrievalError("RETRIEVAL_QUOTA_OR_RATE_LIMITED")
                    if status in {400, 422}:
                        if self._live_lease is not None:
                            self._live_lease.record_search_not_used()
                        credit_recorded = True
                        raise RetrievalError("RETRIEVAL_QUERY_INVALID")
                    if status >= 500 or status != 200:
                        if self._live_lease is not None:
                            self._live_lease.record_search_uncertain(1)
                            credit_recorded = True
                        raise RetrievalError("RETRIEVAL_PROVIDER_ERROR")

                    raw_bytes, _, _ = read_bounded_body(
                        response,
                        limits=policy.limits,
                        aggregate_bytes_used=0,
                        cancel=cancel,
                        deadline=deadline,
                    )
        except RetrievalError:
            if send_started and not credit_recorded and self._live_lease is not None:
                self._live_lease.record_search_uncertain(1)
                credit_recorded = True
            raise
        except httpx.TimeoutException:
            if send_started and not credit_recorded and self._live_lease is not None:
                self._live_lease.record_search_uncertain(1)
                credit_recorded = True
            if cancel is not None and cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED") from None
            raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED") from None
        except (httpx.HTTPError, OSError):
            if send_started and not credit_recorded and self._live_lease is not None:
                self._live_lease.record_search_uncertain(1)
                credit_recorded = True
            if cancel is not None and cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED") from None
            raise RetrievalError("RETRIEVAL_NETWORK_ERROR") from None

        try:
            decoded = raw_bytes.decode("utf-8")
            data = json.loads(
                decoded,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NaN forbidden")),
            )
            wire = _TavilyWireResponse.model_validate(data)
        except (UnicodeDecodeError, ValueError, ValidationError):
            if self._live_lease is not None:
                self._live_lease.record_search_uncertain(1)
            raise RetrievalError("RETRIEVAL_PROVIDER_ERROR") from None

        credits_used = wire.usage.credits if wire.usage is not None else 1
        if self._live_lease is not None:
            self._live_lease.record_search_settled(credits_used)
        if credits_used > 1:
            raise RetrievalError("RETRIEVAL_CREDIT_ESCALATION")

        results: list[SearchResult] = []
        for item in wire.results:
            if len(results) >= request.limits.max_results:
                break
            if not _is_safe_public_https_url(item.url):
                continue
            snippet = (item.content.strip() or item.title.strip())[
                : request.limits.max_snippet_chars
            ]
            title = item.title.strip()[:256]
            if not title or not snippet:
                continue
            if contains_credential(title) or contains_credential(snippet):
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
            try:
                reject_secret(title, all_secrets, code="RETRIEVAL_CONTENT_DENIED")
                reject_secret(snippet, all_secrets, code="RETRIEVAL_CONTENT_DENIED")
            except GatewayError:
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
            digest = sha256(f"{title}\n{snippet}".encode()).hexdigest()
            results.append(
                SearchResult(
                    rank=len(results) + 1,
                    title=title,
                    url=item.url,
                    snippet=snippet,
                    provider_id=TAVILY_PROVIDER_ID,
                    retrieved_at=now,
                    content_sha256=digest,
                )
            )

        return SearchResponse(
            status="ok" if results else "empty",
            provider_id=TAVILY_PROVIDER_ID,
            query_sha256=query_sha,
            results=tuple(results),
            retrieved_at=now,
        )
