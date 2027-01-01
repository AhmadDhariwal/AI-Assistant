"""Runs one spoken conversation in the core. It receives text and small events, never audio.

``end`` and ``device_lost`` are safe from any thread. Everything else belongs to the event loop.
No outside function is called while the lock is held, so a caller may hold the execution gate.
"""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from threading import RLock
from time import monotonic
from typing import Literal, Protocol
from uuid import UUID

from ai_assistant.voice.advanced.detect import Heard
from ai_assistant.voice.advanced.devices import DeviceLost, DeviceProblem, Microphone
from ai_assistant.voice.advanced.machine import LIMITS, Event, Machine, Refused, State
from ai_assistant.voice.advanced.reply import STEP, ReplySplitter
from ai_assistant.voice.advanced.wake import require_no_wake_word
from ai_assistant.voice.contracts import Playback, VoiceError, VoiceQuarantine, transcript

MAX_WAITING = 64
MAX_EMPTY = 3
_WATCH_SECONDS = 0.25
_RETRY_SECONDS = 0.05

Stop = Literal["stop", "emergency_stop", "session_ended", "chat_changed", "screen_locked"]
Reason = (
    Stop
    | Literal[
        "finished",
        "discarded",
        "nothing_heard",
        "time_limit",
        "no_longer_allowed",
        "device_problem",
        "failed",
        "cleanup_unconfirmed",
    ]
)

_HEARD: dict[str, Event] = {
    "started": Event.SPEECH_STARTED,
    "dropped": Event.SPEECH_DROPPED,
    "ended": Event.SPEECH_ENDED,
    "full": Event.SPEECH_ENDED,
}


@dataclass(frozen=True, slots=True)
class AdvancedVoiceSettings:
    """Off by default. A transcript is always confirmed by hand, so there is no setting for it."""

    enabled: bool = False
    interrupt_by_key: bool = False
    continuous: bool = False
    wake_word: bool = False
    listen_seconds: float = 60
    session_seconds: float = 600

    def __post_init__(self) -> None:
        if not 5 <= self.listen_seconds <= 60 or not 30 <= self.session_seconds <= 600:
            raise VoiceError("Invalid advanced voice settings.")


@dataclass(frozen=True, slots=True)
class View:
    state: State
    microphone_open: bool  # as reported by the agent. False while listening is the gap.
    transcript: str | None = field(repr=False)
    reason: Reason | None
    problem: DeviceProblem | None
    seconds_left: float
    cut: bool  # the recording was ended by its time limit
    rest_not_spoken: bool


class Ears(Protocol):
    async def listen(self, finished: asyncio.Event, heard: Callable[[Heard], None]) -> str:
        """Record and recognise one utterance. An empty text means that nothing was said."""

    def release(self) -> None:
        """Drop everything that is held or running. Any thread. Must not block."""

    def watch(self, lost: Callable[[DeviceProblem], None]) -> None:
        """Where to report a device problem at any time, also outside a recording."""


class Conversation:
    """``live`` is true only while the owner is signed in, in this chat, unlocked, not stopped."""

    def __init__(
        self,
        settings: AdvancedVoiceSettings,
        microphone: Microphone,
        live: Callable[[], bool],
        *,
        ears: Ears | None = None,
        playback: Playback | None = None,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._microphone = microphone
        self._is_live = live
        self._ears = ears
        self._playback = playback
        self._clock = clock
        self._sleep = sleep
        self._lock = RLock()
        self._machine = Machine()
        self._run = 0  # raised by every stop, so that late results are ignored
        self._work: set[asyncio.Task[None]] = set()
        self._ending: set[asyncio.Task[None]] = set()
        self._watcher: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._quarantined = False
        self._microphone_open = False
        self._reason: Reason | None = None
        self._deadline = self._listen_until = self._ends = 0.0
        self._empty = 0
        self._listen_next = False
        self._rest_not_spoken = False
        self._forget()
        if ears is not None:
            ears.watch(self.device_lost)

    def _forget(self) -> None:
        self._text: str | None = None
        self._finished: asyncio.Event | None = None
        self._turn: UUID | None = None
        self._splitter = ReplySplitter()
        self._waiting: deque[str] = deque()
        self._reply_complete = False
        self._cut = False

    # Reading

    @property
    def state(self) -> State:
        return self._machine.state

    @property
    def busy(self) -> bool:
        """True while a job, also a cancelled one, has not ended."""
        with self._lock:
            return bool(self._work or self._ending)

    def view(self) -> View:
        with self._lock:
            state, now = self._machine.state, self._clock()
            return View(
                state=state,
                microphone_open=self._microphone_open,
                transcript=self._text,
                reason=self._reason,
                problem=self._microphone.problem,
                seconds_left=0.0
                if state is State.OFF
                else max(0.0, min(self._deadline, self._ends) - now),
                cut=self._cut,
                rest_not_spoken=self._rest_not_spoken,
            )

    # Owner actions

    def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._admit()
        with self._lock:
            self._require_quiet()
            if self._machine.state not in (State.OFF, State.FAILED):
                raise Refused("A voice conversation is already active.")
            self._microphone.require()
            self._loop = loop
            self._stop_watcher()
            self._reset_run()
            self._reason = None
            self._rest_not_spoken = False
            self._empty = 0
            self._ends = self._clock() + self._settings.session_seconds
            self._listen_from(Event.START)
            self._watcher = loop.create_task(self._watch(), name="advanced-voice-watch")

    def finish(self) -> None:
        """The owner pressed finish instead of making a pause."""
        with self._lock:
            self._handle(Event.SPEECH_ENDED)
            if self._finished is not None:
                self._finished.set()

    def pause(self) -> None:
        with self._lock:
            if self._machine.state is State.INTERRUPTED:
                raise Refused("Playback is still stopping.")
            self._handle(Event.PAUSE)
            self._reset_run()
        self._release()

    def resume(self) -> None:
        self._admit()
        with self._lock:
            self._require_quiet()
            if self._machine.state is not State.PAUSED:
                raise Refused("Voice is not paused.")
            self._microphone.require()
            self._empty = 0
            self._listen_from(Event.RESUME)

    def discard(self) -> None:
        with self._lock:
            if self._machine.state is not State.CONFIRMING:
                raise Refused("No transcript is waiting.")
            again, run = self._settings.continuous, self._run
            if again:
                self._begin_silence(listen=True)
        if not again:
            self._finish_with("discarded", run)
            return
        self._release()
        self._when_quiet()

    def confirmed(self, turn: UUID) -> None:
        """The owner's confirmation was accepted by the existing chat route."""
        with self._lock:
            self._handle(Event.CONFIRMED)
            self._forget()
            self._rest_not_spoken = False
            self._turn = turn

    def interrupt(self) -> None:
        """The owner pressed the key: stop speaking, then listen."""
        if not self._settings.interrupt_by_key:
            raise Refused("Interrupting is switched off.")
        self._silence(listen=True)

    def stop_speaking(self) -> None:
        """Always available, as today. It does not open the microphone."""
        self._silence(listen=False)

    # Reply of the confirmed message

    def reply_text(self, turn: UUID, text: str) -> bool:
        """False if this reply is not, or no longer, the one to speak."""
        for at in range(0, len(text) or 1, STEP):
            with self._lock:
                if not self._expects(turn):
                    return False
                if self._playback is None or self._rest_not_spoken:
                    return True
                splitter = self._splitter
            # Without the lock, so that a stop never waits for this work.
            sentences = splitter.feed(text[at : at + STEP])
            with self._lock:
                if splitter is not self._splitter:
                    return False  # Stopped in the meantime.
                self._queue(sentences)
        return True

    def reply_done(self, turn: UUID) -> bool:
        with self._lock:
            if not self._expects(turn):
                return False
            splitter = self._splitter
        sentences = splitter.finish()
        with self._lock:
            if splitter is not self._splitter:
                return False
            if self._playback is not None:
                self._queue(sentences)
                self._rest_not_spoken |= splitter.rest_hidden
            self._reply_complete = True
            run = self._run
            speaking = self._machine.state is State.SPEAKING
        if not speaking:
            self._round_done(run)
        return True

    # Stops, from any thread

    def end(self, why: Stop = "stop") -> None:
        self._stop(Event(why), why)

    def device_lost(self, problem: DeviceProblem) -> None:
        self._microphone.lost(problem)
        self._fail("device_problem", Event.DEVICE_LOST)

    async def close(self) -> None:
        self.end()
        with self._lock:
            tasks = [*self._work, *self._ending]
            if self._watcher is not None:
                tasks.append(self._watcher)
        await asyncio.gather(*tasks, return_exceptions=True)

    def expire(self) -> None:
        """Apply the time limits and the live check. Also runs four times a second by itself."""
        if self._machine.state is State.OFF:
            return
        if not self._live():
            return
        with self._lock:
            state, now = self._machine.state, self._clock()
            if state is State.OFF or now < min(self._deadline, self._ends):
                return
            run = self._run
            to_off = now >= self._ends or LIMITS[state][1] is State.OFF
        if to_off:
            self._finish_with("time_limit", run)
        else:
            self._fail("time_limit", run=run)

    # Inner part. Methods that say so need the lock.

    def _admit(self) -> None:
        if not self._settings.enabled or self._ears is None:
            raise VoiceError("Advanced voice is unavailable.")
        require_no_wake_word(self._settings.wake_word)
        if not self._live():
            raise VoiceError("Voice session unavailable.")

    def _require_quiet(self) -> None:
        if self._quarantined:
            raise VoiceQuarantine("Voice cleanup was not confirmed. Restart the program.")
        if self._work or self._ending:
            raise Refused("The previous audio job is still ending.")

    def _live(self) -> bool:
        try:
            live = self._is_live()
        except Exception:  # Unknown is treated as signed out.
            live = False
        if not live:
            self._stop(Event.SESSION_ENDED, "no_longer_allowed")
        return live

    def _handle(self, event: Event) -> None:
        """Needs the lock."""
        before = self._machine.state
        state = self._machine.handle(event)
        if state is State.LISTENING:
            self._deadline = self._listen_until
        elif state is not before and state is not State.OFF:
            self._deadline = self._clock() + LIMITS[state][0]

    def _listen_from(self, event: Event) -> None:
        """Needs the lock and the event loop."""
        self._listen_until = self._clock() + self._settings.listen_seconds
        self._handle(event)
        self._forget()
        self._spawn(self._listen(self._run), "advanced-voice-listen")

    def _spawn(self, job: Coroutine[None, None, None], name: str) -> None:
        """Needs the lock and the event loop."""
        assert self._loop is not None
        task = self._loop.create_task(job, name=name)
        self._work.add(task)
        task.add_done_callback(partial(self._job_done, self._run))

    def _reset_run(self) -> None:
        """Needs the lock. Forgets all text and cancels every job exactly once."""
        self._run += 1
        self._forget()
        for task in self._work:
            self._cancel_task(task)
        self._ending |= self._work
        self._work.clear()

    def _cancel_task(self, task: asyncio.Task[None]) -> None:
        try:
            if task is asyncio.current_task():
                return  # It is the caller and returns by itself.
        except RuntimeError:
            pass  # Called from another thread.
        if self._loop is not None:
            with suppress(RuntimeError):  # The loop is already closed.
                self._loop.call_soon_threadsafe(task.cancel)

    def _stop_watcher(self) -> None:
        if self._watcher is not None:
            self._cancel_task(self._watcher)
            self._watcher = None

    def _release(self) -> None:
        if self._ears is not None:
            self._ears.release()

    def _finish_with(self, reason: Reason, run: int) -> None:
        self._stop(Event.STOP, reason, run)

    def _stop(self, event: Event, reason: Reason, run: int | None = None) -> None:
        """With ``run``: only if nothing else, such as a device problem, came first."""
        with self._lock:
            if run is not None and run != self._run:
                return
            if self._machine.state is not State.OFF:
                self._reason = reason
            self._handle(event)
            self._reset_run()
            self._stop_watcher()
        self._release()

    def _fail(self, reason: Reason, event: Event = Event.FAIL, run: int | None = None) -> None:
        with self._lock:
            if run is not None and run != self._run:
                return
            if self._machine.state is not State.OFF:
                self._reason = reason
            self._handle(event)
            self._reset_run()
        self._release()

    def _job_done(self, run: int, task: asyncio.Task[None]) -> None:
        with self._lock:
            self._work.discard(task)
            self._ending.discard(task)
        error = None if task.cancelled() else task.exception()
        if not isinstance(error, VoiceQuarantine) and not self.busy:
            self._microphone_open = False
        if isinstance(error, VoiceQuarantine):
            self._quarantined = True
            self._fail("cleanup_unconfirmed")
        elif isinstance(error, DeviceLost):
            self._microphone.lost(error.problem)
            self._fail("device_problem", Event.DEVICE_LOST, run)
        elif error is not None or task.cancelled():
            self._fail("failed", run=run)
        self._when_quiet()

    async def _watch(self) -> None:
        while self._machine.state is not State.OFF:
            await self._sleep(_WATCH_SECONDS)
            self.expire()

    # Listening

    def _on_heard(self, run: int, heard: Heard) -> None:
        with self._lock:
            if heard in ("open", "closed"):
                # Also after a stop: it stays "on" until the agent has really closed it.
                self._microphone_open = heard == "open"
            event = _HEARD.get(heard)
            if run == self._run and event is not None:
                with suppress(Refused):  # For example a second "ended". Nothing changes.
                    self._handle(event)
                    self._cut = heard == "full"

    async def _listen(self, run: int) -> None:
        assert self._ears is not None
        while True:
            finished = asyncio.Event()
            if not self._live():
                return
            with self._lock:
                if run != self._run:
                    return
                self._finished = finished
            text = await self._ears.listen(finished, partial(self._on_heard, run))
            with self._lock:
                self._microphone_open = False
            if text:
                text = transcript(text)
                with self._lock:
                    if run != self._run:
                        return
                    self._handle(Event.TRANSCRIPT)
                    self._text = text
                    self._empty = 0
                return
            if not self._again(run):
                return
            await self._sleep(_RETRY_SECONDS)

    def _again(self, run: int) -> bool:
        """After a silent window or an empty recognition."""
        with self._lock:
            if run != self._run:
                return False
            if self._machine.state is State.LISTENING:
                return True  # The time limit of the listening state still runs.
            self._empty += 1
            stop = not self._settings.continuous
            if not stop:
                if self._empty < MAX_EMPTY:
                    self._handle(Event.NOTHING_HEARD)
                    return True
                self._handle(Event.PAUSE)
                self._reset_run()
        if stop:
            self._finish_with("nothing_heard", run)
        else:
            self._release()
        return False

    # Speaking

    def _expects(self, turn: UUID) -> bool:
        return (
            turn == self._turn
            and not self._reply_complete
            and self._machine.state in (State.REPLYING, State.SPEAKING)
        )

    def _queue(self, sentences: list[str]) -> None:
        """Needs the lock and the event loop."""
        for sentence in sentences:
            if len(self._waiting) >= MAX_WAITING:
                self._rest_not_spoken = True
            if self._rest_not_spoken:
                break  # What is already waiting is still spoken.
            self._waiting.append(sentence)
        if self._waiting and self._machine.state is State.REPLYING:
            self._handle(Event.REPLY_READY)
            self._spawn(self._speak(self._run), "advanced-voice-speak")

    async def _speak(self, run: int) -> None:
        assert self._playback is not None
        while self._live():
            with self._lock:
                if run != self._run:
                    return
                sentence = self._waiting.popleft() if self._waiting else None
                complete = self._reply_complete
            if sentence is not None:
                await self._playback.speak(sentence)
            elif complete:
                self._round_done(run)
                return
            else:
                await self._sleep(_RETRY_SECONDS)

    def _round_done(self, run: int) -> None:
        if self._settings.continuous:
            with self._lock:
                if run == self._run:
                    self._listen_from(Event.ROUND_DONE)
        else:
            self._finish_with("finished", run)

    # Interrupting

    def _silence(self, *, listen: bool) -> None:
        with self._lock:
            if self._machine.state is not State.SPEAKING:
                raise Refused("Nothing is being spoken.")
            self._begin_silence(listen=listen)
        self._release()
        self._when_quiet()

    def _begin_silence(self, *, listen: bool) -> None:
        """Needs the lock."""
        self._handle(Event.INTERRUPT)
        self._listen_next = listen
        self._reset_run()

    def _when_quiet(self) -> None:
        """Leave the interrupted state only after playback has really ended."""
        with self._lock:
            if self._machine.state is not State.INTERRUPTED or self._work or self._ending:
                return
            if self._listen_next:
                self._listen_from(Event.SILENCED)
                return
            if self._settings.continuous:
                self._handle(Event.PAUSE)
                return
            run = self._run
        self._finish_with("finished", run)
