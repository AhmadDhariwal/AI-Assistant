"""Speech start and end detection on 16 kHz mono frames. Runs in the desktop agent."""

from collections import deque
from dataclasses import dataclass
from typing import Literal

from ai_assistant.voice.contracts import (
    DEFAULT_SILENCE_GATE,
    PCM,
    RATE,
    SilenceGate,
    VoiceError,
)

FRAME_MS = 20
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000

# What the agent tells the core. "full" means that speech was cut. "silence" and "empty" mean
# that the microphone works and nobody spoke. A broken microphone is a ``DeviceProblem``.
Heard = Literal["open", "closed", "started", "dropped", "ended", "full", "silence", "empty"]

_START_FRAMES = 5  # 100 ms of sound before speech counts as started
_LEAST_SPEECH_FRAMES = 10  # a shorter sound is noise
_START_RATIO = 3.0
_STAY_RATIO = 2.0
_NOISE_STEP = 0.05
_STEADY_FRAMES = 100  # 2 s
_MOST_FRAMES = 30 * 50  # one utterance
_STEADY_RATIO = 1.6  # speech changes its level far more than this within 2 s


@dataclass(frozen=True, slots=True)
class DetectorSettings:
    """``noise_level`` is the lowest level (RMS without DC offset) that can be speech."""

    noise_level: float = 120.0
    pause_ms: int = 800

    def __post_init__(self) -> None:
        if not 32 <= self.noise_level <= 8000 or not 300 <= self.pause_ms <= 3000:
            raise VoiceError("Invalid speech detection settings.")


class SpeechDetector:
    """Follows the background noise and reports start, end and false starts once each."""

    def __init__(
        self,
        settings: DetectorSettings | None = None,
        *,
        gate: SilenceGate = DEFAULT_SILENCE_GATE,
    ) -> None:
        self._settings = settings or DetectorSettings()
        self._gate = gate
        self._pause_frames = -(-self._settings.pause_ms // FRAME_MS)
        self.reset()

    def reset(self) -> None:
        self._noise = self._settings.noise_level / _START_RATIO
        self._idle()

    def _idle(self) -> None:
        self.speaking = False
        self._loud = 0
        self._quiet = 0
        self._recent: deque[float] = deque(maxlen=_STEADY_FRAMES)
        self._levels: deque[float] = deque(maxlen=_MOST_FRAMES)

    @property
    def starting(self) -> bool:
        """Sound was just heard, but not yet for long enough to count as speech."""
        return not self.speaking and self._loud > 0

    def feed(self, frame: bytes) -> Heard | None:
        if len(frame) != FRAME_BYTES:
            raise VoiceError("Invalid audio frame.")
        audio = PCM(frame)
        level = audio.signal_stats().ac_rms
        ratio = _STAY_RATIO if self.speaking else _START_RATIO
        voiced = level >= max(
            self._settings.noise_level, self._noise * ratio
        ) and not self._gate.is_silent(audio)
        if not self.speaking:
            if not voiced:
                self._noise += (level - self._noise) * _NOISE_STEP
            self._loud = self._loud + 1 if voiced else max(0, self._loud - 1)
            if self._loud < _START_FRAMES:
                return None
            self.speaking = True
            return "started"

        self._recent.append(level)
        self._levels.append(level)
        self._loud += voiced
        self._quiet = 0 if voiced else self._quiet + 1
        if (
            len(self._recent) == _STEADY_FRAMES
            and max(self._recent) <= min(self._recent) * _STEADY_RATIO
        ):
            # A fan or hum. Learn it, so that it does not start again. Speech that was
            # clearly louder than it has ended and must be kept.
            self._noise = sum(self._recent) / _STEADY_FRAMES
            clear = sum(level >= self._noise * _START_RATIO for level in self._levels)
            self._idle()
            return "ended" if clear >= _LEAST_SPEECH_FRAMES else "dropped"
        if self._quiet < self._pause_frames:
            return None
        enough = self._loud >= _LEAST_SPEECH_FRAMES
        self._idle()
        return "ended" if enough else "dropped"
