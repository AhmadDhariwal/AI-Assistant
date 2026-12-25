"""Session-bound voice lifecycle on the existing execution gate."""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.voice.contracts import (
    SECONDS,
    BridgedVoiceBackend,
    VoiceAdapters,
    VoiceError,
    VoiceQuarantine,
    speech_text,
    transcript,
)
from ai_assistant.voice.synthetic import SyntheticVoice

Phase = Literal[
    "starting",
    "recording",
    "finishing",
    "transcribing",
    "preview",
    "speaking",
    "completed",
    "submitted",
    "cancelled",
    "unavailable",
    "failed",
]
_ACTIVE = {"starting", "recording", "finishing", "transcribing", "preview", "speaking"}


@dataclass(frozen=True, slots=True)
class VoiceOwner:
    owner: str
    epoch: int


@dataclass(slots=True)
class Lease:
    id: UUID
    owner: VoiceOwner
    conversation: UUID
    generation: int
    live: Callable[[], bool] = field(repr=False)
    phase: Phase = "starting"
    deadline: float = 0
    heartbeat: float = 0
    text: str | None = field(default=None, repr=False)
    finished: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    job: asyncio.Task[None] | None = field(default=None, repr=False)
    submitted_key: str | None = field(default=None, repr=False)
    quarantined: bool = False

    @property
    def quiesced(self) -> bool:
        return not self.quarantined and (self.job is None or self.job.done())


class Voice:
    def __init__(
        self,
        database: Database,
        adapters: SyntheticVoice | VoiceAdapters | BridgedVoiceBackend,
        *,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._db = database
        self._gate = database.execution_gate
        self._adapters = adapters
        self._clock = clock
        self._lease: Lease | None = None

    def _audit(self, code: str) -> None:
        self._gate.write(
            self._db,
            lambda c: TaskRecords(c).append_audit(
                AuditEntry(actor="owner", event_code=code, occurred_at=datetime.now(UTC))
            ),
        )

    def _generation(self) -> int:
        self._gate.check()
        control = self._db.read(lambda c: TaskRecords(c).controls())
        if control.stop_latched or control.restore_pending:
            raise StopActive("Voice is stopped.")
        return control.generation

    def _eligible(self, lease: Lease) -> None:
        self._gate.check_subject(lease.id)
        if (
            lease is not self._lease
            or lease.phase not in _ACTIVE
            or not lease.live()
            or self._clock() >= lease.deadline
            or (
                lease.phase in ("starting", "recording", "speaking")
                and self._clock() >= lease.heartbeat
            )
            or lease.generation != self._generation()
        ):
            raise VoiceError("Voice lease expired.")

    def _find(self, owner: VoiceOwner, conversation: UUID, identifier: UUID) -> Lease:
        lease = self._lease
        if (
            lease is None
            or (lease.owner, lease.conversation, lease.id)
            != (
                owner,
                conversation,
                identifier,
            )
            or not lease.live()
        ):
            raise VoiceError("Voice lease unavailable.")
        return lease

    def _new(self, owner: VoiceOwner, conversation: UUID, live: Callable[[], bool]) -> Lease:
        self.reap()
        if not live():
            raise VoiceError("Voice session unavailable.")
        previous = self._lease
        if previous is not None and (
            previous.phase in _ACTIVE or (previous.job is not None and not previous.job.done())
        ):
            raise VoiceError("An audio session is already active.")
        now = self._clock()
        lease = Lease(
            uuid4(),
            owner,
            conversation,
            self._generation(),
            live,
            deadline=now + SECONDS,
            heartbeat=now + 5,
        )
        self._lease = lease
        return lease

    def start(
        self,
        owner: VoiceOwner,
        conversation: UUID,
        live: Callable[[], bool],
    ) -> Lease:
        with self._gate.lock:
            lease = self._new(owner, conversation, live)
            self._audit("voice_capture_intent")
            lease.job = asyncio.create_task(self._run(lease), name="voice-capture")
            return lease

    def speak(
        self,
        owner: VoiceOwner,
        conversation: UUID,
        live: Callable[[], bool],
        text: str,
    ) -> Lease:
        with self._gate.lock:
            prepared = speech_text(text)
            lease = self._new(owner, conversation, live)
            self._audit("voice_playback_intent")
            lease.phase = "speaking"
            lease.job = asyncio.create_task(self._run(lease, prepared), name="voice-playback")
            return lease

    def _ready(self, lease: Lease) -> None:
        with self._gate.lock:
            self._eligible(lease)
            if lease.phase == "starting":
                self._audit("voice_capture_recording")
                lease.phase = "recording"

    @contextmanager
    def _transcription_slot(self, lease: Lease) -> Iterator[None]:
        with self._gate.lock:
            self._eligible(lease)
            if lease.phase != "finishing":
                raise VoiceError("Capture ended before confirmation to transcribe.")
            if not self._gate.local_slot.acquire(blocking=False):
                raise VoiceError("Local compute is busy.")
            lease.phase = "transcribing"
            lease.deadline = self._clock() + 25
        try:
            yield
        finally:
            self._gate.local_slot.release()

    async def _run(self, lease: Lease, playback: str | None = None) -> None:
        try:
            with self._gate.track(lease.id):
                with self._gate.lock:
                    self._eligible(lease)
                adapters = self._adapters
                if isinstance(adapters, BridgedVoiceBackend):
                    if playback is not None:
                        await adapters.speak_lease(lease.id, playback)
                        with self._gate.lock:
                            self._eligible(lease)
                            self._audit("voice_playback_completed")
                            lease.phase = "completed"
                        return
                    value = transcript(
                        await adapters.capture_and_transcribe(
                            lease.id,
                            lease.finished,
                            lambda: self._ready(lease),
                            lambda: self._transcription_slot(lease),
                        )
                    )
                elif playback is not None:
                    await adapters.speak(playback)
                    with self._gate.lock:
                        self._eligible(lease)
                        self._audit("voice_playback_completed")
                        lease.phase = "completed"
                    return
                else:
                    audio = await adapters.capture(lease.finished, lambda: self._ready(lease))
                    try:
                        with self._transcription_slot(lease):
                            async with asyncio.timeout(25):
                                value = transcript(await adapters.transcribe(audio))
                    finally:
                        del audio
                with self._gate.lock:
                    self._eligible(lease)
                    self._audit("voice_transcript_ready")
                    lease.phase = "preview"
                    lease.text = value
                    lease.deadline = self._clock() + 120
        except (asyncio.CancelledError, StopActive):
            with self._gate.lock:
                self._cancel(lease)
                if self._gate.failed:
                    lease.quarantined = True
        except VoiceQuarantine:
            with self._gate.lock:
                self._cancel(lease, phase="failed")
                lease.phase = "failed"
                lease.quarantined = True
                self._gate.failed = True
                self._gate.signal()
        except Exception:
            with self._gate.lock:
                if lease.phase in _ACTIVE:
                    self._cancel(lease, phase="failed")
                    if not self._gate.failed and not self._gate.closing:
                        self._audit("voice_adapter_failed")

    def _cancel(self, lease: Lease, *, phase: Phase = "cancelled") -> None:
        if lease.phase not in _ACTIVE:
            return
        lease.phase = phase
        lease.text = None

    def release(self, conversation: UUID) -> bool:
        """Drop text of a finished lease. False while the chat still has an active one."""
        with self._gate.lock:
            self.reap()
            lease = self._lease
            if lease is None or lease.conversation != conversation:
                return True
            if lease.phase in _ACTIVE or not lease.quiesced:
                return False
            lease.text = None
            return True

    def reap(self) -> None:
        """Invalidate stale scopes and suppress outputs even before cleanup completes."""
        with self._gate.lock:
            lease = self._lease
            if lease is not None and lease.phase in _ACTIVE:
                try:
                    self._eligible(lease)
                except (VoiceError, StopActive):
                    self._abort(lease)

    def _abort(self, lease: Lease) -> None:
        if lease.phase not in _ACTIVE:
            return
        self._cancel(lease)
        self._gate.signal(lease.id)
        # A task queued before it entered the gate still has no adapter admission.
        if self._gate.count(lease.id) == 0 and lease.job is not None and not lease.job.done():
            lease.job.get_loop().call_soon_threadsafe(lease.job.cancel)

    def abort_all(self) -> None:
        with self._gate.lock:
            if self._lease is not None:
                self._abort(self._lease)

    async def close(self) -> None:
        self.abort_all()
        if self._lease is not None and self._lease.job is not None:
            await asyncio.gather(self._lease.job, return_exceptions=True)

    def status(self, owner: VoiceOwner, conversation: UUID, identifier: UUID) -> Lease:
        with self._gate.lock:
            self.reap()
            lease = self._find(owner, conversation, identifier)
            if lease.phase in ("starting", "recording", "speaking"):
                lease.heartbeat = min(lease.deadline, self._clock() + 5)
            return lease

    def change(
        self,
        owner: VoiceOwner,
        conversation: UUID,
        identifier: UUID,
        action: Literal[
            "finish", "cancel_capture", "cancel_transcription", "discard", "stop_speaking"
        ],
    ) -> Lease:
        with self._gate.lock:
            self.reap()
            lease = self._find(owner, conversation, identifier)
            if action == "finish" and lease.phase == "recording":
                self._eligible(lease)
                self._audit("voice_capture_finish")
                lease.phase = "finishing"
                lease.finished.set()
            elif lease.phase == "cancelled":
                return lease
            elif (
                (
                    action == "cancel_capture"
                    and lease.phase in ("starting", "recording", "finishing")
                )
                or (action == "cancel_transcription" and lease.phase == "transcribing")
                or (action == "discard" and lease.phase == "preview")
                or (action == "stop_speaking" and lease.phase == "speaking")
            ):
                self._abort(lease)
                self._audit("voice_scope_cancelled")
            else:
                raise VoiceError("Voice action unavailable in this phase.")
            return lease

    def confirm[T](
        self,
        owner: VoiceOwner,
        conversation: UUID,
        identifier: UUID,
        key: str,
        submit: Callable[[], T],
    ) -> T:
        with self._gate.lock:
            self.reap()
            lease = self._find(owner, conversation, identifier)
            if lease.phase == "submitted" and lease.submitted_key == key:
                if self._clock() >= lease.deadline or lease.generation != self._generation():
                    raise VoiceError("Voice confirmation expired.")
                return submit()
            if lease.phase != "preview":
                raise VoiceError("Transcript preview unavailable.")
            self._eligible(lease)
            result = submit()
            lease.submitted_key = key
            lease.phase = "submitted"
            lease.text = None
            return result
