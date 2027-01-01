"""The core's end of the gateway pipe. The only place that creates a remote principal."""

import asyncio
from base64 import b64encode
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Semaphore
from typing import Any, cast

from ai_assistant.api.auth import Principal
from ai_assistant.remote.authority import Admitted, Authority
from ai_assistant.remote.channel import Channel
from ai_assistant.remote.clock import awake
from ai_assistant.remote.constants import BEAT_SECONDS, MAX_CONNECTIONS, STOP_CONNECTIONS
from ai_assistant.remote.identity import Call
from ai_assistant.remote.limits import Window
from ai_assistant.remote.permissions import EMERGENCY_STOP, STATUS, Refused
from ai_assistant.remote.winpipe import Pipe, PipeError
from ai_assistant.remote.wire import (
    FROM_GATEWAY,
    MAX_REPLY,
    PIECE,
    VERSION,
    WINDOW,
    Message,
    WireError,
)


@dataclass(frozen=True, slots=True)
class CookieReply:
    """A reply that also sets the phone's session cookie, or clears it when empty."""

    content: bytes = field(repr=False)
    cookie: str = field(repr=False)


type Reply = bytes | CookieReply | AsyncIterator[bytes]
type Handler = Callable[[Principal, Admitted], Awaitable[Reply]]

RUN_SECONDS = 30.0
SLOW_SECONDS = 10.0
RECHECK_SECONDS = 0.5
FRAMES_PER_10_SECONDS = 4000  # A taken-over gateway must not keep the core busy.


async def _status(_: Principal, __: Admitted) -> Reply:
    """Anyone who reaches the gateway can read this, so it says only that the laptop answers."""
    return b'{"connected":true}'


HANDLERS: Mapping[str, Handler] = {STATUS.name: _status}


def connect(
    pipe: Pipe, service_pid: Callable[[], int | None], *, client_sid: str, timeout: float
) -> tuple[Callable[["CoreLink"], Channel], Message]:
    """Wait for the gateway and prove its identity before its first message is parsed."""
    pipe.connect(timeout)
    expected = service_pid()

    def same_process() -> bool:
        return expected is not None and pipe.client_pid() == expected == service_pid()

    def verify() -> None:
        if not same_process() or pipe.client_sid() != client_sid or not same_process():
            raise PipeError("WRONG_PIPE_CLIENT")

    owner: list[CoreLink] = []

    def closed(reason: str) -> None:
        for link in owner:
            link.lost(reason)

    channel = Channel(
        pipe,
        side="core",
        incoming=FROM_GATEWAY,
        on_message=lambda message: owner[0].received(message),
        on_closed=closed,
    )
    hello = channel.receive(timeout, verify)
    if hello["t"] != "hello":
        raise WireError("INVALID_MESSAGE")

    def attach(link: CoreLink) -> Channel:
        owner.append(link)
        return channel

    return attach, hello


class _Exchange:
    def __init__(self, admission: ThreadPoolExecutor) -> None:
        self.admission = admission
        self.credit = WINDOW
        self.passed = asyncio.Event()
        self.task: asyncio.Task[None] | None = None


class CoreLink:
    """Runs on the core's event loop. Emergency Stop has its own slots and its own threads."""

    def __init__(
        self,
        attach: Callable[["CoreLink"], Channel],
        authority: Authority,
        left: Callable[[], float],
        on_lost: Callable[[str], None],
        *,
        handlers: Mapping[str, Handler] = HANDLERS,
    ) -> None:
        self._authority, self._left, self._on_lost = authority, left, on_lost
        self._handlers = handlers
        self._loop = asyncio.get_running_loop()
        self._open: dict[int, _Exchange] = {}
        self._work: set[asyncio.Future[Any]] = set()
        self._last = 0
        self._stops = 0
        self._refusing = False
        self._waiting = Semaphore(64)
        self._flood = Window(FRAMES_PER_10_SECONDS, awake, seconds=10)
        self._general = ThreadPoolExecutor(4, "remote-admit")
        self._stop = ThreadPoolExecutor(2, "remote-stop")
        self._beats: asyncio.Task[None] | None = None
        self._channel = attach(self)

    def start(self) -> None:
        self._channel.send({"t": "welcome", "v": VERSION, "left": int(self._left())}, urgent=True)
        self._channel.start()
        # Sent from the event loop on purpose: if the core hangs, the heartbeats stop.
        self._beats = self._loop.create_task(self._beat())

    @property
    def closed(self) -> bool:
        return self._channel.closed

    def silent_for(self) -> float:
        return self._channel.silent_for()

    async def _beat(self) -> None:
        while not self._channel.closed:
            self._send({"t": "beat", "left": int(self._left())}, urgent=True)
            await asyncio.sleep(BEAT_SECONDS)

    def _send(self, message: Message, *, urgent: bool = False) -> None:
        try:
            self._channel.send(message, urgent=urgent)
        except WireError:
            pass  # The channel reports its own closing.

    # Reader thread.

    def received(self, message: Message) -> None:
        if not self._flood.take():
            raise WireError("TOO_MANY_FRAMES")
        self._waiting.acquire()
        try:
            self._loop.call_soon_threadsafe(self._handle, message)
        except RuntimeError:
            self._waiting.release()
            raise WireError("PIPE_CLOSED") from None

    def lost(self, reason: str) -> None:
        self._waiting.release()  # Let a waiting reader thread finish.
        try:
            self._loop.call_soon_threadsafe(self._lost, reason)
        except RuntimeError:
            pass  # The core is already shutting down.

    # Event loop.

    def _lost(self, reason: str) -> None:
        self._end_all()
        self._on_lost(reason)

    def _handle(self, message: Message) -> None:
        self._waiting.release()
        if self._channel.closed:
            return
        kind = message["t"]
        if kind == "req":
            self._request(message)
        elif kind in ("cancel", "credit"):
            exchange = self._open.get(cast(int, message["id"]))
            if exchange is None or exchange.task is None:
                return  # Already finished; the two directions can cross.
            if kind == "cancel":
                exchange.task.cancel()
            elif exchange.credit < WINDOW:
                exchange.credit += 1
                exchange.passed.set()
        elif kind != "beat":
            self._channel.close("INVALID_MESSAGE")

    def _request(self, message: Message) -> None:
        identifier = cast(int, message["id"])
        if identifier <= self._last:
            self._channel.close("REPEATED_REQUEST")
            return
        self._last = identifier
        stop = message["op"] == EMERGENCY_STOP
        if self._refusing or self._left() <= 0:
            self._fail(identifier, Refused(503, "REMOTE_OFF"))
            return
        if (
            (self._stops >= STOP_CONNECTIONS)
            if stop
            else (len(self._open) - self._stops >= MAX_CONNECTIONS)
        ):
            self._fail(identifier, Refused(503, "BUSY"))
            return
        exchange = _Exchange(self._stop if stop else self._general)
        self._open[identifier] = exchange
        self._stops += stop
        exchange.task = self._loop.create_task(self._serve(identifier, message, exchange))

        def finished(_: asyncio.Task[None]) -> None:
            self._open.pop(identifier, None)
            self._stops -= stop

        exchange.task.add_done_callback(finished)

    def _fail(self, identifier: int, reason: Refused) -> None:
        self._send(
            {"t": "fail", "id": identifier, "status": reason.status, "code": reason.code},
            urgent=True,
        )

    async def _serve(self, identifier: int, message: Message, exchange: _Exchange) -> None:
        try:
            call = Call(
                cast(str, message["op"]),
                cast(dict[str, object], message["params"]),
                cast(dict[str, object] | None, message["body"]),
                cast(dict[str, str], message["creds"]),
                cast(str | None, message["key"]),
            )
            admitted = await self._loop.run_in_executor(
                exchange.admission, self._authority.admit, call
            )
            handler = self._handlers.get(admitted.operation.name)
            if handler is None:
                raise Refused(503, "NOT_AVAILABLE")
            principal = Principal("remote", 0 if admitted.device is None else admitted.device.id)
            work = asyncio.ensure_future(handler(principal, admitted))
            self._work.add(work)
            work.add_done_callback(self._finished_work)
            # A write that was accepted completes even if the phone disconnects.
            waiting = work if admitted.operation.read else asyncio.shield(work)
            try:
                async with asyncio.timeout(RUN_SECONDS):
                    reply = await waiting
            except BaseException:
                # The answer can be ready in the same moment as the cancel, and nobody takes it.
                work.add_done_callback(self._close_unused)
                raise
            if isinstance(reply, bytes):
                await self._reply(identifier, admitted, exchange, reply)
            elif isinstance(reply, CookieReply):
                await self._reply(identifier, admitted, exchange, reply.content, reply.cookie)
            else:
                await self._stream(identifier, admitted, exchange, reply)
        except Refused as reason:
            self._fail(identifier, reason)
        except TimeoutError:
            self._fail(identifier, Refused(504, "TIMEOUT"))
        except asyncio.CancelledError:
            self._fail(identifier, Refused(503, "CANCELLED"))
        except Exception:
            self._fail(identifier, Refused(500, "INTERNAL_ERROR"))

    def _finished_work(self, work: asyncio.Future[Any]) -> None:
        self._work.discard(work)
        if not work.cancelled():
            work.exception()  # Mark as seen; _serve already sent a fixed code.

    def _close_unused(self, work: asyncio.Future[Any]) -> None:
        if not work.cancelled() and work.exception() is None:
            self._closing(work.result(), None)

    def _closing(
        self, source: object, waiting: asyncio.Future[bytes] | None
    ) -> asyncio.Future[None]:
        """Close a stream in a task of its own, so that a second cancel cannot stop it half-way."""

        async def close() -> None:
            if waiting is not None:
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)
            end = getattr(source, "aclose", None)
            if end is not None:
                await end()

        task = asyncio.ensure_future(close())
        self._work.add(task)
        task.add_done_callback(self._finished_work)
        return task

    async def _still(self, admitted: Admitted, exchange: _Exchange) -> None:
        if not await self._loop.run_in_executor(
            exchange.admission, self._authority.still, admitted
        ):
            raise Refused(401, "SESSION_ENDED")

    async def _reply(
        self,
        identifier: int,
        admitted: Admitted,
        exchange: _Exchange,
        content: bytes,
        cookie: str | None = None,
    ) -> None:
        if len(content) > MAX_REPLY:
            raise Refused(502, "REPLY_TOO_LARGE")
        urgent = admitted.operation.name == EMERGENCY_STOP
        # A completed stop is always confirmed to the phone, and a sign-out has just ended itself.
        if not urgent and cookie is None:
            await self._still(admitted, exchange)
        self._send(
            {"t": "head", "id": identifier, "stream": False, "cookie": cookie}, urgent=urgent
        )
        for index in range(0, max(1, -(-len(content) // PIECE))):
            part = content[index * PIECE : (index + 1) * PIECE]
            await self._piece(identifier, admitted, exchange, index, part, urgent)
        self._send({"t": "end", "id": identifier}, urgent=urgent)

    async def _piece(
        self,
        identifier: int,
        admitted: Admitted,
        exchange: _Exchange,
        index: int,
        part: bytes,
        urgent: bool = False,
    ) -> None:
        """Send one piece when the phone has room. A slow phone is still signed out on time."""
        for _ in range(int(SLOW_SECONDS / RECHECK_SECONDS)):
            if exchange.credit:
                break
            exchange.passed.clear()
            try:
                async with asyncio.timeout(RECHECK_SECONDS):
                    await exchange.passed.wait()
            except TimeoutError:
                await self._still(admitted, exchange)
        if not exchange.credit:
            raise Refused(503, "SLOW_READER")
        exchange.credit -= 1
        self._send(
            {"t": "data", "id": identifier, "i": index, "b": b64encode(part).decode("ascii")},
            urgent=urgent,
        )

    async def _stream(
        self,
        identifier: int,
        admitted: Admitted,
        exchange: _Exchange,
        source: AsyncIterator[bytes],
    ) -> None:
        waiting: asyncio.Future[bytes] | None = None
        opened = False
        try:
            self._authority.open_stream(admitted)
            opened = True
            await self._still(admitted, exchange)
            self._send({"t": "head", "id": identifier, "stream": True, "cookie": None})
            index = 0
            while True:
                if waiting is None:
                    waiting = asyncio.ensure_future(anext(source))
                await asyncio.wait({waiting}, timeout=RECHECK_SECONDS)
                await self._still(admitted, exchange)
                if not waiting.done():
                    continue
                try:
                    event = waiting.result()
                except StopAsyncIteration:
                    break
                finally:
                    waiting = None
                for start in range(0, len(event), PIECE):
                    part = event[start : start + PIECE]
                    await self._piece(identifier, admitted, exchange, index, part)
                    index += 1
            self._send({"t": "end", "id": identifier})
        finally:
            if opened:
                self._authority.close_stream(admitted)
            await asyncio.shield(self._closing(source, waiting))

    def refuse(self) -> None:
        """Refuse new requests and end open ones. The gateway keeps its port."""
        self._refusing = True
        self._send({"t": "refuse"}, urgent=True)
        self._end_all()

    def _end_all(self) -> None:
        for exchange in list(self._open.values()):
            if exchange.task is not None:
                exchange.task.cancel()

    async def close(self) -> None:
        self._refusing = True
        self._end_all()
        self._channel.close("TURNED_OFF")
        if self._beats is not None:
            self._beats.cancel()
            await asyncio.gather(self._beats, return_exceptions=True)
        self._general.shutdown(wait=False, cancel_futures=True)
        self._stop.shutdown(wait=False, cancel_futures=True)
