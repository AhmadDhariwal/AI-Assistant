"""Bounded media and injectable voice interfaces."""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from io import BytesIO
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
