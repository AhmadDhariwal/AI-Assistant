"""Manage the supervised per-user interactive agent using the existing core lifecycle."""

import asyncio
import ctypes as c
import os
import sqlite3
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import ExitStack, asynccontextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from secrets import token_bytes
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import Field

from ai_assistant.desktop import protocol
from ai_assistant.desktop.ipc import WindowsPipe, pipe_name
from ai_assistant.desktop.protocol import (
    BytePipe,
    Channel,
    CleanupFailed,
    FixtureCancelPayload,
    FixtureContractPayload,
    FixtureContractVerifiedPayload,
    FixtureEnrollPayload,
    FixtureObservePayload,
    FixtureSnapshotPayload,
    IPCError,
    WireModel,
    authenticate,
)
from ai_assistant.desktop.session import (
    Identity,
    Process,
    WindowsIdentity,
    require_standard_user,
    validate_pair,
)
from ai_assistant.desktop.target import Indicator, Target, inspect_target, require_target
from ai_assistant.runtime.control import unresolved_local
from ai_assistant.runtime.gate import ExecutionGate
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.ownership import _api
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.policy import digest

STARTUP_SECONDS = 10.0
CHILD_LAUNCH_SECONDS = 3.0
PIPE_CONNECT_SECONDS = 8.0
READINESS_SECONDS = 2.0
CLEANUP_SECONDS = 3.0


class Bootstrap(WireModel):
    name: str
    secret_hex: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    entry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    core: Identity
    voice_enrollment: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$", repr=False)


def entry_digest(path: Path) -> str:
    canonical = path.resolve(strict=True)
    with canonical.open("rb") as stream:
        contents = stream.read(65537)
    if len(contents) > 65536:
        raise IPCError("Installed agent entry point exceeded its size bound.")
    return sha256(os.path.normcase(str(canonical)).encode() + b"\0" + contents).hexdigest()


class AgentEndpoint(Protocol):
    @property
    def pipe(self) -> BytePipe: ...
    @property
    def binding(self) -> bytes: ...

    def recheck(self) -> None: ...
    def alive(self) -> bool: ...
    async def cleanup(self) -> bool: ...


async def _connect_agent(connect: Callable[[], Awaitable[None]], alive: Callable[[], bool]) -> None:
    async def watch_child() -> None:
        while alive():
            await asyncio.sleep(0.025)

    async def connect_pipe() -> None:
        await connect()

    connection = asyncio.create_task(connect_pipe())
    child = asyncio.create_task(watch_child())
    try:
        done, _ = await asyncio.wait((connection, child), return_when=asyncio.FIRST_COMPLETED)
        if child in done:
            child.result()
            raise IPCError("Agent exited before connecting its pipe.")
        connection.result()
    finally:
        connection.cancel()
        child.cancel()
        await asyncio.gather(connection, child, return_exceptions=True)


def _system_conhost_image() -> str:
    system_dir = c.create_unicode_buffer(260)
    length = _api(
        c.WinDLL("kernel32", use_last_error=True),
        "GetSystemDirectoryW",
        [w.LPWSTR, w.UINT],
        w.UINT,
    )(system_dir, len(system_dir))
    if not 0 < length < len(system_dir):
        raise IPCError("Windows system directory unavailable.")
    conhost = (Path(system_dir.value) / "conhost.exe").resolve(strict=True)
    return os.path.normcase(str(conhost))


def _verify_job_tree(
    native: WindowsIdentity,
    job: WindowsJob,
    core_identity: Identity,
    launched_image: str,
    conhost_image: str,
    *,
    require_agent_pid: int | None = None,
) -> None:
    if not job.running():
        raise IPCError("Agent process is not running.")
    try:
        pids = job.process_ids()
        active = job.active_count()
    except OSError:
        raise IPCError("Agent job accounting unavailable.") from None
    if active != len(pids) or not 1 <= len(pids) <= 3:
        raise IPCError("Unexpected process count inside agent job.")
    if require_agent_pid is not None and require_agent_pid not in pids:
        raise IPCError("Pinned agent missing from owned job.")
    conhost_count = 0
    launched_count = 0
    core_image_count = 0
    for pid in pids:
        proc = native.pin(pid)
        try:
            if not job.contains(proc.handle):
                raise IPCError("Job member verification failed.")
            member = proc.identity()
        finally:
            proc.close()
        if (
            member.user != core_identity.user
            or member.logon != core_identity.logon
            or member.session != core_identity.session
            or member.integrity != core_identity.integrity
            or member.elevated
            or member.ui_access
        ):
            raise IPCError("Agent job process identity mismatch.")
        if conhost_image and member.image == conhost_image:
            conhost_count += 1
        elif member.image == launched_image and launched_image != core_identity.image:
            launched_count += 1
        elif member.image == core_identity.image:
            core_image_count += 1
        else:
            raise IPCError("Unexpected executable inside agent job.")
    if conhost_count > 1 or launched_count > 1 or core_image_count > 1:
        raise IPCError("Unexpected process role count inside agent job.")


class WindowsAgentEndpoint:
    """Fixed launch path. The child can authenticate and answer readiness probes only."""

    def __init__(
        self,
        native: WindowsIdentity,
        pipe: WindowsPipe,
        stack: ExitStack,
        job: WindowsJob,
        core: Process,
        core_identity: Identity,
        agent: Process,
        entry: str,
        *,
        launched_image: str | None = None,
        conhost_image: str = "",
        voice_enrollment: str | None = None,
    ) -> None:
        self._native = native
        self.pipe = pipe
        self._stack = stack
        self._job = job
        self._core = core
        self._core_identity = core_identity
        self._agent = agent
        self._agent_identity = agent.identity()
        self._launched_image = launched_image if launched_image is not None else core_identity.image
        self._conhost_image = conhost_image
        self.binding = validate_pair(core_identity, self._agent_identity) + entry.encode("ascii")
        if voice_enrollment is not None:
            self.binding += b"/voice/" + voice_enrollment.encode("ascii")

    @classmethod
    async def open(
        cls,
        secret: bytes,
        gate: ExecutionGate,
        authorize: Callable[[], None],
        *,
        deadline: float,
        voice_enrollment: str | None = None,
    ) -> "WindowsAgentEndpoint":
        import msvcrt

        native = WindowsIdentity()
        clock = asyncio.get_running_loop().time
        launch_deadline = min(deadline, clock() + CHILD_LAUNCH_SECONDS)
        stack = ExitStack()
        job: WindowsJob | None = None
        try:
            core = native.pin(os.getpid())
            stack.callback(core.close)
            identity = core.identity()
            require_standard_user(identity)
            native.require_console(identity.session)
            spec = find_spec("ai_assistant.desktop.__main__")
            if spec is None or spec.origin is None:
                raise IPCError("Installed agent entry point unavailable.")
            entry = entry_digest(Path(spec.origin))
            name = pipe_name()
            pipe = WindowsPipe.server(name, identity.logon)
            stack.callback(pipe.close)
            with ExitStack() as stream_stack:
                reader, writer = os.pipe()
                stream_stack.callback(os.close, writer)
                stream_stack.callback(os.close, reader)
                out = stream_stack.enter_context(open(os.devnull, "wb"))
                err = stream_stack.enter_context(open(os.devnull, "wb"))
                descriptors = (reader, out.fileno(), err.fileno())
                handles = tuple(msvcrt.get_osfhandle(fd) for fd in descriptors)
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                executable = Path(sys.executable).resolve(strict=True)
                launched_image = os.path.normcase(str(executable))
                conhost_image = _system_conhost_image()
                with gate.lock:
                    authorize()
                    if clock() >= launch_deadline:
                        raise TimeoutError("Agent startup expired before launch.")
                    job = WindowsJob(
                        executable,
                        ("-I", "-B", "-m", "ai_assistant.desktop"),
                        executable.parent,
                        streams=(handles[0], handles[1], handles[2]),
                    )
                packet = Bootstrap(
                    name=name,
                    secret_hex=secret.hex(),
                    entry_digest=entry,
                    core=identity,
                    voice_enrollment=voice_enrollment,
                )
                data = packet.model_dump_json().encode()
                if len(data) > 1024 or os.write(writer, data) != len(data):
                    raise IPCError("IPC bootstrap could not be delivered.")
            if clock() >= launch_deadline:
                raise TimeoutError("Agent launch exceeded its startup budget.")
            remaining = deadline - clock()
            assert job is not None
            live_job = job

            def _startup_tree_ok() -> bool:
                try:
                    _verify_job_tree(
                        native,
                        live_job,
                        identity,
                        launched_image,
                        conhost_image,
                    )
                    return True
                except (IPCError, OSError):
                    return False

            await _connect_agent(
                lambda: pipe.connect(timeout=min(PIPE_CONNECT_SECONDS, remaining)),
                _startup_tree_ok,
            )
            agent = native.pin(pipe.peer_pid(server=True))
            stack.callback(agent.close)
            endpoint = cls(
                native,
                pipe,
                stack,
                job,
                core,
                identity,
                agent,
                entry,
                launched_image=launched_image,
                conhost_image=conhost_image,
                voice_enrollment=voice_enrollment,
            )
            endpoint.recheck()
            return endpoint
        except BaseException:
            stack.close()
            if job is not None:
                try:
                    async with asyncio.timeout(CLEANUP_SECONDS):
                        clean = await job.cleanup()
                except (OSError, TimeoutError):
                    clean = False
                if not clean:
                    raise CleanupFailed("IPC startup cleanup unconfirmed.") from None
            raise

    def recheck(self) -> None:
        if (
            self.pipe.peer_pid(server=True) != self._agent_identity.pid
            or not self._job.contains(self._agent.handle)
            or self._agent.identity() != self._agent_identity
            or self._core.identity() != self._core_identity
        ):
            raise IPCError("Pipe peer was replaced.")
        _verify_job_tree(
            self._native,
            self._job,
            self._core_identity,
            self._launched_image,
            self._conhost_image,
            require_agent_pid=self._agent_identity.pid,
        )
        self._native.require_console(self._core_identity.session)

    def alive(self) -> bool:
        # Verify exact process-tree identity and job containment (never raw count alone).
        try:
            _verify_job_tree(
                self._native,
                self._job,
                self._core_identity,
                self._launched_image,
                self._conhost_image,
                require_agent_pid=self._agent_identity.pid,
            )
            return True
        except (IPCError, OSError):
            return False

    async def cleanup(self) -> bool:
        try:
            return await self._job.cleanup(self.pipe.close)
        finally:
            self._stack.close()


@dataclass(frozen=True, slots=True)
class SupervisedSession:
    """Authenticated control session bound to a pinned peer and gate check."""

    channel: Channel
    endpoint: AgentEndpoint
    check_admission: Callable[[], None]

    def recheck(self) -> None:
        self.check_admission()
        self.endpoint.recheck()


class DesktopSupervisor:
    """Supervises one authenticated per-user agent exchange at a time."""

    def __init__(
        self,
        database: Database,
        *,
        open_endpoint: Callable[[bytes], Awaitable[AgentEndpoint]] | None = None,
        startup_timeout: float = STARTUP_SECONDS,
    ) -> None:
        self._database = database
        self._gate: ExecutionGate = database.execution_gate
        self._open_endpoint = open_endpoint
        self._startup_timeout = startup_timeout
        self._subject = uuid4()
        self._quarantined = False
        self._mutex = asyncio.Lock()

    @property
    def quarantined(self) -> bool:
        with self._gate.lock:
            return self._quarantined

    def _audit(self, event: str) -> None:
        with self._gate.lock:
            self._gate.write(
                self._database,
                lambda connection: TaskRecords(connection).append_audit(
                    AuditEntry(actor="system", event_code=event, occurred_at=datetime.now(UTC))
                ),
            )

    def _authorize_launch(
        self,
        intent_event: str,
        *,
        active_attempt_id: UUID | None = None,
        cancelling: bool = False,
    ) -> None:
        with self._gate.lock:
            self._admit(active_attempt_id=active_attempt_id, cancelling=cancelling)
            self._audit(intent_event)

    def _admit(self, *, active_attempt_id: UUID | None = None, cancelling: bool = False) -> None:
        with self._gate.lock:
            self._gate.check_subject(self._subject)

            def blocked(connection: sqlite3.Connection) -> bool:
                control = TaskRecords(connection).controls()
                if control.stop_latched or control.restore_pending:
                    return True
                other_turns = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM conversation_turns "
                        "WHERE state='STOP_REQUESTED' AND started_at IS NOT NULL"
                    ).fetchone()[0]
                )
                if other_turns > 0:
                    return True
                if active_attempt_id is None:
                    return unresolved_local(connection) > 0
                other_attempts = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM execution_attempts "
                        "WHERE outcome='UNKNOWN' AND id != ?",
                        (str(active_attempt_id),),
                    ).fetchone()[0]
                )
                if other_attempts > 0:
                    return True
                active_row = connection.execute(
                    "SELECT t.status, t.cancellation_at "
                    "FROM execution_attempts a "
                    "JOIN task_steps s ON s.id = a.step_id "
                    "JOIN tasks t ON t.id = s.task_id "
                    "WHERE a.id = ?",
                    (str(active_attempt_id),),
                ).fetchone()
                if active_row is None:
                    return unresolved_local(connection) > 0
                if cancelling:
                    return active_row[0] not in ("RUNNING", "VERIFYING", "CANCEL_REQUESTED")
                return active_row[0] not in ("RUNNING", "VERIFYING") or active_row[1] is not None

            if self._quarantined or self._database.read(blocked):
                raise IPCError("Desktop IPC admission blocked.")

    @asynccontextmanager
    async def open_session(
        self,
        *,
        intent_event: str,
        quiesced_event: str,
        failed_event: str,
        session_timeout: float | None = None,
        active_attempt_id: UUID | None = None,
        cancelling: bool = False,
        voice_enrollment: str | None = None,
    ) -> AsyncIterator[SupervisedSession]:
        """Authenticate an agent endpoint under mutual exclusion and guarantee cleanup."""
        async with self._mutex:
            self._admit(active_attempt_id=active_attempt_id, cancelling=cancelling)
            endpoint: AgentEndpoint | None = None
            channel: Channel | None = None
            timeout_budget = protocol.IO_SECONDS * 3 if session_timeout is None else session_timeout
            with self._gate.track(self._subject):
                try:
                    secret = token_bytes(32)
                    loop = asyncio.get_running_loop()
                    deadline = loop.time() + self._startup_timeout
                    async with asyncio.timeout_at(deadline):
                        if self._open_endpoint is None:
                            endpoint = await WindowsAgentEndpoint.open(
                                secret,
                                self._gate,
                                lambda: self._authorize_launch(
                                    intent_event,
                                    active_attempt_id=active_attempt_id,
                                    cancelling=cancelling,
                                ),
                                deadline=deadline,
                                voice_enrollment=voice_enrollment,
                            )
                        else:
                            self._authorize_launch(
                                intent_event,
                                active_attempt_id=active_attempt_id,
                                cancelling=cancelling,
                            )
                            endpoint = await self._open_endpoint(secret)
                        if not endpoint.alive():
                            raise IPCError("Agent is not running in its owned job.")
                        channel = await authenticate(
                            endpoint.pipe,
                            role="core",
                            secret=secret,
                            binding=endpoint.binding,
                            recheck_peer=endpoint.recheck,
                        )
                        session = SupervisedSession(
                            channel=channel,
                            endpoint=endpoint,
                            check_admission=lambda: self._admit(
                                active_attempt_id=active_attempt_id, cancelling=cancelling
                            ),
                        )
                        session.recheck()
                        async with asyncio.timeout(READINESS_SECONDS):
                            await channel.send("probe")
                            if await channel.receive() != "ready":
                                raise IPCError("Agent readiness was not confirmed.")
                        session.recheck()
                        if loop.time() >= deadline:
                            raise TimeoutError("Agent readiness exceeded its startup budget.")
                    async with asyncio.timeout(timeout_budget):
                        yield session
                except CleanupFailed:
                    self._quarantine()
                    raise
                except (IPCError, OSError, TimeoutError):
                    with self._gate.lock:
                        if not self._gate.failed:
                            self._audit(failed_event)
                    raise
                finally:
                    if channel is not None:
                        channel.close()
                    elif endpoint is not None:
                        endpoint.pipe.close()
                    if endpoint is not None:
                        cleanup = asyncio.create_task(self._clean_endpoint(endpoint))
                        try:
                            clean = await asyncio.shield(cleanup)
                        except asyncio.CancelledError:
                            try:
                                clean = await cleanup
                            except Exception:
                                clean = False
                            if not clean:
                                self._quarantine()
                            raise
                        except Exception:
                            self._quarantine()
                            raise
                        if not clean:
                            self._quarantine()
                            raise CleanupFailed("Agent cleanup could not be verified.")
                        self._audit(quiesced_event)

    async def _clean_endpoint(self, endpoint: AgentEndpoint) -> bool:
        try:
            async with asyncio.timeout(CLEANUP_SECONDS):
                return await endpoint.cleanup()
        except (OSError, TimeoutError):
            return False

    async def probe(self, *, voice_enrollment: str | None = None) -> None:
        """One explicit authenticated round trip, with no task or effect grant."""
        async with self.open_session(
            intent_event="desktop_probe_start_intent",
            quiesced_event="desktop_probe_quiesced",
            failed_event="desktop_probe_failed",
            voice_enrollment=voice_enrollment,
        ) as session:
            await session.channel.send("shutdown")
            if await session.channel.receive() != "closed":
                raise IPCError("Agent shutdown was not acknowledged.")
        self._audit("desktop_probe_ready")

    async def enroll_fixture(self) -> tuple[Target, Indicator]:
        """Enroll the scoped Indicator Fixture over an authenticated IPC session."""
        async with self.open_session(
            intent_event="desktop_fixture_enroll_intent",
            quiesced_event="desktop_fixture_quiesced",
            failed_event="desktop_fixture_failed",
        ) as session:
            await session.channel.send_message("fixture_enroll", FixtureEnrollPayload())
            reply = await session.channel.receive_message()
            if reply.operation != "fixture_enrolled" or not isinstance(
                reply.payload, FixtureSnapshotPayload
            ):
                raise IPCError("Fixture enrollment response invalid.")
            session.recheck()
            enrolled = inspect_target(reply.payload.snapshot)
            indicator = reply.payload.indicator
            await self._shutdown_channel(session)
        self._audit("desktop_fixture_enrolled")
        return enrolled, indicator

    async def observe_fixture(
        self, enrolled: Target, *, active_attempt_id: UUID | None = None
    ) -> Indicator:
        """Independently read and re-verify the enrolled Indicator Fixture over IPC."""
        target_digest = digest(enrolled.model_dump(mode="json"))
        async with self.open_session(
            intent_event="desktop_fixture_observe_intent",
            quiesced_event="desktop_fixture_quiesced",
            failed_event="desktop_fixture_failed",
            active_attempt_id=active_attempt_id,
        ) as session:
            await session.channel.send_message(
                "fixture_observe", FixtureObservePayload(target_digest=target_digest)
            )
            reply = await session.channel.receive_message()
            if reply.operation != "fixture_observed" or not isinstance(
                reply.payload, FixtureSnapshotPayload
            ):
                raise IPCError("Fixture observation response invalid.")
            session.recheck()
            require_target(enrolled, reply.payload.snapshot)
            indicator = reply.payload.indicator
            await self._shutdown_channel(session)
        self._audit("desktop_fixture_observed")
        return indicator

    async def verify_fixture_contract(
        self,
        enrolled: Target,
        *,
        attempt_id: UUID,
        scope_digest: str,
        approval_fingerprint: str,
        expected: Indicator = "off",
    ) -> FixtureContractVerifiedPayload:
        """Verify target, scope, and precondition over IPC with native mutation disabled."""
        target_digest = digest(enrolled.model_dump(mode="json"))
        async with self.open_session(
            intent_event="desktop_fixture_contract_intent",
            quiesced_event="desktop_fixture_quiesced",
            failed_event="desktop_fixture_failed",
            active_attempt_id=attempt_id,
        ) as session:
            await session.channel.send_message(
                "fixture_verify_contract",
                FixtureContractPayload(
                    attempt_id=str(attempt_id),
                    target_digest=target_digest,
                    scope_digest=scope_digest,
                    approval_fingerprint=approval_fingerprint,
                    expected=expected,
                ),
            )
            reply = await session.channel.receive_message()
            if (
                reply.operation != "fixture_contract_verified"
                or not isinstance(reply.payload, FixtureContractVerifiedPayload)
                or reply.payload.attempt_id != str(attempt_id)
                or reply.payload.target_digest != target_digest
                or reply.payload.native_mutation_enabled is not False
            ):
                raise IPCError("Fixture contract verification rejected.")
            session.recheck()
            verified = reply.payload
            await self._shutdown_channel(session)
        self._audit("desktop_fixture_contract_verified")
        return verified

    async def cancel_fixture(self, attempt_id: UUID) -> None:
        """Send an explicit fixture cancellation notice and confirm clean shutdown."""
        async with self.open_session(
            intent_event="desktop_fixture_cancel_intent",
            quiesced_event="desktop_fixture_quiesced",
            failed_event="desktop_fixture_failed",
            active_attempt_id=attempt_id,
            cancelling=True,
        ) as session:
            await session.channel.send_message(
                "fixture_cancel", FixtureCancelPayload(attempt_id=str(attempt_id))
            )
            reply = await session.channel.receive_message()
            if (
                reply.operation != "fixture_cancelled"
                or not isinstance(reply.payload, FixtureCancelPayload)
                or reply.payload.attempt_id != str(attempt_id)
            ):
                raise IPCError("Fixture cancellation was not confirmed.")
            session.recheck()
            await self._shutdown_channel(session)
        self._audit("desktop_fixture_cancelled")

    async def _shutdown_channel(self, session: SupervisedSession) -> None:
        session.recheck()
        await session.channel.send_message("shutdown")
        reply = await session.channel.receive_message()
        if reply.operation != "closed":
            raise IPCError("Agent shutdown was not acknowledged.")

    def _quarantine(self) -> None:
        with self._gate.lock:
            self._quarantined = True
            self._gate.failed = True
            self._gate.signal()
