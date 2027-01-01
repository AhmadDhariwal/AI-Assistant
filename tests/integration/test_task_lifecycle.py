"""Offline API-01/02, REC-01 and EXEC-01 domain evidence."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from test_sqlite_storage import protected  # noqa: F401

from ai_assistant.domain.lifecycle import (
    STEP_TRANSITIONS,
    TASK_TRANSITIONS,
    Advance,
    BudgetUnavailable,
    Claim,
    CleanupEvidence,
    EffectEvidence,
    IdempotencyConflict,
    IllegalTransition,
    IntakeAdmission,
    LifecycleError,
    NotFound,
    OwnerAnswer,
    RetryAdvice,
    StaleVersion,
    StopActive,
    TaskIntake,
    Verification,
    require_transition,
)
from ai_assistant.domain.tasks import StepMove, TaskManager
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Attempt, Step, Task
from ai_assistant.storage.repositories import TaskRecords, TaskRepository

NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
LATER = NOW + timedelta(seconds=1)
ADMISSION = IntakeAdmission(deadline=NOW + timedelta(minutes=10))


@pytest.fixture
def repository() -> Iterator[TaskRepository]:
    with Database.open() as database:
        yield TaskRepository(database)


def _submit(manager: TaskManager, key: str | None = None) -> Task:
    return manager.submit(
        "fixture",
        TaskIntake(instruction="Review synthetic text", idempotency_key=key),
        ADMISSION,
        NOW,
    )[0]


def _latch(records: TaskRecords) -> None:
    current = records.controls()
    records.save_controls(
        current.model_copy(update={"stop_latched": True, "generation": current.generation + 1}),
        current.generation,
    )


def _gate_fixture(
    repository: TaskRepository,
    *,
    phase: str = "LAUNCHED",
) -> tuple[Task, Step, Attempt, Approval]:
    """Seed a prior gate checkpoint directly through the P1-02 test boundary."""
    initial = _submit(TaskManager(repository))
    task = initial.model_copy(update={"status": "RUNNING", "version": 2})
    step = Step(
        id=uuid4(),
        task_id=task.id,
        ordinal=0,
        tool_id="synthetic",
        tool_version="1",
        risk="R3",
        status="RUNNING" if phase == "LAUNCHED" else "INTENT_PERSISTED",
    )
    approval = Approval(
        id=uuid4(),
        task_id=task.id,
        step_id=step.id,
        step_version=step.version,
        owner_id=task.owner_id,
        snapshot={},
        fingerprint="synthetic",
        expires_at=ADMISSION.deadline,
        status="CONSUMED",
        consumed_at=NOW,
    )
    attempt = Attempt.model_validate(
        {
            "id": uuid4(),
            "step_id": step.id,
            "attempt_no": 1,
            "approval_id": approval.id,
            "fingerprint": "synthetic",
            "created_at": NOW,
            "updated_at": NOW,
            "phase": phase,
        }
    )

    def seed(records: TaskRecords) -> None:
        records.save_task(task, initial.version)
        records.create_step(step)
        records.create_approval(approval)
        records.create_attempt(attempt)

    repository.write(seed)
    return task, step, attempt, approval


def test_api01_concurrent_exact_replay_precedes_all_mutable_admission(
    repository: TaskRepository,
) -> None:
    manager = TaskManager(repository)
    request = TaskIntake(
        instruction="Only synthetic text", idempotency_key="Case.Key", metadata={"z": True, "a": 1}
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: manager.submit("fixture", request, ADMISSION, NOW), range(4))
        )
    task = results[0][0]
    assert {record.id for record, _ in results} == {task.id}
    assert sum(not replay for _, replay in results) == 1
    repository.write(_latch)
    denied = IntakeAdmission(
        deadline=NOW,
        route_available=False,
        rate_available=False,
        budget_available=False,
    )
    same = request.model_copy(update={"metadata": {"a": 1, "z": True}})
    assert manager.submit("fixture", same, denied, LATER) == (task, True)
    with pytest.raises(IdempotencyConflict):
        manager.submit(
            "fixture", request.model_copy(update={"instruction": "Changed"}), denied, LATER
        )
    with pytest.raises(StopActive):
        manager.submit("someone-else", request, denied, LATER)
    assert manager.list_tasks("fixture", limit=1, offset=1) == []
    with pytest.raises(NotFound):
        manager.detail("someone-else", task.id)
    assert len(repository.read(lambda records: records.audit(task.id))) == 1


def test_api02_claims_are_exclusive_and_steps_use_cas(repository: TaskRepository) -> None:
    manager = TaskManager(repository)
    task = _submit(manager)
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: manager.claim_next(NOW), range(2)))
    planning = next(claim for claim in claims if claim is not None)
    assert claims.count(None) == 1
    step = Step(
        id=uuid4(), task_id=task.id, ordinal=0, tool_id="synthetic", tool_version="1", risk="R3"
    )
    ready = manager.advance(
        task.id,
        planning.version,
        Advance(target="READY", reference="fixture_plan"),
        NOW,
        claim=planning,
        new_steps=(step,),
        step_moves=(StepMove(step_id=step.id, expected_version=1, target="READY"),),
    )
    with pytest.raises(StaleVersion):
        manager.claim_step(task.id, ready.version, step.id, 1, NOW)

    def take() -> object:
        try:
            return manager.claim_step(task.id, ready.version, step.id, 2, NOW)
        except StaleVersion:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: take(), range(2)))
    assert results.count(None) == 1
    assert manager.detail("fixture", task.id)[0].status == "READY"
    assert repository.read(lambda records: records.open_attempts(task.id)) == []
    assert repository.read(lambda records: records.live_approvals(task.id)) == []


def test_api02_guarded_answer_and_budget_resume(repository: TaskRepository) -> None:
    manager = TaskManager(repository)
    task = _submit(manager)
    claim = manager.claim_next(NOW)
    assert claim is not None
    question = uuid4()
    waiting = manager.advance(
        task.id,
        claim.version,
        Advance(target="NEEDS_USER_INPUT", reference="question_needed", question_id=question),
        NOW,
        claim=claim,
    )
    with pytest.raises(IllegalTransition):
        manager.resume(
            "fixture",
            task.id,
            waiting.version,
            OwnerAnswer(question_id=uuid4(), answer="synthetic"),
            NOW,
        )
    with pytest.raises(StaleVersion):
        manager.resume(
            "fixture",
            task.id,
            waiting.version - 1,
            OwnerAnswer(question_id=question, answer="synthetic"),
            NOW,
        )
    queued = manager.resume(
        "fixture", task.id, waiting.version, OwnerAnswer(question_id=question, answer="yes"), NOW
    )
    assert queued.status == "QUEUED"
    claim = manager.claim_next(NOW)
    assert claim is not None
    budget = manager.advance(
        task.id,
        claim.version,
        Advance(target="WAITING_BUDGET", reference="budget"),
        NOW,
        claim=claim,
    )
    with pytest.raises(BudgetUnavailable):
        manager.resume(
            "fixture",
            task.id,
            budget.version,
            RetryAdvice(priced_at=NOW, price_expires_at=LATER),
            LATER,
        )
    assert (
        manager.resume(
            "fixture",
            task.id,
            budget.version,
            RetryAdvice(priced_at=NOW, price_expires_at=LATER),
            NOW,
        ).status
        == "QUEUED"
    )


@pytest.mark.parametrize(
    ("graph", "terminal"),
    [
        (TASK_TRANSITIONS, ("SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED")),
        (STEP_TRANSITIONS, ("SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED")),
    ],
)
def test_api02_state_graph_rejects_all_other_edges(graph, terminal) -> None:
    states = set(graph) | set(terminal)
    for source in states:
        for target in states:
            if target in graph.get(source, ()):
                require_transition(graph, source, target)
            else:
                with pytest.raises(IllegalTransition):
                    require_transition(graph, source, target)


def test_rec01_committed_result_survives_restart_and_verifier_claim_is_exclusive(
    protected: Path,  # noqa: F811
) -> None:
    path = protected / "domain.sqlite"
    with Database.open(path, trusted_root=protected) as database:
        repository = TaskRepository(database)
        manager = TaskManager(repository)
        task, step, attempt, approval = _gate_fixture(repository)
        verifying = manager.record_result(
            task.id,
            task.version,
            attempt.id,
            step.version,
            {"fixture_receipt": "recorded"},
            "receipt",
            NOW,
        )
        old_claim = manager.claim_verifier(task.id, verifying.version, NOW)
    with Database.open(path, trusted_root=protected) as database:
        repository = TaskRepository(database)
        manager = TaskManager(repository)
        manager.reconcile_startup(LATER)
        restored, steps = manager.detail("fixture", task.id)
        assert (restored.status, steps[0].status) == ("VERIFYING", "VERIFYING")
        with pytest.raises(StaleVersion):
            manager.finish_verification(
                old_claim, Verification(verdict="verified", reference="stale"), LATER
            )

        def take() -> Claim | None:
            try:
                return manager.claim_verifier(task.id, restored.version, LATER)
            except StaleVersion:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: take(), range(2)))
        assert claims.count(None) == 1
        claim = next(claim for claim in claims if claim is not None)
        current = repository.read(lambda records: records.open_attempts(task.id))
        assert len(current) == 1 and current[0].id == claim.attempt_id == attempt.id
        assert current[0].attempt_no == 1
        assert current[0].result_evidence == {"fixture_receipt": "recorded"}
        assert repository.read(lambda records: records.approval(approval.id)) == approval
        done = manager.finish_verification(
            claim,
            Verification(verdict="verified", reference="independent_evidence"),
            LATER,
        )
        assert done.status == "SUCCEEDED"
        manager.reconcile_startup(LATER)
        assert manager.detail("fixture", task.id)[0] == done
        assert repository.read(lambda records: records.open_attempts(task.id)) == []


def test_rec01_uncertain_intent_cannot_replay_and_can_reconcile_under_latch(
    repository: TaskRepository,
) -> None:
    manager = TaskManager(repository)
    task, _, attempt, _ = _gate_fixture(repository, phase="INTENT")
    manager.reconcile_startup(LATER)
    unknown, steps = manager.detail("fixture", task.id)
    assert (unknown.status, steps[0].status) == ("UNKNOWN_OUTCOME", "UNKNOWN_OUTCOME")
    assert manager.claim_next(LATER) is None
    with pytest.raises(IllegalTransition):
        manager.resume("fixture", task.id, unknown.version, RetryAdvice(), LATER)
    with pytest.raises(IllegalTransition):
        manager.claim_verifier(task.id, unknown.version, LATER)
    repository.write(_latch)
    inconclusive = EffectEvidence(attempt_id=attempt.id, outcome="inconclusive", reference="log")
    assert (
        manager.reconcile_unknown("fixture", task.id, unknown.version, (inconclusive,), LATER)
        == unknown
    )
    evidence = EffectEvidence(
        attempt_id=attempt.id, outcome="effect_absent", reference="proof", no_launch=True
    )
    assert (
        manager.reconcile_unknown("fixture", task.id, unknown.version, (evidence,), LATER).status
        == "BLOCKED"
    )


@pytest.mark.parametrize("known", [True, False])
def test_exec01_cancel_precedes_verification_and_waits_for_cleanup(
    repository: TaskRepository,
    known: bool,
) -> None:
    manager = TaskManager(repository)
    task, step, attempt, _ = _gate_fixture(repository)
    verifying = manager.record_result(
        task.id, task.version, attempt.id, step.version, {"receipt": "fixture"}, "receipt", NOW
    )
    claim = manager.claim_verifier(task.id, verifying.version, NOW)
    requested = manager.request_cancel("fixture", task.id, LATER)
    assert requested.status == "CANCEL_REQUESTED"
    assert manager.request_cancel("fixture", task.id, LATER) == requested
    with pytest.raises(LifecycleError):
        manager.finish_verification(
            claim, Verification(verdict="verified", reference="late"), LATER
        )
    manager.reconcile_startup(LATER)
    assert manager.detail("fixture", task.id)[0] == requested
    effects = (
        EffectEvidence(attempt_id=attempt.id, outcome="effect_present", reference="receipt"),
    )
    cleaned = manager.finish_cancellation(
        task.id,
        requested.version,
        CleanupEvidence(quiescence_ref="synthetic_job_exited", effects=effects if known else ()),
        LATER,
    )
    assert cleaned.status == ("CANCELLED" if known else "UNKNOWN_OUTCOME")


def test_exec01_cancel_works_after_the_clock_was_set_back(repository: TaskRepository) -> None:
    """Emergency Stop cancels every open task. Windows can have corrected its clock before."""
    manager = TaskManager(repository)
    task = _submit(manager)
    cancelled = manager.request_cancel("fixture", task.id, NOW - timedelta(minutes=5))
    assert cancelled.status == "CANCEL_REQUESTED" and cancelled.updated_at == task.updated_at
    cleanup = CleanupEvidence(quiescence_ref="offline_execution_quiesced")
    done = manager.finish_cancellation(
        task.id, cancelled.version, cleanup, NOW - timedelta(minutes=5)
    )
    assert done.status == "CANCELLED"


def test_exec01_cancel_and_verifier_completion_cannot_both_win(
    repository: TaskRepository,
) -> None:
    manager = TaskManager(repository)
    task, step, attempt, _ = _gate_fixture(repository)
    verifying = manager.record_result(
        task.id,
        task.version,
        attempt.id,
        step.version,
        {},
        "result",
        NOW,
    )
    claim = manager.claim_verifier(task.id, verifying.version, NOW)
    barrier = Barrier(2, timeout=5)

    def cancel() -> Task | None:
        barrier.wait()
        try:
            return manager.request_cancel("fixture", task.id, LATER)
        except IllegalTransition:
            return None

    def verify() -> Task | None:
        barrier.wait()
        try:
            return manager.finish_verification(
                claim,
                Verification(verdict="verified", reference="proof"),
                LATER,
            )
        except StaleVersion:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        cancelled = pool.submit(cancel)
        verified = pool.submit(verify)
        won = [result for future in (cancelled, verified) if (result := future.result())]
    assert len(won) == 1
    assert manager.detail("fixture", task.id)[0].status == won[0].status


def test_rec01_stopped_and_inconclusive_verifiers_never_finish_successfully(
    repository: TaskRepository,
) -> None:
    task, step, attempt, _ = _gate_fixture(repository)
    manager = TaskManager(repository)
    verifying = manager.record_result(
        task.id, task.version, attempt.id, step.version, {}, "recorded", NOW
    )
    claim = manager.claim_verifier(task.id, verifying.version, NOW)
    task2, step2, attempt2, _ = _gate_fixture(repository)
    verifying2 = manager.record_result(
        task2.id, task2.version, attempt2.id, step2.version, {}, "recorded", NOW
    )
    claim2 = manager.claim_verifier(task2.id, verifying2.version, NOW)
    assert (
        manager.finish_verification(
            claim2,
            Verification(verdict="inconclusive", reference="uncertain"),
            LATER,
        ).status
        == "UNKNOWN_OUTCOME"
    )
    repository.write(_latch)
    with pytest.raises(StopActive):
        manager.finish_verification(
            claim, Verification(verdict="verified", reference="late"), LATER
        )
    manager.reconcile_startup(LATER)
    assert manager.detail("fixture", task.id)[0].status == "CANCEL_REQUESTED"


def test_rec01_expiry_blocks_awaiting_approval_without_consuming_it(
    repository: TaskRepository,
) -> None:
    manager = TaskManager(repository)
    task = _submit(manager)
    planning = manager.claim_next(NOW)
    assert planning is not None
    step = Step(
        id=uuid4(), task_id=task.id, ordinal=0, tool_id="synthetic", tool_version="1", risk="R3"
    )
    ready = manager.advance(
        task.id,
        planning.version,
        Advance(target="READY", reference="plan"),
        NOW,
        claim=planning,
        new_steps=(step,),
    )
    awaiting = manager.advance(
        task.id,
        ready.version,
        Advance(target="AWAITING_APPROVAL", reference="requires_approval"),
        NOW,
        step_moves=(StepMove(step_id=step.id, expected_version=1, target="AWAITING_APPROVAL"),),
    )
    with pytest.raises(IllegalTransition):
        manager.advance(
            task.id, awaiting.version, Advance(target="READY", reference="no_proof"), NOW
        )
    approval = Approval(
        id=uuid4(),
        task_id=task.id,
        step_id=step.id,
        step_version=2,
        owner_id=task.owner_id,
        snapshot={},
        fingerprint="synthetic",
        status="APPROVED",
        expires_at=LATER,
    )
    repository.write(lambda records: records.create_approval(approval))
    ready = manager.advance(
        task.id, awaiting.version, Advance(target="READY", reference="recorded"), NOW
    )
    advisory = manager.claim_step(task.id, ready.version, step.id, 2, NOW)
    assert advisory.kind == "ready_step"
    manager.reconcile_startup(LATER)
    blocked, steps = manager.detail("fixture", task.id)
    assert blocked.status == steps[0].status == "BLOCKED"
    expired = repository.read(lambda records: records.approval(approval.id))
    assert expired is not None and expired.status == "EXPIRED" and expired.consumed_at is None


def test_rec01_orphaned_planning_requires_matching_resume_checkpoint(
    repository: TaskRepository,
) -> None:
    manager = TaskManager(repository)
    task = _submit(manager)
    assert manager.claim_next(NOW) is not None
    manager.reconcile_startup(LATER)
    interrupted, _ = manager.detail("fixture", task.id)
    assert interrupted.status == "INTERRUPTED"
    with pytest.raises(IllegalTransition):
        manager.resume("fixture", task.id, interrupted.version, RetryAdvice(), LATER)
    assert (
        manager.resume(
            "fixture",
            task.id,
            interrupted.version,
            RetryAdvice(safe_checkpoint_ref="startup_orphaned_planning"),
            LATER,
        ).status
        == "QUEUED"
    )
