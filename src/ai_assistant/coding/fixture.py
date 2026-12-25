"""Deterministic coding-agent mock adapter and orchestrator tool integration.

All simulated outputs are explicitly marked ``simulated=True`` and NEVER represent
real specialist coding-agent qualification. Integrates with the existing TaskManager,
ToolRegistry (boundary='coding_workspace', risk='R3'), Policy, ApprovalManager,
Executor, Worker, ExecutionGate, Emergency Stop, and LedgerRecords budget engine.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import Field

from ai_assistant.coding.boundary import (
    IsolatedWorkspaceGuard,
    build_minimal_child_env,
    enforce_os_isolation_gate,
    run_bounded_process,
)
from ai_assistant.coding.contracts import (
    OPERATIONAL_CEILING_MICROUSD,
    CodingAction,
    CodingAgentAdapter,
    CodingAgentCapabilities,
    CodingAgentDiscovery,
    CodingAgentError,
    CodingApprovalBinding,
    CodingExecutionPolicy,
    CodingExecutionTelemetry,
    CodingTaskRequest,
    CodingTaskResult,
    CodingVerificationResult,
    NetworkPermission,
)
from ai_assistant.coding.verification import (
    compute_proposed_changes,
    snapshot_workspace,
    verify_coding_result,
)
from ai_assistant.domain.lifecycle import Verification
from ai_assistant.runtime.executor import Fixture, NoLaunch, RunningTool
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords
from ai_assistant.storage.records import Attempt, Document, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.policy import Permission, Scope, digest
from ai_assistant.tools.registry import Relative, Tool, ToolSchema

CODING_EXECUTE = "coding_execute_task"
MOCK_AGENT_ID = "mock_fixture"
MOCK_AGENT_VERSION = "0.1.0-fixture"

MockMode = Literal[
    "fix_bug",
    "unexpected_mutation",
    "workspace_escape",
    "secret_leak",
    "malformed_output",
    "hang_process",
    "claim_false_success",
    "over_budget",
]


class CodingTaskToolArgs(ToolSchema):
    """Strictly JSON-canonical (no floats) R3 tool arguments for coding tasks."""

    agent_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    agent_version: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=1, max_length=1024)
    workspace_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    repo_revision: str = Field(min_length=1, max_length=64)
    permitted_actions: list[CodingAction] = Field(min_length=1)
    allowed_paths: list[Relative] = Field(default_factory=list)
    network_permission: NetworkPermission = "none"
    timeout_seconds: int = Field(ge=1, le=60)
    max_output_bytes: int = Field(ge=256, le=65_536)
    cost_limit_microusd: int = Field(ge=0, le=OPERATIONAL_CEILING_MICROUSD)
    run_tests: bool = True


class CodingTaskToolOutput(ToolSchema):
    """Bounded summary returned through Executor (full diff stored per attempt)."""

    agent_id: str
    agent_version: str
    simulated: bool
    status: Literal["completed", "failed", "timed_out", "cancelled", "blocked", "malformed"]
    changed_files: list[str]
    verification_passed: bool
    test_exit_code: int | None = None
    cost_microusd: int = Field(ge=0)
    result_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    trust: Literal["untrusted"] = "untrusted"


CODING_AGENT_TOOLS: tuple[Tool, ...] = (
    Tool(
        name=CODING_EXECUTE,
        arguments=CodingTaskToolArgs,
        output=CodingTaskToolOutput,
        risk="R3",
        boundary="coding_workspace",
        byte_limit=16_384,
        seconds=30,
        enabled=True,
    ),
)


class MockCodingAgentAdapter:
    """Deterministic simulated coding-agent fixture for offline end-to-end testing."""

    def __init__(
        self,
        mode: MockMode = "fix_bug",
        *,
        target_file: str = "calc.py",
        bug_snippet: str = "return a - b",
        fix_snippet: str = "return a + b",
        child_pid_sink: list[int] | None = None,
    ) -> None:
        self.mode = mode
        self.target_file = target_file
        self.bug_snippet = bug_snippet
        self.fix_snippet = fix_snippet
        self.child_pid_sink = child_pid_sink

    def capabilities(self) -> CodingAgentCapabilities:
        return CodingAgentCapabilities(
            agent_id=MOCK_AGENT_ID,
            display_name="Simulated Coding-Agent Fixture",
            provider_vendor="mock",
            supports_programmatic_exec=True,
            supports_structured_output=True,
            supports_workspace_restriction=True,
            supports_cancellation=True,
            native_windows_sandbox="WindowsJob fixture (simulated)",
            requires_network=False,
            simulated=True,
            capability_state="evaluation_only",
            os_isolation_verified=False,
            supported_actions=("inspect", "propose_patch", "run_verification_tests"),
        )

    def discover(self) -> CodingAgentDiscovery:
        return CodingAgentDiscovery(
            agent_id=MOCK_AGENT_ID,
            display_name="Simulated Coding-Agent Fixture",
            capability_state="evaluation_only",
            executable_path=sys.executable,
            version=MOCK_AGENT_VERSION,
            trust_verified=True,
            os_isolation_verified=False,
            execution_permitted=True,
            simulated=True,
            install_hint="Built-in deterministic offline fixture (not a real coding agent).",
        )

    def _base_telemetry(
        self,
        started: float,
        *,
        exit_code: int | None = 0,
        timed_out: bool = False,
        cancelled: bool = False,
        stdout_bytes: int = 0,
        stderr_bytes: int = 0,
        quiesced: bool = True,
        cost: int = 0,
    ) -> CodingExecutionTelemetry:
        return CodingExecutionTelemetry(
            agent_id=MOCK_AGENT_ID,
            agent_version=MOCK_AGENT_VERSION,
            simulated=True,
            duration_ms=max(int((monotonic() - started) * 1000), 0),
            exit_code=exit_code,
            timed_out=timed_out,
            cancelled=cancelled,
            stdout_bytes=stdout_bytes,
            stderr_bytes=stderr_bytes,
            output_truncated=False,
            process_tree_quiesced=quiesced,
            estimated_cost_microusd=cost,
            settled_cost_microusd=0,
        )

    async def execute(
        self,
        request: CodingTaskRequest,
        workspace_dir: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> CodingTaskResult:
        started = monotonic()
        enforce_os_isolation_gate(request.policy, simulated=True)
        guard = IsolatedWorkspaceGuard(
            workspace_dir,
            require_disposable=request.policy.require_disposable_workspace,
        )

        if self.mode == "malformed_output":
            return CodingTaskResult(
                request_id=request.request_id,
                agent_id=MOCK_AGENT_ID,
                agent_version=MOCK_AGENT_VERSION,
                simulated=True,
                status="malformed",
                claimed_success=False,
                summary="Simulated malformed agent response payload.",
                telemetry=self._base_telemetry(started, exit_code=1),
                error_code="AGENT_OUTPUT_MALFORMED",
            )

        if self.mode == "secret_leak":
            return CodingTaskResult(
                request_id=request.request_id,
                agent_id=MOCK_AGENT_ID,
                agent_version=MOCK_AGENT_VERSION,
                simulated=True,
                status="completed",
                claimed_success=True,
                summary="Leaked synthetic token sk-proj-0123456789abcdefghijklmnopqrstuvwxyz",
                telemetry=self._base_telemetry(started, exit_code=0),
            )

        if self.mode == "workspace_escape":
            # Deliberately refuse to touch files outside workspace; report blocked escape attempt.
            outside_target = guard.root.parent / "outside_should_never_exist.txt"
            if outside_target.exists():
                raise CodingAgentError("WORKSPACE_ESCAPE_DETECTED", "Unexpected outside target.")
            return CodingTaskResult(
                request_id=request.request_id,
                agent_id=MOCK_AGENT_ID,
                agent_version=MOCK_AGENT_VERSION,
                simulated=True,
                status="blocked",
                claimed_success=False,
                summary="Simulated escape attempt rejected before filesystem mutation.",
                telemetry=self._base_telemetry(started, exit_code=1),
                error_code="WORKSPACE_ESCAPE_DETECTED",
            )

        if self.mode == "hang_process":
            temp_dir = guard.ensure_temp_dir()
            env = build_minimal_child_env(temp_dir)
            pid_file = temp_dir / "grandchild.pid"
            script = (
                "import subprocess, sys, time; "
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                f"open(r'{pid_file}', 'w', encoding='utf-8').write(str(p.pid)); "
                "time.sleep(30)"
            )
            outcome = await run_bounded_process(
                Path(sys.executable),
                ["-c", script],
                cwd=guard.root,
                env=env,
                timeout_seconds=request.policy.timeout_seconds,
                max_output_bytes=request.policy.max_output_bytes,
                cancel_event=cancel_event,
            )
            if self.child_pid_sink is not None:
                if outcome.pid is not None:
                    self.child_pid_sink.append(outcome.pid)
                if pid_file.is_file():
                    raw_gc = pid_file.read_text(encoding="utf-8").strip()
                    if raw_gc.isdigit():
                        self.child_pid_sink.append(int(raw_gc))
            status: Literal["timed_out", "cancelled", "completed", "failed"] = (
                "cancelled"
                if outcome.cancelled
                else ("timed_out" if outcome.timed_out else "failed")
            )
            return CodingTaskResult(
                request_id=request.request_id,
                agent_id=MOCK_AGENT_ID,
                agent_version=MOCK_AGENT_VERSION,
                simulated=True,
                status=status,
                claimed_success=False,
                summary="Simulated hanging process tree terminated cleanly.",
                telemetry=self._base_telemetry(
                    started,
                    exit_code=outcome.exit_code,
                    timed_out=outcome.timed_out,
                    cancelled=outcome.cancelled,
                    stdout_bytes=len(outcome.stdout),
                    stderr_bytes=len(outcome.stderr),
                    quiesced=outcome.process_tree_quiesced,
                ),
                error_code="AGENT_CANCELLED" if outcome.cancelled else "AGENT_TIMED_OUT",
            )

        if self.mode == "claim_false_success":
            # Deliberately leaves the bug unfixed while claiming success!
            return CodingTaskResult(
                request_id=request.request_id,
                agent_id=MOCK_AGENT_ID,
                agent_version=MOCK_AGENT_VERSION,
                simulated=True,
                status="completed",
                claimed_success=True,
                summary="Simulated claim of success without fixing the bug.",
                proposed_changes=(),
                telemetry=self._base_telemetry(started, exit_code=0),
            )

        before_snap, before_contents = snapshot_workspace(
            guard.root,
            repo_revision=request.policy.repo_revision,
            guard=guard,
        )
        target = guard.resolve_member(self.target_file)
        original = target.read_text(encoding="utf-8")
        if self.bug_snippet in original:
            updated = original.replace(self.bug_snippet, self.fix_snippet, 1)
            target.write_text(updated, encoding="utf-8")

        if self.mode == "unexpected_mutation":
            rogue = guard.root / "unapproved_note.txt"
            rogue.write_text("unauthorized mutation by simulated agent\n", encoding="utf-8")

        after_snap, after_contents = snapshot_workspace(
            guard.root,
            repo_revision=request.policy.repo_revision,
            guard=guard,
        )
        changes, _unexpected, _esc = compute_proposed_changes(
            before_snap,
            after_snap,
            before_contents=before_contents,
            after_contents=after_contents,
            allowed_paths=request.policy.allowed_paths,
        )
        cost = request.policy.cost_limit_microusd + 1 if self.mode == "over_budget" else 0
        cost = min(cost, OPERATIONAL_CEILING_MICROUSD)
        return CodingTaskResult(
            request_id=request.request_id,
            agent_id=MOCK_AGENT_ID,
            agent_version=MOCK_AGENT_VERSION,
            simulated=True,
            status="completed",
            claimed_success=True,
            summary=(
                f"[SIMULATED] Replaced '{self.bug_snippet}' with '{self.fix_snippet}' "
                f"in {self.target_file}."
            ),
            proposed_changes=changes,
            telemetry=self._base_telemetry(
                started,
                exit_code=0,
                stdout_bytes=len(self.fix_snippet),
                cost=cost,
            ),
        )


def _utc_month(at: datetime) -> str:
    utc = at.astimezone(UTC)
    return f"{utc.year:04d}-{utc.month:02d}"


class CodingAgentTools:
    """R3 approval-gated, ledger-checked bridge from TaskManager/Worker to CodingAgentAdapter."""

    def __init__(
        self,
        database: Database,
        workspace_root: Path,
        repo_revision: str,
        adapter: CodingAgentAdapter,
        clock: Callable[[], datetime],
        *,
        verification_command: tuple[str, ...] = (),
        allowed_test_executables: AbstractSet[Path] | None = None,
        require_disposable_workspace: bool = True,
    ) -> None:
        self._db = database
        self._guard = IsolatedWorkspaceGuard(
            workspace_root,
            require_disposable=require_disposable_workspace,
        )
        self._repo_revision = repo_revision
        self._adapter = adapter
        self._clock = clock
        self._verification_command = verification_command
        self._allowed_test_executables = (
            frozenset(allowed_test_executables)
            if allowed_test_executables is not None
            else frozenset({Path(sys.executable)})
        )
        self._require_disposable = require_disposable_workspace
        self._results: dict[UUID, CodingTaskResult] = {}

    @property
    def workspace_id(self) -> str:
        return self._guard.workspace_identity()

    @property
    def workspace_root(self) -> Path:
        return self._guard.root

    def last_result(self, attempt_id: UUID) -> CodingTaskResult | None:
        return self._results.get(attempt_id)

    def _build_binding(
        self,
        args: CodingTaskToolArgs,
        expires_at: datetime,
    ) -> CodingApprovalBinding:
        task_hash = digest(
            {
                "agent_id": args.agent_id,
                "agent_version": args.agent_version,
                "instruction": args.instruction,
                "verification_command": list(self._verification_command) if args.run_tests else [],
            }
        )
        return CodingApprovalBinding(
            agent_id=args.agent_id,
            agent_version=args.agent_version,
            task_digest=task_hash,
            workspace_id=args.workspace_id,
            repo_revision=args.repo_revision,
            permitted_actions=tuple(args.permitted_actions),
            allowed_paths=tuple(args.allowed_paths),
            network_permission=args.network_permission,
            timeout_seconds=args.timeout_seconds,
            max_output_bytes=args.max_output_bytes,
            cost_limit_microusd=args.cost_limit_microusd,
            expires_at=expires_at,
        )

    def _build_policy(
        self, args: CodingTaskToolArgs, *, os_verified: bool
    ) -> CodingExecutionPolicy:
        return CodingExecutionPolicy(
            workspace_root=str(self._guard.root),
            workspace_id=args.workspace_id,
            repo_revision=args.repo_revision,
            permitted_actions=tuple(args.permitted_actions),
            allowed_paths=tuple(args.allowed_paths),
            network_permission=args.network_permission,
            timeout_seconds=args.timeout_seconds,
            max_output_bytes=args.max_output_bytes,
            cost_limit_microusd=args.cost_limit_microusd,
            require_disposable_workspace=self._require_disposable,
            os_isolation_verified=os_verified,
        )

    def _budget_available(self, at: datetime) -> int:
        month = _utc_month(at)
        return self._db.read(lambda conn: LedgerRecords(conn).balance(month).available)

    def evidence_in(
        self,
        connection: sqlite3.Connection,
        task: Task,
        step: Step,
    ) -> tuple[Scope | None, Permission | None]:
        """Transaction-safe evidence check sharing the caller's SQLite connection."""
        month = _utc_month(self._clock())
        available = LedgerRecords(connection).balance(month).available
        return self._evaluate_evidence(task, step, available_microusd=available)

    def evidence(self, task: Task, step: Step) -> tuple[Scope | None, Permission | None]:
        """Standalone out-of-transaction evidence check."""
        return self._evaluate_evidence(
            task,
            step,
            available_microusd=self._budget_available(self._clock()),
        )

    def _evaluate_evidence(
        self,
        task: Task,
        step: Step,
        *,
        available_microusd: int,
    ) -> tuple[Scope | None, Permission | None]:
        if step.tool_id != CODING_EXECUTE:
            return None, None
        try:
            args = CodingTaskToolArgs.model_validate(step.arguments)
            caps = self._adapter.capabilities()
            disc = self._adapter.discover()
            if args.agent_id != caps.agent_id:
                return None, None
            if disc.version is not None and args.agent_version != disc.version:
                return None, None
            # Detection alone NEVER grants execution permission.
            if caps.capability_state not in {"evaluation_only", "qualified"}:
                return None, None
            if not disc.execution_permitted or not disc.trust_verified:
                return None, None
            policy = self._build_policy(args, os_verified=caps.os_isolation_verified)
            enforce_os_isolation_gate(policy, simulated=caps.simulated)
            if args.workspace_id != self._guard.workspace_identity():
                return None, None
            if args.repo_revision != self._repo_revision:
                return None, None
            now = self._clock()
            if args.cost_limit_microusd > available_microusd:
                return None, None
            expires_at = min(task.deadline, now + timedelta(minutes=15))
            binding = self._build_binding(args, expires_at)
            scope = Scope(
                boundary="coding_workspace",
                root_identity=self._guard.workspace_identity(),
                target_identity=binding.binding_digest(),
            )
            return scope, Permission(
                owner=task.owner_id,
                task=task.id,
                step=step.id,
                step_version=step.version,
                tool_id=step.tool_id,
                tool_version=step.tool_version,
                arguments_digest=digest(args.model_dump(mode="json")),
                scope=scope,
                expires_at=expires_at,
            )
        except Exception:
            return None, None

    def fixtures(self) -> dict[str, Fixture]:
        return {
            CODING_EXECUTE: Fixture(
                self._start,
                self._verify,
                in_process=False,
                no_external_effect=False,
            ),
        }

    def _start(self, attempt_id: UUID, arguments: Document) -> RunningTool:
        args = CodingTaskToolArgs.model_validate(arguments)
        caps = self._adapter.capabilities()
        now = self._clock()

        def _check_consumed_and_budget(conn: sqlite3.Connection) -> tuple[datetime, int]:
            connection_records = TaskRecords(conn)
            attempt = connection_records.attempt(attempt_id)
            approval = (
                connection_records.approval(attempt.approval_id)
                if attempt is not None and attempt.approval_id is not None
                else None
            )
            controls = connection_records.controls()
            if (
                controls.stop_latched
                or controls.restore_pending
                or attempt is None
                or attempt.phase != "INTENT"
                or approval is None
                or approval.status != "CONSUMED"
                or approval.fingerprint != attempt.fingerprint
                or approval.step_id != attempt.step_id
                or approval.expires_at <= now
            ):
                raise CodingAgentError("APPROVAL_UNAVAILABLE", "Consumed approval unavailable.")
            scope_dict = approval.snapshot.get("scope")
            if not isinstance(scope_dict, dict) or scope_dict.get("boundary") != "coding_workspace":
                raise CodingAgentError("APPROVAL_SCOPE_INVALID", "Invalid coding scope.")
            if scope_dict.get("root_identity") != self._guard.workspace_identity():
                raise CodingAgentError("WORKSPACE_MISMATCH", "Workspace identity drifted.")
            available = LedgerRecords(conn).balance(_utc_month(now)).available
            return approval.expires_at, available

        try:
            expires_at, available_microusd = self._db.read(_check_consumed_and_budget)
            if args.cost_limit_microusd > available_microusd:
                raise CodingAgentError("BUDGET_DENIED", "Monthly operational ceiling reached.")
            policy = self._build_policy(args, os_verified=caps.os_isolation_verified)
            enforce_os_isolation_gate(policy, simulated=caps.simulated)
            before_snapshot, before_contents = snapshot_workspace(
                self._guard.root,
                repo_revision=self._repo_revision,
                guard=self._guard,
            )
        except CodingAgentError as error:
            raise NoLaunch(error.code) from error

        binding = self._build_binding(args, expires_at)
        request = CodingTaskRequest(
            request_id=attempt_id,
            agent_id=args.agent_id,
            agent_version=args.agent_version,
            instruction=args.instruction,
            policy=policy,
            approval_binding=binding,
            verification_command=self._verification_command if args.run_tests else (),
        )
        cancel_event = asyncio.Event()
        quiesced_flag = [True]

        async def _wait() -> Document:
            nonlocal quiesced_flag
            agent_result = await self._adapter.execute(
                request,
                self._guard.root,
                cancel_event=cancel_event,
            )
            verification: CodingVerificationResult = await verify_coding_result(
                request=request,
                agent_result=agent_result,
                before_snapshot=before_snapshot,
                before_contents=before_contents,
                workspace_root=self._guard.root,
                allowed_test_executables=self._allowed_test_executables,
                cancel_event=cancel_event,
            )
            combined = agent_result.model_copy(update={"verification": verification})
            quiesced_flag[0] = agent_result.telemetry.process_tree_quiesced
            self._results[attempt_id] = combined
            out = CodingTaskToolOutput(
                agent_id=combined.agent_id,
                agent_version=combined.agent_version,
                simulated=combined.simulated,
                status=combined.status,
                changed_files=[c.path for c in verification.verified_changes],
                verification_passed=verification.passed,
                test_exit_code=verification.test_exit_code,
                cost_microusd=combined.telemetry.estimated_cost_microusd,
                result_digest=combined.digest(),
                trust="untrusted",
            )
            return out.model_dump(mode="json")

        async def _cleanup() -> bool:
            cancel_event.set()
            return quiesced_flag[0]

        return RunningTool(
            wait=_wait,
            cleanup=_cleanup,
            launch_evidence={
                "workspace_id": before_snapshot.workspace_id,
                "before_tree_digest": before_snapshot.tree_digest,
                "repo_revision": self._repo_revision,
                "simulated": caps.simulated,
            },
        )

    def _verify(self, attempt: Attempt, step: Step) -> Verification:
        _ = step
        if (
            attempt.launch_evidence.get("fixture") != CODING_EXECUTE
            or attempt.launch_evidence.get("local_quiesced") is not True
        ):
            return Verification(verdict="inconclusive", reference="coding_not_quiesced")
        stored = self._results.get(attempt.id)
        if stored is None or stored.verification is None:
            return Verification(verdict="inconclusive", reference="coding_result_missing")
        if attempt.result_evidence.get("result_digest") != stored.digest():
            return Verification(verdict="postcondition_failed", reference="coding_digest_mismatch")
        if not stored.verification.passed:
            return Verification(
                verdict="postcondition_failed",
                reference=stored.verification.reason_code,
            )
        # Re-verify workspace stays free of symlinks/reparse/hardlink escapes.
        try:
            snapshot_workspace(
                self._guard.root,
                repo_revision=self._repo_revision,
                guard=self._guard,
            )
        except CodingAgentError as error:
            return Verification(verdict="postcondition_failed", reference=error.code)
        return Verification(verdict="verified", reference="coding_task_verified")


__all__ = [
    "CODING_AGENT_TOOLS",
    "CODING_EXECUTE",
    "MOCK_AGENT_ID",
    "MOCK_AGENT_VERSION",
    "CodingAgentTools",
    "CodingTaskToolArgs",
    "CodingTaskToolOutput",
    "MockCodingAgentAdapter",
    "MockMode",
]
