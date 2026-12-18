"""Pinned whisper.cpp v1.8.4 candidate. Audio and text pass through memory pipes."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from re import IGNORECASE, fullmatch
from typing import Literal

from ai_assistant.storage.ownership import StorageBoundaryError, check_directory, check_file
from ai_assistant.voice.contracts import (
    DEFAULT_SILENCE_GATE,
    PCM,
    SilenceGate,
    VoiceError,
    transcript,
)
from ai_assistant.voice.jobs import MAX_OUTPUT, SpeechRunner

RELEASE = "v1.8.4"
RECOMMENDED_MODEL: Literal["ggml-tiny.en.bin"] = "ggml-tiny.en.bin"
MODELS = {"ggml-tiny.en.bin", "ggml-base.en.bin"}


@dataclass(frozen=True, slots=True)
class WhisperArtifacts:
    root: Path
    executable_sha256: str
    model_name: str
    model_sha256: str
    dll_sha256: tuple[tuple[str, str], ...] = ()
    model_root: Path | None = None

    def validate(self) -> tuple[Path, Path]:
        if self.model_name not in MODELS or any(
            not fullmatch(r"[0-9a-f]{64}", value)
            for value in (self.executable_sha256, self.model_sha256)
        ):
            raise VoiceError("Speech artifact enrollment invalid.")
        executable = self.root / "whisper-cli.exe"
        resolved_model_root = self.model_root or self.root
        model = resolved_model_root / self.model_name
        dlls: dict[str, str] = {}
        for name, digest in self.dll_sha256:
            if (
                not fullmatch(r"[A-Za-z0-9_.-]+\.dll", name, flags=IGNORECASE)
                or name.casefold() in dlls
                or not fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise VoiceError("Speech DLL enrollment invalid.")
            dlls[name.casefold()] = digest
        try:
            check_directory(self.root)
            if resolved_model_root != self.root:
                check_directory(resolved_model_root)
            adjacent_dlls = [
                path for path in self.root.iterdir() if path.name.casefold().endswith(".dll")
            ]
            if (
                len(adjacent_dlls) != len(dlls)
                or {path.name.casefold() for path in adjacent_dlls} != dlls.keys()
            ):
                raise VoiceError("Speech DLL set does not match enrollment.")
            artifacts = (
                (executable, self.executable_sha256, 64 * 1024**2),
                (model, self.model_sha256, 256 * 1024**2),
                *((path, dlls[path.name.casefold()], 64 * 1024**2) for path in adjacent_dlls),
            )
            for path, digest, limit in artifacts:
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


def whisper_arguments(model: Path) -> tuple[str, ...]:
    return (
        "-m",
        str(model),
        "-f",
        "-",
        "-of",
        "unused",
        "-l",
        "en",
        "-t",
        "2",
        "-ng",
        "-nt",
        "-np",
    )


class Whisper:
    def __init__(
        self,
        artifacts: WhisperArtifacts,
        runner: SpeechRunner,
        *,
        silence_gate: SilenceGate = DEFAULT_SILENCE_GATE,
    ) -> None:
        self._assets = artifacts
        self._runner = runner
        self._silence_gate = silence_gate

    async def transcribe(self, audio: PCM) -> str:
        executable, model = await asyncio.to_thread(self._assets.validate)
        self._silence_gate.require_speech(audio)
        # v1.8.4 otherwise derives "-" as the output prefix and suppresses
        # the segment callback. File formats are separately opt-in.
        output = await self._runner.run(
            executable,
            whisper_arguments(model),
            audio.wav(),
            seconds=20,
            # The pinned CLI can exit zero after failing to read its only input.
            failure_marker=b"error: failed to read audio file",
        )
        if len(output) > MAX_OUTPUT:
            raise VoiceError("Speech output exceeded its cap.")
        try:
            text = transcript(output.decode("utf-8"))
        except UnicodeError:
            raise VoiceError("Speech output is malformed.") from None
        cleaned = " ".join(token for token in text.split() if token != "[BLANK_AUDIO]")
        if not cleaned:
            raise VoiceError("No speech recognized.")
        return cleaned

    def close(self) -> None:
        close_fn = getattr(self._runner, "close", None)
        if callable(close_fn):
            close_fn()
