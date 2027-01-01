"""Bounded, resumable per-turn SSE projections."""

import asyncio
import json
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, replace
from re import fullmatch
from threading import Lock
from time import monotonic
from typing import Literal, cast
from uuid import UUID
from weakref import WeakSet

from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from starlette.types import Send

from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError

# Shared by chat turns and coding runs.
STREAM_SECONDS = 120
HEARTBEAT_SECONDS = 10
POLL_SECONDS = 0.1
MAX_STREAMS = 8
MAX_TOPIC_STREAMS = 2
_GAP = b'event: error\ndata: {"status":"unavailable"}\n\n'

EventType = Literal["text_delta", "progress", "approval_required", "done", "error"]


EventStatus = Literal[
    "accepted",
    "started",
    "planning_complete",
    "waiting_approval",
    "waiting_input",
    "waiting_agent",
    "verified",
    "verifying",
    "cancelling",
    "cancelled",
    "uncertain",
    "failed",
    "completed",
    "stop_requested",
    "interrupted",
    "unavailable",
    "budget_exhausted",
    "egress_denied",
    "provider_auth_failed",
    "provider_error",
    "billing_uncertain",
    "timeout",
    "response_redacted",
    "incomplete_response",
    "local_unavailable",
    "local_busy",
    "inference_busy",
    "local_quarantined",
    "local_error",
    "direct_context_limit",
    "direct_missing",
    "direct_unqualified",
    "direct_recovery_failed",
    "direct_revoked",
    "direct_busy",
    "direct_timeout",
    "direct_quarantined",
    "direct_failed",
]


class EventData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=4096)
    status: EventStatus | None = None
    task_id: UUID | None = None
    approval_id: UUID | None = None


@dataclass(frozen=True)
class Entry:
    number: int
    kind: EventType
    data: EventData

    def encode(self) -> bytes:
        payload = json.dumps(
            self.data.model_dump(mode="json", exclude_none=True), ensure_ascii=True
        )
        return f"id: {self.number}\nevent: {self.kind}\ndata: {payload}\n\n".encode("ascii")


@dataclass
class _TurnEvents:
    entries: deque[Entry]
    last: int = 0
    stopped: bool = False
    subscribers: int = 0
    remote: int = 0  # Those of the subscribers that are on the phone.
    terminal: bool = False
    projection: tuple[str, UUID, tuple[UUID, ...]] | None = None


type Projection = Callable[[], tuple[str, UUID, list[UUID]] | None]


def resync(message: str = "Reload durable conversation history.") -> PublicError:
    return PublicError(409, "STREAM_RESYNC_REQUIRED", message)


def _too_many() -> PublicError:
    return PublicError(
        429, "STREAM_LIMIT", "Too many active streams.", headers={"Retry-After": "2"}
    )


class EventHub:
    """Methods are used while holding gate on the ASGI event loop."""

    def __init__(self, retained: int = 64, *, max_topics: int = 256) -> None:
        self.gate = asyncio.Lock()
        self._retained = retained
        self._max_topics = max_topics
        self._turns: OrderedDict[UUID, _TurnEvents] = OrderedDict()
        self._active = 0
        self._remote = 0

    def _topic(self, turn: UUID) -> _TurnEvents:
        topic = self._turns.get(turn)
        if topic is None:
            if len(self._turns) >= self._max_topics:
                old = next(
                    (key for key, value in self._turns.items() if not value.subscribers), None
                )
                if old is None:
                    raise PublicError(503, "STREAM_BUSY", "Too many active streams.")
                del self._turns[old]
            topic = _TurnEvents(deque(maxlen=self._retained))
            self._turns[turn] = topic
        self._turns.move_to_end(turn)
        return topic

    def publish(self, turn: UUID, kind: EventType, data: EventData) -> bool:
        topic = self._topic(turn)
        if topic.terminal or (topic.stopped and not _allowed_after_stop(kind, data)):
            return False
        topic.last += 1
        topic.entries.append(Entry(topic.last, kind, data))
        topic.terminal = kind in {"done", "error"}
        return True

    def stop(self, turn: UUID, *, terminal: bool) -> None:
        topic = self._topic(turn)
        if not topic.stopped:
            topic.stopped = True
            self.publish(turn, "progress", EventData(status="stop_requested"))
        if terminal:
            self.publish(turn, "done", EventData(status="interrupted"))

    def stop_all(self) -> None:
        for turn in tuple(self._turns):
            if not self._turns[turn].terminal:
                self.stop(turn, terminal=False)

    def forget(self, turns: Iterable[UUID]) -> None:
        for turn in turns:
            self._turns.pop(turn, None)

    def subscribe(
        self, turn: UUID, cursor: int | None, *, remote: bool = False
    ) -> tuple[_TurnEvents, int]:
        """The phone and the laptop's pages have places of their own."""
        topic = self._turns.get(turn)
        if topic is None and cursor is not None:
            raise resync()
        topic = self._topic(turn)
        floor = topic.entries[0].number - 1 if topic.entries else topic.last
        position = floor if cursor is None else cursor
        if not floor <= position <= topic.last:
            raise resync()
        if remote:
            full = self._remote >= MAX_TOPIC_STREAMS
        else:
            full = (
                self._active - self._remote >= MAX_STREAMS
                or topic.subscribers - topic.remote >= MAX_TOPIC_STREAMS
            )
        if full:
            raise _too_many()
        topic.subscribers += 1
        self._active += 1
        topic.remote += remote
        self._remote += remote
        return topic, position

    def leave_remote(self, topic: _TurnEvents) -> None:
        topic.subscribers -= 1
        self._active -= 1
        topic.remote -= 1
        self._remote -= 1

    def stream(
        self,
        topic: _TurnEvents,
        cursor: int,
        auth: OwnerAuth,
        principal: Principal,
        turn: UUID,
        projection: Projection,
    ) -> StreamingResponse:
        return _EventResponse(self, topic, cursor, auth, principal, turn, projection)

    def project(self, turn: UUID, snapshot: tuple[str, UUID, list[UUID]]) -> None:
        status, identifier, approvals = snapshot
        topic = self._topic(turn)
        identity = (status, identifier, tuple(approvals))
        if identity == topic.projection:
            return
        topic.projection = identity
        if identifier == turn:
            if status == "INTERRUPTED":
                self.stop(turn, terminal=True)
            elif status == "FAILED":
                self.publish(turn, "error", EventData(status="failed"))
            elif status.startswith("FAILED:"):
                detail = status.removeprefix("FAILED:")
                self.publish(
                    turn,
                    "error",
                    EventData.model_validate({"status": detail}),
                )
            elif status == "COMPLETED":
                self.publish(turn, "done", EventData(status="completed"))
            return
        kind, projected = {
            "QUEUED": ("progress", "accepted"),
            "PLANNING": ("progress", "started"),
            "READY": ("progress", "planning_complete"),
            "RUNNING": ("progress", "started"),
            "AWAITING_APPROVAL": ("progress", "waiting_approval"),
            "NEEDS_USER_INPUT": ("progress", "waiting_input"),
            "WAITING_BUDGET": ("progress", "unavailable"),
            "VERIFYING": ("progress", "verifying"),
            "CANCEL_REQUESTED": ("progress", "cancelling"),
            "CANCELLED": ("done", "cancelled"),
            "UNKNOWN_OUTCOME": ("error", "uncertain"),
            "SUCCEEDED": ("done", "verified"),
            "BLOCKED": ("error", "failed"),
            "FAILED": ("error", "failed"),
            "INTERRUPTED": ("done", "interrupted"),
        }[status]
        data = EventData.model_validate({"status": projected, "task_id": identifier})
        self.publish(turn, cast(EventType, kind), data)
        for approval in approvals:
            self.publish(
                turn,
                "approval_required",
                EventData(
                    status="waiting_approval",
                    task_id=identifier,
                    approval_id=approval,
                ),
            )


class _EventResponse(StreamingResponse):
    def __init__(
        self,
        hub: EventHub,
        topic: _TurnEvents,
        cursor: int,
        auth: OwnerAuth,
        principal: Principal,
        turn: UUID,
        projection: Projection,
    ) -> None:
        super().__init__(
            iter(()), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )
        self.hub, self.topic, self.cursor = hub, topic, cursor
        self.auth, self.principal = auth, principal
        self.turn, self.projection = turn, projection

    async def stream_response(self, send: Send) -> None:
        try:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            await self._stream_events(send)
        finally:
            # No await between decrementing the counters, including on disconnect.
            self.topic.subscribers -= 1
            self.hub._active -= 1

    async def _stream_events(self, send: Send) -> None:
        deadline = monotonic() + STREAM_SECONDS
        heartbeat = monotonic() + HEARTBEAT_SECONDS
        remaining = 256 * 1024
        next_projection = 0.0
        try:
            while monotonic() < deadline and remaining > 0:
                if not self.auth.active(self.principal):
                    break
                if not self.topic.terminal and monotonic() >= next_projection:
                    snapshot = await run_in_threadpool(self.projection)
                    next_projection = monotonic() + 0.25
                    if snapshot is not None:
                        async with self.hub.gate:
                            self.hub.project(self.turn, snapshot)
                async with self.hub.gate:
                    if not self.auth.active(self.principal):
                        break
                    topic = self.topic
                    if topic.entries and self.cursor < topic.entries[0].number - 1:
                        await self._chunk(send, _GAP)
                        break
                    entry = next(
                        (item for item in topic.entries if item.number > self.cursor), None
                    )
                    if entry is not None:
                        self.cursor = entry.number
                        if not topic.stopped or _allowed_after_stop(entry.kind, entry.data):
                            chunk = entry.encode()
                            if len(chunk) > remaining or not self.auth.active(self.principal):
                                break
                            await self._chunk(send, chunk)
                            remaining -= len(chunk)
                    elif topic.terminal:
                        break
                    elif monotonic() >= heartbeat:
                        await self._chunk(send, b":\n\n")
                        heartbeat = monotonic() + HEARTBEAT_SECONDS
                # Give stop and session rotation a chance between individual sends.
                await asyncio.sleep(POLL_SECONDS if entry is None else 0)
        except TimeoutError:
            return
        await self._chunk(send, b"", more=False)

    @staticmethod
    async def _chunk(send: Send, body: bytes, *, more: bool = True) -> None:
        async with asyncio.timeout(1):
            await send({"type": "http.response.body", "body": body, "more_body": more})


def _allowed_after_stop(kind: EventType, data: EventData) -> bool:
    return kind in {"done", "error"} or (kind == "progress" and data.status == "stop_requested")


@dataclass(frozen=True)
class _Kept:
    """One consistent view: the last events, the newest number and whether the run ended."""

    entries: tuple[tuple[int, bytes], ...] = ()
    last: int = 0
    ended: bool = False

    @property
    def floor(self) -> int:
        """The lowest position from which nothing is missing."""
        return self.entries[0][0] - 1 if self.entries else self.last


class ProgressLog:
    """Numbered events of one coding run. Any thread adds, and adding never waits for a reader."""

    def __init__(self, retained: int) -> None:
        self._retained = retained
        self._lock = Lock()
        self.kept = _Kept()

    def add(self, kind: str, data: str, *, ended: bool) -> None:
        with self._lock:
            old = self.kept
            number = old.last + 1
            entry = (number, f"id: {number}\nevent: {kind}\ndata: {data}\n\n".encode("ascii"))
            self.kept = _Kept((*old.entries, entry)[-self._retained :], number, ended or old.ended)

    def end(self) -> None:
        """End the readers although the last event could not be saved."""
        with self._lock:
            self.kept = replace(self.kept, ended=True)


class ProgressStream(AsyncIterator[bytes]):
    """One reader of a run. It checks its sign-in before every event and while it waits."""

    def __init__(
        self,
        log: ProgressLog,
        active: Callable[[], bool],
        position: int,
        *,
        remote: bool = False,
    ) -> None:
        self.log = log
        self.remote = remote
        self.open = True
        self._active = active
        self._position = position
        self._deadline = monotonic() + STREAM_SECONDS
        self._heartbeat = monotonic() + HEARTBEAT_SECONDS

    async def __anext__(self) -> bytes:
        # Give a sign-out a chance between two events that are both ready.
        await asyncio.sleep(0)
        while self.open and monotonic() < self._deadline and self._active():
            kept = self.log.kept
            if self._position < kept.floor:
                self.open = False
                return _GAP
            entry = next((item for item in kept.entries if item[0] > self._position), None)
            if entry is not None:
                self._position = entry[0]
                return entry[1]
            if kept.ended:
                break
            if monotonic() >= self._heartbeat:
                self._heartbeat = monotonic() + HEARTBEAT_SECONDS
                return b":\n\n"
            await asyncio.sleep(POLL_SECONDS)
        self.open = False
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self.open = False


class ProgressStreams:
    """Counts the readers of all runs. Call it on the ASGI event loop."""

    def __init__(self) -> None:
        # Weak, so that a stream which was requested but never read also gives its place back.
        self._streams: WeakSet[ProgressStream] = WeakSet()

    def active(self) -> list[ProgressStream]:
        return [stream for stream in self._streams if stream.open]

    def subscribe(
        self,
        log: ProgressLog,
        active: Callable[[], bool],
        after: int | None,
        *,
        remote: bool = False,
    ) -> ProgressStream:
        """The phone has places of its own, so that neither side can take those of the other."""
        kept = log.kept
        position = kept.floor if after is None else after
        if not kept.floor <= position <= kept.last:
            raise resync("Reload the coding task.")
        # Only counts: a list here would live on in the traceback and keep its streams.
        total = sum(stream.remote is remote for stream in self.active())
        same = sum(stream.log is log and stream.remote is remote for stream in self.active())
        if total >= (MAX_TOPIC_STREAMS if remote else MAX_STREAMS) or same >= MAX_TOPIC_STREAMS:
            raise _too_many()
        stream = ProgressStream(log, active, position, remote=remote)
        self._streams.add(stream)
        return stream


class ProgressResponse(StreamingResponse):
    """Drops a client that does not take one chunk within the chat stream's send limit."""

    def __init__(self, source: ProgressStream) -> None:
        super().__init__(
            source,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
        self._source = source

    async def stream_response(self, send: Send) -> None:
        try:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            async for chunk in self._source:
                await _EventResponse._chunk(send, chunk)
            await _EventResponse._chunk(send, b"", more=False)
        except TimeoutError:
            return
        finally:
            await self._source.aclose()


def stream_position(last_event_id: list[str], cursor: int | None) -> int | None:
    """Read the resume position like the chat stream: one header or the query, not both."""
    if not last_event_id:
        return cursor
    if (
        len(last_event_id) != 1
        or cursor is not None
        or not fullmatch(r"[0-9]{1,16}", last_event_id[0])
    ):
        raise resync("Reload the coding task.")
    return int(last_event_id[0])
