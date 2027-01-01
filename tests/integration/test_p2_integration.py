"""P2-05 integrated offline concurrency, desktop IPC bridge, and per-user voice bridge tests."""

import asyncio
import ctypes as c
import hmac
import json
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from threading import Barrier, Event, Thread
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from test_desktop_execution import snapshot as fixture_snapshot
from test_desktop_ipc import identity, pipes
from test_http_chat import BACKEND, BASE, TOKEN
from test_p107_runtime import AT, attempts, make_worker, submit
from test_voice_conversation import _session, mock_settings, poll

from ai_assistant.api.app import create_app
from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.desktop import uia
from ai_assistant.desktop.__main__ import run_agent
from ai_assistant.desktop.interlock import CrossProcessInterlock
from ai_assistant.desktop.protocol import (
    Channel,
    CleanupFailed,
    IPCError,
    Message,
    VoiceCaptureStartPayload,
    authenticate,
    decode,
    write_frame,
)
from ai_assistant.desktop.session import Process, WindowsIdentity, validate_pair
from ai_assistant.desktop.supervisor import AgentEndpoint, DesktopSupervisor
from ai_assistant.desktop.target import (
    INDICATOR_ID,
    INSTANCE_PREFIX,
    SET_ON_ID,
    WINDOW_CLASS,
    Indicator,
    Snapshot,
    Target,
    require_target,
)
from ai_assistant.desktop.uia import ComtypesControls, WindowsIndicatorReader
from ai_assistant.domain.lifecycle import StopActive, Verification
from ai_assistant.runtime.executor import Fixture, RunningTool
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Attempt, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.desktop_fixture import SET_ON, IpcIndicatorBridge
from ai_assistant.tools.policy import digest
from ai_assistant.voice.bridge import AgentAudioBridge, LocalAgentAudioHandler
from ai_assistant.voice.capture import AudioStream, WasapiCapture
from ai_assistant.voice.contracts import PCM, VoiceError, VoiceQuarantine
from ai_assistant.voice.jobs import SpeechRunner
from ai_assistant.voice.sapi import Sapi
from ai_assistant.voice.service import Voice, VoiceOwner
from ai_assistant.voice.whisper import Whisper, WhisperArtifacts

KEY = b"p" * 32


def _setup_ipc_agent(
    observer: WindowsIndicatorReader | Any | None = None,
    audio_handler_factory: Callable[[Callable[[], None]], Any] | None = None,
    *,
    cleanup_ok: bool = True,
    fail_recheck_after: int | None = None,
) -> tuple[Callable[[bytes], Awaitable[AgentEndpoint]], list[list[bytes]]]:
    """Build an in-memory authenticated AgentEndpoint factory wrapping ``run_agent``."""
    binding = validate_pair(identity(1), identity(2))
    wire_frames: list[list[bytes]] = []

    async def open_endpoint(secret: bytes) -> AgentEndpoint:
        core_pipe, agent_pipe = pipes()
        observed_frames: list[bytes] = []
        wire_frames.append(observed_frames)
        orig_write = agent_pipe.write
        orig_core_write = core_pipe.write

        async def traced_agent_write(data: bytes) -> None:
            observed_frames.append(data)
            await orig_write(data)

        async def traced_core_write(data: bytes) -> None:
            observed_frames.append(data)
            await orig_core_write(data)

        agent_pipe.write = traced_agent_write  # type: ignore[method-assign]
        core_pipe.write = traced_core_write  # type: ignore[method-assign]

        checks = 0

        def recheck() -> None:
            nonlocal checks
            checks += 1
            if fail_recheck_after is not None and checks >= fail_recheck_after:
                raise IPCError("Synthetic console session locked or peer changed.")

        audio_handler = (
            audio_handler_factory(recheck) if audio_handler_factory is not None else None
        )
        agent_task = asyncio.create_task(
            run_agent(
                agent_pipe,
                secret,
                binding,
                recheck,
                fixture_observer=observer,
                audio_handler=audio_handler,
            )
        )

        class Endpoint:
            pipe = core_pipe

            def __init__(self) -> None:
                self.binding = binding

            def recheck(self) -> None:
                recheck()

            def alive(self) -> bool:
                return True

            async def cleanup(self) -> bool:
                agent_pipe.close()
                core_pipe.close()
                if not agent_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(agent_task), timeout=0.05)
                    except (TimeoutError, Exception):
                        agent_task.cancel()
                await asyncio.gather(agent_task, return_exceptions=True)
                if audio_handler is not None:
                    audio_ok = await audio_handler.close()
                    return cleanup_ok and audio_ok
                return cleanup_ok

        return Endpoint()

    return open_endpoint, wire_frames


@pytest.mark.parametrize(
    "case",
    [
        "stop_before_grant",
        "stop_before_claim",
        "stop_during_out_of_lock_recheck",
        "stop_in_claim_to_invoke_gap",
        "stop_after_invoke_lost_ack",
        "cleanup_unconfirmed_quarantines",
    ],
)
async def test_cross_process_interlock_stop_ordering_and_gap_containment(
    case: str,
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    captured: list[UUID] = []
    now = AT

    async def wait() -> Document:
        await release.wait()
        return {"status": "ok"}

    def start(attempt: UUID, _: Document) -> RunningTool:
        captured.append(attempt)
        entered.set()
        return RunningTool(wait)

    with Database.open() as db:
        fixture = Fixture(start, lambda _a, _s: Verification(verdict="verified", reference="ok"))
        worker, control = make_worker(db, fixture=fixture)
        task = submit(worker)
        await worker.tick()
        dispatch = asyncio.create_task(worker.tick())
        await asyncio.wait_for(entered.wait(), 2)
        interlock = CrossProcessInterlock(db, task, captured[0], lambda: now)
        expires = now + timedelta(seconds=5)
        target_digest = "a" * 64
        invoke_called = False
        job_killed = False

        def fake_kill(*, succeed: bool = True) -> bool:
            nonlocal job_killed
            job_killed = True
            return succeed

        try:
            if case == "stop_before_grant":
                control.stop("owner", activate=True, generation=None)
                with pytest.raises((IPCError, StopActive)):
                    interlock.issue_grant(expires, target_digest)
                assert interlock.abort_or_revoke() == "not_started"
            elif case == "stop_before_claim":
                grant = interlock.issue_grant(expires, target_digest)
                control.stop("owner", activate=True, generation=None)
                with pytest.raises((IPCError, StopActive)):
                    interlock.begin_claim(grant)
                assert interlock.abort_or_revoke() == "not_started"
            elif case == "stop_during_out_of_lock_recheck":
                grant = interlock.issue_grant(expires, target_digest)
                recheck_entered = Barrier(2, timeout=2)
                release_recheck = Barrier(2, timeout=2)
                worker_error: list[BaseException] = []

                def slow_recheck() -> None:
                    recheck_entered.wait()
                    release_recheck.wait()

                def do_invoke() -> str:
                    nonlocal invoke_called
                    invoke_called = True
                    return "done"

                def run_bounded() -> None:
                    try:
                        interlock.execute_bounded(
                            grant, recheck_target=slow_recheck, invoke=do_invoke
                        )
                    except BaseException as exc:
                        worker_error.append(exc)

                thread = Thread(target=run_bounded)
                thread.start()
                recheck_entered.wait()
                # Stop runs without blocking on the slow out-of-lock target recheck.
                control.stop("owner", activate=True, generation=None)
                release_recheck.wait()
                thread.join(2)
                assert not invoke_called
                assert len(worker_error) == 1 and isinstance(
                    worker_error[0], (IPCError, StopActive)
                )
                assert interlock.abort_or_revoke() == "not_started"
            elif case == "stop_in_claim_to_invoke_gap":
                grant = interlock.issue_grant(expires, target_digest)
                gap_entered = Barrier(2, timeout=2)
                gap_release = Barrier(2, timeout=2)
                gap_error: list[BaseException] = []

                def before_invoke() -> None:
                    gap_entered.wait()
                    gap_release.wait()

                def do_invoke() -> str:
                    nonlocal invoke_called
                    invoke_called = True
                    return "late"

                def run_bounded() -> None:
                    try:
                        interlock.execute_bounded(
                            grant,
                            recheck_target=lambda: None,
                            invoke=do_invoke,
                            on_before_invoke=before_invoke,
                        )
                    except BaseException as exc:
                        gap_error.append(exc)

                thread = Thread(target=run_bounded)
                thread.start()
                gap_entered.wait()
                # Core stop arrives after commit_invoke_boundary released gate.lock.
                control.stop("owner", activate=True, generation=None)
                disposition = interlock.abort_or_revoke(
                    terminate_job=lambda: fake_kill(succeed=True)
                )
                assert disposition == "unknown_outcome"
                assert job_killed
                gap_release.wait()
                thread.join(2)
                assert not invoke_called
                assert interlock.state == "aborted_unknown"
                assert len(gap_error) == 1 and isinstance(gap_error[0], IPCError)
            elif case == "stop_after_invoke_lost_ack":
                grant = interlock.issue_grant(expires, target_digest)
                _, exec_disposition = interlock.execute_bounded(
                    grant,
                    recheck_target=lambda: None,
                    invoke=lambda: "ok",
                )
                assert exec_disposition == "awaiting_verification"
                control.stop("owner", activate=True, generation=None)
                stop_result = interlock.abort_or_revoke(
                    terminate_job=lambda: fake_kill(succeed=True)
                )
                assert stop_result == "unknown_outcome" and job_killed
            elif case == "cleanup_unconfirmed_quarantines":
                grant = interlock.issue_grant(expires, target_digest)
                interlock.begin_claim(grant)
                interlock.commit_invoke_boundary(grant)
                control.stop("owner", activate=True, generation=None)
                with pytest.raises(CleanupFailed):
                    interlock.abort_or_revoke(terminate_job=lambda: fake_kill(succeed=False))
                assert db.execution_gate.failed
            assert len(attempts(db, task)) == 1
        finally:
            release.set()
            await asyncio.gather(dispatch, return_exceptions=True)


async def test_core_restart_after_interlock_abandonment_keeps_unknown_and_no_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "interlock-crash.db"
    emitted: list[UUID] = []

    def starter(attempt: UUID, arguments: Document) -> RunningTool:
        emitted.append(attempt)

        async def wait() -> Document:
            return {"status": "ok"}

        return RunningTool(wait)

    def fail_registration(*_args: object) -> None:
        raise sqlite3.OperationalError("simulated core crash after invoke boundary")

    fixture = Fixture(
        starter,
        lambda _a, _s: Verification(verdict="verified", reference="ok"),
        in_process=True,
    )
    with Database.open(db_path, trusted_root=tmp_path) as db:
        worker, _ = make_worker(db, fixture)
        task = submit(worker)
        await worker.tick()
        monkeypatch.setattr(worker.executor, "_registered", fail_registration)
        with pytest.raises(sqlite3.OperationalError):
            await worker.tick()

    with Database.open(db_path, trusted_root=tmp_path) as db:
        worker, _ = make_worker(db, fixture)
        worker.tasks.reconcile_startup(AT)
        await worker.tick()
        assert worker.tasks.detail("owner", task)[0].status == "UNKNOWN_OUTCOME"
        assert attempts(db, task) == [(str(emitted[0]), "INTENT", "UNKNOWN")]
        supervisor = DesktopSupervisor(db)
        with pytest.raises(IPCError, match="admission blocked"):
            await supervisor.probe()


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps(
            {
                "version": 1,
                "channel": "a" * 32,
                "role": "agent",
                "sequence": 1,
                "operation": "fixture_enroll",
                "payload": {"window_class": WINDOW_CLASS},
            }
        ).encode(),
        json.dumps(
            {
                "version": 1,
                "channel": "a" * 32,
                "role": "core",
                "sequence": 1,
                "operation": "fixture_enroll",
                "payload": {"target_digest": "0" * 64},
            }
        ).encode(),
        json.dumps(
            {
                "version": 1,
                "channel": "a" * 32,
                "role": "core",
                "sequence": 1,
                "operation": "probe",
                "payload": {"window_class": WINDOW_CLASS},
            }
        ).encode(),
        json.dumps(
            {
                "version": 1,
                "channel": "a" * 32,
                "role": "core",
                "sequence": 1,
                "operation": "voice_capture_start",
                "payload": {"lease_id": str(uuid4()), "raw_pcm": "AAAA"},
            }
        ).encode(),
    ],
)
def test_protocol_rejects_role_mismatch_and_disallowed_payloads(raw: bytes) -> None:
    with pytest.raises(IPCError):
        decode(Message, raw)


async def test_channel_payload_roundtrip_and_tamper_rejection() -> None:
    a, b = pipes()
    binding = validate_pair(identity(1), identity(2))
    core, agent = await asyncio.gather(
        authenticate(a, role="core", secret=KEY, binding=binding, recheck_peer=lambda: None),
        authenticate(b, role="agent", secret=KEY, binding=binding, recheck_peer=lambda: None),
    )
    lease = str(uuid4())
    await core.send_message("voice_capture_start", VoiceCaptureStartPayload(lease_id=lease))
    received = await agent.receive_message()
    assert received.operation == "voice_capture_start"
    assert isinstance(received.payload, VoiceCaptureStartPayload)
    assert received.payload.lease_id == lease
    await agent.send_message("probe" if False else "ready")
    assert (await core.receive_message()).operation == "ready"
    assert isinstance(core, Channel)
    # Tampered MAC still closes channel cleanly.
    packet = json.dumps(
        {
            "version": 1,
            "channel": core._channel,
            "role": "agent",
            "sequence": 2,
            "operation": "closed",
        }
    ).encode()
    await write_frame(b, hmac.digest(b"wrong" * 7, packet, "sha256")[:32] + packet)
    with pytest.raises(IPCError):
        await core.receive_message()
    core.close()
    agent.close()


async def test_default_agent_denies_fixture_and_voice_operations() -> None:
    open_endpoint, _ = _setup_ipc_agent(observer=None, audio_handler_factory=None)
    with Database.open() as db:
        supervisor = DesktopSupervisor(db, open_endpoint=open_endpoint)
        with pytest.raises(IPCError):
            await supervisor.enroll_fixture()
        bridge = AgentAudioBridge(supervisor)
        with pytest.raises(VoiceError):
            await bridge.speak_lease(uuid4(), "Should remain disabled")


@pytest.mark.parametrize("mutate", [True, False])
async def test_windows_indicator_reader_over_authenticated_ipc_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    mutate: bool,
) -> None:
    snap = fixture_snapshot()
    state: dict[str, str] = {"text": "Off"}

    class FakeNative:
        user32 = object()

        def require_console(self, session: int) -> None:
            assert session == snap.window.process.session

    class FakeJob:
        def contains(self, handle: int) -> bool:
            return handle == 55

    class FakeProcess:
        handle = 55

        def identity(self) -> Any:
            return snap.window.process

    class FakeControls:
        def describe(self, hwnd: int, parent: int, identifier: int) -> Any:
            return next(c_item for c_item in snap.controls if c_item.hwnd == hwnd)

    def fake_api(_dll: object, name: str, _argtypes: object, _restype: object) -> Any:
        if name == "GetWindowThreadProcessId":

            def _get_pid(hwnd: int, out_ptr: Any) -> int:
                c.cast(out_ptr, c.POINTER(c.c_ulong))[0] = snap.window.process.pid
                return 1

            return _get_pid
        if name == "GetClassNameW":

            def _get_class(hwnd: int, buf: Any, _n: int) -> int:
                buf.value = snap.window.window_class
                return len(snap.window.window_class)

            return _get_class
        if name == "GetAncestor":
            return lambda hwnd, _flag: snap.window.hwnd
        if name == "GetPropW":
            return lambda hwnd, prop: 1 if prop == INSTANCE_PREFIX + snap.window.instance else 0
        if name == "GetParent":
            return lambda hwnd: snap.window.hwnd
        if name == "GetDlgCtrlID":
            return lambda hwnd: INDICATOR_ID if hwnd == snap.controls[0].hwnd else SET_ON_ID
        if name == "EnumChildWindows":

            def _enum_children(_hwnd: int, cb: Any, _data: int) -> int:
                for child in snap.controls:
                    cb(child.hwnd, 0)
                return 1

            return _enum_children
        if name == "SendMessageTimeoutW":

            def _send_msg(
                hwnd: int, _msg: int, _n: int, txt_ptr: int, _f: int, _t: int, len_ptr: Any
            ) -> int:
                value = state["text"]
                buf = (c.c_wchar * (len(value) + 1)).from_address(txt_ptr)
                for idx, ch in enumerate(value):
                    buf[idx] = ch
                buf[len(value)] = "\0"
                c.cast(len_ptr, c.POINTER(c.c_size_t))[0] = len(value)
                return 1

            return _send_msg
        raise AssertionError(f"Unexpected Win32 API: {name}")

    monkeypatch.setattr(uia, "_api", fake_api)
    reader = WindowsIndicatorReader(
        cast(WindowsIdentity, FakeNative()),
        cast(WindowsJob, FakeJob()),
        cast(Process, FakeProcess()),
        snap.window,
        ComtypesControls(
            type(
                "MockAuto",
                (),
                {
                    "ElementFromHandle": staticmethod(
                        lambda hwnd: type(
                            "Elem",
                            (),
                            {
                                "CurrentNativeWindowHandle": hwnd,
                                "CurrentControlType": next(
                                    x.control_type for x in snap.controls if x.hwnd == hwnd
                                ),
                                "CurrentProcessId": snap.window.process.pid,
                                "CurrentIsEnabled": True,
                                "GetCurrentPropertyValue": lambda self, pid: pid == 30031,
                                "GetCurrentPattern": lambda self, pat: (
                                    object() if hwnd == snap.controls[1].hwnd else None
                                ),
                                "GetRuntimeId": lambda self: next(
                                    x.runtime_id for x in snap.controls if x.hwnd == hwnd
                                ),
                            },
                        )()
                    )
                },
            )()
        ),
    )
    # Also replace with FakeControls for exact description matching:
    reader._controls = FakeControls()

    open_endpoint, _ = _setup_ipc_agent(observer=reader)
    with Database.open() as db:
        supervisor = DesktopSupervisor(db, open_endpoint=open_endpoint)
        bridge, initial = await IpcIndicatorBridge.enroll(supervisor)
        assert initial == "off"
        assert await bridge.observe() == "off"

        # Seed approved R3 attempt matching scope and verify IPC bridge end-to-end.
        task_id = uuid4()
        step_id = uuid4()
        approval_id = uuid4()
        attempt_id = uuid4()
        scope = bridge.scope.model_dump(mode="json")
        fp = digest({"tool": SET_ON, "scope": scope})

        def seed(conn: sqlite3.Connection) -> None:
            records = TaskRecords(conn)
            records.create_task(
                Task(
                    id=task_id,
                    owner_id="owner",
                    instruction=f"/task {SET_ON}",
                    status="RUNNING",
                    deadline=AT + timedelta(minutes=5),
                    request_hash=fp,
                    created_at=AT,
                    updated_at=AT,
                )
            )
            records.create_step(
                Step(
                    id=step_id,
                    task_id=task_id,
                    ordinal=0,
                    tool_id=SET_ON,
                    tool_version="1",
                    arguments={},
                    risk="R3",
                    status="INTENT_PERSISTED",
                )
            )
            records.create_approval(
                Approval(
                    id=approval_id,
                    task_id=task_id,
                    step_id=step_id,
                    step_version=1,
                    owner_id="owner",
                    snapshot={"scope": scope},
                    fingerprint=fp,
                    expires_at=AT + timedelta(minutes=5),
                    status="CONSUMED",
                    decided_at=AT,
                    consumed_at=AT,
                )
            )
            records.create_attempt(
                Attempt(
                    id=attempt_id,
                    step_id=step_id,
                    attempt_no=1,
                    approval_id=approval_id,
                    fingerprint=fp,
                    phase="INTENT",
                    outcome="UNKNOWN",
                    created_at=AT,
                    updated_at=AT,
                )
            )

        db.write(seed)
        # Positive approved simulation flips indicator -> fresh IPC verifier confirms "on".
        observed, disposition, verification = await bridge.run_approved_simulation(
            db,
            task_id,
            attempt_id,
            AT + timedelta(minutes=5),
            lambda: AT,
            simulate_effect=lambda _att: state.__setitem__("text", "On") if mutate else None,
        )
        assert observed == ("on" if mutate else "off")
        assert disposition == "awaiting_verification"
        assert verification.verdict == ("verified" if mutate else "postcondition_failed")

        # Cancel round trip over IPC.
        await supervisor.cancel_fixture(attempt_id)

        # Drift / forged ack: resetting indicator back to Off after verifying fails postcondition!
        state["text"] = "Off"
        with pytest.raises(IPCError):
            await bridge.run_approved_simulation(
                db,
                task_id,
                attempt_id,
                AT + timedelta(minutes=5),
                lambda: AT,
                simulate_effect=pytest.fail,
            )


async def test_supervisor_session_lock_recovery_vs_quarantine() -> None:
    snap = fixture_snapshot()

    class MockObserver:
        def snapshot(self) -> Snapshot:
            return snap

        def read(self, enrollment: Target) -> Indicator:
            require_target(enrollment, snap)
            return "off"

    with Database.open() as db:
        locked_ep, _ = _setup_ipc_agent(
            observer=MockObserver(), cleanup_ok=True, fail_recheck_after=2
        )
        supervisor = DesktopSupervisor(db, open_endpoint=locked_ep)
        with pytest.raises(IPCError):
            await supervisor.enroll_fixture()
        assert not supervisor.quarantined
        assert not db.execution_gate.failed

        # Clean session recovery succeeds after lock clears.
        unlocked_ep, _ = _setup_ipc_agent(observer=MockObserver(), cleanup_ok=True)
        supervisor._open_endpoint = unlocked_ep
        enrolled, indicator = await supervisor.enroll_fixture()
        assert indicator == "off" and enrolled.window.hwnd == snap.window.hwnd

        # Unconfirmed cleanup permanently quarantines supervisor and execution gate.
        unconfirmed_ep, _ = _setup_ipc_agent(observer=MockObserver(), cleanup_ok=False)
        supervisor._open_endpoint = unconfirmed_ep
        with pytest.raises(CleanupFailed):
            await supervisor.observe_fixture(enrolled)
        assert supervisor.quarantined and db.execution_gate.failed
        with pytest.raises((IPCError, StopActive)):
            await supervisor.probe()


async def test_wasapi_capture_bounds_and_cleanup_with_mocked_stream() -> None:
    sessions_ok = True
    ready_seen = False
    closed = False
    started = False

    class MockStream:
        def __init__(self, endpoint_id: str) -> None:
            assert endpoint_id == "mic-endpoint-1"
            self.reads = 0

        def start(self) -> None:
            nonlocal started
            started = True

        def read(self, remaining: int) -> bytes:
            self.reads += 1
            if self.reads == 1:
                return b"\x02\x00" * 160
            finished.set()
            if remaining < 4:
                return b"\x01" * (remaining + 2)
            return b""

        def close(self) -> None:
            nonlocal closed
            closed = True

    def check_session() -> None:
        if not sessions_ok:
            raise VoiceError("Session locked.")

    capture = WasapiCapture(
        "mic-endpoint-1", check_session, stream_factory=lambda ep: cast(AudioStream, MockStream(ep))
    )
    finished = asyncio.Event()

    def on_ready() -> None:
        nonlocal ready_seen
        assert started
        ready_seen = True

    pcm = await capture.capture(finished, on_ready)
    assert ready_seen and closed and len(pcm.data) == 320

    # Unconfirmed close raises VoiceQuarantine.
    class FailingCloseStream(MockStream):
        def close(self) -> None:
            raise VoiceQuarantine("WASAPI stop failed.")

    bad_finished = asyncio.Event()
    bad_capture = WasapiCapture(
        "mic-endpoint-1",
        check_session,
        stream_factory=lambda ep: cast(AudioStream, FailingCloseStream(ep)),
    )
    with pytest.raises(VoiceQuarantine):
        await bad_capture.capture(bad_finished, bad_finished.set)


def test_bridged_voice_end_to_end_with_mocked_native_adapters_zero_raw_ipc(
    tmp_path: Path,
) -> None:
    # Prepare real SHA-256 verified synthetic whisper files on disk (never executed).
    whisper_root = tmp_path / "whisper"
    whisper_root.mkdir()
    exe_path = whisper_root / "whisper-cli.exe"
    model_path = whisper_root / "ggml-tiny.en.bin"
    exe_path.write_bytes(b"synthetic-whisper-binary")
    model_path.write_bytes(b"synthetic-whisper-model")
    artifacts = WhisperArtifacts(
        root=whisper_root,
        executable_sha256=sha256(exe_path.read_bytes()).hexdigest(),
        model_name="ggml-tiny.en.bin",
        model_sha256=sha256(model_path.read_bytes()).hexdigest(),
    )

    sentinel_pcm = b"\x55\x77\xab\x88" * 320
    spoken_texts: list[str] = []
    playback_started = Event()
    playback_stopped = Event()
    capture_started = Event()

    class MockCaptureStream:
        def __init__(self, _ep: str) -> None:
            self.sent = False

        def start(self) -> None:
            capture_started.set()

        def read(self, _remaining: int) -> bytes:
            if not self.sent:
                self.sent = True
                return sentinel_pcm
            return b""

        def close(self) -> None:
            return None

    class MockSpeechRunner(SpeechRunner):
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
            if executable == exe_path:
                assert data.startswith(b"RIFF")
                assert failure_marker == b"error: failed to read audio file"
                return b"Mocked whisper transcript.\r\n"
            # SAPI isolated invocation
            assert keep_input
            payload = json.loads(data.decode("utf-8"))
            spoken_texts.append(payload["text"])
            playback_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                playback_stopped.set()
            return b""

    runner = MockSpeechRunner()
    voice_token = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\MockVoice"
    out_token = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\AudioOutput\Tokens\MockOut"

    def make_audio_handler(recheck: Callable[[], None]) -> LocalAgentAudioHandler:
        return LocalAgentAudioHandler(
            WasapiCapture(
                "mock-mic-endpoint",
                recheck,
                stream_factory=lambda ep: cast(AudioStream, MockCaptureStream(ep)),
            ),
            Whisper(artifacts, runner),
            Sapi(voice_token, out_token, runner),
            recheck,
        )

    open_endpoint, wire_frames = _setup_ipc_agent(audio_handler_factory=make_audio_handler)

    with Database.open() as db:
        supervisor = DesktopSupervisor(db, open_endpoint=open_endpoint)
        bridge = AgentAudioBridge(supervisor, offline_test_only=True, poll_interval=0.02)

        with TestClient(
            create_app(mock_settings(), db, voice_fixture=bridge),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client:
            assert client.get("/api/v1/voice").status_code == 401
            auth = _session(client)
            voice_cap = client.get("/api/v1/voice", headers=auth).json()
            assert voice_cap["mode"] == "synthetic"
            assert voice_cap["state"] == "ready_synthetic"
            assert voice_cap["missing_dependencies"] == []
            chat = client.post("/api/v1/conversations", headers=auth, json={}).json()
            base = f"/api/v1/conversations/{chat['id']}"

            start_resp = client.post(base + "/voice/capture", headers=auth, json={"gesture": True})
            assert start_resp.status_code == 202
            lease_id = start_resp.json()["lease_id"]
            assert capture_started.wait(2)
            lease_path = f"{base}/voice/{lease_id}"
            poll(client, auth, lease_path, "recording")

            assert (
                client.post(
                    lease_path + "/command", headers=auth, json={"action": "finish"}
                ).status_code
                == 200
            )
            preview = poll(client, auth, lease_path, "preview")
            assert preview["preview"] == "Mocked whisper transcript."

            # Confirm and submit to the ordinary conversation engine (zero cloud spend).
            msg_headers = {**auth, "Idempotency-Key": "bridged-voice-1", "X-Voice-Lease": lease_id}
            sent = client.post(
                base + "/messages",
                headers=msg_headers,
                json={
                    "text": "Edited bridged transcript",
                    "expected_revision": chat["revision"],
                    "mode": "conversation",
                },
            )
            assert sent.status_code == 202
            turn_id = sent.json()["turn_id"]
            messages = client.get(base, headers=auth).json()["messages"]
            assert [m["role"] for m in messages] == ["user", "assistant"]
            assert (
                db.read(
                    lambda c: c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0]
                )
                == 0
            )

            # Speak and verify independent stop_speaking cancels isolated SAPI cleanly.
            speak_resp = client.post(base + "/voice/speak", headers=auth, json={"turn_id": turn_id})
            assert speak_resp.status_code == 202
            assert playback_started.wait(2)
            stop_url = f"{base}/voice/{speak_resp.json()['lease_id']}/command"
            assert (
                client.post(stop_url, headers=auth, json={"action": "stop_speaking"}).status_code
                == 200
            )
            assert playback_stopped.wait(2)
            assert spoken_texts == [messages[1]["content"]]

        # Assert NO raw PCM, RIFF WAV headers, or raw audio files traversed IPC or hit disk.
        all_wire = b"".join(frame for session_frames in wire_frames for frame in session_frames)
        assert sentinel_pcm not in all_wire
        assert b"RIFF" not in all_wire
        assert list(tmp_path.rglob("*.wav")) == []
        assert list(tmp_path.rglob("*.pcm")) == []


async def test_bridged_voice_shared_slot_contention_and_cleanup_quarantine() -> None:
    stt_called = False

    class MockCapture:
        async def capture(self, finished: asyncio.Event, ready: Callable[[], None]) -> PCM:
            ready()
            await finished.wait()
            return PCM(b"\x01\x00" * 100)

    class MockTranscriber:
        async def transcribe(self, audio: PCM) -> str:
            nonlocal stt_called
            stt_called = True
            return "Should not run during slot contention"

    class MockPlayback:
        async def speak(self, text: str) -> None:
            return None

    open_ok, _ = _setup_ipc_agent(
        audio_handler_factory=lambda recheck: LocalAgentAudioHandler(
            MockCapture(), MockTranscriber(), MockPlayback(), recheck
        ),
        cleanup_ok=True,
    )
    with Database.open() as db:
        supervisor = DesktopSupervisor(db, open_endpoint=open_ok)
        bridge = AgentAudioBridge(supervisor, poll_interval=0.01)
        voice = Voice(db, bridge)
        owner, chat = VoiceOwner("owner", 1), uuid4()

        assert db.execution_gate.local_slot.acquire(blocking=False)
        try:
            lease = voice.start(owner, chat, lambda: True)
            for _ in range(40):
                if lease.phase == "recording":
                    break
                await asyncio.sleep(0.01)
            assert lease.phase == "recording"
            voice.change(owner, chat, lease.id, "finish")
            assert lease.job is not None
            await asyncio.wait_for(lease.job, 3)
            assert lease.phase == "failed" and not stt_called
        finally:
            db.execution_gate.local_slot.release()

    # Unconfirmed bridge cleanup on stop_speaking triggers Quarantine.
    entered_speak = asyncio.Event()

    class HangingPlayback:
        async def speak(self, text: str) -> None:
            entered_speak.set()
            await asyncio.Event().wait()

    open_bad, _ = _setup_ipc_agent(
        audio_handler_factory=lambda recheck: LocalAgentAudioHandler(
            MockCapture(), MockTranscriber(), HangingPlayback(), recheck
        ),
        cleanup_ok=False,
    )
    with Database.open() as db:
        supervisor = DesktopSupervisor(db, open_endpoint=open_bad)
        bridge = AgentAudioBridge(supervisor, poll_interval=0.01)
        voice = Voice(db, bridge)
        owner, chat = VoiceOwner("owner", 1), uuid4()
        lease = voice.speak(owner, chat, lambda: True, "Quarantine test")
        await asyncio.wait_for(entered_speak.wait(), 2)
        voice.change(owner, chat, lease.id, "stop_speaking")
        assert lease.job is not None
        await asyncio.gather(lease.job, return_exceptions=True)
        assert (
            lease.quarantined
            and not lease.quiesced
            and db.execution_gate.failed
            and supervisor.quarantined
        )


def test_real_voice_flags_disabled_by_default_and_non_test_bridge_rejected(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigurationError):
        Settings(
            local_api_token=TOKEN, app_env="test", database_url=":memory:", allow_local_voice=True
        )
    with Database.open() as db:
        supervisor = DesktopSupervisor(db)
        bridge = AgentAudioBridge(supervisor, offline_test_only=False, enrollment_digest="a" * 64)
        with pytest.raises(ConfigurationError):
            create_app(mock_settings(), db, voice_fixture=bridge)
    with Database.open(tmp_path / "voice.db", trusted_root=tmp_path) as db:
        supervisor = DesktopSupervisor(db)
        bridge = AgentAudioBridge(supervisor, offline_test_only=True)
        with pytest.raises(ConfigurationError):
            create_app(mock_settings(), db, voice_fixture=bridge)
