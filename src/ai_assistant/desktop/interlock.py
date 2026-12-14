"""Exercise the existing durable dispatch boundary with an in-memory synthetic effect.

The native protocol has no invocation grant. Claim-to-call ordering across processes is
still a capability gate under ADR-0007.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from ai_assistant.desktop.protocol import IPCError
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


_State = Literal["empty", "granted", "claimed", "started", "revoked"]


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
