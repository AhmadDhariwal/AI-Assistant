"""Two threads around one pipe. A blocked write never stops reading, and the reverse."""

from collections import deque
from collections.abc import Callable, Mapping
from threading import Condition, Thread
from typing import Literal

from ai_assistant.remote.clock import awake
from ai_assistant.remote.winpipe import Pipe
from ai_assistant.remote.wire import Check, Message, WireError, dumps, frame, parse

MAX_QUEUED = 256


class Channel:
    def __init__(
        self,
        pipe: Pipe,
        *,
        side: Literal["core", "gateway"],
        incoming: Mapping[str, Mapping[str, Check]],
        on_message: Callable[[Message], None],
        on_closed: Callable[[str], None],
    ) -> None:
        self._pipe, self._incoming = pipe, incoming
        self._on_message, self._on_closed = on_message, on_closed
        self._ready = Condition()
        self._urgent: deque[bytes] = deque()
        self._bulk: deque[bytes] = deque()
        self._closed = False
        self._received = 0
        self._heard = awake()
        self._threads = [
            Thread(target=target, name=f"remote-{side}-{name}", daemon=True)
            for name, target in (("read", self._read), ("write", self._write))
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    @property
    def closed(self) -> bool:
        return self._closed

    def silent_for(self) -> float:
        """Seconds since the last frame, without time asleep."""
        return awake() - self._heard

    def send(self, message: Message, *, urgent: bool = False) -> None:
        content = dumps(message)
        with self._ready:
            if self._closed:
                raise WireError("PIPE_CLOSED")
            if len(self._urgent) + len(self._bulk) < MAX_QUEUED:
                (self._urgent if urgent else self._bulk).append(content)
                self._ready.notify()
                return
        self.close("QUEUE_FULL")
        raise WireError("QUEUE_FULL")

    def close(self, reason: str) -> None:
        with self._ready:
            if self._closed:
                return
            self._closed = True
            self._urgent.clear()
            self._bulk.clear()
            self._ready.notify_all()
        self._pipe.close()
        self._on_closed(reason)

    def receive(
        self, first: float | None = None, verify: Callable[[], None] | None = None
    ) -> Message:
        """Read one frame. ``verify`` runs before anything in it is parsed."""
        content = self._pipe.read_frame(first)
        if verify is not None:
            verify()
        message = parse(content, self._received + 1, self._incoming)
        self._received += 1
        self._heard = awake()
        return message

    def _read(self) -> None:
        try:
            while not self._closed:
                self._on_message(self.receive())
        except WireError as error:
            self.close(str(error))
        except Exception:
            self.close("INTERNAL_ERROR")

    def _write(self) -> None:
        sequence = 0
        try:
            while True:
                with self._ready:
                    self._ready.wait_for(lambda: self._closed or self._urgent or self._bulk)
                    if self._closed:
                        return
                    content = (self._urgent or self._bulk).popleft()
                sequence += 1
                self._pipe.write(frame(content, sequence))
        except WireError as error:
            self.close(str(error))
        except Exception:
            self.close("INTERNAL_ERROR")
