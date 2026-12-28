"""Eight-step bounded public research orchestrator integrating search, HTTPS fetch, and RAG."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Event
from typing import TYPE_CHECKING, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import Field, model_validator

from ai_assistant.config import LocalProfile, Settings
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.llm.adapters import Delta
from ai_assistant.llm.contracts import Contract, Destination, GatewayError, Grant
from ai_assistant.llm.local_isolation import LocalIsolationBoundary
from ai_assistant.llm.pricing import Pricing
from ai_assistant.llm.profiles import ReviewedDirectProfile
from ai_assistant.llm.routing import Candidate
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.admission import (
    AdmittedLiveResearchLease,
    BoundSearchQuery,
    LiveResearchAuthorization,
    LiveResearchCreditSummary,
    consume_live_research_authorization,
)
from ai_assistant.retrieval.browser_adapter import (
    BrowserNavigationRequest,
    BrowserRetrievalSource,
    HttpReadOnlyBrowserAdapter,
    PageMetadata,
    PageSnapshot,
)
from ai_assistant.retrieval.contracts import (
    RetrievalAnswer,
    RetrievalError,
    RetrievalLimits,
    RetrievalQuery,
    RetrievedExcerpt,
    SourceCitation,
)
from ai_assistant.retrieval.network import NetworkLimits, PublicNetworkPolicy, _canonical_origin
from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator
from ai_assistant.retrieval.search_adapter import (
    SearchAdapter,
    SearchLimits,
    SearchQuery,
    SearchRequest,
    SearchResponse,
    SearchRetrievalSource,
)
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

if TYPE_CHECKING:
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.gateway import ChatAuthorization, ModelGateway


class ResearchRequest(Contract):
    """Owner-initiated bounded public research workflow request."""

    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    query: SearchQuery
    search_provider_id: str = Field(default="tavily", min_length=1, max_length=64)
    max_search_results: int = Field(default=3, ge=1, le=5)
    max_pages_to_fetch: int = Field(default=2, ge=0, le=3)
    allowed_fetch_origins: tuple[str, ...] = Field(default=(), max_length=8)
    explicit_intent: bool
    egress_approved: bool
    expires_at: datetime
    retrieval_limits: RetrievalLimits = Field(default_factory=RetrievalLimits)

    @model_validator(mode="after")
    def validate_origins_and_tz(self) -> Self:
        if self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware.")
        if self.allowed_fetch_origins:
            canonical = tuple(
                dict.fromkeys(
                    _canonical_origin(origin, allow_http=False)
                    for origin in self.allowed_fetch_origins
                )
            )
            object.__setattr__(self, "allowed_fetch_origins", canonical)
        return self


class ResearchResult(Contract):
    """Structured research output carrying provenance citations and separate credit metrics."""

    status: Literal["answered", "insufficient", "unavailable", "cancelled"]
    query_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    search_response: SearchResponse
    fetched_pages: tuple[PageMetadata, ...] = ()
    skipped_urls: tuple[str, ...] = ()
    answer: RetrievalAnswer | None = None
    citations: tuple[SourceCitation, ...] = ()
    excerpts: tuple[RetrievedExcerpt, ...] = ()
    context_digest: str | None = None
    credits: LiveResearchCreditSummary


def build_p303b_qualification_authorization(
    owner: str,
    subject: UUID,
    *,
    now: datetime,
    ttl_seconds: int = 300,
    approval_ref: UUID | None = None,
) -> LiveResearchAuthorization:
    """Build the exact owner-approved P3-03B free-tier live qualification scope."""
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    return LiveResearchAuthorization(
        approval_ref=approval_ref or uuid4(),
        owner=owner,
        subject=subject,
        allow_public_search=True,
        search_provider_id="tavily",
        allowed_queries=(
            BoundSearchQuery(
                text="Python 3.12 sqlite3 WAL journal mode documentation",
                allowed_domains=("docs.python.org",),
                max_results=3,
            ),
            BoundSearchQuery(
                text="PEP 695 type parameter syntax Python",
                allowed_domains=("peps.python.org", "docs.python.org"),
                max_results=3,
            ),
        ),
        search_depth="basic",
        auto_parameters=False,
        max_search_requests=2,
        max_search_credits=2,
        allow_public_https_fetch=True,
        allowed_origins=("https://docs.python.org", "https://peps.python.org"),
        max_https_requests=3,
        max_transferred_bytes=262_144,
        max_decompressed_bytes=262_144,
        max_aggregate_bytes=524_288,
        max_total_deadline_seconds=60.0,
        max_search_spend_micro_usd=0,
        expires_at=now.astimezone(UTC) + timedelta(seconds=ttl_seconds),
    )


def _url_origin(raw_url: str) -> str | None:
    parsed = urlsplit(raw_url)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.lower().rstrip(".")
    port = parsed.port or 443
    return f"https://{host}" if port == 443 else f"https://{host}:{port}"


class ResearchOrchestrator:
    """Coordinate the 8-step public research workflow over existing trust & gateway controls."""

    def __init__(
        self,
        database: Database,
        gateway: ModelGateway,
        *,
        search_adapter_factory: Callable[[AdmittedLiveResearchLease | None], SearchAdapter],
        http_browser_factory: (
            Callable[[PublicNetworkPolicy], HttpReadOnlyBrowserAdapter] | None
        ) = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        configured_secrets: tuple[str, ...] = (),
    ) -> None:
        self._db = database
        self._gateway = gateway
        self._search_factory = search_adapter_factory
        self._browser_factory = http_browser_factory or (
            lambda policy: HttpReadOnlyBrowserAdapter(
                policy,
                database=database,
                clock=clock,
                configured_secrets=configured_secrets,
            )
        )
        self._clock = clock
        self._secrets = configured_secrets

    def _check_admission(self, subject: UUID) -> None:
        try:
            self._db.execution_gate.check_subject(subject)
        except StopActive:
            raise GatewayError("STOP_ACTIVE") from None

        def check_stop(connection: sqlite3.Connection) -> None:
            control = TaskRecords(connection).controls()
            if control.stop_latched or control.restore_pending:
                raise GatewayError("STOP_ACTIVE")

        self._db.read(check_stop)

    def _audit(
        self,
        actor: str,
        event_code: str,
        subject: UUID,
        refs: tuple[str, ...],
    ) -> None:
        self._db.write(
            lambda conn: TaskRecords(conn).append_audit(
                AuditEntry(
                    actor=actor,
                    event_code=event_code,
                    request_id=str(subject),
                    evidence_refs=refs,
                    occurred_at=self._clock().astimezone(UTC),
                )
            )
        )

    async def run(
        self,
        request: ResearchRequest,
        *,
        live_authorization: LiveResearchAuthorization | None = None,
        selected: Destination | None = None,
        local: Candidate | None = None,
        cloud: Candidate | None = None,
        authorized_cloud: Destination | None = None,
        grants: tuple[Grant, ...] = (),
        settings: Settings | None = None,
        local_profile: LocalProfile | None = None,
        local_boundary: LocalIsolationBoundary | None = None,
        direct_profile: ReviewedDirectProfile | None = None,
        direct_runtime: DirectRuntime | None = None,
        cloud_pricing: Pricing | None = None,
        cloud_auth: ChatAuthorization | None = None,
        expected_version: int | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
        cancel: Event | None = None,
        delta: Delta | None = None,
        compact_wire: bool = False,
        on_lease: Callable[[AdmittedLiveResearchLease], None] | None = None,
        is_abandoned: Callable[[], bool] | None = None,
    ) -> ResearchResult:
        """Execute steps 1..8 deterministically without model-driven destination expansion."""

        def abandoned() -> bool:
            return is_abandoned is not None and is_abandoned()

        query_sha = sha256(request.query.text.encode()).hexdigest()
        if abandoned() or (cancel is not None and cancel.is_set()):
            now = self._clock().astimezone(UTC)
            empty_search = SearchResponse(
                status="cancelled",
                provider_id=request.search_provider_id,
                query_sha256=query_sha,
                retrieved_at=now,
            )
            return ResearchResult(
                status="cancelled",
                query_sha256=query_sha,
                search_response=empty_search,
                credits=LiveResearchCreditSummary(
                    credits_consumed=0,
                    credits_uncertain=0,
                    search_requests_used=0,
                    https_requests_used=0,
                    aggregate_bytes_used=0,
                ),
            )

        # Step 1 & 2: Check Emergency Stop, cancellation, query secrets, and single-use lease.
        self._check_admission(request.subject)
        try:
            reject_secret(request.query.text, self._secrets, code="RETRIEVAL_CONTENT_DENIED")
            reject_secret(request.owner, self._secrets, code="RETRIEVAL_CONTENT_DENIED")
        except GatewayError:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None

        if abandoned() or (cancel is not None and cancel.is_set()):
            now = self._clock().astimezone(UTC)
            empty_search = SearchResponse(
                status="cancelled",
                provider_id=request.search_provider_id,
                query_sha256=query_sha,
                retrieved_at=now,
            )
            return ResearchResult(
                status="cancelled",
                query_sha256=query_sha,
                search_response=empty_search,
                credits=LiveResearchCreditSummary(
                    credits_consumed=0,
                    credits_uncertain=0,
                    search_requests_used=0,
                    https_requests_used=0,
                    aggregate_bytes_used=0,
                ),
            )

        lease: AdmittedLiveResearchLease | None = None
        if live_authorization is not None:
            lease = consume_live_research_authorization(
                self._db, live_authorization, clock=self._clock
            )
            if on_lease is not None:
                on_lease(lease)

        try:
            if abandoned() or (cancel is not None and cancel.is_set()):
                now = self._clock().astimezone(UTC)
                empty_search = SearchResponse(
                    status="cancelled",
                    provider_id=request.search_provider_id,
                    query_sha256=query_sha,
                    retrieved_at=now,
                )
                return ResearchResult(
                    status="cancelled",
                    query_sha256=query_sha,
                    search_response=empty_search,
                    credits=lease.summary()
                    if lease is not None
                    else LiveResearchCreditSummary(
                        credits_consumed=0,
                        credits_uncertain=0,
                        search_requests_used=0,
                        https_requests_used=0,
                        aggregate_bytes_used=0,
                    ),
                )
            # Step 3: Execute bounded search.
            search_adapter = self._search_factory(lease)
            search_req = SearchRequest(
                owner=request.owner,
                subject=request.subject,
                provider_id=request.search_provider_id,
                query=request.query,
                explicit_intent=request.explicit_intent,
                egress_approved=request.egress_approved,
                expires_at=request.expires_at,
                limits=SearchLimits(
                    max_results=request.max_search_results,
                    timeout_seconds=10.0,
                ),
            )
            search_response = search_adapter.search(
                search_req, cancel=cancel, configured_secrets=self._secrets
            )
            if abandoned() or (cancel is not None and cancel.is_set()):
                return ResearchResult(
                    status="cancelled",
                    query_sha256=query_sha,
                    search_response=search_response,
                    credits=lease.summary()
                    if lease is not None
                    else LiveResearchCreditSummary(
                        credits_consumed=0,
                        credits_uncertain=0,
                        search_requests_used=0,
                        https_requests_used=0,
                        aggregate_bytes_used=0,
                    ),
                )
            self._audit(
                request.owner,
                "research_search_completed",
                request.subject,
                (
                    query_sha[:16],
                    f"provider:{search_response.provider_id}",
                    f"status:{search_response.status}",
                    f"results:{len(search_response.results)}",
                ),
            )
            if search_response.status == "cancelled":
                return ResearchResult(
                    status="cancelled",
                    query_sha256=query_sha,
                    search_response=search_response,
                    credits=lease.summary()
                    if lease is not None
                    else LiveResearchCreditSummary(
                        credits_consumed=0,
                        credits_uncertain=0,
                        search_requests_used=0,
                        https_requests_used=0,
                        aggregate_bytes_used=0,
                    ),
                )

            # Step 4: Deterministically select strictly owner-authorized origins (no model choice).
            allowed_origins = set(request.allowed_fetch_origins)
            if lease is not None:
                allowed_origins &= set(lease.authorization.allowed_origins)
            selected_urls: list[str] = []
            skipped_urls: list[str] = []
            seen_urls: set[str] = set()
            for hit in search_response.results:
                if hit.url in seen_urls:
                    continue
                seen_urls.add(hit.url)
                origin = _url_origin(hit.url)
                if (
                    origin is not None
                    and origin in allowed_origins
                    and len(selected_urls) < request.max_pages_to_fetch
                ):
                    selected_urls.append(hit.url)
                else:
                    skipped_urls.append(hit.url)

            # Step 5: Extract bounded static HTTPS content (Chromium remains disabled/fixture-only).
            snapshots: list[PageSnapshot] = []
            fetched_pages: list[PageMetadata] = []
            if selected_urls and allowed_origins:
                policy = PublicNetworkPolicy(
                    allowed_origins=tuple(sorted(allowed_origins)),
                    allow_http_public=False,
                    limits=NetworkLimits(
                        max_redirects=2,
                        timeout_seconds=10.0,
                        max_transferred_bytes=262_144,
                        max_decompressed_bytes=262_144,
                        max_aggregate_bytes=524_288,
                        max_requests=3,
                        max_retries=0,
                    ),
                )
                browser = self._browser_factory(policy)
                try:
                    for url in selected_urls:
                        if abandoned() or (cancel is not None and cancel.is_set()):
                            return ResearchResult(
                                status="cancelled",
                                query_sha256=query_sha,
                                search_response=search_response,
                                fetched_pages=tuple(fetched_pages),
                                skipped_urls=tuple(skipped_urls),
                                credits=lease.summary()
                                if lease is not None
                                else LiveResearchCreditSummary(
                                    credits_consumed=0,
                                    credits_uncertain=0,
                                    search_requests_used=0,
                                    https_requests_used=0,
                                    aggregate_bytes_used=0,
                                ),
                            )
                        self._check_admission(request.subject)
                        nav_req = BrowserNavigationRequest(
                            owner=request.owner,
                            subject=request.subject,
                            url=url,
                            explicit_intent=request.explicit_intent,
                            egress_approved=request.egress_approved,
                            expires_at=request.expires_at,
                        )
                        try:
                            snap = browser.navigate(nav_req, live_lease=lease, cancel=cancel)
                        except RetrievalError as exc:
                            if str(exc) in {
                                "RETRIEVAL_CONTENT_TOO_LARGE",
                                "RETRIEVAL_CONTENT_TYPE_DENIED",
                            }:
                                skipped_urls.append(url)
                                if not abandoned():
                                    self._audit(
                                        request.owner,
                                        "research_page_skipped",
                                        request.subject,
                                        (query_sha[:16], str(exc)),
                                    )
                                continue
                            raise
                        snapshots.append(snap)
                        fetched_pages.append(snap.metadata)
                finally:
                    browser.close()

            if abandoned() or (cancel is not None and cancel.is_set()):
                return ResearchResult(
                    status="cancelled",
                    query_sha256=query_sha,
                    search_response=search_response,
                    fetched_pages=tuple(fetched_pages),
                    skipped_urls=tuple(skipped_urls),
                    credits=lease.summary()
                    if lease is not None
                    else LiveResearchCreditSummary(
                        credits_consumed=0,
                        credits_uncertain=0,
                        search_requests_used=0,
                        https_requests_used=0,
                        aggregate_bytes_used=0,
                    ),
                )

            # Step 6, 7 & 8: Assemble data-only context, call eligible model, verify citations.
            sources: list[SearchRetrievalSource | BrowserRetrievalSource] = [
                SearchRetrievalSource(search_response)
            ]
            source_kinds: list[Literal["external_search", "external_browser"]] = ["external_search"]
            if snapshots:
                sources.append(BrowserRetrievalSource(tuple(snapshots)))
                source_kinds.append("external_browser")

            retrieval_orch = RetrievalOrchestrator(
                self._db,
                self._gateway,
                sources,
                clock=self._clock,
                secrets=self._secrets,
            )
            r_query = RetrievalQuery(
                text=request.query.text,
                owner=request.owner,
                subject=request.subject,
                source_kinds=tuple(source_kinds),
                limits=request.retrieval_limits,
            )
            answer = await retrieval_orch.answer(
                r_query,
                selected=selected,
                local=local,
                cloud=cloud,
                authorized_cloud=authorized_cloud,
                grants=grants,
                settings=settings,
                local_profile=local_profile,
                local_boundary=local_boundary,
                direct_profile=direct_profile,
                direct_runtime=direct_runtime,
                cloud_pricing=cloud_pricing,
                cloud_auth=cloud_auth,
                expected_version=expected_version,
                inner_transport=inner_transport,
                cancel=cancel,
                delta=delta,
                compact_wire=compact_wire,
            )
            credits_summary = (
                lease.summary()
                if lease is not None
                else LiveResearchCreditSummary(
                    credits_consumed=0,
                    credits_uncertain=0,
                    search_requests_used=0,
                    https_requests_used=0,
                    aggregate_bytes_used=0,
                )
            )
            if not abandoned():
                self._audit(
                    request.owner,
                    "research_completed",
                    request.subject,
                    (
                        query_sha[:16],
                        f"status:{answer.status}",
                        f"fetched:{len(fetched_pages)}",
                        f"skipped:{len(skipped_urls)}",
                        f"citations:{len(answer.citations)}",
                    ),
                )
            return ResearchResult(
                status=answer.status,
                query_sha256=query_sha,
                search_response=search_response,
                fetched_pages=tuple(fetched_pages),
                skipped_urls=tuple(skipped_urls),
                answer=answer,
                citations=answer.citations,
                excerpts=answer.excerpts,
                context_digest=answer.context_digest,
                credits=credits_summary,
            )
        finally:
            if lease is not None and not abandoned():
                lease.record_completion(clock=self._clock)
