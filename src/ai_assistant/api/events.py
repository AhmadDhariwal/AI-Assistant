"""Bounded, resumable per-turn SSE projections."""

import asyncio
import json
from collections import OrderedDict, deque
from dataclasses import dataclass
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import StreamingResponse
from starlette.types import Send

from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError

EventType = Literal["text_delta", "progress", "approval_required", "done", "error"]


class EventData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=4096)
    status: (
        Literal[
            "accepted",
            "started",
            "planning_complete",
            "waiting_approval",
            "waiting_input",
            "waiting_agent",
            "verified",
            "failed",
            "completed",
            "stop_requested",
            "interrupted",
            "unavailable",
        ]
        | None
    ) = None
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
    terminal: bool = False


def resync() -> PublicError:
    return PublicError(409, "STREAM_RESYNC_REQUIRED", "Reload durable conversation history.")


class EventHub:
    """Methods are used while holding gate on the ASGI event loop."""

    def __init__(self, retained: int = 64, *, max_topics: int = 256) -> None:
        self.gate = asyncio.Lock()
        self._retained = retained
        self._max_topics = max_topics
        self._turns: OrderedDict[UUID, _TurnEvents] = OrderedDict()
        self._active = 0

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
        self._topic(turn).stopped = True
        self.publish(turn, "progress", EventData(status="stop_requested"))
        if terminal:
            self.publish(turn, "done", EventData(status="interrupted"))

    def stop_all(self) -> None:
        for turn in tuple(self._turns):
            if not self._turns[turn].terminal:
                self.stop(turn, terminal=False)

    def subscribe(self, turn: UUID, cursor: int | None) -> tuple[_TurnEvents, int]:
        topic = self._turns.get(turn)
        if topic is None and cursor is not None:
            raise resync()
        topic = self._topic(turn)
        floor = topic.entries[0].number - 1 if topic.entries else topic.last
        position = floor if cursor is None else cursor
        if not floor <= position <= topic.last:
            raise resync()
        if self._active >= 8 or topic.subscribers >= 2:
            raise PublicError(
                429, "STREAM_LIMIT", "Too many active streams.", headers={"Retry-After": "2"}
            )
        topic.subscribers += 1
        self._active += 1
        return topic, position

    def stream(
        self, topic: _TurnEvents, cursor: int, auth: OwnerAuth, principal: Principal
    ) -> StreamingResponse:
        return _EventResponse(self, topic, cursor, auth, principal)


class _EventResponse(StreamingResponse):
    def __init__(
        self,
        hub: EventHub,
        topic: _TurnEvents,
        cursor: int,
        auth: OwnerAuth,
        principal: Principal,
    ) -> None:
        super().__init__(
            iter(()), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
        )
        self.hub, self.topic, self.cursor = hub, topic, cursor
        self.auth, self.principal = auth, principal

    async def stream_response(self, send: Send) -> None:
        try:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            await self._stream_events(send)
        finally:
            # No await between decrementing the counters, including on disconnect.
            self.topic.subscribers -= 1
            self.hub._active -= 1

    async def _stream_events(self, send: Send) -> None:
        deadline = monotonic() + 120
        heartbeat = monotonic() + 10
        remaining = 256 * 1024
        try:
            while monotonic() < deadline and remaining > 0:
                async with self.hub.gate:
                    if not self.auth.active(self.principal):
                        break
                    topic = self.topic
                    if topic.entries and self.cursor < topic.entries[0].number - 1:
                        await self._chunk(send, b'event: error\ndata: {"status":"unavailable"}\n\n')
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
                        heartbeat = monotonic() + 10
                # Give stop and session rotation a chance between individual sends.
                await asyncio.sleep(0.1 if entry is None else 0)
        except TimeoutError:
            return
        await self._chunk(send, b"", more=False)

    @staticmethod
    async def _chunk(send: Send, body: bytes, *, more: bool = True) -> None:
        async with asyncio.timeout(1):
            await send({"type": "http.response.body", "body": body, "more_body": more})


def _allowed_after_stop(kind: EventType, data: EventData) -> bool:
    return kind in {"done", "error"} or (kind == "progress" and data.status == "stop_requested")
