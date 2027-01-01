"""Connects a conversation to the existing ``Voice`` service. Adds no second audio session."""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from time import monotonic
from typing import TYPE_CHECKING, Literal, cast, get_args
from uuid import UUID

from ai_assistant.voice.advanced.collect import CUT_SECONDS
from ai_assistant.voice.advanced.detect import Heard
from ai_assistant.voice.advanced.devices import DeviceLost, DeviceProblem
from ai_assistant.voice.contracts import VoiceError, VoiceQuarantine

if TYPE_CHECKING:
    from ai_assistant.voice.service import Lease, Voice, VoiceOwner

_Cancel = Literal["cancel_capture", "cancel_transcription", "discard", "stop_speaking"]
_CANCEL: dict[str, _Cancel] = {
    "starting": "cancel_capture",
    "recording": "cancel_capture",
    "finishing": "cancel_capture",
    "transcribing": "cancel_transcription",
    "preview": "discard",
    "speaking": "stop_speaking",
}


class LeasedVoice:
    """Every recording and every sentence is one ordinary lease.

    It never calls ``Voice.status``. That call is the browser's sign of life, and a closed
    browser must still end the recording.
    """

    def __init__(
        self,
        voice: "Voice",
        owner: "VoiceOwner",
        conversation: UUID,
        live: Callable[[], bool],
        *,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._voice = voice
        self._owner = owner
        self._conversation = conversation
        self._live = live
        self._clock = clock  # must be the clock of ``voice``
        self._sleep = sleep
        self._lease: Lease | None = None
        self._heard: Callable[[Heard], None] | None = None
        self._last: Heard | None = None
        self._end_reported = False
        self._cut = False
        self._problem: DeviceProblem | None = None
        self._lost: Callable[[DeviceProblem], None] = lambda _: None

    def watch(self, lost: Callable[[DeviceProblem], None]) -> None:
        self._lost = lost

    @property
    def lease(self) -> "Lease | None":
        """The browser needs its ID for the sign of life and for the confirmation."""
        return self._lease

    def signal(self, heard: Heard | DeviceProblem) -> None:
        """Receives the agent's events. Never raises."""
        lease, report = self._lease, self._heard
        if heard in get_args(DeviceProblem):
            self._problem = cast(DeviceProblem, heard)
            self._lost(self._problem)  # At once, also while recognising or speaking.
            return
        heard = cast(Heard, heard)
        if report is None:
            return
        if heard not in ("open", "closed"):
            self._last = heard
        report(heard)
        if heard == "started" and self._cut:
            # It crossed the core's own end of the recording on the way.
            report("full")
            self._end_reported = True
        if lease is None:
            return
        if heard in ("ended", "full"):
            self._end_reported = True
            self._finish(lease)

    def _finish(self, lease: "Lease") -> None:
        try:
            self._voice.change(self._owner, self._conversation, lease.id, "finish")
        except Exception:  # Already finishing, stopped, expired or not audited.
            pass  # The lease itself decides, and it always ends in time.

    async def listen(self, finished: asyncio.Event, heard: Callable[[Heard], None]) -> str:
        self._heard, self._last, self._problem = heard, None, None
        self._end_reported = self._cut = False
        lease = self._voice.start(self._owner, self._conversation, self._live)
        self._lease = lease
        waiting: list[asyncio.Task[object]] = [
            asyncio.create_task(job, name="voice-recording-end")
            for job in (self._pressed(finished), self._near_end(lease))
        ]
        try:
            assert lease.job is not None
            await asyncio.wait({lease.job, *waiting}, return_when=asyncio.FIRST_COMPLETED)
            if not lease.job.done():
                if waiting[1].done():
                    self._cut = True
                    if self._last == "started":
                        heard("full")
                        self._end_reported = True
                self._finish(lease)
                if lease.phase == "starting":
                    self._cancel(lease)  # The agent never became ready.
            await self._end(lease)
        finally:
            for task in waiting:
                task.cancel()
            await self._quiet(lease)
            self._heard = None
        if self._problem is not None:
            self.release()
            raise DeviceLost(self._problem)
        if lease.phase == "preview" and lease.text:
            if not self._end_reported:
                # The text proves that speech was heard, although its events are missing.
                heard("started")
                heard("full")
            return lease.text
        self._lease = None
        if lease.phase == "failed" and self._last in ("silence", "empty"):
            return ""
        raise VoiceError("Voice recording ended without a transcript.")

    @staticmethod
    def _pressed(finished: asyncio.Event) -> Coroutine[None, None, object]:
        return finished.wait()

    async def _near_end(self, lease: "Lease") -> None:
        """The lease also counts the start of the agent, so only the core knows its real end."""
        await self._sleep(max(0.0, lease.deadline - CUT_SECONDS - self._clock()))

    async def speak(self, text: str) -> None:
        lease = self._voice.speak(self._owner, self._conversation, self._live, text)
        self._lease = lease
        try:
            await self._end(lease)
        finally:
            await self._quiet(lease)
            self._lease = None
        if lease.phase != "completed":
            raise VoiceError("Voice playback ended early.")

    @staticmethod
    async def _end(lease: "Lease") -> None:
        # Unlike awaiting the job, this never mistakes its cancellation for ours.
        if lease.job is not None:
            await asyncio.wait({lease.job})

    async def _quiet(self, lease: "Lease") -> None:
        """After a cancellation, leave only when the adapter has really stopped."""
        if lease.job is not None and not lease.job.done():
            self._cancel(lease)
            await asyncio.wait({lease.job})
        if lease.quarantined:
            raise VoiceQuarantine("Voice adapter cleanup unconfirmed.")

    def release(self) -> None:
        """Drop the recording, transcript or sentence. Safe from any thread."""
        lease, self._lease = self._lease, None
        if lease is not None:
            self._cancel(lease)

    def _cancel(self, lease: "Lease") -> None:
        for _ in range(3):  # The phase can move on between reading it and acting on it.
            action = _CANCEL.get(lease.phase)
            if action is None:
                return
            try:
                self._voice.change(self._owner, self._conversation, lease.id, action)
                return
            except VoiceError:
                continue
            except Exception:  # For example a failed audit write. Stopping comes first.
                break
        if lease.phase in _CANCEL:
            self._voice.abort_all()
