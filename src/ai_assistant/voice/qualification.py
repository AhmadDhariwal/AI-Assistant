"""Restricted English transcription qualification, outside interactive capture."""

import asyncio
import os
import shutil
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from pydantic import Field

from ai_assistant.llm.contracts import Contract
from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.llm.runtime_admission import Digest
from ai_assistant.storage.ownership import WindowsFiles
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import LpacUnavailable, WindowsLpac
from ai_assistant.voice.contracts import (
    DEFAULT_SILENCE_GATE,
    MAX_PCM,
    PCM,
    SilenceGate,
    VoiceError,
    transcript,
)
from ai_assistant.voice.enrollment import load_enrollment, require_voice_qualification
from ai_assistant.voice.whisper import Whisper, WhisperArtifacts, whisper_arguments


class VoiceOwnerAuthorization(Contract):
    """Explicit owner authorization for controlled LPAC synthetic-audio qualification."""

    owner: str = Field(min_length=1, max_length=128)
    model: str = Field(min_length=1, max_length=64)
    executable_sha256: Digest
    model_sha256: Digest
    issued_at: datetime
    expires_at: datetime
    microphone_enabled: bool = False
    speaker_enabled: bool = False

    def verify_valid(self, now: datetime) -> None:
        if self.microphone_enabled or self.speaker_enabled:
            raise VoiceError("Physical audio device access is disabled in controlled mode.")
        if self.issued_at.utcoffset() is None or self.expires_at.utcoffset() is None:
            raise VoiceError("Voice authorization timestamp invalid.")
        if not self.issued_at <= now < self.expires_at:
            raise VoiceError("Voice authorization expired.")


async def qualify_transcription_controlled(
    audio: PCM,
    artifacts: WhisperArtifacts,
    auth: VoiceOwnerAuthorization,
    *,
    silence_gate: SilenceGate = DEFAULT_SILENCE_GATE,
) -> tuple[str, dict[str, object]]:
    """Run real whisper-cli.exe inside Windows LPAC on synthetic WAV without device access."""
    if os.name != "nt":
        raise VoiceError("Controlled Windows voice qualification requires Windows.")
    now = datetime.now(UTC)
    auth.verify_valid(now)
    if (
        auth.model != artifacts.model_name
        or auth.executable_sha256 != artifacts.executable_sha256
        or auth.model_sha256 != artifacts.model_sha256
    ):
        raise VoiceError("Speech artifact authorization mismatch.")
    source_image, source_model = await asyncio.to_thread(artifacts.validate)
    silence_gate.require_speech(audio)
    wav_bytes = audio.wav()
    if not 0 < len(wav_bytes) <= MAX_PCM + 64 or not wav_bytes.startswith(b"RIFF"):
        raise VoiceError("Invalid synthetic WAV payload.")
    cancel = Event()

    def launch() -> tuple[str, dict[str, object]]:
        with ExitStack() as stack:
            tmp = TemporaryDirectory(prefix="whisper-lpac-")
            staged = Path(stack.enter_context(tmp)).resolve(strict=True)
            boundary = WindowsLpac()
            stack.callback(boundary.close_profile)
            boundary.grant_read(staged)
            staged_image = staged / "whisper-cli.exe"
            staged_model = staged / source_model.name
            shutil.copyfile(source_image, staged_image)
            shutil.copyfile(source_model, staged_model)
            dlls = list(source_image.parent.glob("*.dll"))
            for dll in dlls:
                shutil.copyfile(dll, staged / dll.name)
            staged_assets = WhisperArtifacts(
                staged,
                artifacts.executable_sha256,
                artifacts.model_name,
                artifacts.model_sha256,
                artifacts.dll_sha256,
            )
            staged_assets.validate()
            expected_files = {staged_image.name, staged_model.name, *(dll.name for dll in dlls)}
            files = WindowsFiles()
            pin_stack = stack.enter_context(ExitStack())
            for item in (staged, staged_image, staged_model, *(staged / d.name for d in dlls)):
                pin_stack.enter_context(files.pin(item))

            def admit(pid: int) -> None:
                if pid <= 0:
                    raise VoiceError("Invalid speech child.")
                if cancel.is_set():
                    raise asyncio.CancelledError
                auth.verify_valid(datetime.now(UTC))

            t_start = monotonic()
            proc_metrics: dict[str, int] = {}
            try:
                code, out, err, timed_out, overflow = boundary._run_streams(
                    staged_image,
                    whisper_arguments(staged_model),
                    staged,
                    lpac_minimal_env(staged),
                    timeout=20,
                    cap=16384,
                    payload=wav_bytes,
                    cancelled=cancel,
                    before_resume=admit,
                    metrics=proc_metrics,
                )
            except LpacUnavailable:
                raise VoiceError("Restricted LPAC speech boundary unavailable.") from None
            except Denied:
                if cancel.is_set():
                    raise asyncio.CancelledError from None
                raise VoiceError("Restricted speech execution failed.") from None
            if cancel.is_set():
                raise asyncio.CancelledError
            elapsed_ms = round((monotonic() - t_start) * 1000.0, 2)
            created_files = sorted(p.name for p in staged.iterdir() if p.name not in expected_files)
            if created_files:
                raise VoiceError("Speech worker created unexpected disk files.")
            if code or timed_out or overflow or b"error: failed to read audio file" in err:
                raise VoiceError("Restricted speech execution failed.")
            try:
                decoded = transcript(out.decode("utf-8"))
            except UnicodeError:
                raise VoiceError("Speech output is malformed.") from None
            cleaned = " ".join(token for token in decoded.split() if token != "[BLANK_AUDIO]")
            if not cleaned:
                raise VoiceError("No speech recognized.")
            evidence: dict[str, object] = {
                "model": artifacts.model_name,
                "lpac_sid": boundary.sid_text,
                "elapsed_ms": elapsed_ms,
                "peak_working_set_mib": round(
                    proc_metrics.get("peak_working_set_bytes", 0) / (1024 * 1024), 2
                ),
                "created_files": created_files,
                "wav_bytes": len(wav_bytes),
            }
            return cleaned, evidence

    task = asyncio.create_task(asyncio.to_thread(launch))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancel.set()
        await asyncio.shield(task)
        raise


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
                for path in dict.fromkeys(
                    (image.parent, model.parent, image, model, *image.parent.glob("*.dll"))
                ):
                    handle = stack.enter_context(files.pin(path))
                    files.verify_protection(handle, administrator_owned=True)
                self.assets.validate()
                require_voice_qualification(self.digest)
                boundary = WindowsLpac(enrolled="Whisper")
                stack.callback(boundary.close_profile)

                def admit(pid: int) -> None:
                    if pid <= 0 or load_enrollment()[1] != self.digest:
                        raise VoiceError("Speech enrollment changed.")
                    require_voice_qualification(self.digest)

                code, out, err, timeout, overflow = boundary._run_streams(
                    image,
                    arguments,
                    image.parent,
                    lpac_minimal_env(image.parent),
                    timeout=20,
                    cap=16384,
                    payload=data,
                    cancelled=cancel,
                    before_resume=admit,
                )
                if code or timeout or overflow or (failure_marker and failure_marker in err):
                    raise VoiceError("Restricted speech execution failed.")
                return out

        return await _run_cancellable(launch, cancel)


async def _run_cancellable(launch: Callable[[], bytes], cancel: Event) -> bytes:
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


async def qualify_playback(text: str) -> None:
    """Dedicated SAPI host only. EOF cancels playback, so hold the writer until exit."""
    from ai_assistant.llm.local_isolation import file_sha256
    from ai_assistant.voice.contracts import speech_text
    from ai_assistant.voice.sapi import Play, _token_id

    enrollment, digest = await asyncio.to_thread(load_enrollment)
    if not enrollment.sapi_host_executable or not enrollment.sapi_host_sha256:
        raise VoiceError("Dedicated speech host required.")
    image = Path(enrollment.sapi_host_executable)
    if image.name.casefold() != "sapihost.exe" or not image.is_absolute():
        raise VoiceError("Speech host identity invalid.")
    payload = Play(
        voice=_token_id(enrollment.sapi_voice, "Voices"),
        output=_token_id(enrollment.sapi_output, "AudioOutput"),
        text=speech_text(text),
    )
    cancel = Event()

    def launch() -> bytes:
        with ExitStack() as stack:
            files = WindowsFiles()
            for path in (image.parent, image):
                files.verify_protection(
                    stack.enter_context(files.pin(path)), administrator_owned=True
                )

            def check() -> None:
                if (
                    load_enrollment()[1] != digest
                    or file_sha256(image) != enrollment.sapi_host_sha256
                ):
                    raise VoiceError("Speech host enrollment changed.")
                require_voice_qualification(digest)

            check()
            boundary = WindowsLpac(enrolled="SapiHost")
            stack.callback(boundary.close_profile)
            code, _, _, timeout, overflow = boundary._run_streams(
                image,
                (),
                image.parent,
                lpac_minimal_env(image.parent),
                payload=payload.model_dump_json().encode() + b"\n",
                cancelled=cancel,
                hold_input=True,
                before_resume=lambda _: check(),
                watch=check,
                timeout=30,
                cap=16384,
            )
            if code or timeout or overflow or cancel.is_set():
                raise VoiceError("Playback failed.")
            return b""

    await _run_cancellable(launch, cancel)
