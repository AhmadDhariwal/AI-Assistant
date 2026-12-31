"""Phase 5 speech detection, recording, microphone state. Synthetic sound proves logic only."""

import asyncio
from collections.abc import Callable

import pytest
from voice_advanced_support import (
    SECOND,
    FakeStream,
    FakeTime,
    frames,
    mix,
    noise,
    silence,
    tone,
)

from ai_assistant.voice.advanced.collect import (
    LEAD_BYTES,
    HandsFreeCapture,
    ReportingTranscriber,
    UtteranceCollector,
)
from ai_assistant.voice.advanced.detect import DetectorSettings, Heard, SpeechDetector
from ai_assistant.voice.advanced.devices import DeviceLost, DeviceProblem, Microphone
from ai_assistant.voice.advanced.wake import require_no_wake_word
from ai_assistant.voice.contracts import MAX_PCM, PCM, VoiceError, VoiceQuarantine


def heard(sound: bytes, settings: DetectorSettings | None = None) -> list[Heard]:
    detector = SpeechDetector(settings)
    return [signal for frame in frames(sound) if (signal := detector.feed(frame)) is not None]


@pytest.mark.parametrize(
    ("sound", "expected"),
    [
        pytest.param(silence(5), [], id="digital silence"),
        pytest.param(noise(5, 30), [], id="quiet room"),
        pytest.param(tone(3, 20, offset=4000), [], id="quiet with DC offset"),
        pytest.param(silence(1) + noise(0.06, 9000) + silence(2), [], id="click"),
        pytest.param(
            silence(1) + noise(0.16, 9000) + silence(2), ["started", "dropped"], id="bang"
        ),
        pytest.param(
            noise(1, 20) + tone(1.5, 420) + noise(2, 20), ["started", "ended"], id="quiet speech"
        ),
        pytest.param(tone(1, 6000) + silence(1), ["started", "ended"], id="speech at once"),
        pytest.param(
            silence(0.5) + (tone(1, 6000) + silence(0.5)) * 3 + silence(1),
            ["started", "ended"],
            id="speech with pauses",
        ),
        pytest.param(
            (tone(1, 6000) + silence(1.2)) * 2,
            ["started", "ended"] * 2,
            id="two utterances",
        ),
        pytest.param(
            noise(1, 200) + mix(tone(2, 9000), noise(2, 200, 2)) + noise(2, 200, 3),
            ["started", "ended"],
            id="speech over noise",
        ),
    ],
)
def test_detector(sound: bytes, expected: list[Heard]) -> None:
    assert heard(sound) == expected


def test_steady_noise_is_learned_and_never_becomes_an_utterance() -> None:
    fan = noise(12, 600)
    assert heard(fan) == ["started", "dropped"]
    loud_over_fan = fan + mix(tone(1.5, 15000), noise(1.5, 600, 2)) + noise(2, 600, 3)
    assert heard(loud_over_fan) == ["started", "dropped", "started", "ended"]


def test_noise_level_and_pause_length_are_adjustable() -> None:
    quiet = noise(1, 20) + tone(1.5, 420) + noise(2, 20)
    assert heard(quiet, DetectorSettings(noise_level=2000)) == []
    gap = tone(1, 6000) + silence(0.6) + tone(1, 6000) + silence(3.2)
    assert heard(gap, DetectorSettings(pause_ms=300)) == ["started", "ended"] * 2
    assert heard(gap, DetectorSettings(pause_ms=3000)) == ["started", "ended"]


@pytest.mark.parametrize(
    "values", [{"noise_level": 0}, {"noise_level": 9000}, {"pause_ms": 100}, {"pause_ms": 9000}]
)
def test_detector_settings_are_bounded(values: dict[str, int]) -> None:
    with pytest.raises(VoiceError):
        DetectorSettings(**values)


@pytest.mark.parametrize("size", [0, 2, 639, 642, 1280])
def test_detector_refuses_other_frame_sizes(size: int) -> None:
    with pytest.raises(VoiceError):
        SpeechDetector().feed(bytes(size))


def test_collector_has_a_fixed_limit_and_clears() -> None:
    collector = UtteranceCollector(LEAD_BYTES + 1000)
    for _ in range(100):
        collector.lead(b"\x01\x00" * 320)
        assert len(collector) <= LEAD_BYTES
    assert collector.add(b"\x02\x00" * 320)
    assert not collector.add(b"\x03\x00" * 320)
    assert not collector.add(b"\x03\x00" * 320)
    assert len(collector) == LEAD_BYTES + 1000
    assert len(collector.take().data) == LEAD_BYTES + 1000
    assert len(collector) == 0
    with pytest.raises(VoiceError):
        collector.take()
    for limit in (0, LEAD_BYTES, LEAD_BYTES + 3, MAX_PCM + 2):
        with pytest.raises(VoiceError):
            UtteranceCollector(limit)


class Recording:
    def __init__(
        self, sound: bytes, *, stalls: bool = False, packet: int = 0, **limits: float
    ) -> None:
        self.time = FakeTime()
        self.stream = FakeStream(self.time, sound, stalls=stalls, packet=packet)
        self.signals: list[Heard | DeviceProblem] = []
        self.locked = False
        self.finished = asyncio.Event()
        self.ready = 0
        self.capture = HandsFreeCapture(
            self._open,
            self._session,
            self.signals.append,
            SpeechDetector(),
            clock=self.time.clock,
            sleep=self.time.sleep,
            **limits,  # type: ignore[arg-type]
        )
        self.most = 0

    def _open(self) -> FakeStream:
        if self.stream.fail_on == "open":
            raise self.stream.error
        return self.stream

    def _session(self) -> None:
        if self.locked:
            raise VoiceError("Interactive session is locked.")

    def _ready(self) -> None:
        self.ready += 1

    async def run(self, seconds: float, during: Callable[["Recording"], None] | None = None) -> PCM:
        task = asyncio.create_task(self.capture.capture(self.finished, self._ready))
        try:
            for step in range(round(seconds / 0.1)):
                if task.done():
                    break
                if step == 5 and during is not None:
                    during(self)
                await self.time.advance(0.1)
                self.most = max(self.most, self.capture.held_bytes)
            assert task.done(), "recording did not end"
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            assert self.capture.held_bytes == 0
            assert len(asyncio.all_tasks()) == 1


async def test_recording_ends_with_the_pause_and_keeps_the_start() -> None:
    speech = tone(1.5, 6000)
    recording = Recording(silence(2) + speech + silence(3))
    audio = await recording.run(10)
    assert recording.signals == ["open", "started", "ended", "closed"]
    assert (recording.ready, recording.stream.closed) == (1, 1)
    assert speech in audio.data
    assert len(audio.data) <= len(speech) + LEAD_BYTES + SECOND
    # The same object can record again.
    assert recording.capture.held_bytes == 0


async def test_thirty_seconds_without_a_pause_are_cut_at_the_fixed_limit() -> None:
    recording = Recording(tone(34, 6000), window_seconds=60)
    audio = await recording.run(40)
    assert len(audio.data) == MAX_PCM
    assert recording.signals == ["open", "started", "full", "closed"]
    assert recording.most <= MAX_PCM + SECOND


async def test_recording_is_cut_before_the_existing_lease_would_expire() -> None:
    recording = Recording(silence(15) + tone(20, 6000))
    audio = await recording.run(31)
    assert recording.signals == ["open", "started", "full", "closed"]
    assert 12.5 * SECOND < len(audio.data) < 14 * SECOND
    assert recording.time.now < 1000 + 28.5


async def test_nobody_speaks() -> None:
    recording = Recording(noise(3, 20))
    with pytest.raises(VoiceError, match="No speech recognized"):
        await recording.run(25)
    assert recording.signals == ["open", "silence", "closed"]
    assert recording.most <= LEAD_BYTES + SECOND
    assert recording.stream.closed == 1


@pytest.mark.parametrize("speaking", [True, False])
async def test_finish_button(speaking: bool) -> None:
    recording = Recording(tone(5, 6000) if speaking else noise(5, 20))
    if speaking:
        audio = await recording.run(3, lambda r: r.finished.set())
        assert SECOND // 3 < len(audio.data) < SECOND
    else:
        with pytest.raises(VoiceError, match="No speech recognized"):
            await recording.run(3, lambda r: r.finished.set())


@pytest.mark.parametrize("step", ["open", "start", "read"])
@pytest.mark.parametrize("error", [VoiceError("WASAPI endpoint unavailable."), OSError("gone")])
async def test_microphone_errors_become_a_device_problem(step: str, error: Exception) -> None:
    recording = Recording(tone(5, 6000))

    def fail(r: Recording) -> None:
        r.stream.fail_on, r.stream.error = step, error

    if step != "read":
        fail(recording)
    with pytest.raises(DeviceLost) as caught:
        await recording.run(3, fail)
    assert caught.value.problem == "unavailable"
    assert "unavailable" in recording.signals and "silence" not in recording.signals
    assert recording.stream.closed == (0 if step == "open" else 1)


async def test_silent_driver_is_reported_as_stalled() -> None:
    recording = Recording(tone(1, 6000), stalls=True)
    with pytest.raises(DeviceLost) as caught:
        await recording.run(5)
    assert caught.value.problem == "stalled"


async def test_no_audio_is_lost_with_small_packets_and_the_slow_windows_timer() -> None:
    speech = tone(3, 6000)
    # Windows wakes a sleeper only about every 16 ms, and gives 10 ms of sound per read.
    recording = Recording(noise(1, 20) + speech + noise(3, 20), packet=320, poll_seconds=0.016)
    audio = await recording.run(8)
    assert recording.stream.lost == 0
    assert speech in audio.data


async def test_microphone_that_opened_just_now_is_not_called_muted() -> None:
    recording = Recording(silence(5))
    with pytest.raises(VoiceError) as caught:
        await recording.run(3, lambda r: r.finished.set())
    assert not isinstance(caught.value, DeviceLost)
    assert "muted" not in recording.signals


async def test_unknown_close_error_is_not_silence() -> None:
    recording = Recording(noise(3, 20))
    recording.stream.fail_on, recording.stream.error = "close", OSError("unknown")
    with pytest.raises(VoiceQuarantine):
        await recording.run(25)
    assert "closed" not in recording.signals


async def test_muted_microphone_is_not_silence() -> None:
    muted = Recording(silence(3))
    with pytest.raises(DeviceLost) as caught:
        await muted.run(25)
    assert caught.value.problem == "muted"
    assert muted.signals == ["open", "muted", "closed"]


async def test_speech_that_begins_as_the_wait_ends_is_kept() -> None:
    recording = Recording(noise(19.96, 20) + tone(2, 6000) + noise(2, 20))
    await recording.run(25)
    assert recording.signals == ["open", "started", "ended", "closed"]


async def test_empty_recognition_is_reported_and_other_errors_are_not() -> None:
    class Recogniser:
        result: str | Exception = "words"

        async def transcribe(self, audio: PCM) -> str:
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    signals: list[Heard] = []
    inner = Recogniser()
    reporting = ReportingTranscriber(inner, signals.append)
    audio = PCM(bytes(2))
    assert await reporting.transcribe(audio) == "words" and signals == []
    inner.result = VoiceError("Speech process failed.")
    with pytest.raises(VoiceError):
        await reporting.transcribe(audio)
    assert signals == []
    inner.result = VoiceError("No speech recognized.")
    with pytest.raises(VoiceError):
        await reporting.transcribe(audio)
    inner.result = " "
    await reporting.transcribe(audio)
    assert signals == ["empty", "empty"]


async def test_locked_screen_ends_the_recording() -> None:
    recording = Recording(tone(5, 6000))

    def lock(r: Recording) -> None:
        r.locked = True

    with pytest.raises(VoiceError, match="locked"):
        await recording.run(3, lock)
    assert recording.stream.closed == 1


async def test_locked_screen_before_start_opens_nothing() -> None:
    recording = Recording(tone(5, 6000))
    recording.locked = True
    with pytest.raises(VoiceError, match="locked"):
        await recording.run(3)
    assert (recording.ready, recording.stream.closed) == (0, 0)


async def test_cancel_and_unconfirmed_close_leave_no_audio() -> None:
    recording = Recording(tone(5, 6000))
    task = asyncio.create_task(recording.capture.capture(recording.finished, lambda: None))
    await recording.time.advance(1)
    assert recording.capture.held_bytes > 0
    with pytest.raises(VoiceError, match="already active"):
        await recording.capture.capture(asyncio.Event(), lambda: None)
    recording.stream.fail_on = "close"
    recording.stream.error = VoiceQuarantine("Capture stop unconfirmed.")
    task.cancel()
    result = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(result, VoiceQuarantine)
    assert recording.capture.held_bytes == 0


@pytest.mark.parametrize(
    "limits",
    [{"wait_seconds": 0}, {"wait_seconds": 40}, {"window_seconds": 100}, {"poll_seconds": 0}],
)
def test_recording_limits_are_bounded(limits: dict[str, float]) -> None:
    with pytest.raises(VoiceError):
        Recording(b"", **limits)


@pytest.mark.parametrize("problem", ["busy", "stalled", "muted", "unavailable"])
def test_microphone_can_be_tried_again_by_an_explicit_start(problem: DeviceProblem) -> None:
    microphone = Microphone("enrolled")
    microphone.lost(problem)
    assert microphone.problem == problem
    microphone.require()
    assert microphone.problem is None


def test_removed_microphone_is_never_replaced() -> None:
    microphone = Microphone("enrolled")
    microphone.present(["enrolled", "other"])
    microphone.require()
    microphone.present(["other"])
    with pytest.raises(DeviceLost) as caught:
        microphone.require()
    assert "enrolled" not in str(caught.value)
    microphone.present(["other", "another"])
    assert microphone.problem == "removed"
    microphone.present(["enrolled"])
    microphone.require()


def test_changed_microphone_needs_a_new_enrollment() -> None:
    microphone = Microphone("enrolled")
    microphone.lost("changed")
    microphone.lost("busy")
    microphone.present(["enrolled"])
    with pytest.raises(DeviceLost):
        microphone.require()
    assert microphone.problem == "changed"
    with pytest.raises(VoiceError):
        Microphone("")


def test_wake_word_is_unavailable() -> None:
    require_no_wake_word(False)
    with pytest.raises(VoiceError, match="unavailable"):
        require_no_wake_word(True)
