"""Restricted English transcription qualification, outside interactive capture."""

import asyncio
import os
from contextlib import ExitStack
from pathlib import Path
from threading import Event

from ai_assistant.storage.ownership import WindowsFiles
from ai_assistant.tools.windows_lpac import WindowsLpac
from ai_assistant.voice.contracts import MAX_PCM, PCM, VoiceError
from ai_assistant.voice.enrollment import load_enrollment, require_voice_qualification
from ai_assistant.voice.whisper import Whisper, WhisperArtifacts, whisper_arguments


class _RestrictedWhisper:
    def __init__(self, artifacts: WhisperArtifacts, digest: str):
        self.assets = artifacts
        self.digest = digest

    async def run(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        data: bytes,
        *,
        seconds: float,
        keep_input: bool = False,
        failure_marker: bytes = b"",
    ) -> bytes:
        image, model = await asyncio.to_thread(self.assets.validate)
        if (
            executable != image
            or arguments != whisper_arguments(model)
            or keep_input
            or seconds != 20
            or not 0 < len(data) <= MAX_PCM + 64
            or not data.startswith(b"RIFF")
        ):
            raise VoiceError("Restricted speech invocation denied.")
        cancel = Event()

        def launch() -> bytes:
            with ExitStack() as stack:
                files = WindowsFiles()
                for path in (image.parent, image, model, *image.parent.glob("*.dll")):
                    handle = stack.enter_context(files.pin(path))
                    files.verify_protection(handle, administrator_owned=True)
                self.assets.validate()
                require_voice_qualification(self.digest)
                boundary = WindowsLpac()
                stack.callback(boundary.close_profile)

                def admit(pid: int) -> None:
                    if pid <= 0 or load_enrollment()[1] != self.digest:
                        raise VoiceError("Speech enrollment changed.")
                    require_voice_qualification(self.digest)

                code, out, err, timeout, overflow = boundary._run_streams(
                    image,
                    arguments,
                    image.parent,
                    {"SystemRoot": os.environ["SystemRoot"]},
                    timeout=20,
                    cap=16384,
                    payload=data,
                    cancelled=cancel,
                    before_resume=admit,
                )
                if code or timeout or overflow or (failure_marker and failure_marker in err):
                    raise VoiceError("Restricted speech execution failed.")
                return out

        task = asyncio.create_task(asyncio.to_thread(launch))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            cancel.set()
            try:
                await asyncio.shield(task)
            finally:
                raise


async def qualify_transcription(audio: PCM) -> str:
    enrollment, digest = await asyncio.to_thread(load_enrollment)
    await asyncio.to_thread(require_voice_qualification, digest)
    assets = enrollment.artifacts()
    return await Whisper(assets, _RestrictedWhisper(assets, digest)).transcribe(audio)
