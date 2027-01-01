"""Bounded task scheduling and offline proposal routing."""

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from ai_assistant.domain.lifecycle import (
    Advance,
    Claim,
    CleanupEvidence,
    LifecycleError,
    Verification,
)
from ai_assistant.domain.tasks import StepMove, TaskManager
from ai_assistant.llm.contracts import GatewayError, ToolProposal
from ai_assistant.runtime.executor import Executor
from ai_assistant.storage.database import Database, DatabaseError
from ai_assistant.storage.records import Attempt, Document, Step, SystemControl, Task, utc_text
from ai_assistant.storage.repositories import Conflict, TaskRecords
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy, digest
from ai_assistant.tools.registry import Denied

LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _DirectSkill:
    """A name already resolved by the application registry, outside provider schemas."""

    name: str
    call_id: str = "offline-direct"
    arguments: Document = field(default_factory=dict)


class Worker:
    def __init__(
        self,
        database: Database,
        tasks: TaskManager,
        approvals: ApprovalManager,
        executor: Executor,
        policy: Policy,
        clock: Callable[[], datetime],
        *,
        proposer: Callable[[Task], Awaitable[tuple[ToolProposal, ...]]] | None = None,
        phone_live: Callable[[str], bool] = lambda session: False,
    ) -> None:
        self.db = database
        self.gate = database.execution_gate
        self.tasks = tasks
        self.approvals = approvals
        self.executor = executor
        self.policy = policy
        self.clock = clock
        self.proposer = proposer
        self.phone_live = phone_live

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        wake_event = asyncio.Event()
        self.gate.register_wake(loop, wake_event)
        try:
            # Keep the scheduler alive while an admitted step is being cancelled.
            while not self.gate.closing and not self.gate.failed:
                # Clear before reading DB so any write committed during tick() re-sets wake_event.
                wake_event.clear()
                job = asyncio.create_task(self.tick())
                result = (await asyncio.gather(job, return_exceptions=True))[0]
                delay = 0.05
                if isinstance(result, (sqlite3.Error, DatabaseError, OSError)):
                    with self.gate.lock:
                        self.gate.failed = True
                        self.gate.signal()
                    LOG.error("Worker stopped after a storage failure.")
                    break
                elif isinstance(result, BaseException) and not isinstance(
                    result, (LifecycleError, Conflict, asyncio.CancelledError)
                ):
                    with self.gate.lock:
                        self.gate.failed = True
                        self.gate.signal()
                    LOG.error("Worker stopped after an unexpected execution failure.")
                    break
                elif isinstance(result, (int, float)):
                    delay = float(result)
                if self.gate.closing or self.gate.failed:
                    break
                if delay <= 0.0:
                    await asyncio.sleep(0)
                else:
                    try:
                        await asyncio.wait_for(wake_event.wait(), timeout=delay)
                    except TimeoutError:
                        pass
        finally:
            self.gate.unregister_wake(loop, wake_event)

    def _snapshot(
        self, connection: sqlite3.Connection
    ) -> tuple[list[tuple[Task, list[Attempt]]], SystemControl, UUID | None, float]:
        cancelled = self._cancelled_batch(connection)
        control = TaskRecords(connection).controls()
        if control.stop_latched or control.restore_pending:
            return cancelled, control, None, 30.0
        now_text = utc_text(self.clock())
        candidate = self._candidate(connection, now_text)
        if candidate is not None:
            return cancelled, control, candidate, 0.0
        # No immediate work: check whether any open planner task or pending approval exists
        # so fake-clock deadline tests still progress promptly while true idle sleeps cleanly.
        has_open = connection.execute(
            "SELECT 1 FROM tasks WHERE execution_owner='planner' "
            "AND status NOT IN ('SUCCEEDED','FAILED','CANCELLED','BLOCKED') LIMIT 1"
        ).fetchone()
        if has_open is None:
            has_open = connection.execute(
                "SELECT 1 FROM approvals WHERE status='PENDING' LIMIT 1"
            ).fetchone()
        delay = 0.1 if has_open is not None else 30.0
        return cancelled, control, None, delay

    def _candidate(
        self, connection: sqlite3.Connection, now_text: str | None = None
    ) -> UUID | None:
        stamp = utc_text(self.clock()) if now_text is None else now_text
        row = connection.execute(
            "SELECT t.id FROM tasks t WHERE t.execution_owner='planner' AND ("
            "t.status IN ('QUEUED','READY','VERIFYING') "
            "OR (t.status IN ('NEEDS_USER_INPUT','WAITING_BUDGET','INTERRUPTED') "
            "AND t.deadline<=?) "
            "OR (t.status='AWAITING_APPROVAL' AND (t.deadline<=? OR NOT EXISTS "
            "(SELECT 1 FROM approvals a WHERE a.task_id=t.id AND a.status='PENDING' "
            "AND a.expires_at>?)))) "
            "ORDER BY CASE WHEN t.status='VERIFYING' THEN 0 ELSE 1 END,t.updated_at,t.id LIMIT 1",
            (stamp,) * 3,
        ).fetchone()
        return None if row is None else UUID(row[0])

    def _end_phone_work(self) -> None:
        """ADR-0017: work that a phone started and that has not begun ends with its sign-in.

        A running step finishes first. A pending approval stays for the laptop to decide.
        """
        rows = self.db.read(
            lambda connection: connection.execute(
                "SELECT id, owner_id, json_extract(evidence, '$.phone_session') FROM tasks "
                "WHERE execution_owner='planner' AND status IN ('QUEUED','READY') "
                "AND json_extract(evidence, '$.phone_session') IS NOT NULL"
            ).fetchall()
        )
        for identifier, owner, session in rows:
            if not self.phone_live(session):
                self.tasks.request_cancel(
                    owner, UUID(identifier), self.clock(), reason="phone_session_ended"
                )

    async def tick(self) -> float:
        with self.gate.lock:
            self._end_phone_work()
            cancelled, control, candidate, idle_delay = self.db.read(self._snapshot)
            self._cleanup(cancelled)
            self.gate.check()
            if control.stop_latched or control.restore_pending:
                return 30.0
            if candidate is None:
                return idle_delay
            task, steps = self.db.read(lambda c: self._detail(c, candidate))
            status = task.status
            planning = self.tasks.claim_next(self.clock()) if status == "QUEUED" else None
            dispatch = self._ready(task, steps) if status not in {"QUEUED", "VERIFYING"} else None
        if planning is not None:
            identifier = planning.task_id
            task, steps = self.db.read(lambda c: self._detail(c, identifier))
            await self._plan(task, steps, planning)
            return 0.0
        elif status == "VERIFYING":
            await self._verify(task)
            return 0.0
        elif dispatch is not None:
            claim, approval = dispatch
            try:
                await self.executor.execute(claim, approval)
            except Denied:
                with self.gate.lock:
                    self._block_dispatch(claim)
            return 0.0
        return 0.05

    async def _verify(self, task: Task) -> None:
        with self.gate.track(task.id):
            with self.gate.lock:
                self.gate.check_subject(task.id)
                claim = self.tasks.claim_verifier(task.id, task.version, self.clock())
                attempt, step = self.db.read(
                    lambda c: self._checkpoint(c, task.id, claim.attempt_id)
                )
            verification = asyncio.create_task(
                asyncio.to_thread(self.executor.verify, attempt, step)
            )
            try:
                decision = await asyncio.shield(verification)
            except asyncio.CancelledError:
                await verification
                raise
            except Exception:
                decision = Verification(verdict="inconclusive", reference="verifier_failed")
            with self.gate.lock:
                self.gate.check_subject(task.id)
                self.tasks.finish_verification(claim, decision, self.clock())

    @staticmethod
    def _detail(connection: sqlite3.Connection, identifier: UUID) -> tuple[Task, list[Step]]:
        records = TaskRecords(connection)
        task = records.task(identifier)
        assert task is not None
        return task, records.steps(identifier)

    @staticmethod
    def _checkpoint(
        connection: sqlite3.Connection, task_id: UUID, attempt_id: UUID | None
    ) -> tuple[Attempt, Step]:
        records = TaskRecords(connection)
        attempt = next(item for item in records.open_attempts(task_id) if item.id == attempt_id)
        step = records.step(attempt.step_id)
        assert step is not None
        return attempt, step

    async def _plan(self, task: Task, steps: list[Step], claim: Claim) -> None:
        with self.gate.track(task.id):
            try:
                proposals = () if steps else await self._propose(task)
                plan = () if steps else self._plan_steps(task, proposals)
                change = Advance(target="READY", reference="offline_plan_validated")
            except (Denied, GatewayError, TimeoutError) as error:
                plan = ()
                if isinstance(error, GatewayError) and str(error) == "BUDGET_DENIED":
                    change = Advance(target="WAITING_BUDGET", reference="provider_budget_denied")
                elif isinstance(error, TimeoutError):
                    change = Advance(
                        target="FAILED",
                        reference="planning_timeout",
                        error_code="PLANNING_TIMEOUT",
                    )
                else:
                    change = Advance(
                        target="BLOCKED",
                        reference="offline_route_denied",
                        error_code="NO_OFFLINE_ACTION",
                    )
            with self.gate.lock:
                self.gate.check_subject(task.id)
                current, _ = self.tasks.detail(task.owner_id, task.id)
                if current.version != claim.version:
                    return
                if self.db.read(lambda c: TaskRecords(c).unresolved_provider_holds(task.id)):
                    self.tasks.interrupt_planning(claim, self.clock())
                    return
                now = self.clock()
                if now >= task.deadline:
                    plan = ()
                    change = Advance(
                        target="FAILED",
                        reference="deadline_elapsed",
                        error_code="TASK_TIMED_OUT",
                    )
                self.tasks.advance(
                    task.id,
                    task.version,
                    change,
                    now,
                    claim=claim,
                    new_steps=plan,
                    step_moves=(
                        StepMove(
                            step_id=plan[0].id,
                            expected_version=1,
                            target="READY",
                        ),
                    )
                    if plan
                    else (),
                )

    async def _propose(self, task: Task) -> tuple[ToolProposal | _DirectSkill, ...]:
        name = task.instruction.removeprefix("/task ").strip()
        try:
            self.policy.registry.resolve(name, "1")
        except Denied:
            if self.proposer is None:
                raise
            remaining = max(0, (task.deadline - self.clock()).total_seconds())
            async with asyncio.timeout(min(remaining, 5)):
                return await self.proposer(task)
        return (_DirectSkill(name),)

    def _plan_steps(
        self, task: Task, proposals: tuple[ToolProposal | _DirectSkill, ...]
    ) -> tuple[Step, ...]:
        if not 1 <= len(proposals) <= 8 or len({p.call_id for p in proposals}) != len(proposals):
            raise Denied("PLAN_LIMIT")
        steps = []
        seen: set[tuple[str, str]] = set()
        for index, proposal in enumerate(proposals):
            tool = self.policy.registry.resolve(proposal.name, "1")
            # ADR-0018: a plan, a model or "/task" can never name a computer action.
            if tool.boundary == "computer" or not self.executor.supports(tool):
                raise Denied("CAPABILITY_DISABLED")
            arguments = tool.parse(proposal.arguments)
            key = (tool.name, digest(arguments))
            if key in seen:
                raise Denied("PLAN_REPEATED_CALL")
            seen.add(key)
            steps.append(
                Step(
                    id=uuid4(),
                    task_id=task.id,
                    ordinal=index,
                    tool_id=tool.name,
                    tool_version=tool.version,
                    arguments=arguments,
                    risk=tool.risk,
                )
            )
        return tuple(steps)

    def _ready(self, task: Task, steps: list[Step]) -> tuple[Claim, UUID | None] | None:
        now = self.clock()
        step = next((candidate for candidate in steps if candidate.ordinal == task.cursor), None)
        if step is not None and step.status == "AWAITING_APPROVAL":
            records, _ = self.approvals.list(task.owner_id, None, task.id, 100, 0, now)
            task, steps = self.tasks.detail(task.owner_id, task.id)
            step = next(candidate for candidate in steps if candidate.ordinal == task.cursor)
            if task.status == "BLOCKED":
                return None
            approved = next((a for a in records if a.status == "APPROVED"), None)
        else:
            approved = None
        if now >= task.deadline:
            self.tasks.advance(
                task.id,
                task.version,
                Advance(target="FAILED", reference="deadline_elapsed", error_code="TASK_TIMED_OUT"),
                now,
                step_moves=(
                    StepMove(step_id=step.id, expected_version=step.version, target="FAILED"),
                )
                if step is not None and step.status in {"PLANNED", "READY", "AWAITING_APPROVAL"}
                else (),
            )
            return None
        if step is None:
            self.tasks.advance(
                task.id,
                task.version,
                Advance(target="BLOCKED", reference="missing_plan_step", error_code="NO_PLAN_STEP"),
                now,
            )
            return None
        if task.status == "AWAITING_APPROVAL":
            self.approvals.request(task.owner_id, task.id, task.version, step.id, step.version, now)
            return None
        decision = self.approvals.evaluate(task.owner_id, task.id, step.id, now)
        if decision.result == "deny" or (step.status == "AWAITING_APPROVAL" and approved is None):
            self._move(task, step, "BLOCKED", now)
            return None
        if decision.result == "approval_required" and approved is None:
            self._move(task, step, "AWAITING_APPROVAL", now)
            return None
        return (
            self.tasks.claim_step(task.id, task.version, step.id, step.version, now),
            None if approved is None else approved.id,
        )

    def _move(
        self,
        task: Task,
        step: Step,
        target: Literal["BLOCKED", "AWAITING_APPROVAL"],
        now: datetime,
        *,
        claim: Claim | None = None,
    ) -> None:
        self.tasks.advance(
            task.id,
            task.version,
            Advance(target=target, reference="offline_policy_decision"),
            now,
            claim=claim,
            step_moves=(StepMove(step_id=step.id, expected_version=step.version, target=target),),
        )

    def _block_dispatch(self, claim: Claim) -> None:
        task, steps = self.db.read(lambda c: self._detail(c, claim.task_id))
        step = next(item for item in steps if item.id == claim.step_id)
        self.approvals.list(task.owner_id, None, task.id, 100, 0, self.clock())
        current, _ = self.tasks.detail(task.owner_id, task.id)
        if current.version == claim.version:
            self._move(task, step, "BLOCKED", self.clock(), claim=claim)

    def _cleanup(self, batch: list[tuple[Task, list[Attempt]]] | None = None) -> None:
        items = self.db.read(self._cancelled_batch) if batch is None else batch
        for task, attempts in items:
            if self.gate.count(task.id):
                continue

            # Only local fixture completion or a known never-started checkpoint
            # provides cleanup evidence. Recovered uncontained work stays held.
            def inspect(
                connection: sqlite3.Connection, attempts: list[Attempt] = attempts
            ) -> CleanupEvidence:
                records = TaskRecords(connection)
                effects = []
                for attempt in attempts:
                    step = records.step(attempt.step_id)
                    if (
                        step is not None
                        and (proof := self.executor.effect(attempt, step)) is not None
                    ):
                        effects.append(proof)
                return CleanupEvidence(
                    quiescence_ref="offline_execution_quiesced", effects=tuple(effects)
                )

            self.tasks.finish_cancellation(
                task.id,
                task.version,
                self.db.read(inspect),
                self.clock(),
            )

    @staticmethod
    def _cancelled_batch(connection: sqlite3.Connection) -> list[tuple[Task, list[Attempt]]]:
        records = TaskRecords(connection)
        rows = connection.execute(
            "SELECT t.id FROM tasks t WHERE t.execution_owner='planner' "
            "AND t.status='CANCEL_REQUESTED' AND NOT EXISTS ("
            "SELECT 1 FROM execution_attempts a JOIN task_steps s ON a.step_id=s.id "
            "WHERE s.task_id=t.id AND a.phase<>'CLOSED' "
            "AND COALESCE(json_extract(a.launch_evidence,'$.local_quiesced'),0)<>1 "
            "AND COALESCE(json_extract(a.launch_evidence,'$.in_process'),0)<>1) "
            "ORDER BY t.updated_at,t.id LIMIT 32"
        )
        result = []
        for row in rows:
            task = records.task(UUID(row[0]))
            assert task is not None
            result.append((task, records.open_attempts(task.id)))
        return result
