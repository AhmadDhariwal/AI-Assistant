"""Hands-free recording of one utterance. Runs in the desktop agent. Audio stays in memory."""

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import TYPE_CHECKING, NoReturn

from ai_assistant.voice.advanced.detect import FRAME_BYTES, FRAME_MS, Heard, SpeechDetector
from ai_assistant.voice.advanced.devices import DeviceLost, DeviceProblem
from ai_assistant.voice.contracts import (
    MAX_PCM,
    PCM,
    RATE,
    SECONDS,
    Transcriber,
    VoiceError,
    VoiceQuarantine,
)

if TYPE_CHECKING:
    from ai_assistant.voice.capture import AudioStream

LEAD_BYTES = FRAME_BYTES * (300 // FRAME_MS)
STALL_SECONDS = 2.0
WAIT_SECONDS = 20.0
CUT_SECONDS = 2.0  # a recording ends this long before its lease
_START_GRACE = 0.3
_CHUNK = RATE * 2  # one second


class UtteranceCollector:
    """The only holder of audio. Its size never passes ``limit``."""

    def __init__(self, limit: int = MAX_PCM) -> None:
        if not LEAD_BYTES < limit <= MAX_PCM or limit % 2:
            raise VoiceError("Invalid audio limit.")
        self._limit = limit
        self._audio = bytearray()

    def __len__(self) -> int:
        return len(self._audio)

    def lead(self, frame: bytes) -> None:
        """Keep only the last moment before speech, so that the first sound is not lost."""
        self._audio.extend(frame)
        self._wipe(max(0, len(self._audio) - LEAD_BYTES))

    def add(self, frame: bytes) -> bool:
        """False when the limit is reached."""
        self._audio.extend(frame[: self._limit - len(self._audio)])
        return len(self._audio) < self._limit

    def take(self) -> PCM:
        try:
            return PCM(bytes(self._audio))
        finally:
            self.clear()

    def clear(self) -> None:
        self._wipe(len(self._audio))

    def _wipe(self, count: int) -> None:
        self._audio[:count] = bytes(count)
        del self._audio[:count]


class HandsFreeCapture:
    """The existing ``Capture`` interface, ended by a pause instead of a button.

    ``open_stream`` has no default. Without a qualified microphone stream there is no capture.
    ``heard`` must not block and must not raise. Silence and a microphone that gives no sound
    are different results: the first is "silence", the second a device problem.
    """

    def __init__(
        self,
        open_stream: Callable[[], "AudioStream"],
        require_session: Callable[[], None],
        heard: Callable[[Heard | DeviceProblem], None],
        detector: SpeechDetector,
        *,
        wait_seconds: float = WAIT_SECONDS,
        window_seconds: float = SECONDS - CUT_SECONDS,
        poll_seconds: float = 0.01,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not 0 < wait_seconds <= window_seconds <= 3 * SECONDS or not 0 < poll_seconds <= 0.5:
            raise VoiceError("Invalid recording limits.")
        self._open_stream = open_stream
        self._require_session = require_session
        self._heard = heard
        self._detector = detector
        self._wait = wait_seconds
        self._window = window_seconds
        self._poll = poll_seconds
        self._clock = clock
        self._sleep = sleep
        self._audio = UtteranceCollector()
        self._rest = bytearray()
        self._active = False
        self._any_sound = False
        self._received = 0

    @property
    def held_bytes(self) -> int:
        return len(self._audio) + len(self._rest)

    async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM:
        if self._active:
            raise VoiceError("An audio session is already active.")
        self._active = True
        self._any_sound = False
        self._received = 0
        self._detector.reset()
        stream: AudioStream | None = None
        opened = False
        try:
            self._require_session()
            stream = self._device(self._open_stream)
            self._require_session()
            self._device(stream.start)
            opened = True
            ready()
            self._heard("open")
            begin = last = self._clock()
            while not finished.is_set():
                self._require_session()
                received = self._received
                complete = self._drain(stream)
                now = self._clock()
                if complete:
                    break
                if self._received != received:
                    last = now
                elif now - last >= STALL_SECONDS:
                    raise DeviceLost("stalled")
                if self._detector.speaking:
                    if now - begin >= self._window:
                        self._heard("full")
                        break
                elif now - begin >= self._wait + _START_GRACE * self._detector.starting:
                    self._nobody_spoke()
                await self._sleep(self._poll)
            else:
                if not self._detector.speaking:
                    self._nobody_spoke()
            self._require_session()
            return self._audio.take()
        except DeviceLost as problem:
            self._heard(problem.problem)
            raise
        finally:
            self._audio.clear()
            self._rest[:] = bytes(len(self._rest))
            self._rest.clear()
            self._active = False
            if stream is not None:
                try:
                    stream.close()
                except VoiceQuarantine:
                    raise
                except Exception:
                    raise VoiceQuarantine("Capture stop unconfirmed.") from None
                if opened:
                    self._heard("closed")

    def _nobody_spoke(self) -> NoReturn:
        if not self._any_sound and self._received >= _CHUNK:
            # Even a quiet room is never exactly zero. The microphone is muted or broken.
            raise DeviceLost("muted")
        self._heard("silence")
        raise VoiceError("No speech recognized.")

    def _drain(self, stream: "AudioStream") -> bool:
        """Take everything that is waiting. True when the utterance is complete.

        Windows gives about 10 ms for each read, keeps only 100 ms, and wakes a sleeper only
        about every 16 ms. One read for each sleep would lose audio.
        """
        taken = 0
        while taken < _CHUNK:
            chunk = self._device(lambda: stream.read(_CHUNK))
            if not chunk:
                return False
            taken += len(chunk)
            self._received += len(chunk)
            if self._collect(chunk):
                return True
        return False

    @staticmethod
    def _device[T](action: Callable[[], T]) -> T:
        try:
            return action()
        except (DeviceLost, VoiceQuarantine):
            raise
        except (VoiceError, OSError):
            # Today's stream gives no closer reason. See the report for the needed codes.
            raise DeviceLost("unavailable") from None

    def _collect(self, chunk: bytes) -> bool:
        """True when the utterance is complete. Later audio of the chunk is not kept."""
        self._rest.extend(chunk)
        self._any_sound = self._any_sound or chunk.count(0) != len(chunk)
        while len(self._rest) >= FRAME_BYTES:
            frame = bytes(self._rest[:FRAME_BYTES])
            del self._rest[:FRAME_BYTES]
            signal = self._detector.feed(frame)
            if signal == "dropped":
                self._audio.clear()
            elif signal is None and not self._detector.speaking:
                self._audio.lead(frame)
            elif not self._audio.add(frame):
                self._heard("full")
                return True
            if signal is not None:
                self._heard(signal)
            if signal == "ended":
                return True
        return False


class ReportingTranscriber:
    """The existing ``Transcriber``, which also tells the core that no words were found."""

    def __init__(self, transcriber: Transcriber, heard: Callable[[Heard], None]) -> None:
        self._transcriber = transcriber
        self._heard = heard

    async def transcribe(self, audio: PCM) -> str:
        try:
            text = await self._transcriber.transcribe(audio)
        except VoiceError as error:
            # The existing adapters and the bridge know this case only by its text.
            if str(error) == "No speech recognized.":
                self._heard("empty")
            raise
        if not text.strip():
            self._heard("empty")
        return text
