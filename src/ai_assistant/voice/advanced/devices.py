"""Remembers a problem with the one enrolled microphone. Opens and selects nothing."""

from collections.abc import Collection
from typing import Literal

from ai_assistant.voice.contracts import VoiceError

DeviceProblem = Literal["removed", "changed", "busy", "stalled", "muted", "unavailable"]


class DeviceLost(VoiceError):
    """The enrolled microphone cannot be used. The message carries no device ID."""

    def __init__(self, problem: DeviceProblem) -> None:
        super().__init__(f"Microphone device problem: {problem}.")
        self.problem: DeviceProblem = problem


class Microphone:
    """Recovery never starts a recording. The owner always has to press start again."""

    def __init__(self, enrolled_id: str) -> None:
        if not enrolled_id or len(enrolled_id) > 256:
            raise VoiceError("Enrolled microphone unavailable.")
        self._enrolled = enrolled_id
        self._problem: DeviceProblem | None = None

    @property
    def problem(self) -> DeviceProblem | None:
        return self._problem

    def lost(self, problem: DeviceProblem) -> None:
        # A changed device needs a new enrollment, so no later report may soften it.
        if self._problem != "changed":
            self._problem = problem

    def present(self, device_ids: Collection[str]) -> None:
        """Report the devices Windows lists now. Other microphones are never used."""
        if self._enrolled not in device_ids:
            self.lost("removed")
        elif self._problem == "removed":
            self._problem = None

    def require(self) -> None:
        """Called for an explicit start. Other problems may have gone and are tried again."""
        if self._problem in ("removed", "changed"):
            raise DeviceLost(self._problem)
        self._problem = None
