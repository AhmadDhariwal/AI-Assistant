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


def _fake_pe_worker(path: Path) -> Path:
    data = bytearray(128)
    data[:2] = b"MZ"
    data[60:64] = (0x40).to_bytes(4, "little")
    data[0x40:0x44] = b"PE\x00\x00"
    data[0x44:0x46] = (0x8664).to_bytes(2, "little")
    path.write_bytes(bytes(data))
    return path


def test_direct_runtime_bridge_disposes_session_on_cancel_or_failure(tmp_path: Path, monkeypatch):
    from threading import Event

    import ai_assistant.llm.direct_eval as direct_eval
    from ai_assistant.llm.direct_eval import (
        ControlledDirectSession,
        DirectRunMetrics,
        DirectRuntimeBridge,
    )

    if not hasattr(ControlledDirectSession, "open"):
        pytest.fail("ControlledDirectSession missing open")

    worker = _fake_pe_worker(tmp_path / "DirectWorker.exe")
    monkeypatch.setattr(direct_eval, "default_model_store", lambda: tmp_path)

    opened: list[object] = []
    closed: list[object] = []
    outcomes = [
        "ok",
        "ok",
        "DIRECT_REVOKED",
        "ok",
        "DIRECT_FAILED",
        "ok",
        "DEADLINE_EXCEEDED",
        "ok",
    ]

    class FakeSession:
        def __init__(
            self,
            worker_path,
            worker_sha256,
            model_tag,
            *,
            expected_model_sha256=None,
            model_store=None,
        ):
            self.model_tag = model_tag
            self.worker_sha256 = worker_sha256
            self.model_sha256 = expected_model_sha256 or ("a" * 64)
            self.closed = False
            self.is_open = False

        def open(self, *, cancel: Event | None = None) -> None:
            if cancel is not None and cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            self.is_open = True
            opened.append(self)

        def close(self) -> None:
            self.closed = True
            self.is_open = False
            closed.append(self)

        def run_turn(
            self,
            payload,
            auth,
            cancel,
            emit,
            intent,
            *,
            max_frames=256,
            timeout=90.0,
            recheck=None,
        ):
            action = outcomes.pop(0) if outcomes else "ok"
            if action != "ok":
                raise GatewayError(action)
            emit("ok")
            return DirectRunMetrics(
                model_tag=self.model_tag,
                worker_sha256=self.worker_sha256,
                model_sha256=self.model_sha256,
                lpac_sid="S-1-15-2-1",
                loaded_modules={},
                ttft_ms=1.0,
                total_ms=2.0,
                tokens_generated=1,
                tokens_per_sec=10.0,
                peak_working_set_mib=32.0,
                cpu_user_ms=1.0,
                cpu_kernel_ms=0.5,
                free_ram_before_mib=1024.0,
                free_ram_after_mib=1020.0,
            )

    monkeypatch.setattr(direct_eval, "ControlledDirectSession", FakeSession)
    bridge = DirectRuntimeBridge(worker, model_store=tmp_path)
    p1 = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    p2 = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[1])
    wire = encode_direct_chat("sys", ("hi",))

    # Consecutive healthy turns reuse the same session.
    bridge.run_turn(p1, "owner", wire, Event(), lambda _: None, lambda *_: None)
    bridge.run_turn(p1, "owner", wire, Event(), lambda _: None, lambda *_: None)
    assert len(opened) == 1
    assert len(closed) == 0

    # Failure/cancellation errors dispose the session so the next turn opens a fresh one.
    for code in ("DIRECT_REVOKED", "DIRECT_FAILED", "DEADLINE_EXCEEDED"):
        with pytest.raises(GatewayError) as exc_info:
            bridge.run_turn(p1, "owner", wire, Event(), lambda _: None, lambda *_: None)
        assert str(exc_info.value) == code
        assert opened[-1].closed is True
        bridge.run_turn(p1, "owner", wire, Event(), lambda _: None, lambda *_: None)
        assert opened[-1].closed is False

    # Model switch closes previous session and opens new one.
    prev_session = opened[-1]
    bridge.run_turn(p2, "owner", wire, Event(), lambda _: None, lambda *_: None)
    assert prev_session.closed is True
    assert opened[-1].model_tag == p2.profile.model
    bridge.close()
    assert opened[-1].closed is True


def test_controlled_direct_session_open_respects_cancel(tmp_path: Path, monkeypatch):
    from threading import Event

    from ai_assistant.llm.direct_eval import ControlledDirectSession

    worker = _fake_pe_worker(tmp_path / "DirectWorker.exe")
    digest = sha256(worker.read_bytes()).hexdigest()
    session = ControlledDirectSession(worker, digest, "qwen3:0.6b-q4_K_M", model_store=tmp_path)
    cancel = Event()
    cancel.set()
    with pytest.raises(GatewayError) as exc_info:
        session.open(cancel=cancel)
    assert str(exc_info.value) == "DIRECT_REVOKED"


@pytest.mark.asyncio
async def test_chat_direct_shields_teardown_before_releasing_slot(tmp_path: Path):
    import asyncio
    from threading import Event
    from time import sleep
    from uuid import uuid4

    from ai_assistant.domain.conversations import ConversationManager, TurnSubmission
    from ai_assistant.llm.contracts import (
        Classification,
        Content,
        Grant,
        ModelRequest,
    )
    from ai_assistant.llm.contracts import (
        Message as ModelMessage,
    )
    from ai_assistant.llm.direct_eval import DirectRunMetrics
    from ai_assistant.llm.gateway import ModelGateway
    from ai_assistant.llm.privacy import content_digest
    from ai_assistant.storage.conversations import ConversationRepository
    from ai_assistant.storage.database import Database
    from ai_assistant.storage.records import Conversation

    (tmp_path / "data").mkdir()
    prof = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    from base64 import urlsafe_b64encode

    token = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    settings = load_local_direct_settings(
        profile=prof.profile,
        unified_chat=True,
        database_url="sqlite:///./data/gate_shield.db",
        local_api_token=token,
    )
    with Database.for_settings(settings, project_root=tmp_path) as db:
        gateway = ModelGateway(db)
        manager = ConversationManager(db)
        cid = uuid4()
        now = datetime.now(UTC)
        ConversationRepository(db).create(
            Conversation(id=cid, owner_id="local-owner", title="t", created_at=now, updated_at=now)
        )
        turn, _ = manager.submit(
            "local-owner",
            TurnSubmission(
                conversation_id=cid,
                request_key="k1",
                expected_revision=1,
                text="Hello",
                mode="conversation",
                provider_profile=prof.key,
            ),
            now,
        )
        manager.claim_generation("local-owner", cid, turn.id, 2, now)
        started = Event()
        teardown_done = Event()

        class _SlowTeardownRuntime:
            def available_profiles(self):
                return (prof,)

            def run_turn(
                self, profile, owner, payload, cancel, emit, intent, *, max_frames=256, recheck=None
            ):
                started.set()
                while not cancel.is_set():
                    sleep(0.01)
                sleep(0.25)
                teardown_done.set()
                return DirectRunMetrics(
                    model_tag=profile.profile.model,
                    worker_sha256="a" * 64,
                    model_sha256="b" * 64,
                    lpac_sid="S-1-15-2-1",
                    loaded_modules={},
                    ttft_ms=1.0,
                    total_ms=2.0,
                    tokens_generated=0,
                    tokens_per_sec=0.0,
                    peak_working_set_mib=32.0,
                    cpu_user_ms=1.0,
                    cpu_kernel_ms=0.5,
                    free_ram_before_mib=1024.0,
                    free_ram_after_mib=1020.0,
                )

            def close(self) -> None:
                pass

        content = Content(text="Hello", scope="m1", classes=frozenset({Classification.PUBLIC}))
        request = ModelRequest(
            owner="local-owner",
            subject=turn.id,
            purpose="conversation",
            messages=(ModelMessage(role="user", content=content),),
        )
        grants = (
            Grant(
                destination=prof.destination,
                purpose="conversation",
                subject=turn.id,
                owner="local-owner",
                scope="m1",
                digest=content_digest(content),
                classes=frozenset({Classification.PUBLIC}),
                expires_at=now + timedelta(minutes=5),
                review_ref=uuid4(),
            ),
        )
        task = asyncio.create_task(
            gateway.chat_direct(
                request,
                prof,
                grants,
                _SlowTeardownRuntime(),
                settings,
                expected_version=3,  # type: ignore[arg-type]
            )
        )
        while not started.is_set():
            await asyncio.sleep(0.01)
        manager.stop_generation("local-owner", cid, turn.id, 3, now)
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert teardown_done.is_set() is True
        assert db.execution_gate.local_slot.locked() is False


def test_candidate_manifest_cannot_confer_production_trust(tmp_path: Path):
    from ai_assistant.llm.direct_admission import (
        ProductionDirectRuntime,
        verify_not_candidate_manifest,
    )

    manifest_file = tmp_path / "DirectWorker.exe.build-manifest.json"
    manifest_file.write_text('{"kind":"reproducible_candidate","sha256":"' + "a" * 64 + '"}')
    with pytest.raises(GatewayError, match="CANDIDATE_MANIFEST_NOT_TRUSTED"):
        verify_not_candidate_manifest(manifest_file)

    other_file = tmp_path / "candidate.json"
    other_file.write_text('{"kind":"reproducible_candidate","binary":"DirectWorker.exe"}')
    with pytest.raises(GatewayError, match="CANDIDATE_MANIFEST_NOT_TRUSTED"):
        verify_not_candidate_manifest(other_file)

    def missing_enrollment(_chat: bool):
        raise GatewayError("POLICY_UNAVAILABLE")

    prod = ProductionDirectRuntime(enrollment_fn=missing_enrollment)
    assert prod.evaluation_only is False
    assert prod.available_profiles() == ()


def test_direct_runtime_bridge_recovers_after_worker_crash(tmp_path: Path, monkeypatch):
    from threading import Event

    import ai_assistant.llm.direct_eval as direct_eval
    from ai_assistant.llm.direct_eval import (
        ControlledDirectSession,
        DirectRunMetrics,
        DirectRuntimeBridge,
    )

    if not hasattr(ControlledDirectSession, "open"):
        pytest.fail("ControlledDirectSession missing open")
    worker = _fake_pe_worker(tmp_path / "DirectWorker.exe")
    monkeypatch.setattr(direct_eval, "default_model_store", lambda: tmp_path)

    sessions_created: list[object] = []
    outcomes = ["DIRECT_FAILED", "ok"]

    class FakeSession:
        def __init__(self, worker_path, worker_sha256, model_tag, **_kw):
            self.model_tag = model_tag
            self.worker_sha256 = worker_sha256
            self.model_sha256 = "a" * 64
            self.closed = False
            sessions_created.append(self)

        def open(self, *, cancel: Event | None = None) -> None:
            del cancel

        def close(self) -> None:
            self.closed = True

        def run_turn(self, *args, **kwargs):
            action = outcomes.pop(0)
            if action != "ok":
                raise GatewayError(action)
            args[3]("recovered")
            return DirectRunMetrics(
                model_tag=self.model_tag,
                worker_sha256=self.worker_sha256,
                model_sha256=self.model_sha256,
                lpac_sid="S-1-15-2-1",
                loaded_modules={},
                ttft_ms=1.0,
                total_ms=2.0,
                tokens_generated=1,
                tokens_per_sec=10.0,
                peak_working_set_mib=32.0,
                cpu_user_ms=1.0,
                cpu_kernel_ms=0.5,
                free_ram_before_mib=1024.0,
                free_ram_after_mib=1020.0,
            )

    monkeypatch.setattr(direct_eval, "ControlledDirectSession", FakeSession)
    bridge = DirectRuntimeBridge(worker, model_store=tmp_path)
    p1 = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    wire = encode_direct_chat("sys", ("hi",))

    with pytest.raises(GatewayError, match="DIRECT_FAILED"):
        bridge.run_turn(p1, "owner", wire, Event(), lambda _: None, lambda *_: None)
    assert sessions_created[0].closed is True

    chunks: list[str] = []
    bridge.run_turn(p1, "owner", wire, Event(), chunks.append, lambda *_: None)
    assert len(sessions_created) == 2
    assert chunks == ["recovered"]


@pytest.mark.asyncio
async def test_chat_direct_quarantines_on_unconfirmed_cleanup(tmp_path: Path):
    from base64 import urlsafe_b64encode
    from uuid import uuid4

    from ai_assistant.domain.conversations import ConversationManager, TurnSubmission
    from ai_assistant.llm.contracts import Classification, Content, Grant, ModelRequest
    from ai_assistant.llm.contracts import Message as ModelMessage
    from ai_assistant.llm.gateway import ModelGateway
    from ai_assistant.llm.privacy import content_digest
    from ai_assistant.storage.conversations import ConversationRepository
    from ai_assistant.storage.database import Database
    from ai_assistant.storage.records import Conversation

    (tmp_path / "data").mkdir()
    prof = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    token = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    settings = load_local_direct_settings(
        profile=prof.profile,
        unified_chat=True,
        database_url="sqlite:///./data/quarantine.db",
        local_api_token=token,
    )
    with Database.for_settings(settings, project_root=tmp_path) as db:
        gateway = ModelGateway(db)
        manager = ConversationManager(db)
        cid = uuid4()
        now = datetime.now(UTC)
        ConversationRepository(db).create(
            Conversation(id=cid, owner_id="local-owner", title="q", created_at=now, updated_at=now)
        )
        turn, _ = manager.submit(
            "local-owner",
            TurnSubmission(
                conversation_id=cid,
                request_key="k-quarantine",
                expected_revision=1,
                text="Hello",
                mode="conversation",
                provider_profile=prof.key,
            ),
            now,
        )
        manager.claim_generation("local-owner", cid, turn.id, 2, now)

        class _UnconfirmedCleanupRuntime:
            def __init__(self) -> None:
                self.closed = False

            @property
            def evaluation_only(self) -> bool:
                return False

            def available_profiles(self):
                return (prof,)

            def run_turn(
                self,
                profile,
                owner,
                payload,
                cancel,
                emit,
                intent,
                *,
                max_frames=256,
                recheck=None,
                generation=-1,
            ):
                assert generation >= 0
                raise GatewayError("DIRECT_CLEANUP_UNCONFIRMED")

            def close(self) -> None:
                self.closed = True

        rt = _UnconfirmedCleanupRuntime()
        content = Content(text="Hello", scope="m1", classes=frozenset({Classification.PUBLIC}))
        request = ModelRequest(
            owner="local-owner",
            subject=turn.id,
            purpose="conversation",
            messages=(ModelMessage(role="user", content=content),),
        )
        grants = (
            Grant(
                destination=prof.destination,
                purpose="conversation",
                subject=turn.id,
                owner="local-owner",
                scope="m1",
                digest=content_digest(content),
                classes=frozenset({Classification.PUBLIC}),
                expires_at=now + timedelta(minutes=5),
                review_ref=uuid4(),
            ),
        )
        with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
            await gateway.chat_direct(request, prof, grants, rt, settings, expected_version=3)
        assert db.execution_gate.failed is True
        assert rt.closed is True
        with pytest.raises(GatewayError, match="LOCAL_QUARANTINED"):
            await gateway.chat_direct(request, prof, grants, rt, settings, expected_version=3)


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", [False, True])
async def test_speech_rechecks_authorization_before_resume(tmp_path, monkeypatch, revoked):
    from ai_assistant.voice.contracts import VoiceError
    from ai_assistant.voice.jobs import WindowsLpacSpeechRunner

    calls = []

    def authorize(image):
        calls.append(image)
        if revoked and len(calls) == 2:
            raise VoiceError("revoked")

    image = tmp_path / "whisper-cli.exe"

    class Boundary:
        def _run_streams(self, *args, **kwargs):
            kwargs["before_resume"](42)
            calls.append("resumed")
            return 0, b"text", b"", False, False

    runner = WindowsLpacSpeechRunner(authorize)
    monkeypatch.setattr(runner, "_ensure_staged", lambda *a: (Boundary(), tmp_path, image, None))
    if revoked:
        with pytest.raises(VoiceError, match="revoked"):
            await runner.run(image, (), b"audio", seconds=1)
        assert "resumed" not in calls
    else:
        assert await runner.run(image, (), b"audio", seconds=1) == b"text"
        assert calls == [image, image, "resumed"]
