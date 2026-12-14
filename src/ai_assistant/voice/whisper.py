"""Pinned whisper.cpp v1.8.4 candidate. Audio and text pass through memory pipes."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from re import fullmatch

from ai_assistant.storage.ownership import StorageBoundaryError, check_directory, check_file
from ai_assistant.voice.contracts import PCM, VoiceError, transcript
from ai_assistant.voice.jobs import MAX_OUTPUT, SpeechRunner

RELEASE = "v1.8.4"
MODELS = {"ggml-tiny.en.bin", "ggml-base.en.bin"}


@dataclass(frozen=True, slots=True)
class WhisperArtifacts:
    root: Path
    executable_sha256: str
    model_name: str
    model_sha256: str

    def validate(self) -> tuple[Path, Path]:
        if self.model_name not in MODELS or any(
            not fullmatch(r"[0-9a-f]{64}", value)
            for value in (self.executable_sha256, self.model_sha256)
        ):
            raise VoiceError("Speech artifact enrollment invalid.")
        executable = self.root / "whisper-cli.exe"
        model = self.root / self.model_name
        try:
            check_directory(self.root)
            for path, digest, limit in (
                (executable, self.executable_sha256, 64 * 1024**2),
                (model, self.model_sha256, 256 * 1024**2),
            ):
                check_file(path)
                if path.resolve(strict=True) != path or not 0 < path.stat().st_size <= limit:
                    raise VoiceError("Speech artifact identity invalid.")
                with path.open("rb") as stream:
                    verify = sha256()
                    remaining = limit
                    while chunk := stream.read(1024 * 1024):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise VoiceError("Speech artifact exceeded its cap.")
                        verify.update(chunk)
                if verify.hexdigest() != digest:
                    raise VoiceError("Speech artifact digest mismatch.")
        except (OSError, StorageBoundaryError):
            raise VoiceError("Speech artifact unavailable.") from None
        return executable, model


class Whisper:
    def __init__(self, artifacts: WhisperArtifacts, runner: SpeechRunner) -> None:
        self._assets = artifacts
        self._runner = runner

    async def transcribe(self, audio: PCM) -> str:
        executable, model = await asyncio.to_thread(self._assets.validate)
        output = await self._runner.run(
            executable,
            ("-m", str(model), "-f", "-", "-l", "en", "-t", "2", "-ng", "-nt", "-np"),
            audio.wav(),
            seconds=20,
        )
        if len(output) > MAX_OUTPUT:
            raise VoiceError("Speech output exceeded its cap.")
        try:
            return transcript(output.decode("utf-8"))
        except UnicodeError:
            raise VoiceError("Speech output is malformed.") from None
