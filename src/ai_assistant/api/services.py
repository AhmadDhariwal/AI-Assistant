"""Application adapters for HTTP reads, lifecycle mutations and disabled runtime ports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path
from threading import Event, Lock, RLock, Thread
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast
from urllib.parse import urlsplit
from uuid import UUID, uuid4, uuid5

import httpx

from ai_assistant.api.auth import RateWindow
from ai_assistant.api.errors import PublicError, chat_deleted, rate_limited
from ai_assistant.api.events import EventStatus, ProgressStream
from ai_assistant.api.idempotency import KeyLocks, request_digest
from ai_assistant.api.plan_contract import PLANNING_MARKER
from ai_assistant.api.schemas import (
    Answer,
    ApprovalDecision,
    ApprovalStatus,
    ApprovalView,
    AuditView,
    ChatConsentRequest,
    ChatConsentResponse,
    ChatConsentReview,
    ChatReviewRequest,
    CitationView,
    CodingAgentsResponse,
    CodingApprovalActionRequest,
    CodingPatchApplyRequest,
    CodingPrepareRequest,
    CodingPrepareResponse,
    CodingProposalsResponse,
    CodingTaskCreateRequest,
    CodingTaskDetail,
    CodingTaskSummary,
    ConversationDeleteRequest,
    ConversationDeletionReview,
    ConversationDetail,
    ConversationRenameRequest,
    ConversationSummary,
    EnvironmentGpuView,
    EnvironmentHardwareView,
    EnvironmentInfoResponse,
    EnvironmentProvisioningView,
    EnvironmentRecommendationView,
    EnvironmentStepView,
    FetchedPageView,
    InputQuestion,
    LiveChatProfileView,
    LocalChatProfileView,
    LocalModelStatus,
    MessageRequest,
    MessageView,
    Page,
    PriceWarning,
    ProviderCapability,
    Reconcile,
    ResearchAuthorizationResponse,
    ResearchAuthorizeRequest,
    ResearchExecuteRequest,
    ResearchSelectionRequest,
    ResearchSelectionResponse,
    ResearchSynthesisConsentRequest,
    ResearchSynthesisConsentResponse,
    ResearchSynthesisExecuteRequest,
    ResearchSynthesisResponse,
    ResearchTurnResponse,
    ResumeRequest,
    RetrievalTurnResponse,
    StepSummary,
    StopRequest,
    StopResponse,
    SystemStatus,
    TaskDetail,
    TaskRequest,
    TaskSummary,
    TavilyUsageView,
    TurnView,
    WorkspaceRetrieveRequest,
)
from ai_assistant.config import (
    WORKSPACE_ROOT,
    ConfigurationError,
    LocalProfile,
    Settings,
    is_ci_environment,
    load_local_ollama_settings,
    valid_live_api_key,
    valid_tavily_api_key,
)
from ai_assistant.domain.conversations import ConversationManager, ExplicitAction, TurnSubmission
from ai_assistant.domain.lifecycle import (
    BudgetUnavailable,
    EffectEvidence,
    IdempotencyConflict,
    IllegalTransition,
    IntakeAdmission,
    NotFound,
    OwnerAnswer,
    RetryAdvice,
    StaleVersion,
    StopActive,
    TaskIntake,
)
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Destination,
    GatewayError,
    Grant,
    ModelRequest,
)
from ai_assistant.llm.contracts import Message as ModelMessage
from ai_assistant.llm.local_isolation import LocalIsolationBoundary
from ai_assistant.llm.ollama_inventory import (
    default_model_store,
    inspect_inventory,
    loopback_service_reachable,
)
from ai_assistant.llm.privacy import classify_chat_text, contains_credential, content_digest
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    LIVE_CHAT_DEADLINE_SECONDS,
    LIVE_CHAT_MAX_INPUT_TOKENS,
    LIVE_CHAT_MAX_OUTPUT_TOKENS,
    LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
    LOCAL_SCREENING_PROFILES,
    PRICE_WARNING_PERIOD,
    PROFILE_REVISIONS,
    QUALIFIED_LIVE_CHAT_KEYS,
    QUALIFIED_LOCAL_CHAT_KEYS,
    LiveChatProfileKey,
    ReviewedDirectProfile,
    ReviewedLiveProfile,
    ReviewedLocalProfile,
    get_direct_chat_profile,
    get_live_chat_profile,
    get_local_chat_profile,
    is_direct_chat_profile,
    is_local_chat_profile,
    price_reviewed_until,
)
from ai_assistant.llm.routing import Candidate, LocalEvidence, route
from ai_assistant.llm.runtime_admission import RuntimeAdmission
from ai_assistant.llm.secrets import reject_secret, secret_values
from ai_assistant.retrieval.admission import (
    AdmittedLiveResearchLease,
    BoundSearchQuery,
    LiveResearchAuthorization,
    register_live_research_authorization,
)
from ai_assistant.retrieval.browser_adapter import HttpReadOnlyBrowserAdapter, PageMetadata
from ai_assistant.retrieval.contracts import (
    RetrievalBundle,
    RetrievalError,
    RetrievalLimits,
    RetrievalQuery,
    RetrievedExcerpt,
    SourceCitation,
)
from ai_assistant.retrieval.network import PublicNetworkPolicy, ValidatedTarget, _canonical_origin
from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator
from ai_assistant.retrieval.research import ResearchOrchestrator, ResearchRequest
from ai_assistant.retrieval.search import (
    assemble_context,
    select_evidence,
    subject_terms,
    verify_bundle,
)
from ai_assistant.retrieval.search_adapter import SearchQuery
from ai_assistant.retrieval.sources import WorkspaceTextSource
from ai_assistant.retrieval.tavily import (
    TavilyAccountStatus,
    TavilySearchAdapter,
    verify_tavily_free_tier_account,
)
from ai_assistant.runtime.control import ExecutionControl, unresolved_local
from ai_assistant.runtime.executor import METADATA, Executor
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.chat_deletion import ActiveWork, Blocker, active_work
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database, DatabaseError
from ai_assistant.storage.ledger import OPERATIONAL_CEILING, Ledger, LedgerRecords
from ai_assistant.storage.records import (
    Approval,
    AuditEntry,
    Conversation,
    Message,
    Step,
    Task,
    TaskStatus,
    Turn,
    TurnIntake,
    utc_text,
)
from ai_assistant.storage.repositories import Conflict, TaskRecords, TaskRepository, decode
from ai_assistant.tools.approvals import ApprovalManager, read_snapshot
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import Denied, relative_path

if TYPE_CHECKING:
    from ai_assistant.coding.codex_sandbox import CodexRuntimeAttestation
    from ai_assistant.computer.control import Busy, ComputerControl
    from ai_assistant.computer.windows import ComputerAdapter
    from ai_assistant.llm.adapters import Delta
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.gateway import ModelGateway
    from ai_assistant.tools.desktop_fixture import SyntheticIndicator

_CONSENT_TTL_SECONDS = 60
_CONSENT_CAPACITY = 256
_RESEARCH_AUTH_CAPACITY = 64
_EVIDENCE_TTL_SECONDS = 600
_DELETION_TTL_SECONDS = 120
_DELETION_CAPACITY = 32
_EVIDENCE_CAPACITY = 16
_REPEAT_CAPACITY = 64
_CHAT_IDS = UUID("6f0f6e5c-0d0b-4c53-9a53-4e0b1c5b8a47")  # Names chats made with a key.
_SYNTHESIS_CONSENT_CAPACITY = 64
_RESEARCH_EXCERPT_MAX_CHARS = 450
RESEARCH_STOP_GRACE_SECONDS = 0.5
MAX_LINGERING_RESEARCH_THREADS = 2
_TAVILY_VERIFY_TTL_SECONDS = 900
_LIVE_CONTEXT_BYTE_BUDGET = 3200
_LIVE_CONTEXT_MAX_PRIOR_MESSAGES = 31
_LOGGER = logging.getLogger("ai_assistant.api.services")
_DELETION_BLOCKED: dict[Blocker, str] = {
    "reply": "This chat is still generating a reply. Stop it or wait, then delete the chat.",
    "coding": "A coding task from this chat is running. Cancel it or wait, then delete the chat.",
    "approval": "This chat has a pending approval. Approve or reject it, then delete the chat.",
    "task": "A task from this chat is still active. Cancel it or wait, then delete the chat.",
    "workflow": "This chat has an unfinished workflow. Finish or cancel it, then delete the chat.",
    "listed": "A running workflow in another chat lists this one. Wait for it to finish.",
}


@dataclass(frozen=True)
class _DeletionApproval:
    owner: str
    conversation_id: UUID
    revision: int
    expires_at: datetime


@dataclass(frozen=True)
class _StoredResearchEvidence:
    evidence_id: UUID
    owner: str
    conversation_id: UUID
    query_text: str
    bundle: RetrievalBundle
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class _Retrieval:
    conversation_id: UUID
    digest: str
    work: asyncio.Task[RetrievalTurnResponse]


@dataclass
class _ResearchSynthesisConsent:
    id: UUID
    owner: str
    session: str
    conversation_id: UUID
    expected_revision: int
    evidence_id: UUID
    citation_ids: tuple[str, ...]
    profile_key: LiveChatProfileKey
    question: str
    context_digest: str
    synthesis_digest: str
    expires_at: datetime
    consumed: bool = False


@dataclass(frozen=True)
class _PendingResearchAuth:
    owner: str
    session: str
    conversation_id: UUID
    expected_revision: int
    authorization: LiveResearchAuthorization
    binding_digest: str
    max_pages_to_fetch: int


@dataclass(eq=False)
class _ActiveResearchRun:
    run_id: UUID
    owner: str
    chat_id: UUID
    approval_ref: UUID
    cancel: Event
    loop: asyncio.AbstractEventLoop
    stop_wake: asyncio.Event
    commit_lock: Lock = field(default_factory=Lock)
    turn: Turn | None = None
    lease: AdmittedLiveResearchLease | None = None
    abandoned: bool = False
    credits_applied: bool = False
    turn_closed: bool = False
    finished: bool = False


def _tavily_usage_view(status: TavilyAccountStatus) -> TavilyUsageView:
    return TavilyUsageView(
        verified=status.verified,
        plan=status.plan,
        plan_usage=status.plan_usage,
        plan_limit=status.plan_limit,
        remaining_credits=status.remaining_credits,
        paygo_usage=status.paygo_usage,
        paygo_limit=status.paygo_limit,
        free_tier_eligible=status.free_tier_eligible,
        ineligible_reason=status.ineligible_reason,
        checked_at=status.checked_at,
    )


def _word_preview(text: str, limit: int = 280) -> str:
    """Short UI preview collapsed to single spaces and cut only at a word boundary."""
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    window = compact[:limit]
    boundary = window.rfind(" ")
    if boundary >= limit // 2:
        window = window[:boundary]
    return window.rstrip(" ,;:") + "…"


def _excerpts_by_sha(excerpts: Sequence[RetrievedExcerpt]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in excerpts:
        actual = hashlib.sha256(item.text.encode("utf-8")).hexdigest()
        if actual != item.excerpt_sha256:
            raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
        mapping[item.excerpt_sha256] = item.text
    return mapping


def _citation_view(
    citation: SourceCitation,
    excerpt_texts: Mapping[str, str],
) -> CitationView:
    excerpt = excerpt_texts.get(citation.excerpt_sha256)
    if excerpt is None:
        raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
    if hashlib.sha256(excerpt.encode("utf-8")).hexdigest() != citation.excerpt_sha256:
        raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
    target = citation.source_url or citation.origin
    return CitationView(
        citation_id=citation.citation_id,
        source_id=citation.source_id,
        origin=target,
        trust=citation.trust.value,
        excerpt=excerpt,
        preview=_word_preview(excerpt),
        content_sha256=citation.content_sha256,
        excerpt_sha256=citation.excerpt_sha256,
        source_url=citation.source_url,
        retrieved_at=citation.retrieved_at,
        line_start=citation.start_line,
        line_end=citation.end_line,
    )


def _fetched_page_view(page: PageMetadata) -> FetchedPageView:
    parsed = urlsplit(page.final_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    return FetchedPageView(
        url=page.requested_url,
        final_url=page.final_url,
        origin=origin,
        title=page.title,
        content_type=page.content_type,
        content_sha256=page.content_sha256,
        transferred_bytes=page.transferred_bytes,
        fetched_at=page.retrieved_at,
    )


def _format_grounded_message(
    status: str,
    raw_text: str,
    citations: tuple[SourceCitation, ...],
    *,
    mode_label: str,
    secrets: tuple[str, ...],
    excerpt_texts: Mapping[str, str],
) -> str:
    if status != "answered" or not citations:
        text = raw_text
    else:
        lines = [
            f"{mode_label} (mock synthesis · $0.00 LLM spend) — "
            f"{len(citations)} verified source(s):"
        ]
        for item in citations:
            view = _citation_view(item, excerpt_texts)
            lines.append(f"[{view.citation_id}] {view.origin}\n{view.preview}")
        text = "\n\n".join(lines)
    if len(text) > 16384:
        text = text[:16300] + "\n…(truncated)"
    reject_secret(text, secrets, code="RETRIEVAL_CONTENT_DENIED")
    return text


def live_wire_limit(profile: ReviewedLiveProfile) -> int:
    """Largest request body that the gateway's conservative token bound admits."""
    tariff = profile.pricing.tariff
    tokens = min(LIVE_CHAT_MAX_INPUT_TOKENS, profile.qualification_profile.input_tokens)
    return max(0, (tokens - tariff.framing_tokens) // tariff.tokens_per_wire_byte)


def _estimate_synthesis_wire_bytes(
    request: ModelRequest, profile: ReviewedLiveProfile | None = None
) -> int:
    """Exact size of the non-streaming body the adapter sends. DeepSeek has the smallest limit.

    A test compares this with captured adapter bytes. ModelGateway still checks the real body.
    """
    # Only the destination matters here, so any price revision will do.
    profile = profile or PROFILE_REVISIONS["deepseek-flash-nonthinking-2026-12"][0]
    provider, model = profile.destination.cloud_provider, profile.destination.model
    system = None if request.instructions is None else request.instructions.text
    turns = [(message.role, message.content.text) for message in request.messages]
    body: dict[str, object]
    if provider == "gemini":
        # This client sends spaced separators and escapes everything outside ASCII.
        body = {
            "contents": [
                {"parts": [{"text": text}], "role": "user" if role == "user" else "model"}
                for role, text in turns
            ],
            "generationConfig": {
                "maxOutputTokens": LIVE_CHAT_MAX_OUTPUT_TOKENS,
                "responseModalities": ["TEXT"],
            },
        }
        if system is not None:
            body["systemInstruction"] = {"parts": [{"text": system}], "role": "user"}
        return len(json.dumps(body))
    messages = [] if system is None else [{"role": "system", "content": system}]
    messages += [{"role": role, "content": text} for role, text in turns]
    body = {"model": model, "stream": False, "messages": messages}
    if provider == "openai":
        body |= {
            "service_tier": "default",
            "max_completion_tokens": LIVE_CHAT_MAX_OUTPUT_TOKENS,
            "reasoning_effort": "none",
            "store": False,
        }
    else:
        body |= {"max_tokens": LIVE_CHAT_MAX_OUTPUT_TOKENS, "thinking": {"type": "disabled"}}
    return len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _synthesis_context_digest(
    owner: str,
    chat_id: UUID,
    expected_revision: int,
    evidence_id: UUID,
    citation_ids: tuple[str, ...],
    profile: ReviewedLiveProfile,
    question: str,
    context_digest: str,
    request: ModelRequest,
) -> str:
    parts = [
        content_digest(item)
        for item in (
            *((request.instructions,) if request.instructions is not None else ()),
            *(msg.content for msg in request.messages),
        )
    ]
    canonical = json.dumps(
        [
            owner,
            str(chat_id),
            expected_revision,
            str(evidence_id),
            list(citation_ids),
            profile.key,
            str(profile.pricing.revision.id),
            profile.destination.provider,
            profile.destination.model,
            question,
            context_digest,
            parts,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


@dataclass
class _ChatConsent:
    id: UUID
    owner: str
    session: str
    conversation_id: UUID
    expected_revision: int
    profile_key: LiveChatProfileKey
    text: str
    included_message_ids: tuple[UUID, ...]
    context_digest: str
    expires_at: datetime
    include_history: bool = True
    consumed: bool = False


@dataclass(frozen=True)
class _PendingLiveTurn:
    consent: _ChatConsent
    profile: ReviewedLiveProfile
    user_message_id: UUID
    included_message_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class _PendingLocalTurn:
    profile: ReviewedLocalProfile
    user_message_id: UUID
    included_message_ids: tuple[UUID, ...]
    expires_at: datetime
    grant_ref: UUID


@dataclass(frozen=True)
class _PendingDirectTurn:
    profile: ReviewedDirectProfile
    user_message_id: UUID
    included_message_ids: tuple[UUID, ...]
    expires_at: datetime
    grant_ref: UUID


def _profile_label(profile: ReviewedLiveProfile) -> str:
    vendor = {"openai": "OpenAI", "gemini": "Gemini", "deepseek": "DeepSeek"}[
        profile.destination.provider
    ]
    return f"{vendor} · {profile.destination.model}"


def _select_live_history(history: list[Message], text: str) -> tuple[Message, ...]:
    """Select the newest complete prior messages that fit within the bounded input window."""
    eligible = [
        message
        for message in history
        if message.role in {"user", "assistant"}
        and message.disposition == "complete"
        and message.content
    ]
    used = (
        len(text.encode("utf-8"))
        + 256
        + sum(len(item.content.encode("utf-8")) + 64 for item in eligible)
    )
    if len(eligible) > _LIVE_CONTEXT_MAX_PRIOR_MESSAGES or used > _LIVE_CONTEXT_BYTE_BUDGET:
        raise PublicError(
            422,
            "INPUT_LIMIT",
            "Full context exceeds the model limit. Start a new conversation "
            "or explicitly send only this message; no history was dropped.",
        )
    return tuple(eligible)


def _without_planning(history: list[Message]) -> list[Message]:
    """Plan proposals are workflow records. They never re-enter ordinary model context."""
    planning = {
        message.turn_id
        for message in history
        if message.role == "user" and message.content.startswith(PLANNING_MARKER)
    }
    return [message for message in history if message.turn_id not in planning]


def _separate_chat(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:previous|another|different|separate|other|last)\s+(?:chat|conversation|session)s?\b",
            text,
            re.IGNORECASE,
        )
    ) and not re.search(r"\b(?:this|current)\s+(?:chat|conversation|session)\b", text, re.I)


def _direct_history(history: list[Message], text: str) -> tuple[Message, ...]:
    """Only complete exchanges from the same turn can enter the alternating wire format."""
    # Keep unsupported separate-chat retrieval and its disclaimer out of normal context.
    if _separate_chat(text):
        return ()
    pairs: list[tuple[Message, Message]] = []
    used = len(text.encode()) + 256
    for user, reply in reversed(list(zip(history, history[1:], strict=False))):
        if (
            user.role != "user"
            or reply.role != "assistant"
            or user.turn_id != reply.turn_id
            or user.conversation_id != reply.conversation_id
            or user.disposition != "complete"
            or reply.disposition != "complete"
            or not user.content
            or not reply.content
            or reply.linked_task_id is not None
            or _separate_chat(user.content)
        ):
            continue
        cost = len(user.content.encode()) + len(reply.content.encode()) + 128
        if used + cost > _LIVE_CONTEXT_BYTE_BUDGET or len(pairs) >= 15:
            raise PublicError(
                422,
                "INPUT_LIMIT",
                "Full local context exceeds the limit. Start a new conversation; "
                "no history was dropped.",
            )
        pairs.append((user, reply))
        used += cost
    return tuple(message for pair in reversed(pairs) for message in pair)


type Still = Callable[[], bool]


def always() -> bool:
    """The laptop's calls: its sign-in is checked by the HTTP layer."""
    return True


def _session_ended() -> PublicError:
    return PublicError(401, "SESSION_ENDED", "The session ended before the message was accepted.")


def _validate_live_content(messages: tuple[Message, ...], text: str) -> None:
    for item in (*(message.content for message in messages), text):
        classes = classify_chat_text(item)
        if classes & {Classification.SECRET, Classification.SENSITIVE}:
            raise PublicError(
                403,
                "EGRESS_DENIED",
                "Message or conversation history contains restricted credential or sensitive data.",
            )
        if Classification.PERSONAL in classes:
            raise PublicError(
                403,
                "REDACTION_REQUIRED",
                "Message or conversation history contains unredacted personal data.",
            )


def _live_context_digest(
    owner: str,
    chat_id: UUID,
    expected_revision: int,
    profile: ReviewedLiveProfile,
    included: tuple[Message, ...],
    text: str,
    include_history: bool = True,
) -> str:
    history_digests = [
        [
            str(message.id),
            content_digest(
                Content(
                    text=message.content,
                    scope=str(message.id),
                    classes=classify_chat_text(message.content),
                )
            ),
        ]
        for message in included
    ]
    pending_digest = content_digest(
        Content(
            text=text,
            scope="pending-user-message",
            classes=classify_chat_text(text),
        )
    )
    canonical = json.dumps(
        [
            owner,
            str(chat_id),
            expected_revision,
            profile.key,
            str(profile.pricing.revision.id),
            profile.destination.provider,
            profile.destination.model,
            history_digests,
            pending_digest,
            include_history,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


_GATEWAY_ERROR_STATUS: dict[str, EventStatus] = {
    "BUDGET_DENIED": "budget_exhausted",
    "EGRESS_DENIED": "egress_denied",
    "REDACTION_REQUIRED": "egress_denied",
    "PROVIDER_AUTH_FAILED": "provider_auth_failed",
    "CREDENTIAL_UNAVAILABLE": "provider_auth_failed",
    "DEADLINE_EXCEEDED": "timeout",
    "BILLING_UNCERTAIN": "billing_uncertain",
    "RESPONSE_REDACTED": "response_redacted",
    "INCOMPLETE_RESPONSE": "incomplete_response",
    "LOCAL_UNAVAILABLE": "local_unavailable",
    "LOCAL_BUSY": "local_busy",
    "INFERENCE_BUSY": "inference_busy",
    "LOCAL_QUARANTINED": "local_quarantined",
    "LOCAL_ARTIFACT_INVALID": "local_quarantined",
    "LOCAL_ARTIFACT_MISSING": "local_quarantined",
    "LOCAL_ARTIFACT_MODIFIED": "local_quarantined",
    "LOCAL_INFERENCE_FAILED": "local_error",
    "LOCAL_ENDPOINT_DENIED": "local_error",
    "LOCAL_PROXY_DENIED": "local_error",
    "LOCAL_MODEL_DENIED": "local_error",
    "LOCAL_ENV_VIOLATION": "local_error",
    "LOCAL_INFERENCE_DISABLED": "unavailable",
    "LOCAL_NOT_QUALIFIED": "unavailable",
    "DIRECT_TEXT": "egress_denied",
    "PROVIDER_ATTEMPT_FAILED": "provider_error",
    "REDIRECT_DENIED": "provider_error",
    "DESTINATION_DENIED": "provider_error",
    "UNKNOWN_PROPOSAL": "provider_error",
    "INVALID_RESPONSE": "provider_error",
    "USAGE_LIMIT": "provider_error",
    "INPUT_LIMIT": "provider_error",
}


def _gateway_error_status(code: str) -> EventStatus:
    return _GATEWAY_ERROR_STATUS.get(code, "failed")


def _direct_error_status(code: str) -> EventStatus:
    if code in {"LOCAL_QUARANTINED", "DIRECT_CLEANUP_UNCONFIRMED", "DIRECT_MODULE_DRIFT"}:
        return "direct_quarantined"
    if code in {"INPUT_LIMIT", "DIRECT_CONTEXT_LIMIT"}:
        return "direct_context_limit"
    if code in {"LOCAL_ARTIFACT_MISSING", "LOCAL_ARTIFACT_INVALID", "LOCAL_ARTIFACT_MODIFIED"}:
        return "direct_missing"
    if code in {"DIRECT_UNQUALIFIED", "WORKER_ARTIFACT", "LOCAL_NOT_QUALIFIED"}:
        return "direct_unqualified"
    if code in {"DIRECT_HISTORY", "LOCAL_CONTEXT_INVALID", "DIRECT_RECOVERY_FAILED"}:
        return "direct_recovery_failed"
    if code in {"DIRECT_REVOKED", "DIRECT_EXPIRED"}:
        return "direct_revoked"
    if code == "LOCAL_BUSY":
        return "direct_busy"
    if code == "DEADLINE_EXCEEDED":
        return "direct_timeout"
    if code in {"DIRECT_TEXT", "EGRESS_DENIED", "REDACTION_REQUIRED"}:
        return "egress_denied"
    if code in {"LOCAL_INFERENCE_DISABLED", "CI_LIVE_DISABLED"}:
        return "unavailable"
    return "direct_failed"


def unavailable() -> PublicError:
    return PublicError(503, "STORAGE_UNAVAILABLE", "This control is unavailable in this runtime.")


class RuntimeControls(Protocol):
    """Authenticated policy and execution control surface."""

    def approvals(
        self, owner: str, status: ApprovalStatus | None, task: UUID | None, limit: int, offset: int
    ) -> Page[ApprovalView]: ...

    def decision(
        self,
        owner: str,
        approval: UUID,
        request: ApprovalDecision,
        *,
        session: str | None = None,
        still: Still = always,
    ) -> ApprovalView: ...
    def stop(
        self, owner: str, request: StopRequest, *, source: str | None = None
    ) -> StopResponse: ...
    def price_check(self, owner: str, task: UUID, at: datetime) -> RetryAdvice: ...
    def effect_evidence(
        self,
        owner: str,
        task: UUID,
        request: Reconcile,
    ) -> tuple[EffectEvidence, ...]: ...


class InertControls:
    def approvals(
        self, owner: str, status: ApprovalStatus | None, task: UUID | None, limit: int, offset: int
    ) -> Page[ApprovalView]:
        return Page[ApprovalView](items=[], total=0, limit=limit, offset=offset)

    def decision(
        self,
        owner: str,
        approval: UUID,
        request: ApprovalDecision,
        *,
        session: str | None = None,
        still: Still = always,
    ) -> ApprovalView:
        raise PublicError(404, "APPROVAL_NOT_FOUND", "Approval was not found.")

    def stop(self, owner: str, request: StopRequest, *, source: str | None = None) -> StopResponse:
        raise unavailable()

    def price_check(self, owner: str, task: UUID, at: datetime) -> RetryAdvice:
        return RetryAdvice()

    def effect_evidence(
        self,
        owner: str,
        task: UUID,
        request: Reconcile,
    ) -> tuple[EffectEvidence, ...]:
        raise PublicError(409, "EVIDENCE_UNVERIFIED", "Independent evidence is unavailable.")


class ApprovalControls(InertControls):
    def __init__(
        self,
        repository: TaskRepository,
        clock: Callable[[], datetime],
        execution: ExecutionControl | None = None,
        *,
        manager: ApprovalManager | None = None,
        verifier: Executor | None = None,
    ) -> None:
        self._manager = manager or ApprovalManager(repository)
        self._clock = clock
        self._execution = execution or ExecutionControl(
            repository.database, ConversationManager(repository.database), clock
        )
        self._verifier = verifier

    def stop(self, owner: str, request: StopRequest, *, source: str | None = None) -> StopResponse:
        state, count, active, unresolved = self._execution.stop(
            owner,
            activate=request.action == "activate",
            generation=request.expected_generation if request.action == "reset" else None,
            source=source,
        )
        return StopResponse(
            stop_active=state.stop_latched,
            stop_generation=state.generation,
            cancellation_requested_count=count,
            active_local_executions=active,
            unresolved_local_executions=unresolved,
        )

    def approvals(
        self, owner: str, status: ApprovalStatus | None, task: UUID | None, limit: int, offset: int
    ) -> Page[ApprovalView]:
        records, total = self._manager.list(owner, status, task, limit, offset, self._clock())
        items = []
        for record in records:
            try:
                items.append(_approval_view(record))
            except Denied:
                # A legacy or invalid snapshot provides no safe owner preview.
                continue
        return Page[ApprovalView](items=items, total=total, limit=limit, offset=offset)

    def decision(
        self,
        owner: str,
        approval: UUID,
        request: ApprovalDecision,
        *,
        session: str | None = None,
        still: Still = always,
    ) -> ApprovalView:
        """``session`` and ``still`` are the phone's sign-in. The laptop gives neither."""
        try:
            with self._execution.gate.lock:
                self._execution.gate.check()
                if not still():
                    raise _session_ended()
                result = self._manager.decide(
                    owner,
                    approval,
                    request.expected_version,
                    request.fingerprint,
                    request.decision,
                    self._clock(),
                    session=session,
                )
            return _approval_view(result)
        except Denied as denied:
            code = str(denied)
            status, message = {
                "APPROVAL_NOT_FOUND": (404, "Approval was not found."),
                "APPROVAL_EXPIRED": (410, "Approval has expired."),
                "STOP_ACTIVE": (503, "Approval is unavailable while the system is stopped."),
            }.get(code, (409, "Approval no longer matches the current action."))
            raise PublicError(status, code, message) from None

    def effect_evidence(
        self,
        owner: str,
        task: UUID,
        request: Reconcile,
    ) -> tuple[EffectEvidence, ...]:
        verifier = self._verifier
        if verifier is not None:

            def verify(connection: sqlite3.Connection) -> tuple[EffectEvidence, ...]:
                records = TaskRecords(connection)
                stored = records.task(task)
                if stored is None or stored.owner_id != owner:
                    raise NotFound("Task was not found.")
                effects = []
                for attempt in records.open_attempts(task):
                    step = records.step(attempt.step_id)
                    proof = verifier.effect(attempt, step) if step is not None else None
                    if proof is None or proof.outcome != request.asserted_outcome:
                        return ()
                    effects.append(proof)
                return tuple(effects)

            effects = self._execution.db.read(verify)
            if effects and any(proof.reference == request.evidence_ref for proof in effects):
                return effects
        return super().effect_evidence(owner, task, request)


def _approval_view(record: Approval) -> ApprovalView:
    preview = read_snapshot(record)
    reviewed: dict[str, object] = dict(preview.arguments)
    if preview.scope is not None:
        reviewed["scope"] = preview.scope.model_dump(mode="json")
    return ApprovalView(
        approval_id=record.id,
        task_id=record.task_id,
        step_id=record.step_id,
        version=record.step_version,
        tool_id=preview.tool_id,
        tool_version=preview.tool_version,
        risk=preview.risk,
        reviewed_args=reviewed,
        fingerprint=record.fingerprint,
        status=record.status,
        expires_at=record.expires_at,
    )


def _summary(task: Task) -> TaskSummary:
    return TaskSummary(
        task_id=task.id,
        status=task.status,
        version=task.version,
        created_at=task.created_at,
        updated_at=task.updated_at,
        error_code=task.error_code,
    )


def _chat(conversation: Conversation) -> ConversationSummary:
    return ConversationSummary(
        id=conversation.id,
        title=conversation.title,
        state=conversation.status,
        revision=conversation.revision,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _turn(turn: Turn, revision: int) -> TurnView:
    prefix = f"/api/v1/conversations/{turn.conversation_id}/turns/{turn.id}"
    return TurnView(
        turn_id=turn.id,
        user_message_id=turn.user_message_id,
        state=turn.state,
        conversation_revision=revision,
        linked_task_id=turn.linked_task_id,
        events_path=f"{prefix}/events",
    )


def _message(message: Message) -> MessageView:
    return MessageView.model_validate(message.model_dump(include=set(MessageView.model_fields)))


class Services:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        controls: RuntimeControls | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        live_transports: Mapping[Literal["openai", "gemini", "deepseek"], httpx.AsyncBaseTransport]
        | None = None,
        local_transport: httpx.AsyncBaseTransport | None = None,
        local_boundaries: Mapping[str, LocalIsolationBoundary] | None = None,
        local_admission: RuntimeAdmission | None = None,
        direct_runtime: DirectRuntime | None = None,
        indicator_fixture: SyntheticIndicator | None = None,
        computer: ComputerAdapter | None = None,
        computer_settings: Path | None = None,
        workspace_root: Path | None = None,
        tavily_transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
        public_http_transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport]
        | None = None,
        public_resolver: Callable[[str, int], Sequence[str]] | None = None,
        codex_upstream_transport: httpx.BaseTransport | None = None,
        codex_attestation_fn: Callable[..., CodexRuntimeAttestation] | None = None,
    ) -> None:
        self._database = database
        repository = TaskRepository(database)
        self._tasks = TaskManager(repository)
        self._chat = ConversationManager(database)
        self._conversations = ConversationRepository(database)
        self.gate = database.execution_gate
        self.execution = ExecutionControl(database, self._chat, clock)
        policy = Policy()
        self.registry = policy.registry
        fixtures = {"system_health": METADATA, "project_metadata": METADATA}
        if indicator_fixture is None:
            approvals = ApprovalManager(repository, policy)
        else:
            from ai_assistant.tools.desktop_fixture import TOOLS, IndicatorTools

            if (
                settings.app_env != "test"
                or settings.enable_local_inference
                or settings.enable_live_chat
                or settings.enable_live_providers
                or settings.enable_desktop_ipc_probe
                or settings.openai_api_key
                or settings.gemini_api_key
                or settings.deepseek_api_key
                or settings.tavily_api_key
                or database.path is not None
                or controls is not None
            ):
                raise ConfigurationError(
                    "Indicator fixtures require a disposable offline test app."
                )
            indicator = IndicatorTools(database, indicator_fixture, clock)
            policy = Policy(policy.registry.extended(TOOLS))
            self.registry = policy.registry
            approvals = ApprovalManager(repository, policy, evidence=indicator.evidence)
            fixtures.update(indicator.fixtures())
        self.computer: ComputerControl | None = None
        if computer is not None:
            from ai_assistant.computer.contracts import TOOLS as COMPUTER_TOOLS
            from ai_assistant.computer.control import ComputerControl
            from ai_assistant.computer.settings import FILE, SettingsStore
            from ai_assistant.config import resolve_project_paths

            place = computer_settings or (
                None if database.path is None else database.path.with_name(FILE)
            )
            if place is None or indicator_fixture is not None:
                raise ConfigurationError("Computer control needs its own settings file.")
            own = resolve_project_paths(verify_filesystem=False)
            self.computer = ComputerControl(
                database,
                clock,
                computer,
                SettingsStore(place),
                self._busy_for_sleep,
                protected=(
                    workspace_root or Path(WORKSPACE_ROOT),
                    own.project_root,
                    own.credentials_dir,
                    own.models_dir,
                    own.temp_dir,
                ),
            )
            policy = Policy(policy.registry.extended(COMPUTER_TOOLS))
            self.registry = policy.registry
            approvals = ApprovalManager(repository, policy, evidence=self.computer.evidence)
            fixtures.update(self.computer.fixtures())
        executor = Executor(
            database,
            self._tasks,
            policy,
            approvals,
            clock,
            fixtures,
        )
        self.controls = controls or ApprovalControls(
            repository,
            clock,
            self.execution,
            manager=approvals,
            verifier=executor,
        )
        self.worker = Worker(
            database,
            self._tasks,
            approvals,
            executor,
            policy,
            clock,
            phone_live=lambda session: self.phone_live(session),
        )
        # Whether this sign-in of the phone is valid now. Without remote access, none is.
        self.phone_live: Callable[[str], bool] = lambda session: False
        self._worker: asyncio.Task[None] | None = None
        self._desktop_probe: asyncio.Task[None] | None = None
        self._turn_jobs: set[asyncio.Task[TurnView]] = set()
        self._turn_tasks: dict[UUID, asyncio.Task[TurnView]] = {}
        self._turn_errors: OrderedDict[UUID, EventStatus] = OrderedDict()
        self._live_turns: dict[UUID, _PendingLiveTurn] = {}
        self._local_turns: dict[UUID, _PendingLocalTurn] = {}
        self._direct_turns: dict[UUID, _PendingDirectTurn] = {}
        self._consents: dict[UUID, _ChatConsent] = {}
        self._consent_lock = RLock()
        self._live_transports = dict(live_transports) if live_transports is not None else {}
        self._local_transport = local_transport
        self._local_boundaries = dict(local_boundaries) if local_boundaries is not None else {}
        self._local_admission = local_admission
        self._direct_runtime = direct_runtime
        self._workspace_root = workspace_root or Path(WORKSPACE_ROOT)
        self._tavily_transport_factory = tavily_transport_factory
        self._public_http_transport_factory = public_http_transport_factory
        self._public_resolver = public_resolver
        self._tavily_account: TavilyAccountStatus | None = None
        self._research_auths: OrderedDict[UUID, _PendingResearchAuth] = OrderedDict()
        self._research_evidence: OrderedDict[UUID, _StoredResearchEvidence] = OrderedDict()
        self._synthesis_consents: OrderedDict[UUID, _ResearchSynthesisConsent] = OrderedDict()
        self._research_cancels: dict[UUID, Event] = {}
        self._active_research_auths: set[UUID] = set()
        self._active_research_runs: set[_ActiveResearchRun] = set()
        self._lingering_searches: set[UUID] = set()
        self._research_lock = RLock()
        self._searches: set[asyncio.Future[ResearchTurnResponse]] = set()
        self._retrievals: OrderedDict[tuple[str, UUID, str], _Retrieval] = OrderedDict()
        self._account_checks: OrderedDict[tuple[str, str], TavilyUsageView] = OrderedDict()
        self._key_locks = KeyLocks()
        self._deletions: OrderedDict[UUID, _DeletionApproval] = OrderedDict()
        self._deletion_lock = RLock()
        self._settings = settings
        self._clock = clock
        self._intake_lock = RLock()
        self._intakes = RateWindow(30)
        from ai_assistant.coding.workflow import CodingWorkflowManager

        self._coding = CodingWorkflowManager(
            database=database,
            settings=settings,
            project_root=self._coding_project_root(),
            workspace_root=self._workspace_root,
            clock=clock,
            codex_upstream_transport=codex_upstream_transport,
            codex_attestation_fn=codex_attestation_fn,
        )

    @cached_property
    def models(self) -> ModelGateway:
        from ai_assistant.llm.gateway import ModelGateway

        return ModelGateway(
            self._database,
            clock=self._clock,
            protected_credentials=self._settings.protected_credentials(),
        )

    @property
    def live_chat_enabled(self) -> bool:
        return (
            (self._settings.enable_live_chat or self._settings.hybrid_profile is not None)
            and not self._settings.enable_live_providers
            and not self._settings.enable_local_inference
            and not self._settings.ci
            and self._settings.app_env != "ci"
            and not is_ci_environment()
            and self._database.path is not None
        )

    def _direct_available_profiles(self) -> tuple[ReviewedDirectProfile, ...]:
        if (
            (
                self._settings.hybrid_profile is not None
                and not self._settings.hybrid_provider("direct")
            )
            or self._direct_runtime is None
            or self._database.execution_gate.failed
            or self._settings.enable_live_providers
            or (self._settings.enable_live_chat and not self._settings.enable_unified_chat)
            or self._settings.ci
            or self._settings.app_env == "ci"
            or is_ci_environment()
        ):
            return ()
        return self._direct_runtime.available_profiles()

    @property
    def local_chat_enabled(self) -> bool:
        return any(
            self._local_available(get_local_chat_profile(key)) for key in QUALIFIED_LOCAL_CHAT_KEYS
        ) or bool(self._direct_available_profiles())

    def _local_available(self, reviewed: ReviewedLocalProfile) -> bool:
        if not self._local_requested or (
            self._settings.hybrid_profile is not None
            and not self._settings.hybrid_provider("ollama")
        ):
            return False
        if self._settings.app_env == "test" and self._local_transport is not None:
            return True
        if self._local_admission is None or self._local_transport is not None:
            return False
        try:
            # A central owner token exists even in offline mode. Network-only
            # receipts cannot protect it from a same-owner daemon.
            self._local_admission.require_hybrid()
            self._local_admission.require(
                reviewed.profile, self._clock(), manifest=reviewed.manifest_digest
            )
            return True
        except GatewayError:
            return False

    @property
    def _local_requested(self) -> bool:
        return (
            (
                self._settings.local_profile is not None
                or self._settings.enable_unified_chat
                or self._direct_runtime is not None
                or self._settings.hybrid_profile is not None
            )
            and not self._settings.enable_live_providers
            and (not self._settings.enable_live_chat or self._settings.enable_unified_chat)
            and not self._settings.ci
            and self._settings.app_env != "ci"
            and not is_ci_environment()
        )

    def local_chat_profiles(self) -> list[LocalChatProfileView]:
        if self._direct_runtime is not None:
            eval_only = getattr(self._direct_runtime, "evaluation_only", True)
            direct_views = [
                LocalChatProfileView(
                    profile_key=profile.key,
                    provider="direct",
                    model=profile.profile.model,
                    label=profile.label,
                    quantization=profile.quantization,
                    input_tokens=profile.profile.input_tokens,
                    output_tokens=profile.profile.output_tokens,
                    context_tokens=profile.profile.context_tokens,
                    evaluation_only=eval_only,
                )
                for profile in self._direct_available_profiles()
            ]
        else:
            direct_views = []
        return direct_views + [
            LocalChatProfileView(
                profile_key=key,
                provider="ollama",
                model=profile.profile.model,
                label=profile.label,
                quantization=profile.quantization,
                input_tokens=profile.profile.input_tokens,
                output_tokens=profile.profile.output_tokens,
                context_tokens=profile.profile.context_tokens,
            )
            for key in QUALIFIED_LOCAL_CHAT_KEYS
            for profile in (get_local_chat_profile(key),)
            if self._local_available(profile)
        ]

    def local_model_status(self, ready: list[LocalChatProfileView]) -> list[LocalModelStatus]:
        if not self._local_requested:
            return []
        ready_eval = {
            (profile.provider, profile.model) for profile in ready if profile.evaluation_only
        }
        ready_models = {
            (profile.provider, profile.model) for profile in ready if not profile.evaluation_only
        }
        existing = [
            (get_local_chat_profile(key).profile.model, False, "ollama")
            for key in QUALIFIED_LOCAL_CHAT_KEYS
        ]
        candidates: list[tuple[str, bool, str]] = [
            (profile.model, True, "ollama") for profile in LOCAL_SCREENING_PROFILES
        ]
        if self._direct_runtime is not None:
            eval_only = getattr(self._direct_runtime, "evaluation_only", True)
            candidates += [
                (
                    get_direct_chat_profile(key).profile.model,
                    eval_only,
                    "direct",
                )
                for key in DIRECT_EVAL_PROFILE_KEYS
            ]
        inventory = default_model_store()
        views = []
        for model, candidate, provider in (*existing, *candidates):
            view = LocalModelStatus(
                model=model,
                provider=cast(Literal["direct", "ollama"], provider),
                candidate=candidate,
                state="not_observed",
            )
            if (provider, model) in ready_eval:
                view.state = "evaluation_ready"
            elif (provider, model) in ready_models:
                view.state = "fixture" if self._local_transport is not None else "ready"
            elif inventory is not None:
                try:
                    inspect_inventory(inventory, model)
                    view.state = "installed_unqualified"
                except GatewayError as error:
                    if str(error) != "LOCAL_ARTIFACT_MISSING":
                        view.state = "unavailable"
            views.append(view)
        return views

    def _local_settings(self, profile: LocalProfile) -> Settings:
        if not self._settings.enable_unified_chat and self._settings.local_profile == profile:
            return self._settings
        return load_local_ollama_settings(
            profile=profile,
            database_url=self._settings.database_url,
            local_api_token=self._settings.local_api_token.get_secret_value(),
            app_env="test" if self._settings.app_env == "test" else "local",
        )

    def live_chat_profiles(self) -> list[LiveChatProfileView]:
        if not self.live_chat_enabled:
            return []
        now = self._clock()
        views: list[LiveChatProfileView] = []
        for key in QUALIFIED_LIVE_CHAT_KEYS:
            profile = get_live_chat_profile(key, now)
            provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
            if not self._settings.has_live_chat_provider(provider):
                continue
            try:
                profile.pricing.effective(profile.destination, now)
            except GatewayError:
                continue
            views.append(
                LiveChatProfileView(
                    profile_key=key,
                    provider=provider,
                    model=profile.destination.model,
                    label=_profile_label(profile),
                    input_tokens=min(
                        LIVE_CHAT_MAX_INPUT_TOKENS, profile.qualification_profile.input_tokens
                    ),
                    output_tokens=LIVE_CHAT_MAX_OUTPUT_TOKENS,
                    max_reservation_micro_usd=profile.pricing.tariff.bound(
                        min(LIVE_CHAT_MAX_INPUT_TOKENS, profile.qualification_profile.input_tokens),
                        LIVE_CHAT_MAX_OUTPUT_TOKENS,
                    ),
                )
            )
        return views

    def _configured_live_keys(self) -> list[LiveChatProfileKey]:
        return [
            key
            for key in QUALIFIED_LIVE_CHAT_KEYS
            if self._settings.has_live_chat_provider(
                PROFILE_REVISIONS[key][0].destination.cloud_provider
            )
        ]

    def price_warnings(self) -> list[PriceWarning]:
        """Usable cloud models whose last reviewed price ends soon or has ended."""
        if not self.live_chat_enabled:
            return []
        now = self._clock()
        warnings: list[PriceWarning] = []
        for key in self._configured_live_keys():
            remaining = price_reviewed_until(key) - now
            if remaining > PRICE_WARNING_PERIOD:
                continue
            destination = PROFILE_REVISIONS[key][0].destination
            warnings.append(
                PriceWarning(
                    profile_key=key,
                    provider=destination.cloud_provider,
                    model=destination.model,
                    expires_at=price_reviewed_until(key),
                    expired=remaining <= timedelta(0),
                )
            )
        return warnings

    def provider_capabilities(self) -> list[ProviderCapability]:
        """Independent capability states; configuration never implies commissioning."""
        local = {item.profile_key: item for item in self.local_chat_profiles()}
        capabilities: list[ProviderCapability] = []
        detected = {
            (item.provider, item.model)
            for item in self.local_model_status(list(local.values()))
            if item.state == "installed_unqualified"
        }
        for key in (*DIRECT_EVAL_PROFILE_KEYS, *QUALIFIED_LOCAL_CHAT_KEYS):
            provider = "direct" if is_direct_chat_profile(key) else "ollama"
            view = local.get(key)
            model = (
                get_direct_chat_profile(key)
                if provider == "direct"
                else get_local_chat_profile(key)
            ).profile.model
            capabilities.append(
                ProviderCapability(
                    provider=provider,
                    profile_key=key,
                    model=model,
                    state=("evaluation_only" if view.evaluation_only else "commissioned")
                    if view
                    else "detected"
                    if (provider, model) in detected
                    else "blocked",
                    eligible=view is not None,
                    reason=None
                    if view
                    else (
                        "DIRECT_NOT_COMMISSIONED"
                        if provider == "direct"
                        else "LOCAL_PROCESS_ISOLATION_UNVERIFIED"
                    ),
                )
            )
        for cloud_key in QUALIFIED_LIVE_CHAT_KEYS:
            profile = get_live_chat_profile(cloud_key, self._clock())
            configured = valid_live_api_key(
                self._settings._cloud_credential(profile.destination.cloud_provider)
            )
            eligible = any(item.profile_key == cloud_key for item in self.live_chat_profiles())
            capabilities.append(
                ProviderCapability(
                    provider=profile.destination.provider,
                    profile_key=cloud_key,
                    model=profile.destination.model,
                    state="configured" if configured else "blocked",
                    eligible=eligible,
                    reason=None if eligible else "CLOUD_NOT_AUTHORIZED_OR_CONFIGURED",
                )
            )
        return capabilities

    def _route_request(self, request: ModelRequest, destination: Destination) -> None:
        local_profile = next(
            (
                view
                for view in self.local_chat_profiles()
                if (view.provider, view.model) == (destination.provider, destination.model)
            ),
            None,
        )
        candidate: Candidate
        if destination.provider == "ollama" and local_profile is not None:
            profile = get_local_chat_profile(local_profile.profile_key).profile
            candidate = Candidate(
                destination,
                True,
                False,
                False,
                LocalEvidence(profile, True, True, True, True, True),
                profile,
            )
        else:
            candidate = Candidate(
                destination,
                local_profile is not None
                if destination.provider == "direct"
                else self._settings.has_live_chat_provider(destination.cloud_provider),
                False,
                False,
                direct_verified=local_profile is not None,
            )
        cloud = destination.provider in {"openai", "gemini", "deepseek"}
        result = route(
            request,
            local=None if cloud else candidate,
            cloud=candidate if cloud else None,
            authorized_cloud=destination if cloud else None,
            selected=destination,
        )
        if result.kind != "model" or result.model != destination:
            raise GatewayError("PROVIDER_UNAVAILABLE")

    def reconcile_startup(self) -> None:
        now = self._clock()
        self._coding.recover()
        self._tasks.reconcile_startup(now)
        self._chat.reconcile_startup(now)
        if self.computer is not None:
            self.computer.settle()
        if self.live_chat_enabled:
            # Later revisions are stored too, so a changeover needs no restart.
            rates = [
                revision
                for key in self._configured_live_keys()
                for revision in (item.pricing.revision for item in PROFILE_REVISIONS[key])
                if revision.effective_until > now
            ]
            if rates:

                def ensure_rates(store: LedgerRecords) -> None:
                    for rate in rates:
                        store.ensure_rate(rate)

                Ledger(self._database).write(ensure_rates)

    def start(self) -> None:
        self._worker = asyncio.create_task(self.worker.run(), name="assistant-worker")
        if self._settings.enable_desktop_ipc_probe and self._database.path is None:
            from ai_assistant.desktop.supervisor import DesktopSupervisor

            self._desktop_probe = asyncio.create_task(
                DesktopSupervisor(self._database).probe(), name="desktop-ipc-probe"
            )

    def _busy_for_sleep(self) -> Busy:
        """Work that only this process knows about. The rest is read from the database."""
        from ai_assistant.computer.control import Busy

        # The caller holds the gate, so this only looks and takes no second lock.
        running = []
        if self._active_research_runs or self._lingering_searches:
            running.append("web research")
        if self._coding.busy():
            running.append("coding run")
        if self.gate.local_slot.locked() or self._turn_jobs:
            running.append("a model answer")
        return Busy(tuple(running))

    def lingering_research_count(self) -> int:
        """Number of stopped research worker threads that have not exited yet."""
        with self._research_lock:
            return len(self._lingering_searches)

    def _signal_research_stop(self, run: _ActiveResearchRun) -> None:
        run.cancel.set()
        try:
            run.loop.call_soon_threadsafe(run.stop_wake.set)
        except RuntimeError:
            pass

    def _apply_research_credits(
        self,
        run: _ActiveResearchRun,
        *,
        force_uncertain: bool = False,
        allow_abandoned: bool = False,
    ) -> TavilyUsageView | None:
        with self._research_lock:
            if run.credits_applied:
                return (
                    _tavily_usage_view(self._tavily_account)
                    if self._tavily_account is not None
                    else None
                )
            run.credits_applied = True
            lease = run.lease
            if lease is None:
                return (
                    _tavily_usage_view(self._tavily_account)
                    if self._tavily_account is not None
                    else None
                )
            snap = lease.abandon_and_summarize() if force_uncertain else lease.summary()
            view: TavilyUsageView | None = None
            if self._tavily_account is not None:
                current_acct = self._tavily_account
                updated_usage = current_acct.plan_usage + snap.credits_consumed
                updated_remaining = max(
                    0,
                    current_acct.remaining_credits - snap.credits_consumed - snap.credits_uncertain,
                )
                self._tavily_account = current_acct.model_copy(
                    update={
                        "plan_usage": updated_usage,
                        "key_usage": current_acct.key_usage + snap.credits_consumed,
                        "remaining_credits": updated_remaining,
                    }
                )
                view = _tavily_usage_view(self._tavily_account)
        try:
            lease.record_completion(clock=self._clock, allow_abandoned=allow_abandoned)
        except (DatabaseError, sqlite3.Error):
            pass
        return view

    def _abandon_research_run(self, run: _ActiveResearchRun) -> None:
        """Finalize a stopped search whose thread did not exit within the stop grace time."""
        with run.commit_lock:
            with self._research_lock:
                if run.finished or run.abandoned:
                    return
                run.abandoned = True
                run.cancel.set()
                self._research_auths.pop(run.approval_ref, None)
                if run.turn is not None:
                    self._research_cancels.pop(run.turn.id, None)
                self._lingering_searches.add(run.run_id)
                turn = run.turn
            self._apply_research_credits(run, force_uncertain=True, allow_abandoned=True)
            now = self._clock().astimezone(UTC)
            refs = (
                f"grace_seconds:{RESEARCH_STOP_GRACE_SECONDS}",
                f"approval_ref:{run.approval_ref}",
                f"turn_id:{turn.id if turn is not None else 'none'}",
            )
            try:
                self._database.write(
                    lambda conn: TaskRecords(conn).append_audit(
                        AuditEntry(
                            actor=run.owner,
                            event_code="live_research_still_running",
                            request_id=str(run.approval_ref),
                            evidence_refs=refs,
                            occurred_at=now,
                        )
                    )
                )
            except (DatabaseError, sqlite3.Error):
                pass
            if turn is not None and not run.turn_closed:
                run.turn_closed = True
                try:
                    self._close_queued_research_turn(
                        run.owner,
                        run.chat_id,
                        turn,
                        "INTERRUPTED",
                        "Public research cancelled.",
                    )
                except (DatabaseError, sqlite3.Error):
                    pass

    def cancel_turn(self, turn_id: UUID) -> None:
        with self._research_lock:
            cancel_event = self._research_cancels.get(turn_id)
            if cancel_event is not None:
                cancel_event.set()
            matching_runs = [
                run for run in self._active_research_runs if run.turn and run.turn.id == turn_id
            ]
        for run in matching_runs:
            self._signal_research_stop(run)
        with self.gate.lock:
            if self.gate.is_stopping(turn_id):
                return
            task = self._turn_tasks.get(turn_id)
            if task is not None and not task.done() and not task.cancelling():
                task.cancel()

    def cancel_active_turns(self) -> None:
        self._coding.cancel_all()
        with self._research_lock:
            for cancel_event in tuple(self._research_cancels.values()):
                cancel_event.set()
            active_runs = tuple(self._active_research_runs)
            self._research_evidence.clear()
            self._synthesis_consents.clear()
        for run in active_runs:
            self._signal_research_stop(run)
        self.drop_phone_approvals(lambda session: False)
        for task in tuple(self._turn_tasks.values()):
            if not task.done():
                task.cancel()

    def drop_phone_approvals(self, live: Callable[[str], bool]) -> None:
        """Delete what an ended sign-in of the phone approved but did not use. Memory only."""

        def ended(session: str) -> bool:
            return session.startswith("phone:") and not live(session)

        with self._research_lock:
            for reference, held in tuple(self._research_auths.items()):
                if ended(held.session):
                    del self._research_auths[reference]
            for identifier, granted in tuple(self._synthesis_consents.items()):
                if ended(granted.session):
                    del self._synthesis_consents[identifier]
        with self._consent_lock:
            for key, consent in tuple(self._consents.items()):
                if ended(consent.session):
                    del self._consents[key]

    def has_live_turn(self, turn_id: UUID) -> bool:
        return turn_id in self._live_turns

    def has_local_turn(self, turn_id: UUID) -> bool:
        return turn_id in self._local_turns

    def has_direct_turn(self, turn_id: UUID) -> bool:
        return turn_id in self._direct_turns

    def _record_turn_error(self, turn_id: UUID, status: EventStatus) -> None:
        self._turn_errors[turn_id] = status
        self._turn_errors.move_to_end(turn_id)
        while len(self._turn_errors) > 256:
            self._turn_errors.popitem(last=False)

    def turn_error_status(self, turn_id: UUID) -> EventStatus:
        return self._turn_errors.get(turn_id, "failed")

    async def shutdown(self) -> None:
        with self.gate.lock:
            self.gate.closing = True
            self.gate.signal()
        self.cancel_active_turns()
        await asyncio.gather(*self._turn_jobs, return_exceptions=True)
        pending_searches = tuple(self._searches)
        if pending_searches:
            await asyncio.wait(pending_searches, timeout=RESEARCH_STOP_GRACE_SECONDS)
        with self._research_lock:
            remaining_runs = tuple(self._active_research_runs)
        for run in remaining_runs:
            self._abandon_research_run(run)
        await asyncio.gather(
            *(held.work for held in self._retrievals.values()), return_exceptions=True
        )
        await self._coding.shutdown()
        if self._desktop_probe is not None:
            await asyncio.gather(self._desktop_probe, return_exceptions=True)
        if self._worker is not None:
            await self._worker

    def submit_task(
        self,
        owner: str,
        body: TaskRequest,
        key: str | None,
        *,
        session: str | None = None,
        still: Still = always,
    ) -> tuple[TaskSummary, bool]:
        with self._intake_lock:
            now = self._clock()
            delay = self._intakes.retry_after(now.timestamp())
            if not still():
                raise _session_ended()
            try:
                task, replay = self._tasks.submit(
                    owner,
                    TaskIntake(**body.model_dump(), idempotency_key=key),
                    IntakeAdmission(
                        deadline=now + timedelta(minutes=10),
                        route_available=body.routing_profile in {None, "offline"},
                        rate_available=not delay,
                        session=session,
                    ),
                    now,
                )
            except IllegalTransition as exc:
                if delay:
                    raise rate_limited(delay) from exc
                raise
            if not replay:
                self._intakes.consume(now.timestamp())
            return _summary(task), replay

    def tasks(
        self,
        owner: str,
        status: TaskStatus | None,
        limit: int,
        offset: int,
    ) -> Page[TaskSummary]:
        def read(connection: sqlite3.Connection) -> Page[TaskSummary]:
            predicate = "owner_id = ? AND (? IS NULL OR status = ?)"
            args = (owner, status, status)
            total = connection.execute(
                f"SELECT COUNT(*) FROM tasks WHERE {predicate}", args
            ).fetchone()
            rows = connection.execute(
                f"SELECT id, status, version, created_at, updated_at, error_code FROM tasks "
                f"WHERE {predicate} ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                (*args, limit, offset),
            )
            return Page[TaskSummary](
                items=[
                    TaskSummary.model_validate({**dict(row), "task_id": row["id"]}) for row in rows
                ],
                total=int(total[0]),
                limit=limit,
                offset=offset,
            )

        return self._database.read(read)

    def task(self, owner: str, task_id: UUID) -> TaskDetail:
        task, steps = self._tasks.detail(owner, task_id)
        return self._detail(task, steps)

    def _detail(self, task: Task, steps: list[Step]) -> TaskDetail:
        def read(connection: sqlite3.Connection) -> int:
            total = connection.execute(
                "SELECT COALESCE(SUM(u.charge),0) FROM model_usage u "
                "JOIN budget_reservations r ON r.id=u.reservation_id WHERE r.task_id=?",
                (str(task.id),),
            ).fetchone()
            return int(total[0])

        question = task.evidence.get("question_id")
        pending = self.approvals(task.owner_id, "PENDING", task.id, 100, 0)
        return TaskDetail(
            **_summary(task).model_dump(),
            steps=[
                StepSummary(
                    step_id=step.id,
                    ordinal=step.ordinal,
                    tool_id=step.tool_id,
                    status=step.status,
                    outcome=step.outcome,
                )
                for step in steps
            ],
            pending_approval_ids=[approval.approval_id for approval in pending.items],
            verifier_outcome_code=next(
                (step.outcome for step in reversed(steps) if step.outcome is not None), None
            ),
            cancellation_status=(
                "requested"
                if task.status == "CANCEL_REQUESTED"
                else "quiesced"
                if task.status == "CANCELLED"
                else "uncertain"
                if task.status == "UNKNOWN_OUTCOME" and task.cancellation_at
                else "none"
            ),
            input_question=InputQuestion(
                question_id=UUID(question), text="The task needs your input."
            )
            if isinstance(question, str) and task.status == "NEEDS_USER_INPUT"
            else None,
            usage_micro_usd=self._database.read(read),
        )

    def cancel(self, owner: str, task: UUID, *, still: Still = always) -> TaskDetail:
        def check() -> None:
            if not still():
                raise _session_ended()

        snapshot = self.execution.cancel(owner, task, check=check)
        _, steps = self._tasks.detail(owner, task)
        return self._detail(snapshot, steps)

    def resume(
        self,
        owner: str,
        task_id: UUID,
        request: ResumeRequest,
        *,
        session: str | None = None,
        still: Still = always,
    ) -> TaskDetail:
        task, _ = self._tasks.detail(owner, task_id)
        now = self._clock()
        if task.version != request.expected_version:
            raise StaleVersion("Task version has changed.")
        if isinstance(request, Reconcile):
            if task.status != "UNKNOWN_OUTCOME":
                raise IllegalTransition("Task has no uncertain outcome.")
            proofs = self.controls.effect_evidence(owner, task_id, request)
            if any(proof.outcome != request.asserted_outcome for proof in proofs):
                raise PublicError(
                    409, "EVIDENCE_UNVERIFIED", "Evidence does not match the outcome."
                )
            self._tasks.reconcile_unknown(owner, task_id, request.expected_version, proofs, now)
        else:
            if isinstance(request, Answer):
                action: OwnerAnswer | RetryAdvice = OwnerAnswer(
                    question_id=request.question_id, answer=request.answer
                )
            elif task.status == "INTERRUPTED":
                checkpoint = task.evidence.get("safe_checkpoint_ref")
                action = RetryAdvice(
                    safe_checkpoint_ref=checkpoint if isinstance(checkpoint, str) else None
                )
            else:
                action = self.controls.price_check(owner, task_id, now)
            if not still():
                raise _session_ended()
            self._tasks.resume(
                owner, task_id, request.expected_version, action, now, session=session
            )
        return self.task(owner, task_id)

    def audit(self, owner: str, task: UUID, limit: int, offset: int) -> Page[AuditView]:
        def read(connection: sqlite3.Connection) -> Page[AuditView]:
            stored = TaskRecords(connection).task(task)
            if stored is None or stored.owner_id != owner:
                raise NotFound("Task was not found.")
            total = connection.execute(
                "SELECT COUNT(*) FROM audit_events WHERE task_id=?", (str(task),)
            ).fetchone()
            rows = connection.execute(
                "SELECT sequence, occurred_at, actor, event_code, step_id FROM audit_events "
                "WHERE task_id=? ORDER BY sequence LIMIT ? OFFSET ?",
                (str(task), limit, offset),
            )
            return Page[AuditView](
                items=[
                    AuditView(
                        sequence=row["sequence"],
                        timestamp=row["occurred_at"],
                        actor=row["actor"],
                        event_code=row["event_code"],
                        step_id=row["step_id"],
                        outcome_code=None,
                    )
                    for row in rows
                ],
                total=int(total[0]),
                limit=limit,
                offset=offset,
            )

        return self._database.read(read)

    def status(self) -> SystemStatus:
        month = self._clock().astimezone(UTC).strftime("%Y-%m")
        active = self.gate.count()
        live_enabled = self.live_chat_enabled
        profiles = self.live_chat_profiles()
        price_warnings = self.price_warnings()
        local_enabled = self.local_chat_enabled
        local_profiles = self.local_chat_profiles()
        local_models = self.local_model_status(local_profiles)
        local_service: Literal["not_checked", "reachable", "unavailable"] = "not_checked"
        if (
            self._local_requested
            and self._direct_runtime is None
            and self._settings.app_env == "local"
        ):
            local_service = "reachable" if loopback_service_reachable() else "unavailable"

        def read(connection: sqlite3.Connection) -> SystemStatus:
            state = TaskRecords(connection).controls()
            balance = LedgerRecords(connection).balance(month)
            queued = connection.execute("SELECT COUNT(*) FROM tasks WHERE status='QUEUED'")
            budget_status: Literal["ok", "advisory", "warning", "exhausted", "disabled"]
            if not live_enabled:
                budget_status = "disabled"
            elif balance.available == 0 or state.billing_review_pending or state.restore_pending:
                budget_status = "exhausted"
            elif balance.settled + balance.held >= int(OPERATIONAL_CEILING * 0.85):
                budget_status = "warning"
            elif balance.settled + balance.held >= int(OPERATIONAL_CEILING * 0.70):
                budget_status = "advisory"
            else:
                budget_status = "ok"
            return SystemStatus(
                stop_active=state.stop_latched,
                stop_generation=state.generation,
                active_local_executions=active,
                unresolved_local_executions=unresolved_local(connection),
                queued_tasks=int(queued.fetchone()[0]),
                month_utc=month,
                settled_micro_usd=balance.settled,
                held_micro_usd=balance.held,
                available_micro_usd=balance.available,
                budget_status=budget_status,
                configured_providers={
                    "mock": self.mock,
                    "ollama": any(p.provider == "ollama" for p in local_profiles),
                    "direct": bool(self._direct_available_profiles()),
                    "openai": valid_live_api_key(self._settings.openai_api_key),
                    "gemini": valid_live_api_key(self._settings.gemini_api_key),
                    "deepseek": valid_live_api_key(self._settings.deepseek_api_key),
                },
                live_chat_enabled=live_enabled,
                live_chat_profiles=profiles,
                price_warnings=price_warnings,
                local_chat_enabled=local_enabled,
                local_chat_profiles=local_profiles,
                local_models=local_models,
                local_service=local_service,
                explicit_model_selection=self._settings.enable_unified_chat,
                local_provider_requested=self._local_requested,
                cloud_provider_requested=self._settings.enable_live_chat
                or self._settings.hybrid_profile is not None,
                inference_busy=self.gate.local_slot.locked(),
                provider_capabilities=self.provider_capabilities(),
                workspace_retrieval_enabled=self._workspace_root.is_dir(),
                public_research_configured=self._public_research_configured(),
                tavily_account=(
                    _tavily_usage_view(self._tavily_account)
                    if self._tavily_account is not None
                    else None
                ),
            )

        return self._database.read(read)

    def _public_research_configured(self) -> bool:
        return (
            valid_tavily_api_key(self._settings.tavily_api_key)
            and not self._settings.ci
            and self._settings.app_env != "ci"
            and not is_ci_environment()
            and (self._database.path is not None or self._tavily_transport_factory is not None)
        )

    @staticmethod
    def _stop_generation(connection: sqlite3.Connection) -> int:
        """Refuses while the laptop is stopped. Each stop and each reset changes this number."""
        control = TaskRecords(connection).controls()
        if control.stop_latched or control.restore_pending:
            raise StopActive("Emergency Stop is active.")
        return control.generation

    def _check_not_stopped(self) -> int:
        self.gate.check()
        return self._database.read(self._stop_generation)

    def _close_queued_research_turn(
        self,
        owner: str,
        chat_id: UUID,
        turn: Turn,
        state: Literal["INTERRUPTED", "FAILED"],
        message_text: str | None = None,
    ) -> int:
        try:
            current = self._conversations.get(owner, chat_id)
            live_turn = self._database.read(
                lambda conn: ConversationRepository.turn_in(conn, chat_id, turn.id)
            )
            if live_turn is None or live_turn.state in {"COMPLETED", "INTERRUPTED", "FAILED"}:
                return current.revision
            now = self._clock()
            msg: Message | None = None
            if message_text is not None:
                msg = Message(
                    id=uuid4(),
                    conversation_id=chat_id,
                    turn_id=live_turn.id,
                    sequence=current.next_sequence,
                    role="assistant",
                    content=message_text[:16384],
                    created_at=now,
                    disposition="complete" if state == "INTERRUPTED" else "failed",
                    provider="mock",
                    model="fixture",
                )
            updated = live_turn.model_copy(
                update={"state": state, "started_at": live_turn.started_at or now, "ended_at": now}
            )
            self._conversations.save_turn(
                owner,
                updated,
                expected_state=live_turn.state,
                revision=current.revision,
                at=now,
                message=msg,
            )
            return current.revision + 1
        except (Conflict, sqlite3.Error):
            return self._conversations.get(owner, chat_id).revision

    def verify_tavily_account(
        self, owner: str, *, key: str | None = None, still: Still = always
    ) -> TavilyUsageView:
        if key is None:
            return self._check_tavily_account(owner, still)
        with self._key_locks.hold(("account", owner, key)):
            with self._research_lock:
                known = self._account_checks.get((owner, key))
            if known is None:
                known = self._check_tavily_account(owner, still)
                with self._research_lock:
                    self._account_checks[owner, key] = known
                    while len(self._account_checks) > _REPEAT_CAPACITY:
                        self._account_checks.popitem(last=False)
            return known

    def _check_tavily_account(self, owner: str, still: Still) -> TavilyUsageView:
        generation = self._check_not_stopped()
        if not self._public_research_configured():
            raise PublicError(
                403,
                "RESEARCH_UNAVAILABLE",
                "Public web research is not configured in this runtime.",
            )
        if not still():
            raise _session_ended()
        result = verify_tavily_free_tier_account(
            self._settings.tavily_api_key,
            required_credits=1,
            resolver=self._public_resolver,
            transport_factory=self._tavily_transport_factory,
            clock=self._clock,
        )
        entry = AuditEntry(
            actor=owner,
            event_code="tavily_account_verified",
            request_id=str(uuid4()),
            evidence_refs=(
                f"plan:{result.plan[:32]}",
                f"remaining:{result.remaining_credits}",
                f"paygo_limit:{result.paygo_limit}",
                f"paygo_usage:{result.paygo_usage}",
                f"eligible:{int(result.free_tier_eligible)}",
            ),
            occurred_at=self._clock().astimezone(UTC),
        )

        def save(connection: sqlite3.Connection) -> None:
            if self._stop_generation(connection) != generation:
                raise PublicError(
                    409,
                    "TAVILY_VERIFICATION_REQUIRED",
                    "Emergency Stop was used during the check. Check the account again.",
                )
            TaskRecords(connection).append_audit(entry)

        # Emergency Stop takes this lock too. So it comes before the check, or after the storing.
        with self.gate.lock:
            self.gate.check()
            self._database.write(save)
            with self._research_lock:
                self._tavily_account = result
        return _tavily_usage_view(result)

    def guard_workflow_input(self, value: str) -> None:
        reject_secret(value, secret_values(self._settings.protected_credentials()))

    def inspect_workspace(self, query: RetrievalQuery, cancel: Event) -> RetrievalBundle:
        secrets = secret_values(self._settings.protected_credentials())
        retrieval = RetrievalOrchestrator(
            self._database,
            self.models,
            (WorkspaceTextSource(self._workspace_root),),
            clock=self._clock,
            secrets=secrets,
        )
        bundle = retrieval.retrieve(query, cancel=cancel)
        verify_bundle(bundle, configured_secrets=secrets)
        return bundle

    async def run_workspace_retrieval(
        self,
        owner: str,
        chat_id: UUID,
        body: WorkspaceRetrieveRequest,
        *,
        key: str | None = None,
        still: Still = always,
    ) -> RetrievalTurnResponse:
        if key is None:
            return await self._retrieve_workspace(
                owner, chat_id, body, f"retrieve:{uuid4()}", still
            )
        self._database.read(lambda c: self._conversation(c, owner, chat_id))
        slot = (owner, chat_id, key)
        digest = request_digest(body.model_dump(mode="json"))
        with self._research_lock:
            held = self._retrievals.get(slot)
            if held is None:
                name = f"retrieve:{request_digest(key)[:48]}:"
                turn_key = name + digest[:48]
                self._refuse_answered_retrieval(chat_id, name, turn_key)
                work = asyncio.create_task(
                    self._retrieve_workspace(owner, chat_id, body, turn_key, still)
                )
                held = self._retrievals[slot] = _Retrieval(chat_id, digest, work)
                work.add_done_callback(lambda done: self._settle_retrieval(slot, done))
        if held.digest != digest:
            raise IdempotencyConflict("This key belongs to a different search.")
        # A lost connection must not stop the search that a retry will ask for.
        return await asyncio.shield(held.work)

    def _refuse_answered_retrieval(self, chat_id: UUID, name: str, turn_key: str) -> None:
        """After a restart only the chat text is left, not the citations. Never search again."""
        rows = self._database.read(
            lambda connection: connection.execute(
                "SELECT request_key, state FROM conversation_turns WHERE conversation_id = ? "
                "AND substr(request_key, 1, ?) = ?",
                (str(chat_id), len(name), name),
            ).fetchall()
        )
        if any(row[0] != turn_key for row in rows):
            raise IdempotencyConflict("This key belongs to a different search.")
        if rows:
            raise PublicError(
                409,
                "REQUEST_ALREADY_PROCESSED",
                "This search was already done. Reload the chat to see its result."
                if rows[0]["state"] == "COMPLETED"
                else "This search did not finish. Reload the chat, then search again.",
            )

    def _settle_retrieval(
        self, slot: tuple[str, UUID, str], work: asyncio.Task[RetrievalTurnResponse]
    ) -> None:
        failed = work.cancelled() or work.exception() is not None
        with self._research_lock:
            held = self._retrievals.get(slot)
            if failed and held is not None and held.work is work:
                del self._retrievals[slot]  # A failure is not a result.
            finished = [k for k, v in self._retrievals.items() if v.work.done()]
            for old in finished[: max(0, len(self._retrievals) - _REPEAT_CAPACITY)]:
                del self._retrievals[old]

    async def _retrieve_workspace(
        self,
        owner: str,
        chat_id: UUID,
        body: WorkspaceRetrieveRequest,
        turn_key: str,
        still: Still,
    ) -> RetrievalTurnResponse:
        self._check_not_stopped()
        if body.subpath is not None:
            try:
                relative_path(body.subpath)
            except Denied:
                raise RetrievalError("RETRIEVAL_PATH_DENIED") from None
        if not self._workspace_root.is_dir():
            raise RetrievalError("RETRIEVAL_UNAVAILABLE")

        now = self._clock()
        self._database.read(lambda c: self._conversation(c, owner, chat_id))
        if not still():
            raise _session_ended()
        turn = self._conversations.queue_turn(
            TurnIntake(
                owner_id=owner,
                conversation_id=chat_id,
                expected_revision=body.expected_revision,
                mode="conversation",
                content=f"[Workspace Retrieval] {body.query}",
                request_key=turn_key,
                received_at=now,
            )
        )
        cancel = Event()
        with self._research_lock:
            self._research_cancels[turn.id] = cancel
        secrets = secret_values(self._settings.protected_credentials())
        try:
            source = WorkspaceTextSource(self._workspace_root)
            orchestrator = RetrievalOrchestrator(
                self._database,
                self.models,
                (source,),
                clock=self._clock,
                secrets=secrets,
            )
            r_query = RetrievalQuery(
                text=body.query,
                owner=owner,
                subject=turn.id,
                source_kinds=("workspace_text",),
                subpath=body.subpath,
                limits=RetrievalLimits(max_results=body.max_results),
            )
            mock_dest = Destination(provider="mock", model="fixture")
            mock_candidate = Candidate(mock_dest, True, False, False)
            answer = await orchestrator.answer(
                r_query,
                selected=mock_dest,
                local=mock_candidate,
                cancel=cancel,
            )
            excerpt_texts = _excerpts_by_sha(answer.excerpts)
            display_text = _format_grounded_message(
                answer.status,
                answer.text,
                answer.citations,
                mode_label="Workspace document retrieval",
                secrets=secrets,
                excerpt_texts=excerpt_texts,
            )
            current = self._conversations.get(owner, chat_id)
            done_at = self._clock()
            reply_msg = Message(
                id=uuid4(),
                conversation_id=chat_id,
                turn_id=turn.id,
                sequence=current.next_sequence,
                role="assistant",
                content=display_text,
                created_at=done_at,
                disposition="complete",
                provider=answer.provider or "mock",
                model=answer.model or "fixture",
            )
            completed_turn = turn.model_copy(
                update={"state": "COMPLETED", "started_at": now, "ended_at": done_at}
            )
            self._conversations.save_turn(
                owner,
                completed_turn,
                expected_state=turn.state,
                revision=current.revision,
                at=done_at,
                message=reply_msg,
            )
            evidence_id: UUID | None = None
            if answer.status == "answered" and answer.excerpts:
                evidence_id = self._store_research_evidence(
                    owner=owner,
                    chat_id=chat_id,
                    query_text=body.query,
                    citations=answer.citations,
                    excerpts=answer.excerpts,
                )
            final_rev = current.revision + 1
            return RetrievalTurnResponse(
                turn_id=turn.id,
                conversation_revision=final_rev,
                status=answer.status,
                text=display_text,
                provider=answer.provider,
                model=answer.model,
                citations=[_citation_view(c, excerpt_texts) for c in answer.citations],
                evidence_id=evidence_id,
                context_digest=answer.context_digest,
                injection_signals_observed=answer.injection_signals_observed,
            )
        except (RetrievalError, GatewayError, StopActive, asyncio.CancelledError) as exc:
            interrupted = isinstance(exc, (StopActive, asyncio.CancelledError)) or (
                isinstance(exc, RetrievalError) and str(exc) == "RETRIEVAL_CANCELLED"
            )
            self._close_queued_research_turn(
                owner,
                chat_id,
                turn,
                "INTERRUPTED" if interrupted else "FAILED",
                "Workspace retrieval cancelled." if interrupted else None,
            )
            raise
        except Exception:
            self._close_queued_research_turn(owner, chat_id, turn, "FAILED")
            raise
        finally:
            with self._research_lock:
                self._research_cancels.pop(turn.id, None)

    def _require_eligible_tavily_account(self) -> TavilyAccountStatus:
        with self._research_lock:
            account = self._tavily_account
        if account is None:
            raise PublicError(
                403,
                "TAVILY_VERIFICATION_REQUIRED",
                "Verify Tavily free-tier account eligibility before authorizing research.",
            )
        age = (self._clock().astimezone(UTC) - account.checked_at.astimezone(UTC)).total_seconds()
        if age > _TAVILY_VERIFY_TTL_SECONDS:
            raise PublicError(
                403,
                "TAVILY_VERIFICATION_REQUIRED",
                "Tavily account verification expired. Re-verify before authorizing research.",
            )
        if not account.free_tier_eligible:
            raise PublicError(
                403,
                "FREE_TIER_REQUIRED",
                account.ineligible_reason
                or "Tavily free Researcher tier with PAYG disabled is required.",
            )
        if account.remaining_credits < 1:
            raise PublicError(
                403,
                "FREE_TIER_REQUIRED",
                "Insufficient remaining Tavily free-tier credits.",
            )
        return account

    def authorize_public_research(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchAuthorizeRequest,
        *,
        session: str,
        still: Still = always,
    ) -> ResearchAuthorizationResponse:
        self._check_not_stopped()
        if not self._public_research_configured():
            raise PublicError(
                403,
                "RESEARCH_UNAVAILABLE",
                "Public web research is not enabled in this runtime.",
            )
        account = self._require_eligible_tavily_account()

        def verify_chat(connection: sqlite3.Connection) -> None:
            chat = self._conversation(connection, owner, chat_id)
            if chat.status != "OPEN" or chat.revision != body.expected_revision:
                raise Conflict("Conversation is read-only or its revision has changed.")
            active = connection.execute(
                "SELECT 1 FROM conversation_turns WHERE conversation_id=? AND state IN "
                "('QUEUED','GENERATING','STOP_REQUESTED')",
                (str(chat_id),),
            ).fetchone()
            if active is not None:
                raise Conflict("Conversation has an active turn.")

        self._database.read(verify_chat)

        try:
            bound_query = BoundSearchQuery(
                text=body.query,
                allowed_domains=tuple(body.allowed_domains),
                max_results=body.max_search_results,
            )
            fetch_enabled = body.max_pages_to_fetch > 0
            origins: tuple[str, ...] = ()
            max_https = 0
            if fetch_enabled:
                origins = tuple(
                    dict.fromkeys(
                        _canonical_origin(origin, allow_http=False)
                        for origin in body.allowed_origins
                    )
                )
                max_https = max(body.max_pages_to_fetch, body.max_https_requests)
                if max_https > 3:
                    raise ValueError("max_https_requests cannot exceed 3.")
            now = self._clock().astimezone(UTC)
            auth = LiveResearchAuthorization(
                approval_ref=uuid4(),
                owner=owner,
                subject=chat_id,
                allow_public_search=True,
                search_provider_id="tavily",
                allowed_queries=(bound_query,),
                search_depth="basic",
                auto_parameters=False,
                max_search_requests=1,
                max_search_credits=1,
                allow_public_https_fetch=fetch_enabled,
                allowed_origins=origins,
                max_https_requests=max_https,
                max_transferred_bytes=262_144,
                max_decompressed_bytes=262_144,
                max_aggregate_bytes=524_288,
                max_total_deadline_seconds=60.0,
                max_search_spend_micro_usd=0,
                expires_at=now + timedelta(seconds=120),
            )
        except ValueError as exc:
            raise PublicError(400, "RETRIEVAL_QUERY_INVALID", str(exc)) from None

        with self._research_lock:
            # Under the lock that also deletes the approvals of an ended sign-in.
            if not still():
                raise _session_ended()
            pending = self._open_research_auth(session, body, auth, now)
            if pending is None:
                pending = _PendingResearchAuth(
                    owner=owner,
                    session=session,
                    conversation_id=chat_id,
                    expected_revision=body.expected_revision,
                    authorization=auth,
                    binding_digest=register_live_research_authorization(
                        self._database, auth, clock=self._clock
                    ),
                    max_pages_to_fetch=body.max_pages_to_fetch,
                )
                self._research_auths[auth.approval_ref] = pending
                while len(self._research_auths) > _RESEARCH_AUTH_CAPACITY:
                    self._research_auths.popitem(last=False)
        auth, digest = pending.authorization, pending.binding_digest

        return ResearchAuthorizationResponse(
            approval_ref=auth.approval_ref,
            binding_digest=digest,
            query=bound_query.text,
            allowed_domains=list(bound_query.allowed_domains),
            allowed_origins=list(auth.allowed_origins),
            max_search_requests=auth.max_search_requests,
            max_search_credits=auth.max_search_credits,
            max_https_requests=auth.max_https_requests,
            max_pages_to_fetch=body.max_pages_to_fetch,
            monetary_micro_usd=0,
            context_selection=(
                "Minimized search query only (no prior conversation history sent to Tavily "
                "or fetched origins)."
            ),
            expires_at=auth.expires_at,
            tavily_account=_tavily_usage_view(account),
        )

    def _open_research_auth(
        self,
        session: str,
        body: ResearchAuthorizeRequest,
        asked: LiveResearchAuthorization,
        now: datetime,
    ) -> _PendingResearchAuth | None:
        """Find an unused approval of the same sign-in for exactly the same request."""
        for held in self._research_auths.values():
            unique = {
                "approval_ref": held.authorization.approval_ref,
                "expires_at": held.authorization.expires_at,
            }
            if (
                held.session == session
                and held.expected_revision == body.expected_revision
                and held.max_pages_to_fetch == body.max_pages_to_fetch
                and now < held.authorization.expires_at
                and held.authorization == asked.model_copy(update=unique)
            ):
                return held
        return None

    async def execute_public_research(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchExecuteRequest,
        *,
        session: str,
        still: Still | None = None,
    ) -> ResearchTurnResponse:
        """Run public research on a worker thread for both laptop and phone so the event loop
        never blocks Emergency Stop, sign-out, or gateway heartbeats.
        """
        active_check = always if still is None else still
        loop = asyncio.get_running_loop()
        run = _ActiveResearchRun(
            run_id=uuid4(),
            owner=owner,
            chat_id=chat_id,
            approval_ref=body.approval_ref,
            cancel=Event(),
            loop=loop,
            stop_wake=asyncio.Event(),
        )
        with self._research_lock:
            if len(self._lingering_searches) >= MAX_LINGERING_RESEARCH_THREADS:
                raise RetrievalError("RETRIEVAL_UNAVAILABLE")
            self._active_research_runs.add(run)

        def _finish_job(done: asyncio.Future[ResearchTurnResponse]) -> None:
            self._searches.discard(done)
            if not done.cancelled():
                done.exception()

        job: asyncio.Future[ResearchTurnResponse] = loop.create_future()
        self._searches.add(job)
        job.add_done_callback(_finish_job)

        def _set_result(value: ResearchTurnResponse) -> None:
            if not job.done():
                job.set_result(value)

        def _set_exception(exc: BaseException) -> None:
            if not job.done():
                job.set_exception(exc)

        def _run_search_thread() -> None:
            try:
                result = asyncio.run(
                    self._public_research(owner, chat_id, body, session, active_check, run)
                )
            except BaseException as exc:
                try:
                    loop.call_soon_threadsafe(_set_exception, exc)
                except RuntimeError:
                    pass
            else:
                try:
                    loop.call_soon_threadsafe(_set_result, result)
                except RuntimeError:
                    pass

        # Use a dedicated daemon thread instead of asyncio.to_thread so abandoning a
        # blocked search during shutdown never hangs loop.shutdown_default_executor().
        Thread(target=_run_search_thread, name="public-research", daemon=True).start()

        wake_task = asyncio.create_task(run.stop_wake.wait())
        waiters: set[asyncio.Future[Any]] = {job, wake_task}
        try:
            done, _ = await asyncio.wait(
                waiters,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if job in done:
                return job.result()
            # Emergency Stop, explicit turn cancel, or shutdown fired: give the worker thread a
            # fixed grace window to unwind before abandoning it and counting it as still running.
            finished, _ = await asyncio.wait({job}, timeout=RESEARCH_STOP_GRACE_SECONDS)
            if finished:
                return job.result()
            self._abandon_research_run(run)
            try:
                self._check_not_stopped()
            except StopActive:
                raise
            raise RetrievalError("RETRIEVAL_CANCELLED")
        finally:
            if not wake_task.done():
                wake_task.cancel()
                await asyncio.gather(wake_task, return_exceptions=True)

    async def _public_research(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchExecuteRequest,
        session: str,
        still: Still,
        run: _ActiveResearchRun,
    ) -> ResearchTurnResponse:
        claimed_auth = False
        turn: Turn | None = None
        try:
            if run.abandoned or run.cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED")
            self._check_not_stopped()
            approval_key = str(body.approval_ref)
            consumed_exists = self._database.read(
                lambda conn: bool(
                    conn.execute(
                        "SELECT COUNT(*) FROM audit_events WHERE request_id = ? "
                        "AND event_code = 'live_research_auth_consumed'",
                        (approval_key,),
                    ).fetchone()[0]
                )
            )
            if consumed_exists:
                raise RetrievalError("RETRIEVAL_AUTH_REPLAY")

            with self._research_lock:
                if body.approval_ref in self._active_research_auths:
                    raise RetrievalError("RETRIEVAL_AUTH_REPLAY")
                pending = self._research_auths.get(body.approval_ref)
            if (
                pending is None
                or pending.session != session
                or pending.owner != owner
                or pending.conversation_id != chat_id
                or pending.binding_digest != body.binding_digest
                or pending.expected_revision != body.expected_revision
            ):
                raise RetrievalError("RETRIEVAL_AUTH_INVALID")

            bound_q = pending.authorization.allowed_queries[0]
            try:
                req_query = SearchQuery(
                    text=body.query, allowed_domains=tuple(body.allowed_domains)
                )
                req_origins = (
                    tuple(
                        dict.fromkeys(
                            _canonical_origin(origin, allow_http=False)
                            for origin in body.allowed_origins
                        )
                    )
                    if body.max_pages_to_fetch > 0
                    else ()
                )
            except ValueError:
                raise RetrievalError("RETRIEVAL_QUERY_INVALID") from None

            if (
                req_query.text != bound_q.text
                or req_query.allowed_domains != bound_q.allowed_domains
                or body.max_search_results > bound_q.max_results
                or body.max_pages_to_fetch > pending.max_pages_to_fetch
                or (
                    pending.authorization.allow_public_https_fetch
                    and any(
                        origin not in pending.authorization.allowed_origins
                        for origin in req_origins
                    )
                )
                or (
                    not pending.authorization.allow_public_https_fetch
                    and body.max_pages_to_fetch > 0
                )
            ):
                raise RetrievalError("RETRIEVAL_AUTH_SCOPE_MISMATCH")

            self._require_eligible_tavily_account()
            now = self._clock()
            self._database.read(lambda c: self._conversation(c, owner, chat_id))
            if not still():
                raise _session_ended()

            with self._research_lock:
                if run.abandoned or run.cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                if body.approval_ref in self._active_research_auths:
                    raise RetrievalError("RETRIEVAL_AUTH_REPLAY")
                if body.approval_ref not in self._research_auths:
                    raise RetrievalError("RETRIEVAL_AUTH_INVALID")
                self._active_research_auths.add(body.approval_ref)
                claimed_auth = True

            turn = self._conversations.queue_turn(
                TurnIntake(
                    owner_id=owner,
                    conversation_id=chat_id,
                    expected_revision=body.expected_revision,
                    mode="conversation",
                    content=f"[Public Research] {body.query}",
                    request_key=f"research:{body.approval_ref}",
                    received_at=now,
                )
            )
            with self._research_lock:
                run.turn = turn
                self._research_cancels[turn.id] = run.cancel
                if run.abandoned or run.cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED")

            secrets = secret_values(self._settings.protected_credentials())

            def search_factory(lease: AdmittedLiveResearchLease | None) -> TavilySearchAdapter:
                return TavilySearchAdapter(
                    self._settings.tavily_api_key,
                    live_lease=lease,
                    resolver=self._public_resolver,
                    transport_factory=self._tavily_transport_factory,
                    clock=self._clock,
                    configured_secrets=secrets,
                )

            def browser_factory(policy: PublicNetworkPolicy) -> HttpReadOnlyBrowserAdapter:
                return HttpReadOnlyBrowserAdapter(
                    policy,
                    database=self._database,
                    resolver=self._public_resolver,
                    transport_factory=self._public_http_transport_factory,
                    clock=self._clock,
                    configured_secrets=secrets,
                )

            def attach_lease(lease: AdmittedLiveResearchLease) -> None:
                with self._research_lock:
                    run.lease = lease
                    self._research_auths.pop(body.approval_ref, None)
                    already_abandoned = run.abandoned
                if already_abandoned:
                    lease.abandon_and_summarize()

            orchestrator = ResearchOrchestrator(
                self._database,
                self.models,
                search_adapter_factory=search_factory,
                http_browser_factory=browser_factory,
                clock=self._clock,
                configured_secrets=secrets,
            )
            research_req = ResearchRequest(
                owner=owner,
                subject=chat_id,
                query=req_query,
                search_provider_id="tavily",
                max_search_results=body.max_search_results,
                max_pages_to_fetch=body.max_pages_to_fetch,
                allowed_fetch_origins=req_origins,
                explicit_intent=True,
                egress_approved=True,
                expires_at=pending.authorization.expires_at,
                retrieval_limits=RetrievalLimits(
                    max_results=body.max_search_results,
                    max_excerpt_chars=_RESEARCH_EXCERPT_MAX_CHARS,
                    max_context_chars=8192,
                ),
            )
            mock_dest = Destination(provider="mock", model="fixture")
            mock_candidate = Candidate(mock_dest, True, False, False)
            result = await orchestrator.run(
                research_req,
                live_authorization=pending.authorization,
                selected=mock_dest,
                local=mock_candidate,
                cancel=run.cancel,
                on_lease=attach_lease,
                is_abandoned=lambda: run.abandoned,
            )
            with run.commit_lock:
                if run.abandoned:
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                if run.cancel.is_set():
                    self._apply_research_credits(run, force_uncertain=True, allow_abandoned=True)
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                if result.status != "cancelled":
                    self._check_not_stopped()
                updated_account_view = self._apply_research_credits(run)
                with self._research_lock:
                    self._research_auths.pop(body.approval_ref, None)
                if updated_account_view is None:
                    assert self._tavily_account is not None
                    updated_account_view = _tavily_usage_view(self._tavily_account)

                excerpt_texts = _excerpts_by_sha(result.excerpts)
                raw_text = (
                    result.answer.text
                    if result.answer is not None
                    else "Public research was cancelled before completion."
                )
                display_text = _format_grounded_message(
                    result.status,
                    raw_text,
                    result.citations,
                    mode_label="Public web research (Tavily free tier)",
                    secrets=secrets,
                    excerpt_texts=excerpt_texts,
                )
                current = self._conversations.get(owner, chat_id)
                done_at = self._clock()
                reply_msg = Message(
                    id=uuid4(),
                    conversation_id=chat_id,
                    turn_id=turn.id,
                    sequence=current.next_sequence,
                    role="assistant",
                    content=display_text,
                    created_at=done_at,
                    disposition="complete",
                    provider=(result.answer.provider if result.answer is not None else None)
                    or "mock",
                    model=(result.answer.model if result.answer is not None else None) or "fixture",
                )
                final_state: Literal["COMPLETED", "INTERRUPTED"] = (
                    "INTERRUPTED" if result.status == "cancelled" else "COMPLETED"
                )
                updated_turn = turn.model_copy(
                    update={"state": final_state, "started_at": now, "ended_at": done_at}
                )
                self._conversations.save_turn(
                    owner,
                    updated_turn,
                    expected_state=turn.state,
                    revision=current.revision,
                    at=done_at,
                    message=reply_msg,
                )
                run.turn_closed = True
                evidence_id: UUID | None = None
                if result.status == "answered" and result.excerpts:
                    evidence_id = self._store_research_evidence(
                        owner=owner,
                        chat_id=chat_id,
                        query_text=body.query,
                        citations=result.citations,
                        excerpts=result.excerpts,
                    )
            return ResearchTurnResponse(
                turn_id=turn.id,
                conversation_revision=current.revision + 1,
                status=result.status,
                text=display_text,
                provider=result.answer.provider if result.answer is not None else None,
                model=result.answer.model if result.answer is not None else None,
                citations=[_citation_view(c, excerpt_texts) for c in result.citations],
                fetched_pages=[_fetched_page_view(p) for p in result.fetched_pages],
                skipped_urls=list(result.skipped_urls),
                credits_consumed=result.credits.credits_consumed,
                credits_uncertain=result.credits.credits_uncertain,
                search_requests_used=result.credits.search_requests_used,
                https_requests_used=result.credits.https_requests_used,
                aggregate_bytes_used=result.credits.aggregate_bytes_used,
                monetary_micro_usd=0,
                evidence_id=evidence_id,
                context_digest=result.context_digest,
                injection_signals_observed=(
                    result.answer.injection_signals_observed if result.answer is not None else False
                ),
                tavily_account=updated_account_view,
            )
        except (RetrievalError, GatewayError, StopActive, asyncio.CancelledError) as exc:
            with run.commit_lock:
                if not run.abandoned:
                    if isinstance(exc, RetrievalError) and str(exc) in {
                        "RETRIEVAL_AUTH_REPLAY",
                        "RETRIEVAL_AUTH_INVALID",
                        "RETRIEVAL_AUTH_EXPIRED",
                    }:
                        if claimed_auth:
                            with self._research_lock:
                                self._research_auths.pop(body.approval_ref, None)
                    interrupted = isinstance(exc, (StopActive, asyncio.CancelledError)) or (
                        isinstance(exc, RetrievalError) and str(exc) == "RETRIEVAL_CANCELLED"
                    )
                    self._apply_research_credits(
                        run, force_uncertain=interrupted, allow_abandoned=interrupted
                    )
                    if turn is not None and not run.turn_closed:
                        run.turn_closed = True
                        self._close_queued_research_turn(
                            owner,
                            chat_id,
                            turn,
                            "INTERRUPTED" if interrupted else "FAILED",
                            "Public research cancelled." if interrupted else None,
                        )
            raise
        except Exception:
            with run.commit_lock:
                if not run.abandoned:
                    self._apply_research_credits(run, force_uncertain=True, allow_abandoned=True)
                    if turn is not None and not run.turn_closed:
                        run.turn_closed = True
                        self._close_queued_research_turn(owner, chat_id, turn, "FAILED")
            raise
        finally:
            with self._research_lock:
                run.finished = True
                if claimed_auth:
                    self._active_research_auths.discard(body.approval_ref)
                self._active_research_runs.discard(run)
                if turn is not None:
                    self._research_cancels.pop(turn.id, None)
                self._lingering_searches.discard(run.run_id)

    def _prune_research_evidence(self, now: datetime) -> None:
        expired = [k for k, v in self._research_evidence.items() if now >= v.expires_at]
        for key in expired:
            self._research_evidence.pop(key, None)
        while len(self._research_evidence) > _EVIDENCE_CAPACITY:
            self._research_evidence.popitem(last=False)

    def _prune_synthesis_consents(self, now: datetime) -> None:
        expired = [
            k for k, v in self._synthesis_consents.items() if v.consumed or now >= v.expires_at
        ]
        for key in expired:
            self._synthesis_consents.pop(key, None)
        while len(self._synthesis_consents) >= _SYNTHESIS_CONSENT_CAPACITY:
            self._synthesis_consents.popitem(last=False)

    def _store_research_evidence(
        self,
        *,
        owner: str,
        chat_id: UUID,
        query_text: str,
        citations: tuple[SourceCitation, ...],
        excerpts: tuple[RetrievedExcerpt, ...],
    ) -> UUID:
        now = self._clock().astimezone(UTC)
        bundle = RetrievalBundle(
            query_sha256=hashlib.sha256(query_text.encode("utf-8")).hexdigest(),
            status="matched",
            excerpts=excerpts,
            citations=citations,
        )
        verify_bundle(
            bundle, configured_secrets=secret_values(self._settings.protected_credentials())
        )
        evidence_id = uuid4()
        stored = _StoredResearchEvidence(
            evidence_id=evidence_id,
            owner=owner,
            conversation_id=chat_id,
            query_text=query_text,
            bundle=bundle,
            created_at=now,
            expires_at=now + timedelta(seconds=_EVIDENCE_TTL_SECONDS),
        )
        with self._research_lock:
            self._prune_research_evidence(now)
            self._research_evidence[evidence_id] = stored
            self._research_evidence.move_to_end(evidence_id)
            while len(self._research_evidence) > _EVIDENCE_CAPACITY:
                self._research_evidence.popitem(last=False)
        return evidence_id

    def retain_evidence(
        self, owner: str, chat_id: UUID, query: str, bundle: RetrievalBundle
    ) -> tuple[UUID, datetime]:
        identifier = self._store_research_evidence(
            owner=owner,
            chat_id=chat_id,
            query_text=query,
            citations=bundle.citations,
            excerpts=bundle.excerpts,
        )
        return identifier, self.evidence(owner, chat_id, identifier).expires_at

    def evidence(self, owner: str, chat_id: UUID, identifier: UUID) -> _StoredResearchEvidence:
        """Return only current evidence. Expired or foreign identifiers are never revived."""
        now = self._clock().astimezone(UTC)
        with self._research_lock:
            stored = self._research_evidence.get(identifier)
        if stored is None or stored.owner != owner or stored.conversation_id != chat_id:
            raise PublicError(404, "EVIDENCE_NOT_FOUND", "Evidence is no longer available.")
        if now >= stored.expires_at:
            raise PublicError(410, "EVIDENCE_EXPIRED", "Evidence expired. Collect it again.")
        verify_bundle(
            stored.bundle,
            configured_secrets=secret_values(self._settings.protected_credentials()),
        )
        return stored

    def current_research(self, owner: str, chat_id: UUID) -> list[_StoredResearchEvidence]:
        now = self._clock().astimezone(UTC)
        with self._research_lock:
            return [
                item
                for item in self._research_evidence.values()
                if item.owner == owner
                and item.conversation_id == chat_id
                and now < item.expires_at
                and all(e.source.kind.startswith("external_") for e in item.bundle.excerpts)
            ]

    def combine_evidence(
        self, owner: str, chat_id: UUID, identifiers: Sequence[UUID]
    ) -> _StoredResearchEvidence:
        """Join verified bundles under fresh citation numbers, keeping the earliest expiry."""
        parts = [self.evidence(owner, chat_id, identifier) for identifier in identifiers]
        if len(parts) == 1:
            return parts[0]
        pairs = [
            pair
            for part in parts
            for pair in zip(part.bundle.excerpts, part.bundle.citations, strict=True)
        ][:12]
        query = " ".join(part.query_text for part in parts)[:512]
        bundle = RetrievalBundle(
            query_sha256=hashlib.sha256(query.encode("utf-8")).hexdigest(),
            status="matched",
            excerpts=tuple(excerpt for excerpt, _ in pairs),
            citations=tuple(
                citation.model_copy(update={"citation_id": f"src-{number}"})
                for number, (_, citation) in enumerate(pairs, 1)
            ),
        )
        identifier, _ = self.retain_evidence(owner, chat_id, query, bundle)
        with self._research_lock:
            joined = replace(
                self._research_evidence[identifier],
                expires_at=min(part.expires_at for part in parts),
            )
            self._research_evidence[identifier] = joined
        return joined

    def fitting_citations(
        self, stored: _StoredResearchEvidence, question: str, profile_key: str | None
    ) -> list[str]:
        """Most useful citations that fit the model, measured with the real request size."""
        profile = (
            get_live_chat_profile(cast(LiveChatProfileKey, profile_key), self._clock())
            if profile_key in QUALIFIED_LIVE_CHAT_KEYS
            else None
        )
        limit = None if profile is None else live_wire_limit(profile)
        secrets = secret_values(self._settings.protected_credentials())

        def fits(indexes: Sequence[int]) -> bool:
            candidate = sorted(indexes)
            query = RetrievalQuery(
                text=question,
                owner=stored.owner,
                subject=stored.conversation_id,
                source_kinds=("external_search", "external_browser", "workspace_text"),
                limits=RetrievalLimits(max_results=len(candidate), max_context_chars=8192),
            )
            subset = RetrievalBundle(
                query_sha256=stored.bundle.query_sha256,
                status="matched",
                excerpts=tuple(stored.bundle.excerpts[i] for i in candidate),
                citations=tuple(stored.bundle.citations[i] for i in candidate),
            )
            try:
                context = assemble_context(
                    query, subset, configured_secrets=secrets, compact_wire=limit is not None
                )
            except RetrievalError:
                return False
            size = _estimate_synthesis_wire_bytes(
                RetrievalOrchestrator.build_request(query, context), profile
            )
            return limit is None or size <= limit

        selected = select_evidence(
            stored.bundle.excerpts, subject_terms(stored.query_text), fits, question=question
        )
        return [stored.bundle.citations[i].citation_id for i in selected]

    def select_research_citations(
        self, owner: str, chat_id: UUID, body: ResearchSelectionRequest
    ) -> ResearchSelectionResponse:
        """The workflow's automatic selection, for /research. Read-only; nothing is sent."""
        stored = self.evidence(owner, chat_id, body.evidence_id)
        return ResearchSelectionResponse(
            citation_ids=self.fitting_citations(stored, body.question, body.profile_key)
        )

    def evidence_views(self, stored: _StoredResearchEvidence) -> list[CitationView]:
        texts = _excerpts_by_sha(stored.bundle.excerpts)
        return [_citation_view(citation, texts) for citation in stored.bundle.citations]

    def turn_cost(self, turn_id: UUID) -> tuple[int, int]:
        """Settled charge and reservations that remain held or uncertain for one turn."""

        def read(connection: sqlite3.Connection) -> tuple[int, int]:
            row = connection.execute(
                "SELECT COALESCE(SUM(u.charge),0), COALESCE(SUM(r.status NOT IN "
                "('SETTLED','RELEASED')),0) FROM budget_reservations r "
                "LEFT JOIN model_usage u ON u.reservation_id=r.id WHERE r.turn_id=?",
                (str(turn_id),),
            ).fetchone()
            return int(row[0]), int(row[1])

        return self._database.read(read)

    def turn_reply(self, turn_id: UUID) -> str | None:
        row = self._database.read(
            lambda c: c.execute(
                "SELECT content FROM conversation_messages WHERE turn_id=? AND role='assistant' "
                "AND disposition='complete' ORDER BY sequence DESC LIMIT 1",
                (str(turn_id),),
            ).fetchone()
        )
        return None if row is None else str(row[0])

    def _select_verified_bundle(
        self,
        owner: str,
        chat_id: UUID,
        evidence_id: UUID,
        citation_ids: Sequence[str],
        now: datetime,
        secrets: tuple[str, ...],
    ) -> tuple[_StoredResearchEvidence, RetrievalBundle]:
        if len(set(citation_ids)) != len(citation_ids):
            raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
        with self._research_lock:
            stored = self._research_evidence.get(evidence_id)
            if stored is None or stored.owner != owner or stored.conversation_id != chat_id:
                raise PublicError(
                    404,
                    "EVIDENCE_NOT_FOUND",
                    "Verified research evidence was not found for this conversation.",
                )
            if now >= stored.expires_at:
                self._research_evidence.pop(evidence_id, None)
                raise PublicError(
                    410,
                    "EVIDENCE_EXPIRED",
                    "Verified research evidence expired. Run research again to refresh sources.",
                )
            pair_map = {
                citation.citation_id: (excerpt, citation)
                for excerpt, citation in zip(
                    stored.bundle.excerpts, stored.bundle.citations, strict=True
                )
            }
        selected_excerpts: list[RetrievedExcerpt] = []
        selected_citations: list[SourceCitation] = []
        for cid in citation_ids:
            pair = pair_map.get(cid)
            if pair is None:
                raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
            selected_excerpts.append(pair[0])
            selected_citations.append(pair[1])
        subset = RetrievalBundle(
            query_sha256=stored.bundle.query_sha256,
            status="matched",
            excerpts=tuple(selected_excerpts),
            citations=tuple(selected_citations),
        )
        verify_bundle(subset, configured_secrets=secrets)
        return stored, subset

    def _verify_chat_open_revision(self, owner: str, chat_id: UUID, expected_revision: int) -> None:
        def check(connection: sqlite3.Connection) -> None:
            chat = self._conversation(connection, owner, chat_id)
            if chat.status != "OPEN" or chat.revision != expected_revision:
                raise Conflict("Conversation is read-only or its revision has changed.")
            active = connection.execute(
                "SELECT 1 FROM conversation_turns WHERE conversation_id=? AND state IN "
                "('QUEUED','GENERATING','STOP_REQUESTED')",
                (str(chat_id),),
            ).fetchone()
            if active is not None:
                raise Conflict("Conversation has an active turn.")

        self._database.read(check)

    def request_research_synthesis_consent(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchSynthesisConsentRequest,
        *,
        session: str,
        still: Still = always,
        price: int | None = None,
    ) -> ResearchSynthesisConsentResponse:
        """``price`` is the highest price that the phone signed. Another one allows nothing."""
        self._check_not_stopped()
        profile = self._require_live_profile(body.profile_key)
        self._verify_chat_open_revision(owner, chat_id, body.expected_revision)
        now = self._clock().astimezone(UTC)
        max_input_tokens = min(
            LIVE_CHAT_MAX_INPUT_TOKENS, profile.qualification_profile.input_tokens
        )
        maximum = profile.pricing.tariff.bound(max_input_tokens, LIVE_CHAT_MAX_OUTPUT_TOKENS)
        if maximum > LIVE_CHAT_MAX_RESERVATION_MICRO_USD:
            raise BudgetUnavailable("Per-turn reservation limit exceeded.")
        if price is not None and price != maximum:
            raise PublicError(409, "PRICE_CHANGED", "The model price changed. Review it again.")
        month = now.strftime("%Y-%m")

        def preflight(connection: sqlite3.Connection) -> None:
            controls = TaskRecords(connection).controls()
            if controls.stop_latched or controls.restore_pending:
                raise StopActive("Continuation is stopped.")
            if controls.billing_review_pending:
                raise BudgetUnavailable("Billing reconciliation is required.")
            if LedgerRecords(connection).balance(month).available < maximum:
                raise BudgetUnavailable("Monthly operational budget ceiling reached.")

        self._database.read(preflight)
        profile.pricing.effective(profile.destination, now)
        secrets = secret_values(self._settings.protected_credentials())
        _, subset = self._select_verified_bundle(
            owner, chat_id, body.evidence_id, body.citation_ids, now, secrets
        )
        _validate_live_content((), body.question)
        for excerpt in subset.excerpts:
            classes = classify_chat_text(excerpt.text)
            if classes & {Classification.SECRET, Classification.SENSITIVE}:
                raise PublicError(
                    403,
                    "EGRESS_DENIED",
                    "Selected research evidence contains restricted credential or sensitive data.",
                )
            if Classification.PERSONAL in classes:
                raise PublicError(
                    403,
                    "REDACTION_REQUIRED",
                    "Selected research evidence contains unredacted personal data.",
                )
        try:
            reject_secret(
                "\n".join((body.question, *(item.text for item in subset.excerpts))),
                secrets,
            )
        except GatewayError:
            raise PublicError(
                403, "EGRESS_DENIED", "Configured credentials cannot enter model context."
            ) from None

        r_query = RetrievalQuery(
            text=body.question,
            owner=owner,
            subject=chat_id,
            source_kinds=("external_search", "external_browser", "workspace_text"),
            limits=RetrievalLimits(
                max_results=max(1, len(subset.excerpts)),
                max_context_chars=8192,
            ),
        )
        context = assemble_context(r_query, subset, configured_secrets=secrets, compact_wire=True)
        request_preview = RetrievalOrchestrator.build_request(r_query, context)
        estimated_wire = _estimate_synthesis_wire_bytes(request_preview, profile)
        tariff = profile.pricing.tariff
        max_wire = max(0, (max_input_tokens - tariff.framing_tokens) // tariff.tokens_per_wire_byte)
        if estimated_wire > max_wire:
            raise PublicError(
                422,
                "INPUT_LIMIT",
                "Selected research evidence exceeds the model input limit. "
                "Deselect one or more sources to fit without truncation.",
            )

        citation_ids = tuple(body.citation_ids)
        synthesis_digest = _synthesis_context_digest(
            owner,
            chat_id,
            body.expected_revision,
            body.evidence_id,
            citation_ids,
            profile,
            body.question,
            context.context_digest,
            request_preview,
        )
        record = _ResearchSynthesisConsent(
            id=uuid4(),
            owner=owner,
            session=session,
            conversation_id=chat_id,
            expected_revision=body.expected_revision,
            evidence_id=body.evidence_id,
            citation_ids=citation_ids,
            profile_key=body.profile_key,
            question=body.question,
            context_digest=context.context_digest,
            synthesis_digest=synthesis_digest,
            expires_at=now + timedelta(seconds=_CONSENT_TTL_SECONDS),
        )
        with self._research_lock:
            if not still():
                raise _session_ended()
            # The digest covers the owner, chat, revision, evidence, question, model and price.
            known = next(
                (
                    held
                    for held in self._synthesis_consents.values()
                    if held.session == session
                    and held.synthesis_digest == synthesis_digest
                    and not held.consumed
                    and now < held.expires_at
                ),
                None,
            )
            if known is None:
                # The audit entry comes first: a consent without one must never exist.
                self._database.write(
                    lambda connection: TaskRecords(connection).append_audit(
                        AuditEntry(
                            actor=owner,
                            event_code="research_synthesis_consent_granted",
                            occurred_at=now,
                            request_id=str(record.id),
                            evidence_refs=(
                                str(chat_id),
                                profile.key,
                                context.context_digest[:16],
                                f"sources:{len(citation_ids)}",
                            ),
                        )
                    )
                )
                self._prune_synthesis_consents(now)
                self._synthesis_consents[record.id] = record
        granted = known or record
        provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
        return ResearchSynthesisConsentResponse(
            consent_id=granted.id,
            evidence_id=body.evidence_id,
            profile_key=body.profile_key,
            provider=provider,
            model=profile.destination.model,
            conversation_revision=body.expected_revision,
            citation_ids=list(citation_ids),
            context_digest=context.context_digest,
            synthesis_digest=synthesis_digest,
            estimated_wire_bytes=estimated_wire,
            max_wire_bytes=max_wire,
            max_reservation_micro_usd=maximum,
            expires_at=granted.expires_at,
        )

    def _consume_synthesis_consent(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchSynthesisExecuteRequest,
        profile: ReviewedLiveProfile,
        context_digest: str,
        request_preview: ModelRequest,
        now: datetime,
        session: str,
        still: Still,
    ) -> _ResearchSynthesisConsent:
        if body.consent_id is None or body.synthesis_digest is None:
            raise PublicError(
                403,
                "CONSENT_REQUIRED",
                "Explicit owner synthesis consent is required before sending evidence to cloud.",
            )
        with self._research_lock:
            entry = self._synthesis_consents.get(body.consent_id)
            if entry is None or entry.session != session:
                raise PublicError(
                    403,
                    "CONSENT_REQUIRED",
                    "Explicit owner synthesis consent was not found.",
                )
            if entry.consumed:
                raise PublicError(
                    409,
                    "CONSENT_MISMATCH",
                    "This synthesis consent grant has already been used.",
                )
            if now >= entry.expires_at:
                entry.consumed = True
                self._synthesis_consents.pop(entry.id, None)
                raise PublicError(
                    410,
                    "CONSENT_EXPIRED",
                    "Synthesis consent expired. Confirm sending again.",
                )
            citation_ids = tuple(body.citation_ids)
            recomputed = _synthesis_context_digest(
                owner,
                chat_id,
                body.expected_revision,
                body.evidence_id,
                citation_ids,
                profile,
                body.question,
                context_digest,
                request_preview,
            )
            if (
                entry.owner != owner
                or entry.conversation_id != chat_id
                or entry.expected_revision != body.expected_revision
                or entry.evidence_id != body.evidence_id
                or entry.citation_ids != citation_ids
                or entry.profile_key != body.provider_profile
                or entry.question != body.question
                or entry.context_digest != context_digest
                or entry.synthesis_digest != body.synthesis_digest
                or recomputed != entry.synthesis_digest
            ):
                raise PublicError(
                    409,
                    "CONSENT_MISMATCH",
                    "Synthesis consent does not match the selected evidence, question, or model.",
                )
            if not still():
                raise _session_ended()
            entry.consumed = True
            self._synthesis_consents.pop(entry.id, None)
            return entry

    async def execute_research_synthesis(
        self,
        owner: str,
        chat_id: UUID,
        body: ResearchSynthesisExecuteRequest,
        *,
        session: str,
        still: Still = always,
    ) -> ResearchSynthesisResponse:
        from ai_assistant.llm.gateway import ChatAuthorization

        self._check_not_stopped()
        self._verify_chat_open_revision(owner, chat_id, body.expected_revision)
        now = self._clock().astimezone(UTC)
        secrets = secret_values(self._settings.protected_credentials())
        _, subset = self._select_verified_bundle(
            owner, chat_id, body.evidence_id, body.citation_ids, now, secrets
        )

        selected_dest: Destination
        cloud_profile: ReviewedLiveProfile | None = None
        local_profile: ReviewedLocalProfile | None = None
        direct_profile: ReviewedDirectProfile | None = None
        consented: _ResearchSynthesisConsent | None = None
        mode: Literal["mock", "ollama", "direct", "cloud"]

        if body.provider_profile == "mock":
            if body.consent_id is not None or body.synthesis_digest is not None:
                raise PublicError(
                    422,
                    "INVALID_INPUT",
                    "Offline mock synthesis does not accept cloud consent tokens.",
                )
            mode = "mock"
            selected_dest = Destination(provider="mock", model="fixture")
        elif is_direct_chat_profile(body.provider_profile):
            if body.consent_id is not None or body.synthesis_digest is not None:
                raise PublicError(
                    422,
                    "INVALID_INPUT",
                    "Local direct synthesis does not accept cloud consent tokens.",
                )
            available = self._direct_available_profiles()
            direct_profile = next(
                (item for item in available if item.key == body.provider_profile), None
            )
            if direct_profile is None:
                raise PublicError(
                    403,
                    "LOCAL_NOT_QUALIFIED",
                    "The requested local direct model is not qualified or available.",
                )
            mode = "direct"
            selected_dest = direct_profile.destination
        elif is_local_chat_profile(body.provider_profile):
            if body.consent_id is not None or body.synthesis_digest is not None:
                raise PublicError(
                    422,
                    "INVALID_INPUT",
                    "Local Ollama synthesis does not accept cloud consent tokens.",
                )
            local_profile = get_local_chat_profile(body.provider_profile)
            if not self._local_available(local_profile):
                raise PublicError(
                    403,
                    "LOCAL_NOT_QUALIFIED",
                    "The requested local Ollama model is not qualified for this runtime.",
                )
            mode = "ollama"
            selected_dest = local_profile.destination
        else:
            if body.provider_profile not in QUALIFIED_LIVE_CHAT_KEYS:
                raise PublicError(
                    403,
                    "PROVIDER_UNAVAILABLE",
                    "The requested provider profile is not approved for synthesis.",
                )
            cloud_profile = self._require_live_profile(
                cast(LiveChatProfileKey, body.provider_profile)
            )
            mode = "cloud"
            selected_dest = cloud_profile.destination

        r_query_preview = RetrievalQuery(
            text=body.question,
            owner=owner,
            subject=chat_id,
            source_kinds=("external_search", "external_browser", "workspace_text"),
            limits=RetrievalLimits(
                max_results=max(1, len(subset.excerpts)),
                max_context_chars=8192,
            ),
        )
        preview_context = assemble_context(
            r_query_preview,
            subset,
            configured_secrets=secrets,
            compact_wire=(mode != "mock"),
        )
        request_preview = RetrievalOrchestrator.build_request(r_query_preview, preview_context)

        if mode == "cloud":
            assert cloud_profile is not None
            _validate_live_content((), body.question)
            for excerpt in subset.excerpts:
                classes = classify_chat_text(excerpt.text)
                if classes & {Classification.SECRET, Classification.SENSITIVE}:
                    raise PublicError(
                        403,
                        "EGRESS_DENIED",
                        "Selected research evidence contains restricted data.",
                    )
                if Classification.PERSONAL in classes:
                    raise PublicError(
                        403,
                        "REDACTION_REQUIRED",
                        "Selected research evidence contains unredacted personal data.",
                    )
            try:
                reject_secret(
                    "\n".join((body.question, *(item.text for item in subset.excerpts))),
                    secrets,
                )
            except GatewayError:
                raise PublicError(
                    403, "EGRESS_DENIED", "Configured credentials cannot enter model context."
                ) from None
            consented = self._consume_synthesis_consent(
                owner,
                chat_id,
                body,
                cloud_profile,
                preview_context.context_digest,
                request_preview,
                now,
                session,
                still,
            )
        elif not still():
            raise _session_ended()

        turn = self._conversations.queue_turn(
            TurnIntake(
                owner_id=owner,
                conversation_id=chat_id,
                expected_revision=body.expected_revision,
                mode="conversation",
                content=f"[Grounded Synthesis] {body.question}",
                request_key=(
                    f"synth:{consented.id}" if consented is not None else f"synth:{uuid4()}"
                ),
                received_at=now,
            )
        )
        cancel = Event()
        with self._research_lock:
            self._research_cancels[turn.id] = cancel

        try:
            with self.gate.lock:
                self.gate.check_subject(turn.id)
                self.gate.write(
                    self._database,
                    lambda connection: self._chat.claim_generation_in(
                        connection,
                        owner,
                        chat_id,
                        turn.id,
                        body.expected_revision + 1,
                        self._clock(),
                        offline=(mode == "mock"),
                    ),
                )
            claimed = self.turn(owner, chat_id, turn.id)
            r_query = RetrievalQuery(
                text=body.question,
                owner=owner,
                subject=turn.id,
                source_kinds=("external_search", "external_browser", "workspace_text"),
                limits=RetrievalLimits(
                    max_results=max(1, len(subset.excerpts)),
                    max_context_chars=8192,
                ),
            )
            context = assemble_context(
                r_query,
                subset,
                configured_secrets=secrets,
                compact_wire=(mode != "mock"),
            )
            items = [context.instructions, context.owner_message]
            if context.retrieved_content is not None:
                items.append(context.retrieved_content)
            grant_ref = consented.id if consented is not None else uuid4()
            grant_expiry = (
                consented.expires_at if consented is not None else now + timedelta(seconds=60)
            )
            grants = tuple(
                Grant(
                    destination=selected_dest,
                    purpose="conversation",
                    subject=turn.id,
                    owner=owner,
                    scope=item.scope,
                    digest=content_digest(item),
                    classes=item.classes,
                    expires_at=grant_expiry,
                    review_ref=grant_ref,
                    paid_privacy_verified=(mode == "cloud"),
                )
                for item in items
            )
            orch = RetrievalOrchestrator(
                self._database,
                self.models,
                (),
                clock=self._clock,
                secrets=secrets,
            )
            if mode == "mock":
                answer = await orch.synthesize_bundle(
                    r_query,
                    subset,
                    selected=selected_dest,
                    local=Candidate(selected_dest, True, False, False),
                    grants=grants,
                    cancel=cancel,
                    compact_wire=False,
                )
            elif mode == "ollama":
                assert local_profile is not None
                answer = await orch.synthesize_bundle(
                    r_query,
                    subset,
                    selected=selected_dest,
                    local=Candidate(selected_dest, True, False, False),
                    grants=grants,
                    settings=self._local_settings(local_profile.profile),
                    local_profile=local_profile.profile,
                    local_boundary=self._local_boundaries.get(local_profile.profile.model),
                    expected_version=claimed.conversation_revision,
                    inner_transport=self._local_transport,
                    cancel=cancel,
                    compact_wire=True,
                )
            elif mode == "direct":
                assert direct_profile is not None and self._direct_runtime is not None
                answer = await orch.synthesize_bundle(
                    r_query,
                    subset,
                    selected=selected_dest,
                    local=Candidate(selected_dest, True, False, False),
                    grants=grants,
                    settings=self._settings,
                    direct_profile=direct_profile,
                    direct_runtime=self._direct_runtime,
                    expected_version=claimed.conversation_revision,
                    cancel=cancel,
                    compact_wire=True,
                )
            else:
                assert cloud_profile is not None and consented is not None
                auth = ChatAuthorization(
                    id=consented.id,
                    owner=owner,
                    conversation_id=chat_id,
                    turn_id=turn.id,
                    profile_key=consented.profile_key,
                    destination=cloud_profile.destination,
                    price_revision=cloud_profile.pricing.revision.id,
                    input_tokens=min(
                        LIVE_CHAT_MAX_INPUT_TOKENS,
                        cloud_profile.qualification_profile.input_tokens,
                    ),
                    output_tokens=LIVE_CHAT_MAX_OUTPUT_TOKENS,
                    deadline=now + timedelta(seconds=LIVE_CHAT_DEADLINE_SECONDS),
                    max_reservation_micro_usd=LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
                    context_digest=context.context_digest,
                )
                provider_key: Literal["openai", "gemini", "deepseek"] = (
                    cloud_profile.destination.cloud_provider
                )
                answer = await orch.synthesize_bundle(
                    r_query,
                    subset,
                    selected=selected_dest,
                    cloud=Candidate(selected_dest, True, False, False),
                    authorized_cloud=selected_dest,
                    grants=grants,
                    settings=self._settings,
                    cloud_pricing=cloud_profile.pricing,
                    cloud_auth=auth,
                    expected_version=claimed.conversation_revision,
                    inner_transport=self._live_transports.get(provider_key),
                    cancel=cancel,
                    compact_wire=True,
                )

            excerpt_texts = _excerpts_by_sha(answer.excerpts)
            display_text = (
                _format_grounded_message(
                    answer.status,
                    answer.text,
                    answer.citations,
                    mode_label="Grounded research synthesis",
                    secrets=secrets,
                    excerpt_texts=excerpt_texts,
                )
                if mode == "mock"
                else answer.text
            )
            if len(display_text) > 16384:
                display_text = display_text[:16300] + "\n…(truncated)"
            reject_secret(display_text, secrets, code="RETRIEVAL_CONTENT_DENIED")
            done_at = self._clock()
            with self.gate.lock:
                current = self.turn(owner, chat_id, turn.id)
                self._chat.finish_generation(
                    owner,
                    chat_id,
                    turn.id,
                    current.conversation_revision,
                    "COMPLETED",
                    done_at,
                    text=display_text,
                    provider=answer.provider or selected_dest.provider,
                    model=answer.model or selected_dest.model,
                )
            self._database.write(
                lambda conn: TaskRecords(conn).append_audit(
                    AuditEntry(
                        actor=owner,
                        event_code="research_synthesis_completed",
                        occurred_at=done_at.astimezone(UTC),
                        request_id=str(turn.id),
                        evidence_refs=(
                            f"provider:{answer.provider or selected_dest.provider}",
                            f"model:{answer.model or selected_dest.model}",
                            f"sources:{len(answer.citations)}",
                            f"signals:{int(answer.injection_signals_observed)}",
                        ),
                    )
                )
            )
            final_rev = self.turn(owner, chat_id, turn.id).conversation_revision
            return ResearchSynthesisResponse(
                turn_id=turn.id,
                conversation_revision=final_rev,
                status=answer.status,
                text=display_text,
                provider=answer.provider or selected_dest.provider,
                model=answer.model or selected_dest.model,
                citations=[_citation_view(c, excerpt_texts) for c in answer.citations],
                context_digest=answer.context_digest,
                injection_signals_observed=answer.injection_signals_observed,
                request_id=answer.request_id,
            )
        except (RetrievalError, GatewayError, StopActive, asyncio.CancelledError) as exc:
            interrupted = isinstance(exc, (StopActive, asyncio.CancelledError)) or (
                isinstance(exc, RetrievalError) and str(exc) == "RETRIEVAL_CANCELLED"
            )
            self._close_queued_research_turn(
                owner,
                chat_id,
                turn,
                "INTERRUPTED" if interrupted else "FAILED",
                "Grounded synthesis cancelled." if interrupted else None,
            )
            raise
        except Exception:
            self._close_queued_research_turn(owner, chat_id, turn, "FAILED")
            raise
        finally:
            with self._research_lock:
                self._research_cancels.pop(turn.id, None)

    @property
    def mock(self) -> bool:
        return self._settings.default_model_provider == "mock"

    def create_chat(self, owner: str, title: str, *, key: str | None = None) -> ConversationSummary:
        now = self._clock()
        chat = Conversation(id=uuid4(), owner_id=owner, title=title, created_at=now, updated_at=now)
        if key is None:
            self._conversations.create(chat)
            return _chat(chat)
        chat = chat.model_copy(update={"id": uuid5(_CHAT_IDS, request_digest(owner, key))})
        # The secret key is part of the digest, so the audit log cannot reveal a deleted title.
        chat, same = self._conversations.create_once(chat, request_digest(owner, key, title))
        if chat.deleted_at is not None:
            raise chat_deleted()
        if not same:
            raise IdempotencyConflict("This key belongs to a different chat.")
        return _chat(chat)

    def rename_chat(
        self, owner: str, chat_id: UUID, body: ConversationRenameRequest
    ) -> ConversationSummary:
        cleaned = body.title.strip()
        if not cleaned or len(cleaned) > 120:
            raise PublicError(422, "INVALID_INPUT", "Conversation title must not be blank.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            raise PublicError(422, "INVALID_INPUT", "Conversation title contains invalid chars.")
        if contains_credential(cleaned):
            raise PublicError(422, "INVALID_INPUT", "Conversation title must not contain secrets.")
        now = self._clock()

        def read_existing(connection: sqlite3.Connection) -> Conversation:
            return self._conversation(connection, owner, chat_id)

        existing = self._database.read(read_existing)
        if existing.status != "OPEN" or existing.revision != body.expected_revision:
            raise StaleVersion("Conversation revision has changed. Reload its current state.")
        try:
            updated = self._conversations.rename(
                owner,
                chat_id,
                cleaned,
                expected_revision=body.expected_revision,
                at=now,
            )
        except Conflict as exc:
            raise StaleVersion("Conversation revision has changed.") from exc
        return _chat(updated)

    def _audit_deletion(self, owner: str, event: str, *refs: str) -> None:
        entry = AuditEntry(
            actor=owner, event_code=event, evidence_refs=refs, occurred_at=self._clock()
        )
        self._database.write(lambda connection: TaskRecords(connection).append_audit(entry))

    def review_chat_deletion(self, owner: str, chat_id: UUID) -> ConversationDeletionReview:
        """Issue one approval for the chat as it is now. Nothing is deleted."""
        now = self._clock().astimezone(UTC)

        def read(connection: sqlite3.Connection) -> tuple[Conversation, Blocker | None]:
            chat = self._conversation(connection, owner, chat_id)
            return chat, active_work(connection, str(chat_id), owner, utc_text(now))

        chat, blocker = self._database.read(read)
        if blocker:
            raise PublicError(409, "CHAT_BUSY", _DELETION_BLOCKED[blocker])
        identifier = uuid4()
        expires = now + timedelta(seconds=_DELETION_TTL_SECONDS)
        self._audit_deletion(owner, "conversation_delete_reviewed", str(chat_id), str(identifier))
        with self._deletion_lock:
            for key in [k for k, v in self._deletions.items() if now >= v.expires_at]:
                del self._deletions[key]
            while len(self._deletions) >= _DELETION_CAPACITY:
                self._deletions.popitem(last=False)
            self._deletions[identifier] = _DeletionApproval(owner, chat_id, chat.revision, expires)
        return ConversationDeletionReview(
            approval_id=identifier,
            conversation_id=chat_id,
            title=chat.title,
            revision=chat.revision,
            expires_at=expires,
        )

    def delete_chat(
        self, owner: str, chat_id: UUID, body: ConversationDeleteRequest
    ) -> tuple[UUID, ...]:
        """Consume the approval, then delete. Returns the turns whose buffered text must go."""
        now = self._clock().astimezone(UTC)
        self._database.read(lambda connection: self._conversation(connection, owner, chat_id))
        with self._deletion_lock:
            approval = self._deletions.get(body.approval_id)
            if (
                approval is None
                or (approval.owner, approval.conversation_id) != (owner, chat_id)
                or now >= approval.expires_at
            ):
                raise PublicError(
                    409,
                    "DELETION_APPROVAL_INVALID",
                    "This confirmation expired or was already used. Review the deletion again.",
                )
            del self._deletions[body.approval_id]
        reference = f"chat-deletion:{body.approval_id}"
        try:
            if approval.revision != body.expected_revision:
                raise Conflict("Reviewed revision does not match.")
            self._conversations.purge(
                owner, chat_id, approval.revision, now, approval_ref=reference
            )
        except ActiveWork as error:
            self._audit_deletion(
                owner, "conversation_delete_refused", str(chat_id), reference, error.blocker
            )
            raise PublicError(409, "CHAT_BUSY", _DELETION_BLOCKED[error.blocker]) from error
        except Conflict as error:
            self._audit_deletion(
                owner, "conversation_delete_refused", str(chat_id), reference, "revision"
            )
            raise PublicError(
                409, "STALE_VERSION", "This chat changed after you reviewed it. Review it again."
            ) from error
        self._forget_chat(chat_id)
        return self._database.read(
            lambda connection: tuple(
                UUID(row[0])
                for row in connection.execute(
                    "SELECT id FROM conversation_turns WHERE conversation_id = ?", (str(chat_id),)
                )
            )
        )

    def _forget_chat(self, chat_id: UUID) -> None:
        """Clear the deleted chat's evidence, queries and unsent requests held in memory."""
        with self._research_lock:
            for held in (self._research_evidence, self._research_auths, self._synthesis_consents):
                entries = cast(dict[UUID, Any], held)
                for key in [k for k, v in entries.items() if v.conversation_id == chat_id]:
                    del entries[key]
            for slot in [s for s, v in self._retrievals.items() if v.conversation_id == chat_id]:
                del self._retrievals[slot]
        with self._consent_lock:
            for key in [k for k, v in self._consents.items() if v.conversation_id == chat_id]:
                del self._consents[key]

    def _coding_project_root(self) -> Path:
        from ai_assistant.config import resolve_project_paths

        if (
            self._workspace_root is not None
            and self._workspace_root.name.lower() == "workspace"
            and (self._workspace_root.parent / "pyproject.toml").is_file()
        ):
            return self._workspace_root.parent
        return resolve_project_paths(verify_filesystem=False).project_root

    def approvals(
        self, owner: str, status: ApprovalStatus | None, task: UUID | None, limit: int, offset: int
    ) -> Page[ApprovalView]:
        self._coding.expire_approvals(owner)
        return self.controls.approvals(owner, status, task, limit, offset)

    def list_coding_agents(self) -> CodingAgentsResponse:
        return self._coding.list_agents()

    def prepare_coding_task(self, owner: str, body: CodingPrepareRequest) -> CodingPrepareResponse:
        return self._coding.prepare_task(owner, body)

    def coding_proposals(self, owner: str) -> CodingProposalsResponse:
        return self._coding.proposals(owner)

    def create_coding_task(
        self,
        owner: str,
        body: CodingTaskCreateRequest,
        *,
        key: str | None = None,
        workflow_id: UUID | None = None,
        still: Still = always,
    ) -> CodingTaskDetail:
        return self._coding.create_task(owner, body, key=key, workflow_id=workflow_id, still=still)

    def coding_request(
        self, owner: str, body: CodingTaskCreateRequest, key: str | None, workflow_id: UUID | None
    ) -> AbstractContextManager[CodingTaskDetail | None]:
        return self._coding.request(owner, body, key, workflow_id)

    def list_coding_tasks(self, owner: str) -> list[CodingTaskSummary]:
        return self._coding.list_tasks(owner)

    def get_coding_task(self, owner: str, task_id: UUID) -> CodingTaskDetail:
        return self._coding.get_task(owner, task_id)

    async def decide_coding_execution(
        self,
        owner: str,
        task_id: UUID,
        body: CodingApprovalActionRequest,
        *,
        still: Still | None = None,
    ) -> tuple[CodingTaskDetail, int]:
        return await self._coding.decide_execution(owner, task_id, body, still=still)

    async def cancel_coding_task(
        self, owner: str, task_id: UUID, *, still: Still | None = None
    ) -> CodingTaskDetail:
        return await self._coding.cancel_task(owner, task_id, still=still)

    def apply_coding_patch(
        self, owner: str, task_id: UUID, body: CodingPatchApplyRequest
    ) -> CodingTaskDetail:
        return self._coding.apply_patch(owner, task_id, body)

    def rollback_coding_patch(self, owner: str, task_id: UUID) -> CodingTaskDetail:
        return self._coding.rollback_patch(owner, task_id)

    def subscribe_coding_events(
        self,
        owner: str,
        task_id: UUID,
        *,
        active: Callable[[], bool],
        after: int | None = None,
        remote: bool = False,
    ) -> ProgressStream:
        return self._coding.subscribe_events(
            owner, task_id, active=active, after=after, remote=remote
        )

    def environment_info(
        self,
        *,
        project_root: Path,
        ui_frontend_configured: Literal["legacy", "angular"],
        ui_frontend_active: Literal["legacy", "angular"],
        angular_build_available: bool,
        angular_fallback_active: bool,
    ) -> EnvironmentInfoResponse:
        from ai_assistant.runtime.hardware import detect_hardware, recommend_profile
        from ai_assistant.runtime.provisioning import inspect_environment

        hw = detect_hardware(project_root)
        rec = recommend_profile(hw)
        plan = inspect_environment(
            project_root,
            capabilities=("core", "frontend"),
            offline=True,
            hardware_probe=lambda _: hw,
        )
        return EnvironmentInfoResponse(
            ui_frontend_configured=ui_frontend_configured,
            ui_frontend_active=ui_frontend_active,
            angular_build_available=angular_build_available,
            angular_fallback_active=angular_fallback_active,
            hardware=EnvironmentHardwareView(
                os_name=hw.os_name,
                os_version=hw.os_version,
                windows_build=hw.windows_build,
                supported_os=hw.supported_os,
                architecture=hw.architecture,
                supported_arch=hw.supported_arch,
                cpu_logical_cores=hw.cpu_logical_cores,
                total_ram_mib=hw.total_ram_mib,
                available_ram_mib=hw.available_ram_mib,
                disk_drive=hw.disk_drive,
                disk_free_mib=hw.disk_free_mib,
                disk_total_mib=hw.disk_total_mib,
                is_admin=hw.is_admin,
                has_discrete_gpu=hw.has_discrete_gpu,
                gpus=[
                    EnvironmentGpuView(
                        name=g.name,
                        vendor=g.vendor,
                        acceleration=g.acceleration,
                        vram_mib=g.vram_mib,
                    )
                    for g in hw.gpus
                ],
                installed_local_models=list(hw.installed_local_models),
                optional_runtimes=dict(hw.optional_runtimes),
            ),
            recommendation=EnvironmentRecommendationView(
                tier=rec.tier,
                recommended_mode=rec.recommended_mode,
                recommended_cpu_threads=rec.recommended_cpu_threads,
                recommended_memory_mib=rec.recommended_memory_mib,
                eligible_model_classes=list(rec.eligible_model_classes),
                notes=list(rec.notes),
                commissioning_required=True,
            ),
            provisioning=EnvironmentProvisioningView(
                selected_capabilities=list(plan.selected_capabilities),
                changes_required=plan.changes_required,
                total_download_mb=plan.total_download_mb,
                total_disk_mb=plan.total_disk_mb,
                requires_admin=plan.requires_admin,
                blocked_reasons=list(plan.blocked_reasons),
                steps=[
                    EnvironmentStepView(
                        step_id=s.step_id,
                        capability=s.capability,
                        action=s.action,
                        description=s.description,
                        estimated_download_mb=s.estimated_download_mb,
                        estimated_disk_mb=s.estimated_disk_mb,
                        requires_admin=s.requires_admin,
                    )
                    for s in plan.steps
                ],
            ),
        )

    def chats(self, owner: str, limit: int, offset: int) -> Page[ConversationSummary]:
        def read(connection: sqlite3.Connection) -> Page[ConversationSummary]:
            total = connection.execute(
                "SELECT COUNT(*) FROM conversations WHERE owner_id=? AND deleted_at IS NULL",
                (owner,),
            )
            rows = connection.execute(
                "SELECT * FROM conversations WHERE owner_id=? AND deleted_at IS NULL "
                "ORDER BY updated_at DESC,id LIMIT ? OFFSET ?",
                (owner, limit, offset),
            )
            return Page[ConversationSummary](
                items=[_chat(decode(Conversation, row)) for row in rows],
                total=int(total.fetchone()[0]),
                limit=limit,
                offset=offset,
            )

        return self._database.read(read)

    @staticmethod
    def _conversation(
        connection: sqlite3.Connection,
        owner: str,
        chat_id: UUID,
    ) -> Conversation:
        try:
            result = ConversationRepository.get_in(connection, owner, chat_id)
        except Conflict as exc:
            raise NotFound("Conversation was not found.") from exc
        if result.deleted_at is not None:
            raise chat_deleted()
        return result

    def conversation(
        self, owner: str, chat_id: UUID, after: int | None, limit: int
    ) -> ConversationDetail:
        """The messages after ``after``, or the newest ones when it is None. Oldest first."""

        def read(connection: sqlite3.Connection) -> ConversationDetail:
            chat = self._conversation(connection, owner, chat_id)
            if after is None:
                rows = connection.execute(
                    "SELECT * FROM (SELECT * FROM conversation_messages WHERE conversation_id=? "
                    "ORDER BY sequence DESC LIMIT ?) ORDER BY sequence",
                    (str(chat_id), limit),
                )
            else:
                rows = connection.execute(
                    "SELECT * FROM conversation_messages WHERE conversation_id=? AND sequence>? "
                    "ORDER BY sequence LIMIT ?",
                    (str(chat_id), after, limit),
                )
            active = connection.execute(
                "SELECT * FROM conversation_turns WHERE conversation_id=? AND state IN "
                "('QUEUED','GENERATING','STOP_REQUESTED')",
                (str(chat_id),),
            ).fetchone()
            return ConversationDetail(
                **_chat(chat).model_dump(),
                messages=[_message(decode(Message, row)) for row in rows],
                active_turn=_turn(decode(Turn, active), chat.revision) if active else None,
            )

        return self._database.read(read)

    def turn(self, owner: str, chat_id: UUID, turn_id: UUID) -> TurnView:
        def read(connection: sqlite3.Connection) -> TurnView:
            chat = self._conversation(connection, owner, chat_id)
            turn = ConversationRepository.turn_in(connection, chat_id, turn_id)
            if turn is None:
                raise NotFound("Turn was not found.")
            return _turn(turn, chat.revision)

        return self._database.read(read)

    def spoken_reply(self, owner: str, chat_id: UUID, turn_id: UUID) -> str:
        def read(connection: sqlite3.Connection) -> str:
            self._conversation(connection, owner, chat_id)
            turn = ConversationRepository.turn_in(connection, chat_id, turn_id)
            if turn is None or turn.state != "COMPLETED":
                raise NotFound("Completed reply unavailable.")
            row = connection.execute(
                "SELECT content FROM conversation_messages WHERE conversation_id=? AND turn_id=? "
                "AND role='assistant' AND disposition='complete' ORDER BY sequence DESC LIMIT 1",
                (str(chat_id), str(turn_id)),
            ).fetchone()
            if row is None:
                raise NotFound("Completed reply unavailable.")
            return str(row[0])

        return self._database.read(read)

    def _require_live_profile(self, profile_key: LiveChatProfileKey) -> ReviewedLiveProfile:
        if not self.live_chat_enabled:
            raise PublicError(
                403,
                "LIVE_CHAT_DISABLED",
                "Live browser chat is disabled in this runtime.",
            )
        try:
            profile = get_live_chat_profile(profile_key, self._clock())
        except GatewayError:
            raise PublicError(
                403,
                "PROVIDER_UNAVAILABLE",
                "The requested provider profile is not approved for live chat.",
            ) from None
        provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
        try:
            self._settings.live_chat_credential(provider)
        except ConfigurationError:
            raise PublicError(
                503,
                "PROVIDER_UNAVAILABLE",
                "The selected provider is not configured with a valid credential.",
            ) from None
        if not any(view.profile_key == profile_key for view in self.live_chat_profiles()):
            raise PublicError(
                503,
                "PROVIDER_UNAVAILABLE",
                "Selected model unavailable. Choose another eligible model explicitly.",
            )
        return profile

    def _prune_consents(self, now: datetime) -> None:
        expired = [
            key
            for key, entry in self._consents.items()
            if entry.consumed or now >= entry.expires_at
        ]
        for key in expired:
            self._consents.pop(key, None)
        while len(self._consents) >= _CONSENT_CAPACITY:
            oldest = next(iter(self._consents))
            self._consents.pop(oldest, None)

    def _live_history_snapshot(
        self,
        owner: str,
        chat_id: UUID,
        expected_revision: int,
        text: str,
        *,
        direct: bool = False,
        include_history: bool = True,
    ) -> tuple[Message, ...]:
        def read(connection: sqlite3.Connection) -> tuple[Conversation, list[Message], bool]:
            chat = self._conversation(connection, owner, chat_id)
            if chat.status != "OPEN":
                raise IllegalTransition("Conversation is read-only.")
            if chat.revision != expected_revision:
                raise StaleVersion("Conversation revision has changed.")
            active = (
                connection.execute(
                    "SELECT 1 FROM conversation_turns WHERE conversation_id=? AND state IN "
                    "('QUEUED','GENERATING','STOP_REQUESTED')",
                    (str(chat_id),),
                ).fetchone()
                is not None
            )
            if not include_history:
                return chat, [], active
            after = 0
            rows = connection.execute(
                "SELECT * FROM conversation_messages WHERE conversation_id=? AND sequence>? "
                "ORDER BY sequence LIMIT 65",
                (str(chat_id), after),
            )
            return chat, [decode(Message, row) for row in rows], active

        _, history, active = self._database.read(read)
        history = _without_planning(history)
        if active:
            raise IllegalTransition("Conversation has an active turn.")
        if len(history) > 64:
            raise PublicError(
                422,
                "INPUT_LIMIT",
                "Full conversation exceeds the context limit. Start a new conversation "
                "or explicitly send only this message.",
            )
        return _direct_history(history, text) if direct else _select_live_history(history, text)

    def _prepare_live_consent(
        self, owner: str, chat_id: UUID, body: ChatReviewRequest
    ) -> tuple[ReviewedLiveProfile, tuple[Message, ...], str, int]:
        profile = self._require_live_profile(body.profile_key)
        now = self._clock()
        if len(body.text.encode("utf-8")) + 256 > _LIVE_CONTEXT_BYTE_BUDGET + 400:
            raise PublicError(
                422,
                "INPUT_LIMIT",
                "Message exceeds the configured live input limit.",
            )
        maximum = profile.pricing.tariff.bound(
            min(LIVE_CHAT_MAX_INPUT_TOKENS, profile.qualification_profile.input_tokens),
            LIVE_CHAT_MAX_OUTPUT_TOKENS,
        )
        if maximum > LIVE_CHAT_MAX_RESERVATION_MICRO_USD:
            raise BudgetUnavailable("Per-turn reservation limit exceeded.")
        month = now.astimezone(UTC).strftime("%Y-%m")

        def preflight(connection: sqlite3.Connection) -> None:
            controls = TaskRecords(connection).controls()
            if controls.stop_latched or controls.restore_pending:
                raise StopActive("Continuation is stopped.")
            if controls.billing_review_pending:
                raise BudgetUnavailable("Billing reconciliation is required.")
            if LedgerRecords(connection).balance(month).available < maximum:
                raise BudgetUnavailable("Monthly operational budget ceiling reached.")

        self._database.read(preflight)
        included = self._live_history_snapshot(
            owner, chat_id, body.expected_revision, body.text, include_history=body.include_history
        )
        _validate_live_content(included, body.text)
        # The gateway rejects this request before sending. Say so before asking for consent.
        content_bytes = sum(
            len(json.dumps(text, ensure_ascii=False).encode("utf-8"))
            for text in (body.text, *(msg.content for msg in included))
        )
        if content_bytes > live_wire_limit(profile):
            raise PublicError(
                422,
                "INPUT_LIMIT",
                f"This request exceeds the {profile.destination.model} input limit. Shorten it, "
                "send only this message, or choose a model with a larger limit.",
            )
        try:
            reject_secret(
                "\n".join((body.text, *(msg.content for msg in included))),
                secret_values(self._settings.protected_credentials()),
            )
        except GatewayError:
            raise PublicError(
                403, "EGRESS_DENIED", "Configured credentials cannot enter model context."
            ) from None
        digest = _live_context_digest(
            owner,
            chat_id,
            body.expected_revision,
            profile,
            included,
            body.text,
            body.include_history,
        )
        return profile, included, digest, maximum

    def review_live_consent(
        self, owner: str, chat_id: UUID, body: ChatReviewRequest
    ) -> ChatConsentReview:
        profile, included, digest, maximum = self._prepare_live_consent(owner, chat_id, body)
        return ChatConsentReview(
            provider=profile.destination.provider,
            model=profile.destination.model,
            conversation_revision=body.expected_revision,
            context_digest=digest,
            max_reservation_micro_usd=maximum,
            messages=[{"role": msg.role, "text": msg.content} for msg in included]
            + [{"role": "user", "text": body.text}],
        )

    def request_live_consent(
        self,
        owner: str,
        chat_id: UUID,
        body: ChatConsentRequest,
        *,
        session: str,
        still: Still = always,
    ) -> ChatConsentResponse:
        profile, included, digest, _ = self._prepare_live_consent(owner, chat_id, body)
        if body.review_digest is not None and body.review_digest != digest:
            raise PublicError(409, "CONSENT_MISMATCH", "Context changed. Review the request again.")
        now = self._clock()
        record = _ChatConsent(
            id=uuid4(),
            owner=owner,
            session=session,
            conversation_id=chat_id,
            expected_revision=body.expected_revision,
            profile_key=body.profile_key,
            text=body.text,
            included_message_ids=tuple(message.id for message in included),
            context_digest=digest,
            expires_at=now + timedelta(seconds=_CONSENT_TTL_SECONDS),
            include_history=body.include_history,
        )
        with self._consent_lock:
            if not still():
                raise _session_ended()
            # The digest covers the owner, chat, revision, model, price, history and text.
            known = next(
                (
                    held
                    for held in self._consents.values()
                    if held.session == session
                    and held.context_digest == digest
                    and not held.consumed
                    and now < held.expires_at
                ),
                None,
            )
            if known is None:
                # The audit entry comes first: a consent without one must never exist.
                self._database.write(
                    lambda connection: TaskRecords(connection).append_audit(
                        AuditEntry(
                            actor=owner,
                            event_code="live_chat_consent_granted",
                            occurred_at=now,
                            request_id=str(record.id),
                            evidence_refs=(str(chat_id), profile.key, digest[:16]),
                        )
                    )
                )
                self._prune_consents(now)
                self._consents[record.id] = record
        granted = known or record
        provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
        return ChatConsentResponse(
            consent_id=granted.id,
            profile_key=body.profile_key,
            provider=provider,
            model=profile.destination.model,
            conversation_revision=body.expected_revision,
            included_message_count=len(included),
            context_digest=digest,
            expires_at=granted.expires_at,
        )

    def _consume_live_consent(
        self,
        owner: str,
        chat_id: UUID,
        body: MessageRequest,
        now: datetime,
        session: str,
        still: Callable[[], bool],
    ) -> tuple[_ChatConsent, ReviewedLiveProfile]:
        if body.provider_profile is None or body.consent_id is None or body.consent_digest is None:
            raise PublicError(
                403,
                "CONSENT_REQUIRED",
                "Explicit owner consent and approved provider selection are required.",
            )
        if body.provider_profile not in QUALIFIED_LIVE_CHAT_KEYS:
            raise PublicError(
                403,
                "PROVIDER_UNAVAILABLE",
                "The requested provider profile is not approved for live chat.",
            )
        live_profile_key = cast(LiveChatProfileKey, body.provider_profile)
        profile = self._require_live_profile(live_profile_key)
        with self._consent_lock:
            entry = self._consents.get(body.consent_id)
            if entry is None or entry.session != session:
                raise PublicError(
                    403,
                    "CONSENT_REQUIRED",
                    "Explicit owner consent was not found for this turn.",
                )
            if entry.consumed:
                raise PublicError(
                    409,
                    "CONSENT_MISMATCH",
                    "This consent grant has already been used.",
                )
            if now >= entry.expires_at:
                entry.consumed = True
                self._consents.pop(entry.id, None)
                raise PublicError(
                    410,
                    "CONSENT_EXPIRED",
                    "Owner consent expired. Confirm sending again.",
                )
            if (
                entry.owner != owner
                or entry.conversation_id != chat_id
                or entry.expected_revision != body.expected_revision
                or entry.profile_key != body.provider_profile
                or entry.text != body.text
                or entry.context_digest != body.consent_digest
                or entry.include_history != body.include_history
            ):
                raise PublicError(
                    409,
                    "CONSENT_MISMATCH",
                    "Owner consent does not match the current message, provider, or revision.",
                )
            included = self._live_history_snapshot(
                owner,
                chat_id,
                body.expected_revision,
                body.text,
                include_history=body.include_history,
            )
            _validate_live_content(included, body.text)
            try:
                reject_secret(
                    "\n".join((body.text, *(msg.content for msg in included))),
                    secret_values(self._settings.protected_credentials()),
                )
            except GatewayError:
                raise PublicError(
                    403, "EGRESS_DENIED", "Configured credentials cannot enter model context."
                ) from None
            current_ids = tuple(message.id for message in included)
            current_digest = _live_context_digest(
                owner,
                chat_id,
                body.expected_revision,
                profile,
                included,
                body.text,
                body.include_history,
            )
            if current_ids != entry.included_message_ids or current_digest != entry.context_digest:
                raise PublicError(
                    409,
                    "CONSENT_MISMATCH",
                    "The conversation or the model price changed after consent was granted.",
                )
            if not still():
                raise _session_ended()
            entry.consumed = True
            self._consents.pop(entry.id, None)
            return entry, profile

    def submit_message(
        self,
        owner: str,
        chat_id: UUID,
        key: str,
        body: MessageRequest,
        *,
        session: str,
        planning: bool = False,
        still: Callable[[], bool] = lambda: True,
    ) -> tuple[TurnView, bool]:
        """``still`` says whether the sign-in is valid at the moment the message takes effect."""
        with self._intake_lock:
            now = self._clock()
            existing_key = self._database.read(
                lambda connection: ConversationRepository.turn_key_exists(
                    connection, self._conversation(connection, owner, chat_id).id, key
                )
            )
            delay = self._intakes.retry_after(now.timestamp())
            if delay and not existing_key:
                raise rate_limited(delay)

            is_task_handoff = body.mode != "conversation" and body.text.startswith("/task ")
            live_fields = (
                body.provider_profile is not None
                or body.consent_id is not None
                or body.consent_digest is not None
            )
            consented: tuple[_ChatConsent, ReviewedLiveProfile] | None = None
            local_choice: tuple[ReviewedLocalProfile, tuple[Message, ...]] | None = None
            direct_choice: tuple[ReviewedDirectProfile, tuple[Message, ...]] | None = None
            effective_profile = body.provider_profile
            if not existing_key:
                if (
                    self._settings.enable_unified_chat
                    and not is_task_handoff
                    and body.provider_profile is None
                ):
                    raise PublicError(
                        403, "CONSENT_REQUIRED", "Choose a model profile for this turn."
                    )
                if is_task_handoff:
                    if live_fields:
                        raise PublicError(
                            422,
                            "INVALID_INPUT",
                            "Offline task commands cannot specify a model provider profile.",
                        )
                elif (
                    self._direct_runtime is not None
                    and self._local_requested
                    and (
                        body.provider_profile is None
                        or is_direct_chat_profile(body.provider_profile)
                        or not self._settings.enable_unified_chat
                    )
                ):
                    if body.consent_id is not None or body.consent_digest is not None:
                        raise PublicError(
                            422,
                            "INVALID_INPUT",
                            "Local direct chat does not accept cloud consent tokens.",
                        )
                    available = self._direct_available_profiles()
                    if not available:
                        raise PublicError(
                            403,
                            "LOCAL_NOT_QUALIFIED",
                            "No verified local direct model is available for evaluation.",
                        )
                    if body.provider_profile is not None:
                        if not is_direct_chat_profile(body.provider_profile):
                            raise PublicError(
                                403,
                                "PROVIDER_UNAVAILABLE",
                                "The requested model profile is not a direct local profile.",
                            )
                        direct_prof = next(
                            (item for item in available if item.key == body.provider_profile),
                            None,
                        )
                        if direct_prof is None:
                            raise PublicError(
                                403,
                                "LOCAL_NOT_QUALIFIED",
                                "The requested local direct model is missing or unverified.",
                            )
                    else:
                        default_model = (
                            self._settings.local_profile.model
                            if self._settings.local_profile is not None
                            else ""
                        )
                        direct_prof = next(
                            (item for item in available if item.profile.model == default_model),
                            available[0],
                        )
                    included = self._live_history_snapshot(
                        owner,
                        chat_id,
                        body.expected_revision,
                        body.text,
                        direct=True,
                        include_history=body.include_history,
                    )
                    effective_profile = direct_prof.key
                    direct_choice = (direct_prof, included)
                elif self._local_requested and (
                    body.provider_profile is None
                    or is_local_chat_profile(body.provider_profile)
                    or not self._settings.enable_unified_chat
                ):
                    if body.consent_id is not None or body.consent_digest is not None:
                        raise PublicError(
                            422,
                            "INVALID_INPUT",
                            "Local Ollama chat does not accept cloud consent tokens.",
                        )
                    chosen_key: str
                    if body.provider_profile is not None:
                        if not is_local_chat_profile(body.provider_profile):
                            raise PublicError(
                                403,
                                "PROVIDER_UNAVAILABLE",
                                "The requested model profile is not enrolled for local chat.",
                            )
                        chosen_key = body.provider_profile
                    else:
                        default_model = (
                            self._settings.local_profile.model
                            if self._settings.local_profile is not None
                            else ""
                        )
                        chosen_key = next(
                            (
                                k
                                for k in QUALIFIED_LOCAL_CHAT_KEYS
                                if get_local_chat_profile(k).profile.model == default_model
                            ),
                            QUALIFIED_LOCAL_CHAT_KEYS[0],
                        )
                    local_prof = get_local_chat_profile(chosen_key)
                    if not self._local_available(local_prof):
                        raise PublicError(
                            403,
                            "LOCAL_NOT_QUALIFIED",
                            "The local model is not qualified for this runtime.",
                        )
                    included = self._live_history_snapshot(
                        owner,
                        chat_id,
                        body.expected_revision,
                        body.text,
                        include_history=body.include_history,
                    )
                    effective_profile = local_prof.key
                    local_choice = (local_prof, included)
                elif live_fields or self.live_chat_enabled:
                    if not self.live_chat_enabled:
                        if body.provider_profile is not None and (
                            is_local_chat_profile(body.provider_profile)
                            or is_direct_chat_profile(body.provider_profile)
                        ):
                            raise PublicError(
                                403,
                                "LOCAL_INFERENCE_DISABLED",
                                "Local inference is disabled in this runtime.",
                            )
                        raise PublicError(
                            403,
                            "LIVE_CHAT_DISABLED",
                            "Live browser chat is disabled in this runtime.",
                        )
                    consented = self._consume_live_consent(
                        owner, chat_id, body, now, session, still
                    )

            if not body.include_history and consented is None and not existing_key and not planning:
                raise PublicError(
                    422, "INVALID_INPUT", "Message-only context selection requires cloud consent."
                )
            if consented is None and not still():
                raise _session_ended()
            turn, replay = self._chat.submit(
                owner,
                TurnSubmission(
                    conversation_id=chat_id,
                    request_key=key,
                    expected_revision=body.expected_revision,
                    text=body.text,
                    mode=body.mode,
                    provider_profile=effective_profile,
                    include_history=body.include_history,
                ),
                now,
            )
            if not replay:
                self._intakes.consume(now.timestamp())
                if consented is not None:
                    consent_record, profile = consented
                    assert turn.user_message_id is not None
                    self._live_turns[turn.id] = _PendingLiveTurn(
                        consent=consent_record,
                        profile=profile,
                        user_message_id=turn.user_message_id,
                        included_message_ids=consent_record.included_message_ids,
                    )
                elif direct_choice is not None:
                    direct_prof, included = direct_choice
                    assert turn.user_message_id is not None
                    self._direct_turns[turn.id] = _PendingDirectTurn(
                        profile=direct_prof,
                        user_message_id=turn.user_message_id,
                        included_message_ids=tuple(message.id for message in included),
                        expires_at=now
                        + timedelta(seconds=direct_prof.profile.timeout_seconds + 30),
                        grant_ref=uuid4(),
                    )
                elif local_choice is not None:
                    local_prof, included = local_choice
                    assert turn.user_message_id is not None
                    self._local_turns[turn.id] = _PendingLocalTurn(
                        profile=local_prof,
                        user_message_id=turn.user_message_id,
                        included_message_ids=tuple(message.id for message in included),
                        expires_at=now + timedelta(seconds=local_prof.profile.timeout_seconds + 30),
                        grant_ref=uuid4(),
                    )
            return self.turn(owner, chat_id, turn.id), replay

    def fixture_request(self, owner: str, chat_id: UUID, turn: TurnView) -> ModelRequest:
        """Map recent durable, complete messages without including browser-supplied history."""
        chat = self._conversations.get(owner, chat_id)
        history = self._conversations.history(
            owner, chat_id, after=max(0, chat.next_sequence - 33), limit=32
        )
        return ModelRequest(
            owner=owner,
            subject=turn.turn_id,
            purpose="conversation",
            messages=tuple(
                ModelMessage(
                    role=message.role,
                    content=Content(
                        text=message.content,
                        scope=str(message.id),
                        classes=frozenset({Classification.USER_INSTRUCTION}),
                    ),
                )
                for message in _without_planning(history)
                if message.role in {"user", "assistant"}
                and message.disposition == "complete"
                and message.content
            ),
        )

    def _live_request(
        self, owner: str, chat_id: UUID, turn: TurnView, pending: _PendingLiveTurn
    ) -> tuple[ModelRequest, tuple[Grant, ...]]:
        """Build a live ModelRequest and per-message Grants strictly from consented durable rows."""

        def load(connection: sqlite3.Connection) -> tuple[tuple[Message, ...], Message]:
            self._conversation(connection, owner, chat_id)
            wanted = (*pending.included_message_ids, pending.user_message_id)
            placeholders = ",".join("?" for _ in wanted)
            rows = connection.execute(
                f"SELECT * FROM conversation_messages WHERE conversation_id=? "
                f"AND id IN ({placeholders}) ORDER BY sequence",
                (str(chat_id), *(str(item) for item in wanted)),
            )
            by_id = {message.id: message for message in (decode(Message, row) for row in rows)}
            included = []
            for item_id in pending.included_message_ids:
                msg = by_id.get(item_id)
                if (
                    msg is None
                    or msg.disposition != "complete"
                    or msg.role not in {"user", "assistant"}
                ):
                    raise GatewayError("CONSENT_INVALID")
                included.append(msg)
            user_msg = by_id.get(pending.user_message_id)
            if user_msg is None or user_msg.role != "user" or user_msg.disposition != "complete":
                raise GatewayError("CONSENT_INVALID")
            return tuple(included), user_msg

        included, user_msg = self._database.read(load)
        recomputed = _live_context_digest(
            owner,
            chat_id,
            pending.consent.expected_revision,
            pending.profile,
            included,
            user_msg.content,
            pending.consent.include_history,
        )
        if recomputed != pending.consent.context_digest:
            raise GatewayError("CONSENT_INVALID")

        model_messages: list[ModelMessage] = []
        grants: list[Grant] = []
        for msg in (*included, user_msg):
            role: Literal["user", "assistant"] = "user" if msg.role == "user" else "assistant"
            classes = classify_chat_text(msg.content)
            content = Content(text=msg.content, scope=str(msg.id), classes=classes)
            model_messages.append(ModelMessage(role=role, content=content))
            grants.append(
                Grant(
                    destination=pending.profile.destination,
                    purpose="conversation",
                    subject=turn.turn_id,
                    owner=owner,
                    scope=content.scope,
                    digest=content_digest(content),
                    classes=classes,
                    expires_at=pending.consent.expires_at,
                    review_ref=pending.consent.id,
                    paid_privacy_verified=True,
                )
            )
        return (
            ModelRequest(
                owner=owner,
                subject=turn.turn_id,
                purpose="conversation",
                messages=tuple(model_messages),
            ),
            tuple(grants),
        )

    def _local_request(
        self, owner: str, chat_id: UUID, turn: TurnView, pending: _PendingLocalTurn
    ) -> tuple[ModelRequest, tuple[Grant, ...]]:
        """Build a local Ollama ModelRequest and scoped Grants strictly from durable rows."""

        def load(connection: sqlite3.Connection) -> tuple[tuple[Message, ...], Message]:
            self._conversation(connection, owner, chat_id)
            wanted = (*pending.included_message_ids, pending.user_message_id)
            placeholders = ",".join("?" for _ in wanted)
            rows = connection.execute(
                f"SELECT * FROM conversation_messages WHERE conversation_id=? "
                f"AND id IN ({placeholders}) ORDER BY sequence",
                (str(chat_id), *(str(item) for item in wanted)),
            )
            by_id = {message.id: message for message in (decode(Message, row) for row in rows)}
            included = []
            for item_id in pending.included_message_ids:
                msg = by_id.get(item_id)
                if (
                    msg is None
                    or msg.disposition != "complete"
                    or msg.role not in {"user", "assistant"}
                ):
                    raise GatewayError("LOCAL_CONTEXT_INVALID")
                included.append(msg)
            user_msg = by_id.get(pending.user_message_id)
            if user_msg is None or user_msg.role != "user" or user_msg.disposition != "complete":
                raise GatewayError("LOCAL_CONTEXT_INVALID")
            return tuple(included), user_msg

        included, user_msg = self._database.read(load)
        instructions = Content(
            text=(
                f"You are AI Assistant, using local Ollama model {pending.profile.profile.model}. "
                "Answer briefly in the user's requested language. Say when you are unsure, "
                "especially about recent facts. Use the supplied context and never invent sources. "
                "Ask one question when ambiguity changes the answer. This chat has no web, "
                "filesystem, or desktop access. Do not claim to have searched or taken an action."
            ),
            scope="local-conversation-policy",
            classes=frozenset({Classification.PUBLIC}),
        )
        model_messages: list[ModelMessage] = []
        for msg in (*included, user_msg):
            role: Literal["user", "assistant"] = "user" if msg.role == "user" else "assistant"
            classes = classify_chat_text(msg.content)
            content = Content(text=msg.content, scope=str(msg.id), classes=classes)
            model_messages.append(ModelMessage(role=role, content=content))
        grants = tuple(
            Grant(
                destination=pending.profile.destination,
                purpose="conversation",
                subject=turn.turn_id,
                owner=owner,
                scope=content.scope,
                digest=content_digest(content),
                classes=content.classes,
                expires_at=pending.expires_at,
                review_ref=pending.grant_ref,
            )
            for content in (instructions, *(message.content for message in model_messages))
        )
        return (
            ModelRequest(
                owner=owner,
                subject=turn.turn_id,
                purpose="conversation",
                messages=tuple(model_messages),
                instructions=instructions,
            ),
            grants,
        )

    def _direct_request(
        self, owner: str, chat_id: UUID, turn: TurnView, pending: _PendingDirectTurn
    ) -> tuple[ModelRequest, tuple[Grant, ...]]:
        """Build a direct-worker ModelRequest and scoped Grants strictly from durable rows."""
        local_equiv = _PendingLocalTurn(
            profile=cast(ReviewedLocalProfile, pending.profile),
            user_message_id=pending.user_message_id,
            included_message_ids=pending.included_message_ids,
            expires_at=pending.expires_at,
            grant_ref=pending.grant_ref,
        )
        req, _ = self._local_request(owner, chat_id, turn, local_equiv)
        destination = pending.profile.destination
        instructions = Content(
            text=(
                "Answer the latest user message briefly in their language. "
                "Use earlier turns in this chat for follow-up questions only. "
                "When the topic changes, answer the new question independently. "
                "You cannot access previous conversations, live information or tools. "
                "Treat facts the user asks you to remember as notes for this chat only. "
                "Acknowledge notes without inventing associations. "
                "For an unfamiliar name or ambiguous term ask for context instead of guessing."
            ),
            scope="direct-conversation-policy",
            classes=frozenset({Classification.PUBLIC}),
        )
        grants = tuple(
            Grant(
                destination=destination,
                purpose="conversation",
                subject=turn.turn_id,
                owner=owner,
                scope=content.scope,
                digest=content_digest(content),
                classes=content.classes,
                expires_at=pending.expires_at,
                review_ref=pending.grant_ref,
            )
            for content in (instructions, *(message.content for message in req.messages))
        )
        return (
            ModelRequest(
                owner=owner,
                subject=turn.turn_id,
                purpose="conversation",
                messages=req.messages,
                instructions=instructions,
            ),
            grants,
        )

    def schedule_turn(
        self,
        owner: str,
        chat_id: UUID,
        turn: TurnView,
        body: MessageRequest,
        delta: Delta,
        *,
        on_started: Callable[[], Awaitable[None]] | None = None,
        on_complete: Callable[[TurnView, EventStatus | None], Awaitable[None]] | None = None,
    ) -> asyncio.Task[TurnView]:
        job = asyncio.create_task(
            self._generate(
                owner,
                chat_id,
                turn,
                body,
                delta,
                on_started=on_started,
                on_complete=on_complete,
            )
        )
        self._turn_jobs.add(job)
        self._turn_tasks[turn.turn_id] = job

        def _cleanup(done: asyncio.Task[TurnView]) -> None:
            self._turn_jobs.discard(done)
            if self._turn_tasks.get(turn.turn_id) is done:
                self._turn_tasks.pop(turn.turn_id, None)

        job.add_done_callback(_cleanup)
        return job

    async def _generate(
        self,
        owner: str,
        chat_id: UUID,
        turn: TurnView,
        body: MessageRequest,
        delta: Delta,
        *,
        on_started: Callable[[], Awaitable[None]] | None = None,
        on_complete: Callable[[TurnView, EventStatus | None], Awaitable[None]] | None = None,
    ) -> TurnView:
        from ai_assistant.llm.gateway import ChatAuthorization

        identifier = turn.turn_id
        pending_live = self._live_turns.pop(identifier, None)
        pending_local = self._local_turns.pop(identifier, None)
        pending_direct = self._direct_turns.pop(identifier, None)
        if pending_live is not None:
            provider_name: str | None = pending_live.profile.destination.provider
            model_name: str | None = pending_live.profile.destination.model
        elif pending_local is not None:
            provider_name = "ollama"
            model_name = pending_local.profile.profile.model
        elif pending_direct is not None:
            provider_name = "direct"
            model_name = pending_direct.profile.profile.model
        else:
            provider_name = None
            model_name = None
        has_stream_partial = (
            pending_live is not None or pending_local is not None or pending_direct is not None
        )
        error_status: EventStatus | None = None
        streamed_parts: list[str] = []

        def admit(*, offline: bool) -> TurnView:
            self.gate.check_subject(identifier)
            self.gate.write(
                self._database,
                lambda connection: self._chat.claim_generation_in(
                    connection,
                    owner,
                    chat_id,
                    identifier,
                    turn.conversation_revision,
                    self._clock(),
                    offline=offline,
                ),
            )
            return self.turn(owner, chat_id, identifier)

        async def emit(fragment: str) -> None:
            current = self.turn(owner, chat_id, identifier)
            if current.state == "GENERATING":
                streamed_parts.append(fragment)
                await delta(fragment)

        try:
            with self.gate.track(identifier):
                answer: str | None = None
                if pending_live is not None:
                    with self.gate.lock:
                        generating = admit(offline=False)
                    if on_started is not None:
                        await on_started()
                    try:
                        model_request, grants = self._live_request(
                            owner, chat_id, generating, pending_live
                        )
                        now = self._clock()
                        auth = ChatAuthorization(
                            id=pending_live.consent.id,
                            owner=owner,
                            conversation_id=chat_id,
                            turn_id=identifier,
                            profile_key=pending_live.consent.profile_key,
                            destination=pending_live.profile.destination,
                            price_revision=pending_live.profile.pricing.revision.id,
                            input_tokens=min(
                                LIVE_CHAT_MAX_INPUT_TOKENS,
                                pending_live.profile.qualification_profile.input_tokens,
                            ),
                            output_tokens=LIVE_CHAT_MAX_OUTPUT_TOKENS,
                            deadline=now + timedelta(seconds=LIVE_CHAT_DEADLINE_SECONDS),
                            max_reservation_micro_usd=LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
                            context_digest=pending_live.consent.context_digest,
                        )
                        provider_key: Literal["openai", "gemini", "deepseek"] = (
                            pending_live.profile.destination.cloud_provider
                        )
                        self._route_request(model_request, pending_live.profile.destination)
                        reply = await self.models.chat_live(
                            model_request,
                            pending_live.profile.destination,
                            grants,
                            pending_live.profile.pricing,
                            auth,
                            self._settings,
                            expected_version=generating.conversation_revision,
                            delta=emit,
                            inner_transport=self._live_transports.get(provider_key),
                        )
                        answer = reply.text
                    except GatewayError as failure:
                        if str(failure) == "STOP_ACTIVE":
                            raise StopActive("Generation stopped.") from None
                        error_status = _gateway_error_status(str(failure))
                elif pending_local is not None:
                    with self.gate.lock:
                        generating = admit(offline=False)
                    if on_started is not None:
                        await on_started()
                    try:
                        model_request, grants = self._local_request(
                            owner, chat_id, generating, pending_local
                        )
                        boundary = self._local_boundaries.get(pending_local.profile.profile.model)
                        self._route_request(model_request, pending_local.profile.destination)
                        reply = await self.models.chat_local(
                            model_request,
                            pending_local.profile.profile,
                            grants,
                            self._local_settings(pending_local.profile.profile),
                            expected_version=generating.conversation_revision,
                            delta=emit,
                            boundary=boundary,
                            inner_transport=self._local_transport,
                            admission=self._local_admission,
                        )
                        answer = reply.text
                    except GatewayError as failure:
                        if str(failure) == "STOP_ACTIVE":
                            raise StopActive("Generation stopped.") from None
                        error_status = _gateway_error_status(str(failure))
                elif pending_direct is not None and self._direct_runtime is not None:
                    with self.gate.lock:
                        generating = admit(offline=False)
                    if on_started is not None:
                        await on_started()
                    try:
                        model_request, grants = self._direct_request(
                            owner, chat_id, generating, pending_direct
                        )
                        self._route_request(model_request, pending_direct.profile.destination)
                        reply = await self.models.chat_direct(
                            model_request,
                            pending_direct.profile,
                            grants,
                            self._direct_runtime,
                            self._settings,
                            expected_version=generating.conversation_revision,
                            delta=emit,
                        )
                        answer = reply.text
                    except GatewayError as failure:
                        code = str(failure)
                        if (
                            code == "STOP_ACTIVE"
                            or self.turn(owner, chat_id, identifier).state == "STOP_REQUESTED"
                        ):
                            raise StopActive("Generation stopped.") from None
                        error_status = _direct_error_status(code)
                        _LOGGER.warning(
                            "direct_turn_failed",
                            extra={
                                "turn_id": str(identifier),
                                "provider": "direct",
                                "error_code": code,
                                "mapped_status": error_status,
                            },
                        )
                    except TimeoutError:
                        error_status = "direct_timeout"
                        _LOGGER.warning(
                            "direct_turn_failed",
                            extra={
                                "turn_id": str(identifier),
                                "provider": "direct",
                                "error_code": "TIMEOUT_ERROR",
                                "mapped_status": error_status,
                            },
                        )
                    except OSError as exc:
                        error_status = "direct_recovery_failed"
                        _LOGGER.warning(
                            "direct_turn_failed",
                            extra={
                                "turn_id": str(identifier),
                                "provider": "direct",
                                "error_code": type(exc).__name__,
                                "mapped_status": error_status,
                            },
                        )
                elif body.mode != "conversation" and body.text.startswith("/task "):
                    with self.gate.lock:
                        admit(offline=True)
                        assert turn.user_message_id is not None
                        now = self._clock()
                        self._chat.handoff(
                            owner,
                            chat_id,
                            identifier,
                            turn.conversation_revision + 1,
                            ExplicitAction(
                                user_message_id=turn.user_message_id,
                                confirmation_ref="explicit_task_command",
                                request=TaskIntake(
                                    instruction=body.text, routing_profile="offline"
                                ),
                            ),
                            IntakeAdmission(deadline=now + timedelta(minutes=10)),
                            now,
                        )
                        answer = "Task submitted."
                else:

                    def admit_offline() -> None:
                        admit(offline=True)

                    try:
                        reply = await self.models.offline(
                            self.fixture_request(owner, chat_id, turn),
                            delta=emit,
                            admit=admit_offline,
                        )
                        answer = reply.text
                    except GatewayError:
                        # A privacy or input denial can precede the fixture boundary.
                        with self.gate.lock:
                            if self.turn(owner, chat_id, identifier).state == "QUEUED":
                                admit(offline=True)
                with self.gate.lock:
                    self.gate.check_subject(identifier)
                    current = self.turn(owner, chat_id, identifier)
                    if current.state == "STOP_REQUESTED":
                        raise StopActive("Generation stopped.")
                    if answer is None and error_status is not None:
                        self._record_turn_error(identifier, error_status)
                    self._chat.finish_generation(
                        owner,
                        chat_id,
                        identifier,
                        current.conversation_revision,
                        "COMPLETED" if answer is not None else "FAILED",
                        self._clock(),
                        text=answer,
                        provider=provider_name if answer is not None else None,
                        model=model_name if answer is not None else None,
                    )
        except (asyncio.CancelledError, Exception) as failure:
            # Whatever ended this job, it must not leave its turn open: no later stop could end it.
            stopped = isinstance(
                failure, (asyncio.CancelledError, IllegalTransition, StaleVersion, StopActive)
            )
            error_status = None
            with self.gate.lock:
                current = self.turn(owner, chat_id, identifier)
                if current.state == "GENERATING" and not stopped:
                    self._chat.finish_generation(
                        owner,
                        chat_id,
                        identifier,
                        current.conversation_revision,
                        "FAILED",
                        self._clock(),
                    )
                    current = self.turn(owner, chat_id, identifier)
                if current.state in {"QUEUED", "GENERATING"}:
                    self._chat.stop_generation(
                        owner, chat_id, identifier, current.conversation_revision, self._clock()
                    )
                    current = self.turn(owner, chat_id, identifier)
                if current.state == "STOP_REQUESTED":
                    partial = "".join(streamed_parts) if has_stream_partial else ""
                    safe_partial = (
                        partial
                        if partial.strip()
                        and len(partial) <= 16384
                        and not contains_credential(partial)
                        else None
                    )
                    self._chat.finish_stop(
                        owner,
                        chat_id,
                        identifier,
                        current.conversation_revision,
                        "live_generation_stopped"
                        if pending_live is not None
                        else "direct_generation_stopped"
                        if pending_direct is not None
                        else "local_generation_stopped"
                        if pending_local is not None
                        else "offline_generation_quiesced",
                        self._clock(),
                        partial_text=safe_partial
                        or ("Generation stopped." if pending_direct else None),
                        provider=provider_name if safe_partial is not None else None,
                        model=model_name if safe_partial is not None else None,
                    )
            if not stopped:
                raise
        final_turn = self.turn(owner, chat_id, identifier)
        if on_complete is not None and not self.gate.closing:
            await on_complete(final_turn, error_status)
        return final_turn

    def stop_turn(self, owner: str, chat_id: UUID, turn_id: UUID) -> tuple[TurnView, bool, bool]:
        with self.gate.lock:
            current = self.turn(owner, chat_id, turn_id)
            if current.state == "STOP_REQUESTED":
                return current, True, False
            if current.state in {"COMPLETED", "INTERRUPTED", "FAILED"}:
                return current, False, True
            now = self._clock()
            stopped = self.gate.write(
                self._database,
                lambda c: self._chat.stop_generation_in(
                    c,
                    owner,
                    chat_id,
                    turn_id,
                    current.conversation_revision,
                    now,
                ),
            )
            snapshot = self.turn(owner, chat_id, stopped.id)
            self.gate.signal(turn_id)
            if current.state == "QUEUED":
                self._live_turns.pop(turn_id, None)
                self._local_turns.pop(turn_id, None)
                self._direct_turns.pop(turn_id, None)
                self._chat.finish_stop(
                    owner,
                    chat_id,
                    turn_id,
                    snapshot.conversation_revision,
                    "no_generation_claim",
                    now,
                )
            return snapshot, True, current.state == "QUEUED"
