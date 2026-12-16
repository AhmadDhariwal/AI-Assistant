"""Isolated Windows SAPI candidate for enrolled local voice and output tokens."""

import os
import re
import sys
from importlib import import_module
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from pydantic import Field

from ai_assistant.desktop.protocol import WireModel, decode
from ai_assistant.voice.contracts import MAX_SPEECH, VoiceError, speech_text
from ai_assistant.voice.jobs import SpeechRunner

_ASYNC = 1
_PURGE = 2
_PLAIN_TEXT = 16


class Play(WireModel):
    voice: str = Field(min_length=1, max_length=256)
    output: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=MAX_SPEECH, repr=False)


def _token_id(value: str, kind: str) -> str:
    pattern = (
        r"HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\" + kind + r"\\[A-Za-z0-9_{} .\\-]+"
    )
    if len(value) > 256 or not re.fullmatch(pattern, value, flags=re.ASCII | re.IGNORECASE):
        raise VoiceError("Enrolled local speech token unavailable.")
    return value


class Sapi:
    def __init__(
        self,
        voice: str,
        output: str,
        runner: SpeechRunner,
        *,
        executable: Path | None = None,
    ) -> None:
        self._voice = _token_id(voice, "Voices")
        self._output = _token_id(output, "AudioOutput")
        self._runner = runner
        self._executable = executable

    async def speak(self, text: str) -> None:
        payload = Play(voice=self._voice, output=self._output, text=speech_text(text))
        target = (
            self._executable
            if self._executable is not None
            else Path(sys.executable).resolve(strict=True)
        )
        arguments = (
            () if self._executable is not None else ("-I", "-B", "-m", "ai_assistant.voice.sapi")
        )
        await self._runner.run(
            target,
            arguments,
            payload.model_dump_json().encode() + b"\n",
            seconds=30,
            keep_input=True,
        )


def main() -> int:
    if os.name != "nt" or sys.stdin.isatty() or len(sys.argv) != 1:
        return 1
    try:
        raw = sys.stdin.buffer.readline(16385)
        if len(raw) > 16384 or not raw.endswith(b"\n"):
            return 1
        request = decode(Play, raw)
        voice_id = _token_id(request.voice, "Voices")
        output_id = _token_id(request.output, "AudioOutput")
        com = import_module("comtypes.client")
        speaker = com.CreateObject("SAPI.SpVoice", dynamic=True)
        voice = com.CreateObject("SAPI.SpObjectToken", dynamic=True)
        output = com.CreateObject("SAPI.SpObjectToken", dynamic=True)
        voice.SetId(voice_id, "", False)
        output.SetId(output_id, "", False)
        speaker.Voice = voice
        speaker.AudioOutput = output
        stopped = Event()

        def watch_input() -> None:
            try:
                os.read(sys.stdin.fileno(), 1)
            finally:
                stopped.set()

        Thread(target=watch_input, daemon=True).start()
        if stopped.is_set():
            return 0
        speaker.Speak(speech_text(request.text), _ASYNC | _PLAIN_TEXT)
        try:
            deadline = monotonic() + 28
            while not stopped.is_set() and monotonic() < deadline:
                if speaker.WaitUntilDone(50):
                    return 0
            return 0 if stopped.is_set() else 1
        finally:
            speaker.Speak("", _ASYNC | _PURGE | _PLAIN_TEXT)
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
