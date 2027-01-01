"""Offline P2-04 voice cases with synthetic audio and paired chat."""

import asyncio
import os
import sys
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import Literal
from uuid import UUID, uuid4
from wave import open as wave_open

import pytest
from fastapi.testclient import TestClient
from test_http_chat import BACKEND, BASE, BROWSER, NATIVE, TOKEN, _session

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database
from ai_assistant.voice.availability import VoiceEnvironment, inspect_voice_environment
from ai_assistant.voice.contracts import (
    MAX_PCM,
    PCM,
    SilenceGate,
    VoiceError,
    VoiceQuarantine,
    transcript,
)
from ai_assistant.voice.jobs import WindowsSpeechRunner
from ai_assistant.voice.service import Voice, VoiceOwner
from ai_assistant.voice.synthetic import SyntheticVoice
from ai_assistant.voice.whisper import Whisper, WhisperArtifacts


@pytest.mark.parametrize("size", [0, 1, MAX_PCM + 2])
def test_pcm_rejects_invalid_or_oversized_audio(size: int) -> None:
    with pytest.raises(VoiceError):
        PCM(bytes(size))


def test_pcm_wav_is_mono_16_bit_16_khz_in_memory() -> None:
    payload = PCM(b"\xf1\xff" * 160)
    with wave_open(BytesIO(payload.wav()), "rb") as stream:
        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (
            1,
            2,
            16000,
        )
        assert stream.readframes(160) == payload.data


@pytest.mark.parametrize("value", ["", "\r\n ", "hello\x00", "a" * 4001])
def test_transcript_rejects_invalid_output(value: str) -> None:
    with pytest.raises(VoiceError):
        transcript(value)


@pytest.mark.parametrize(
    "fault", ["missing", "modified", "malformed", "silent", "blank_audio", "valid", "blocked"]
)
async def test_whisper_checks_artifacts_stdin_output_and_cancellation(
    tmp_path: Path,
    fault: str,
) -> None:
    executable = tmp_path / "whisper-cli.exe"
    model = tmp_path / "ggml-tiny.en.bin"
    digest = sha256(b"dummy").hexdigest()
    executable.write_bytes(b"dummy")
    if fault != "missing":
        model.write_bytes(b"wrong" if fault == "modified" else b"dummy")
    calls: list[tuple[str, ...]] = []
    started = asyncio.Event()

    class Runner:
        async def run(
            self,
            binary: Path,
            arguments: tuple[str, ...],
            data: bytes,
            *,
            seconds: float,
            keep_input: bool = False,
            failure_marker: bytes = b"",
        ) -> bytes:
            assert binary == executable and seconds <= 30 and not keep_input
            assert failure_marker == b"error: failed to read audio file"
            assert data.startswith(b"RIFF")
            calls.append(arguments)
            started.set()
            if fault == "blocked":
                await asyncio.Event().wait()
            if fault == "silent":
                return b"\r\n "
            if fault == "blank_audio":
                return b" [BLANK_AUDIO] \n"
            return b"\xff" if fault == "malformed" else b" hello\n"

    before = set(tmp_path.iterdir())
    whisper = Whisper(WhisperArtifacts(tmp_path, digest, model.name, digest), Runner())
    pcm = PCM(b"\x00\x10\x00\xf0" * 8)
    if fault == "valid":
        assert await whisper.transcribe(pcm) == "hello"
        assert calls == [
            (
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
        ]
    elif fault == "blocked":
        task = asyncio.create_task(whisper.transcribe(pcm))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        diagnostic = {
            "malformed": "malformed",
            "silent": "No speech recognized",
            "blank_audio": "No speech recognized",
            "missing": "unavailable",
            "modified": "digest mismatch",
        }
        with pytest.raises(VoiceError, match=diagnostic[fault]):
            await whisper.transcribe(pcm)
        assert len(calls) == (1 if fault in {"malformed", "silent", "blank_audio"} else 0)
    assert set(tmp_path.iterdir()) == before


def test_whisper_requires_exact_adjacent_dll_enrollment(tmp_path: Path) -> None:
    digest = sha256(b"fixture").hexdigest()
    for name in ("whisper-cli.exe", "ggml-base.en.bin", "whisper.dll"):
        (tmp_path / name).write_bytes(b"fixture")
    with pytest.raises(VoiceError, match="DLL set"):
        WhisperArtifacts(tmp_path, digest, "ggml-base.en.bin", digest).validate()
    enrollment = WhisperArtifacts(
        tmp_path, digest, "ggml-base.en.bin", digest, (("whisper.dll", digest),)
    )
    assert enrollment.validate()[0] == tmp_path / "whisper-cli.exe"
    (tmp_path / "whisper.dll").write_bytes(b"substituted")
    with pytest.raises(VoiceError, match="digest mismatch"):
        enrollment.validate()


@pytest.mark.parametrize("outcome", ["speech", "silence", "failure", "unreadable_input"])
@pytest.mark.skipif(os.name != "nt", reason="The synthetic job exercises Windows pipes.")
async def test_whisper_binary_stdin_and_stdout_through_contained_fixture(
    tmp_path: Path, outcome: str
) -> None:
    executable = Path(sys.executable).resolve()
    digest = sha256(b"fixture").hexdigest()
    for name in ("whisper-cli.exe", "ggml-tiny.en.bin"):
        (tmp_path / name).write_bytes(b"fixture")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    runner = WindowsSpeechRunner(lambda path: None)

    class FixtureRunner:
        async def run(
            self,
            binary: Path,
            arguments: tuple[str, ...],
            data: bytes,
            *,
            seconds: float,
            keep_input: bool = False,
            failure_marker: bytes = b"",
        ) -> bytes:
            assert binary.name == "whisper-cli.exe"
            script = r"""
import io, os, pathlib, sys, wave
outcome, *args = sys.argv[1:]
os.chdir(pathlib.Path(args[1]).parent)
assert args[2:] == ['-f', '-', '-of', 'unused', '-l', 'en', '-t', '2', '-ng', '-nt', '-np']
with wave.open(io.BytesIO(sys.stdin.buffer.read()), 'rb') as audio:
    assert audio.getframerate() == 16000 and audio.readframes(16) == b'\x00\x10\x00\xf0' * 8
if outcome == 'failure':
    sys.exit(3)
if outcome == 'unreadable_input':
    sys.stderr.buffer.write(b"error: failed to read audio file '-'\n")
if outcome == 'speech':
    sys.stdout.buffer.write(' fixture caf\u00e9\n'.encode('utf-8'))
"""
            return await runner.run(
                executable,
                ("-I", "-B", "-c", script, outcome, *arguments),
                data,
                seconds=seconds,
                keep_input=keep_input,
                failure_marker=failure_marker,
            )

    whisper = Whisper(
        WhisperArtifacts(tmp_path, digest, "ggml-tiny.en.bin", digest), FixtureRunner()
    )
    audio = PCM(b"\x00\x10\x00\xf0" * 8)
    if outcome == "speech":
        assert await whisper.transcribe(audio) == "fixture café"
    else:
        message = "No speech recognized" if outcome == "silence" else "Speech process failed"
        with pytest.raises(VoiceError, match=message):
            await whisper.transcribe(audio)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize(
    "pcm",
    [
        PCM(b"\x00\x00" * 16000),  # Exact zero signal
        PCM(b"\x10\x00\xf0\xff" * 8000),  # Low-amplitude near-silence (peak=16)
        PCM(b"\xf4\x01" + (b"\x00\x00" * 15999)),  # Isolated impulse in silence (rms < 32)
        PCM(b"\x00\x04" * 8000),  # Constant DC offset (ac_rms=0)
    ],
)
async def test_whisper_rejects_zero_signal_and_near_silence_before_subprocess(
    tmp_path: Path, pcm: PCM
) -> None:
    digest = sha256(b"fixture").hexdigest()
    for name in ("whisper-cli.exe", "ggml-tiny.en.bin"):
        (tmp_path / name).write_bytes(b"fixture")
    launched = False

    class NoLaunchRunner:
        async def run(self, *_args: object, **_kwargs: object) -> bytes:
            nonlocal launched
            launched = True
            return b"you"

    whisper = Whisper(
        WhisperArtifacts(tmp_path, digest, "ggml-tiny.en.bin", digest), NoLaunchRunner()
    )
    with pytest.raises(VoiceError, match="No speech recognized"):
        await whisper.transcribe(pcm)
    assert not launched


async def test_whisper_accepts_quiet_speech_and_preserves_valid_words(tmp_path: Path) -> None:
    digest = sha256(b"fixture").hexdigest()
    for name in ("whisper-cli.exe", "ggml-tiny.en.bin"):
        (tmp_path / name).write_bytes(b"fixture")

    class ValidRunner:
        async def run(self, *_args: object, **_kwargs: object) -> bytes:
            return b" you can proceed \n"

    # Peak=256, RMS=256, AC-RMS=256 passes the conservative silence gate.
    quiet_speech = PCM(b"\x00\x01\x00\xff" * 4000)
    whisper = Whisper(WhisperArtifacts(tmp_path, digest, "ggml-tiny.en.bin", digest), ValidRunner())
    assert await whisper.transcribe(quiet_speech) == "you can proceed"


def test_silence_gate_rejects_invalid_thresholds() -> None:
    for kwargs in ({"min_peak": 0}, {"min_rms": 0.0}, {"min_ac_rms": -1.0}):
        with pytest.raises(VoiceError, match="Invalid silence threshold"):
            SilenceGate(**kwargs)


def mock_settings() -> Settings:
    return Settings(
        local_api_token=TOKEN,
        app_env="test",
        database_url=":memory:",
        default_model_provider="mock",
    )


@pytest.mark.parametrize("qualified", [True, False])
def test_requested_native_voice_status_requires_policy_and_authenticated_ready(
    tmp_path, monkeypatch, qualified
):
    from ai_assistant.api import app as application
    from ai_assistant.llm.contracts import GatewayError

    digest = "d" * 64
    called = Event()
    probed = Event()

    def require_policy(actual):
        assert actual == digest
        called.set()
        if not qualified:
            raise GatewayError("VOICE_NOT_QUALIFIED")

    async def probe(_self, *, voice_enrollment):
        assert voice_enrollment == digest
        probed.set()

    monkeypatch.setattr(application, "load_enrollment", lambda: (None, digest))
    monkeypatch.setattr(application, "require_voice_policy", require_policy)
    monkeypatch.setattr(application.DesktopSupervisor, "probe", probe)
    settings = Settings(local_api_token=TOKEN)
    with (
        Database.open(tmp_path / "voice-status.db", trusted_root=tmp_path) as db,
        TestClient(create_app(settings, db, native_voice_requested=True), base_url=BASE) as client,
    ):
        assert called.wait(2)
        if qualified:
            assert probed.wait(2)
        response = client.get("/api/v1/voice", headers=_session(client)).json()
        assert response["mode"] == ("local" if qualified else "disabled")
        assert response["input_enabled"] is qualified
        assert response["playback_enabled"] is False
        assert response["input_state"] == (
            "ready_qualified" if qualified else "pending_hardware_qualification"
        )
        assert response["playback_state"] == "disabled_by_config"
        assert response["state"] == (
            "ready_qualified" if qualified else "pending_hardware_qualification"
        )
        assert probed.is_set() == qualified


@pytest.mark.skipif(os.name != "nt", reason="The synthetic job exercises Windows pipes.")
async def test_speech_job_uses_memory_pipes_and_terminates_blocked_synthetic_child() -> None:
    executable = Path(sys.executable).resolve()
    launches: list[Path] = []
    runner = WindowsSpeechRunner(launches.append)
    output = await runner.run(
        executable,
        ("-I", "-B", "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"),
        b"synthetic job data",
        seconds=5,
    )
    assert output == b"synthetic job data"
    with pytest.raises(TimeoutError):
        await runner.run(
            executable,
            ("-I", "-B", "-c", "import time; time.sleep(30)"),
            b"synthetic job data",
            seconds=0.2,
        )
    assert launches == [executable, executable]


def poll(
    client: TestClient,
    headers: dict[str, str],
    route: str,
    phase: str,
) -> dict[str, str]:
    deadline = monotonic() + 4
    while monotonic() < deadline:
        response = client.get(route, headers=headers)
        assert response.status_code == 200, response.text
        data: dict[str, str] = response.json()
        if data["phase"] == phase:
            return data
        sleep(0.025)
    pytest.fail(f"Voice did not reach {phase!r}.")


def test_default_voice_disabled_and_browser_origin_required() -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        assert client.get("/api/v1/voice", headers=NATIVE).status_code == 403
        assert client.get("/api/v1/voice", headers=BROWSER).status_code == 401
        headers = _session(client)
        response = client.get("/api/v1/voice", headers=headers)
        data = response.json()
        assert data["mode"] == "disabled"
        assert data["state"] == "disabled_by_config"
        assert "ALLOW_LOCAL_VOICE=false" in data["reason"]
        env = inspect_voice_environment()
        assert env.comtypes_installed is True
        if env.whisper_installed and env.model_installed:
            assert data["missing_dependencies"] == []
            assert data["unenrolled_artifacts"] == ["whisper.cpp", "whisper_model"]
        assert "not applicable" not in data["reason"].lower()
        serialized = response.text.lower()
        assert "users" not in serialized and "vendor" not in serialized and ":\\" not in serialized
        assert response.headers["permissions-policy"] == "microphone=(), camera=()"
        assert "no-store" in response.headers["cache-control"]
        path = f"/api/v1/conversations/{uuid4()}/voice/capture"
        assert client.post(path, headers=headers, json={"gesture": True}).status_code == 403
        headers["Origin"] = "https://example.invalid"
        assert client.post(path, headers=headers, json={"gesture": True}).status_code == 403


@pytest.mark.parametrize(
    ("env", "expected_state", "expected_missing", "expected_unenrolled"),
    [
        (
            VoiceEnvironment(
                comtypes_installed=True,
                whisper_installed=True,
                model_installed=True,
                artifacts_enrolled=False,
                hardware_qualified=False,
                runtime_enabled=False,
            ),
            "disabled_by_config",
            [],
            ["whisper.cpp", "whisper_model"],
        ),
        (
            VoiceEnvironment(
                comtypes_installed=False,
                whisper_installed=False,
                model_installed=False,
                artifacts_enrolled=False,
                hardware_qualified=False,
                runtime_enabled=True,
            ),
            "missing_dependency",
            ["comtypes", "whisper.cpp", "whisper_model"],
            [],
        ),
        (
            VoiceEnvironment(
                comtypes_installed=True,
                whisper_installed=True,
                model_installed=True,
                artifacts_enrolled=False,
                hardware_qualified=False,
                runtime_enabled=True,
            ),
            "artifacts_not_enrolled",
            [],
            ["whisper.cpp", "whisper_model"],
        ),
        (
            VoiceEnvironment(
                comtypes_installed=True,
                whisper_installed=True,
                model_installed=True,
                artifacts_enrolled=True,
                hardware_qualified=False,
                runtime_enabled=True,
            ),
            "pending_hardware_qualification",
            [],
            [],
        ),
        (
            VoiceEnvironment(
                comtypes_installed=True,
                whisper_installed=True,
                model_installed=True,
                artifacts_enrolled=True,
                hardware_qualified=True,
                runtime_enabled=True,
            ),
            "agent_unavailable",
            [],
            [],
        ),
    ],
)
def test_voice_availability_distinguishes_installed_disabled_and_unqualified_states(
    env: VoiceEnvironment,
    expected_state: str,
    expected_missing: list[str],
    expected_unenrolled: list[str],
) -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db, voice_probe=lambda: env),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        headers = _session(client)
        data = client.get("/api/v1/voice", headers=headers).json()
        assert data["mode"] == "disabled"
        assert data["state"] == expected_state
        assert data["missing_dependencies"] == expected_missing
        assert data["unenrolled_artifacts"] == expected_unenrolled
        if expected_state == "disabled_by_config":
            assert "installed" in data["reason"].lower()
            assert "missing" not in data["reason"].lower()


def test_voice_quarantined_gate_reports_agent_unavailable() -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db, voice_fixture=SyntheticVoice()),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        headers = _session(client)
        assert client.get("/api/v1/voice", headers=headers).json()["state"] == "ready_synthetic"
        with db.execution_gate.lock:
            db.execution_gate.failed = True
        degraded = client.get("/api/v1/voice", headers=headers).json()
        assert degraded["mode"] == "disabled"
        assert degraded["state"] == "agent_unavailable"
        assert "quarantined" in degraded["reason"].lower()


def test_paired_capture_edit_confirm_existing_chat_and_stop_speaking() -> None:
    spoken: list[str] = []
    playing, stopped = Event(), Event()

    async def playback(text: str) -> None:
        spoken.append(text)
        playing.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db, voice_fixture=SyntheticVoice(speak=playback)),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        auth = _session(client)
        chat = client.post("/api/v1/conversations", headers=auth, json={}).json()
        base = f"/api/v1/conversations/{chat['id']}"
        assert (
            client.post(base + "/voice/capture", headers=auth, json={"gesture": False}).status_code
            == 409
        )
        record = client.post(base + "/voice/capture", headers=auth, json={"gesture": True})
        assert record.status_code == 202, record.text
        lease = record.json()["lease_id"]
        path = base + "/voice/" + lease
        poll(client, auth, path, "recording")
        assert client.get(path, headers=NATIVE).status_code == 403
        assert client.get(base + "/voice/" + str(uuid4()), headers=auth).status_code == 409
        assert (
            client.post(path + "/command", headers=auth, json={"action": "finish"}).status_code
            == 200
        )
        preview = poll(client, auth, path, "preview")
        assert preview["preview"] == "Synthetic voice transcript."
        assert client.get(base, headers=auth).json()["messages"] == []
        message_headers = {**auth, "Idempotency-Key": "confirmed-voice", "X-Voice-Lease": lease}
        body = {
            "text": "I edited the transcript.",
            "expected_revision": chat["revision"],
            "mode": "conversation",
        }
        response = client.post(base + "/messages", headers=message_headers, json=body)
        assert response.status_code == 202, response.text
        turn = response.json()
        assert (
            client.post(base + "/messages", headers=message_headers, json=body).status_code == 200
        )
        messages = client.get(base, headers=auth).json()["messages"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        assert messages[0]["content"] == body["text"]
        assert "Synthetic voice transcript." not in str(messages)
        bad = client.post(base + "/voice/speak", headers=auth, json={"turn_id": str(uuid4())})
        assert bad.status_code == 404
        response = client.post(
            base + "/voice/speak", headers=auth, json={"turn_id": turn["turn_id"]}
        )
        assert response.status_code == 202, response.text
        assert playing.wait(2)
        route = base + "/voice/" + response.json()["lease_id"] + "/command"
        assert client.post(route, headers=auth, json={"action": "stop_speaking"}).status_code == 200
        assert stopped.wait(2)
        assert spoken == [messages[1]["content"]]
        assert (
            db.read(lambda c: c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
            == 0
        )


@pytest.mark.parametrize("mode", ["auto", "action", None])
def test_confirmed_voice_text_is_refused_outside_conversation_mode(mode: str | None) -> None:
    """A spoken `/task` never becomes a task, and the refusal leaves the recording unused."""
    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db, voice_fixture=SyntheticVoice()),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        auth = _session(client)
        chat = client.post("/api/v1/conversations", headers=auth, json={}).json()
        base = f"/api/v1/conversations/{chat['id']}"
        lease = client.post(base + "/voice/capture", headers=auth, json={"gesture": True}).json()[
            "lease_id"
        ]
        path = base + "/voice/" + lease
        poll(client, auth, path, "recording")
        client.post(path + "/command", headers=auth, json={"action": "finish"})
        poll(client, auth, path, "preview")

        headers = {**auth, "Idempotency-Key": "spoken-task", "X-Voice-Lease": lease}
        body: dict[str, object] = {
            "text": "/task system_health",
            "expected_revision": chat["revision"],
        }
        if mode is not None:
            body["mode"] = mode
        refused = client.post(base + "/messages", headers=headers, json=body)
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "VOICE_CONVERSATION_ONLY"
        assert client.get("/api/v1/tasks", headers=auth).json()["items"] == []
        assert client.get(base, headers=auth).json()["messages"] == []
        assert client.get(path, headers=auth).json()["phase"] == "preview"

        # The same recording in the mode Conversation is ordinary text, not a task.
        spoken = {**body, "mode": "conversation"}
        headers["Idempotency-Key"] = "spoken-chat"
        accepted = client.post(base + "/messages", headers=headers, json=spoken)
        assert accepted.status_code == 202, accepted.text
        assert accepted.json()["linked_task_id"] is None
        assert client.get("/api/v1/tasks", headers=auth).json()["items"] == []
        messages = client.get(base, headers=auth).json()["messages"]
        assert messages[0]["content"] == "/task system_health"
        assert all(item["linked_task_id"] is None for item in messages)


def test_typed_task_without_voice_lease_still_starts_a_task() -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(mock_settings(), db, voice_fixture=SyntheticVoice()),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        auth = _session(client)
        chat = client.post("/api/v1/conversations", headers=auth, json={}).json()
        response = client.post(
            f"/api/v1/conversations/{chat['id']}/messages",
            headers={**auth, "Idempotency-Key": "typed-task"},
            json={"text": "/task system_health", "expected_revision": chat["revision"]},
        )
        assert response.status_code == 202, response.text
        assert response.json()["linked_task_id"] is not None


@pytest.mark.parametrize(
    "case",
    [
        "capture",
        "transcription",
        "speech",
        "session",
        "expire",
        "stop_capture",
        "stop_transcription",
        "stop_speech",
    ],
)
async def test_scope_cancellation_invalidates_late_output(case: str) -> None:
    entering = asyncio.Event()
    cleaned = asyncio.Event()
    now = 10.0
    active = True

    async def stage() -> None:
        entering.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return
        finally:
            cleaned.set()

    async def capture(finished: asyncio.Event, ready: object) -> PCM:
        assert callable(ready)
        ready()
        if case in ("capture", "session", "expire", "stop_capture"):
            await stage()
        else:
            await finished.wait()
        return PCM(b"\x01\x00")

    async def transcribe(audio: PCM) -> str:
        await stage()
        return "late transcript"

    async def speak(text: str) -> None:
        await stage()

    with Database.open() as db:
        voice = Voice(
            db,
            SyntheticVoice(capture=capture, transcribe=transcribe, speak=speak),
            clock=lambda: now,
        )
        owner, chat = VoiceOwner("owner", 1), uuid4()
        lease = (
            voice.speak(owner, chat, lambda: active, "Synthetic reply")
            if case in ("speech", "stop_speech")
            else voice.start(owner, chat, lambda: active)
        )
        if case in ("transcription", "stop_transcription"):
            for _ in range(10):
                if lease.phase == "recording":
                    break
                await asyncio.sleep(0)
            voice.change(owner, chat, lease.id, "finish")
        await asyncio.wait_for(entering.wait(), 2)
        with pytest.raises(VoiceError):
            voice.status(VoiceOwner("owner", 2), chat, lease.id)
        with pytest.raises(VoiceError):
            voice.start(owner, chat, lambda: active)
        if case == "session":
            active = False
            voice.reap()
        elif case == "expire":
            now += 31
            voice.reap()
        elif case.startswith("stop_"):
            from ai_assistant.api.services import Services

            Services(db, mock_settings()).execution.stop("owner", activate=True, generation=None)
            voice.reap()
        else:
            action: dict[
                str, Literal["cancel_capture", "cancel_transcription", "stop_speaking"]
            ] = {
                "speech": "stop_speaking",
                "capture": "cancel_capture",
                "transcription": "cancel_transcription",
            }
            voice.change(owner, chat, lease.id, action[case])
        assert lease.job is not None
        await asyncio.wait_for(lease.job, 2)
        assert cleaned.is_set()
        assert lease.phase == "cancelled" and lease.text is None
        assert db.execution_gate.local_slot.acquire(blocking=False)
        db.execution_gate.local_slot.release()


@pytest.mark.parametrize("case", ["device", "empty", "contention"])
async def test_device_failure_empty_transcript_and_local_compute_contention(case: str) -> None:
    stt_called = False

    async def capture(done: asyncio.Event, ready: object) -> PCM:
        if case == "device":
            raise VoiceError("synthetic device unavailable")
        assert callable(ready)
        ready()
        await done.wait()
        return PCM(b"\x01\x00")

    async def transcribe(audio: PCM) -> str:
        nonlocal stt_called
        stt_called = True
        return ""

    with Database.open() as db:
        voice = Voice(db, SyntheticVoice(capture=capture, transcribe=transcribe))
        owner, chat = VoiceOwner("owner", 1), uuid4()
        if case == "contention":
            assert db.execution_gate.local_slot.acquire(blocking=False)
        try:
            lease = voice.start(owner, chat, lambda: True)
            if case != "device":
                await asyncio.sleep(0)
                voice.change(owner, chat, lease.id, "finish")
            assert lease.job is not None
            await asyncio.wait_for(lease.job, 2)
            assert lease.phase == "failed" and lease.text is None
            assert stt_called == (case == "empty")
        finally:
            if case == "contention":
                db.execution_gate.local_slot.release()


async def test_playback_stop_reports_cleanup_pending_and_quarantines_unconfirmed_stop() -> None:
    entered = asyncio.Event()

    async def speak(text: str) -> None:
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise VoiceQuarantine("Synthetic cleanup failure.")

    with Database.open() as db:
        voice = Voice(db, SyntheticVoice(speak=speak))
        owner, chat = VoiceOwner("owner", 1), uuid4()
        lease = voice.speak(owner, chat, lambda: True, "Synthetic reply")
        await asyncio.wait_for(entered.wait(), 2)
        voice.change(owner, chat, lease.id, "stop_speaking")
        assert lease.phase == "cancelled" and not lease.quiesced
        assert lease.job is not None
        await asyncio.gather(lease.job, return_exceptions=True)
        assert lease.quarantined and not lease.quiesced and db.execution_gate.failed


def test_input_only_voice_keeps_capture_active_when_playback_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ai_assistant.api.app as application

    digest = "a" * 64
    monkeypatch.setattr(application, "load_enrollment", lambda: (None, digest))
    monkeypatch.setattr(application, "require_voice_policy", lambda received: None)

    async def fake_probe(_self, *, voice_enrollment):
        assert voice_enrollment == digest

    monkeypatch.setattr(application.DesktopSupervisor, "probe", fake_probe)

    recorded = False

    async def capture(done: asyncio.Event, ready: object) -> PCM:
        nonlocal recorded
        recorded = True
        assert callable(ready)
        ready()
        await done.wait()
        return PCM(b"\x00\x40\x00\xc0" * 1600)

    async def transcribe(audio: PCM) -> str:
        assert not SilenceGate().is_silent(audio)
        wav_bytes = audio.wav()
        assert wav_bytes.startswith(b"RIFF")
        return "Hello microphone check."

    async def speak(text: str) -> None:
        raise AssertionError("Playback must stay disabled for input-only voice.")

    async def exercise() -> None:
        settings = Settings(local_api_token=TOKEN)
        with (
            Database.open(tmp_path / "input-only.db", trusted_root=tmp_path) as db,
            TestClient(
                create_app(settings, db, native_voice_requested=True),
                base_url=BASE,
                backend_options=BACKEND,
            ) as client,
        ):
            headers = _session(client)
            deadline = monotonic() + 3.0
            availability: dict[str, object] = {}
            while monotonic() < deadline:
                availability = client.get("/api/v1/voice", headers=headers).json()
                if availability.get("mode") == "local":
                    break
                sleep(0.05)
            assert availability["input_enabled"] is True
            assert availability["playback_enabled"] is False
            assert availability["input_state"] == "ready_qualified"
            assert availability["playback_state"] == "disabled_by_config"

            chat_id = client.post("/api/v1/conversations", headers=headers, json={}).json()["id"]
            fake_speak_resp = client.post(
                f"/api/v1/conversations/{chat_id}/voice/speak",
                headers=headers,
                json={"turn_id": str(uuid4())},
            )
            assert fake_speak_resp.status_code == 403
            assert fake_speak_resp.json()["error"]["code"] == "VOICE_DISABLED"

            # Independently verify in-memory Voice lifecycle without touching physical mic/files.
            input_voice = Voice(
                db, SyntheticVoice(capture=capture, transcribe=transcribe, speak=speak)
            )
            owner = VoiceOwner("owner", 1)
            lease = input_voice.start(owner, UUID(chat_id), lambda: True)
            for _ in range(20):
                if lease.phase == "recording":
                    break
                await asyncio.sleep(0.01)
            assert lease.phase == "recording"
            input_voice.change(owner, UUID(chat_id), lease.id, "finish")
            assert lease.job is not None
            await asyncio.wait_for(lease.job, 2.0)
            assert recorded
            assert lease.phase == "preview"
            assert lease.text == "Hello microphone check."
            assert not any(tmp_path.rglob("*.wav"))

    asyncio.run(exercise())


def test_playback_env_detection_remains_distinct_from_whisper_prerequisites() -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(
                mock_settings(),
                db,
                voice_probe=lambda: VoiceEnvironment(
                    comtypes_installed=True,
                    whisper_installed=True,
                    model_installed=True,
                    artifacts_enrolled=True,
                    hardware_qualified=False,
                    runtime_enabled=True,
                    sapi_host_installed=False,
                ),
            ),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        headers = _session(client)
        data = client.get("/api/v1/voice", headers=headers).json()
        assert data["input_state"] == "pending_hardware_qualification"
        assert data["playback_state"] == "missing_dependency"
        assert data["missing_dependencies"] == []
        env = inspect_voice_environment()
        assert env.recommended_model == "ggml-tiny.en.bin"


@pytest.mark.parametrize("interrupted_first", [True])
def test_repeated_voice_conversation_edit_preview_local_cloud_and_interrupt(
    tmp_path: Path, interrupted_first: bool
) -> None:
    import httpx
    from test_live_browser_chat import _openai_sse_chunks

    from ai_assistant.api.services import Services
    from ai_assistant.config import load_live_chat_settings
    from ai_assistant.llm.profiles import QUALIFIED_LIVE_CHAT_KEYS, get_live_chat_profile
    from ai_assistant.voice.contracts import PCM

    del interrupted_first
    spoken_texts: list[str] = []
    speak_started = asyncio.Event()
    speak_stopped = asyncio.Event()

    async def capture(done: asyncio.Event, ready: object) -> PCM:
        assert callable(ready)
        ready()
        await done.wait()
        return PCM(b"\x00\x30\x00\xd0" * 1600)

    transcripts = iter(["initial transcript", "check cloud weather"])

    async def transcribe(_audio: PCM) -> str:
        return next(transcripts)

    async def speak(text: str) -> None:
        spoken_texts.append(text)
        if len(spoken_texts) == 1:
            speak_started.set()
            try:
                await asyncio.Event().wait()
            except BaseException:
                speak_stopped.set()
                raise

    (tmp_path / "data").mkdir()
    env = tmp_path / ".env"
    env.write_text(
        "ENABLE_LIVE_CHAT=true\nOPENAI_API_KEY=sk-test-1234567890abcdefghijklmnop\n",
        encoding="utf-8",
    )
    settings = load_live_chat_settings(
        env,
        local_api_token=TOKEN,
        unified_chat=True,
        database_url="sqlite:///./data/voice_repeat.db",
    )
    prof_key = QUALIFIED_LIVE_CHAT_KEYS[0]
    live_prof = get_live_chat_profile(prof_key, datetime.now(UTC))

    def _cloud_transport(request: httpx.Request) -> httpx.Response:
        chunks = _openai_sse_chunks(
            ["Cloud answer ", "confirmed."],
            model=live_prof.destination.model,
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=httpx.ByteStream(b"".join(chunks)),
        )

    async def exercise() -> None:
        with Database.for_settings(settings, project_root=tmp_path) as db:
            voice = Voice(db, SyntheticVoice(capture=capture, transcribe=transcribe, speak=speak))
            services = Services(
                db,
                settings,
                live_transports={"openai": httpx.MockTransport(_cloud_transport)},
            )
            services.reconcile_startup()
            chat = services.create_chat("local-owner", "Voice loop")
            owner = VoiceOwner("local-owner", 1)

            # Turn 1: PTT capture -> preview -> edited text -> offline task -> playback -> interrupt
            lease1 = voice.start(owner, chat.id, lambda: True)
            for _ in range(30):
                if lease1.phase == "recording":
                    break
                await asyncio.sleep(0.01)
            assert lease1.phase == "recording"
            voice.change(owner, chat.id, lease1.id, "finish")
            assert lease1.job is not None
            await asyncio.wait_for(lease1.job, 2.0)
            assert lease1.phase == "preview"
            assert lease1.text == "initial transcript"
            voice.change(owner, chat.id, lease1.id, "discard")
            assert lease1.phase == "cancelled" and lease1.quiesced

            spoken1 = voice.speak(owner, chat.id, lambda: True, "First offline spoken reply")
            await asyncio.wait_for(speak_started.wait(), 2.0)
            voice.change(owner, chat.id, spoken1.id, "stop_speaking")
            assert spoken1.job is not None
            await asyncio.wait_for(spoken1.job, 2.0)
            assert speak_stopped.is_set()
            assert spoken1.phase == "cancelled" and spoken1.quiesced

            # Turn 2: Second capture -> preview -> explicit cloud reply (fake) -> playback.
            lease2 = voice.start(owner, chat.id, lambda: True)
            for _ in range(30):
                if lease2.phase == "recording":
                    break
                await asyncio.sleep(0.01)
            assert lease2.phase == "recording"
            voice.change(owner, chat.id, lease2.id, "finish")
            assert lease2.job is not None
            await asyncio.wait_for(lease2.job, 2.0)
            assert lease2.phase == "preview"
            assert lease2.text == "check cloud weather"
            edited = f"{lease2.text} please"

            from ai_assistant.api.schemas import ChatConsentRequest, MessageRequest

            assert live_prof.destination.provider == "openai"
            consent = services.request_live_consent(
                "local-owner",
                chat.id,
                ChatConsentRequest(
                    profile_key=prof_key, text=edited, expected_revision=1, confirmed=True
                ),
                session="laptop:1",
            )
            submit_key = str(uuid4())
            turn, _ = voice.confirm(
                owner,
                chat.id,
                lease2.id,
                submit_key,
                lambda: services.submit_message(
                    "local-owner",
                    chat.id,
                    submit_key,
                    MessageRequest(
                        text=edited,
                        expected_revision=1,
                        mode="conversation",
                        provider_profile=prof_key,
                        consent_id=consent.consent_id,
                        consent_digest=consent.context_digest,
                    ),
                    session="laptop:1",
                ),
            )
            assert lease2.phase == "submitted" and lease2.text is None
            done_turn = await services.schedule_turn(
                "local-owner",
                chat.id,
                turn,
                MessageRequest(
                    text=edited,
                    expected_revision=1,
                    mode="conversation",
                    provider_profile=prof_key,
                    consent_id=consent.consent_id,
                    consent_digest=consent.context_digest,
                ),
                lambda _frag: asyncio.sleep(0),
            )
            assert done_turn.state == "COMPLETED"
            reply_text = services.spoken_reply("local-owner", chat.id, turn.turn_id)
            assert "Cloud answer confirmed." in reply_text
            spoken2 = voice.speak(owner, chat.id, lambda: True, reply_text)
            assert spoken2.job is not None
            await asyncio.wait_for(spoken2.job, 2.0)
            assert spoken2.phase == "completed" and spoken2.quiesced
            await voice.close()
            await services.shutdown()
            assert not any(tmp_path.rglob("*.wav"))

    asyncio.run(exercise())
