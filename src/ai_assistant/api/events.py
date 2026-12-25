"""Bounded, resumable per-turn SSE projections."""

import asyncio
import json
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from time import monotonic
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from starlette.types import Send

from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError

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
    terminal: bool = False
    projection: tuple[str, UUID, tuple[UUID, ...]] | None = None


type Projection = Callable[[], tuple[str, UUID, list[UUID]] | None]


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
        deadline = monotonic() + 120
        heartbeat = monotonic() + 10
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
