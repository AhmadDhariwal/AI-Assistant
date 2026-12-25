"""Serialize dispatch and cancellation without holding the gate during work."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from threading import Lock, RLock
from uuid import UUID

from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.storage.database import Database, DatabaseError


class InferenceBusy(RuntimeError):
    """Another model invocation owns the application-wide inference slot."""


@dataclass(slots=True)
class Active:
    task: asyncio.Task[object]
    loop: asyncio.AbstractEventLoop
    stopping: bool = False


class ExecutionGate:
    def __init__(self) -> None:
        self.lock = RLock()
        # Separate from the gate: every storage commit wakes the worker, and a committed
        # write must not wait for (or invert the order of) the execution lock.
        self._wake_lock = Lock()
        self.local_slot = Lock()
        self._active: dict[UUID, list[Active]] = {}
        self._wake_targets: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self.failed = False
        self.closing = False

    def register_wake(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None:
        with self._wake_lock:
            self._wake_targets.add((loop, event))

    def unregister_wake(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None:
        with self._wake_lock:
            self._wake_targets.discard((loop, event))

    def wake(self) -> None:
        with self._wake_lock:
            targets = tuple(self._wake_targets)
        for loop, event in targets:
            if not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:
                    pass

    @contextmanager
    def inference(self, subject: UUID) -> Iterator[None]:
        """One authoritative, non-queued slot for cloud and isolated local inference.

        local_slot is retained for the existing synchronous local worker adapters;
        they acquire the very same lock. No paid reservation may precede this lease.
        """
        with self.lock:
            self.check_subject(subject)
            if not self.local_slot.acquire(blocking=False):
                raise InferenceBusy("Inference is busy.")
        try:
            yield
        finally:
            self.local_slot.release()

    def check(self) -> None:
        if self.failed or self.closing:
            raise StopActive("Execution is unavailable.")

    @contextmanager
    def track(self, subject: UUID) -> Iterator[None]:
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Execution requires an asyncio task.")
        with self.lock:
            self.check_subject(subject)
            active = None
            entries = self._active.setdefault(subject, [])
            if not any(entry.task is task for entry in entries):
                active = Active(task, asyncio.get_running_loop())
                entries.append(active)
        try:
            yield
        finally:
            should_wake = False
            if active is not None:
                with self.lock:
                    entries = self._active[subject]
                    entries.remove(active)
                    if not entries:
                        del self._active[subject]
                        should_wake = True
            if should_wake:
                self.wake()

    def count(self, subject: UUID | None = None) -> int:
        with self.lock:
            if subject is not None:
                return len(self._active.get(subject, ()))
            return sum(map(len, self._active.values()))

    @asynccontextmanager
    async def bounded(self, subject: UUID, seconds: float) -> AsyncIterator[None]:
        with self.track(subject):
            async with asyncio.timeout(seconds):
                yield

    def signal(self, subject: UUID | None = None) -> None:
        with self.lock:
            subjects = tuple(self._active) if subject is None else (subject,)
            signalled: set[asyncio.Task[object]] = set()
            for key in subjects:
                for active in self._active.get(key, ()):
                    if not active.stopping:
                        active.stopping = True
                        if active.task not in signalled:
                            active.loop.call_soon_threadsafe(active.task.cancel)
                            signalled.add(active.task)
        self.wake()

    def is_stopping(self, subject: UUID) -> bool:
        with self.lock:
            return any(active.stopping for active in self._active.get(subject, ()))

    def check_subject(self, subject: UUID) -> None:
        self.check()
        with self.lock:
            if any(active.stopping for active in self._active.get(subject, ())):
                raise StopActive("Execution was cancelled.")

    def write[T](self, database: Database, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Caller holds the gate. A failed durable decision closes admission in memory."""
        try:
            return database.write(operation)
        except (sqlite3.Error, DatabaseError, OSError):
            self.failed = True
            self.signal()
            raise
