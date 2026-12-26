"""Windows clocks: one that counts sleep (time limit) and one that does not (heartbeats)."""

import ctypes as c
import time
from collections.abc import Callable
from functools import cache
from typing import Any


@cache
def _functions() -> tuple[Any, Any]:
    including = c.WinDLL("api-ms-win-core-realtime-l1-1-1.dll").QueryInterruptTime
    including.argtypes, including.restype = [c.POINTER(c.c_ulonglong)], None
    excluding = c.WinDLL("kernel32").QueryUnbiasedInterruptTime
    excluding.argtypes, excluding.restype = [c.POINTER(c.c_ulonglong)], c.c_int
    return including, excluding


def elapsed() -> float:
    """Seconds since Windows started, including sleep and hibernation."""
    value = c.c_ulonglong()
    _functions()[0](c.byref(value))
    return value.value / 1e7


def awake() -> float:
    """Seconds since Windows started, without sleep. A sleep is not a missed heartbeat."""
    value = c.c_ulonglong()
    if not _functions()[1](c.byref(value)):
        raise OSError("Windows clock unavailable.")
    return value.value / 1e7


class Period:
    """One remote period. It ends when either clock reaches the limit and cannot be extended."""

    def __init__(
        self,
        seconds: float,
        *,
        elapsed: Callable[[], float] = elapsed,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._elapsed, self._wall = elapsed, wall
        self._end = elapsed() + seconds
        self.ends_at = wall() + seconds

    def left(self) -> float:
        return max(0.0, min(self._end - self._elapsed(), self.ends_at - self._wall()))

    def shorten(self, seconds: float) -> None:
        self._end = min(self._end, self._elapsed() + seconds)
