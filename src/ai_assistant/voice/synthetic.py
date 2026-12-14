"""Synthetic adapters for disposable offline chat sessions."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ai_assistant.voice.contracts import PCM


@dataclass(frozen=True, slots=True)
class SyntheticCapture:
    pcm: PCM = field(default_factory=lambda: PCM(b"\x01\x00" * 1600), repr=False)

    async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM:
        ready()
        await finished.wait()
        return self.pcm


@dataclass(frozen=True, slots=True)
class SyntheticTranscriber:
    text: str = "Synthetic voice transcript."

    async def transcribe(self, audio: PCM) -> str:
        return self.text


class SilentPlayback:
    async def speak(self, text: str) -> None:
        await asyncio.sleep(0.1)


@dataclass(frozen=True, slots=True)
class SyntheticVoice:
    """Explicit dependency injection only. There is no environment toggle."""

    capture: Callable[[asyncio.Event, Callable[[], None]], Awaitable[PCM]] = field(
        default_factory=lambda: SyntheticCapture().capture
    )
    transcribe: Callable[[PCM], Awaitable[str]] = field(
        default_factory=lambda: SyntheticTranscriber().transcribe
    )
    speak: Callable[[str], Awaitable[None]] = field(default_factory=lambda: SilentPlayback().speak)
