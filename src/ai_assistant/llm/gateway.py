"""Model translation and paid-attempt accounting across mock and opt-in live transports."""

import asyncio
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Event, Lock
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID, uuid4

import httpx
from pydantic import Field, SecretStr, StringConstraints, ValidationError
from pydantic_ai.messages import ModelResponse

from ai_assistant.config import (
    CloudTestProfile,
    ConfigurationError,
    LocalProfile,
    Settings,
    is_ci_environment,
)
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.domain.tasks import load_task
from ai_assistant.llm.adapters import (
    Delta,
    MockHandler,
    WireEvidence,
    _safe_stream_flush_index,
    exchange,
    normalize,
    usage,
)
from ai_assistant.llm.contracts import (
    Contract,
    Destination,
    GatewayError,
    Grant,
    LiveCase,
    Meter,
    ModelReply,
    ModelRequest,
)
from ai_assistant.llm.local_isolation import (
    APPROVED_OLLAMA_ENDPOINT,
    LocalIsolationBoundary,
    validate_local_model_tag,
)
from ai_assistant.llm.pricing import Pricing, billing_months
from ai_assistant.llm.privacy import authorize

if TYPE_CHECKING:
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.direct_eval import DirectRunMetrics

from ai_assistant.llm.profiles import (
    LIVE_CHAT_DEADLINE_SECONDS,
    LIVE_CHAT_MAX_INPUT_TOKENS,
    LIVE_CHAT_MAX_OUTPUT_TOKENS,
    LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
    QUALIFIED_LOCAL_CHAT_PROFILES,
    LiveChatProfileKey,
    ReviewedDirectProfile,
    get_live_chat_profile,
    resolve_reviewed_profile,
)
from ai_assistant.llm.runtime_admission import RuntimeAdmission
from ai_assistant.llm.secrets import reject_secret, secret_values
from ai_assistant.runtime.gate import InferenceBusy
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    BudgetDenied,
    Ledger,
    LedgerRecords,
    LiveTestRun,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

OFFLINE_SECONDS = 5  # A mock reply ends after this time.


class RunAuthorization(Contract):
    """An explicit, reviewed, per-run fixture scope supplied by a trusted caller."""

    id: UUID
    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    approval_ref: UUID
    profile: CloudTestProfile
    price_revision: UUID
    cases: frozenset[LiveCase] = Field(min_length=1)
    deadline: datetime
    opt_in: bool = False


class ChatAuthorization(Contract):
    """Single-turn owner-consented authorization for bounded live browser chat."""

    id: UUID
    owner: str = Field(min_length=1, max_length=128, repr=False)
    conversation_id: UUID
    turn_id: UUID
    profile_key: LiveChatProfileKey
    destination: Destination
    price_revision: UUID
    input_tokens: Annotated[int, Field(strict=True, gt=0, le=LIVE_CHAT_MAX_INPUT_TOKENS)] = (
        LIVE_CHAT_MAX_INPUT_TOKENS
    )
    output_tokens: Annotated[int, Field(strict=True, gt=0, le=LIVE_CHAT_MAX_OUTPUT_TOKENS)] = (
        LIVE_CHAT_MAX_OUTPUT_TOKENS
    )
    deadline: datetime
    max_reservation_micro_usd: Annotated[
        int, Field(strict=True, gt=0, le=LIVE_CHAT_MAX_RESERVATION_MICRO_USD)
    ] = LIVE_CHAT_MAX_RESERVATION_MICRO_USD
    context_digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] = Field(repr=False)
    paid_privacy_verified: Literal[True] = True


@dataclass(slots=True)
class _Run:
    authorization: RunAuthorization
    retries: int = 0


class ModelGateway:
    def __init__(
        self,
        database: Database,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        protected_credentials: tuple[SecretStr, ...] = (),
    ) -> None:
        self._protected = protected_credentials
        self._db = database
        self.ledger = Ledger(database)
        self._clock = clock
        self._gate = database.execution_gate
        self._run_lock = Lock()
        self._runs: dict[UUID, _Run] = {}

    @contextmanager
    def _inference(self, subject: UUID) -> Iterator[None]:
        try:
            with self._gate.inference(subject):
                yield
        except InferenceBusy:
            raise GatewayError("INFERENCE_BUSY") from None
        except StopActive:
            raise GatewayError("STOP_ACTIVE") from None

    def _protect(self, text: str, code: str = "EGRESS_DENIED") -> None:
        reject_secret(text, secret_values(self._protected), code)

    def _register_credentials(self, settings: Settings) -> None:
        with self._gate.lock:
            self._protected = tuple(
                dict.fromkeys((*self._protected, *settings.protected_credentials()))
            )

    def _normalize(
        self, request: ModelRequest, response: ModelResponse, meter: Meter
    ) -> ModelReply:
        reply = normalize(request, response, meter)
        self._protect(reply.model_dump_json(), "RESPONSE_REDACTED")
        return reply

    def _now(self) -> datetime:
        now = self._clock()
        if now.utcoffset() is None:
            raise GatewayError("INVALID_CLOCK")
        return now.astimezone(UTC)

    @staticmethod
    def _stop_check(connection: sqlite3.Connection) -> None:
        control = TaskRecords(connection).controls()
        if control.stop_latched or control.restore_pending:
            raise GatewayError("STOP_ACTIVE")

    def _check_active(self, subject: UUID) -> None:
        try:
            self._gate.check_subject(subject)
        except StopActive:
            raise GatewayError("STOP_ACTIVE") from None

    def _guard_delta(self, subject: UUID, delta: Delta | None) -> Delta | None:
        if delta is None:
            return None

        async def emit(fragment: str) -> None:
            with self._gate.lock:
                self._check_active(subject)
                self._db.read(self._stop_check)
            await delta(fragment)

        return emit

    def register_run(self, permit: RunAuthorization, pricing: Pricing) -> None:
        now = self._now()
        if (
            not permit.opt_in
            or permit.deadline.utcoffset() is None
            or not 0 < (permit.deadline - now).total_seconds() <= permit.profile.deadline_seconds
            or pricing.revision.id != permit.price_revision
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        profile = permit.profile
        pricing.effective(Destination(provider=profile.provider, model=profile.model), now)

        def register(store: LedgerRecords) -> None:
            self._check_revision(store, pricing)
            store.register_run(
                LiveTestRun(
                    id=permit.id,
                    profile_id=permit.price_revision,
                    authorization_ref=str(permit.approval_ref),
                    scope_ref=str(permit.subject),
                    deadline=permit.deadline,
                    request_cap=profile.max_requests,
                    spend_cap=profile.spend_cap_micro_usd,
                )
            )

        with self._run_lock:
            previous = self._runs.get(permit.id)
            if previous is not None:
                if previous.authorization != permit:
                    raise GatewayError("RUN_NOT_AUTHORIZED")
                return
            self.ledger.write(register)
            self._runs[permit.id] = _Run(permit)

    @staticmethod
    def _check_revision(store: LedgerRecords, pricing: Pricing) -> None:
        if store.rate(pricing.revision.id) != pricing.revision:
            raise GatewayError("UNKNOWN_PRICING")

    def _retry(self, permit: RunAuthorization) -> bool:
        with self._run_lock:
            run = self._runs[permit.id]
            if run.retries >= permit.profile.max_retries:
                return False
            run.retries += 1
            return True

    def _record_sending(
        self,
        attempt_id: UUID,
        now: datetime,
        months: tuple[str, ...],
        pricing: Pricing,
        connection: sqlite3.Connection,
    ) -> None:
        self._stop_check(connection)
        records = LedgerRecords(connection)
        self._check_revision(records, pricing)
        records.record_sending(attempt_id, now, possible_months=months)

    @staticmethod
    def _check_subject(
        connection: sqlite3.Connection, request: ModelRequest, version: int | None, now: datetime
    ) -> None:
        if version is None:
            return  # Standalone offline harness has its own synthetic run authorization.
        records = TaskRecords(connection)
        if request.task:
            task = load_task(records, request.subject, owner=request.owner, version=version)
            if (
                task.status not in {"PLANNING", "RUNNING"}
                or task.cancellation_at is not None
                or now >= task.deadline
                or records.unresolved_provider_holds(task.id)
            ):
                raise GatewayError("SUBJECT_NOT_ELIGIBLE")
        elif (
            connection.execute(
                "SELECT 1 FROM conversation_turns t JOIN conversations c ON c.id=t.conversation_id "
                "WHERE t.id=? AND c.owner_id=? AND c.revision=? AND t.state='GENERATING' "
                "AND c.status='OPEN' AND c.deleted_at IS NULL",
                (str(request.subject), request.owner, version),
            ).fetchone()
            is None
        ):
            raise GatewayError("SUBJECT_NOT_ELIGIBLE")

    @classmethod
    def _check_direct_subject(
        cls,
        connection: sqlite3.Connection,
        request: ModelRequest,
        version: int,
        now: datetime,
    ) -> None:
        try:
            cls._check_subject(connection, request, version, now)
        except GatewayError as exc:
            if str(exc) == "SUBJECT_NOT_ELIGIBLE" and not request.task:
                stopped = connection.execute(
                    "SELECT 1 FROM conversation_turns t "
                    "JOIN conversations c ON c.id=t.conversation_id "
                    "WHERE t.id=? AND c.owner_id=? "
                    "AND t.state IN ('STOP_REQUESTED','INTERRUPTED') "
                    "AND c.status='OPEN' AND c.deleted_at IS NULL",
                    (str(request.subject), request.owner),
                ).fetchone()
                if stopped is not None:
                    raise GatewayError("STOP_ACTIVE") from None
            raise

    @staticmethod
    def _settle(
        actual: Usage,
        request_id: str | None,
        over_limit: bool,
        connection: sqlite3.Connection,
    ) -> None:
        LedgerRecords(connection).settle(actual, provider_request_id=request_id)
        if over_limit:
            connection.execute(
                "UPDATE system_control SET billing_review_pending=1 WHERE singleton=1"
            )

    @staticmethod
    def _retain_or_release(
        attempt: UUID, stamp: datetime, evidence: WireEvidence, store: LedgerRecords
    ) -> None:
        if not evidence.started or evidence.pre_send_transient:
            proof = "fixture-pre-send-proof" if evidence.pre_send_transient else None
            store.release(attempt, stamp, pre_send_proof_ref=proof)
        else:
            store.record_uncertain(attempt, stamp)

    async def offline(
        self,
        request: ModelRequest,
        *,
        delta: Delta | None = None,
        admit: Callable[[], None] | None = None,
        grants: tuple[Grant, ...] = (),
    ) -> ModelReply:
        destination = Destination(provider="mock", model="fixture")
        self._db.read(self._stop_check)
        disclosed = authorize(request, destination, grants, self._now())
        if request.tools or request.output or request.continuation:
            raise GatewayError("UNSUPPORTED_CAPABILITY")
        if sum(len(text.encode("utf-8")) for text in disclosed[1]) > 262144:
            raise GatewayError("INPUT_LIMIT")

        def before_send(_: int) -> None:
            self._check_active(request.subject)
            self._db.read(self._stop_check)
            if admit is not None:
                admit()

        with self._inference(request.subject), self._gate.track(request.subject):
            try:
                async with asyncio.timeout(OFFLINE_SECONDS):
                    response = await exchange(
                        destination,
                        request,
                        disclosed,
                        256,
                        before_send=before_send,
                        gate=self._gate.lock,
                        protected_credentials=self._protected,
                        delta=self._guard_delta(request.subject, delta),
                    )
            except TimeoutError:
                raise GatewayError("DEADLINE_EXCEEDED") from None
        return self._normalize(request, response, usage(response))

    async def ollama_fixture(
        self,
        request: ModelRequest,
        profile: LocalProfile,
        grants: tuple[Grant, ...],
        handler: MockHandler,
        *,
        delta: Delta | None = None,
        expected_version: int | None = None,
    ) -> ModelReply:
        """Exercise pinned Ollama SDK mapping without opening a network connection."""
        destination = Destination(provider="ollama", model=profile.model)
        if not self._gate.local_slot.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")
        evidence = WireEvidence()

        def before_send(size: int) -> None:
            self._check_active(request.subject)

            authorize(request, destination, grants, self._now(), synthetic_only=True)
            if size > profile.input_tokens:
                raise GatewayError("INPUT_LIMIT")

            def admit(connection: sqlite3.Connection) -> None:
                at = self._now()
                self._stop_check(connection)
                self._check_subject(connection, request, expected_version, at)
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="local_fixture_send_intent",
                        occurred_at=at,
                        request_id=str(request.subject),
                        task_id=request.subject
                        if request.task and expected_version is not None
                        else None,
                    )
                )

            self._gate.write(self._db, admit)

        try:
            disclosed = authorize(request, destination, grants, self._now(), synthetic_only=True)
            async with self._gate.bounded(request.subject, profile.timeout_seconds):
                response = await exchange(
                    destination,
                    request,
                    disclosed,
                    profile.output_tokens,
                    handler=handler,
                    before_send=before_send,
                    evidence=evidence,
                    delta=self._guard_delta(request.subject, delta),
                    gate=self._gate.lock,
                    protected_credentials=self._protected,
                )
            meter = usage(response)
            if (
                meter.input_tokens > profile.input_tokens
                or meter.output_tokens > profile.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            return self._normalize(request, response, meter)
        except GatewayError:
            raise
        except Exception:
            raise GatewayError("LOCAL_FIXTURE_FAILED") from None
        finally:
            self._gate.local_slot.release()

    def screen_direct(
        self, suite: bytes, case_id: str, model: str, cancel: Event, emit: Callable[[str], None]
    ) -> None:
        """Only the reviewed synthetic corpus may cross this experimental boundary."""
        from ai_assistant.llm.direct import encode_case, screen

        payload = encode_case(suite, case_id, model)
        subject = uuid4()

        def generation(connection: sqlite3.Connection) -> int:
            self._stop_check(connection)
            return TaskRecords(connection).controls().generation

        epoch = self._db.read(generation)

        def guard() -> None:
            self._gate.check()
            if cancel.is_set() or self._db.read(generation) != epoch:
                raise GatewayError("DIRECT_REVOKED")

        def intent(image: str, weights: str) -> None:
            def record(connection: sqlite3.Connection) -> None:
                if generation(connection) != epoch:
                    raise GatewayError("DIRECT_REVOKED")
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="direct_screen_intent",
                        occurred_at=self._now(),
                        request_id=str(subject),
                        evidence_refs=(model, case_id, image, weights),
                    )
                )

            self._gate.write(self._db, record)

        if not self._gate.local_slot.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")
        try:
            screen(payload, cancel, emit, intent, recheck=guard)
            guard()
        finally:
            self._gate.local_slot.release()

    def experimental_direct_chat(
        self,
        request: ModelRequest,
        grants: tuple[Grant, ...],
        expected_version: int,
        cancel: Event,
        emit: Callable[[str], None],
    ) -> str:
        """Unregistered adapter. Only a completed return value may enter turn storage."""
        from ai_assistant.llm.direct import MODEL, encode_chat, screen

        if (
            request.task
            or request.purpose != "conversation"
            or request.output
            or request.tools
            or request.continuation
            or request.instructions
        ):
            raise GatewayError("DIRECT_SCOPE")
        if any(
            message.role != ("user" if i % 2 == 0 else "assistant")
            for i, message in enumerate(request.messages)
        ):
            raise GatewayError("DIRECT_HISTORY")
        destination = Destination(provider="direct", model=MODEL)

        def payload() -> bytes:
            _, history, _ = authorize(
                request, destination, grants, self._now(), synthetic_only=False
            )
            return encode_chat("You are a helpful local assistant. Answer in plain text.", history)

        data = payload()

        def check(connection: sqlite3.Connection) -> int:
            self._stop_check(connection)
            self._check_direct_subject(connection, request, expected_version, self._now())
            return TaskRecords(connection).controls().generation

        epoch = self._db.read(check)

        def guard() -> None:
            if cancel.is_set() or self._db.read(check) != epoch or payload() != data:
                raise GatewayError("DIRECT_REVOKED")

        def intent(image: str, weights: str) -> None:
            guard()

            def record(connection: sqlite3.Connection) -> None:
                if check(connection) != epoch:
                    raise GatewayError("DIRECT_REVOKED")
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="direct_chat_intent",
                        occurred_at=self._now(),
                        request_id=str(request.subject),
                        evidence_refs=(MODEL, image, weights),
                    )
                )

            self._gate.write(self._db, record)

        pieces: list[str] = []

        def provisional(piece: str) -> None:
            guard()
            pieces.append(piece)
            emit(piece)

        if not self._gate.local_slot.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")
        try:
            screen(
                data,
                cancel,
                provisional,
                intent,
                recheck=guard,
                owner=request.owner,
                generation=epoch,
            )
            guard()
            return "".join(pieces)
        finally:
            self._gate.local_slot.release()

    async def chat_direct(
        self,
        request: ModelRequest,
        profile: ReviewedDirectProfile,
        grants: tuple[Grant, ...],
        runtime: "DirectRuntime",
        settings: Settings,
        *,
        expected_version: int,
        delta: Delta | None = None,
    ) -> ModelReply:
        """Run one bounded LPAC-contained direct llama.cpp turn with real streaming."""
        from ai_assistant.llm.contracts import Meter
        from ai_assistant.llm.direct import conversation_system, encode_direct_chat

        self._register_credentials(settings)
        if self._gate.failed:
            raise GatewayError("LOCAL_QUARANTINED")

        if settings.ci or settings.app_env == "ci" or is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if (
            settings.enable_live_providers
            or (settings.enable_live_chat and not settings.enable_unified_chat)
            or settings.allow_cloud_fallback
        ):
            raise GatewayError("LOCAL_INFERENCE_DISABLED")
        if (
            request.task
            or request.purpose != "conversation"
            or request.output is not None
            or request.tools
            or request.continuation is not None
        ):
            raise GatewayError("DIRECT_SCOPE")
        if not request.messages or any(
            message.role != ("user" if i % 2 == 0 else "assistant")
            for i, message in enumerate(request.messages)
        ):
            raise GatewayError("DIRECT_HISTORY")

        destination = Destination(provider="direct", model=profile.profile.model)
        instructions_text, history_texts, _ = authorize(
            request, destination, grants, self._now(), synthetic_only=False
        )
        system_text = instructions_text or conversation_system(profile.profile.model)
        wire = encode_direct_chat(
            system_text,
            history_texts,
            max_tokens=profile.profile.output_tokens,
            no_think=profile.thinking,
            stop_at_limit=True,
        )
        self._protect(wire.decode("utf-8", errors="ignore"))

        def check(connection: sqlite3.Connection) -> int:
            self._stop_check(connection)
            self._check_direct_subject(connection, request, expected_version, self._now())
            return TaskRecords(connection).controls().generation

        epoch = self._db.read(check)
        cancel = Event()

        def guard() -> None:
            self._check_active(request.subject)
            if cancel.is_set() or self._db.read(check) != epoch:
                raise GatewayError("DIRECT_REVOKED")

        def intent(image_sha: str, weights_sha: str) -> None:
            guard()

            def record(connection: sqlite3.Connection) -> None:
                if check(connection) != epoch:
                    raise GatewayError("DIRECT_REVOKED")
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="direct_chat_intent",
                        occurred_at=self._now(),
                        request_id=str(request.subject),
                        evidence_refs=(profile.profile.model, image_sha, weights_sha),
                    )
                )

            self._gate.write(self._db, record)

        if not self._gate.local_slot.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] | None = asyncio.Queue() if delta is not None else None
        pieces: list[str] = []
        emitted_chars = 0

        def on_piece(fragment: str) -> None:
            nonlocal emitted_chars
            guard()
            self._protect("".join(pieces) + fragment, "RESPONSE_REDACTED")
            pieces.append(fragment)
            text = "".join(pieces)
            safe_end = min(
                (_safe_stream_flush_index(text, value) for value in secret_values(self._protected)),
                default=len(text),
            )
            fragment = text[emitted_chars:safe_end]
            emitted_chars = safe_end
            if fragment and queue is not None and not cancel.is_set() and not loop.is_closed():
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(queue.put_nowait, fragment)

        async def drain() -> None:
            if queue is None or delta is None:
                return
            guarded = self._guard_delta(request.subject, delta)
            assert guarded is not None
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        return
                    await guarded(item)
                    # An already populated queue can otherwise starve SSE and Stop requests.
                    await asyncio.sleep(0)
            except BaseException:
                cancel.set()
                raise

        def execute_worker() -> "DirectRunMetrics":
            try:
                if getattr(runtime, "evaluation_only", True):
                    return runtime.run_turn(
                        profile,
                        request.owner,
                        wire,
                        cancel,
                        on_piece,
                        intent,
                        max_frames=profile.profile.output_tokens,
                        recheck=guard,
                    )
                return runtime.run_turn(
                    profile,
                    request.owner,
                    wire,
                    cancel,
                    on_piece,
                    intent,
                    max_frames=profile.profile.output_tokens,
                    recheck=guard,
                    generation=epoch,
                )
            finally:
                if queue is not None and not loop.is_closed():
                    with suppress(RuntimeError):
                        loop.call_soon_threadsafe(queue.put_nowait, None)

        def quarantine(code: str) -> None:
            self._gate.failed = True
            with suppress(Exception):
                self._db.write(
                    lambda connection: TaskRecords(connection).append_audit(
                        AuditEntry(
                            actor="model_gateway",
                            event_code="direct_cleanup_quarantined",
                            occurred_at=self._now(),
                            request_id=str(request.subject),
                            evidence_refs=(profile.profile.model, code),
                        )
                    )
                )
            with suppress(OSError):
                runtime.close()

        try:
            with self._gate.track(request.subject):
                async with self._gate.bounded(request.subject, profile.profile.timeout_seconds):
                    worker_task = asyncio.create_task(asyncio.to_thread(execute_worker))
                    drain_task = asyncio.create_task(drain())
                    try:
                        metrics = await asyncio.shield(worker_task)
                        await drain_task
                    except GatewayError as worker_err:
                        cancel.set()
                        drain_task.cancel()
                        await asyncio.gather(drain_task, return_exceptions=True)
                        if str(worker_err) in {"DIRECT_CLEANUP_UNCONFIRMED", "DIRECT_MODULE_DRIFT"}:
                            quarantine(str(worker_err))
                            raise GatewayError("LOCAL_QUARANTINED") from None
                        raise
                    except BaseException:
                        cancel.set()
                        if queue is not None:
                            queue.put_nowait(None)
                        current = asyncio.current_task()
                        for pending in (worker_task, drain_task):
                            while not pending.done():
                                try:
                                    await asyncio.shield(pending)
                                except asyncio.CancelledError:
                                    if current is not None:
                                        current.uncancel()
                                except BaseException:
                                    pass
                        worker_exc = (
                            worker_task.exception()
                            if worker_task.done() and not worker_task.cancelled()
                            else None
                        )
                        for pending in (worker_task, drain_task):
                            if pending.done() and not pending.cancelled():
                                pending.exception()
                        if isinstance(worker_exc, GatewayError) and str(worker_exc) in {
                            "DIRECT_CLEANUP_UNCONFIRMED",
                            "DIRECT_MODULE_DRIFT",
                        }:
                            quarantine(str(worker_exc))
                            raise GatewayError("LOCAL_QUARANTINED") from None
                        raise
            guard()
            reply_text = "".join(pieces)
            self._protect(reply_text, "RESPONSE_REDACTED")
            if delta is not None and emitted_chars < len(reply_text):
                guarded = self._guard_delta(request.subject, delta)
                assert guarded is not None
                await guarded(reply_text[emitted_chars:])
            approx_in = max(1, len(wire) // 4)
            meter = Meter(input_tokens=approx_in, output_tokens=metrics.tokens_generated)
            self._db.write(
                lambda connection: TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="direct_chat_completed",
                        occurred_at=self._now(),
                        request_id=str(request.subject),
                        evidence_refs=(
                            profile.profile.model,
                            f"in:{meter.input_tokens}",
                            f"out:{meter.output_tokens}",
                        ),
                    )
                )
            )
            return ModelReply(text=reply_text, usage=meter)
        finally:
            self._gate.local_slot.release()

    async def chat_local(
        self,
        request: ModelRequest,
        profile: LocalProfile,
        grants: tuple[Grant, ...],
        settings: Settings,
        *,
        expected_version: int | None = None,
        delta: Delta | None = None,
        boundary: LocalIsolationBoundary | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
        admission: RuntimeAdmission | None = None,
    ) -> ModelReply:
        """Run one bounded local Ollama inference turn without cloud fallback or charges."""
        self._register_credentials(settings)
        if settings.ci or settings.app_env == "ci" or is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if (
            (
                not settings.enable_local_inference
                and (settings.local_profile is None or admission is None)
            )
            or settings.enable_live_providers
            or settings.enable_live_chat
        ):
            raise GatewayError("LOCAL_INFERENCE_DISABLED")
        if (
            settings.allow_cloud_fallback
            or settings.ollama_follow_redirects
            or settings.ollama_trust_env
            or settings.ollama_endpoint != APPROVED_OLLAMA_ENDPOINT
        ):
            raise GatewayError("LOCAL_ENDPOINT_DENIED")
        validate_local_model_tag(profile.model)
        fixture = settings.app_env == "test" and inner_transport is not None
        reviewed = next(
            (item for item in QUALIFIED_LOCAL_CHAT_PROFILES.values() if item.profile == profile),
            None,
        )
        if not fixture and (
            admission is None
            or inner_transport is not None
            or reviewed is None
            or settings.local_profile != profile
        ):
            raise GatewayError("LOCAL_NOT_QUALIFIED")
        if not fixture and (request.tools or request.output or request.continuation):
            raise GatewayError("LOCAL_FEATURE_UNQUALIFIED")
        if not fixture:
            assert admission is not None
            admission.require_hybrid()

        def verify_runtime() -> None:
            if admission is not None:
                admission.require(
                    profile, self._now(), manifest=reviewed.manifest_digest if reviewed else None
                )

        async def watch_runtime() -> None:
            while True:
                await asyncio.sleep(1)
                await asyncio.to_thread(verify_runtime)

        if admission is not None:
            await asyncio.to_thread(verify_runtime)
        destination = Destination(provider="ollama", model=profile.model)
        if not self._gate.local_slot.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")
        evidence = WireEvidence()
        if boundary is not None:
            try:
                boundary.verify_ready(database=self._db, at=self._now())
            except Exception:
                self._gate.local_slot.release()
                raise

        def before_send(size: int) -> None:
            self._check_active(request.subject)
            now = self._now()
            if admission is not None:
                admission.require(
                    profile, now, manifest=reviewed.manifest_digest if reviewed else None
                )
            authorize(request, destination, grants, now, synthetic_only=False)
            if size > profile.input_tokens * 4:
                raise GatewayError("INPUT_LIMIT")
            if boundary is not None:
                boundary.verify_ready(database=self._db, at=now)

            def admit(connection: sqlite3.Connection) -> None:
                at = self._now()
                self._stop_check(connection)
                self._check_subject(connection, request, expected_version, at)
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="local_chat_send_intent",
                        occurred_at=at,
                        request_id=str(request.subject),
                        task_id=request.subject
                        if request.task and expected_version is not None
                        else None,
                        evidence_refs=(profile.model,),
                    )
                )

            self._gate.write(self._db, admit)

        try:
            disclosed = authorize(request, destination, grants, self._now(), synthetic_only=False)
            with self._gate.track(request.subject):
                async with self._gate.bounded(request.subject, profile.timeout_seconds):
                    pending_response = exchange(
                        destination,
                        request,
                        disclosed,
                        profile.output_tokens,
                        handler=None,
                        before_send=before_send,
                        evidence=evidence,
                        delta=self._guard_delta(request.subject, delta),
                        gate=self._gate.lock,
                        protected_credentials=self._protected,
                        local_live=True,
                        local_policy=boundary,
                        stream_live=delta is not None,
                        timeout_seconds=profile.timeout_seconds,
                        inner_transport=inner_transport,
                    )
                    if admission is None:
                        response = await pending_response
                    else:
                        generation = asyncio.create_task(pending_response)
                        watcher = asyncio.create_task(watch_runtime())
                        try:
                            finished, _ = await asyncio.wait(
                                {generation, watcher}, return_when=asyncio.FIRST_COMPLETED
                            )
                            if watcher in finished:
                                watcher.result()
                            response = await generation
                        finally:
                            generation.cancel()
                            watcher.cancel()
                            await asyncio.gather(generation, watcher, return_exceptions=True)
            meter = usage(response)
            if (
                meter.input_tokens > profile.input_tokens
                or meter.output_tokens > profile.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            reply = self._normalize(request, response, meter)
            if admission is not None:
                if response.model_name != profile.model:
                    raise GatewayError("LOCAL_PROCESS_CHANGED")
                await asyncio.to_thread(verify_runtime)
            self._db.write(
                lambda connection: TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="local_chat_completed",
                        occurred_at=self._now(),
                        request_id=str(request.subject),
                        evidence_refs=(
                            profile.model,
                            f"in:{meter.input_tokens}",
                            f"out:{meter.output_tokens}",
                        ),
                    )
                )
            )
            return reply
        except GatewayError:
            raise
        except TimeoutError:
            raise GatewayError("DEADLINE_EXCEEDED") from None
        except (httpx.TransportError, OSError):
            raise GatewayError("LOCAL_UNAVAILABLE") from None
        except Exception as exc:
            names = {type(exc).__name__}
            if exc.__cause__ is not None:
                names.add(type(exc.__cause__).__name__)
            if "APITimeoutError" in names:
                raise GatewayError("DEADLINE_EXCEEDED") from None
            if "APIConnectionError" in names:
                raise GatewayError("LOCAL_UNAVAILABLE") from None
            raise GatewayError("LOCAL_INFERENCE_FAILED") from None
        finally:
            self._gate.local_slot.release()

    async def paid_fixture(
        self,
        request: ModelRequest,
        destination: Destination,
        grants: tuple[Grant, ...],
        pricing: Pricing,
        permit: RunAuthorization,
        handler: MockHandler,
        *,
        delta: Delta | None = None,
        expected_version: int | None = None,
    ) -> ModelReply:
        """Run one bounded model request. No SDK can access a real HTTP transport."""
        with self._inference(request.subject), self._gate.track(request.subject):
            return await self._paid_attempts(
                request,
                destination,
                grants,
                pricing,
                permit,
                handler=handler,
                delta=delta,
                expected_version=expected_version,
            )

    async def paid_live(
        self,
        request: ModelRequest,
        destination: Destination,
        grants: tuple[Grant, ...],
        pricing: Pricing,
        permit: RunAuthorization,
        settings: Settings,
        *,
        expected_version: int,
        delta: Delta | None = None,
        attempts: list[UUID] | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> ModelReply:
        """Run one explicitly authorized bounded live provider request using a durable ledger."""
        self._register_credentials(settings)
        if settings.ci or settings.app_env == "ci" or is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if self._db.path is None:
            raise GatewayError("IN_MEMORY_LEDGER_DENIED")
        if (
            not settings.enable_live_providers
            or settings.cloud_test_profile != permit.profile
            or (settings.default_model_provider, settings.default_model_name)
            != (destination.provider, destination.model)
            or destination.provider not in {"openai", "gemini", "deepseek"}
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        reviewed = resolve_reviewed_profile(destination, pricing)
        if destination.provider == "deepseek" and any(
            getattr(permit.profile, field) > getattr(reviewed.qualification_profile, field)
            for field in (
                "input_tokens",
                "output_tokens",
                "max_requests",
                "max_retries",
                "deadline_seconds",
                "spend_cap_micro_usd",
            )
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        provider: Literal["openai", "gemini", "deepseek"] = destination.cloud_provider
        credential = settings.provider_credential(provider)
        with self._inference(request.subject), self._gate.track(request.subject):
            return await self._paid_attempts(
                request,
                destination,
                grants,
                pricing,
                permit,
                handler=None,
                credential=credential,
                live=True,
                delta=delta,
                expected_version=expected_version,
                provenance_ref="live-provider-usage",
                attempts=attempts,
                inner_transport=inner_transport,
            )

    async def chat_live(
        self,
        request: ModelRequest,
        destination: Destination,
        grants: tuple[Grant, ...],
        pricing: Pricing,
        auth: ChatAuthorization,
        settings: Settings,
        *,
        expected_version: int,
        delta: Delta | None = None,
        attempts: list[UUID] | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> ModelReply:
        """Run one owner-consented, bounded live browser chat turn without retries or fallback."""
        self._register_credentials(settings)
        if settings.ci or settings.app_env == "ci" or is_ci_environment():
            raise GatewayError("CI_LIVE_DISABLED")
        if self._db.path is None:
            raise GatewayError("IN_MEMORY_LEDGER_DENIED")
        if (
            not (settings.enable_live_chat or settings.hybrid_provider(destination.provider))
            or settings.enable_live_providers
        ):
            raise GatewayError("LIVE_CHAT_DISABLED")
        now = self._now()
        profile = get_live_chat_profile(auth.profile_key, now)
        if (
            profile.destination != destination
            or auth.destination != destination
            or profile.pricing != pricing
            or auth.price_revision != pricing.revision.id
            or request.owner != auth.owner
            or request.subject != auth.turn_id
            or request.task
            or request.purpose != "conversation"
            or request.tools
            or request.output is not None
            or request.continuation is not None
            or auth.input_tokens > profile.qualification_profile.input_tokens
            or auth.output_tokens > profile.qualification_profile.output_tokens
            or auth.deadline.utcoffset() is None
        ):
            raise GatewayError("CONSENT_INVALID")
        provider: Literal["openai", "gemini", "deepseek"] = destination.cloud_provider
        try:
            credential = settings.live_chat_credential(provider)
        except ConfigurationError:
            raise GatewayError("CREDENTIAL_UNAVAILABLE") from None

        remaining = (auth.deadline - now).total_seconds()
        if remaining <= 0:
            raise GatewayError("DEADLINE_EXCEEDED")
        if remaining > LIVE_CHAT_DEADLINE_SECONDS:
            raise GatewayError("CONSENT_INVALID")
        pricing.effective(destination, now)
        maximum = pricing.tariff.bound(auth.input_tokens, auth.output_tokens)
        if maximum > auth.max_reservation_micro_usd:
            raise GatewayError("BUDGET_DENIED")
        disclosed = authorize(request, destination, grants, now, synthetic_only=False)
        attempt = ReservationRequest(
            id=uuid4(),
            profile_id=auth.price_revision,
            task_id=None,
            turn_id=request.subject,
            run_id=None,
            maximum=maximum,
            at=now,
            possible_months=billing_months(now, auth.deadline, pricing.tariff.billing_lag_seconds),
        )
        evidence = WireEvidence()
        reserved = False

        def before_send(size: int) -> None:
            nonlocal reserved
            self._check_active(request.subject)
            current = self._now()
            if current >= auth.deadline:
                raise GatewayError("DEADLINE_EXCEEDED")
            pricing.effective(destination, current)
            authorize(request, destination, grants, current, synthetic_only=False)
            tariff = pricing.tariff
            if size * tariff.tokens_per_wire_byte + tariff.framing_tokens > auth.input_tokens:
                raise GatewayError("INPUT_LIMIT")
            months = billing_months(current, auth.deadline, tariff.billing_lag_seconds)

            def send_intent(connection: sqlite3.Connection) -> None:
                self._check_subject(connection, request, expected_version, current)
                if (
                    connection.execute(
                        "SELECT 1 FROM budget_reservations WHERE turn_id = ?",
                        (str(request.subject),),
                    ).fetchone()
                    is not None
                ):
                    raise GatewayError("DUPLICATE_DISPATCH")
                records = LedgerRecords(connection)
                self._check_revision(records, pricing)
                records.reserve(attempt)
                self._record_sending(attempt.id, current, months, pricing, connection)
                TaskRecords(connection).append_audit(
                    AuditEntry(
                        actor="model_gateway",
                        event_code="live_chat_send_intent",
                        occurred_at=current,
                        request_id=str(request.subject),
                        evidence_refs=(str(auth.id), str(attempt.id), auth.profile_key),
                    )
                )

            self._gate.write(self._db, send_intent)
            reserved = True
            if attempts is not None:
                attempts.append(attempt.id)

        with self._inference(request.subject), self._gate.track(request.subject):
            try:
                async with asyncio.timeout(remaining):
                    response = await exchange(
                        destination,
                        request,
                        disclosed,
                        auth.output_tokens,
                        handler=None,
                        before_send=before_send,
                        evidence=evidence,
                        delta=self._guard_delta(request.subject, delta),
                        gate=self._gate.lock,
                        protected_credentials=self._protected,
                        credential=credential,
                        live=True,
                        stream_live=delta is not None,
                        timeout_seconds=remaining,
                        inner_transport=inner_transport,
                    )
                meter = usage(response)
                month = evidence.billing_month
                if len(attempt.possible_months) == 1 and month is None:
                    month = attempt.possible_months[0]
                if meter.input_tokens <= 0 or month not in attempt.possible_months:
                    raise GatewayError("BILLING_UNCERTAIN")
                assert month is not None
                charge = pricing.tariff.charge(meter)
                actual = Usage(
                    reservation_id=attempt.id,
                    month=month,
                    input_tokens=meter.input_tokens,
                    output_tokens=meter.output_tokens,
                    cached_input_tokens=meter.cached_input_tokens,
                    reasoning_output_tokens=meter.reasoning_output_tokens,
                    charge=charge,
                    provenance_ref="live-browser-chat",
                    settled_at=self._now(),
                )
                over_limit = (
                    meter.input_tokens > auth.input_tokens
                    or meter.output_tokens > auth.output_tokens
                )
                self._db.write(partial(self._settle, actual, evidence.request_id, over_limit))
            except BaseException as failure:
                stamp = max(now, self._now())
                if reserved:
                    self.ledger.write(partial(self._retain_or_release, attempt.id, stamp, evidence))
                if not isinstance(failure, Exception):
                    raise
                if isinstance(failure, GatewayError):
                    raise
                if isinstance(failure, BudgetDenied):
                    raise GatewayError("BUDGET_DENIED") from None
                if isinstance(failure, TimeoutError):
                    raise GatewayError("DEADLINE_EXCEEDED") from None
                if evidence.http_status in {401, 403}:
                    raise GatewayError("PROVIDER_AUTH_FAILED") from None
                raise GatewayError("PROVIDER_ATTEMPT_FAILED") from None

            if (
                charge > maximum
                or meter.input_tokens > auth.input_tokens
                or meter.output_tokens > auth.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            try:
                reply = self._normalize(request, response, meter)
            except ValidationError:
                raise GatewayError("INVALID_RESPONSE") from None
            if credential.get_secret_value() in reply.text:
                raise GatewayError("RESPONSE_REDACTED")
            if reply.proposals:
                raise GatewayError("UNKNOWN_PROPOSAL")
            return reply.model_copy(
                update={"request_id": evidence.request_id, "attempt_id": attempt.id}
            )

    async def _paid_attempts(
        self,
        request: ModelRequest,
        destination: Destination,
        grants: tuple[Grant, ...],
        pricing: Pricing,
        permit: RunAuthorization,
        *,
        handler: MockHandler | None = None,
        credential: SecretStr | None = None,
        live: bool = False,
        delta: Delta | None,
        expected_version: int | None,
        provenance_ref: str = "fixture-provider-usage",
        attempts: list[UUID] | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> ModelReply:
        profile = permit.profile
        with self._run_lock:
            run = self._runs.get(permit.id)
            if run is None or run.authorization != permit:
                raise GatewayError("RUN_NOT_AUTHORIZED")
        if (
            not permit.opt_in
            or (destination.provider, destination.model) != (profile.provider, profile.model)
            or request.owner != permit.owner
            or request.subject != permit.subject
            or request.purpose not in permit.cases
            or permit.price_revision != pricing.revision.id
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        maximum = pricing.tariff.bound(profile.input_tokens, profile.output_tokens)
        delay = 0.05
        while True:
            now = self._now()
            remaining = (permit.deadline - now).total_seconds()
            if remaining <= 0:
                raise GatewayError("DEADLINE_EXCEEDED")
            pricing.effective(destination, now)
            disclosed = authorize(request, destination, grants, now, synthetic_only=True)
            attempt = ReservationRequest(
                id=uuid4(),
                profile_id=permit.price_revision,
                task_id=request.subject if request.task else None,
                turn_id=None if request.task else request.subject,
                run_id=permit.id,
                maximum=maximum,
                at=now,
                possible_months=billing_months(
                    now, permit.deadline, pricing.tariff.billing_lag_seconds
                ),
            )

            evidence = WireEvidence()
            reserved = False
            fragments: list[str] = []

            async def collect(fragment: str, output: list[str] = fragments) -> None:
                output.append(fragment)

            def before_send(size: int, reservation: ReservationRequest = attempt) -> None:
                nonlocal reserved
                self._check_active(request.subject)
                current = self._now()
                if current >= permit.deadline:
                    raise GatewayError("DEADLINE_EXCEEDED")
                pricing.effective(destination, current)
                authorize(request, destination, grants, current, synthetic_only=True)
                tariff = pricing.tariff
                if (
                    size * tariff.tokens_per_wire_byte + tariff.framing_tokens
                    > profile.input_tokens
                ):
                    raise GatewayError("INPUT_LIMIT")
                months = billing_months(current, permit.deadline, tariff.billing_lag_seconds)

                def send_intent(connection: sqlite3.Connection) -> None:
                    self._check_subject(connection, request, expected_version, current)
                    self._check_revision(LedgerRecords(connection), pricing)
                    LedgerRecords(connection).reserve(reservation)
                    self._record_sending(reservation.id, current, months, pricing, connection)

                self._gate.write(self._db, send_intent)
                reserved = True
                if attempts is not None:
                    attempts.append(reservation.id)

            try:
                async with asyncio.timeout(remaining):
                    response = await exchange(
                        destination,
                        request,
                        disclosed,
                        profile.output_tokens,
                        handler=handler,
                        before_send=before_send,
                        evidence=evidence,
                        delta=collect if delta is not None else None,
                        gate=self._gate.lock,
                        protected_credentials=self._protected,
                        credential=credential,
                        live=live,
                        timeout_seconds=remaining,
                        inner_transport=inner_transport,
                    )
                meter = usage(response)
                month = evidence.billing_month
                if len(attempt.possible_months) == 1 and month is None:
                    month = attempt.possible_months[0]
                if meter.input_tokens <= 0 or month not in attempt.possible_months:
                    raise GatewayError("BILLING_UNCERTAIN")
                assert month is not None
                charge = pricing.tariff.charge(meter)
                actual = Usage(
                    reservation_id=attempt.id,
                    month=month,
                    input_tokens=meter.input_tokens,
                    output_tokens=meter.output_tokens,
                    cached_input_tokens=meter.cached_input_tokens,
                    reasoning_output_tokens=meter.reasoning_output_tokens,
                    charge=charge,
                    provenance_ref=provenance_ref,
                    settled_at=self._now(),
                )

                over_limit = (
                    meter.input_tokens > profile.input_tokens
                    or meter.output_tokens > profile.output_tokens
                )
                self._db.write(partial(self._settle, actual, evidence.request_id, over_limit))
            except BaseException as failure:
                stamp = max(now, self._now())
                if reserved:
                    self.ledger.write(partial(self._retain_or_release, attempt.id, stamp, evidence))
                if not isinstance(failure, Exception):
                    raise
                if (
                    evidence.pre_send_transient
                    and self._now() + timedelta(seconds=delay) < permit.deadline
                    and self._retry(permit)
                ):
                    await asyncio.sleep(delay)
                    delay *= 2
                    continue
                if isinstance(failure, GatewayError):
                    raise
                if isinstance(failure, BudgetDenied):
                    raise GatewayError("BUDGET_DENIED") from None
                if isinstance(failure, TimeoutError):
                    raise GatewayError("DEADLINE_EXCEEDED") from None
                raise GatewayError("PROVIDER_ATTEMPT_FAILED") from None
            if (
                charge > maximum
                or meter.input_tokens > profile.input_tokens
                or meter.output_tokens > profile.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            try:
                reply = self._normalize(request, response, meter)
            except ValidationError:
                raise GatewayError("INVALID_RESPONSE") from None
            if delta is not None:
                emit = self._guard_delta(request.subject, delta)
                assert emit is not None
                for fragment in fragments:
                    if self._now() >= permit.deadline:
                        raise GatewayError("DEADLINE_EXCEEDED")
                    await emit(fragment)
            return reply.model_copy(
                update={"request_id": evidence.request_id, "attempt_id": attempt.id}
            )
