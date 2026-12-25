"""Isolated Windows SAPI candidate for enrolled local voice and output tokens."""

import os
import re
import sys
from importlib import import_module
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Literal

from pydantic import Field

from ai_assistant.desktop.protocol import WireModel, decode
from ai_assistant.voice.contracts import MAX_PCM, MAX_SPEECH, PCM, VoiceError, speech_text
from ai_assistant.voice.jobs import SpeechRunner

_ASYNC = 1
_PURGE = 2
_PLAIN_TEXT = 16


class Play(WireModel):
    voice: str = Field(min_length=1, max_length=256)
    output: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=MAX_SPEECH, repr=False)


class SynthPcm(WireModel):
    mode: Literal["synth_pcm"] = "synth_pcm"
    voice: str = Field(min_length=1, max_length=256)
    output: Literal["memory"] = "memory"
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


async def synthesize_pcm(
    executable: Path,
    voice: str,
    text: str,
    *,
    timeout: float = 30.0,
) -> PCM:
    """Synthesize bounded 16 kHz mono PCM via native SapiHostNative.exe inside a restricted Job."""
    import asyncio
    import msvcrt
    from contextlib import ExitStack

    from ai_assistant.llm.direct_eval import lpac_minimal_env
    from ai_assistant.runtime.windows_job import WindowsJob
    from ai_assistant.voice.contracts import VoiceQuarantine

    if os.name != "nt":
        raise VoiceError("Native SAPI synthesis requires Windows.")
    resolved = executable.resolve(strict=True)
    request = SynthPcm(voice=_token_id(voice, "Voices"), text=speech_text(text))
    payload = request.model_dump_json().encode("utf-8") + b"\n"

    with ExitStack() as parent, ExitStack() as child:
        in_r, in_w = os.pipe()
        child.callback(os.close, in_r)
        writer = parent.enter_context(os.fdopen(in_w, "wb", buffering=0))
        out_r, out_w = os.pipe()
        child.callback(os.close, out_write := out_w)
        reader = parent.enter_context(os.fdopen(out_r, "rb", buffering=0))
        err_r, err_w = os.pipe()
        child.callback(os.close, err_w)
        err_reader = parent.enter_context(os.fdopen(err_r, "rb", buffering=0))
        handles = tuple(msvcrt.get_osfhandle(fd) for fd in (in_r, out_write, err_w))
        for handle in handles:
            os.set_handle_inheritable(handle, True)

        job = WindowsJob(
            resolved,
            (),
            resolved.parent,
            environment=lpac_minimal_env(resolved.parent),
            streams=(handles[0], handles[1], handles[2]),
            restrict_children=True,
        )
        child.close()

        def write_req() -> None:
            writer.write(payload)
            writer.flush()

        def read_pcm() -> bytes:
            collected = bytearray()
            while len(collected) <= MAX_PCM:
                chunk = reader.read(min(8192, MAX_PCM + 1 - len(collected)))
                if not chunk:
                    return bytes(collected)
                collected.extend(chunk)
            raise VoiceError("Synthesized PCM exceeded maximum buffer.")

        def read_err() -> str:
            data = err_reader.read(512)
            return data.decode("utf-8", errors="replace").strip()

        sender = asyncio.create_task(asyncio.to_thread(write_req))
        receiver = asyncio.create_task(asyncio.to_thread(read_pcm))
        stderr_task = asyncio.create_task(asyncio.to_thread(read_err))
        exit_task = asyncio.create_task(job.wait())
        pending = asyncio.gather(sender, receiver, stderr_task, exit_task)
        try:
            async with asyncio.timeout(timeout):
                _, raw_pcm, diag_err, status = await asyncio.shield(pending)
            if status != 0:
                detail = f" ({diag_err})" if diag_err else ""
                raise VoiceError(f"Native SAPI synthesis failed with exit {status}{detail}.")
            return PCM(raw_pcm)
        finally:
            if not exit_task.done():
                exit_task.cancel()
                await asyncio.gather(exit_task, return_exceptions=True)
            close_in = writer.close if sender.done() else None
            cleanup = asyncio.create_task(job.cleanup(close_in))
            try:
                quiet = await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                quiet = await cleanup
            except OSError:
                quiet = False
            await asyncio.gather(
                sender, receiver, stderr_task, exit_task, pending, return_exceptions=True
            )
            if not quiet:
                raise VoiceQuarantine("Speech child cleanup unconfirmed.")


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
