"""Manage a probe-only agent using the existing core execution lifecycle."""

import asyncio
import os
import sqlite3
import sys
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from secrets import token_bytes
from typing import Protocol
from uuid import uuid4

from pydantic import Field

from ai_assistant.desktop.ipc import WindowsPipe, pipe_name
from ai_assistant.desktop.protocol import (
    IO_SECONDS,
    BytePipe,
    Channel,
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
from ai_assistant.runtime.control import unresolved_local
from ai_assistant.runtime.gate import ExecutionGate
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords


class Bootstrap(WireModel):
    name: str
    secret_hex: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)
    entry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    core: Identity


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
    ) -> None:
        self._native = native
        self.pipe = pipe
        self._stack = stack
        self._job = job
        self._core = core
        self._core_identity = core_identity
        self._agent = agent
        self._agent_identity = agent.identity()
        self.binding = validate_pair(core_identity, self._agent_identity) + entry.encode("ascii")

    @classmethod
    async def open(
        cls, secret: bytes, gate: ExecutionGate, authorize: Callable[[], None]
    ) -> "WindowsAgentEndpoint":
        import msvcrt

        native = WindowsIdentity()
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
                with gate.lock:
                    authorize()
                    job = WindowsJob(
                        executable,
                        ("-I", "-B", "-m", "ai_assistant.desktop"),
                        executable.parent,
                        streams=(handles[0], handles[1], handles[2]),
                    )
                packet = Bootstrap(
                    name=name, secret_hex=secret.hex(), entry_digest=entry, core=identity
                )
                data = packet.model_dump_json().encode()
                if len(data) > 1024 or os.write(writer, data) != len(data):
                    raise IPCError("IPC bootstrap could not be delivered.")
            await pipe.connect()
            agent = native.pin(pipe.peer_pid(server=True))
            stack.callback(agent.close)
            endpoint = cls(native, pipe, stack, job, core, identity, agent, entry)
            endpoint.recheck()
            return endpoint
        except BaseException:
            stack.close()
            if job is not None:
                try:
                    clean = await job.cleanup()
                except OSError:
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
        self._native.require_console(self._core_identity.session)

    def alive(self) -> bool:
        # A Windows virtual environment may launch the real interpreter as a child.
        return 1 <= self._job.active_count() <= 2

    async def cleanup(self) -> bool:
        try:
            return await self._job.cleanup(self.pipe.close)
        finally:
            self._stack.close()


class CleanupFailed(IPCError):
    """A contained child could not be proved quiescent."""


class DesktopSupervisor:
    def __init__(
        self,
        database: Database,
        *,
        open_endpoint: Callable[[bytes], Awaitable[AgentEndpoint]] | None = None,
    ) -> None:
        self._database = database
        self._gate: ExecutionGate = database.execution_gate
        self._open_endpoint = open_endpoint
        self._subject = uuid4()
        self._quarantined = False
        self._mutex = asyncio.Lock()

    def _audit(self, event: str) -> None:
        with self._gate.lock:
            self._gate.write(
                self._database,
                lambda connection: TaskRecords(connection).append_audit(
                    AuditEntry(actor="system", event_code=event, occurred_at=datetime.now(UTC))
                ),
            )

    def _authorize_launch(self) -> None:
        with self._gate.lock:
            self._admit()
            self._audit("desktop_probe_start_intent")

    def _admit(self) -> None:
        with self._gate.lock:
            self._gate.check_subject(self._subject)

            def blocked(connection: sqlite3.Connection) -> bool:
                control = TaskRecords(connection).controls()
                return (
                    control.stop_latched
                    or control.restore_pending
                    or unresolved_local(connection) > 0
                )

            if self._quarantined or self._database.read(blocked):
                raise IPCError("Desktop IPC admission blocked.")

    async def probe(self) -> None:
        """One explicit authenticated round trip, with no task or effect grant."""
        async with self._mutex:
            try:
                await self._probe()
            except (IPCError, OSError, TimeoutError):
                with self._gate.lock:
                    if not self._gate.failed:
                        self._audit("desktop_probe_failed")
                raise
            else:
                self._audit("desktop_probe_ready")

    async def _probe(self) -> None:
        self._admit()
        endpoint: AgentEndpoint | None = None
        channel: Channel | None = None
        with self._gate.track(self._subject):
            try:
                secret = token_bytes(32)
                async with asyncio.timeout(IO_SECONDS * 3):
                    if self._open_endpoint is None:
                        endpoint = await WindowsAgentEndpoint.open(
                            secret, self._gate, self._authorize_launch
                        )
                    else:
                        self._authorize_launch()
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
                    self._admit()
                    endpoint.recheck()
                    await channel.send("probe")
                    if await channel.receive() != "ready":
                        raise IPCError("Agent readiness was not confirmed.")
                    endpoint.recheck()
                    self._admit()
                    await channel.send("shutdown")
                    if await channel.receive() != "closed":
                        raise IPCError("Agent shutdown was not acknowledged.")
            except CleanupFailed:
                self._quarantine()
                raise
            finally:
                if channel is not None:
                    channel.close()
                elif endpoint is not None:
                    endpoint.pipe.close()
                if endpoint is not None:
                    cleanup = asyncio.create_task(endpoint.cleanup())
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
                    self._audit("desktop_probe_quiesced")

    def _quarantine(self) -> None:
        with self._gate.lock:
            self._quarantined = True
            self._gate.failed = True
            self._gate.signal()
