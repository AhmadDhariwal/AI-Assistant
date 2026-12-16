"""One armed invocation per disposable fixture. Stop and the local effect serialize."""

from collections.abc import Callable
from multiprocessing import get_context
from secrets import token_bytes
from time import monotonic_ns


class FixturePermit:
    def __init__(self, instance: str, expires_ns: int):
        context = get_context("spawn")
        self._lock = context.Lock()
        self._instance = instance
        self._expires = expires_ns
        self._token = token_bytes(32)
        # Only shared through spawn inheritance. No discoverable token or named endpoint.
        self._claimed = context.Event()
        self._closed = context.Event()

    def stop(self) -> None:
        if not self._lock.acquire(timeout=0.5):
            raise TimeoutError("Fixture stop unconfirmed")
        try:
            self._closed.set()
        finally:
            self._lock.release()

    def claim(self) -> bytes:
        with self._lock:
            if self._closed.is_set() or self._claimed.is_set() or monotonic_ns() >= self._expires:
                raise PermissionError
            self._claimed.set()
            return self._token

    def consume(self, token: bytes, instance: str, set_on: Callable[[], bool]) -> bool:
        # Only the fixture's synchronous local state write belongs under this lock.
        with self._lock:
            if self._closed.is_set() or not self._claimed.is_set():
                return False
            self._closed.set()
            if (
                instance != self._instance
                or token != self._token
                or monotonic_ns() >= self._expires
            ):
                return False
            return set_on()
