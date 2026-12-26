"""The gateway's end of the pipe. It decides nothing; it stops when the core stops."""

from collections.abc import Callable, Iterator
from queue import Empty, SimpleQueue
from threading import Event, Lock
from typing import cast

from ai_assistant.remote.channel import Channel
from ai_assistant.remote.clock import Period, awake
from ai_assistant.remote.constants import BEAT_SECONDS, STALE_SECONDS
from ai_assistant.remote.permissions import Refused
from ai_assistant.remote.winpipe import Pipe
from ai_assistant.remote.wire import (
    FROM_CORE,
    MAX_REPLY,
    VERSION,
    Message,
    WireError,
    piece,
)

REPLY_SECONDS = 45.0


class Exchange:
    """One open request. Iterate ``pieces`` once."""

    def __init__(self, client: "CoreClient", identifier: int) -> None:
        self._client, self.id = client, identifier
        self.inbox: SimpleQueue[Message] = SimpleQueue()
        self.stream = False
        self.cookie: str | None = None
        self._done = False

    def _next(self, deadline: float | None) -> Message | None:
        """The next message, or None after a quiet moment."""
        try:
            message = self.inbox.get(timeout=BEAT_SECONDS)
        except Empty:
            if not self._client.ready():
                raise Refused(503, "REMOTE_OFF") from None
            if deadline is not None and awake() > deadline:
                raise Refused(504, "TIMEOUT") from None
            return None
        if message["t"] == "fail":
            self._done = True
            raise Refused(cast(int, message["status"]), cast(str, message["code"]))
        return message

    def head(self) -> bool:
        """Wait for the core's decision. Returns whether the reply is a stream."""
        deadline = awake() + REPLY_SECONDS
        while (message := self._next(deadline)) is None:
            pass
        if message["t"] != "head":
            raise Refused(502, "INVALID_REPLY")
        self.stream = bool(message["stream"])
        self.cookie = cast(str | None, message["cookie"])
        return self.stream

    def pieces(self) -> Iterator[bytes | None]:
        """Pieces in order, or None after a quiet moment on a stream.

        The core may send more only after the caller has finished with a piece.
        """
        index = total = 0
        deadline = None if self.stream else awake() + REPLY_SECONDS
        while True:
            message = self._next(deadline)
            if message is None:
                if self.stream:
                    yield None
                continue
            if message["t"] == "end":
                self._done = True
                return
            if message["t"] != "data" or message["i"] != index:
                raise Refused(502, "INVALID_REPLY")
            content = piece(message["b"])
            index, total = index + 1, total + len(content)
            if not self.stream and total > MAX_REPLY:
                raise Refused(502, "REPLY_TOO_LARGE")
            yield content
            self._client.credit(self.id)

    def close(self) -> None:
        self._client.finish(self.id, cancel=not self._done)


class CoreClient:
    def __init__(self, on_lost: Callable[[], None]) -> None:
        self._on_lost = on_lost
        self._lock = Lock()
        self._open: dict[int, Exchange] = {}
        self._last = 0
        self._period: Period | None = None
        self._refused = False
        self._channel: Channel | None = None
        self._stop = Event()

    def connect(self, name: str, *, owner_sid: str, port: int, probes: tuple[str, str]) -> None:
        pipe = Pipe.client(name, owner_sid=owner_sid)
        channel = Channel(
            pipe,
            side="gateway",
            incoming=FROM_CORE,
            on_message=self._received,
            on_closed=lambda _: self._closed(),
        )
        self._channel = channel
        channel.start()
        channel.send(
            {"t": "hello", "v": VERSION, "port": port, "v4": probes[0], "v6": probes[1]},
            urgent=True,
        )

    def ready(self) -> bool:
        """False when off, expired, disconnected or when the core has stopped answering."""
        channel, period = self._channel, self._period
        return (
            channel is not None
            and period is not None
            and not channel.closed
            and not self._refused
            and period.left() > 0
            and channel.silent_for() <= STALE_SECONDS
        )

    def beat(self) -> None:
        """Runs until the pipe closes. Called on its own thread."""
        while self._channel is not None and not self._stop.wait(BEAT_SECONDS):
            try:
                self._channel.send({"t": "beat"}, urgent=True)
            except WireError:
                return

    def request(
        self,
        operation: str,
        params: dict[str, object],
        body: dict[str, object] | None,
        credentials: dict[str, str],
        key: str | None,
        *,
        urgent: bool = False,
    ) -> Exchange:
        if not self.ready() or self._channel is None:
            raise Refused(503, "REMOTE_OFF")
        # One lock for numbering and queueing keeps the IDs rising on the pipe. Requests use the
        # same queue as Emergency Stop, so the numbers never cross.
        with self._lock:
            self._last += 1
            exchange = self._open[self._last] = Exchange(self, self._last)
            try:
                self._channel.send(
                    {
                        "t": "req",
                        "id": exchange.id,
                        "op": operation,
                        "params": params,
                        "body": body,
                        "creds": credentials,
                        "key": key,
                    },
                    urgent=True,
                )
            except WireError as error:
                self._open.pop(exchange.id, None)
                if str(error) == "FRAME_TOO_LARGE":
                    raise Refused(413, "BODY_TOO_LARGE") from None
                raise Refused(503, "REMOTE_OFF") from None
        return exchange

    def credit(self, identifier: int) -> None:
        self._quiet({"t": "credit", "id": identifier})

    def finish(self, identifier: int, *, cancel: bool) -> None:
        with self._lock:
            self._open.pop(identifier, None)
        if cancel:
            self._quiet({"t": "cancel", "id": identifier})

    def _quiet(self, message: Message) -> None:
        try:
            if self._channel is not None:
                self._channel.send(message, urgent=True)
        except WireError:
            pass

    def close(self) -> None:
        self._stop.set()
        if self._channel is not None:
            self._channel.close("STOPPED")

    # Reader thread.

    def _received(self, message: Message) -> None:
        kind = message["t"]
        if kind == "welcome":
            if self._period is not None:
                raise WireError("INVALID_MESSAGE")
            self._period = Period(cast(int, message["left"]))
        elif kind == "beat":
            if self._period is None:
                raise WireError("INVALID_MESSAGE")
            self._period.shorten(cast(int, message["left"]) + 1)
        elif kind == "refuse":
            self._refused = True
        else:
            with self._lock:
                exchange = self._open.get(cast(int, message["id"]))
            if exchange is not None:
                exchange.inbox.put(message)

    def _closed(self) -> None:
        self._stop.set()
        self._on_lost()
