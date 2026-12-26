"""Helpers for requests that a client may send again. Durable rules stay with each record."""

import hashlib
import json
from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from threading import Lock, RLock


def request_digest(*content: object) -> str:
    """Names the exact content of a request without keeping its text."""
    document = json.dumps(content, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(document.encode("ascii")).hexdigest()


class _Held:
    def __init__(self) -> None:
        self.lock = RLock()
        self.users = 0


class KeyLocks:
    """One request per key at a time. The same thread may enter again."""

    def __init__(self) -> None:
        self._guard = Lock()
        self._held: dict[Hashable, _Held] = {}

    @contextmanager
    def hold(self, key: Hashable) -> Iterator[None]:
        with self._guard:
            held = self._held.setdefault(key, _Held())
            held.users += 1
        try:
            with held.lock:
                yield
        finally:
            with self._guard:
                held.users -= 1
                if not held.users:
                    del self._held[key]
