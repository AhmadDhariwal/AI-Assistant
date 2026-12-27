"""Phase 5 parts on the real Phase 2 ``Voice`` service, its leases and a disposable database.

Sound is made in code. No microphone, speaker, recogniser or speech program is used.
"""

import asyncio
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID, uuid4

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "unit"))

from voice_advanced_support import FakeStream, FakeTime, noise, silence, tone  # noqa: E402

from ai_assistant.api.services import Services  # noqa: E402
from ai_assistant.config import Settings  # noqa: E402
from ai_assistant.storage.database import Database  # noqa: E402
from ai_assistant.voice.advanced.collect import (  # noqa: E402
    HandsFreeCapture,
    ReportingTranscriber,
)
from ai_assistant.voice.advanced.conversation import (  # noqa: E402
    AdvancedVoiceSettings,
    Conversation,
)
from ai_assistant.voice.advanced.detect import Heard, SpeechDetector  # noqa: E402
from ai_assistant.voice.advanced.devices import DeviceProblem, Microphone  # noqa: E402
from ai_assistant.voice.advanced.leases import LeasedVoice  # noqa: E402
from ai_assistant.voice.advanced.machine import State  # noqa: E402
from ai_assistant.voice.contracts import (  # noqa: E402
    PCM,
    RATE,
    VoiceError,
    VoiceQuarantine,
)
from ai_assistant.voice.service import Voice, VoiceOwner  # noqa: E402
from ai_assistant.voice.synthetic import SyntheticVoice  # noqa: E402


class Room:
    def __init__(self, db: Database, sound: bytes, *, wait_seconds: float = 20) -> None:
        self.db = db
        self.time = FakeTime(turns=25)
        self.sound = sound
        self.streams: list[FakeStream] = []
        self.agent_start = 0.0
        self.text = "hello from the room"
        self.late_events = False
        self.late: list[Heard | DeviceProblem] = []
        self.audio_sizes: list[int] = []
        self.spoken: list[str] = []
        self.browser_open = True
        self.signed_in = True
        self.speak_forever = False
        self.speak_error: Exception | None = None
        self.recognise = asyncio.Event()
        self.recognise.set()
        self.owner, self.chat = VoiceOwner("owner", 1), uuid4()
        self.capture = HandsFreeCapture(
            self._open,
            lambda: None,
            self._report,
            SpeechDetector(),
            wait_seconds=wait_seconds,
            poll_seconds=0.02,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )
        recogniser = ReportingTranscriber(self, lambda heard: self.leased.signal(heard))
        self.voice = Voice(
            db,
            SyntheticVoice(
                capture=self._capture, transcribe=recogniser.transcribe, speak=self._speak
            ),
            clock=self.time.clock,
        )
        self.leased = LeasedVoice(
            self.voice,
            self.owner,
            self.chat,
            lambda: self.signed_in,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )
        self.talk = Conversation(
            AdvancedVoiceSettings(enabled=True, continuous=True, interrupt_by_key=True),
            Microphone("enrolled"),
            lambda: self.signed_in,
            ears=self.leased,
            playback=self.leased,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    async def _capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM:
        await self.time.sleep(self.agent_start)
        return await self.capture.capture(finished, ready)

    def _report(self, heard: Heard | DeviceProblem) -> None:
        if self.late_events and heard == "started":
            self.late.append(heard)  # still on its way to the core
        else:
            self.leased.signal(heard)

    def _open(self) -> FakeStream:
        self.streams.append(FakeStream(self.time, self.sound))
        return self.streams[-1]

    async def transcribe(self, audio: PCM) -> str:
        self.audio_sizes.append(len(audio.data))
        await self.recognise.wait()
        return self.text

    async def _speak(self, text: str) -> None:
        self.spoken.append(text)
        if self.speak_error is not None:
            raise self.speak_error
        if self.speak_forever:
            await asyncio.Event().wait()

    async def run(self, seconds: float) -> None:
        """The browser asks for the lease twice a second, and the app monitor reaps."""
        for _ in range(round(seconds * 2)):
            lease = self.leased.lease
            if self.browser_open and lease is not None:
                try:
                    self.voice.status(self.owner, self.chat, lease.id)
                except VoiceError:
                    pass
            await self.time.advance(0.5)
            self.voice.reap()

    def confirm(self) -> UUID:
        """What the existing chat route does with the lease ID."""
        lease, turn = self.leased.lease, uuid4()
        assert lease is not None and lease.phase == "preview"
        self.voice.confirm(self.owner, self.chat, lease.id, "key", lambda: turn)
        self.talk.confirmed(turn)
        return turn


@pytest.fixture
async def room() -> AsyncIterator[Room]:
    with Database.open() as db:
        made = Room(db, silence(1) + tone(1.5, 6000) + silence(1.5))
        yield made
        made.recognise.set()
        await made.talk.close()
        await made.voice.close()
        await made.time.settle()
        assert not made.talk.busy and made.capture.held_bytes == 0
        assert all(stream.closed == 1 for stream in made.streams)
        assert len(asyncio.all_tasks()) == 1
        assert db.execution_gate.local_slot.acquire(blocking=False)
        db.execution_gate.local_slot.release()


async def test_whole_round_uses_only_ordinary_leases(room: Room) -> None:
    room.talk.start()
    await room.run(4)
    assert room.talk.view().transcript == "hello from the room"
    assert len(room.audio_sizes) == 1
    turn = room.confirm()
    room.talk.reply_text(turn, "First. Second. ")
    room.talk.reply_done(turn)
    await room.run(1)
    assert room.spoken == ["First.", "Second."]
    assert room.talk.state in (State.LISTENING, State.HEARING)
    assert len(room.streams) == 2


async def test_real_emergency_stop_ends_the_conversation(room: Room) -> None:
    room.talk.start()
    await room.run(1.5)
    assert room.talk.state is State.HEARING
    services = Services(room.db, Settings(local_api_token="synthetic-token-" * 4))
    services.execution.stop("owner", activate=True, generation=None)
    room.talk.end("emergency_stop")
    await room.run(1)
    assert room.talk.state is State.OFF and room.audio_sizes == []
    # Even an explicit start is refused by the existing service while the stop is active.
    room.talk.start()
    await room.run(1)
    assert room.talk.state is State.FAILED and len(room.streams) == 1


@pytest.mark.parametrize("when", ["recording", "recognising", "preview", "speaking"])
async def test_stop_while_the_caller_holds_the_gate(room: Room, when: str) -> None:
    room.speak_forever = True
    if when == "recognising":
        room.recognise.clear()
    room.talk.start()
    await room.run(1.5 if when == "recording" else 4)
    if when == "speaking":
        turn = room.confirm()
        room.talk.reply_text(turn, "First. Second. ")
        await room.run(0.5)
        assert room.talk.state is State.SPEAKING
    lease = room.leased.lease
    assert lease is not None
    with room.db.execution_gate.lock:
        room.talk.end("emergency_stop")
    assert lease.phase == "cancelled" and lease.text is None
    await room.run(1)
    assert lease.quiesced and room.talk.state is State.OFF
    assert len(room.spoken) == (1 if when == "speaking" else 0)


async def test_closed_browser_ends_the_recording(room: Room) -> None:
    room.sound = noise(30, 20)
    room.browser_open = False
    room.talk.start()
    await room.run(7)
    assert room.talk.state is State.FAILED and room.streams[0].closed == 1


async def test_ended_sign_in_closes_the_microphone(room: Room) -> None:
    room.talk.start()
    await room.run(1.5)
    room.signed_in = False
    await room.run(0.5)
    assert room.talk.state is State.OFF and room.streams[0].closed == 1
    assert room.talk.view().reason == "no_longer_allowed"


async def test_silent_window_opens_the_next_lease(room: Room) -> None:
    room.sound = noise(30, 20)
    room.talk.start()
    await room.run(21)
    assert room.talk.state is State.LISTENING and len(room.streams) == 2
    assert room.streams[0].closed == 1
    room.talk.end()
    await room.run(0.5)


async def test_gap_while_the_next_agent_starts_is_shown(room: Room) -> None:
    room.sound = noise(30, 20)
    room.agent_start = 1.1
    room.talk.start()
    assert room.talk.state is State.LISTENING and not room.talk.view().microphone_open
    await room.run(1.5)
    assert room.talk.view().microphone_open
    await room.run(20)
    assert len(room.streams) == 1 and room.talk.state is State.LISTENING
    assert not room.talk.view().microphone_open
    await room.run(1.5)
    assert len(room.streams) == 2 and room.talk.view().microphone_open


@pytest.mark.parametrize("problem", ["muted", "stalled", "unavailable"])
async def test_broken_microphone_never_looks_like_silence(room: Room, problem: str) -> None:
    room.sound = silence(1)
    room.talk.start()
    await room.run(1)
    if problem == "stalled":
        room.streams[0]._stalls = True
    elif problem == "unavailable":
        room.streams[0].error = VoiceError("WASAPI endpoint unavailable.")
        room.streams[0].fail_on = "read"
    await room.run(21)
    view = room.talk.view()
    assert (view.state, view.reason, view.problem) == (State.FAILED, "device_problem", problem)
    assert len(room.streams) == 1 and not view.microphone_open


@pytest.mark.parametrize("when", ["recognising", "speaking"])
async def test_device_problem_outside_a_recording_is_not_lost(room: Room, when: str) -> None:
    room.speak_forever = True
    if when == "recognising":
        room.recognise.clear()
    room.talk.start()
    await room.run(4)
    if when == "speaking":
        room.talk.reply_text(room.confirm(), "First. ")
        await room.run(0.5)
    assert room.talk.state == when
    room.leased.signal("removed")
    room.recognise.set()
    await room.run(1)
    view = room.talk.view()
    assert (view.state, view.reason, view.problem) == (State.FAILED, "device_problem", "removed")


@pytest.mark.parametrize("arrives", [True, False])
async def test_speech_start_that_crosses_the_cut_is_not_lost(room: Room, arrives: bool) -> None:
    room.sound = noise(19.5, 20) + tone(32, 6000)
    room.late_events = True
    room.recognise.clear()
    room.talk.start()
    await room.run(28.5)
    if arrives:
        assert room.late == ["started"]
        room.leased.signal("started")
    room.recognise.set()
    await room.run(0.5)
    assert room.talk.state is State.CONFIRMING and room.talk.view().cut


async def test_empty_recognition_is_silence(room: Room) -> None:
    room.text = ""
    room.talk.start()
    await room.run(5)
    assert room.talk.state in (State.LISTENING, State.HEARING) and len(room.streams) == 2
    assert room.talk.view().problem is None


async def test_agent_that_never_becomes_ready_is_not_silence(room: Room) -> None:
    room.agent_start = 40
    room.talk.start()
    await room.run(29)
    assert room.talk.state is State.FAILED and room.streams == []


async def test_finish_button_and_discard(room: Room) -> None:
    room.sound = tone(20, 6000)
    room.talk.start()
    await room.run(1.5)
    room.talk.finish()
    await room.run(0.5)
    lease = room.leased.lease
    assert room.talk.state is State.CONFIRMING and lease is not None
    room.talk.discard()
    assert lease.phase == "cancelled" and lease.text is None
    await room.run(0.5)
    assert room.talk.state is State.HEARING and len(room.streams) == 2


async def test_key_interrupts_and_the_service_never_sees_two_sessions(room: Room) -> None:
    room.speak_forever = True
    room.talk.start()
    await room.run(4)
    turn = room.confirm()
    room.talk.reply_text(turn, "First. Second. ")
    await room.run(0.5)
    lease = room.leased.lease
    room.talk.interrupt()
    assert lease is not None and lease.phase == "cancelled"
    await room.run(0.5)
    assert room.spoken == ["First."] and room.talk.state is State.LISTENING


async def test_other_audio_session_blocks_the_start(room: Room) -> None:
    room.speak_forever = True
    other = room.voice.speak(room.owner, uuid4(), lambda: True, "Other chat")
    room.talk.start()
    await room.run(0.5)
    assert room.talk.state is State.FAILED and room.streams == []
    assert other.phase == "speaking"


async def test_unconfirmed_playback_stop_blocks_voice(room: Room) -> None:
    room.speak_error = VoiceQuarantine("unconfirmed")
    room.talk.start()
    await room.run(4)
    room.talk.reply_text(room.confirm(), "First. ")
    await room.run(0.5)
    assert room.talk.state is State.FAILED
    assert room.talk.view().reason == "cleanup_unconfirmed"
    with pytest.raises(VoiceError):
        room.talk.start()


@pytest.mark.parametrize(
    ("begins", "wait_seconds"),
    [(0, 20), (10, 20), (19, 20), (19.95, 20), (26.5, 28)],
    ids=["0", "10", "19", "end of the wait", "end of the lease"],
)
async def test_speech_that_starts_late_is_cut_not_lost(begins: float, wait_seconds: float) -> None:
    """A lease lasts 30 s from the request. The start of the agent also uses some of it."""
    with Database.open() as db:
        sound = noise(1, 20) * 30
        sound = sound[: round(begins * RATE) * 2] + tone(32, 6000)
        room = Room(db, sound, wait_seconds=wait_seconds)
        room.agent_start = 1.1
        began = room.time.now
        room.talk.start()
        await room.run(1.5)
        lease = room.leased.lease
        assert lease is not None
        deadline = lease.deadline
        assert deadline == began + 30
        while room.time.now < began + 27.5:
            await room.run(0.5)
            assert lease.deadline == deadline, "the lease was extended"
        await room.run(1)
        assert room.streams[0].closed == 1, "the recording must end 2 s before the lease"
        assert room.talk.state is State.CONFIRMING
        view = room.talk.view()
        assert view.transcript == "hello from the room" and view.cut
        spoken = room.audio_sizes[0] / (RATE * 2)
        assert spoken == pytest.approx(28 - 1.1 - begins, abs=0.5)
        await room.talk.close()
        await room.voice.close()
        assert room.capture.held_bytes == 0
