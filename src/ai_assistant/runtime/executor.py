"""Admission, execution and independent evidence checks for offline tools."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from ai_assistant.domain.lifecycle import Claim, EffectEvidence, IllegalTransition, Verification
from ai_assistant.domain.tasks import (
    TaskManager,
    _eligible,
    _match_claim,
    audit,
    change_step,
    change_task,
    load_step,
    load_task,
)
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Attempt, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy, canonical, digest
from ai_assistant.tools.registry import Denied, Tool


class NoLaunch(Exception):
    """Trusted starter proved that it performed no operation."""


@dataclass(frozen=True)
class RunningTool:
    wait: Callable[[], Awaitable[Document]]
    cleanup: Callable[[], Awaitable[bool]] | None = None
    launch_evidence: Document = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class Fixture:
    # start performs bounded local registration synchronously. wait owns cleanup
    # through cancellation and may return only after its local work has quiesced.
    start: Callable[[UUID, Document], RunningTool]
    verify: Callable[[Attempt, Step], Verification]
    in_process: bool = False
    no_external_effect: bool = False
    # What a tool with a real effect knows about an attempt that ended without a result.
    effect: Callable[[Attempt, Step], EffectEvidence] | None = None


async def _metadata_result() -> Document:
    return {"status": "ok"}


def _metadata_start(attempt: UUID, arguments: Document) -> RunningTool:
    return RunningTool(_metadata_result)


def _verify_metadata(attempt: Attempt, step: Step) -> Verification:
    # The fixed function reads no mutable resource and performs no mutation.
    valid = (
        attempt.launch_evidence.get("fixture") == step.tool_id
        and attempt.launch_evidence.get("local_quiesced") is True
        and step.arguments == {}
        and attempt.result_evidence == {"status": "ok"}
    )
    return Verification(
        verdict="verified" if valid else "postcondition_failed",
        reference="fixed_metadata_postcondition",
    )


METADATA = Fixture(_metadata_start, _verify_metadata, in_process=True, no_external_effect=True)


class Executor:
    def __init__(
        self,
        database: Database,
        tasks: TaskManager,
        policy: Policy,
        approvals: ApprovalManager,
        clock: Callable[[], datetime],
        fixtures: dict[str, Fixture],
    ) -> None:
        self._db = database
        self._gate = database.execution_gate
        self._tasks = tasks
        self._policy = policy
        self._approvals = approvals
        self._clock = clock
        self._fixtures = dict(fixtures)

    def supports(self, tool: Tool) -> bool:
        return tool.enabled and tool.name in self._fixtures

    def verify(self, attempt: Attempt, step: Step) -> Verification:
        fixture = self._fixtures.get(step.tool_id)
        if fixture is None or attempt.phase != "RESULT":
            return Verification(verdict="inconclusive", reference="no_independent_evidence")
        return fixture.verify(attempt, step)

    def effect(self, attempt: Attempt, step: Step) -> EffectEvidence | None:
        fixture = self._fixtures.get(step.tool_id)
        if fixture is not None and fixture.effect is not None:
            return fixture.effect(attempt, step)
        if (
            fixture is not None
            and fixture.no_external_effect
            and attempt.launch_evidence.get("fixture") == step.tool_id
            and attempt.launch_evidence.get("local_quiesced") is True
        ):
            return EffectEvidence(
                attempt_id=attempt.id,
                outcome="effect_absent",
                reference=f"fixture-no-effect-{attempt.id}",
            )
        return None

    def _intent(
        self, connection: sqlite3.Connection, claim: Claim, approval_id: UUID | None, at: datetime
    ) -> tuple[Task, Step, Attempt, Tool]:
        records = TaskRecords(connection)
        task = load_task(records, claim.task_id, version=claim.version)
        _match_claim(task, claim)
        _eligible(records, task, at)
        if (
            claim.kind != "ready_step"
            or claim.step_id is None
            or claim.step_version is None
            or task.status != "READY"
            or task.cancellation_at is not None
        ):
            raise IllegalTransition("Ready execution claim required.")
        step = load_step(records, task, claim.step_id, claim.step_version)
        if step.ordinal != task.cursor or step.status not in {"READY", "AWAITING_APPROVAL"}:
            raise IllegalTransition("The active step has changed.")
        tool = self._policy.registry.resolve(step.tool_id, step.tool_version)
        if not self.supports(tool):
            raise Denied("CAPABILITY_DISABLED")
        decision, _, _ = self._approvals.evaluate_in(records, task, step, at, ignore_stop=False)
        if decision.result == "deny" or decision.arguments is None:
            raise Denied(decision.code)
        approval = records.approval(approval_id) if approval_id is not None else None
        attempt = Attempt(
            id=uuid4(),
            step_id=step.id,
            attempt_no=records.next_attempt_number(step.id),
            approval_id=approval_id,
            fingerprint=approval.fingerprint
            if approval
            else digest(
                {
                    "tool_id": tool.name,
                    "tool_version": tool.version,
                    "arguments": decision.arguments,
                }
            ),
            created_at=at,
            updated_at=at,
        )
        if decision.result == "approval_required":
            self._approvals.consume_in(
                records, attempt=attempt, owner=task.owner_id, task_version=task.version, at=at
            )
            step = change_step(records, step, "READY")
        elif approval_id is None and step.status == "READY":
            records.create_attempt(attempt)
        else:
            raise Denied("APPROVAL_CONFLICT")
        step = change_step(records, step, "INTENT_PERSISTED")
        task = change_task(records, task, "RUNNING", at)
        audit(records, task, at, "execution_intent", step=step, attempt=attempt)
        return task, step, attempt, tool

    async def execute(self, claim: Claim, approval_id: UUID | None = None) -> None:
        with self._gate.track(claim.task_id):
            running: RunningTool | None = None
            registered = False
            try:
                with self._gate.lock:
                    self._gate.check_subject(claim.task_id)
                    at = self._clock()
                    task, step, attempt, tool = self._gate.write(
                        self._db, lambda c: self._intent(c, claim, approval_id, at)
                    )
                    fixture = self._fixtures[tool.name]
                    try:
                        running = fixture.start(attempt.id, tool.parse(step.arguments))
                    except NoLaunch:
                        self._gate.write(
                            self._db, lambda c: self._no_launch(c, task, step, attempt)
                        )
                        return
                    except Exception:
                        self._tasks.record_uncertain(
                            task.id, task.version, attempt.id, "starter_unconfirmed", self._clock()
                        )
                        return
                    step = self._gate.write(
                        self._db,
                        lambda c: self._registered(c, task, step, attempt, fixture, running),
                    )
                    registered = True
                failed = "EXECUTION_FAILED"
                try:
                    async with asyncio.timeout(
                        min(tool.seconds, max(0, (task.deadline - self._clock()).total_seconds()))
                    ):
                        result = await running.wait()
                    normalized = tool.output.model_validate(result).model_dump(mode="json")
                    if len(canonical(normalized)) > tool.byte_limit:
                        raise Denied("OUTPUT_LIMIT")
                    failed = ""
                except TimeoutError:
                    failed = "EXECUTION_TIMED_OUT"
                except Exception:
                    pass
            finally:
                if running is not None:
                    quiesced = await self._cleanup_running(running, fixture.in_process)
                    with self._gate.lock:
                        if not quiesced:
                            self._gate.failed = True
                            self._gate.signal()
                            self._tasks.record_unconfirmed_cleanup(
                                task.id, attempt.id, self._clock()
                            )
                        elif registered:
                            self._gate.write(
                                self._db, lambda c: self._record_quiescence(c, task, attempt)
                            )
            with self._gate.lock:
                self._gate.check_subject(task.id)
                if not failed:
                    self._tasks.record_result(
                        task.id,
                        task.version,
                        attempt.id,
                        step.version,
                        normalized,
                        "fixture_result",
                        self._clock(),
                    )
                elif fixture.no_external_effect:
                    self._gate.write(
                        self._db,
                        lambda c: self._known_failure(
                            c,
                            task,
                            step,
                            attempt,
                            failed,
                        ),
                    )
                else:
                    self._tasks.record_uncertain(
                        task.id,
                        task.version,
                        attempt.id,
                        "fixture_effect_unconfirmed",
                        self._clock(),
                    )

    @staticmethod
    async def _cleanup_running(running: RunningTool, in_process: bool) -> bool:
        if running.cleanup is None:
            return in_process
        cleanup = asyncio.ensure_future(running.cleanup())
        try:
            try:
                return await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                return await cleanup
        except (Exception, asyncio.CancelledError):
            return False

    def _record_quiescence(
        self, connection: sqlite3.Connection, task: Task, attempt: Attempt
    ) -> None:
        records = TaskRecords(connection)
        current = records.attempt(attempt.id)
        assert current is not None
        at = self._clock()
        records.save_attempt(
            current.model_copy(
                update={
                    "launch_evidence": {**current.launch_evidence, "local_quiesced": True},
                    "updated_at": at,
                }
            ),
            current.phase,
        )
        audit(records, task, at, "execution_quiesced", attempt=current)

    def _known_failure(
        self,
        connection: sqlite3.Connection,
        task: Task,
        step: Step,
        attempt: Attempt,
        code: str,
    ) -> None:
        records = TaskRecords(connection)
        current = records.attempt(attempt.id)
        assert current is not None
        at = self._clock()
        records.save_attempt(
            current.model_copy(
                update={
                    "phase": "CLOSED",
                    "outcome": "FAILED",
                    "updated_at": at,
                }
            ),
            current.phase,
        )
        change_step(records, step, "FAILED")
        failed = change_task(records, task, "FAILED", at, changes={"error_code": code})
        audit(records, failed, at, "execution_failed_known", step=step, attempt=current)

    def _registered(
        self,
        connection: sqlite3.Connection,
        task: Task,
        step: Step,
        attempt: Attempt,
        fixture: Fixture,
        running: RunningTool,
    ) -> Step:
        records = TaskRecords(connection)
        at = self._clock()
        launched = attempt.model_copy(
            update={
                "phase": "LAUNCHED",
                "outcome": "STARTED",
                "updated_at": at,
                "launch_evidence": {
                    "fixture": step.tool_id,
                    "in_process": fixture.in_process,
                    **(
                        {"fixture_evidence": running.launch_evidence}
                        if running.launch_evidence
                        else {}
                    ),
                },
            }
        )
        records.save_attempt(launched, "INTENT")
        step = change_step(records, step, "RUNNING")
        audit(records, task, at, "execution_started", step=step, attempt=launched)
        return step

    def _no_launch(
        self, connection: sqlite3.Connection, task: Task, step: Step, attempt: Attempt
    ) -> None:
        records = TaskRecords(connection)
        at = self._clock()
        records.save_attempt(
            attempt.model_copy(
                update={
                    "phase": "CLOSED",
                    "outcome": "NOT_EXECUTED",
                    "updated_at": at,
                }
            ),
            "INTENT",
        )
        change_step(records, step, "FAILED")
        failed = change_task(records, task, "FAILED", at, changes={"error_code": "START_FAILED"})
        audit(records, failed, at, "execution_did_not_start", step=step, attempt=attempt)
