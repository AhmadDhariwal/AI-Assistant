"""Transactional task lifecycle operations. Claims carry no dispatch authority."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from ai_assistant.domain.lifecycle import (
    STEP_TRANSITIONS,
    TASK_TRANSITIONS,
    TERMINAL_TASKS,
    Advance,
    BudgetUnavailable,
    Claim,
    CleanupEvidence,
    EffectEvidence,
    IdempotencyConflict,
    IllegalTransition,
    IntakeAdmission,
    NotFound,
    OwnerAnswer,
    Ref,
    RetryAdvice,
    StaleVersion,
    StopActive,
    TaskIntake,
    Verification,
    require_transition,
)
from ai_assistant.storage.records import (
    Attempt,
    AuditEntry,
    Document,
    ExecutionOwner,
    Positive,
    Record,
    Step,
    StepStatus,
    Task,
    TaskStatus,
    Timestamp,
    utc_text,
)
from ai_assistant.storage.repositories import TaskRecords, TaskRepository

_CLAIM = "lifecycle_claim"
_SAFE = "safe_checkpoint_ref"
RECOVERED_READY = "recovered_ready_claim"
# The phone's sign-in that last started this task. Its next step needs that sign-in to be valid.
PHONE = "phone_session"


def _started_by(evidence: Document, session: str | None) -> Document:
    """Whoever starts, resumes or approves a task last is responsible for its next step."""
    kept = {key: value for key, value in evidence.items() if key != PHONE}
    return kept if session is None else {**kept, PHONE: session}


def approved_by(evidence: Document, session: str | None) -> Document:
    """The same evidence that a status change keeps, with who approved the next step."""
    kept = {k: v for k, v in evidence.items() if k not in {_CLAIM, RECOVERED_READY}}
    return _started_by(kept, session)


class StepMove(Record):
    step_id: UUID
    expected_version: Positive
    target: Literal["READY", "AWAITING_APPROVAL", "BLOCKED", "FAILED"]


def audit(
    records: TaskRecords,
    task: Task,
    at: datetime,
    code: str,
    *,
    step: Step | None = None,
    attempt: Attempt | None = None,
    refs: tuple[str, ...] = (),
) -> None:
    records.append_audit(
        AuditEntry(
            actor="lifecycle",
            task_id=task.id,
            step_id=None if step is None else step.id,
            attempt_id=None if attempt is None else attempt.id,
            event_code=code,
            occurred_at=at,
            evidence_refs=refs,
        )
    )


def load_task(
    records: TaskRecords,
    task_id: UUID,
    *,
    owner: str | None = None,
    version: int | None = None,
) -> Task:
    task = records.task(task_id)
    if task is None or (owner is not None and task.owner_id != owner):
        raise NotFound("Task was not found.")
    if version is not None and task.version != version:
        raise StaleVersion("Task version has changed.")
    return task


def load_step(records: TaskRecords, task: Task, step_id: UUID, version: int | None = None) -> Step:
    step = records.step(step_id)
    if step is None or step.task_id != task.id:
        raise NotFound("Step was not found for this task.")
    if version is not None and step.version != version:
        raise StaleVersion("Step version has changed.")
    return step


def require_unstopped(records: TaskRecords) -> None:
    control = records.controls()
    if control.stop_latched or control.restore_pending:
        raise StopActive("Continuation is stopped.")


def change_task(
    records: TaskRecords,
    task: Task,
    status: TaskStatus,
    at: datetime,
    *,
    changes: Document | None = None,
) -> Task:
    if task.execution_owner != "planner":
        raise IllegalTransition("Use the specialist workflow for this task.")
    require_transition(TASK_TRANSITIONS, task.status, status)
    if at < task.updated_at:
        raise StaleVersion("Task timestamp would move backwards.")
    data = dict(changes or {})
    if "evidence" not in data:
        data["evidence"] = {
            key: value
            for key, value in task.evidence.items()
            if key not in {_CLAIM, RECOVERED_READY}
        }
    updated = Task.model_validate(
        task.model_copy(
            update={
                "status": status,
                "version": task.version + 1,
                "updated_at": at,
                **data,
            }
        )
    )
    records.save_task(updated, task.version)
    return updated


def change_step(records: TaskRecords, step: Step, status: StepStatus) -> Step:
    require_transition(STEP_TRANSITIONS, step.status, status)
    updated = step.model_copy(update={"status": status, "version": step.version + 1})
    records.save_step(updated, step.version)
    return updated


def intake(
    records: TaskRecords,
    owner: str,
    request: TaskIntake,
    admission: IntakeAdmission,
    at: datetime,
    *,
    execution_owner: ExecutionOwner = "planner",
) -> tuple[Task, bool]:
    request = TaskIntake.model_validate(request)
    payload, fingerprint = request.canonical()
    if request.idempotency_key is not None:
        previous = records.task_by_key(owner, request.idempotency_key)
        if previous is not None:
            if (
                previous.execution_owner != execution_owner
                or previous.request_hash != fingerprint
                or previous.normalized_intake != payload
            ):
                raise IdempotencyConflict("Intake key is bound to a different request.")
            return previous, True
    admission = IntakeAdmission.model_validate(admission)
    require_unstopped(records)
    if not admission.rate_available or not admission.route_available:
        raise IllegalTransition("New task admission is unavailable.")
    if not admission.budget_available:
        raise BudgetUnavailable("New task is outside current budget admission.")
    if at >= admission.deadline:
        raise IllegalTransition("Task deadline has elapsed.")
    task = records.create_task(
        Task(
            id=uuid4(),
            owner_id=owner,
            instruction=request.instruction,
            execution_owner=execution_owner,
            metadata=dict(request.metadata),
            routing={"profile": request.routing_profile},
            idempotency_key=request.idempotency_key,
            request_hash=fingerprint,
            normalized_intake=payload,
            evidence=_started_by({}, admission.session),
            deadline=admission.deadline,
            created_at=at,
            updated_at=at,
        )
    )
    audit(records, task, at, "task_queued")
    return task, False


def request_cancel(
    records: TaskRecords, task: Task, at: datetime, *, reason: str = "owner_cancel"
) -> Task:
    if task.status == "CANCEL_REQUESTED":
        return task
    at = max(at, task.updated_at)  # Also after Windows has set its clock back.
    result = change_task(
        records,
        task,
        "CANCEL_REQUESTED",
        at,
        changes={
            "cancellation_cause": reason,
            "cancellation_at": utc_text(at),
            "evidence": {
                **{key: value for key, value in task.evidence.items() if key != _CLAIM},
                "cancel_from": task.status,
            },
        },
    )
    for approval in records.live_approvals(task.id):
        records.save_approval(
            approval.model_copy(update={"status": "REVOKED", "decided_at": at}),
            approval.status,
        )
        audit(records, task, at, "approval_revoked_for_cancel", refs=(str(approval.id),))
    for step in records.steps(task.id):
        if step.status in {"RUNNING", "VERIFYING"}:
            change_step(records, step, "CANCEL_REQUESTED")
        # INTENT_PERSISTED cannot be called cancelled before launch evidence is resolved.
    audit(records, task, at, "task_cancel_requested")
    return result


def _claim(
    records: TaskRecords,
    task: Task,
    at: datetime,
    kind: Literal["planning", "ready_step", "verify_only"],
    *,
    step: Step | None = None,
    attempt: Attempt | None = None,
) -> Claim:
    if task.evidence.get(_CLAIM) is not None or at < task.updated_at:
        raise StaleVersion("Task already has a claim or has advanced.")
    claim = Claim(
        task_id=task.id,
        version=task.version + 1,
        token=uuid4(),
        kind=kind,
        step_id=None if step is None else step.id,
        step_version=None if step is None else step.version,
        attempt_id=None if attempt is None else attempt.id,
    )
    updated = task.model_copy(
        update={
            "status": "PLANNING" if kind == "planning" else task.status,
            "version": claim.version,
            "updated_at": at,
            "evidence": {**task.evidence, _CLAIM: claim.model_dump(mode="json")},
        }
    )
    records.save_task(updated, task.version)
    audit(records, task, at, f"claim_{kind}", step=step, attempt=attempt)
    return claim


def _match_claim(task: Task, claim: Claim) -> None:
    if (
        task.id != claim.task_id
        or task.version != claim.version
        or task.evidence.get(_CLAIM) != claim.model_dump(mode="json")
    ):
        raise StaleVersion("Lifecycle claim is stale or does not match.")


def _eligible(records: TaskRecords, task: Task, at: datetime) -> None:
    require_unstopped(records)
    if task.execution_owner != "planner":
        raise IllegalTransition("This workflow has a separate execution owner.")
    if at >= task.deadline:
        raise IllegalTransition("Task deadline has elapsed.")
    if records.open_attempts(task.id) or records.unresolved_provider_holds(task.id):
        raise IllegalTransition("Prior attempts or provider holds are unresolved.")


def _approved(records: TaskRecords, task: Task, step: Step, at: datetime) -> bool:
    """Read current approval state for scheduling. The gate owns scope verification."""
    return any(
        approval.status == "APPROVED"
        and approval.step_id == step.id
        and approval.step_version == step.version
        and approval.owner_id == task.owner_id
        and at < approval.expires_at
        for approval in records.live_approvals(task.id)
    )


class TaskManager:
    def __init__(self, repository: TaskRepository) -> None:
        self._repository = repository

    def submit(
        self,
        owner: str,
        request: TaskIntake,
        admission: IntakeAdmission,
        at: Timestamp,
        *,
        execution_owner: ExecutionOwner = "planner",
    ) -> tuple[Task, bool]:
        return self._repository.write(
            lambda records: intake(
                records, owner, request, admission, at, execution_owner=execution_owner
            )
        )

    def detail(self, owner: str, task_id: UUID) -> tuple[Task, list[Step]]:
        return self._repository.read(
            lambda records: (load_task(records, task_id, owner=owner), records.steps(task_id))
        )

    def list_tasks(self, owner: str, *, limit: int = 20, offset: int = 0) -> list[Task]:
        if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
            raise ValueError("Invalid task page.")
        return self._repository.read(
            lambda records: records.tasks(owner, limit=limit, offset=offset)
        )

    def claim_next(self, at: Timestamp) -> Claim | None:
        """Atomically claim the oldest eligible queued task for planning."""

        def take(records: TaskRecords) -> Claim | None:
            require_unstopped(records)
            for task in records.queued_tasks():
                if at >= task.deadline:
                    expired = change_task(
                        records, task, "FAILED", at, changes={"error_code": "TASK_TIMED_OUT"}
                    )
                    audit(records, expired, at, "task_deadline_expired")
                    continue
                _eligible(records, task, at)
                return _claim(records, task, at, "planning")
            return None

        return self._repository.write(take)

    def claim_step(
        self, task_id: UUID, version: int, step_id: UUID, step_version: int, at: Timestamp
    ) -> Claim:
        def take(records: TaskRecords) -> Claim:
            task = load_task(records, task_id, version=version)
            step = load_step(records, task, step_id, step_version)
            _eligible(records, task, at)
            eligible_step = step.status == "READY" or (
                step.status == "AWAITING_APPROVAL" and _approved(records, task, step, at)
            )
            if task.status != "READY" or not eligible_step or step.ordinal != task.cursor:
                raise IllegalTransition("Task does not have the requested ready step.")
            return _claim(records, task, at, "ready_step", step=step)

        return self._repository.write(take)

    def release_step(self, claim: Claim, at: Timestamp) -> Task:
        def release(records: TaskRecords) -> Task:
            task = load_task(records, claim.task_id, version=claim.version)
            _match_claim(task, claim)
            if claim.kind != "ready_step" or task.status != "READY" or at < task.updated_at:
                raise IllegalTransition("Claim cannot be released.")
            updated = task.model_copy(
                update={
                    "version": task.version + 1,
                    "updated_at": at,
                    "evidence": {
                        key: value for key, value in task.evidence.items() if key != _CLAIM
                    },
                }
            )
            records.save_task(updated, task.version)
            audit(records, task, at, "ready_claim_released")
            return updated

        return self._repository.write(release)

    def advance(
        self,
        task_id: UUID,
        version: int,
        change: Advance,
        at: Timestamp,
        *,
        claim: Claim | None = None,
        new_steps: tuple[Step, ...] = (),
        step_moves: tuple[StepMove, ...] = (),
    ) -> Task:
        """Apply a trusted planning or pre-dispatch decision without authorizing a launch."""
        change = Advance.model_validate(change)

        def write(records: TaskRecords) -> Task:
            task = load_task(records, task_id, version=version)
            require_unstopped(records)
            require_transition(TASK_TRANSITIONS, task.status, change.target)
            if task.status == "VERIFYING" or records.open_attempts(task.id):
                raise IllegalTransition("Resolve the original attempt using the evidence path.")
            if records.unresolved_provider_holds(task.id):
                raise IllegalTransition("Provider holds require reconciliation.")
            if task.evidence.get(_CLAIM) is not None or task.status == "PLANNING":
                if claim is None:
                    raise StaleVersion("The active lifecycle claim is required.")
                _match_claim(task, claim)
            if at >= task.deadline and not (
                change.target == "FAILED" and change.error_code == "TASK_TIMED_OUT"
            ):
                raise IllegalTransition("Task deadline has elapsed.")
            if change.error_code == "TASK_TIMED_OUT" and (
                change.target != "FAILED" or at < task.deadline
            ):
                raise IllegalTransition("Timeout requires an elapsed deadline.")
            if task.status == "RUNNING" and change.target == "READY":
                if not change.attempts_remaining or not records.completed_without_effect(
                    task.id, task.cursor
                ):
                    raise IllegalTransition("Retry requires a proven safe attempt and capacity.")
            if task.status == "AWAITING_APPROVAL" and change.target == "READY":
                current = next(
                    (step for step in records.steps(task.id) if step.ordinal == task.cursor),
                    None,
                )
                if current is None or not _approved(records, task, current, at):
                    raise IllegalTransition("A current recorded approval is required.")
            if new_steps and (task.status != "PLANNING" or change.target != "READY"):
                raise IllegalTransition("New steps require a validated planning decision.")
            for candidate in new_steps:
                step = Step.model_validate(candidate)
                if step.task_id != task.id or step.status != "PLANNED" or step.version != 1:
                    raise IllegalTransition(
                        "New plan steps must be unclaimed and belong to the task."
                    )
                records.create_step(step)
            for move in step_moves:
                step = load_step(records, task, move.step_id, move.expected_version)
                if step.status == "AWAITING_APPROVAL" and move.target == "READY":
                    raise IllegalTransition("The step version remains bound to its approval.")
                if (
                    step.status == "RUNNING"
                    and move.target == "READY"
                    and (
                        not change.attempts_remaining
                        or not records.completed_without_effect(task.id, step.ordinal)
                    )
                ):
                    raise IllegalTransition("Step retry requires a durable no-launch checkpoint.")
                change_step(records, step, move.target)
                audit(records, task, at, "step_advanced", step=step, refs=(change.reference,))
            evidence = {key: value for key, value in task.evidence.items() if key != _CLAIM}
            if change.target == "NEEDS_USER_INPUT":
                if change.question_id is None:
                    raise IllegalTransition("A question identifier is required.")
                evidence["question_id"] = str(change.question_id)
            result = change_task(
                records,
                task,
                change.target,
                at,
                changes={
                    "error_code": change.error_code,
                    "evidence": evidence,
                },
            )
            audit(records, task, at, "task_advanced", refs=(change.reference,))
            return result

        return self._repository.write(write)

    def request_cancel(
        self, owner: str, task_id: UUID, at: Timestamp, *, reason: str = "owner_cancel"
    ) -> Task:
        return self._repository.write(
            lambda records: request_cancel(
                records, load_task(records, task_id, owner=owner), at, reason=reason
            )
        )

    def interrupt_planning(self, claim: Claim, at: Timestamp) -> None:
        def interrupt(records: TaskRecords) -> None:
            task = load_task(records, claim.task_id, version=claim.version)
            _match_claim(task, claim)
            if claim.kind != "planning" or not records.unresolved_provider_holds(task.id):
                raise IllegalTransition("Planning has no unresolved provider use.")
            _interrupt(records, task, at, None)

        self._repository.write(interrupt)

    def resume(
        self,
        owner: str,
        task_id: UUID,
        version: int,
        action: OwnerAnswer | RetryAdvice,
        at: Timestamp,
        *,
        session: str | None = None,
    ) -> Task:
        action = type(action).model_validate(action)

        def resume(records: TaskRecords) -> Task:
            task = load_task(records, task_id, owner=owner, version=version)
            _eligible(records, task, at)
            evidence = _started_by(task.evidence, session)
            if isinstance(action, OwnerAnswer):
                if task.status != "NEEDS_USER_INPUT" or evidence.get("question_id") != str(
                    action.question_id
                ):
                    raise IllegalTransition("Answer does not match the pending question.")
                del evidence["question_id"]
                evidence["owner_answer"] = action.answer
            elif task.status == "WAITING_BUDGET":
                if (
                    action.priced_at is None
                    or action.price_expires_at is None
                    or not action.priced_at <= at < action.price_expires_at
                    or records.controls().billing_review_pending
                ):
                    raise BudgetUnavailable("A current priced precheck is required.")
            elif task.status == "INTERRUPTED":
                if (
                    not action.safe_checkpoint_ref
                    or evidence.get(_SAFE) != action.safe_checkpoint_ref
                ):
                    raise IllegalTransition("No matching safe continuation checkpoint.")
            else:
                raise IllegalTransition("Task is not resumable.")
            updated = change_task(records, task, "QUEUED", at, changes={"evidence": evidence})
            audit(records, task, at, "task_resumed")
            return updated

        return self._repository.write(resume)

    def record_result(
        self,
        task_id: UUID,
        version: int,
        attempt_id: UUID,
        step_version: int,
        result: Document,
        reference: Ref,
        at: Timestamp,
    ) -> Task:
        """Persist a registered attempt's result. Verification is a separate decision."""
        reference = TypeAdapter(Ref).validate_python(reference)

        def record(records: TaskRecords) -> Task:
            task = load_task(records, task_id, version=version)
            require_unstopped(records)
            attempt = records.attempt(attempt_id)
            if task.status != "RUNNING" or attempt is None or attempt.phase != "LAUNCHED":
                raise IllegalTransition("An existing registered attempt is required.")
            step = load_step(records, task, attempt.step_id, step_version)
            if step.status != "RUNNING" or step.ordinal != task.cursor or at < attempt.updated_at:
                raise IllegalTransition("Execution result does not match the running checkpoint.")
            records.save_attempt(
                attempt.model_copy(
                    update={
                        "phase": "RESULT",
                        "result_evidence": result,
                        "updated_at": at,
                    }
                ),
                "LAUNCHED",
            )
            change_step(records, step, "VERIFYING")
            updated = change_task(records, task, "VERIFYING", at)
            audit(
                records, task, at, "result_recorded", step=step, attempt=attempt, refs=(reference,)
            )
            return updated

        return self._repository.write(record)

    def claim_verifier(self, task_id: UUID, version: int, at: Timestamp) -> Claim:
        def take(records: TaskRecords) -> Claim:
            task = load_task(records, task_id, version=version)
            require_unstopped(records)
            attempt, step = _verification_checkpoint(records, task)
            return _claim(records, task, at, "verify_only", step=step, attempt=attempt)

        return self._repository.write(take)

    def record_uncertain(
        self,
        task_id: UUID,
        version: int,
        attempt_id: UUID,
        reference: Ref,
        at: Timestamp,
    ) -> Task:
        """Persist an indeterminate effect for an existing gate attempt."""
        reference = TypeAdapter(Ref).validate_python(reference)

        def record(records: TaskRecords) -> Task:
            task = load_task(records, task_id, version=version)
            require_unstopped(records)
            attempts = records.open_attempts(task.id)
            if task.status != "RUNNING" or attempt_id not in {attempt.id for attempt in attempts}:
                raise IllegalTransition("Uncertainty requires an existing running attempt.")
            updated = _uncertain(records, task, at, attempts)
            audit(records, task, at, "execution_effect_uncertain", refs=(reference,))
            return updated

        return self._repository.write(record)

    def record_unconfirmed_cleanup(self, task_id: UUID, attempt_id: UUID, at: Timestamp) -> Task:
        """Quarantine an existing attempt without claiming its process tree has stopped."""

        def record(records: TaskRecords) -> Task:
            task = load_task(records, task_id)
            attempts = records.open_attempts(task.id)
            if task.status not in {"RUNNING", "CANCEL_REQUESTED"} or len(attempts) != 1:
                raise IllegalTransition("Cleanup requires an existing execution attempt.")
            attempt = attempts[0]
            if attempt.id != attempt_id:
                raise StaleVersion("Cleanup belongs to another attempt.")
            marked = attempt.model_copy(
                update={
                    "launch_evidence": {**attempt.launch_evidence, "cleanup_unconfirmed": True},
                }
            )
            updated = _uncertain(records, task, max(at, task.updated_at), [marked])
            audit(
                records,
                updated,
                updated.updated_at,
                "execution_cleanup_unconfirmed",
                attempt=marked,
            )
            return updated

        return self._repository.write(record)

    def finish_verification(self, claim: Claim, decision: Verification, at: Timestamp) -> Task:
        decision = Verification.model_validate(decision)

        def finish(records: TaskRecords) -> Task:
            task = load_task(records, claim.task_id, version=claim.version)
            require_unstopped(records)
            _match_claim(task, claim)
            attempt, step = _verification_checkpoint(records, task)
            if claim.kind != "verify_only" or (
                claim.attempt_id,
                claim.step_id,
                claim.step_version,
            ) != (attempt.id, step.id, step.version):
                raise StaleVersion("Verifier claim no longer matches its checkpoint.")
            if at < attempt.updated_at:
                raise StaleVersion("Attempt timestamp would move backwards.")
            if decision.verdict == "inconclusive":
                updated = _uncertain(records, task, at, (attempt,))
            else:
                updated = _finish_known(records, task, step, attempt, decision.verdict, at)
            audit(
                records,
                task,
                at,
                f"verification_{decision.verdict}",
                step=step,
                attempt=attempt,
                refs=(decision.reference,),
            )
            return updated

        return self._repository.write(finish)

    def finish_cancellation(
        self,
        task_id: UUID,
        version: int,
        cleanup: CleanupEvidence,
        at: Timestamp,
    ) -> Task:
        cleanup = CleanupEvidence.model_validate(cleanup)

        def finish(records: TaskRecords) -> Task:
            task = load_task(records, task_id, version=version)
            if task.status != "CANCEL_REQUESTED":
                raise IllegalTransition("Task does not await cancellation cleanup.")
            moment = max(at, task.updated_at)  # Also after Windows has set its clock back.
            attempts = records.open_attempts(task.id)
            evidence = _effect_index(attempts, cleanup.effects)
            if records.unresolved_provider_holds(task.id) or any(
                attempt.id not in evidence
                or evidence[attempt.id].outcome == "inconclusive"
                or (attempt.phase == "INTENT" and not evidence[attempt.id].no_launch)
                for attempt in attempts
            ):
                unresolved = _uncertain(records, task, moment, attempts)
                audit(
                    records, task, moment, "cancellation_unresolved", refs=(cleanup.quiescence_ref,)
                )
                return unresolved
            _close_effects(records, attempts, evidence, moment)
            for step in records.steps(task.id):
                if "CANCELLED" in STEP_TRANSITIONS.get(step.status, ()):
                    change_step(records, step, "CANCELLED")
            updated = change_task(records, task, "CANCELLED", moment)
            audit(records, task, moment, "task_cancelled", refs=(cleanup.quiescence_ref,))
            return updated

        return self._repository.write(finish)

    def reconcile_unknown(
        self,
        owner: str,
        task_id: UUID,
        version: int,
        effects: tuple[EffectEvidence, ...],
        at: Timestamp,
    ) -> Task:
        """Record independent evidence under the latch without opening a dispatch path."""

        def reconcile(records: TaskRecords) -> Task:
            task = load_task(records, task_id, owner=owner, version=version)
            if task.status != "UNKNOWN_OUTCOME":
                raise IllegalTransition("Task has no uncertain outcome to reconcile.")
            attempts = records.open_attempts(task.id)
            evidence = _effect_index(attempts, effects)
            if (
                not attempts
                or len(evidence) != len(attempts)
                or any(entry.outcome == "inconclusive" for entry in effects)
                or records.unresolved_provider_holds(task.id)
            ):
                audit(
                    records,
                    task,
                    at,
                    "reconciliation_inconclusive",
                    refs=tuple(entry.reference for entry in effects),
                )
                return task
            _close_effects(records, attempts, evidence, at)
            for step in records.steps(task.id):
                if step.status == "UNKNOWN_OUTCOME":
                    change_step(records, step, "BLOCKED")
            updated = change_task(records, task, "BLOCKED", at)
            audit(
                records,
                task,
                at,
                "uncertain_task_reconciled",
                refs=tuple(entry.reference for entry in effects),
            )
            return updated

        return self._repository.write(reconcile)

    def reconcile_startup(self, at: Timestamp) -> None:
        """Reconcile once under sole database ownership, before admitting lifecycle callers."""

        def reconcile(records: TaskRecords) -> None:
            stopped = records.controls().stop_latched or records.controls().restore_pending
            for task in records.tasks(limit=-1):
                if task.execution_owner != "planner":
                    continue
                stamp = max(at, task.updated_at)
                expired = _expire_approvals(records, task, stamp)
                if task.status in TERMINAL_TASKS or task.status == "UNKNOWN_OUTCOME":
                    continue
                if stopped and task.status != "CANCEL_REQUESTED":
                    task = request_cancel(records, task, stamp, reason="emergency_stop")
                elif PHONE in task.evidence:
                    # The phone's sign-in ended with the last start. Nothing new starts for it.
                    if task.status in {"QUEUED", "PLANNING", "READY", "AWAITING_APPROVAL"}:
                        task = request_cancel(records, task, stamp, reason="phone_session_ended")
                    elif task.status == "VERIFYING":
                        # The next sign-in can have the same name as the old one.
                        task = _end_phone(records, task, stamp)
                if task.status == "CANCEL_REQUESTED":
                    if (
                        not records.open_attempts(task.id)
                        and not records.unresolved_provider_holds(task.id)
                        and all(
                            step.status
                            not in {
                                "INTENT_PERSISTED",
                                "RUNNING",
                                "VERIFYING",
                                "CANCEL_REQUESTED",
                                "UNKNOWN_OUTCOME",
                            }
                            for step in records.steps(task.id)
                        )
                        and task.evidence.get("cancel_from")
                        in {
                            "QUEUED",
                            "READY",
                            "AWAITING_APPROVAL",
                            "NEEDS_USER_INPUT",
                            "WAITING_BUDGET",
                            "INTERRUPTED",
                        }
                    ):
                        for step in records.steps(task.id):
                            if "CANCELLED" in STEP_TRANSITIONS.get(step.status, ()):
                                change_step(records, step, "CANCELLED")
                        change_task(records, task, "CANCELLED", stamp)
                        audit(records, task, stamp, "startup_cancel_never_dispatched")
                    continue
                attempts = records.open_attempts(task.id)
                if task.status == "VERIFYING":
                    if not _valid_checkpoint(records, task):
                        _uncertain(records, task, stamp, attempts)
                        audit(records, task, stamp, "startup_verification_uncertain")
                    else:
                        _clear_recovered_claim(records, task, stamp)
                    continue
                if task.status == "RUNNING":
                    if not attempts and records.completed_without_effect(task.id, task.cursor):
                        _interrupt(records, task, stamp, "startup_proven_no_launch")
                    else:
                        _uncertain(records, task, stamp, attempts)
                        audit(records, task, stamp, "startup_execution_uncertain")
                    continue
                if task.status == "PLANNING":
                    checkpoint = (
                        None
                        if (attempts or records.unresolved_provider_holds(task.id))
                        else "startup_orphaned_planning"
                    )
                    _interrupt(records, task, stamp, checkpoint)
                    continue
                if task.status in {"QUEUED", "READY", "AWAITING_APPROVAL"} and (
                    not attempts and not records.unresolved_provider_holds(task.id)
                ):
                    if stamp >= task.deadline:
                        change_task(
                            records, task, "FAILED", stamp, changes={"error_code": "TASK_TIMED_OUT"}
                        )
                        audit(records, task, stamp, "startup_deadline_expired")
                        continue
                    if expired and task.status in {"READY", "AWAITING_APPROVAL"}:
                        change_task(
                            records,
                            task,
                            "BLOCKED",
                            stamp,
                            changes={"error_code": "APPROVAL_EXPIRED"},
                        )
                        audit(records, task, stamp, "startup_approval_expired")
                        continue
                _clear_recovered_claim(records, task, stamp)

        self._repository.write(reconcile)


def _end_phone(records: TaskRecords, task: Task, at: datetime) -> Task:
    updated = task.model_copy(
        update={
            "version": task.version + 1,
            "updated_at": at,
            "evidence": _started_by(task.evidence, "ended"),
        }
    )
    records.save_task(updated, task.version)
    return updated


def _expire_approvals(records: TaskRecords, task: Task, at: datetime) -> bool:
    expired = False
    for approval in records.live_approvals(task.id):
        if approval.expires_at <= at:
            records.save_approval(
                approval.model_copy(update={"status": "EXPIRED", "decided_at": at}),
                approval.status,
            )
            step = load_step(records, task, approval.step_id)
            if (
                task.status in {"AWAITING_APPROVAL", "READY"}
                and step.ordinal == task.cursor
                and step.status in {"AWAITING_APPROVAL", "READY"}
                and step.version == approval.step_version
            ):
                change_step(records, step, "BLOCKED")
                expired = True
            audit(records, task, at, "approval_expired_on_startup", refs=(str(approval.id),))
    return expired


def _valid_checkpoint(records: TaskRecords, task: Task) -> bool:
    try:
        _verification_checkpoint(records, task)
    except (IllegalTransition, NotFound):
        return False
    return True


def _clear_recovered_claim(records: TaskRecords, task: Task, at: datetime) -> None:
    if _CLAIM not in task.evidence:
        return
    evidence = {key: value for key, value in task.evidence.items() if key != _CLAIM}
    if task.status == "READY":
        claim = Claim.model_validate(task.evidence[_CLAIM])
        previous = evidence.get(RECOVERED_READY)
        evidence[RECOVERED_READY] = {
            "ready_version": task.version + 1,
            "step_id": str(claim.step_id),
            "step_version": claim.step_version,
            "origin_version": (
                previous.get("origin_version", claim.version)
                if isinstance(previous, dict)
                else claim.version
            ),
        }
    updated = task.model_copy(
        update={
            "version": task.version + 1,
            "updated_at": at,
            "evidence": evidence,
        }
    )
    records.save_task(updated, task.version)
    audit(records, task, at, "startup_released_lifecycle_claim")


def _interrupt(records: TaskRecords, task: Task, at: datetime, checkpoint: str | None) -> None:
    evidence = {key: value for key, value in task.evidence.items() if key not in {_CLAIM, _SAFE}}
    if checkpoint is not None:
        evidence[_SAFE] = checkpoint
    change_task(
        records,
        task,
        "INTERRUPTED",
        at,
        changes={
            "recovery_count": task.recovery_count + 1,
            "evidence": evidence,
        },
    )
    audit(records, task, at, "startup_task_interrupted")


def _verification_checkpoint(records: TaskRecords, task: Task) -> tuple[Attempt, Step]:
    attempts = records.open_attempts(task.id)
    if task.status != "VERIFYING" or len(attempts) != 1 or attempts[0].phase != "RESULT":
        raise IllegalTransition("Task has no exclusive committed verification checkpoint.")
    attempt = attempts[0]
    step = load_step(records, task, attempt.step_id)
    if step.status != "VERIFYING" or step.ordinal != task.cursor:
        raise IllegalTransition("Verification step does not match the committed result.")
    return attempt, step


def _finish_known(
    records: TaskRecords,
    task: Task,
    step: Step,
    attempt: Attempt,
    verdict: Literal["verified", "postcondition_failed", "blocked"],
    at: datetime,
) -> Task:
    if verdict == "verified":
        change_step(records, step, "SUCCEEDED")
        next_step = next(
            (
                candidate
                for candidate in records.steps(task.id)
                if candidate.ordinal > step.ordinal
                and candidate.status
                in {
                    "PLANNED",
                    "READY",
                    "AWAITING_APPROVAL",
                }
            ),
            None,
        )
        if at >= task.deadline:
            updated = change_task(
                records, task, "FAILED", at, changes={"error_code": "TASK_TIMED_OUT"}
            )
        elif next_step is None:
            updated = change_task(records, task, "SUCCEEDED", at)
        else:
            if next_step.status == "PLANNED":
                change_step(records, next_step, "READY")
            updated = change_task(records, task, "READY", at, changes={"cursor": next_step.ordinal})
    else:
        status: Literal["BLOCKED", "FAILED"] = "BLOCKED" if verdict == "blocked" else "FAILED"
        change_step(records, step, status)
        updated = change_task(records, task, status, at)
    records.save_attempt(
        attempt.model_copy(
            update={
                "phase": "CLOSED",
                "outcome": "CONFIRMED" if verdict == "verified" else "FAILED",
                "updated_at": at,
            }
        ),
        "RESULT",
    )
    return updated


def _uncertain(
    records: TaskRecords,
    task: Task,
    at: datetime,
    attempts: tuple[Attempt, ...] | list[Attempt],
) -> Task:
    for step in records.steps(task.id):
        if "UNKNOWN_OUTCOME" in STEP_TRANSITIONS.get(step.status, ()):
            change_step(records, step, "UNKNOWN_OUTCOME")
    for attempt in attempts:
        records.save_attempt(
            attempt.model_copy(
                update={"outcome": "UNKNOWN", "updated_at": max(at, attempt.updated_at)}
            ),
            attempt.phase,
        )
    return change_task(records, task, "UNKNOWN_OUTCOME", at)


def _effect_index(
    attempts: list[Attempt], effects: tuple[EffectEvidence, ...]
) -> dict[UUID, EffectEvidence]:
    effects = tuple(EffectEvidence.model_validate(entry) for entry in effects)
    entries = {entry.attempt_id: entry for entry in effects}
    known = {attempt.id: attempt for attempt in attempts}
    if (
        len(entries) != len(effects)
        or entries.keys() - known.keys()
        or any(entry.no_launch and entry.outcome != "effect_absent" for entry in effects)
        or any(entry.no_launch and known[entry.attempt_id].phase != "INTENT" for entry in effects)
    ):
        raise IllegalTransition("Evidence does not match the task attempts.")
    return entries


def _close_effects(
    records: TaskRecords,
    attempts: list[Attempt],
    evidence: dict[UUID, EffectEvidence],
    at: datetime,
) -> None:
    for attempt in attempts:
        outcome = "NOT_EXECUTED" if evidence[attempt.id].no_launch else "FAILED"
        records.save_attempt(
            attempt.model_copy(
                update={
                    "outcome": outcome,
                    "phase": "CLOSED",
                    "updated_at": max(at, attempt.updated_at),
                }
            ),
            attempt.phase,
        )
