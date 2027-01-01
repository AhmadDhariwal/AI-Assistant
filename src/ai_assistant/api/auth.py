"""Process-local owner pairing and browser bearer verification."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from math import ceil
from pathlib import Path
from re import fullmatch
from secrets import token_urlsafe
from threading import Lock
from time import time
from typing import Literal

from ai_assistant.api.accounts import Vault
from ai_assistant.api.errors import forbidden, rate_limited, unauthorized
from ai_assistant.config import OWNER_TOKEN_MAX_CHARS, Settings


@dataclass(frozen=True)
class Principal:
    # "remote" is created only by ai_assistant.remote.link, never from an HTTP request.
    channel: Literal["native", "browser", "remote"]
    epoch: int = 0
    owner_id: str = "owner"


@dataclass
class _BrowserSession:
    verifier: bytes = field(repr=False)
    absolute: float
    idle: float
    epoch: int


def _digest(secret: str) -> bytes:
    return sha256(secret.encode("ascii")).digest()


class RateWindow:
    def __init__(self, capacity: int, seconds: int = 60) -> None:
        self._capacity = capacity
        self._seconds = seconds
        self._used: deque[float] = deque()

    def retry_after(self, now: float) -> int:
        while self._used and self._used[0] <= now - self._seconds:
            self._used.popleft()
        if len(self._used) < self._capacity:
            return 0
        return max(1, ceil(self._used[0] + self._seconds - now))

    def consume(self, now: float) -> None:
        retry = self.retry_after(now)
        if retry:
            raise rate_limited(retry)
        self._used.append(now)


class OwnerAuth:
    def __init__(
        self, settings: Settings, clock: Callable[[], float] = time, path: Path | None = None
    ) -> None:
        self.vault = Vault(path, clock)
        self._native = _digest(settings.local_api_token.get_secret_value())
        self._pair_ttl = settings.pairing_ttl_seconds
        self._absolute = settings.browser_session_absolute_ttl_seconds
        self._idle = settings.browser_session_idle_ttl_seconds
        self._clock = clock
        self._lock = Lock()
        self._pairing: tuple[bytes, float] | None = None
        self._session: _BrowserSession | None = None
        self._epoch = 0
        self._issues = RateWindow(5)
        self._exchanges = RateWindow(10)

    def authenticate(self, authorization: str, *, browser: bool, passive: bool) -> Principal:
        match = fullmatch(
            rf"(?i:Bearer) ([A-Za-z0-9_-]{{1,{OWNER_TOKEN_MAX_CHARS}}})", authorization
        )
        if match is None:
            raise unauthorized()
        verifier = _digest(match[1])
        with self._lock:
            now = self._clock()
            native = compare_digest(verifier, self._native)
            session = self._active(now)
            browser_valid = session is not None and compare_digest(verifier, session.verifier)
            if browser and browser_valid and session is not None:
                if not passive:
                    session.idle = min(session.absolute, now + self._idle)
                return Principal("browser", session.epoch)
            if not browser and native:
                return Principal("native")
            if native or browser_valid:
                raise forbidden()
            raise unauthorized()

    def issue_pairing(self, principal: Principal) -> tuple[str, datetime]:
        if principal.channel != "native":
            raise forbidden()
        with self._lock:
            now = self._clock()
            self._issues.consume(now)
            code = token_urlsafe(16)
            expiry = now + self._pair_ttl
            self._pairing = (_digest(code), expiry)
            return code, datetime.fromtimestamp(expiry, UTC)

    def consume_code(self, code: str) -> None:
        with self._lock:
            self._consume(code)

    def invalidate(self) -> None:
        with self._lock:
            self._session = None
            self._pairing = None

    def _consume(self, code: str) -> None:
        now = self._clock()
        self._exchanges.consume(now)
        candidate = self._pairing
        if (
            candidate is None
            or now >= candidate[1]
            or not fullmatch(r"[A-Za-z0-9_-]{22}", code)
            or not compare_digest(_digest(code), candidate[0])
        ):
            raise unauthorized()
        self._pairing = None

    def exchange(self, code: str) -> tuple[str, datetime]:
        with self._lock:
            self._consume(code)
            now = self._clock()
            self._epoch += 1
            token = token_urlsafe(32)
            expires = now + self._absolute
            self._session = _BrowserSession(_digest(token), expires, now + self._idle, self._epoch)
            return token, datetime.fromtimestamp(expires, UTC)

    def _active(self, now: float) -> _BrowserSession | None:
        session = self._session
        if session is not None and now >= min(session.absolute, session.idle):
            self._session = None
        return self._session

    def active(self, principal: Principal) -> bool:
        if principal.channel == "remote":
            return False  # A phone has no session on port 8000.
        if principal.epoch < 0:
            return self.vault.active(-principal.epoch)
        if principal.channel == "native":
            return True
        with self._lock:
            session = self._active(self._clock())
            return session is not None and session.epoch == principal.epoch

    def session_key(self, principal: Principal) -> str:
        """Name the sign-in behind a laptop request. A phone's key comes from its own session."""
        if not self.active(principal):
            raise unauthorized()
        return "native" if principal.channel == "native" else f"laptop:{principal.epoch}"

    def revoke(self, principal: Principal) -> None:
        if principal.channel == "remote":
            raise forbidden()
        if principal.epoch < 0:
            self.vault.revoke(-principal.epoch)
            return
        if principal.channel != "browser":
            raise forbidden()
        with self._lock:
            session = self._active(self._clock())
            if session is None or session.epoch != principal.epoch:
                raise unauthorized()
            self._session = None
