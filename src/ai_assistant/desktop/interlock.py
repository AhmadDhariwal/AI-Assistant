"""Durable dispatch boundary interlocks and stop-ordering containment.

Offline simulation tests can protect an in-memory marker with ``OfflineInterlock``.
Cross-process desktop invocation must preserve ADR-0005 actual-start invariants without
holding ``ExecutionGate.lock`` across potentially unbounded Win32/UIA calls.

Architectural limitation documented under ADR-0007:
    Neither IPC delivery, an execution permission claim, nor an in-memory synthetic marker
    proves that an external Win32/UIA operation actually started. On Windows, releasing a
    cross-process interlock right before ``IUIAutomationInvokePattern::Invoke()`` leaves a
    scheduling window where emergency stop can commit before native COM entry; therefore
    ``CrossProcessInterlock`` treats any stop occurring after ``commit_invoke_boundary()``
    as ``unknown_outcome``, escalates via bounded Job termination, forbids automatic
    replay, and requires independent verifier-only reconciliation. Real native mutation
    stays disabled pending owner review of cooperative target tokens or ADR-0005/0007
    boundary resolution.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from re import fullmatch
from typing import Literal
from uuid import UUID, uuid4

from ai_assistant.desktop.wire import CleanupFailed, IPCError
from ai_assistant.storage.database import Database
from ai_assistant.storage.repositories import TaskRecords


@dataclass(frozen=True, slots=True)
class Grant:
    channel: UUID
    attempt: UUID
    task: UUID
    fingerprint: str
    generation: int
    expires: datetime


@dataclass(frozen=True, slots=True)
class LaunchGrant:
    """Single-use cross-process invocation grant bound to attempt, target, and stop epoch."""

    channel: UUID
    attempt: UUID
    task: UUID
    fingerprint: str
    target_digest: str
    generation: int
    expires: datetime


_State = Literal["empty", "granted", "claimed", "started", "revoked"]
InvocationState = Literal[
    "empty",
    "granted",
    "claiming",
    "invoking",
    "completed",
    "revoked",
    "aborted_unknown",
]
StopDisposition = Literal["not_started", "unknown_outcome"]


class OfflineInterlock:
    """One disposable attempt and one synthetic marker protected by the core gate."""

    def __init__(
        self, database: Database, task: UUID, attempt: UUID, clock: Callable[[], datetime]
    ):
        self._db = database
        self._gate = database.execution_gate
        self._clock = clock
        self._task = task
        self._attempt = attempt
        self.channel = uuid4()
        self._state: _State = "empty"
        self._grant: Grant | None = None

    def _live(self) -> tuple[int, str, datetime]:
        self._gate.check_subject(self._task)

        def read(records: TaskRecords) -> tuple[int, str, datetime]:
            control = records.controls()
            task = records.task(self._task)
            attempt = next(
                (item for item in records.open_attempts(self._task) if item.id == self._attempt),
                None,
            )
            if (
                control.stop_latched
                or control.restore_pending
                or task is None
                or task.status != "RUNNING"
                or task.cancellation_at is not None
                or attempt is None
                or attempt.phase not in ("INTENT", "LAUNCHED")
                or self._clock() >= task.deadline
            ):
                raise IPCError("Synthetic grant is unavailable.")
            return control.generation, attempt.fingerprint, task.deadline

        return self._db.read(lambda connection: read(TaskRecords(connection)))

    def grant(self, expires: datetime) -> Grant:
        with self._gate.lock:
            if self._state != "empty":
                raise IPCError("Synthetic attempt already used.")
            generation, fingerprint, deadline = self._live()
            if not self._clock() < expires <= deadline:
                raise IPCError("Synthetic grant expiry invalid.")
            self._grant = Grant(
                self.channel,
                self._attempt,
                self._task,
                fingerprint,
                generation,
                expires,
            )
            self._state = "granted"
            return self._grant

    def claim(self, grant: Grant) -> None:
        with self._gate.lock:
            self._check_grant(grant, "granted")
            self._state = "claimed"

    def start_marker(self, grant: Grant) -> None:
        with self._gate.lock:
            self._check_grant(grant, "claimed")
            # The state transition itself is the only simulated effect.
            self._state = "started"

    def _check_grant(self, grant: Grant, expected: _State) -> None:
        if self._state != expected or grant != self._grant or self._clock() >= grant.expires:
            raise IPCError("Synthetic grant rejected.")
        generation, fingerprint, _ = self._live()
        if grant.generation != generation or grant.fingerprint != fingerprint:
            raise IPCError("Synthetic grant changed.")

    def disconnect(self) -> Literal["not_started", "unconfirmed"]:
        with self._gate.lock:
            if self._state == "started":
                return "unconfirmed"
            self._state = "revoked"
            return "not_started"


class CrossProcessInterlock:
    """Two-phase launch interlock separating fast gate checks from unbounded native calls.

    ``gate.lock`` is held only for quick state transitions and SQLite metadata reads; out-of-lock
    target/session rechecks run under ``claiming``, and actual target invocation runs outside
    ``gate.lock`` under ``invoking`` so emergency stop never blocks on a hung UIA/IPC peer.
    """

    def __init__(
        self, database: Database, task: UUID, attempt: UUID, clock: Callable[[], datetime]
    ) -> None:
        self._db = database
        self._gate = database.execution_gate
        self._clock = clock
        self._task = task
        self._attempt = attempt
        self.channel = uuid4()
        self._fixture_consumed = False
        self._state: InvocationState = "empty"
        self._grant: LaunchGrant | None = None

    @property
    def state(self) -> InvocationState:
        with self._gate.lock:
            return self._state

    @property
    def grant_record(self) -> LaunchGrant | None:
        with self._gate.lock:
            return self._grant

    def _live(self) -> tuple[int, str, datetime]:
        self._gate.check_subject(self._task)

        def read(records: TaskRecords) -> tuple[int, str, datetime]:
            control = records.controls()
            task = records.task(self._task)
            attempt = next(
                (item for item in records.open_attempts(self._task) if item.id == self._attempt),
                None,
            )
            if (
                control.stop_latched
                or control.restore_pending
                or task is None
                or task.status != "RUNNING"
                or task.cancellation_at is not None
                or attempt is None
                or attempt.phase not in ("INTENT", "LAUNCHED")
                or self._clock() >= task.deadline
            ):
                raise IPCError("Invocation grant is unavailable.")
            return control.generation, attempt.fingerprint, task.deadline

        return self._db.read(lambda connection: read(TaskRecords(connection)))

    def issue_grant(self, expires: datetime, target_digest: str) -> LaunchGrant:
        """Issue one non-replayable grant after verifying task, attempt, and stop state."""
        if not fullmatch(r"[0-9a-f]{64}", target_digest):
            raise IPCError("Invalid invocation target digest.")
        with self._gate.lock:
            if self._state != "empty":
                raise IPCError("Invocation attempt already used.")
            generation, fingerprint, deadline = self._live()
            if not self._clock() < expires <= deadline:
                raise IPCError("Invocation grant expiry invalid.")
            self._grant = LaunchGrant(
                channel=self.channel,
                attempt=self._attempt,
                task=self._task,
                fingerprint=fingerprint,
                target_digest=target_digest,
                generation=generation,
                expires=expires,
            )
            self._state = "granted"
            return self._grant

    def begin_claim(self, grant: LaunchGrant) -> None:
        """Transition ``granted -> claiming`` under the core gate without running slow I/O."""
        with self._gate.lock:
            self._check_grant(grant, "granted")
            self._state = "claiming"

    def commit_invoke_boundary(self, grant: LaunchGrant) -> None:
        """Re-verify live gate after target recheck and enter ``invoking`` before release."""
        with self._gate.lock:
            self._check_grant(grant, "claiming")
            self._state = "invoking"

    def consume_fixture_effect(
        self,
        grant: LaunchGrant,
        instance: str,
        supervisor_ok: Callable[[], bool],
        effect: Callable[[], None],
    ) -> bool:
        """Local synthetic Indicator write only. Never perform UIA or IPC under this gate."""
        from time import monotonic_ns

        from ai_assistant.desktop.cooperative import FixturePermit

        with self._gate.lock:
            self._check_grant(grant, "invoking")
            if self._fixture_consumed or not supervisor_ok():
                self._state = "aborted_unknown"
                return False
            self._fixture_consumed = True
            ttl = int((grant.expires - self._clock()).total_seconds() * 1_000_000_000)
            permit = FixturePermit(instance, monotonic_ns() + ttl, grant=grant)
            token = permit.claim()

            def mutate() -> bool:
                self._check_grant(grant, "invoking")
                if not supervisor_ok():
                    return False
                effect()
                return True

            try:
                return permit.consume(token, instance, mutate)
            finally:
                permit.stop()

    def record_untrusted_completion(
        self, grant: LaunchGrant
    ) -> Literal["awaiting_verification", "unknown_outcome"]:
        """Record untrusted return; independent verifier read remains mandatory."""
        with self._gate.lock:
            if grant != self._grant:
                raise IPCError("Invocation grant mismatch.")
            if self._state in ("revoked", "aborted_unknown"):
                self._state = "aborted_unknown"
                return "unknown_outcome"
            if self._state != "invoking":
                raise IPCError("Invocation did not reach invoke boundary.")
            try:
                generation, fingerprint, _ = self._live()
            except IPCError:
                self._state = "aborted_unknown"
                return "unknown_outcome"
            if (
                self._clock() >= grant.expires
                or grant.generation != generation
                or grant.fingerprint != fingerprint
            ):
                self._state = "aborted_unknown"
                return "unknown_outcome"
            self._state = "completed"
            return "awaiting_verification"

    def abort_or_revoke(
        self, *, terminate_job: Callable[[], bool] | None = None
    ) -> StopDisposition:
        """Revoke unclaimed grants immediately or escalate stop-after-invoke via job kill."""
        with self._gate.lock:
            if self._state in ("empty", "granted", "claiming", "revoked"):
                self._state = "revoked"
                return "not_started"
            self._state = "aborted_unknown"

        if terminate_job is not None:
            try:
                cleaned = terminate_job()
            except Exception:
                cleaned = False
            if not cleaned:
                with self._gate.lock:
                    self._gate.failed = True
                    self._gate.signal()
                raise CleanupFailed("Unconfirmed process cleanup after emergency stop.")
        return "unknown_outcome"

    def _check_grant(self, grant: LaunchGrant, expected: InvocationState) -> None:
        if self._state != expected or grant != self._grant or self._clock() >= grant.expires:
            raise IPCError("Invocation grant rejected.")
        generation, fingerprint, _ = self._live()
        if grant.generation != generation or grant.fingerprint != fingerprint:
            raise IPCError("Invocation grant changed.")

    def execute_bounded[T](
        self,
        grant: LaunchGrant,
        *,
        recheck_target: Callable[[], None],
        invoke: Callable[[], T],
        on_before_invoke: Callable[[], None] | None = None,
    ) -> tuple[T, Literal["awaiting_verification", "unknown_outcome"]]:
        """Execute claim, out-of-lock target check, boundary commit, invoke, and status record."""
        self.begin_claim(grant)
        try:
            recheck_target()
        except BaseException:
            self.abort_or_revoke()
            raise
        self.commit_invoke_boundary(grant)
        if on_before_invoke is not None:
            on_before_invoke()
            with self._gate.lock:
                if self._state == "aborted_unknown":
                    raise IPCError("Invocation aborted at launch boundary.")
        result = invoke()
        disposition = self.record_untrusted_completion(grant)
        return result, disposition
