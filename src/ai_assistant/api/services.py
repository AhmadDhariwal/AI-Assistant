"""Application adapters for HTTP reads, lifecycle mutations and disabled runtime ports."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cached_property
from threading import RLock
from typing import TYPE_CHECKING, Literal, Protocol, cast
from uuid import UUID, uuid4

import httpx

from ai_assistant.api.auth import RateWindow
from ai_assistant.api.errors import PublicError, rate_limited
from ai_assistant.api.events import EventStatus
from ai_assistant.api.schemas import (
    Answer,
    ApprovalDecision,
    ApprovalStatus,
    ApprovalView,
    AuditView,
    ChatConsentRequest,
    ChatConsentResponse,
    ConversationDetail,
    ConversationSummary,
    InputQuestion,
    LiveChatProfileView,
    LocalChatProfileView,
    LocalModelStatus,
    MessageRequest,
    MessageView,
    Page,
    ProviderCapability,
    Reconcile,
    ResumeRequest,
    StepSummary,
    StopRequest,
    StopResponse,
    SystemStatus,
    TaskDetail,
    TaskRequest,
    TaskSummary,
    TurnView,
)
from ai_assistant.config import (
    ConfigurationError,
    LocalProfile,
    Settings,
    is_ci_environment,
    load_local_ollama_settings,
    valid_live_api_key,
)
from ai_assistant.domain.conversations import ConversationManager, ExplicitAction, TurnSubmission
from ai_assistant.domain.lifecycle import (
    BudgetUnavailable,
    EffectEvidence,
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
)
from ai_assistant.llm.routing import Candidate, LocalEvidence, route
from ai_assistant.llm.runtime_admission import RuntimeAdmission
from ai_assistant.llm.secrets import reject_secret, secret_values
from ai_assistant.runtime.control import ExecutionControl, unresolved_local
from ai_assistant.runtime.executor import METADATA, Executor
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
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
)
from ai_assistant.storage.repositories import Conflict, TaskRecords, TaskRepository, decode
from ai_assistant.tools.approvals import ApprovalManager, read_snapshot
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import Denied

if TYPE_CHECKING:
    from ai_assistant.llm.adapters import Delta
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.gateway import ModelGateway
    from ai_assistant.tools.desktop_fixture import SyntheticIndicator

_CONSENT_TTL_SECONDS = 60
_CONSENT_CAPACITY = 256
_LIVE_CONTEXT_BYTE_BUDGET = 3200
_LIVE_CONTEXT_MAX_PRIOR_MESSAGES = 31
_LOGGER = logging.getLogger("ai_assistant.api.services")


@dataclass
class _ChatConsent:
    id: UUID
    owner: str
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

    def decision(self, owner: str, approval: UUID, request: ApprovalDecision) -> ApprovalView: ...
    def stop(self, owner: str, request: StopRequest) -> StopResponse: ...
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

    def decision(self, owner: str, approval: UUID, request: ApprovalDecision) -> ApprovalView:
        raise PublicError(404, "APPROVAL_NOT_FOUND", "Approval was not found.")

    def stop(self, owner: str, request: StopRequest) -> StopResponse:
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

    def stop(self, owner: str, request: StopRequest) -> StopResponse:
        state, count, active, unresolved = self._execution.stop(
            owner,
            activate=request.action == "activate",
            generation=request.expected_generation if request.action == "reset" else None,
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

    def decision(self, owner: str, approval: UUID, request: ApprovalDecision) -> ApprovalView:
        try:
            with self._execution.gate.lock:
                self._execution.gate.check()
                result = self._manager.decide(
                    owner,
                    approval,
                    request.expected_version,
                    request.fingerprint,
                    request.decision,
                    self._clock(),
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
    ) -> None:
        self._database = database
        repository = TaskRepository(database)
        self._tasks = TaskManager(repository)
        self._chat = ConversationManager(database)
        self._conversations = ConversationRepository(database)
        self.gate = database.execution_gate
        self.execution = ExecutionControl(database, self._chat, clock)
        policy = Policy()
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
            approvals = ApprovalManager(repository, policy, evidence=indicator.evidence)
            fixtures.update(indicator.fixtures())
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
        )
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
        self._settings = settings
        self._clock = clock
        self._intake_lock = RLock()
        self._intakes = RateWindow(30)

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
        views: list[LiveChatProfileView] = []
        for key in QUALIFIED_LIVE_CHAT_KEYS:
            profile = get_live_chat_profile(key)
            provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
            if not self._settings.has_live_chat_provider(provider):
                continue
            try:
                profile.pricing.effective(profile.destination, self._clock())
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
                    max_reservation_micro_usd=LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
                )
            )
        return views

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
            profile = get_live_chat_profile(cloud_key)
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
        self._tasks.reconcile_startup(now)
        self._chat.reconcile_startup(now)
        if self.live_chat_enabled:
            profiles = self.live_chat_profiles()
            if profiles:
                ledger = Ledger(self._database)

                def ensure_rates(store: LedgerRecords) -> None:
                    for item in profiles:
                        store.ensure_rate(get_live_chat_profile(item.profile_key).pricing.revision)

                ledger.write(ensure_rates)

    def start(self) -> None:
        self._worker = asyncio.create_task(self.worker.run(), name="assistant-worker")
        if self._settings.enable_desktop_ipc_probe and self._database.path is None:
            from ai_assistant.desktop.supervisor import DesktopSupervisor

            self._desktop_probe = asyncio.create_task(
                DesktopSupervisor(self._database).probe(), name="desktop-ipc-probe"
            )

    def cancel_turn(self, turn_id: UUID) -> None:
        with self.gate.lock:
            if self.gate.is_stopping(turn_id):
                return
            task = self._turn_tasks.get(turn_id)
            if task is not None and not task.done() and not task.cancelling():
                task.cancel()

    def cancel_active_turns(self) -> None:
        for task in tuple(self._turn_tasks.values()):
            if not task.done():
                task.cancel()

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
        if self._desktop_probe is not None:
            await asyncio.gather(self._desktop_probe, return_exceptions=True)
        if self._worker is not None:
            await self._worker

    def submit_task(
        self, owner: str, body: TaskRequest, key: str | None
    ) -> tuple[TaskSummary, bool]:
        with self._intake_lock:
            now = self._clock()
            delay = self._intakes.retry_after(now.timestamp())
            try:
                task, replay = self._tasks.submit(
                    owner,
                    TaskIntake(**body.model_dump(), idempotency_key=key),
                    IntakeAdmission(
                        deadline=now + timedelta(minutes=10),
                        route_available=body.routing_profile in {None, "offline"},
                        rate_available=not delay,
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
        pending = self.controls.approvals(task.owner_id, "PENDING", task.id, 100, 0)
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

    def cancel(self, owner: str, task: UUID) -> TaskDetail:
        snapshot = self.execution.cancel(owner, task)
        _, steps = self._tasks.detail(owner, task)
        return self._detail(snapshot, steps)

    def resume(self, owner: str, task_id: UUID, request: ResumeRequest) -> TaskDetail:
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
            self._tasks.resume(owner, task_id, request.expected_version, action, now)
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
            )

        return self._database.read(read)

    @property
    def mock(self) -> bool:
        return self._settings.default_model_provider == "mock"

    def create_chat(self, owner: str, title: str) -> ConversationSummary:
        now = self._clock()
        chat = Conversation(id=uuid4(), owner_id=owner, title=title, created_at=now, updated_at=now)
        self._conversations.create(chat)
        return _chat(chat)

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
            raise NotFound("Conversation was not found.")
        return result

    def conversation(self, owner: str, chat_id: UUID, after: int, limit: int) -> ConversationDetail:
        def read(connection: sqlite3.Connection) -> ConversationDetail:
            chat = self._conversation(connection, owner, chat_id)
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
            profile = get_live_chat_profile(profile_key)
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

    def request_live_consent(
        self, owner: str, chat_id: UUID, body: ChatConsentRequest
    ) -> ChatConsentResponse:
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
        consent_id = uuid4()
        expires_at = now + timedelta(seconds=_CONSENT_TTL_SECONDS)
        record = _ChatConsent(
            id=consent_id,
            owner=owner,
            conversation_id=chat_id,
            expected_revision=body.expected_revision,
            profile_key=body.profile_key,
            text=body.text,
            included_message_ids=tuple(message.id for message in included),
            context_digest=digest,
            expires_at=expires_at,
            include_history=body.include_history,
        )
        with self._consent_lock:
            self._prune_consents(now)
            self._consents[consent_id] = record
        self._database.write(
            lambda connection: TaskRecords(connection).append_audit(
                AuditEntry(
                    actor=owner,
                    event_code="live_chat_consent_granted",
                    occurred_at=now,
                    request_id=str(consent_id),
                    evidence_refs=(str(chat_id), profile.key, digest[:16]),
                )
            )
        )
        provider: Literal["openai", "gemini", "deepseek"] = profile.destination.cloud_provider
        return ChatConsentResponse(
            consent_id=consent_id,
            profile_key=body.profile_key,
            provider=provider,
            model=profile.destination.model,
            conversation_revision=body.expected_revision,
            included_message_count=len(included),
            context_digest=digest,
            expires_at=expires_at,
        )

    def _consume_live_consent(
        self,
        owner: str,
        chat_id: UUID,
        body: MessageRequest,
        now: datetime,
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
            if entry is None:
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
                    "Conversation history changed after consent was granted.",
                )
            entry.consumed = True
            self._consents.pop(entry.id, None)
            return entry, profile

    def submit_message(
        self, owner: str, chat_id: UUID, key: str, body: MessageRequest
    ) -> tuple[TurnView, bool]:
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
                        owner, chat_id, body.expected_revision, body.text, direct=True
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
                        owner, chat_id, body.expected_revision, body.text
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
                    consented = self._consume_live_consent(owner, chat_id, body, now)

            if not body.include_history and consented is None and not existing_key:
                raise PublicError(
                    422, "INVALID_INPUT", "Message-only context selection requires cloud consent."
                )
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
                for message in history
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
        except (asyncio.CancelledError, IllegalTransition, StaleVersion, StopActive):
            error_status = None
            with self.gate.lock:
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
