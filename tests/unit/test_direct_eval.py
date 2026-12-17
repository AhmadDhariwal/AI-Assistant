"""Unit tests for DW1B wire protocol, direct profiles, authorization, and controlled voice."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_assistant.config import ConfigurationError, load_local_direct_settings
from ai_assistant.llm.contracts import Destination, GatewayError
from ai_assistant.llm.direct import Stream, encode_direct_chat
from ai_assistant.llm.direct_eval import DirectOwnerAuthorization, verify_direct_worker_binary
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    get_direct_chat_profile,
    is_direct_chat_profile,
)
from ai_assistant.voice.contracts import PCM, VoiceError
from ai_assistant.voice.qualification import (
    VoiceOwnerAuthorization,
    qualify_transcription_controlled,
)
from ai_assistant.voice.whisper import WhisperArtifacts


def test_destination_allows_direct_local_tag_and_rejects_cloud():
    d = Destination(provider="direct", model="qwen2.5:1.5b-instruct-q4_K_M")
    assert d.endpoint == "inherited-pipe"
    with pytest.raises(ValidationError):
        Destination(provider="direct", model="qwen2.5:1.5b-cloud")
    with pytest.raises(ValidationError):
        Destination(provider="openai", model="gpt:bad")


def test_encode_direct_chat_framing_and_delimiter_rejection():
    wire = encode_direct_chat("sys", ("Hi", "Hello", "How are you?"), max_tokens=256, no_think=True)
    assert wire[:4] == b"DW1B"
    assert int.from_bytes(wire[4:6], "little") == 256
    assert int.from_bytes(wire[6:8], "little") == 7  # NO_THINK | STOP_AT_LIMIT | REPEAT_PENALTY
    assert int.from_bytes(wire[8:12], "little") == len(wire) - 12
    no_rp = encode_direct_chat("sys", ("Hi",), max_tokens=128, no_think=True, repeat_penalty=False)
    assert int.from_bytes(no_rp[6:8], "little") == 3

    for bad in ("<|im_end|>", "<start_of_turn>", "<end_of_turn>", "abc\0def", ""):
        with pytest.raises(GatewayError):
            encode_direct_chat("sys", (bad,))
    with pytest.raises(GatewayError):
        encode_direct_chat("sys", ("hi",), max_tokens=513)


def test_stream_supports_up_to_512_frames():
    chunks: list[str] = []
    s = Stream(chunks.append, max_frames=256)
    s.feed((b"\x01\0\0\0a" * 200) + b"\0\0\0\0")
    s.finish()
    assert len(chunks) == 200
    with pytest.raises(GatewayError):
        Stream(lambda _: None, max_frames=513)

    # Truncating at EOF right inside a split multi-byte UTF-8 sequence must not crash.
    split_chunks: list[str] = []
    truncated = Stream(split_chunks.append, max_frames=16)
    truncated.feed(b"\x02\0\0\0\xe0\xa4\0\0\0\0")
    truncated.finish()
    assert split_chunks == ["\ufffd"]


def test_direct_eval_profiles_and_settings():
    assert len(DIRECT_EVAL_PROFILE_KEYS) == 5
    for key in DIRECT_EVAL_PROFILE_KEYS:
        assert is_direct_chat_profile(key)
        prof = get_direct_chat_profile(key)
        assert prof.evaluation_only is True
        assert prof.profile.context_tokens == 2048
    assert not is_direct_chat_profile("unknown-key")
    with pytest.raises(GatewayError):
        get_direct_chat_profile("unknown-key")

    sample = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0]).profile
    with pytest.raises(ConfigurationError):
        load_local_direct_settings(
            profile=sample, database_url=":memory:", local_api_token="x" * 43
        )


def test_direct_owner_authorization_validation():
    now = datetime.now(UTC)
    digest = sha256(b"x").hexdigest()
    auth = DirectOwnerAuthorization(
        owner="owner",
        purpose="qualification",
        model_tag="qwen2.5:1.5b-instruct-q4_K_M",
        worker_sha256=digest,
        model_sha256=digest,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=5),
    )
    auth.verify_valid(now)

    for bad_kwargs in (
        {"cloud_fallback": True},
        {"tools_enabled": True},
        {"purpose": "tool"},
        {"expires_at": now - timedelta(seconds=1)},
        {"issued_at": datetime.now(), "expires_at": datetime.now() + timedelta(minutes=1)},
    ):
        bad = DirectOwnerAuthorization(**{**auth.model_dump(), **bad_kwargs})
        with pytest.raises(GatewayError):
            bad.verify_valid(now)


def test_verify_direct_worker_binary_rejects_missing_or_non_pe(tmp_path: Path):
    fake = tmp_path / "DirectWorker.exe"
    fake.write_bytes(b"not-a-pe-executable")
    with pytest.raises(GatewayError):
        verify_direct_worker_binary(fake)


@pytest.mark.asyncio
async def test_voice_owner_authorization_blocks_devices_and_zero_signal(tmp_path: Path):
    now = datetime.now(UTC)
    digest = sha256(b"stub").hexdigest()
    assets = WhisperArtifacts(tmp_path, digest, "ggml-tiny.en.bin", digest)
    auth = VoiceOwnerAuthorization(
        owner="owner",
        model="ggml-tiny.en.bin",
        executable_sha256=digest,
        model_sha256=digest,
        issued_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    bad = VoiceOwnerAuthorization(**{**auth.model_dump(), "microphone_enabled": True})
    with pytest.raises(VoiceError):
        bad.verify_valid(now)
    with pytest.raises(VoiceError):
        await qualify_transcription_controlled(PCM(b"\0\0" * 1600), assets, auth)


def test_whisper_artifacts_split_model_root_and_lpac_audit(tmp_path: Path):
    from scripts.build_whisper_lpac import audit_lpac_whisper_binary

    exe_dir = tmp_path / "exe"
    model_dir = tmp_path / "models"
    exe_dir.mkdir()
    model_dir.mkdir()
    exe_file = exe_dir / "whisper-cli.exe"
    model_file = model_dir / "ggml-tiny.en.bin"
    exe_file.write_bytes(b"MZ-static-whisper")
    model_file.write_bytes(b"ggml-model-data")

    assets = WhisperArtifacts(
        exe_dir,
        sha256(exe_file.read_bytes()).hexdigest(),
        "ggml-tiny.en.bin",
        sha256(model_file.read_bytes()).hexdigest(),
        (),
        model_root=model_dir,
    )
    validated_exe, validated_model = assets.validate()
    assert validated_exe == exe_file
    assert validated_model == model_file

    ok_objdump = (
        "whisper-cli.exe: file format coff-x86-64\n"
        "    DLL Name: KERNEL32.dll\n"
        "    DLL Name: api-ms-win-crt-runtime-l1-1-0.dll\n"
    )
    arch, dlls = audit_lpac_whisper_binary(exe_file, ok_objdump)
    assert "coff-x86-64" in arch
    assert dlls == ["KERNEL32.dll", "api-ms-win-crt-runtime-l1-1-0.dll"]

    bad_objdump = ok_objdump + "    DLL Name: VCOMP140.DLL\n"
    with pytest.raises(RuntimeError, match="Forbidden DLL imports"):
        audit_lpac_whisper_binary(exe_file, bad_objdump)

    manifest_exe = exe_dir / "with-manifest.exe"
    manifest_exe.write_bytes(b"MZ<assembly xmlns='urn:schemas-microsoft-com:asm.v1'/>")
    with pytest.raises(RuntimeError, match="manifest"):
        audit_lpac_whisper_binary(manifest_exe, ok_objdump)
