"""Controlled time, sounds made in code and stand-ins. For the Phase 5 voice tests only."""

import asyncio
from array import array
from collections.abc import Callable
from heapq import heappop, heappush
from math import pi, sin
from random import Random

from ai_assistant.voice.advanced.detect import FRAME_BYTES, Heard
from ai_assistant.voice.advanced.devices import DeviceProblem
from ai_assistant.voice.contracts import RATE

SECOND = RATE * 2


class FakeTime:
    """Time moves only in ``advance``. Every sleeper wakes at its exact moment."""

    def __init__(self, turns: int = 12) -> None:
        self.now = 1000.0
        self._turns = turns
        self._count = 0
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self._count += 1
        heappush(self._sleepers, (self.now + max(0.0, seconds), self._count, future))
        await future

    async def settle(self) -> None:
        for _ in range(self._turns):
            await asyncio.sleep(0)

    async def advance(self, seconds: float) -> None:
        end = self.now + seconds
        await self.settle()
        while self._sleepers and self._sleepers[0][0] <= end:
            when, _, future = heappop(self._sleepers)
            self.now = max(self.now, when)
            if not future.done():
                future.set_result(None)
                await self.settle()
        self.now = end
        await self.settle()


def tone(seconds: float, peak: int, *, changing: bool = True, offset: int = 0) -> bytes:
    """A 200 Hz tone. ``changing`` gives it the slow rise and fall of syllables."""
    samples = array("h")
    for index in range(round(seconds * RATE)):
        at = index / RATE
        swell = 0.2 + 0.8 * abs(sin(2 * pi * 2 * at + 0.8)) if changing else 1.0
        samples.append(offset + round(peak * swell * sin(2 * pi * 200 * at)))
    return samples.tobytes()


def noise(seconds: float, level: int, seed: int = 1) -> bytes:
    random = Random(seed)
    return array(
        "h", (round(random.gauss(0, level)) for _ in range(round(seconds * RATE)))
    ).tobytes()


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * RATE) * 2)


def mix(first: bytes, second: bytes) -> bytes:
    left, right = array("h", first), array("h", second)
    return array("h", (a + b for a, b in zip(left, right, strict=True))).tobytes()


def frames(sound: bytes) -> list[bytes]:
    usable = len(sound) - len(sound) % FRAME_BYTES
    return [sound[at : at + FRAME_BYTES] for at in range(0, usable, FRAME_BYTES)]


class FakeStream:
    """Delivers sound at the speed of the controlled clock, then silence for ever."""

    def __init__(
        self, time: FakeTime, sound: bytes, *, stalls: bool = False, packet: int = 0
    ) -> None:
        self._packet = packet  # as Windows: one packet per read from a 100 ms buffer
        self.lost = 0
        self._time = time
        self._sound = sound
        self._stalls = stalls
        self._began = 0.0
        self._sent = 0
        self.fail_on: str | None = None
        self.error: Exception = RuntimeError("unset")
        self.closed = 0

    def _check(self, step: str) -> None:
        if self.fail_on == step:
            raise self.error

    def start(self) -> None:
        self._check("start")
        self._began = self._time.now

    def read(self, remaining: int) -> bytes:
        self._check("read")
        due = round((self._time.now - self._began) * RATE) * 2 - self._sent
        if self._packet:
            overflow = max(0, due - SECOND // 10)
            self.lost += overflow
            self._sent += overflow
            due = self._packet if due - overflow >= self._packet else 0
        size = min(due, remaining)
        part = self._sound[self._sent : self._sent + size]
        if not self._stalls:
            part += bytes(size - len(part))
        self._sent += len(part)
        return part

    def close(self) -> None:
        self.closed += 1
        self._check("close")


class FakeEars:
    """Stands for the agent. The test decides what it reports and when."""

    def __init__(self) -> None:
        self.calls = 0
        self.active = 0
        self.released = 0
        self.heard: Callable[[Heard], None] = lambda _: None
        self.finished: asyncio.Event | None = None
        self.result: asyncio.Future[str] | None = None
        self.ignore_cancel = False
        self.cleanup: asyncio.Event | None = None
        self.cleanup_error: Exception | None = None

    async def listen(self, finished: asyncio.Event, heard: Callable[[Heard], None]) -> str:
        assert self.active == 0, "two recordings at once"
        self.calls += 1
        self.active += 1
        self.heard, self.finished = heard, finished
        self.result = asyncio.get_running_loop().create_future()
        heard("open")
        try:
            while True:
                try:
                    return await asyncio.shield(self.result)
                except asyncio.CancelledError:
                    if self.cleanup is not None:
                        await self.cleanup.wait()
                    if self.cleanup_error is not None:
                        raise self.cleanup_error from None
                    if not self.ignore_cancel:
                        raise
        finally:
            heard("closed")
            self.active -= 1

    def release(self) -> None:
        self.released += 1

    def watch(self, lost: Callable[[DeviceProblem], None]) -> None:
        self.lost = lost


class FakePlayback:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.active = 0
        self.hold = True
        self.go = asyncio.Event()
        self.cleanup: asyncio.Event | None = None
        self.error: Exception | None = None

    async def speak(self, text: str) -> None:
        assert self.active == 0, "two sentences at once"
        self.active += 1
        self.spoken.append(text)
        try:
            if self.error is not None:
                raise self.error
            if self.hold:
                await self.go.wait()
                self.go.clear()
        finally:
            if self.cleanup is not None:
                await self.cleanup.wait()
            self.active -= 1
