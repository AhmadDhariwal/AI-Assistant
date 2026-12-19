"""Opt-in file-only smoke test. Never opens an audio device."""

import asyncio
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from scripts.provision_runtime import PINS, verify_candidate

from ai_assistant.voice.contracts import PCM
from ai_assistant.voice.qualification import (
    VoiceOwnerAuthorization,
    qualify_transcription_controlled,
)
from ai_assistant.voice.whisper import WhisperArtifacts


@pytest.mark.asyncio
@pytest.mark.parametrize("runner", ["controlled", "adapter"])
async def test_file_audio(runner):
    vendor = Path("vendor").resolve()
    _, exe_sha256 = verify_candidate(vendor, "whisper-cpp-v1.8.4-lpac/whisper-cli.exe")
    assets = WhisperArtifacts(
        vendor / "whisper-cpp-v1.8.4-lpac",
        exe_sha256,
        "ggml-tiny.en.bin",
        PINS["whisper-cpp-v1.8.4/ggml-tiny.en.bin"],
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

    async def transcribe():
        if runner == "controlled":
            return await qualify_transcription_controlled(audio, assets, grant)
        from ai_assistant.voice.jobs import WindowsLpacSpeechRunner
        from ai_assistant.voice.whisper import Whisper

        def authorize(path):
            grant.verify_valid(datetime.now(UTC))
            assert path == assets.validate()[0]

        adapter = WindowsLpacSpeechRunner(authorize)
        try:
            return await Whisper(assets, adapter).transcribe(audio), {"elapsed_ms": "adapter"}
        finally:
            adapter.close()

    result, evidence = await transcribe()
    print(ascii(result), evidence["elapsed_ms"])
    assert "country" in result.lower()
    task = asyncio.create_task(transcribe())
    await asyncio.sleep(1.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
