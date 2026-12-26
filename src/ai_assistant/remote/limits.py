"""Small thread-safe request counters."""

from collections import deque
from collections.abc import Callable
from threading import Lock


class Window:
    def __init__(self, capacity: int, clock: Callable[[], float], *, seconds: float = 60.0) -> None:
        self._capacity, self._clock, self._seconds = capacity, clock, seconds
        self._used: deque[float] = deque()
        self._lock = Lock()

    def take(self) -> bool:
        with self._lock:
            now = self._clock()
            while self._used and self._used[0] <= now - self._seconds:
                self._used.popleft()
            if len(self._used) >= self._capacity:
                return False
            self._used.append(now)
            return True
