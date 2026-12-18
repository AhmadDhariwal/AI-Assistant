"""Desktop IPC wire, identity, lifecycle, and durable stop regressions."""

import asyncio
import ctypes as c
import hmac
import json
import os
import sqlite3
import struct
import sys
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Literal, cast
from uuid import UUID, uuid4

import pytest
from test_p107_runtime import AT, attempts, make_worker, submit

from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.desktop.__main__ import run_agent
from ai_assistant.desktop.interlock import Grant, OfflineInterlock
from ai_assistant.desktop.ipc import WindowsPipe, pipe_name
from ai_assistant.desktop.protocol import (
    MAX_FRAME,
    Channel,
    IPCError,
    Message,
    authenticate,
    decode,
    read_frame,
    write_frame,
)
from ai_assistant.desktop.session import Identity, Process, WindowsIdentity, validate_pair
from ai_assistant.desktop.supervisor import (
    AgentEndpoint,
    CleanupFailed,
    DesktopSupervisor,
    WindowsAgentEndpoint,
    _connect_agent,
    entry_digest,
)
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.runtime.executor import METADATA, Fixture, RunningTool
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Document

TOKEN = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY"
KEY = bytes(range(32))
CHANNEL = "a" * 32


class MemoryPipe:
    def __init__(self) -> None:
        self.incoming: asyncio.Queue[bytes] = asyncio.Queue()
        self.peer: MemoryPipe
        self._buffer = bytearray()
        self.closed = False

    async def read(self, count: int) -> bytes:
        if not self._buffer:
            self._buffer.extend(await self.incoming.get())
        count = min(count, 7)  # Deliberately fragment headers, tags, and payloads.
        result = bytes(self._buffer[:count])
        del self._buffer[:count]
        return result

    async def write(self, data: bytes) -> None:
        if self.closed or self.peer.closed:
            raise IPCError("Synthetic pipe disconnected.")
        await self.peer.incoming.put(data)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.peer.incoming.put_nowait(b"")


def pipes() -> tuple[MemoryPipe, MemoryPipe]:
    core, agent = MemoryPipe(), MemoryPipe()
    core.peer, agent.peer = agent, core
    return core, agent


def identity(pid: int) -> Identity:
    return Identity(
        pid=pid,
        created=pid + 1,
        image="c:/synthetic/python.exe",
        user="S-1-5-21-1",
        logon="S-1-5-5-1-2",
        session=4,
        integrity="S-1-16-8192",
        elevated=False,
        ui_access=False,
    )


def test_native_pipe_parameters_deny_remote_and_keep_handles_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_assistant.desktop import ipc

    calls: dict[str, tuple[object, ...]] = {}

    def api(_dll: object, name: str, _arguments: object, _result: object) -> Callable[..., int]:
        def call(*args: object) -> int:
            calls[name] = args
            if name in ("CreateNamedPipeW", "CreateFileW"):
                return 31
            return 1

        return call

    class WindowsOS:
        name = "nt"

    monkeypatch.setattr(ipc, "os", WindowsOS())
    monkeypatch.setattr(c, "WinDLL", lambda *_args, **_kwargs: object(), raising=False)
    monkeypatch.setattr(ipc, "_api", api)
    name = pipe_name()
    server = WindowsPipe.server(name, identity(1).logon)
    client = WindowsPipe.client(name)
    server.close()
    client.close()
    assert calls["ConvertStringSecurityDescriptorToSecurityDescriptorW"][0] == (
        "D:P(A;;0x00100083;;;S-1-5-5-1-2)"
    )
    assert calls["CreateNamedPipeW"][:4] == (name, 0x40080003, 0x8, 1)
    assert calls["CreateFileW"][:6] == (name, 0x00100003, 0, None, 3, 0x40110000)
    # Neither server DACL nor client CreateFileW open rights include FILE_CREATE_PIPE_INSTANCE.
    assert (0x00100083 & 0x00000004) == 0
    assert (0x00100003 & 0x00000004) == 0
    with pytest.raises(IPCError, match="Invalid local pipe"):
        WindowsPipe.client(r"\\remote\pipe\untrusted")


@pytest.mark.skipif(os.name != "nt", reason="Real named-pipe ACL checks require Windows.")
async def test_real_windows_pipe_denies_second_instance_and_allows_client() -> None:
    from ctypes import wintypes as w

    from ai_assistant.storage.ownership import _api

    native = WindowsIdentity()
    core = native.pin(os.getpid())
    try:
        logon = core.identity().logon
    finally:
        core.close()

    name = pipe_name()
    server = WindowsPipe.server(name, logon)
    try:
        with pytest.raises(IPCError, match="Windows pipe unavailable"):
            WindowsPipe.server(name, logon)

        # Even without FILE_FLAG_FIRST_PIPE_INSTANCE, the logon DACL omits
        # FILE_CREATE_PIPE_INSTANCE (0x0004).
        kernel = c.WinDLL("kernel32", use_last_error=True)
        create_pipe = _api(
            kernel,
            "CreateNamedPipeW",
            [w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, c.c_void_p],
            w.HANDLE,
        )
        second = create_pipe(name, 0x40000003, 0x8, 2, MAX_FRAME + 4, MAX_FRAME + 4, 2000, None)
        assert not second or second == c.c_void_p(-1).value
        assert c.get_last_error() == 5  # ERROR_ACCESS_DENIED

        client = WindowsPipe.client(name)
        try:
            await server.connect(timeout=2.0)
            assert server.peer_pid(server=True) == os.getpid()
            assert client.peer_pid(server=False) == os.getpid()
            binding = b"native-pipe-test"
            secret = b"s" * 32
            srv_ch, cli_ch = await asyncio.gather(
                authenticate(
                    server, role="core", secret=secret, binding=binding, recheck_peer=lambda: None
                ),
                authenticate(
                    client, role="agent", secret=secret, binding=binding, recheck_peer=lambda: None
                ),
            )
            await srv_ch.send("probe")
            assert await cli_ch.receive() == "probe"
        finally:
            client.close()
    finally:
        server.close()


def test_installed_entry_digest_binds_location_and_contents(tmp_path: Path) -> None:
    primary, alternate = (tmp_path / name for name in ("one.py", "two.py"))
    primary.write_bytes(b"synthetic")
    alternate.write_bytes(b"synthetic")
    before = entry_digest(primary)
    assert before != entry_digest(alternate)
    primary.write_bytes(b"replacement")
    assert before != entry_digest(primary)


@pytest.mark.parametrize(
    "change",
    [
        "pid",
        "created",
        "membership",
        "core",
        "session",
        "unexpected_image",
        "extra_conhost",
        "extra_python",
        "foreign_member",
    ],
)
def test_native_recheck_uses_pinned_identity_and_owned_job(change: str) -> None:
    conhost = "c:/windows/system32/conhost.exe"
    trampoline = "c:/synthetic/.venv/scripts/python.exe"

    class Core:
        def identity(self) -> Identity:
            return (
                identity(1).model_copy(update={"created": 99}) if change == "core" else identity(1)
            )

    class Proc:
        def __init__(self, pid: int, ident: Identity) -> None:
            self.handle = pid
            self._ident = ident

        def identity(self) -> Identity:
            return self._ident

        def close(self) -> None:
            return None

    agent_ident = identity(2)
    extra_ident = {
        "unexpected_image": identity(3).model_copy(update={"image": "c:/windows/system32/cmd.exe"}),
        "extra_conhost": identity(3).model_copy(update={"image": conhost}),
        "extra_python": identity(3),
        "foreign_member": identity(3).model_copy(update={"image": conhost, "logon": "S-1-5-5-9-9"}),
    }.get(change)
    pids = (2, 3, 4) if change == "extra_conhost" else ((2, 3) if extra_ident else (2,))

    class Pipe:
        def peer_pid(self, *, server: bool) -> int:
            assert server
            return 3 if change == "pid" else 2

    class Job:
        def running(self) -> bool:
            return True

        def active_count(self) -> int:
            return len(pids)

        def process_ids(self) -> tuple[int, ...]:
            return pids

        def contains(self, handle: int) -> bool:
            if handle == 2:
                return change != "membership"
            return True

    class Native:
        def pin(self, pid: int) -> Proc:
            if pid == 2:
                return Proc(2, agent.identity())
            if pid == 4:
                return Proc(4, identity(4).model_copy(update={"image": conhost}))
            assert extra_ident is not None
            return Proc(pid, extra_ident)

        def require_console(self, session: int) -> None:
            assert session == 4
            if change == "session":
                raise IPCError("Synthetic session locked.")

    agent = Proc(2, agent_ident)
    with ExitStack() as stack:
        endpoint = WindowsAgentEndpoint(
            cast(WindowsIdentity, Native()),
            cast(WindowsPipe, Pipe()),
            stack,
            cast(WindowsJob, Job()),
            cast(Process, Core()),
            identity(1),
            cast(Process, agent),
            "synthetic-entry",
            launched_image=trampoline,
            conhost_image=conhost,
        )
        if change == "created":
            agent._ident = agent._ident.model_copy(update={"created": 99})
        with pytest.raises(IPCError):
            endpoint.recheck()


@pytest.mark.parametrize(
    "update",
    [
        {"user": "S-1-5-21-2"},
        {"logon": "S-1-5-5-1-8"},
        {"session": 8},
        {"session": 0},
        {"pid": 1},
        {"created": 0},
        {"image": "c:/replacement.exe"},
        {"elevated": True},
        {"ui_access": True},
        {"integrity": "S-1-16-12288"},
    ],
)
def test_identity_rejects_other_user_process_image_or_session(update: dict[str, object]) -> None:
    with pytest.raises(IPCError):
        validate_pair(identity(1), identity(2).model_copy(update=update))


@pytest.mark.parametrize("size", [0, MAX_FRAME + 1, 2**32 - 1])
async def test_frame_rejects_length_before_body(size: int) -> None:
    a, b = pipes()
    await a.write(struct.pack("!I", size))
    with pytest.raises(IPCError, match="length"):
        await read_frame(b)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"version":1,"version":2}',
        b'{"version":NaN}',
        b"\xff",
        b"[]",
        b"{" * 1500,
        b'{"operation":"native_invoke"}',
    ],
)
def test_strict_decoder_rejects_invalid_messages(raw: bytes) -> None:
    with pytest.raises(IPCError):
        decode(Message, raw)


async def test_authentication_exchanges_probe_and_shutdown() -> None:
    a, b = pipes()
    binding = validate_pair(identity(1), identity(2))
    agent = asyncio.create_task(run_agent(b, KEY, binding, lambda: None))
    channel = await authenticate(
        a, role="core", secret=KEY, binding=binding, recheck_peer=lambda: None
    )
    await channel.send("probe")
    assert await channel.receive() == "ready"
    await channel.send("shutdown")
    assert await channel.receive() == "closed"
    await agent


@pytest.mark.parametrize("mismatch", ["secret", "identity"])
async def test_mutual_auth_rejects_wrong_secret_or_binding(mismatch: str) -> None:
    a, b = pipes()
    replies = await asyncio.gather(
        authenticate(a, role="core", secret=KEY, binding=b"original", recheck_peer=lambda: None),
        authenticate(
            b,
            role="agent",
            secret=b"x" * 32 if mismatch == "secret" else KEY,
            binding=b"changed" if mismatch == "identity" else b"original",
            recheck_peer=lambda: None,
        ),
        return_exceptions=True,
    )
    assert all(isinstance(error, IPCError) for error in replies)
    assert a.closed and b.closed


@pytest.mark.parametrize(
    "update",
    [
        {"role": "core"},
        {"channel": "b" * 32},
        {"version": 2},
        {"version": True},
        {"sequence": 2},
        {"operation": "execute"},
    ],
)
async def test_channel_rejects_authenticated_invalid_envelope(update: dict[str, object]) -> None:
    a, b = pipes()
    channel = Channel(a, CHANNEL, "core", KEY, KEY)
    message = Message(version=1, channel=CHANNEL, role="agent", sequence=1, operation="ready")
    raw = json.dumps(message.model_dump() | update).encode()
    await write_frame(b, hmac.digest(KEY, raw, "sha256") + raw)
    with pytest.raises(IPCError):
        await channel.receive()
    assert a.closed


async def test_channel_rejects_replay_after_one_valid_message() -> None:
    a, b = pipes()
    channel = Channel(a, CHANNEL, "core", KEY, KEY)
    message = Message(version=1, channel=CHANNEL, role="agent", sequence=1, operation="ready")
    raw = message.model_dump_json().encode()
    packet = hmac.digest(KEY, raw, "sha256") + raw
    await write_frame(b, packet)
    assert await channel.receive() == "ready"
    await write_frame(b, packet)
    with pytest.raises(IPCError, match="sequence"):
        await channel.receive()


@pytest.mark.parametrize(
    "stage",
    [
        "ready",
        "slow_start",
        "startup_timeout",
        "late_readiness",
        "wrong_secret",
        "before_auth",
        "replaced",
        "locked",
        "missing_job",
        "hung",
    ],
)
async def test_supervisor_handles_agent_state(
    stage: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ai_assistant.desktop.protocol.IO_SECONDS", 0.15)
    cleaned = False
    binding = validate_pair(identity(1), identity(2))

    class Endpoint:
        def __init__(self, secret: bytes) -> None:
            self.pipe, self.peer = pipes()
            self.binding = binding
            self.agent: asyncio.Task[None] | None = None
            self.checks = 0
            if stage in ("before_auth", "missing_job"):
                self.peer.close()
            elif stage == "late_readiness":
                self.agent = asyncio.create_task(self.reply_after_deadline(secret))
            elif stage != "hung":
                self.agent = asyncio.create_task(
                    run_agent(
                        self.peer,
                        b"m" * 32 if stage == "wrong_secret" else secret,
                        binding,
                        lambda: None,
                    )
                )

        async def reply_after_deadline(self, secret: bytes) -> None:
            channel = await authenticate(
                self.peer, role="agent", secret=secret, binding=binding, recheck_peer=lambda: None
            )
            assert await channel.receive() == "probe"
            await asyncio.sleep(0.15)
            await channel.send("ready")

        def recheck(self) -> None:
            self.checks += 1
            if self.checks >= 2 and stage in ("replaced", "locked"):
                raise IPCError("Synthetic peer is unavailable.")

        def alive(self) -> bool:
            return stage != "missing_job"

        async def cleanup(self) -> bool:
            nonlocal cleaned
            self.peer.close()
            if self.agent is not None:
                await asyncio.gather(self.agent, return_exceptions=True)
            cleaned = True
            return True

    async def endpoint(secret: bytes) -> AgentEndpoint:
        if stage == "slow_start":
            await asyncio.sleep(0.5)
        if stage == "startup_timeout":
            await asyncio.sleep(5)
        return Endpoint(secret)

    with Database.open() as db:
        startup_timeout = 0.1 if stage in {"startup_timeout", "late_readiness"} else 2
        supervisor = DesktopSupervisor(db, open_endpoint=endpoint, startup_timeout=startup_timeout)
        ready = stage in {"ready", "slow_start"}
        if ready:
            await supervisor.probe()
        else:
            with pytest.raises((IPCError, TimeoutError)):
                await supervisor.probe()
        assert cleaned is (stage != "startup_timeout")
        events = db.read(
            lambda conn: [row[0] for row in conn.execute("SELECT event_code FROM audit_events")]
        )
        assert "desktop_probe_start_intent" in events
        assert ("desktop_probe_quiesced" in events) is cleaned
        assert ("desktop_probe_ready" if ready else "desktop_probe_failed") in events


async def test_pipe_connect_aborts_when_the_owned_job_exits() -> None:
    cancelled = asyncio.Event()
    child_has_exited = asyncio.Event()

    async def pending_connect() -> None:
        try:
            child_has_exited.set()
            await asyncio.Future()
        finally:
            cancelled.set()

    async with asyncio.timeout(0.5):
        with pytest.raises(IPCError, match="exited before connecting"):
            await _connect_agent(pending_connect, lambda: not child_has_exited.is_set())
    assert cancelled.is_set()


def test_windows_agent_endpoint_alive_verifies_process_tree_and_job_quiescence() -> None:
    conhost = "c:/windows/system32/conhost.exe"
    trampoline = "c:/synthetic/.venv/scripts/python.exe"
    members = {
        2: identity(2),
        3: identity(3).model_copy(update={"image": trampoline}),
        4: identity(4).model_copy(update={"image": conhost}),
        5: identity(5).model_copy(update={"image": "c:/windows/system32/cmd.exe"}),
    }

    class Proc:
        def __init__(self, pid: int, ident: Identity) -> None:
            self.handle = pid
            self._ident = ident

        def identity(self) -> Identity:
            return self._ident

        def close(self) -> None:
            return None

    class Job:
        def __init__(
            self, pids: tuple[int, ...], is_running: bool, *, count_override: int | None = None
        ) -> None:
            self._pids = pids
            self._running = is_running
            self._count_override = count_override

        def running(self) -> bool:
            return self._running

        def active_count(self) -> int:
            return self._count_override if self._count_override is not None else len(self._pids)

        def process_ids(self) -> tuple[int, ...]:
            return self._pids

        def contains(self, handle: int) -> bool:
            return handle in self._pids

    class Native:
        def pin(self, pid: int) -> Proc:
            return Proc(pid, members[pid])

    class Pipe:
        pass

    with ExitStack() as stack:
        for valid_pids in ((2,), (2, 4), (2, 3, 4)):
            endpoint = WindowsAgentEndpoint(
                cast(WindowsIdentity, Native()),
                cast(WindowsPipe, Pipe()),
                stack,
                cast(WindowsJob, Job(valid_pids, True)),
                cast(Process, Proc(1, identity(1))),
                identity(1),
                cast(Process, Proc(2, identity(2))),
                "entry",
                launched_image=trampoline,
                conhost_image=conhost,
            )
            assert endpoint.alive() is True
        for bad_pids, is_running, override in (
            ((), True, None),
            ((2, 3, 5), True, None),  # Unexpected executable within count <= 3
            ((3, 4), True, None),  # Pinned agent missing from job
            ((2, 3, 4), False, None),  # Agent exited
            ((2, 4), True, 3),  # Active count mismatch
        ):
            endpoint = WindowsAgentEndpoint(
                cast(WindowsIdentity, Native()),
                cast(WindowsPipe, Pipe()),
                stack,
                cast(WindowsJob, Job(bad_pids, is_running, count_override=override)),
                cast(Process, Proc(1, identity(1))),
                identity(1),
                cast(Process, Proc(2, identity(2))),
                "entry",
                launched_image=trampoline,
                conhost_image=conhost,
            )
            assert endpoint.alive() is False


@pytest.mark.skipif(os.name != "nt", reason="Job Object handle checks require Windows.")
async def test_windows_job_does_not_report_quiesced_after_unverified_release() -> None:
    exe = Path(sys.executable).resolve(strict=True)
    job = WindowsJob(exe, ("-I", "-B", "-c", "import time; time.sleep(5)"), exe.parent)
    try:
        assert job.running() is True
        assert 1 <= job.active_count() <= 3
        assert len(job.process_ids()) == job.active_count()
        # Simulate releasing the handle without verifying quiescence.
        job._release()
        with pytest.raises(OSError, match="closed"):
            job.active_count()
        with pytest.raises(OSError, match="closed"):
            job.process_ids()
        assert await job.cleanup() is False
    finally:
        if job._job:
            await job.cleanup()


@pytest.mark.parametrize("cleanup_hangs", [True, False])
async def test_stop_cancels_live_probe_and_unconfirmed_cleanup_quarantines(
    cleanup_hangs: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ai_assistant.desktop.supervisor.CLEANUP_SECONDS", 0.1)
    entered = asyncio.Event()
    cleaned = asyncio.Event()
    probing, peer = pipes()

    class Endpoint:
        pipe = probing
        binding = b"offline"

        def recheck(self) -> None:
            entered.set()

        def alive(self) -> bool:
            return True

        async def cleanup(self) -> bool:
            peer.close()
            cleaned.set()
            if cleanup_hangs:
                await asyncio.Future()
            return False

    async def endpoint(secret: bytes) -> AgentEndpoint:
        assert len(secret) == 32
        return Endpoint()

    with Database.open() as db:
        _, control = make_worker(db)
        supervisor = DesktopSupervisor(db, open_endpoint=endpoint)
        probe = asyncio.create_task(supervisor.probe())
        await asyncio.wait_for(entered.wait(), 2)
        updated, *_ = control.stop("owner", activate=True, generation=None)
        with pytest.raises((asyncio.CancelledError, CleanupFailed)):
            await probe
        assert updated.stop_latched and cleaned.is_set() and db.execution_gate.failed
        with pytest.raises(StopActive):
            await supervisor.probe()


async def test_restart_after_lost_launch_ack_preserves_unknown_and_blocks_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "synthetic-crash.db"
    emitted: list[UUID] = []

    def starter(attempt: UUID, arguments: Document) -> RunningTool:
        emitted.append(attempt)
        return METADATA.start(attempt, arguments)

    def fail_registration(*_args: object) -> None:
        raise sqlite3.OperationalError("synthetic lost launch acknowledgement")

    async def unexpected_agent(_secret: bytes) -> AgentEndpoint:
        pytest.fail("An unresolved local attempt must block agent admission")

    fixture = Fixture(starter, METADATA.verify, in_process=True)
    with Database.open(database_path, trusted_root=tmp_path) as db:
        worker, _ = make_worker(db, fixture)
        task = submit(worker)
        await worker.tick()
        monkeypatch.setattr(worker.executor, "_registered", fail_registration)
        with pytest.raises(sqlite3.OperationalError):
            await asyncio.create_task(worker.tick())

    with Database.open(database_path, trusted_root=tmp_path) as db:
        worker, _ = make_worker(db, fixture)
        worker.tasks.reconcile_startup(AT)
        await worker.tick()
        assert worker.tasks.detail("owner", task)[0].status == "UNKNOWN_OUTCOME"
        assert attempts(db, task) == [(str(emitted[0]), "INTENT", "UNKNOWN")]
        assert len(emitted) == 1
        with pytest.raises(IPCError, match="admission blocked"):
            await DesktopSupervisor(db, open_endpoint=unexpected_agent).probe()


@pytest.mark.parametrize(
    "case",
    [
        "before_grant",
        "before_claim",
        "after_claim",
        "after_start",
        "disconnect_before_grant",
        "disconnect_after_grant",
        "lost_acknowledgement",
        "lost_result",
        "failed_stop",
        "agent_crash",
        "core_crash",
        "expired",
        "replaced_channel",
    ],
)
async def test_interlock_uses_durable_attempt_and_rechecks_stop_at_marker(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    captured: list[UUID] = []
    now = AT

    async def wait() -> Document:
        await release.wait()
        return await METADATA.start(uuid4(), {}).wait()

    def start(attempt: UUID, _: Document) -> RunningTool:
        captured.append(attempt)
        entered.set()
        return RunningTool(wait, METADATA.start(uuid4(), {}).cleanup)

    with Database.open() as db:
        fixture = Fixture(start, METADATA.verify, in_process=True, no_external_effect=False)
        worker, control = make_worker(db, fixture=fixture)
        task = submit(worker)
        await worker.tick()
        dispatch = asyncio.create_task(worker.tick())
        await asyncio.wait_for(entered.wait(), 2)
        interlock = OfflineInterlock(db, task, captured[0], lambda: now)

        def stop() -> None:
            control.stop("owner", activate=True, generation=None)

        def rejected(action: Callable[[], object]) -> None:
            with pytest.raises((IPCError, StopActive)):
                action()

        expires = now + timedelta(seconds=2)
        grant: Grant
        try:
            if case == "before_grant":
                stop()
                rejected(lambda: interlock.grant(expires))
            elif case == "disconnect_before_grant":
                assert interlock.disconnect() == "not_started"
                rejected(lambda: interlock.grant(expires))
            else:
                grant = interlock.grant(expires)
                if case == "before_claim":
                    stop()
                    rejected(lambda: interlock.claim(grant))
                elif case == "disconnect_after_grant":
                    assert interlock.disconnect() == "not_started"
                    rejected(lambda: interlock.claim(grant))
                elif case == "replaced_channel":
                    rejected(lambda: interlock.claim(replace(grant, channel=uuid4())))
                elif case == "expired":
                    now = expires
                    rejected(lambda: interlock.claim(grant))
                else:
                    interlock.claim(grant)
                    if case == "failed_stop":

                        def failed_write(*_: object) -> None:
                            raise sqlite3.OperationalError("synthetic fault")

                        with monkeypatch.context() as patch:
                            patch.setattr(db, "write", failed_write)
                            with pytest.raises(sqlite3.OperationalError):
                                stop()
                        rejected(lambda: interlock.start_marker(grant))
                    elif case == "after_claim":
                        # The worker reached claim and then paused before the actual marker.
                        stop()
                        rejected(lambda: interlock.start_marker(grant))
                    elif case in ("lost_acknowledgement", "agent_crash"):
                        assert interlock.disconnect() == "not_started"
                        rejected(lambda: interlock.start_marker(grant))
                    elif case == "core_crash":
                        with db.execution_gate.lock:
                            db.execution_gate.closing = True
                            db.execution_gate.signal()
                        rejected(lambda: interlock.start_marker(grant))
                    else:
                        interlock.start_marker(grant)
                        if case == "after_start":
                            stop()
                        assert interlock.disconnect() == "unconfirmed"
                        rejected(lambda: interlock.start_marker(grant))
            assert len(attempts(db, task)) == 1
        finally:
            release.set()
            await asyncio.gather(dispatch, return_exceptions=True)


@pytest.mark.parametrize("env", ["local", "ci"])
def test_probe_disabled_by_default_and_denied_outside_disposable_offline_runtime(
    env: Literal["local", "ci"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ai_assistant.config.is_ci_environment", lambda: False)
    settings = Settings(local_api_token=TOKEN, app_env="test", database_url=":memory:")
    assert not settings.enable_desktop_ipc_probe and not settings.allow_desktop_actions
    with pytest.raises(ConfigurationError):
        Settings(
            local_api_token=TOKEN,
            app_env=env,
            database_url=":memory:",
            enable_desktop_ipc_probe=True,
        )
    with pytest.raises(ConfigurationError):
        Settings(local_api_token=TOKEN, app_env="test", allow_desktop_actions=True)
