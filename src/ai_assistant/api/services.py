"""Application adapters for HTTP reads, lifecycle mutations and disabled runtime ports."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cached_property
from threading import RLock
from typing import TYPE_CHECKING, Protocol
from uuid import UUID, uuid4

from ai_assistant.api.auth import RateWindow
from ai_assistant.api.errors import PublicError, rate_limited
from ai_assistant.api.schemas import (
    Answer,
    ApprovalDecision,
    ApprovalStatus,
    ApprovalView,
    AuditView,
    ConversationDetail,
    ConversationSummary,
    InputQuestion,
    MessageRequest,
    MessageView,
    Page,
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
from ai_assistant.config import Settings
from ai_assistant.domain.conversations import ConversationManager, ExplicitAction, TurnSubmission
from ai_assistant.domain.lifecycle import (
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
from ai_assistant.llm.contracts import Classification, Content, GatewayError, ModelRequest
from ai_assistant.llm.contracts import Message as ModelMessage
from ai_assistant.runtime.control import ExecutionControl, unresolved_local
from ai_assistant.runtime.executor import METADATA, Executor
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords
from ai_assistant.storage.records import (
    Approval,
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
    from ai_assistant.llm.gateway import ModelGateway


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
    ) -> None:
        self._database = database
        repository = TaskRepository(database)
        self._tasks = TaskManager(repository)
        self._chat = ConversationManager(database)
        self._conversations = ConversationRepository(database)
        self.gate = database.execution_gate
        self.execution = ExecutionControl(database, self._chat, clock)
        policy = Policy()
        approvals = ApprovalManager(repository, policy)
        executor = Executor(
            database,
            self._tasks,
            policy,
            approvals,
            clock,
            {"system_health": METADATA, "project_metadata": METADATA},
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
        self._turn_jobs: set[asyncio.Task[TurnView]] = set()
        self._settings = settings
        self._clock = clock
        self._intake_lock = RLock()
        self._intakes = RateWindow(30)

    @cached_property
    def models(self) -> ModelGateway:
        from ai_assistant.llm.gateway import ModelGateway

        return ModelGateway(self._database, clock=self._clock)

    def reconcile_startup(self) -> None:
        now = self._clock()
        self._tasks.reconcile_startup(now)
        self._chat.reconcile_startup(now)

    def start(self) -> None:
        self._worker = asyncio.create_task(self.worker.run(), name="assistant-worker")

    async def shutdown(self) -> None:
        with self.gate.lock:
            self.gate.closing = True
            self.gate.signal()
        await asyncio.gather(*self._turn_jobs, return_exceptions=True)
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

        def read(connection: sqlite3.Connection) -> SystemStatus:
            state = TaskRecords(connection).controls()
            balance = LedgerRecords(connection).balance(month)
            queued = connection.execute("SELECT COUNT(*) FROM tasks WHERE status='QUEUED'")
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
                budget_status="disabled",
                configured_providers={
                    "mock": self.mock,
                    "ollama": self._settings.local_profile is not None,
                    "openai": self._settings.openai_api_key is not None
                    and bool(self._settings.openai_api_key),
                    "gemini": self._settings.gemini_api_key is not None
                    and bool(self._settings.gemini_api_key),
                },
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

    def submit_message(
        self, owner: str, chat_id: UUID, key: str, body: MessageRequest
    ) -> tuple[TurnView, bool]:
        with self._intake_lock:
            now = self._clock()
            delay = self._intakes.retry_after(now.timestamp())
            if delay and not self._database.read(
                lambda connection: ConversationRepository.turn_key_exists(
                    connection, self._conversation(connection, owner, chat_id).id, key
                )
            ):
                raise rate_limited(delay)
            turn, replay = self._chat.submit(
                owner,
                TurnSubmission(conversation_id=chat_id, request_key=key, **body.model_dump()),
                now,
            )
            if not replay:
                self._intakes.consume(now.timestamp())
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

    def schedule_turn(
        self,
        owner: str,
        chat_id: UUID,
        turn: TurnView,
        body: MessageRequest,
        delta: Delta,
    ) -> asyncio.Task[TurnView]:
        job = asyncio.create_task(self._generate(owner, chat_id, turn, body, delta))
        self._turn_jobs.add(job)
        job.add_done_callback(self._turn_jobs.discard)
        return job

    async def _generate(
        self,
        owner: str,
        chat_id: UUID,
        turn: TurnView,
        body: MessageRequest,
        delta: Delta,
    ) -> TurnView:
        identifier = turn.turn_id

        def admit() -> None:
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
                    offline=True,
                ),
            )

        async def emit(fragment: str) -> None:
            current = self.turn(owner, chat_id, identifier)
            if current.state == "GENERATING":
                await delta(fragment)

        try:
            with self.gate.track(identifier):
                answer: str | None = None
                if body.mode != "conversation" and body.text.startswith("/task "):
                    with self.gate.lock:
                        admit()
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
                    try:
                        reply = await self.models.offline(
                            self.fixture_request(owner, chat_id, turn),
                            delta=emit,
                            admit=admit,
                        )
                        answer = reply.text
                    except GatewayError:
                        # A privacy or input denial can precede the fixture boundary.
                        with self.gate.lock:
                            if self.turn(owner, chat_id, identifier).state == "QUEUED":
                                admit()
                with self.gate.lock:
                    self.gate.check_subject(identifier)
                    current = self.turn(owner, chat_id, identifier)
                    self._chat.finish_generation(
                        owner,
                        chat_id,
                        identifier,
                        current.conversation_revision,
                        "COMPLETED" if answer is not None else "FAILED",
                        self._clock(),
                        text=answer,
                    )
        except (asyncio.CancelledError, IllegalTransition, StaleVersion, StopActive):
            with self.gate.lock:
                current = self.turn(owner, chat_id, identifier)
                if current.state in {"QUEUED", "GENERATING"}:
                    self._chat.stop_generation(
                        owner, chat_id, identifier, current.conversation_revision, self._clock()
                    )
                    current = self.turn(owner, chat_id, identifier)
                if current.state == "STOP_REQUESTED":
                    self._chat.finish_stop(
                        owner,
                        chat_id,
                        identifier,
                        current.conversation_revision,
                        "offline_generation_quiesced",
                        self._clock(),
                    )
        return self.turn(owner, chat_id, identifier)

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
                self._chat.finish_stop(
                    owner,
                    chat_id,
                    turn_id,
                    snapshot.conversation_revision,
                    "no_generation_claim",
                    now,
                )
            return snapshot, True, current.state == "QUEUED"
