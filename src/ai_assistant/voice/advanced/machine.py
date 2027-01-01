"""States of one spoken conversation. A pure table: no clock, no tasks, no audio, no text."""

from enum import StrEnum

from ai_assistant.voice.contracts import VoiceError


class Refused(VoiceError):
    """The event is not allowed in this state. Nothing changed."""


class State(StrEnum):
    OFF = "off"
    LISTENING = "listening"
    HEARING = "hearing"
    RECOGNISING = "recognising"
    CONFIRMING = "confirming"
    REPLYING = "replying"
    SPEAKING = "speaking"
    INTERRUPTED = "interrupted"
    PAUSED = "paused"
    FAILED = "failed"


class Event(StrEnum):
    START = "start"
    SPEECH_STARTED = "speech_started"
    SPEECH_DROPPED = "speech_dropped"
    SPEECH_ENDED = "speech_ended"
    NOTHING_HEARD = "nothing_heard"
    TRANSCRIPT = "transcript"
    CONFIRMED = "confirmed"
    REPLY_READY = "reply_ready"
    ROUND_DONE = "round_done"
    INTERRUPT = "interrupt"
    SILENCED = "silenced"
    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"
    EMERGENCY_STOP = "emergency_stop"
    SESSION_ENDED = "session_ended"
    CHAT_CHANGED = "chat_changed"
    SCREEN_LOCKED = "screen_locked"
    DEVICE_LOST = "device_lost"
    FAIL = "fail"


# Allowed in every state, always to OFF.
STOPS = frozenset(
    {
        Event.STOP,
        Event.EMERGENCY_STOP,
        Event.SESSION_ENDED,
        Event.CHAT_CHANGED,
        Event.SCREEN_LOCKED,
    }
)

_NEXT: dict[tuple[State, Event], State] = {
    (State.OFF, Event.START): State.LISTENING,
    (State.FAILED, Event.START): State.LISTENING,
    (State.LISTENING, Event.SPEECH_STARTED): State.HEARING,
    (State.LISTENING, Event.PAUSE): State.PAUSED,
    (State.HEARING, Event.SPEECH_DROPPED): State.LISTENING,
    (State.HEARING, Event.SPEECH_ENDED): State.RECOGNISING,
    (State.HEARING, Event.PAUSE): State.PAUSED,
    (State.RECOGNISING, Event.NOTHING_HEARD): State.LISTENING,
    (State.RECOGNISING, Event.TRANSCRIPT): State.CONFIRMING,
    (State.RECOGNISING, Event.PAUSE): State.PAUSED,
    (State.CONFIRMING, Event.CONFIRMED): State.REPLYING,
    (State.CONFIRMING, Event.INTERRUPT): State.INTERRUPTED,
    (State.REPLYING, Event.REPLY_READY): State.SPEAKING,
    (State.REPLYING, Event.ROUND_DONE): State.LISTENING,
    (State.REPLYING, Event.PAUSE): State.PAUSED,
    (State.SPEAKING, Event.ROUND_DONE): State.LISTENING,
    (State.SPEAKING, Event.INTERRUPT): State.INTERRUPTED,
    (State.SPEAKING, Event.PAUSE): State.PAUSED,
    (State.INTERRUPTED, Event.SILENCED): State.LISTENING,
    (State.INTERRUPTED, Event.PAUSE): State.PAUSED,
    (State.PAUSED, Event.RESUME): State.LISTENING,
}

# Seconds, and where the state goes when they are over. OFF runs nothing and needs none.
LIMITS: dict[State, tuple[float, State]] = {
    State.LISTENING: (60, State.OFF),
    State.HEARING: (30, State.FAILED),  # a recording ends itself after at most 28
    State.RECOGNISING: (25, State.FAILED),
    State.CONFIRMING: (120, State.OFF),
    State.REPLYING: (180, State.FAILED),
    State.SPEAKING: (300, State.FAILED),
    State.INTERRUPTED: (3, State.FAILED),
    State.PAUSED: (300, State.OFF),
    State.FAILED: (60, State.OFF),
}


class Machine:
    def __init__(self) -> None:
        self.state = State.OFF

    def handle(self, event: Event) -> State:
        if event in STOPS:
            target: State | None = State.OFF
        elif event in (Event.DEVICE_LOST, Event.FAIL):
            target = State.OFF if self.state is State.OFF else State.FAILED
        else:
            target = _NEXT.get((self.state, event))
        if target is None:
            raise Refused(f"Voice event {event!s} is not allowed while {self.state!s}.")
        self.state = target
        return target
