"""Provider-neutral public search contracts, mock adapter, and P3-02 retrieval source bridge."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import monotonic
from typing import Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, model_validator

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.privacy import (
    contains_credential,
    contains_personal_data,
    contains_sensitive_data,
)
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.contracts import (
    RetrievalError,
    RetrievalQuery,
    SourceIdentity,
    SourceKind,
    TrustLabel,
)
from ai_assistant.retrieval.search import score_chunk, tokenize_query
from ai_assistant.retrieval.sources import LoadedDocument
from ai_assistant.retrieval.trust import classify_retrieved_text


class SearchLimits(Contract):
    """Strict bounds for public search requests and results."""

    max_results: int = Field(default=5, ge=1, le=10)
    timeout_seconds: float = Field(default=3.0, gt=0, le=10.0)
    max_snippet_chars: int = Field(default=400, ge=32, le=1000)


class SearchQuery(Contract):
    """Minimized search query rejecting embedded credentials, personal data, and sensitive data."""

    text: str = Field(min_length=1, max_length=256, repr=False)
    allowed_domains: tuple[str, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def validate_query_hygiene(self) -> Self:
        if not self.text.strip() or any(ord(ch) < 32 and ch != "\t" for ch in self.text):
            raise ValueError("Invalid search query text.")
        if (
            contains_credential(self.text)
            or contains_sensitive_data(self.text)
            or contains_personal_data(self.text)
        ):
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
        normalized_domains: list[str] = []
        for domain in self.allowed_domains:
            lowered = domain.strip().lower().rstrip(".")
            if (
                not lowered
                or not lowered.isascii()
                or "/" in lowered
                or any(ch.isspace() for ch in lowered)
            ):
                raise ValueError("Invalid domain filter.")
            if lowered == "localhost" or lowered.endswith(".local"):
                raise ValueError("Local domains are forbidden in public search.")
            if lowered not in normalized_domains:
                normalized_domains.append(lowered)
        object.__setattr__(self, "allowed_domains", tuple(normalized_domains))
        return self


class SearchRequest(Contract):
    """Owner-authorized bounded public search request."""

    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    provider_id: str = Field(min_length=1, max_length=64)
    query: SearchQuery
    explicit_intent: bool
    egress_approved: bool
    expires_at: datetime
    limits: SearchLimits = Field(default_factory=SearchLimits)

    @model_validator(mode="after")
    def require_tz_aware(self) -> Self:
        if self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware.")
        return self


class SearchResult(Contract):
    """Untrusted public search hit; ranking and snippets are never verified factual evidence."""

    rank: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=256)
    url: str = Field(min_length=1, max_length=2048)
    snippet: str = Field(min_length=1, max_length=1000, repr=False)
    provider_id: str = Field(min_length=1, max_length=64)
    retrieved_at: datetime
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    verified_fact: Literal[False] = False

    @model_validator(mode="after")
    def verify_digest_and_url(self) -> Self:
        if self.retrieved_at.utcoffset() is None:
            raise ValueError("retrieved_at must be timezone-aware.")
        parsed = urlsplit(self.url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}
            or parsed.hostname.lower().endswith(".local")
        ):
            raise ValueError("Search result URL must be a credential-free public HTTPS URL.")
        expected = sha256(f"{self.title}\n{self.snippet}".encode()).hexdigest()
        if expected != self.content_sha256:
            raise ValueError("Search result digest does not match title and snippet.")
        return self


class SearchProviderCapability(Contract):
    """Advertised capability and availability metadata for a search provider."""

    provider_id: str = Field(min_length=1, max_length=64)
    mode: Literal["disabled", "mock_fixture", "live_public"]
    available: bool
    enabled: bool
    requires_consent: bool = True
    max_results: int = Field(ge=1, le=10)
    max_timeout_seconds: float = Field(gt=0, le=10.0)
    description: str = Field(max_length=256)


class SearchFailure(Contract):
    """Structured sanitized search failure."""

    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=256)
    retryable: bool = False


class SearchResponse(Contract):
    """Structured outcome returned by any SearchAdapter."""

    status: Literal["ok", "empty", "failed", "cancelled"]
    provider_id: str = Field(min_length=1, max_length=64)
    query_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    results: tuple[SearchResult, ...] = ()
    failure: SearchFailure | None = None
    retrieved_at: datetime


class SearchAdapter(Protocol):
    def capability(self) -> SearchProviderCapability: ...

    def search(
        self,
        request: SearchRequest,
        *,
        cancel: Event | None = None,
        configured_secrets: tuple[str, ...] = (),
    ) -> SearchResponse: ...


class MockSearchFixtureEntry(Contract):
    """Immutable synthetic public search index entry for offline testing."""

    title: str = Field(min_length=1, max_length=256)
    url: str = Field(min_length=1, max_length=2048)
    snippet: str = Field(min_length=1, max_length=1000, repr=False)

    @model_validator(mode="after")
    def check_url(self) -> Self:
        parsed = urlsplit(self.url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Mock search fixtures must use public HTTPS URLs.")
        return self


def _validate_search_request(
    request: SearchRequest,
    *,
    now: datetime,
    configured_secrets: tuple[str, ...],
) -> None:
    if now.utcoffset() is None or request.expires_at.utcoffset() is None:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if not request.explicit_intent or not request.egress_approved:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if now >= request.expires_at:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    try:
        reject_secret(request.query.text, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
        reject_secret(request.owner, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
    except GatewayError:
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None


def _domain_allowed(url: str, allowed_domains: tuple[str, ...]) -> bool:
    if not allowed_domains:
        return True
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains)


class DisabledPublicSearchAdapter:
    """Fail-closed placeholder enforcing that real public search stays disabled in P3-03A."""

    def __init__(self, provider_id: str = "public-search-disabled") -> None:
        self._provider_id = provider_id

    def capability(self) -> SearchProviderCapability:
        return SearchProviderCapability(
            provider_id=self._provider_id,
            mode="disabled",
            available=False,
            enabled=False,
            requires_consent=True,
            max_results=5,
            max_timeout_seconds=5.0,
            description="Public web search is disabled pending P3-03B owner authorization.",
        )

    def search(
        self,
        request: SearchRequest,
        *,
        cancel: Event | None = None,
        configured_secrets: tuple[str, ...] = (),
    ) -> SearchResponse:
        raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")


class MockSearchAdapter:
    """Deterministic in-memory offline search adapter with provenance and strict admission."""

    def __init__(
        self,
        entries: Sequence[MockSearchFixtureEntry],
        *,
        provider_id: str = "mock-search",
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._entries = tuple(entries)
        self._provider_id = provider_id
        self._clock = clock

    def capability(self) -> SearchProviderCapability:
        return SearchProviderCapability(
            provider_id=self._provider_id,
            mode="mock_fixture",
            available=True,
            enabled=True,
            requires_consent=True,
            max_results=10,
            max_timeout_seconds=10.0,
            description="Deterministic offline mock search over synthetic public fixtures.",
        )

    def search(
        self,
        request: SearchRequest,
        *,
        cancel: Event | None = None,
        configured_secrets: tuple[str, ...] = (),
    ) -> SearchResponse:
        now = self._clock().astimezone(UTC)
        _validate_search_request(request, now=now, configured_secrets=configured_secrets)
        query_sha = sha256(request.query.text.encode("utf-8")).hexdigest()
        deadline = monotonic() + request.limits.timeout_seconds

        if cancel is not None and cancel.is_set():
            return SearchResponse(
                status="cancelled",
                provider_id=self._provider_id,
                query_sha256=query_sha,
                failure=SearchFailure(
                    code="RETRIEVAL_CANCELLED",
                    message="Search was cancelled before execution.",
                ),
                retrieved_at=now,
            )

        terms = tokenize_query(request.query.text)
        normalized_phrase = " ".join(terms)
        scored: list[tuple[int, MockSearchFixtureEntry]] = []

        for entry in self._entries:
            if cancel is not None and cancel.is_set():
                return SearchResponse(
                    status="cancelled",
                    provider_id=self._provider_id,
                    query_sha256=query_sha,
                    failure=SearchFailure(
                        code="RETRIEVAL_CANCELLED",
                        message="Search was cancelled during fixture evaluation.",
                    ),
                    retrieved_at=now,
                )
            if monotonic() >= deadline:
                return SearchResponse(
                    status="failed",
                    provider_id=self._provider_id,
                    query_sha256=query_sha,
                    failure=SearchFailure(
                        code="RETRIEVAL_DEADLINE_EXCEEDED",
                        message="Search deadline exceeded.",
                    ),
                    retrieved_at=now,
                )
            if not _domain_allowed(entry.url, request.query.allowed_domains):
                continue
            blob = f"{entry.title}\n{entry.snippet}"
            score, _ = score_chunk(blob, terms, normalized_phrase)
            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda item: (-item[0], item[1].url, item[1].title))
        selected = scored[: request.limits.max_results]
        results: list[SearchResult] = []
        for rank, (_, entry) in enumerate(selected, start=1):
            snippet = entry.snippet[: request.limits.max_snippet_chars]
            if contains_credential(snippet):
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
            try:
                reject_secret(snippet, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
                reject_secret(entry.title, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
            except GatewayError:
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
            digest = sha256(f"{entry.title}\n{snippet}".encode()).hexdigest()
            results.append(
                SearchResult(
                    rank=rank,
                    title=entry.title,
                    url=entry.url,
                    snippet=snippet,
                    provider_id=self._provider_id,
                    retrieved_at=now,
                    content_sha256=digest,
                )
            )

        return SearchResponse(
            status="ok" if results else "empty",
            provider_id=self._provider_id,
            query_sha256=query_sha,
            results=tuple(results),
            retrieved_at=now,
        )


class SearchRetrievalSource:
    """Bridge SearchResponse items into P3-02 RetrievalSource with data-only trust labels."""

    def __init__(self, response: SearchResponse) -> None:
        self._response = response

    @property
    def kind(self) -> SourceKind:
        return "external_search"

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None,
        deadline: float,
        configured_secrets: tuple[str, ...],
    ) -> tuple[tuple[LoadedDocument, ...], int, int]:
        if cancel is not None and cancel.is_set():
            raise RetrievalError("RETRIEVAL_CANCELLED")
        if monotonic() >= deadline:
            raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
        if self._response.status != "ok":
            return (), 0, 0
        docs: list[LoadedDocument] = []
        skipped = 0
        denied = 0
        for result in self._response.results:
            if cancel is not None and cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED")
            if monotonic() >= deadline:
                raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
            if len(docs) >= query.limits.max_files:
                raise RetrievalError("RETRIEVAL_FILE_LIMIT")
            text = f"{result.title}\n{result.snippet}"
            raw = text.encode("utf-8")
            if len(raw) > query.limits.max_file_bytes:
                skipped += 1
                continue
            try:
                classes = classify_retrieved_text(
                    text, kind="external_search", configured_secrets=configured_secrets
                )
            except RetrievalError:
                denied += 1
                continue
            digest = sha256(raw).hexdigest()
            source = SourceIdentity(
                source_id=f"search:{result.provider_id}:{result.rank}",
                kind="external_search",
                origin=f"search/{result.provider_id}",
                trust=TrustLabel.EXTERNAL_PUBLIC_SEARCH,
                content_sha256=digest,
                source_url=result.url,
                retrieved_at=result.retrieved_at,
            )
            docs.append(LoadedDocument(source=source, text=text, classes=classes))
        return tuple(docs), skipped, denied
