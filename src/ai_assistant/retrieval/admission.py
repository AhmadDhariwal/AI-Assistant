"""Durable single-use authorization and atomic lease accounting for bounded live research."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from ai_assistant.config import is_ci_environment
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import _canonical_origin
from ai_assistant.retrieval.search_adapter import SearchQuery
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

# Module-private non-forgery seal ensuring leases originate solely from atomic DB consumption.
_LEASE_SEAL = object()


class BoundSearchQuery(Contract):
    """Exact pre-authorized search query bound to domain filter and max result count."""

    text: str = Field(min_length=1, max_length=256, repr=False)
    allowed_domains: tuple[str, ...] = Field(default=(), max_length=16)
    max_results: int = Field(default=3, ge=1, le=5)

    @model_validator(mode="after")
    def validate_query(self) -> Self:
        normalized = SearchQuery(text=self.text, allowed_domains=self.allowed_domains)
        object.__setattr__(self, "allowed_domains", normalized.allowed_domains)
        return self


class LiveResearchAuthorization(Contract):
    """Single-use owner authorization binding exact queries, origins, credits, bytes, and time."""

    approval_ref: UUID
    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    allow_public_search: bool = False
    search_provider_id: Literal["tavily"] | None = None
    allowed_queries: tuple[BoundSearchQuery, ...] = Field(default=(), max_length=2)
    search_depth: Literal["basic"] = "basic"
    auto_parameters: Literal[False] = False
    max_search_requests: int = Field(default=0, ge=0, le=2)
    max_search_credits: int = Field(default=0, ge=0, le=2)
    allow_public_https_fetch: bool = False
    allowed_origins: tuple[str, ...] = Field(default=(), max_length=8)
    max_https_requests: int = Field(default=0, ge=0, le=3)
    max_transferred_bytes: int = Field(default=262_144, ge=1024, le=262_144)
    max_decompressed_bytes: int = Field(default=262_144, ge=1024, le=262_144)
    max_aggregate_bytes: int = Field(default=524_288, ge=1024, le=524_288)
    max_total_deadline_seconds: float = Field(default=60.0, gt=0, le=60.0)
    # Nonzero paid search spend stays disabled until separately integrated with durable ledger.
    max_search_spend_micro_usd: Literal[0] = 0
    expires_at: datetime

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware.")
        if not self.allow_public_search and not self.allow_public_https_fetch:
            raise ValueError("At least one live research capability must be enabled.")
        if self.allow_public_search:
            if (
                self.search_provider_id != "tavily"
                or self.max_search_requests < 1
                or self.max_search_credits < self.max_search_requests
                or not self.allowed_queries
            ):
                raise ValueError("Invalid search authorization scope.")
        else:
            if self.max_search_requests != 0 or self.max_search_credits != 0:
                raise ValueError("Search caps must be zero when search is disabled.")
        if self.allow_public_https_fetch:
            if not self.allowed_origins or self.max_https_requests < 1:
                raise ValueError("Invalid HTTPS fetch authorization scope.")
            canonical = tuple(
                dict.fromkeys(
                    _canonical_origin(origin, allow_http=False) for origin in self.allowed_origins
                )
            )
            object.__setattr__(self, "allowed_origins", canonical)
        elif self.allowed_origins or self.max_https_requests != 0:
            raise ValueError("HTTPS caps and origins must be empty when HTTPS fetch is disabled.")
        return self

    def binding_digest(self) -> str:
        """Compute deterministic SHA-256 over the complete authorized scope and bounds."""
        payload = {
            "approval_ref": str(self.approval_ref),
            "owner": self.owner,
            "subject": str(self.subject),
            "allow_public_search": self.allow_public_search,
            "search_provider_id": self.search_provider_id,
            "allowed_queries": [
                {
                    "text": q.text,
                    "allowed_domains": list(q.allowed_domains),
                    "max_results": q.max_results,
                }
                for q in self.allowed_queries
            ],
            "search_depth": self.search_depth,
            "auto_parameters": self.auto_parameters,
            "max_search_requests": self.max_search_requests,
            "max_search_credits": self.max_search_credits,
            "allow_public_https_fetch": self.allow_public_https_fetch,
            "allowed_origins": list(self.allowed_origins),
            "max_https_requests": self.max_https_requests,
            "max_transferred_bytes": self.max_transferred_bytes,
            "max_decompressed_bytes": self.max_decompressed_bytes,
            "max_aggregate_bytes": self.max_aggregate_bytes,
            "max_total_deadline_seconds": self.max_total_deadline_seconds,
            "max_search_spend_micro_usd": self.max_search_spend_micro_usd,
            "expires_at": self.expires_at.astimezone(UTC).isoformat(),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return sha256(encoded.encode("ascii")).hexdigest()


class LiveResearchCreditSummary(Contract):
    """Separate tracking of free-tier search credits vs monetary expenditure."""

    credits_consumed: int = Field(ge=0)
    credits_uncertain: int = Field(ge=0)
    search_requests_used: int = Field(ge=0)
    https_requests_used: int = Field(ge=0)
    aggregate_bytes_used: int = Field(ge=0)
    monetary_micro_usd: Literal[0] = 0


def _check_stop(database: Database, subject: UUID) -> None:
    try:
        database.execution_gate.check_subject(subject)
    except StopActive:
        raise GatewayError("STOP_ACTIVE") from None

    def read_control(connection: sqlite3.Connection) -> None:
        control = TaskRecords(connection).controls()
        if control.stop_latched or control.restore_pending:
            raise GatewayError("STOP_ACTIVE")

    database.read(read_control)


def _check_stop_tx(connection: sqlite3.Connection) -> None:
    control = TaskRecords(connection).controls()
    if control.stop_latched or control.restore_pending:
        raise GatewayError("STOP_ACTIVE")


class AdmittedLiveResearchLease:
    """Thread-safe sealed runtime lease created exclusively by atomic DB consumption."""

    def __init__(
        self,
        *,
        authorization: LiveResearchAuthorization,
        binding_digest: str,
        database: Database,
        admitted_at: datetime,
        deadline: float,
        _seal: object = None,
    ) -> None:
        if _seal is not _LEASE_SEAL:
            raise RetrievalError("RETRIEVAL_AUTH_INVALID")
        self._seal = _seal
        self.authorization = authorization
        self.binding_digest = binding_digest
        self._database = database
        self.admitted_at = admitted_at
        self.deadline = deadline
        self._lock = Lock()
        self._completion_lock = Lock()
        self._search_requests_used = 0
        self._https_requests_used = 0
        self._aggregate_bytes_used = 0
        self._credits_consumed = 0
        self._credits_uncertain = 0
        self._search_dispatched = False
        self._pending_dispatches = 0
        self._abandoned = False
        self._completed = False

    @property
    def is_abandoned(self) -> bool:
        with self._lock:
            return self._abandoned

    def mark_search_dispatched(self) -> None:
        with self._lock:
            self._search_dispatched = True
            self._pending_dispatches += 1

    def abandon_and_summarize(self) -> LiveResearchCreditSummary:
        """Atomically mark abandoned, convert unsettled dispatches to uncertain, and snapshot."""
        with self._lock:
            self._abandoned = True
            if self._pending_dispatches > 0:
                self._credits_uncertain += self._pending_dispatches
                self._pending_dispatches = 0
            return LiveResearchCreditSummary(
                credits_consumed=self._credits_consumed,
                credits_uncertain=self._credits_uncertain,
                search_requests_used=self._search_requests_used,
                https_requests_used=self._https_requests_used,
                aggregate_bytes_used=self._aggregate_bytes_used,
            )

    def claim_search(
        self,
        query: SearchQuery,
        *,
        max_results: int,
        provider_id: str,
        now: datetime,
    ) -> float:
        if is_ci_environment():
            raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")
        with self._lock:
            if self._abandoned:
                raise RetrievalError("RETRIEVAL_CANCELLED")
        _check_stop(self._database, self.authorization.subject)
        if now.utcoffset() is None or now >= self.authorization.expires_at:
            raise RetrievalError("RETRIEVAL_AUTH_EXPIRED")
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
        if (
            not self.authorization.allow_public_search
            or provider_id != self.authorization.search_provider_id
        ):
            raise RetrievalError("RETRIEVAL_AUTH_SCOPE_MISMATCH")
        matched = next(
            (
                bound
                for bound in self.authorization.allowed_queries
                if bound.text == query.text and bound.allowed_domains == query.allowed_domains
            ),
            None,
        )
        if matched is None or max_results > matched.max_results:
            raise RetrievalError("RETRIEVAL_AUTH_SCOPE_MISMATCH")
        with self._lock:
            if self._abandoned:
                raise RetrievalError("RETRIEVAL_CANCELLED")
            if self._search_requests_used >= self.authorization.max_search_requests:
                raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")
            if (
                self._credits_consumed + self._credits_uncertain
                >= self.authorization.max_search_credits
            ):
                raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")
            self._search_requests_used += 1
        return remaining

    def record_search_settled(self, credits: int = 1) -> None:
        if credits < 0:
            raise RetrievalError("RETRIEVAL_CREDIT_ESCALATION")
        with self._lock:
            if self._completed or self._abandoned:
                return
            if self._pending_dispatches > 0:
                self._pending_dispatches -= 1
            self._credits_consumed += credits

    def record_search_not_used(self) -> None:
        """Record that a dispatched search returned a non-billable refusal (e.g. 400/401/429)."""
        with self._lock:
            if self._completed or self._abandoned:
                return
            if self._pending_dispatches > 0:
                self._pending_dispatches -= 1

    def record_search_uncertain(self, credits: int = 1) -> None:
        if credits < 0:
            raise RetrievalError("RETRIEVAL_CREDIT_ESCALATION")
        with self._lock:
            if self._completed or self._abandoned:
                return
            if self._pending_dispatches > 0:
                self._pending_dispatches -= 1
            self._credits_uncertain += credits

    def claim_https_request(self, origin: str, *, now: datetime) -> float:
        if is_ci_environment():
            raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")
        with self._lock:
            if self._abandoned:
                raise RetrievalError("RETRIEVAL_CANCELLED")
        _check_stop(self._database, self.authorization.subject)
        if now.utcoffset() is None or now >= self.authorization.expires_at:
            raise RetrievalError("RETRIEVAL_AUTH_EXPIRED")
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
        if not self.authorization.allow_public_https_fetch:
            raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")
        if origin not in self.authorization.allowed_origins:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        with self._lock:
            if self._abandoned:
                raise RetrievalError("RETRIEVAL_CANCELLED")
            if self._https_requests_used >= self.authorization.max_https_requests:
                raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")
            self._https_requests_used += 1
        return remaining

    def record_https_bytes(self, transferred: int) -> None:
        with self._lock:
            if self._aggregate_bytes_used + transferred > self.authorization.max_aggregate_bytes:
                raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")
            self._aggregate_bytes_used += transferred

    def summary(self) -> LiveResearchCreditSummary:
        with self._lock:
            return LiveResearchCreditSummary(
                credits_consumed=self._credits_consumed,
                credits_uncertain=self._credits_uncertain,
                search_requests_used=self._search_requests_used,
                https_requests_used=self._https_requests_used,
                aggregate_bytes_used=self._aggregate_bytes_used,
            )

    def record_completion(
        self,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        allow_abandoned: bool = False,
    ) -> None:
        with self._completion_lock:
            with self._lock:
                if self._completed or (self._abandoned and not allow_abandoned):
                    return
                self._completed = True
                snap = LiveResearchCreditSummary(
                    credits_consumed=self._credits_consumed,
                    credits_uncertain=self._credits_uncertain,
                    search_requests_used=self._search_requests_used,
                    https_requests_used=self._https_requests_used,
                    aggregate_bytes_used=self._aggregate_bytes_used,
                )
            now = clock().astimezone(UTC)
            refs = (
                f"digest:{self.binding_digest}",
                f"search_req:{snap.search_requests_used}",
                f"https_req:{snap.https_requests_used}",
                f"credits_settled:{snap.credits_consumed}",
                f"credits_uncertain:{snap.credits_uncertain}",
                f"bytes:{snap.aggregate_bytes_used}",
                "micro_usd:0",
            )
            event_code = (
                "live_research_credit_uncertain"
                if snap.credits_uncertain > 0
                else "live_research_run_completed"
            )
            self._database.write(
                lambda conn: TaskRecords(conn).append_audit(
                    AuditEntry(
                        actor=self.authorization.owner,
                        event_code=event_code,
                        request_id=str(self.authorization.approval_ref),
                        evidence_refs=refs,
                        occurred_at=now,
                    )
                )
            )


def is_admitted_lease(value: object) -> bool:
    """Return True strictly for an un-forged lease issued by consume_live_research_authorization."""
    return isinstance(value, AdmittedLiveResearchLease) and value._seal is _LEASE_SEAL


def register_live_research_authorization(
    database: Database,
    authorization: LiveResearchAuthorization,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """Durably register a single-use live research authorization in append-only audit_events."""
    now = clock().astimezone(UTC)
    if now >= authorization.expires_at:
        raise RetrievalError("RETRIEVAL_AUTH_EXPIRED")
    digest = authorization.binding_digest()
    approval_key = str(authorization.approval_ref)

    def write(connection: sqlite3.Connection) -> None:
        _check_stop_tx(connection)
        existing = connection.execute(
            "SELECT COUNT(*) FROM audit_events WHERE request_id = ? "
            "AND event_code IN ('live_research_auth_registered', 'live_research_auth_consumed')",
            (approval_key,),
        ).fetchone()[0]
        if existing:
            raise RetrievalError("RETRIEVAL_AUTH_REPLAY")
        TaskRecords(connection).append_audit(
            AuditEntry(
                actor=authorization.owner,
                event_code="live_research_auth_registered",
                request_id=approval_key,
                evidence_refs=(
                    f"digest:{digest}",
                    f"provider:{authorization.search_provider_id or 'none'}",
                    f"search_cap:{authorization.max_search_requests}",
                    f"credits_cap:{authorization.max_search_credits}",
                    f"https_cap:{authorization.max_https_requests}",
                    f"expires:{authorization.expires_at.astimezone(UTC).isoformat()}",
                ),
                occurred_at=now,
            )
        )

    database.write(write)
    return digest


def consume_live_research_authorization(
    database: Database,
    authorization: LiveResearchAuthorization,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AdmittedLiveResearchLease:
    """Atomically verify and single-use consume a registered live research authorization."""
    if is_ci_environment():
        raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")
    try:
        database.execution_gate.check_subject(authorization.subject)
    except StopActive:
        raise GatewayError("STOP_ACTIVE") from None

    now = clock().astimezone(UTC)
    if now >= authorization.expires_at:
        raise RetrievalError("RETRIEVAL_AUTH_EXPIRED")
    expected_digest = authorization.binding_digest()
    approval_key = str(authorization.approval_ref)

    def write(connection: sqlite3.Connection) -> None:
        _check_stop_tx(connection)
        rows = connection.execute(
            "SELECT actor, event_code, evidence_refs FROM audit_events "
            "WHERE request_id = ? "
            "AND event_code IN ('live_research_auth_registered', 'live_research_auth_consumed') "
            "ORDER BY sequence",
            (approval_key,),
        ).fetchall()
        registered = [r for r in rows if r["event_code"] == "live_research_auth_registered"]
        consumed = [r for r in rows if r["event_code"] == "live_research_auth_consumed"]
        if consumed:
            raise RetrievalError("RETRIEVAL_AUTH_REPLAY")
        if len(registered) != 1:
            raise RetrievalError("RETRIEVAL_AUTH_INVALID")
        reg = registered[0]
        refs = json.loads(reg["evidence_refs"])
        if reg["actor"] != authorization.owner or f"digest:{expected_digest}" not in refs:
            raise RetrievalError("RETRIEVAL_AUTH_INVALID")
        TaskRecords(connection).append_audit(
            AuditEntry(
                actor=authorization.owner,
                event_code="live_research_auth_consumed",
                request_id=approval_key,
                evidence_refs=(f"digest:{expected_digest}", f"subject:{authorization.subject}"),
                occurred_at=now,
            )
        )

    database.write(write)
    return AdmittedLiveResearchLease(
        authorization=authorization,
        binding_digest=expected_digest,
        database=database,
        admitted_at=now,
        deadline=monotonic() + authorization.max_total_deadline_seconds,
        _seal=_LEASE_SEAL,
    )
