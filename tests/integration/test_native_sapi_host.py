"""Real native C++ SapiHostNative.exe build, protocol, synthesis, and LPAC tests."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest

from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.tools.windows_lpac import WindowsLpac
from ai_assistant.voice.contracts import VoiceError
from ai_assistant.voice.qualification import (
    VoiceOwnerAuthorization,
    qualify_transcription_controlled,
)
from ai_assistant.voice.sapi import synthesize_pcm
from ai_assistant.voice.whisper import WhisperArtifacts

ROOT = Path(__file__).resolve().parents[2]
VOICE_TOKEN = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_EN-US_DAVID_11.0"
SAPI_NATIVE = ROOT / "vendor" / "sapi-host-native" / "SapiHostNative.exe"


def test_sapi_host_native_build_audit_and_validation(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("SapiHostNative targets Windows x64.")
    from scripts.build_sapi_host_native import audit_sapi_host_binary

    assert SAPI_NATIVE.is_file(), "Expected compiled vendor/sapi-host-native/SapiHostNative.exe"
    ok_imports = (
        "SapiHostNative.exe: file format coff-x86-64\n"
        "    DLL Name: ole32.dll\n"
        "    DLL Name: KERNEL32.dll\n"
    )
    arch, dlls = audit_sapi_host_binary(SAPI_NATIVE, ok_imports)
    assert "coff-x86-64" in arch and "ole32.dll" in dlls

    with pytest.raises(RuntimeError, match="Forbidden DLL"):
        audit_sapi_host_binary(SAPI_NATIVE, ok_imports + "    DLL Name: ws2_32.dll\n")

    for args, body in (
        (["--extra"], b""),
        ([], b"not-json\n"),
        ([], b'{"voice":"bad","output":"memory","text":"hi"}\n'),
        (
            [],
            json.dumps(
                {"mode": "synth_pcm", "voice": VOICE_TOKEN, "output": "memory", "text": "a\x00b"}
            ).encode()
            + b"\n",
        ),
        (
            [],
            json.dumps(
                {"mode": "bad", "voice": VOICE_TOKEN, "output": "memory", "text": "hi"}
            ).encode()
            + b"\n",
        ),
        (
            [],
            json.dumps(
                {"voice": VOICE_TOKEN, "output": "memory", "text": "hi", "extra": "1"}
            ).encode()
            + b"\n",
        ),
    ):
        res = subprocess.run([str(SAPI_NATIVE), *args], input=body, capture_output=True, timeout=10)
        assert res.returncode == 1
        assert res.stdout == b""


@pytest.mark.asyncio
async def test_sapi_host_native_synth_pcm_roundtrip_and_cancel() -> None:
    if os.name != "nt" or not SAPI_NATIVE.is_file():
        pytest.skip("Windows x64 with compiled SapiHostNative.exe required.")

    # 1. Bounded in-memory synthesis inside restricted WindowsJob (zero speaker output).
    pcm = await synthesize_pcm(
        SAPI_NATIVE,
        VOICE_TOKEN,
        "Assistant audio verification passed.",
    )
    assert 16000 < len(pcm.data) < 960000
    assert len(pcm.data) % 2 == 0

    # 2. Verify real Whisper LPAC round-trip if static whisper-cli + tiny.en are present.
    lpac_dir = ROOT / "vendor" / "whisper-cpp-v1.8.4-lpac"
    model_dir = ROOT / "vendor" / "whisper-cpp-v1.8.4"
    exe_file = lpac_dir / "whisper-cli.exe"
    model_file = model_dir / "ggml-tiny.en.bin"
    if exe_file.is_file() and model_file.is_file():
        exe_sha = sha256(exe_file.read_bytes()).hexdigest()
        mod_sha = sha256(model_file.read_bytes()).hexdigest()
        assets = WhisperArtifacts(
            lpac_dir, exe_sha, "ggml-tiny.en.bin", mod_sha, (), model_root=model_dir
        )
        now = datetime.now(UTC)
        grant = VoiceOwnerAuthorization(
            owner="sapi-native-test",
            model="ggml-tiny.en.bin",
            executable_sha256=exe_sha,
            model_sha256=mod_sha,
            issued_at=now,
            expires_at=now + timedelta(minutes=2),
        )
        text, evidence = await qualify_transcription_controlled(pcm, assets, grant)
        assert "verification" in text.lower() or "passed" in text.lower(), text
        assert evidence["created_files"] == []

    # 3. Verify cancellation terminates Job cleanly without error.
    task = asyncio.create_task(
        synthesize_pcm(
            SAPI_NATIVE, VOICE_TOKEN, "One two three four five six seven eight nine ten."
        )
    )
    await asyncio.sleep(0.08)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # 4. Bad voice token rejected with VoiceError cleanly.
    with pytest.raises(VoiceError):
        await synthesize_pcm(SAPI_NATIVE, "invalid-voice", "Hello")


def test_sapi_host_native_lpac_com_boundary_evidence() -> None:
    if os.name != "nt" or not SAPI_NATIVE.is_file():
        pytest.skip("Windows x64 with compiled SapiHostNative.exe required.")
    payload = (
        json.dumps(
            {"mode": "synth_pcm", "voice": VOICE_TOKEN, "output": "memory", "text": "Hello."}
        ).encode()
        + b"\n"
    )
    boundary = WindowsLpac()
    try:
        with TemporaryDirectory(prefix="sapi-lpac-probe-") as td:
            staged_dir = Path(td).resolve()
            boundary.grant_read(staged_dir)
            staged = staged_dir / "SapiHostNative.exe"
            shutil.copyfile(SAPI_NATIVE, staged)
            boundary.grant_read(staged)
            cancel = Event()
            code, out, err, timed_out, overflow = boundary._run_streams(
                staged,
                (),
                staged_dir,
                lpac_minimal_env(staged_dir),
                timeout=10,
                cap=32768,
                payload=payload,
                cancelled=cancel,
                before_resume=lambda _pid: None,
                hold_input=True,
            )
            assert not timed_out and not overflow and out == b""
            # Zero-capability LPAC blocks CoInitializeEx before any SAPI activation (0x80070005).
            assert code == 1
            assert err.decode(errors="replace").strip() == "ERR_COINIT_0x80070005"
    finally:
        boundary.close_profile()
