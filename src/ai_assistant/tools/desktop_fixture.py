"""Scoped fixture tools.

``SyntheticIndicator`` and ``IndicatorTools`` support the disposable offline app fixture.
``IpcIndicatorBridge`` integrates typed enrollment, scoped observation, approval-bound contract
checks, cross-process interlock ordering, and independent verification across ``DesktopSupervisor``
while keeping real native UIA mutation disabled.
"""

import asyncio
import ctypes as c
import json
import msvcrt
import os
from collections.abc import Awaitable, Callable
from contextlib import ExitStack, suppress
from ctypes import wintypes as w
from datetime import datetime
from pathlib import Path
from secrets import token_bytes, token_hex
from sqlite3 import Connection
from threading import RLock
from time import monotonic_ns
from typing import Literal, cast
from uuid import UUID

from ai_assistant.desktop.cooperative import (
    AuthenticatedFixturePermit,
    FixturePermitChannel,
    sign_fixture_permit,
)
from ai_assistant.desktop.interlock import CrossProcessInterlock, OfflineInterlock
from ai_assistant.desktop.ipc import WindowsPipe, pipe_name
from ai_assistant.desktop.protocol import FixtureContractVerifiedPayload, IPCError, WireModel
from ai_assistant.desktop.session import WindowsIdentity
from ai_assistant.desktop.supervisor import DesktopSupervisor
from ai_assistant.desktop.target import (
    INSTANCE_PREFIX,
    Indicator,
    Snapshot,
    Target,
    inspect_target,
    require_target,
)
from ai_assistant.domain.lifecycle import StopActive, Verification
from ai_assistant.runtime.executor import Fixture, NoLaunch, RunningTool
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.ownership import _api
from ai_assistant.storage.records import Attempt, AuditEntry, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.policy import Permission, Scope, digest
from ai_assistant.tools.registry import Tool, ToolSchema
from ai_assistant.tools.windows_lpac import FileTime

OBSERVE = "fixture.observe_indicator"
SET_ON = "fixture.set_indicator_on"


class IndicatorArgs(ToolSchema):
    target: Literal["Indicator Fixture"] = "Indicator Fixture"


class SetOnArgs(IndicatorArgs):
    expected: Literal["off"] = "off"


class IndicatorResult(ToolSchema):
    indicator: Indicator


TOOLS = (
    Tool(OBSERVE, IndicatorArgs, IndicatorResult, "R1", "indicator_fixture", 128, 1, enabled=True),
    Tool(SET_ON, SetOnArgs, IndicatorResult, "R3", "indicator_fixture", 128, 1, enabled=True),
)


class Reading(WireModel):
    indicator: Indicator
    last_mutation: UUID | None = None


class SyntheticIndicator:
    """Owned memory with separate effect and observation. No calls out while mutating."""

    def __init__(
        self,
        snapshot: Snapshot,
        initial: Indicator = "off",
        *,
        before_result: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._enrolled = inspect_target(snapshot)
        self._snapshot: Snapshot | None = snapshot
        self._reading = Reading(indicator=initial)
        self._lock = RLock()
        self.before_result = before_result

    @property
    def enrolled(self) -> Target:
        return self._enrolled

    def update_snapshot(self, snapshot: Snapshot | None) -> None:
        """Inject target drift or agent loss without changing the trusted enrollment."""
        with self._lock:
            self._snapshot = snapshot

    def _read(self) -> Reading:
        if self._snapshot is None:
            raise IPCError("Indicator fixture disconnected.")
        require_target(self.enrolled, self._snapshot)
        return self._reading

    def read(self) -> Reading:
        with self._lock:
            return self._read()

    def set_on(self, attempt: UUID, interlock: OfflineInterlock, expires: datetime) -> Reading:
        with self._lock:
            current = self._read()
            if current.indicator != "off":
                raise IPCError("Indicator fixture Off precondition failed.")
            grant = interlock.grant(expires)
            interlock.claim(grant)
            next_reading = Reading(indicator="on", last_mutation=attempt)
            interlock.start_marker(grant)
            self._reading = next_reading
            return next_reading


class IndicatorTools:
    def __init__(
        self, database: Database, fixture: SyntheticIndicator, clock: Callable[[], datetime]
    ) -> None:
        if type(fixture) is not SyntheticIndicator or database.path is not None:
            raise ValueError("Indicator tools require an in-memory offline simulator.")
        self._db = database
        self._fixture = fixture
        self._clock = clock
        target = fixture.enrolled
        self._scope = Scope(
            boundary="indicator_fixture",
            root_identity=digest(target.window.model_dump(mode="json")),
            target_identity=digest(target.model_dump(mode="json")),
        )

    def evidence(self, task: Task, step: Step) -> tuple[Scope | None, Permission | None]:
        if step.tool_id not in (OBSERVE, SET_ON):
            return None, None
        try:
            reading = self._fixture.read()
            if step.tool_id == SET_ON and reading.indicator != "off":
                return None, None
        except IPCError:
            return None, None
        return self._scope, Permission(
            owner=task.owner_id,
            task=task.id,
            step=step.id,
            step_version=step.version,
            tool_id=step.tool_id,
            tool_version=step.tool_version,
            arguments_digest=digest(step.arguments),
            scope=self._scope,
            expires_at=task.deadline,
        )

    def fixtures(self) -> dict[str, Fixture]:
        return {
            OBSERVE: Fixture(
                self._observe, self._verify_observation, in_process=True, no_external_effect=True
            ),
            SET_ON: Fixture(self._set_on, self._verify_mutation, in_process=True),
        }

    def _receipt(self, reading: Reading, *, before: Indicator) -> RunningTool:
        async def reply() -> Document:
            if self._fixture.before_result is not None:
                await self._fixture.before_result()
            return {"indicator": reading.indicator}

        return RunningTool(
            reply, launch_evidence={"target": self._scope.target_identity, "before": before}
        )

    def _observe(self, _attempt: UUID, _arguments: Document) -> RunningTool:
        try:
            reading = self._fixture.read()
        except IPCError as error:
            raise NoLaunch("Indicator observation unavailable.") from error
        return self._receipt(reading, before=reading.indicator)

    def _set_on(self, attempt_id: UUID, _arguments: Document) -> RunningTool:
        def consumed(records: TaskRecords) -> tuple[UUID, datetime]:
            attempt = records.attempt(attempt_id)
            approval = (
                records.approval(attempt.approval_id)
                if attempt is not None and attempt.approval_id is not None
                else None
            )
            if (
                attempt is None
                or attempt.phase != "INTENT"
                or approval is None
                or approval.status != "CONSUMED"
                or approval.fingerprint != attempt.fingerprint
                or approval.step_id != attempt.step_id
                or approval.expires_at <= self._clock()
                or approval.snapshot.get("scope") != self._scope.model_dump(mode="json")
            ):
                raise IPCError("Indicator dispatch approval is unavailable.")
            return approval.task_id, approval.expires_at

        try:
            task, expiry = self._db.read(lambda connection: consumed(TaskRecords(connection)))
            interlock = OfflineInterlock(self._db, task, attempt_id, self._clock)
            reading = self._fixture.set_on(attempt_id, interlock, expiry)
        except (IPCError, StopActive) as error:
            # The synthetic adapter raises these only before its in-memory assignment.
            raise NoLaunch("Indicator mutation did not start.") from error
        return self._receipt(reading, before="off")

    def _independent_read(
        self, attempt: Attempt, operation: str, before: Indicator
    ) -> Reading | None:
        if (
            attempt.launch_evidence.get("fixture") != operation
            or attempt.launch_evidence.get("local_quiesced") is not True
            or attempt.launch_evidence.get("fixture_evidence")
            != {"target": self._scope.target_identity, "before": before}
        ):
            return None
        try:
            return self._fixture.read()
        except IPCError:
            return None

    def _verify_observation(self, attempt: Attempt, _step: Step) -> Verification:
        value = attempt.result_evidence.get("indicator")
        if value in ("off", "on"):
            reading = self._independent_read(attempt, OBSERVE, cast(Indicator, value))
            if reading is not None and reading.indicator == value:
                return Verification(verdict="verified", reference="indicator_observation_confirmed")
        return Verification(
            verdict="postcondition_failed", reference="indicator_observation_changed"
        )

    def _verify_mutation(self, attempt: Attempt, _step: Step) -> Verification:
        reading = self._independent_read(attempt, SET_ON, "off")
        if reading is None or (reading.indicator == "on" and reading.last_mutation != attempt.id):
            return Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed")
        if reading.indicator == "on":
            return Verification(verdict="verified", reference="indicator_transition_confirmed")
        return Verification(verdict="postcondition_failed", reference="indicator_remained_off")


class IpcIndicatorBridge:
    """Scoped IPC integration over ``DesktopSupervisor`` with offline-only simulation support."""

    def __init__(self, supervisor: DesktopSupervisor, enrolled: Target) -> None:
        self._supervisor = supervisor
        self._enrolled = enrolled
        self._scope = Scope(
            boundary="indicator_fixture",
            root_identity=digest(enrolled.window.model_dump(mode="json")),
            target_identity=digest(enrolled.model_dump(mode="json")),
        )

    @property
    def enrolled(self) -> Target:
        return self._enrolled

    @property
    def scope(self) -> Scope:
        return self._scope

    @classmethod
    async def enroll(cls, supervisor: DesktopSupervisor) -> tuple["IpcIndicatorBridge", Indicator]:
        """Enroll the Indicator Fixture over authenticated IPC and return initial observation."""
        enrolled, initial = await supervisor.enroll_fixture()
        return cls(supervisor, enrolled), initial

    async def observe(self, *, active_attempt_id: UUID | None = None) -> Indicator:
        """Read the current fixture state through a fresh authenticated IPC round trip."""
        return await self._supervisor.observe_fixture(
            self._enrolled, active_attempt_id=active_attempt_id
        )

    async def verify_contract(
        self,
        attempt_id: UUID,
        approval_fingerprint: str,
        *,
        expected: Indicator = "off",
    ) -> FixtureContractVerifiedPayload:
        """Verify target, scope, and precondition over IPC with native mutation disabled."""
        return await self._supervisor.verify_fixture_contract(
            self._enrolled,
            attempt_id=attempt_id,
            scope_digest=digest(self._scope.model_dump(mode="json")),
            approval_fingerprint=approval_fingerprint,
            expected=expected,
        )

    async def run_approved_simulation(
        self,
        database: Database,
        task_id: UUID,
        attempt_id: UUID,
        expires: datetime,
        clock: Callable[[], datetime],
        *,
        simulate_effect: Callable[[UUID], None],
        on_before_invoke: Callable[[], None] | None = None,
    ) -> tuple[Indicator | None, Literal["awaiting_verification", "unknown_outcome"], Verification]:
        """Exercise approved IPC contract validation, cross-process interlock, and verifier read."""

        def read_approval(records: TaskRecords) -> tuple[UUID, str]:
            attempt = records.attempt(attempt_id)
            step = records.step(attempt.step_id) if attempt else None
            task = records.task(task_id)
            approval = (
                records.approval(attempt.approval_id)
                if attempt is not None and attempt.approval_id is not None
                else None
            )
            if (
                attempt is None
                or attempt.phase != "INTENT"
                or attempt.launch_evidence
                or step is None
                or step.tool_id != SET_ON
                or step.task_id != task_id
                or step.status != "INTENT_PERSISTED"
                or task is None
                or approval is None
                or approval.owner_id != task.owner_id
                or approval.step_version != step.version
                or expires > approval.expires_at
                or approval.task_id != task_id
                or approval.status != "CONSUMED"
                or approval.fingerprint != attempt.fingerprint
                or approval.step_id != attempt.step_id
                or approval.expires_at <= clock()
                or approval.snapshot.get("scope") != self._scope.model_dump(mode="json")
            ):
                raise IPCError("Indicator dispatch approval is unavailable.")
            return approval.task_id, attempt.fingerprint

        _, fingerprint = database.read(lambda c: read_approval(TaskRecords(c)))
        verified = await self.verify_contract(attempt_id, fingerprint, expected="off")
        if verified.native_mutation_enabled:
            raise IPCError("Real native mutation must remain disabled.")

        interlock = CrossProcessInterlock(database, task_id, attempt_id, clock)
        grant = interlock.issue_grant(expires, self._scope.target_identity)
        interlock.begin_claim(grant)
        observed_before = await self.observe(active_attempt_id=attempt_id)
        if observed_before != "off":
            interlock.abort_or_revoke()
            raise IPCError("Indicator fixture Off precondition failed.")

        def reserve(connection: Connection) -> None:
            records = TaskRecords(connection)
            read_approval(records)
            attempt = records.attempt(attempt_id)
            if attempt is None or records.controls().generation != grant.generation:
                raise IPCError("Fixture grant changed.")
            evidence = {
                "action": SET_ON,
                "target": grant.target_digest,
                "channel": str(grant.channel),
                "generation": grant.generation,
                "expires": grant.expires.isoformat(),
            }
            records.save_attempt(
                attempt.model_copy(
                    update={
                        "phase": "LAUNCHED",
                        "launch_evidence": evidence,
                        "updated_at": clock(),
                    }
                ),
                "INTENT",
            )
            records.append_audit(
                AuditEntry(
                    actor="system",
                    task_id=task_id,
                    attempt_id=attempt_id,
                    event_code="fixture_permit_issued",
                    occurred_at=clock(),
                )
            )

        with database.execution_gate.lock:
            interlock.commit_invoke_boundary(grant)
            database.execution_gate.write(database, reserve)
        if on_before_invoke is not None:
            on_before_invoke()
        try:
            if not interlock.consume_fixture_effect(
                grant,
                self._enrolled.window.instance,
                lambda: not self._supervisor.quarantined,
                lambda: simulate_effect(attempt_id),
            ):
                raise IPCError("Fixture effect revoked.")
        except (IPCError, StopActive, OSError, TimeoutError, PermissionError):
            interlock.abort_or_revoke()
            return (
                None,
                "unknown_outcome",
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )
        disposition = interlock.record_untrusted_completion(grant)
        try:
            observed_after = await self.observe(active_attempt_id=attempt_id)
        except (IPCError, StopActive, OSError, TimeoutError):
            return (
                None,
                "unknown_outcome",
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )
        if disposition == "unknown_outcome":
            return (
                observed_after,
                disposition,
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )
        if observed_after == "on":
            return (
                observed_after,
                disposition,
                Verification(verdict="verified", reference="indicator_transition_confirmed"),
            )
        return (
            observed_after,
            disposition,
            Verification(verdict="postcondition_failed", reference="indicator_remained_off"),
        )


def _read_native_indicator(
    *, pid: int, expected_created: int, hwnd: int, indicator_hwnd: int, instance: str
) -> Indicator:
    """Independently read text and identity of the live repository Win32 Indicator Fixture."""
    if os.name != "nt":
        raise IPCError("Native Win32 fixture observation requires Windows.")
    kernel = c.WinDLL("kernel32", use_last_error=True)
    user = c.WinDLL("user32", use_last_error=True)
    open_proc = _api(kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
    close_handle = _api(kernel, "CloseHandle", [w.HANDLE], w.BOOL)
    get_times = _api(
        kernel,
        "GetProcessTimes",
        [
            w.HANDLE,
            c.POINTER(FileTime),
            c.POINTER(FileTime),
            c.POINTER(FileTime),
            c.POINTER(FileTime),
        ],
        w.BOOL,
    )
    get_exit = _api(kernel, "GetExitCodeProcess", [w.HANDLE, c.POINTER(w.DWORD)], w.BOOL)
    proc = open_proc(0x1000, False, pid)
    if not proc:
        raise IPCError("Indicator fixture process unavailable.")
    try:
        created = FileTime()
        unused = FileTime()
        code = w.DWORD()
        if (
            not get_times(proc, c.byref(created), c.byref(unused), c.byref(unused), c.byref(unused))
            or not get_exit(proc, c.byref(code))
            or code.value != 259
            or ((created.high << 32) | created.low) != expected_created
        ):
            raise IPCError("Indicator fixture process identity changed.")
    finally:
        close_handle(proc)

    is_window = _api(user, "IsWindow", [w.HWND], w.BOOL)
    get_prop = _api(user, "GetPropW", [w.HWND, w.LPCWSTR], w.HANDLE)
    if (
        not is_window(hwnd)
        or not is_window(indicator_hwnd)
        or get_prop(hwnd, INSTANCE_PREFIX + instance) != 1
    ):
        raise IPCError("Indicator fixture window unavailable.")
    send_timeout = _api(
        user,
        "SendMessageTimeoutW",
        [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.POINTER(c.c_size_t)],
        w.LPARAM,
    )
    buf = c.create_unicode_buffer(64)
    length = c.c_size_t()
    if not send_timeout(
        indicator_hwnd,
        0x000D,  # WM_GETTEXT
        len(buf),
        c.cast(buf, c.c_void_p).value or 0,
        0x0002,  # SMTO_ABORTIFHUNG
        1000,
        c.byref(length),
    ):
        raise IPCError("Indicator fixture text readback failed.")
    raw = buf.value.strip().lower()
    if raw == "off":
        return "off"
    if raw == "on":
        return "on"
    raise IPCError("Unexpected Indicator fixture text state.")


class AuthorizedNativeFixtureBridge:
    """Strictly scoped permit-backed execution bridge ONLY for the disposable Indicator Fixture."""

    def __init__(
        self,
        *,
        job: WindowsJob,
        channel: FixturePermitChannel,
        secret: bytes,
        instance: str,
        pid: int,
        created: int,
        hwnd: int,
        indicator_hwnd: int,
    ) -> None:
        if os.name != "nt" or len(secret) != 32 or pid <= 0 or created <= 0 or hwnd <= 0:
            raise IPCError("Invalid authorized native fixture bridge state.")
        self._job = job
        self._channel = channel
        self._secret = secret
        self._instance = instance
        self._pid = pid
        self._created = created
        self._hwnd = hwnd
        self._indicator_hwnd = indicator_hwnd
        self._scope = Scope(
            boundary="indicator_fixture",
            root_identity=digest({"pid": pid, "created": created, "hwnd": hwnd}),
            target_identity=digest(
                {"pid": pid, "created": created, "hwnd": hwnd, "instance": instance}
            ),
        )

    @property
    def scope(self) -> Scope:
        return self._scope

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def created(self) -> int:
        return self._created

    @property
    def hwnd(self) -> int:
        return self._hwnd

    @property
    def indicator_hwnd(self) -> int:
        return self._indicator_hwnd

    @property
    def instance(self) -> str:
        return self._instance

    @property
    def channel(self) -> FixturePermitChannel:
        return self._channel

    @property
    def job(self) -> WindowsJob:
        return self._job

    @classmethod
    async def launch(
        cls,
        *,
        executable: Path,
        script: Path,
        instance: str | None = None,
        cwd: Path | None = None,
        logon_sid: str | None = None,
        connect_timeout: float = 10.0,
    ) -> "AuthorizedNativeFixtureBridge":
        if os.name != "nt":
            raise IPCError("Authorized native fixture requires Windows.")
        resolved_exe = executable.resolve(strict=True)
        resolved_script = script.resolve(strict=True)
        working_dir = (cwd or resolved_script.parent.parent).resolve(strict=True)
        fixture_instance = instance or token_hex(16)
        if logon_sid is None:
            identity_ctx = WindowsIdentity()
            proc = identity_ctx.pin(os.getpid())
            try:
                logon_sid = proc.identity().logon
            finally:
                proc.close()

        secret = token_bytes(32)
        pipe_id = pipe_name()
        server_pipe = WindowsPipe.server(pipe_id, logon_sid)
        supervisor_pid = os.getpid()
        bootstrap_line = (
            json.dumps(
                {
                    "pipe": pipe_id,
                    "secret": secret.hex(),
                    "supervisor_pid": supervisor_pid,
                }
            ).encode("utf-8")
            + b"\n"
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "SYSTEMDRIVE",
                "PATH",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
                "COMSPEC",
                "VIRTUAL_ENV",
            }
        }
        job: WindowsJob | None = None
        try:
            with ExitStack() as parent, ExitStack() as child:
                in_r, in_w = os.pipe()
                child.callback(os.close, in_r)
                writer = parent.enter_context(os.fdopen(in_w, "wb", buffering=0))
                out_w = child.enter_context(open(os.devnull, "wb")).fileno()
                err_w = child.enter_context(open(os.devnull, "wb")).fileno()
                handles = tuple(msvcrt.get_osfhandle(fd) for fd in (in_r, out_w, err_w))
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                job = WindowsJob(
                    resolved_exe,
                    ("-I", "-B", str(resolved_script), fixture_instance, "--permit-bootstrap"),
                    working_dir,
                    environment=env,
                    streams=(handles[0], handles[1], handles[2]),
                )
                child.close()
                writer.write(bootstrap_line)
                writer.flush()
            import sys as _sys

            core_identity = WindowsIdentity().pin(supervisor_pid)
            try:
                core_id = core_identity.identity()
            finally:
                core_identity.close()
            base_py = str(
                Path(getattr(_sys, "_base_executable", str(resolved_exe))).resolve()
            ).casefold()
            allowed_images = {str(resolved_exe).casefold(), base_py}
            pinned_peer_pid: list[int] = []

            def verify_fixture_peer(peer_pid: int) -> None:
                if job is None or peer_pid not in job.process_ids():
                    raise IPCError("Fixture peer outside owned Job.")
                if pinned_peer_pid and pinned_peer_pid[0] != peer_pid:
                    raise IPCError("Fixture peer PID changed during handshake.")
                proc = WindowsIdentity().pin(peer_pid)
                try:
                    if not job.contains(proc.handle):
                        raise IPCError("Fixture peer not contained in Job.")
                    ident = proc.identity()
                finally:
                    proc.close()
                if (
                    ident.user != core_id.user
                    or ident.logon != core_id.logon
                    or ident.session != core_id.session
                    or ident.integrity != core_id.integrity
                    or ident.elevated
                    or ident.ui_access
                    or ident.image.casefold() not in allowed_images
                ):
                    raise IPCError("Fixture peer identity mismatch.")
                if not pinned_peer_pid:
                    pinned_peer_pid.append(peer_pid)

            binding = f"fixture-permit-v1:{fixture_instance}:{supervisor_pid}".encode()
            channel = await FixturePermitChannel.accept_and_authenticate(
                server_pipe,
                secret=secret,
                verify_peer=verify_fixture_peer,
                binding=binding,
                connect_timeout=connect_timeout,
            )
            ready = await channel.receive(timeout=connect_timeout)
            if ready.kind != "ready":
                raise IPCError("Indicator fixture did not send ready identity.")
            body = ready.body
            if not pinned_peer_pid or int(body["pid"]) != pinned_peer_pid[0]:
                raise IPCError("Indicator fixture ready PID mismatch.")
            return cls(
                job=job,
                channel=channel,
                secret=secret,
                instance=fixture_instance,
                pid=int(body["pid"]),
                created=int(body["created"]),
                hwnd=int(body["hwnd"]),
                indicator_hwnd=int(body["indicator_hwnd"]),
            )
        except BaseException:
            server_pipe.close()
            if job is not None:
                await job.cleanup()
            raise

    def observe_native(self) -> Indicator:
        """Independently read native Win32 control state."""
        return _read_native_indicator(
            pid=self._pid,
            expected_created=self._created,
            hwnd=self._hwnd,
            indicator_hwnd=self._indicator_hwnd,
            instance=self._instance,
        )

    def sign_permit(
        self,
        *,
        task_id: UUID,
        attempt_id: UUID,
        stop_generation: int,
        ttl_seconds: float,
    ) -> AuthenticatedFixturePermit:
        now_ns = monotonic_ns()
        return sign_fixture_permit(
            task_id=str(task_id),
            attempt_id=str(attempt_id),
            fixture_pid=self._pid,
            fixture_created=self._created,
            fixture_hwnd=self._hwnd,
            fixture_instance=self._instance,
            stop_generation=stop_generation,
            issued_at_ns=now_ns,
            expires_at_ns=now_ns + int(ttl_seconds * 1_000_000_000),
            secret=self._secret,
        )

    async def run_approved_fixture(
        self,
        database: Database,
        task_id: UUID,
        attempt_id: UUID,
        expires: datetime,
        clock: Callable[[], datetime],
        *,
        on_before_invoke: Callable[[], None] | None = None,
    ) -> tuple[Indicator | None, Literal["awaiting_verification", "unknown_outcome"], Verification]:
        """Deliver authenticated single-use permit, respect stop barriers, and read Win32 state."""

        def read_approval(records: TaskRecords) -> tuple[UUID, str]:
            attempt = records.attempt(attempt_id)
            step = records.step(attempt.step_id) if attempt else None
            task = records.task(task_id)
            approval = (
                records.approval(attempt.approval_id)
                if attempt is not None and attempt.approval_id is not None
                else None
            )
            if (
                attempt is None
                or attempt.phase != "INTENT"
                or attempt.launch_evidence
                or step is None
                or step.tool_id != SET_ON
                or step.task_id != task_id
                or step.status != "INTENT_PERSISTED"
                or task is None
                or approval is None
                or approval.owner_id != task.owner_id
                or approval.step_version != step.version
                or expires > approval.expires_at
                or approval.task_id != task_id
                or approval.status != "CONSUMED"
                or approval.fingerprint != attempt.fingerprint
                or approval.step_id != attempt.step_id
                or approval.expires_at <= clock()
                or approval.snapshot.get("scope") != self._scope.model_dump(mode="json")
            ):
                raise IPCError("Indicator dispatch approval is unavailable.")
            return approval.task_id, attempt.fingerprint

        database.read(lambda c: read_approval(TaskRecords(c)))
        observed_before = self.observe_native()
        if observed_before != "off":
            raise IPCError("Indicator fixture Off precondition failed.")

        target_digest = digest(
            {
                "pid": self._pid,
                "created": self._created,
                "hwnd": self._hwnd,
                "instance": self._instance,
            }
        )
        interlock = CrossProcessInterlock(database, task_id, attempt_id, clock)
        grant = interlock.issue_grant(expires, target_digest)
        interlock.begin_claim(grant)

        ttl_seconds = max(0.05, (expires - clock()).total_seconds())
        permit = self.sign_permit(
            task_id=task_id,
            attempt_id=attempt_id,
            stop_generation=grant.generation,
            ttl_seconds=ttl_seconds,
        )

        def reserve(connection: Connection) -> None:
            records = TaskRecords(connection)
            read_approval(records)
            attempt = records.attempt(attempt_id)
            if attempt is None or records.controls().generation != grant.generation:
                raise IPCError("Fixture grant changed.")
            evidence = {
                "action": SET_ON,
                "target": grant.target_digest,
                "permit_id": permit.permit_id,
                "generation": grant.generation,
                "expires": grant.expires.isoformat(),
            }
            records.save_attempt(
                attempt.model_copy(
                    update={
                        "phase": "LAUNCHED",
                        "launch_evidence": evidence,
                        "updated_at": clock(),
                    }
                ),
                "INTENT",
            )
            records.append_audit(
                AuditEntry(
                    actor="system",
                    task_id=task_id,
                    attempt_id=attempt_id,
                    event_code="fixture_permit_issued",
                    occurred_at=clock(),
                )
            )

        with database.execution_gate.lock:
            interlock.commit_invoke_boundary(grant)
            database.execution_gate.write(database, reserve)

        def stop_latched() -> bool:
            return database.read(
                lambda conn: (
                    TaskRecords(conn).controls().stop_latched
                    or TaskRecords(conn).controls().generation != grant.generation
                )
            )

        async def watch_stop(invoke_task: asyncio.Task[bool]) -> None:
            while not invoke_task.done():
                if stop_latched():
                    invoke_task.cancel()
                    return
                await asyncio.sleep(0.02)

        try:
            accepted = await self._channel.deliver(permit)
            if not accepted:
                raise IPCError("Fixture permit delivery rejected.")
            if on_before_invoke is not None:
                on_before_invoke()
            if stop_latched():
                await self._channel.revoke(
                    grant.generation + 1, "emergency_stop", permit_id=permit.permit_id
                )
                raise IPCError("Emergency stop intervened after claim.")
            invoke_task = asyncio.create_task(self._channel.invoke(permit.permit_id))
            watcher = asyncio.create_task(watch_stop(invoke_task))
            try:
                mutated = await invoke_task
            except asyncio.CancelledError:
                await self._channel.revoke(
                    grant.generation + 1, "emergency_stop", permit_id=permit.permit_id
                )
                raise IPCError("Emergency stop intervened during fixture invoke.") from None
            finally:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
            if not mutated:
                raise IPCError("Fixture permit consumption rejected.")
        except (IPCError, StopActive, OSError, TimeoutError, PermissionError):
            try:
                await self._channel.revoke(
                    grant.generation + 1, "aborted", permit_id=permit.permit_id
                )
            except IPCError:
                pass
            interlock.abort_or_revoke()
            return (
                None,
                "unknown_outcome",
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )

        disposition = interlock.record_untrusted_completion(grant)
        try:
            observed_after = self.observe_native()
        except (IPCError, StopActive, OSError, TimeoutError):
            return (
                None,
                "unknown_outcome",
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )
        if disposition == "unknown_outcome":
            return (
                observed_after,
                disposition,
                Verification(verdict="inconclusive", reference="indicator_effect_unconfirmed"),
            )
        if observed_after == "on":
            return (
                observed_after,
                disposition,
                Verification(verdict="verified", reference="indicator_transition_confirmed"),
            )
        return (
            observed_after,
            disposition,
            Verification(verdict="postcondition_failed", reference="indicator_remained_off"),
        )

    async def close(self) -> bool:
        await self._channel.shutdown()
        return await self._job.cleanup()
