"""Wake-word interface. No engine exists, so asking for one is refused."""

from typing import Protocol

from ai_assistant.voice.contracts import VoiceError


class WakeWord(Protocol):
    """A future local engine. It runs in the desktop agent and never stores a frame."""

    def hears(self, frame: bytes) -> bool: ...
    def reset(self) -> None: ...


def require_no_wake_word(wanted: bool) -> None:
    if wanted:
        raise VoiceError("Wake word is unavailable.")
