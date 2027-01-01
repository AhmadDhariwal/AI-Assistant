"""Bounded media and injectable voice interfaces."""

import asyncio
import sys
from array import array
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from io import BytesIO
from math import sqrt
from typing import Protocol, runtime_checkable
from unicodedata import category
from uuid import UUID
from wave import open as wave_open

RATE = 16000
SECONDS = 30
MAX_PCM = RATE * 2 * SECONDS
MAX_TEXT = 4000
MAX_SPEECH = 1600


class VoiceError(RuntimeError):
    """A redacted adapter or lease error."""


class VoiceQuarantine(VoiceError):
    """Adapter quiescence could not be established."""


@dataclass(frozen=True, slots=True)
class SignalStats:
    """Bounded time-domain statistics for 16-bit mono signed PCM."""

    samples: int
    peak: int
    rms: float
    ac_rms: float


@dataclass(frozen=True, slots=True, repr=False)
class PCM:
    data: bytes

    def __post_init__(self) -> None:
        if type(self.data) is not bytes or not 0 < len(self.data) <= MAX_PCM or len(self.data) % 2:
            raise VoiceError("Invalid PCM payload.")

    def wav(self) -> bytes:
        buffer = BytesIO()
        with wave_open(buffer, "wb") as stream:
            stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            stream.writeframes(self.data)
        return buffer.getvalue()

    def signal_stats(self) -> SignalStats:
        pcm_samples = array("h")
        pcm_samples.frombytes(self.data)
        if sys.byteorder != "little":
            pcm_samples.byteswap()
        count = len(pcm_samples)
        peak = max(abs(sample) for sample in pcm_samples)
        total = sum(pcm_samples)
        mean_sq = sum(sample * sample for sample in pcm_samples) / count
        mean = total / count
        rms = sqrt(mean_sq)
        ac_rms = sqrt(max(0.0, mean_sq - mean * mean))
        return SignalStats(samples=count, peak=peak, rms=rms, ac_rms=ac_rms)


@dataclass(frozen=True, slots=True)
class SilenceGate:
    """Deterministic zero-signal and conservative near-silent PCM rejection contract."""

    min_peak: int = 128  # ~ -48.2 dBFS peak
    min_rms: float = 32.0  # ~ -60.2 dBFS RMS
    min_ac_rms: float = 16.0  # ~ -66.2 dBFS DC-removed RMS

    def __post_init__(self) -> None:
        if self.min_peak < 1 or self.min_rms <= 0 or self.min_ac_rms <= 0:
            raise VoiceError("Invalid silence threshold configuration.")

    def is_silent(self, audio: PCM) -> bool:
        stats = audio.signal_stats()
        return (
            stats.peak == 0
            or stats.peak < self.min_peak
            or stats.rms < self.min_rms
            or stats.ac_rms < self.min_ac_rms
        )

    def require_speech(self, audio: PCM) -> SignalStats:
        stats = audio.signal_stats()
        if (
            stats.peak == 0
            or stats.peak < self.min_peak
            or stats.rms < self.min_rms
            or stats.ac_rms < self.min_ac_rms
        ):
            raise VoiceError("No speech recognized.")
        return stats


DEFAULT_SILENCE_GATE = SilenceGate()


def transcript(value: str) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise VoiceError("Invalid transcript.")
    if any(category(char).startswith("C") and char not in "\r\n\t" for char in value):
        raise VoiceError("Invalid transcript.")
    value = " ".join(value.split())
    if not value:
        raise VoiceError("No speech recognized.")
    return value


def speech_text(value: str) -> str:
    # SAPI receives plain text with explicit no-XML flags as well.
    return transcript(value[:MAX_SPEECH].replace("<", " ").replace(">", " "))


class Capture(Protocol):
    async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM: ...


class Transcriber(Protocol):
    async def transcribe(self, audio: PCM) -> str: ...


class Playback(Protocol):
    async def speak(self, text: str) -> None: ...


class VoiceAdapters(Protocol):
    """Direct or mocked local capture, transcription, and playback adapters."""

    async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM: ...
    async def transcribe(self, audio: PCM) -> str: ...
    async def speak(self, text: str) -> None: ...


@runtime_checkable
class BridgedVoiceBackend(Protocol):
    """Per-user IPC voice backend keeping raw audio strictly inside the agent."""

    async def capture_and_transcribe(
        self,
        lease_id: UUID,
        finished: asyncio.Event,
        ready: Callable[[], None],
        admit_transcription: Callable[[], AbstractContextManager[None]],
    ) -> str: ...

    async def speak_lease(self, lease_id: UUID, text: str) -> None: ...
