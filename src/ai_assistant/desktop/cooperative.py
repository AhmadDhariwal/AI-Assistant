"""One armed invocation per disposable fixture. Stop and the local effect serialize."""

from collections.abc import Callable
from hashlib import sha256
from hmac import compare_digest
from json import dumps
from multiprocessing import get_context, parent_process
from os import getpid
from secrets import token_bytes
from time import monotonic_ns
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ai_assistant.desktop.interlock import LaunchGrant


class FixturePermit:
    def __init__(self, instance: str, expires_ns: int, *, grant: "LaunchGrant | None" = None):
        context = get_context("spawn")
        self._lock = context.Lock()
        self._instance = instance
        self._issuer = getpid()
        self._expires = expires_ns
        self._grant = grant
        self._token = token_bytes(32)
        self._expected = self._authenticator(self._token)
        # Only shared through spawn inheritance. No discoverable token or named endpoint.
        self._claimed = context.Event()
        self._closed = context.Event()

    def _authenticator(self, token: bytes) -> bytes:
        grant = self._grant
        scope = [str(self._issuer), self._instance, str(self._expires), "fixture.set_indicator_on"]
        if grant is not None:
            scope.extend(
                [
                    str(grant.task),
                    str(grant.attempt),
                    str(grant.channel),
                    grant.fingerprint,
                    grant.target_digest,
                    grant.expires.isoformat(),
                    str(grant.generation),
                ]
            )
        return sha256(token + dumps(scope, separators=(",", ":")).encode()).digest()

    def stop(self) -> None:
        if not self._lock.acquire(timeout=0.5):
            raise TimeoutError("Fixture stop unconfirmed")
        try:
            self._closed.set()
        finally:
            self._lock.release()

    def claim(self) -> bytes:
        with self._lock:
            if getpid() != self._issuer:
                raise PermissionError
            if self._closed.is_set() or self._claimed.is_set() or monotonic_ns() >= self._expires:
                raise PermissionError
            self._claimed.set()
            token, self._token = self._token, b""
            return token

    def consume(self, token: bytes, instance: str, set_on: Callable[[], bool]) -> bool:
        # Only the fixture's synchronous local state write belongs under this lock.
        with self._lock:
            if self._closed.is_set() or not self._claimed.is_set():
                return False
            self._closed.set()
            parent = parent_process()
            if (
                instance != self._instance
                or len(token) != 32
                or not compare_digest(self._expected, self._authenticator(token))
                or (
                    getpid() != self._issuer
                    and (parent is None or parent.pid != self._issuer or not parent.is_alive())
                )
                or monotonic_ns() >= self._expires
            ):
                return False
            return set_on()
