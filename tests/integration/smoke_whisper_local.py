"""Opt-in file-only smoke test. Never opens an audio device."""

import asyncio
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ai_assistant.voice.contracts import PCM
from ai_assistant.voice.qualification import (
    VoiceOwnerAuthorization,
    qualify_transcription_controlled,
)
from ai_assistant.voice.whisper import WhisperArtifacts


@pytest.mark.asyncio
async def test_file_audio():
    vendor = Path("vendor").resolve()
    assets = WhisperArtifacts(
        vendor / "whisper-cpp-v1.8.4-lpac",
        "c559b7fd19b4f30e29e83dfeee1dfa885ad93f2f05b662160fffae615fd7b4ad",
        "ggml-tiny.en.bin",
        "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f",
        model_root=vendor / "whisper-cpp-v1.8.4",
    )
    with wave.open(str(vendor / "whisper.cpp-v1.8.4-src/samples/jfk.wav")) as sample:
        assert (sample.getnchannels(), sample.getframerate(), sample.getsampwidth()) == (
            1,
            16000,
            2,
        )
        audio = PCM(sample.readframes(16000 * 15))
    now = datetime.now(UTC)
    grant = VoiceOwnerAuthorization(
        owner="file-only-smoke",
        model=assets.model_name,
        executable_sha256=assets.executable_sha256,
        model_sha256=assets.model_sha256,
        issued_at=now,
        expires_at=now + timedelta(minutes=2),
    )
    result, evidence = await qualify_transcription_controlled(audio, assets, grant)
    print(ascii(result), evidence["elapsed_ms"])
    assert "country" in result.lower()
    task = asyncio.create_task(qualify_transcription_controlled(audio, assets, grant))
    await asyncio.sleep(1.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
