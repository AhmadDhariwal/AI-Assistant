"""Protected native audio enrollment and agent-side adapter composition."""

import argparse
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.local_isolation import file_sha256
from ai_assistant.llm.runtime_admission import Digest
from ai_assistant.runtime.policy_verifier import Reply, protected_policy_file, verify
from ai_assistant.storage.ownership import StorageBoundaryError, check_file
from ai_assistant.voice.whisper import RECOMMENDED_MODEL, WhisperArtifacts

if TYPE_CHECKING:
    from ai_assistant.voice.bridge import LocalAgentAudioHandler


class VoiceEnrollment(Contract):
    whisper_release: Literal["v1.8.4"]
    artifact_directory: str = Field(min_length=4, max_length=512, repr=False)
    model_directory: str | None = Field(default=None, min_length=4, max_length=512, repr=False)
    executable_sha256: Digest
    dll_sha256: tuple[tuple[str, Digest], ...] = Field(max_length=32, repr=False)
    model: Literal["ggml-tiny.en.bin", "ggml-base.en.bin"] = RECOMMENDED_MODEL
    model_sha256: Digest
    microphone: str = Field(min_length=1, max_length=256, repr=False)
    sapi_voice: str = Field(default="", max_length=256, repr=False)
    sapi_output: str = Field(default="", max_length=256, repr=False)
    cpu_threads: Literal[2] = 2
    transcription_seconds: Literal[20] = 20
    playback_seconds: Literal[30] = 30
    sapi_host_executable: str | None = Field(default=None, min_length=4, max_length=512, repr=False)
    sapi_host_sha256: Digest | None = None

    @property
    def playback_enrolled(self) -> bool:
        return bool(
            self.sapi_host_executable
            and self.sapi_host_sha256
            and self.sapi_voice
            and self.sapi_output
        )

    def artifacts(self) -> WhisperArtifacts:
        return WhisperArtifacts(
            Path(self.artifact_directory),
            self.executable_sha256,
            self.model,
            self.model_sha256,
            self.dll_sha256,
            model_root=Path(self.model_directory) if self.model_directory else None,
        )


class VoiceIsolationEvidence(Reply):
    local_net_01_report: Digest
    local_net_02_report: Digest
    owner_decision: Digest
    observed_at: datetime
    expires_at: datetime


class VoiceEvidence(VoiceIsolationEvidence):
    voice_02_report: Digest


def load_enrollment() -> tuple[VoiceEnrollment, str]:
    with protected_policy_file("voice-enrollment.json") as path, path.open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise GatewayError("VOICE_ENROLLMENT_INVALID")
    return VoiceEnrollment.model_validate_json(raw), sha256(raw).hexdigest()


def require_voice_policy(digest: str, executable: Path | None = None) -> None:
    proof = (
        verify("voice_ready", "voice", digest, VoiceEvidence)
        if executable is None
        else verify("voice_child", str(executable), digest, VoiceEvidence)
    )
    _require_fresh_voice_proof(proof)


def require_voice_qualification(digest: str) -> None:
    """Check a controlled qualification grant without enabling production audio routes."""
    _require_fresh_voice_proof(
        verify("voice_qualification", "voice", digest, VoiceIsolationEvidence)
    )


def _require_fresh_voice_proof(proof: VoiceIsolationEvidence) -> None:
    now = datetime.now(UTC)
    if (
        proof.observed_at.utcoffset() is None
        or proof.expires_at.utcoffset() is None
        or not 0 <= (now - proof.observed_at).total_seconds() <= 5
        or not now < proof.expires_at
    ):
        raise GatewayError("VOICE_NOT_QUALIFIED")


class _DisabledPlayback:
    async def speak(self, text: str) -> None:
        from ai_assistant.voice.contracts import VoiceError

        raise VoiceError("Playback is not enrolled.")


def agent_audio(enrollment_digest: str, recheck: Callable[[], None]) -> "LocalAgentAudioHandler":
    """Construct approved native adapters without opening a microphone or output device."""
    from ai_assistant.voice.bridge import LocalAgentAudioHandler
    from ai_assistant.voice.capture import WasapiCapture
    from ai_assistant.voice.jobs import SpeechRunner, WindowsLpacSpeechRunner, WindowsSpeechRunner
    from ai_assistant.voice.sapi import Sapi
    from ai_assistant.voice.whisper import Whisper

    enrollment, actual = load_enrollment()
    if actual != enrollment_digest:
        raise GatewayError("VOICE_ENROLLMENT_CHANGED")
    if version("comtypes") != "1.5.0":
        raise GatewayError("VOICE_DEPENDENCY_UNQUALIFIED")
    recheck()
    require_voice_policy(actual)

    def require_child(executable: Path) -> None:
        recheck()
        require_voice_policy(actual, executable)

    sapi_executable: Path | None = None
    if enrollment.sapi_host_executable is not None:
        if enrollment.sapi_host_sha256 is None:
            raise GatewayError("VOICE_ENROLLMENT_INVALID")
        candidate = Path(enrollment.sapi_host_executable)
        try:
            check_file(candidate)
            if (
                candidate.resolve(strict=True) != candidate
                or file_sha256(candidate) != enrollment.sapi_host_sha256
            ):
                raise GatewayError("VOICE_ARTIFACT_CHANGED")
        except (OSError, StorageBoundaryError):
            raise GatewayError("VOICE_ARTIFACT_CHANGED") from None
        sapi_executable = candidate

    whisper_runner: SpeechRunner = (
        WindowsLpacSpeechRunner(require_child)
        if not enrollment.dll_sha256
        else WindowsSpeechRunner(require_child, restrict_children=True)
    )
    job_runner = WindowsSpeechRunner(require_child, restrict_children=True)
    return LocalAgentAudioHandler(
        WasapiCapture(enrollment.microphone, recheck),
        Whisper(enrollment.artifacts(), whisper_runner),
        Sapi(enrollment.sapi_voice, enrollment.sapi_output, job_runner, executable=sapi_executable)
        if enrollment.playback_enrolled
        else _DisabledPlayback(),
        recheck,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only VOICE-02 qualification admission")
    parser.add_argument("--check-qualification", action="store_true", required=True)
    parser.parse_args()
    try:
        _, digest = load_enrollment()
        require_voice_qualification(digest)
    except GatewayError as failure:
        print(str(failure), file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError):
        print("VOICE_ENROLLMENT_UNAVAILABLE", file=sys.stderr)
        return 1
    print("VOICE_QUALIFICATION_ADMISSION_VERIFIED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
