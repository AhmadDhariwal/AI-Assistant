"""Phase 5 conversation: states, stops, late results, two starts. Controlled clock."""

import asyncio
import tracemalloc
from collections.abc import AsyncIterator, Callable
from threading import Thread
from typing import Any
from uuid import uuid4

import pytest
from voice_advanced_support import (
    SECOND,
    FakeEars,
    FakePlayback,
    FakeStream,
    FakeTime,
    noise,
    silence,
    tone,
)

from ai_assistant.voice.advanced.collect import HandsFreeCapture
from ai_assistant.voice.advanced.conversation import (
    MAX_EMPTY,
    MAX_WAITING,
    AdvancedVoiceSettings,
    Conversation,
    Stop,
)
from ai_assistant.voice.advanced.detect import Heard, SpeechDetector
from ai_assistant.voice.advanced.devices import DeviceLost, DeviceProblem, Microphone
from ai_assistant.voice.advanced.machine import LIMITS, STOPS, Event, Machine, Refused, State
from ai_assistant.voice.advanced.reply import ReplySplitter
from ai_assistant.voice.contracts import MAX_PCM, VoiceError, VoiceQuarantine

ACTIVE = [state for state in State if state is not State.OFF]
STOP_NAMES: list[Stop] = [
    "stop",
    "emergency_stop",
    "session_ended",
    "chat_changed",
    "screen_locked",
]


class Setup:
    """One conversation with stand-ins, and a way into every state."""

    def __init__(self, **settings: Any) -> None:
        self.time = FakeTime()
        self.ears = FakeEars()
        self.playback = FakePlayback()
        self.microphone = Microphone("enrolled")
        self.live = True
        self.turn = uuid4()
        self.talk = Conversation(
            AdvancedVoiceSettings(**{"enabled": True, "continuous": True, **settings}),
            self.microphone,
            lambda: self.live,
            ears=self.ears,
            playback=self.playback,
            clock=self.time.clock,
            sleep=self.time.sleep,
        )

    async def speech(self, text: str, *, wait: bool = True) -> None:
        self.ears.heard("started")
        self.ears.heard("ended")
        assert self.ears.result is not None
        self.ears.result.set_result(text)
        if wait:
            await self.time.settle()

    async def go(self, state: State) -> None:
        """Leads there by ordinary events only."""
        talk = self.talk
        if state is State.OFF:
            return
        talk.start()
        await self.time.settle()
        if state is State.LISTENING:
            pass
        elif state is State.PAUSED:
            talk.pause()
        elif state is State.FAILED:
            assert self.ears.result is not None
            self.ears.result.set_exception(VoiceError("broken"))
        elif state is State.HEARING:
            self.ears.heard("started")
        elif state is State.RECOGNISING:
            self.ears.heard("started")
            self.ears.heard("ended")
        else:
            await self.speech("hello")
            if state is not State.CONFIRMING:
                talk.confirmed(self.turn)
            if state in (State.SPEAKING, State.INTERRUPTED):
                assert talk.reply_text(self.turn, "One. Two. Three. ")
                await self.time.settle()
            if state is State.INTERRUPTED:
                self.playback.cleanup = asyncio.Event()
                talk.stop_speaking()
        await self.time.settle()
        assert talk.state is state

    async def finish(self) -> None:
        """After every test: nothing runs and nothing is kept."""
        if self.playback.cleanup is not None:
            self.playback.cleanup.set()
        if self.ears.cleanup is not None:
            self.ears.cleanup.set()
        self.ears.ignore_cancel = False
        await self.talk.close()
        await self.time.settle()
        assert not self.talk.busy
        assert self.talk.state is State.OFF
        assert self.talk.view().transcript is None
        assert not self.talk._waiting
        assert (self.ears.active, self.playback.active) == (0, 0)
        assert [t for t in asyncio.all_tasks() if "advanced-voice" in t.get_name()] == []


Make = Callable[..., Setup]


@pytest.fixture
async def make() -> AsyncIterator[Make]:
    made: list[Setup] = []

    def build(**settings: Any) -> Setup:
        made.append(Setup(**settings))
        return made[-1]

    yield build
    for setup in made:
        await setup.finish()


# The table


def test_machine_refuses_everything_that_is_not_listed() -> None:
    allowed = {
        Event.START: {State.OFF, State.FAILED},
        Event.SPEECH_STARTED: {State.LISTENING},
        Event.SPEECH_DROPPED: {State.HEARING},
        Event.SPEECH_ENDED: {State.HEARING},
        Event.NOTHING_HEARD: {State.RECOGNISING},
        Event.TRANSCRIPT: {State.RECOGNISING},
        Event.CONFIRMED: {State.CONFIRMING},
        Event.REPLY_READY: {State.REPLYING},
        Event.ROUND_DONE: {State.REPLYING, State.SPEAKING},
        Event.INTERRUPT: {State.CONFIRMING, State.SPEAKING},
        Event.SILENCED: {State.INTERRUPTED},
        Event.RESUME: {State.PAUSED},
        Event.PAUSE: {
            State.LISTENING,
            State.HEARING,
            State.RECOGNISING,
            State.REPLYING,
            State.SPEAKING,
            State.INTERRUPTED,
        },
    }
    for state in State:
        for event in Event:
            machine = Machine()
            machine.state = state
            if event in STOPS:
                assert machine.handle(event) is State.OFF
            elif event in (Event.DEVICE_LOST, Event.FAIL):
                expected = State.OFF if state is State.OFF else State.FAILED
                assert machine.handle(event) is expected
            elif state in allowed[event]:
                machine.handle(event)
            else:
                with pytest.raises(Refused):
                    machine.handle(event)
                assert machine.state is state
    assert set(LIMITS) == set(ACTIVE)


# Defaults


async def test_everything_is_off_by_default() -> None:
    settings = AdvancedVoiceSettings()
    assert not settings.enabled and not settings.interrupt_by_key
    assert not settings.continuous and not settings.wake_word
    ears = FakeEars()
    talk = Conversation(settings, Microphone("enrolled"), lambda: True, ears=ears)
    with pytest.raises(VoiceError, match="unavailable"):
        talk.start()
    assert ears.calls == 0 and talk.state is State.OFF


async def test_missing_parts_are_unavailable() -> None:
    on = AdvancedVoiceSettings(enabled=True)
    with pytest.raises(VoiceError, match="unavailable"):
        Conversation(on, Microphone("enrolled"), lambda: True).start()
    wake = AdvancedVoiceSettings(enabled=True, wake_word=True)
    with pytest.raises(VoiceError, match="Wake word is unavailable"):
        Conversation(wake, Microphone("enrolled"), lambda: True, ears=FakeEars()).start()


@pytest.mark.parametrize(
    "values",
    [
        {"session_seconds": 601},
        {"session_seconds": 0},
        {"listen_seconds": 61},
        {"listen_seconds": 0},
    ],
)
def test_settings_are_bounded(values: dict[str, Any]) -> None:
    with pytest.raises(VoiceError):
        AdvancedVoiceSettings(**values)


# A normal conversation


async def test_two_rounds(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    assert s.talk.view().microphone_open
    s.ears.heard("started")
    assert s.talk.state is State.HEARING
    s.ears.heard("ended")
    s.ears.heard("closed")
    assert not s.talk.view().microphone_open and not s.talk.view().cut
    assert s.ears.result is not None
    s.ears.result.set_result("  hello   there ")
    await s.time.settle()
    assert s.talk.view().transcript == "hello there"
    assert "hello" not in repr(s.talk.view())
    s.talk.confirmed(s.turn)
    assert s.talk.state is State.REPLYING and s.talk.view().transcript is None
    s.playback.hold = False
    assert s.talk.reply_text(s.turn, "First. Sec")
    await s.time.settle()
    assert s.talk.state is State.SPEAKING and s.ears.active == 0
    assert s.talk.reply_text(s.turn, "ond.")
    assert s.talk.reply_done(s.turn)
    assert not s.talk.reply_text(s.turn, "too late. ")
    await s.time.advance(0.1)
    assert s.playback.spoken == ["First.", "Second."]
    assert s.talk.state is State.LISTENING and s.ears.calls == 2


async def test_one_round_only_without_continuous(make: Make) -> None:
    s = make(continuous=False)
    await s.go(State.REPLYING)
    s.playback.hold = False
    s.talk.reply_text(s.turn, "Done.")
    s.talk.reply_done(s.turn)
    await s.time.advance(0.1)
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "finished")
    assert s.ears.calls == 1


async def test_reply_with_nothing_to_speak(make: Make) -> None:
    s = make()
    await s.go(State.REPLYING)
    s.talk.reply_text(s.turn, "```\ncode\n```\n")
    s.talk.reply_done(s.turn)
    await s.time.settle()
    assert s.playback.spoken == [] and s.talk.state is State.LISTENING


async def test_very_long_reply_is_bounded(make: Make) -> None:
    s = make()
    await s.go(State.REPLYING)
    s.playback.hold = False
    s.talk.reply_text(s.turn, "Go on. " * 500 + "unfinished")
    assert len(s.talk._waiting) == MAX_WAITING
    assert s.talk.state is State.SPEAKING
    s.talk.reply_done(s.turn)
    await s.time.advance(1)
    assert len(s.playback.spoken) == MAX_WAITING
    # The note stays until the next message.
    assert s.talk.state is State.LISTENING and s.talk.view().rest_not_spoken


async def test_noise_does_not_extend_listening(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    for _ in range(12):
        s.ears.heard("started")
        await s.time.advance(3)
        s.ears.heard("dropped")
        assert s.talk.state is State.LISTENING
        await s.time.advance(2 if s.time.now < 1055 else 0)
        if s.time.now >= 1055:
            break
    await s.time.advance(6)
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "time_limit")


async def test_silent_windows_continue_until_the_limit(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    for calls in (2, 3):
        await s.time.advance(20)
        assert s.ears.result is not None
        s.ears.result.set_result("")
        await s.time.advance(0.1)
        assert s.talk.state is State.LISTENING and s.ears.calls == calls
    await s.time.advance(21)
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "time_limit")


async def test_empty_recognition_pauses_after_three(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    for _ in range(MAX_EMPTY):
        assert s.talk.state is State.LISTENING
        await s.speech("")
        await s.time.advance(0.1)
    assert s.talk.state is State.PAUSED and s.ears.calls == MAX_EMPTY
    s.talk.resume()
    await s.time.settle()
    assert s.ears.calls == MAX_EMPTY + 1
    await s.speech("")
    await s.time.advance(0.1)
    assert s.talk.state is State.LISTENING


async def test_empty_recognition_ends_a_single_round(make: Make) -> None:
    s = make(continuous=False)
    await s.go(State.LISTENING)
    await s.speech("")
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "nothing_heard")


async def test_finish_button_and_double_speech_ended(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    with pytest.raises(Refused):
        s.talk.finish()
    s.ears.heard("started")
    s.talk.finish()
    assert s.ears.finished is not None and s.ears.finished.is_set()
    assert s.talk.state is State.RECOGNISING
    for late in ("ended", "full", "started", "dropped", "nonsense"):
        s.ears.heard(late)  # type: ignore[arg-type]
        assert s.talk.state is State.RECOGNISING
    assert s.ears.result is not None
    s.ears.result.set_result("once")
    await s.time.settle()
    s.ears.heard("ended")
    assert s.talk.state is State.CONFIRMING and s.ears.calls == 1


@pytest.mark.parametrize("text", ["x" * 4001, "bad\x00text"])
async def test_invalid_transcript_fails(make: Make, text: str) -> None:
    s = make()
    await s.go(State.LISTENING)
    await s.speech(text)
    assert s.talk.state is State.FAILED and s.talk.view().transcript is None


async def test_text_without_a_speech_end_fails(make: Make) -> None:
    s = make()
    await s.go(State.HEARING)
    assert s.ears.result is not None
    s.ears.result.set_result("surprise")
    await s.time.settle()
    assert s.talk.state is State.FAILED


@pytest.mark.parametrize(
    "text",
    ["/task system_health", "approve", "yes, confirm the cost", "reset emergency stop", "send it"],
)
async def test_spoken_commands_are_only_text(make: Make, text: str) -> None:
    s = make()
    await s.go(State.LISTENING)
    await s.speech(text)
    await s.time.advance(60)
    assert s.talk.state is State.CONFIRMING and s.talk.view().transcript == text


# Stops


@pytest.mark.parametrize("why", STOP_NAMES)
@pytest.mark.parametrize("state", list(State))
async def test_stop_in_every_state_from_another_thread(make: Make, state: State, why: Stop) -> None:
    s = make()
    await s.go(state)
    calls, spoken = s.ears.calls, len(s.playback.spoken)
    thread = Thread(target=s.talk.end, args=(why,))
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    # At once, before the event loop has run again.
    assert s.talk.state is State.OFF
    assert s.talk.view().transcript is None and not s.talk._waiting
    if state is not State.OFF:
        assert s.talk.view().reason == why
        assert s.ears.released > 0
    if s.playback.cleanup is not None:
        s.playback.cleanup.set()
    await s.time.advance(700)
    assert s.talk.state is State.OFF
    assert (s.ears.calls, len(s.playback.spoken)) == (calls, spoken)
    assert not s.talk.busy


async def test_emergency_stop_between_two_events(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    # The transcript is already on its way when the stop comes.
    await s.speech("too late", wait=False)
    s.talk.end("emergency_stop")
    await s.time.settle()
    assert s.talk.state is State.OFF and s.talk.view().transcript is None

    s.talk.start()
    await s.time.settle()
    await s.speech("hello")
    s.talk.confirmed(s.turn)
    s.talk.reply_text(s.turn, "Never spoken. ")
    s.talk.end("emergency_stop")
    await s.time.settle()
    assert s.playback.spoken == []
    assert not s.talk.reply_text(s.turn, "More. ") and not s.talk.reply_done(s.turn)

    s.talk.start()
    s.talk.end("emergency_stop")
    calls = s.ears.calls
    await s.time.settle()
    assert s.ears.calls == calls


async def test_stop_between_two_sentences(make: Make) -> None:
    s = make()
    await s.go(State.SPEAKING)
    s.playback.go.set()
    s.talk.end("emergency_stop")
    await s.time.advance(1)
    assert s.playback.spoken == ["One."]


@pytest.mark.parametrize("state", ACTIVE)
async def test_ended_sign_in_is_noticed_without_an_event(make: Make, state: State) -> None:
    s = make()
    await s.go(state)
    s.live = False
    await s.time.advance(0.3)
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "no_longer_allowed")
    with pytest.raises(VoiceError):
        s.talk.start()
    s.live = True
    await s.time.advance(5)
    assert s.talk.state is State.OFF


async def test_broken_live_check_counts_as_signed_out(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)

    def broken() -> bool:
        raise OSError("database")

    s.talk._is_live = broken
    await s.time.advance(0.3)
    assert s.talk.state is State.OFF


# Device and other failures


@pytest.mark.parametrize("state", ACTIVE)
async def test_device_removed_in_every_state(make: Make, state: State) -> None:
    s = make()
    await s.go(state)
    calls = s.ears.calls
    thread = Thread(target=s.talk.device_lost, args=("removed",))
    thread.start()
    thread.join(5)
    view = s.talk.view()
    assert (view.state, view.problem, view.transcript) == (State.FAILED, "removed", None)
    if s.playback.cleanup is not None:
        s.playback.cleanup.set()
    await s.time.settle()
    with pytest.raises(DeviceLost):
        s.talk.start()
    s.microphone.present(["another"])
    with pytest.raises(DeviceLost):
        s.talk.start()
    s.microphone.present(["another", "enrolled"])
    await s.time.advance(10)
    assert s.ears.calls == calls and s.talk.state is State.FAILED
    s.talk.start()
    await s.time.settle()
    assert s.ears.calls == calls + 1 and s.talk.state is State.LISTENING


@pytest.mark.parametrize("cause", ["finished", "nothing_heard", "time_limit", "discarded"])
async def test_device_problem_wins_against_a_normal_end(make: Make, cause: str) -> None:
    """The problem arrives from another thread exactly between a decision and its effect."""
    s = make(continuous=False)
    states = {
        "finished": State.REPLYING,
        "nothing_heard": State.RECOGNISING,
        "time_limit": State.LISTENING,
        "discarded": State.CONFIRMING,
    }
    await s.go(states[cause])
    finish = s.talk._finish_with

    def late(*args: Any) -> None:
        thread = Thread(target=s.talk.device_lost, args=("removed",))
        thread.start()
        thread.join(5)
        finish(*args)

    s.talk._finish_with = late  # type: ignore[method-assign]
    if cause == "finished":
        s.talk.reply_done(s.turn)
    elif cause == "nothing_heard":
        assert s.ears.result is not None
        s.ears.result.set_result("")
    elif cause == "discarded":
        s.talk.discard()
    else:
        await s.time.advance(60)
    await s.time.settle()
    assert s.talk.state is State.FAILED
    assert (s.talk.view().reason, s.talk.view().problem) == ("device_problem", "removed")
    s.talk._finish_with = finish  # type: ignore[method-assign]


@pytest.mark.parametrize("part", ["feed", "finish"])
async def test_stop_never_waits_for_the_splitting(
    make: Make, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    s = make()
    await s.go(State.REPLYING)
    stopped: list[bool] = []

    def slow(*_: object) -> list[str]:
        thread = Thread(target=s.talk.end, args=("emergency_stop",))
        thread.start()
        thread.join(2)
        stopped.append(not thread.is_alive())
        return ["Too late."]

    monkeypatch.setattr(ReplySplitter, part, slow)
    if part == "feed":
        assert not s.talk.reply_text(s.turn, "word " * 1000)
    else:
        assert not s.talk.reply_done(s.turn)
    await s.time.settle()
    assert stopped == [True] and s.talk.state is State.OFF and s.playback.spoken == []
    assert s.talk.view().reason == "emergency_stop"


async def test_splitting_ends_when_the_rest_is_not_spoken(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = make()
    await s.go(State.REPLYING)
    calls: list[str] = []

    def feed(_: object, text: str) -> list[str]:
        calls.append(text)
        return ["One."] * 40

    monkeypatch.setattr(ReplySplitter, "feed", feed)
    assert s.talk.reply_text(s.turn, "word " * 10000)
    assert len(calls) == 2 and s.talk.view().rest_not_spoken


async def test_device_removed_while_off(make: Make) -> None:
    s = make()
    s.talk.device_lost("removed")
    assert s.talk.state is State.OFF and s.talk.view().problem == "removed"
    with pytest.raises(DeviceLost):
        s.talk.start()


async def test_busy_microphone_is_retried_only_by_the_owner(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    assert s.ears.result is not None
    s.ears.result.set_exception(DeviceLost("busy"))
    await s.time.settle()
    view = s.talk.view()
    assert (view.state, view.reason, view.problem) == (State.FAILED, "device_problem", "busy")
    await s.time.advance(30)
    assert s.ears.calls == 1
    s.talk.start()
    assert s.talk.view().problem is None


async def test_playback_error_fails(make: Make) -> None:
    s = make()
    await s.go(State.REPLYING)
    s.playback.error = VoiceError("no voice")
    s.talk.reply_text(s.turn, "One. Two. ")
    await s.time.settle()
    assert s.talk.state is State.FAILED and s.playback.spoken == ["One."]


async def test_unconfirmed_cleanup_blocks_every_new_start(make: Make) -> None:
    s = make()
    await s.go(State.RECOGNISING)
    s.ears.cleanup_error = VoiceQuarantine("unconfirmed")
    s.talk.end()
    await s.time.settle()
    with pytest.raises(VoiceQuarantine):
        s.talk.start()
    assert s.ears.calls == 1


# Time


@pytest.mark.parametrize("state", ACTIVE)
async def test_every_state_has_a_time_limit(make: Make, state: State) -> None:
    s = make()
    await s.go(state)
    seconds, target = LIMITS[state]
    await s.time.advance(seconds - 1)
    assert s.talk.state is state
    await s.time.advance(1.5)
    assert s.talk.state is target
    if state is not State.FAILED:
        assert s.talk.view().reason == "time_limit"


async def test_whole_conversation_has_a_time_limit(make: Make) -> None:
    s = make(session_seconds=600)
    await s.go(State.LISTENING)
    for _ in range(100):
        if s.talk.state is State.OFF:
            break
        await s.speech("again")
        s.talk.discard()
        await s.time.advance(10)
    assert s.talk.view().reason == "time_limit"
    assert 1600 <= s.time.now <= 1611


async def test_slow_recognition_and_its_late_result(make: Make) -> None:
    s = make()
    await s.go(State.RECOGNISING)
    s.ears.ignore_cancel = True
    await s.time.advance(26)
    assert s.talk.state is State.FAILED and s.talk.busy
    with pytest.raises(Refused, match="still ending"):
        s.talk.start()
    assert s.ears.result is not None
    s.ears.result.set_result("late text")
    await s.time.settle()
    assert s.talk.state is State.FAILED and s.talk.view().transcript is None
    s.talk.start()
    await s.time.settle()
    assert s.talk.state is State.LISTENING


async def test_late_result_after_cancel(make: Make) -> None:
    s = make()
    await s.go(State.RECOGNISING)
    s.ears.ignore_cancel = True
    s.talk.pause()
    await s.time.settle()
    with pytest.raises(Refused, match="still ending"):
        s.talk.resume()
    assert s.ears.result is not None
    s.ears.result.set_result("late text")
    await s.time.settle()
    assert s.talk.state is State.PAUSED and s.talk.view().transcript is None


# Two starts


@pytest.mark.parametrize("state", [state for state in ACTIVE if state is not State.FAILED])
async def test_second_start_is_refused(make: Make, state: State) -> None:
    s = make()
    await s.go(state)
    calls = s.ears.calls
    with pytest.raises(Refused):
        s.talk.start()
    await s.time.settle()
    assert s.talk.state is state and s.ears.calls == calls


async def test_two_starts_at_once(make: Make) -> None:
    s = make()

    async def start() -> None:
        s.talk.start()

    results = await asyncio.gather(start(), start(), return_exceptions=True)
    await s.time.settle()
    assert [type(result) for result in results] == [type(None), Refused]
    assert s.ears.calls == 1


# Interrupting


async def test_interrupting_is_off_by_default_but_stop_speaking_works(make: Make) -> None:
    s = make()
    await s.go(State.SPEAKING)
    with pytest.raises(Refused):
        s.talk.interrupt()
    s.ears.heard("started")
    assert s.talk.state is State.SPEAKING
    s.talk.stop_speaking()
    await s.time.settle()
    assert s.talk.state is State.PAUSED
    assert s.playback.spoken == ["One."] and s.ears.calls == 1


async def test_stop_speaking_ends_a_single_round(make: Make) -> None:
    s = make(continuous=False)
    await s.go(State.SPEAKING)
    s.talk.stop_speaking()
    await s.time.settle()
    assert (s.talk.state, s.talk.view().reason) == (State.OFF, "finished")


async def test_playback_that_does_not_stop_fails(make: Make) -> None:
    s = make(interrupt_by_key=True)
    await s.go(State.SPEAKING)
    s.playback.cleanup = asyncio.Event()
    s.talk.interrupt()
    await s.time.advance(3.5)
    assert s.talk.state is State.FAILED
    with pytest.raises(Refused, match="still ending"):
        s.talk.start()


async def test_key_interrupts_and_the_microphone_waits_for_silence(make: Make) -> None:
    s = make(interrupt_by_key=True)
    await s.go(State.SPEAKING)
    s.playback.cleanup = asyncio.Event()
    s.talk.interrupt()
    await s.time.settle()
    assert s.talk.state is State.INTERRUPTED and s.ears.calls == 1
    assert not s.talk.reply_text(s.turn, "Rest of the old reply. ")
    s.playback.cleanup.set()
    await s.time.settle()
    assert s.talk.state is State.LISTENING and s.ears.calls == 2
    assert s.playback.spoken == ["One."]


# What the owner sees


async def test_gap_between_recordings_is_shown_as_not_listening(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    assert s.talk.view().microphone_open
    assert s.ears.result is not None
    s.ears.result.set_result("")
    await s.time.settle()
    # Still in the listening state, but nothing is recorded.
    assert s.talk.state is State.LISTENING and not s.talk.view().microphone_open
    await s.time.advance(0.1)
    assert s.ears.calls == 2 and s.talk.view().microphone_open


async def test_microphone_stays_shown_until_it_is_really_closed(make: Make) -> None:
    s = make()
    await s.go(State.LISTENING)
    s.ears.cleanup = asyncio.Event()
    s.talk.end("emergency_stop")
    await s.time.settle()
    assert s.talk.state is State.OFF and s.talk.view().microphone_open
    s.ears.cleanup.set()
    await s.time.settle()
    assert not s.talk.view().microphone_open


async def test_owner_is_told_that_a_recording_was_cut(make: Make) -> None:
    s = make()
    await s.go(State.HEARING)
    s.ears.heard("full")
    assert s.ears.result is not None
    s.ears.result.set_result("the first part")
    await s.time.settle()
    assert s.talk.view().cut and s.talk.state is State.CONFIRMING
    s.talk.confirmed(s.turn)
    assert not s.talk.view().cut


# Confirming


async def test_discard_deletes_the_text(make: Make) -> None:
    s = make()
    await s.go(State.CONFIRMING)
    s.talk.discard()
    await s.time.settle()
    assert s.talk.state is State.LISTENING and s.talk.view().transcript is None
    with pytest.raises(Refused):
        s.talk.confirmed(s.turn)
    single = make(continuous=False)
    await single.go(State.CONFIRMING)
    single.talk.discard()
    assert (single.talk.state, single.talk.view().reason) == (State.OFF, "discarded")


# One hour with the real detector and collector


async def test_memory_stays_bounded_in_a_simulated_hour() -> None:
    time = FakeTime(turns=6)
    speech = noise(0.5, 20) + tone(1.5, 6000) + silence(1.5)
    streams: list[FakeStream] = []

    class Agent:
        """What the desktop agent will do: record, recognise, delete. Text leaves, audio stays."""

        def __init__(self) -> None:
            self.report: Callable[[Heard], None] = lambda _: None
            self.capture = HandsFreeCapture(
                self.open,
                lambda: None,
                lambda heard: self.report(heard),
                SpeechDetector(),
                poll_seconds=0.1,
                clock=time.clock,
                sleep=time.sleep,
            )

        def open(self) -> FakeStream:
            streams[:] = [FakeStream(time, speech)]
            return streams[0]

        async def listen(self, finished: asyncio.Event, heard: Callable[[Heard], None]) -> str:
            self.report = heard
            audio = await self.capture.capture(finished, lambda: None)
            assert SECOND < len(audio.data) < 4 * SECOND
            await time.sleep(4)
            return "hello"

        def release(self) -> None:
            pass

        def watch(self, lost: Callable[[DeviceProblem], None]) -> None:
            pass

    class Speaker:
        async def speak(self, text: str) -> None:
            await time.sleep(6)

    agent = Agent()
    talk = Conversation(
        AdvancedVoiceSettings(enabled=True, continuous=True),
        Microphone("enrolled"),
        lambda: True,
        ears=agent,
        playback=Speaker(),
        clock=time.clock,
        sleep=time.sleep,
    )
    rounds = held = sessions = 0
    turn = uuid4()
    try:
        while time.now < 4600:
            if talk.state is State.OFF:
                # Ten minutes are over. Only the owner starts the next conversation.
                talk.start()
                sessions += 1
            if time.now >= 4300 and not tracemalloc.is_tracing():
                # Every allocation of the last five minutes. One kept recording is 100 KB.
                tracemalloc.start()
            await time.advance(1)
            held = max(held, agent.capture.held_bytes)
            if talk.state is State.CONFIRMING:
                await time.advance(8)
                if talk.state is not State.CONFIRMING:
                    continue
                turn = uuid4()
                talk.confirmed(turn)
                talk.reply_text(turn, "A sentence. " * 3 + "\n")
                talk.reply_done(turn)
                rounds += 1
        after, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert sessions == 6
    assert rounds > 80
    assert 0 < held <= MAX_PCM + SECOND
    assert peak < 4 * 1024 * 1024
    assert after < 256 * 1024
    await talk.close()
    await time.settle()
    assert not talk.busy and agent.capture.held_bytes == 0
    assert len(asyncio.all_tasks()) == 1
