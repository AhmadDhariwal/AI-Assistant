"""Scoped fixture tools. Only the in-memory simulator can be bound to the executor."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from threading import RLock
from typing import Literal, cast
from uuid import UUID

from ai_assistant.desktop.interlock import OfflineInterlock
from ai_assistant.desktop.protocol import IPCError, WireModel
from ai_assistant.desktop.target import Indicator, Snapshot, Target, inspect_target, require_target
from ai_assistant.domain.lifecycle import StopActive, Verification
from ai_assistant.runtime.executor import Fixture, NoLaunch, RunningTool
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Attempt, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.policy import Permission, Scope, digest
from ai_assistant.tools.registry import Tool, ToolSchema

OBSERVE = "fixture.observe_indicator"
SET_ON = "fixture.set_indicator_on"


class IndicatorArgs(ToolSchema):
    target: Literal["Indicator Fixture"] = "Indicator Fixture"


class SetOnArgs(IndicatorArgs):
    expected: Literal["off"] = "off"


class IndicatorResult(ToolSchema):
    indicator: Indicator


TOOLS = (
    Tool(OBSERVE, IndicatorArgs, IndicatorResult, "R1", "indicator_fixture", 128, 1, enabled=True),
    Tool(SET_ON, SetOnArgs, IndicatorResult, "R3", "indicator_fixture", 128, 1, enabled=True),
)


class Reading(WireModel):
    indicator: Indicator
    last_mutation: UUID | None = None


class SyntheticIndicator:
    """Owned memory with separate effect and observation. No calls out while mutating."""

    def __init__(
        self,
        snapshot: Snapshot,
        initial: Indicator = "off",
        *,
        before_result: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._enrolled = inspect_target(snapshot)
        self._snapshot: Snapshot | None = snapshot
        self._reading = Reading(indicator=initial)
        self._lock = RLock()
        self.before_result = before_result

    @property
    def enrolled(self) -> Target:
        return self._enrolled

    def update_snapshot(self, snapshot: Snapshot | None) -> None:
        """Inject target drift or agent loss without changing the trusted enrollment."""
        with self._lock:
            self._snapshot = snapshot

    def _read(self) -> Reading:
        if self._snapshot is None:
            raise IPCError("Indicator fixture disconnected.")
        require_target(self.enrolled, self._snapshot)
        return self._reading

    def read(self) -> Reading:
        with self._lock:
            return self._read()

    def set_on(self, attempt: UUID, interlock: OfflineInterlock, expires: datetime) -> Reading:
        with self._lock:
            current = self._read()
            if current.indicator != "off":
                raise IPCError("Indicator fixture Off precondition failed.")
            grant = interlock.grant(expires)
            interlock.claim(grant)
            next_reading = Reading(indicator="on", last_mutation=attempt)
            interlock.start_marker(grant)
            self._reading = next_reading
            return next_reading


class IndicatorTools:
    def __init__(
        self, database: Database, fixture: SyntheticIndicator, clock: Callable[[], datetime]
    ) -> None:
        if type(fixture) is not SyntheticIndicator or database.path is not None:
            raise ValueError("Indicator tools require an in-memory offline simulator.")
        self._db = database
        self._fixture = fixture
        self._clock = clock
        target = fixture.enrolled
        self._scope = Scope(
            boundary="indicator_fixture",
            root_identity=digest(target.window.model_dump(mode="json")),
            target_identity=digest(target.model_dump(mode="json")),
        )

    def evidence(self, task: Task, step: Step) -> tuple[Scope | None, Permission | None]:
        if step.tool_id not in (OBSERVE, SET_ON):
            return None, None
        try:
            reading = self._fixture.read()
            if step.tool_id == SET_ON and reading.indicator != "off":
                return None, None
        except IPCError:
            return None, None
        return self._scope, Permission(
            owner=task.owner_id,
            task=task.id,
            step=step.id,
            step_version=step.version,
            tool_id=step.tool_id,
            tool_version=step.tool_version,
            arguments_digest=digest(step.arguments),
            scope=self._scope,
            expires_at=task.deadline,
        )

    def fixtures(self) -> dict[str, Fixture]:
        return {
            OBSERVE: Fixture(
                self._observe, self._verify_observation, in_process=True, no_external_effect=True
            ),
            SET_ON: Fixture(self._set_on, self._verify_mutation, in_process=True),
        }

    def _receipt(self, reading: Reading, *, before: Indicator) -> RunningTool:
        async def reply() -> Document:
            if self._fixture.before_result is not None:
                await self._fixture.before_result()
            return {"indicator": reading.indicator}

        return RunningTool(
            reply, launch_evidence={"target": self._scope.target_identity, "before": before}
        )

    def _observe(self, _attempt: UUID, _arguments: Document) -> RunningTool:
        try:
            reading = self._fixture.read()
        except IPCError as error:
            raise NoLaunch("Indicator observation unavailable.") from error
        return self._receipt(reading, before=reading.indicator)

    def _set_on(self, attempt_id: UUID, _arguments: Document) -> RunningTool:
        def consumed(records: TaskRecords) -> tuple[UUID, datetime]:
            attempt = records.attempt(attempt_id)
            approval = (
                records.approval(attempt.approval_id)
                if attempt is not None and attempt.approval_id is not None
                else None
            )
            if (
                attempt is None
                or attempt.phase != "INTENT"
                or approval is None
                or approval.status != "CONSUMED"
                or approval.fingerprint != attempt.fingerprint
                or approval.step_id != attempt.step_id
                or approval.expires_at <= self._clock()
                or approval.snapshot.get("scope") != self._scope.model_dump(mode="json")
            ):
                raise IPCError("Indicator dispatch approval is unavailable.")
            return approval.task_id, approval.expires_at

        try:
            task, expiry = self._db.read(lambda connection: consumed(TaskRecords(connection)))
            interlock = OfflineInterlock(self._db, task, attempt_id, self._clock)
            reading = self._fixture.set_on(attempt_id, interlock, expiry)
        except (IPCError, StopActive) as error:
            # The synthetic adapter raises these only before its in-memory assignment.
            raise NoLaunch("Indicator mutation did not start.") from error
        return self._receipt(reading, before="off")

    def _independent_read(
        self, attempt: Attempt, operation: str, before: Indicator
    ) -> Reading | None:
        if (
            attempt.launch_evidence.get("fixture") != operation
            or attempt.launch_evidence.get("local_quiesced") is not True
            or attempt.launch_evidence.get("fixture_evidence")
            != {"target": self._scope.target_identity, "before": before}
        ):
            return None
        try:
            return self._fixture.read()
        except IPCError:
            return None

    def _verify_observation(self, attempt: Attempt, _step: Step) -> Verification:
        value = attempt.result_evidence.get("indicator")
        if value in ("off", "on"):
            reading = self._independent_read(attempt, OBSERVE, cast(Indicator, value))
            if reading is not None and reading.indicator == value:
                return Verification(verdict="verified", reference="indicator_observation_confirmed")
        return Verification(
            verdict="postcondition_failed", reference="indicator_observation_changed"
        )

    def _verify_mutation(self, attempt: Attempt, _step: Step) -> Verification:
        reading = self._independent_read(attempt, SET_ON, "off")
        if reading is None or (reading.indicator == "on" and reading.last_mutation != attempt.id):
            return Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed")
        if reading.indicator == "on":
            return Verification(verdict="verified", reference="indicator_transition_confirmed")
        return Verification(verdict="postcondition_failed", reference="indicator_remained_off")
