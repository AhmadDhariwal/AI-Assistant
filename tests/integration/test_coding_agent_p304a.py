"""Focused deterministic tests for P3-04A provider-neutral coding-agent architecture.

Covers all 14 required verification areas:
1. Portable discovery & path validation (including spaces)
2. Provisioning integration (skip compatible, plan missing, zero auto-install/elevation)
3. Unsupported, missing, detected-only, and disabled real agents
4. Invalid permissions & policy flags
5. Approval expiration, binding mutation, and single-use replay prevention
6. Workspace escape attempts (real NTFS directory junction + hardlink + mock escape)
7. Secret exposure prevention (child env scrubbing + instruction/output credential rejection)
8. Invalid arguments & shell interpolation denial
9. Malformed agent output
10. Unexpected file mutations, protected `.git`/`.env` mutation, and false success claim
11. Timeouts, cancellation & real WindowsJob parent+grandchild process-tree cleanup
12. Durable Emergency Stop integration
13. Cost-limit enforcement under the $27 operational ceiling / $3 protected reserve
14. Full end-to-end deterministic workflow via real Worker / Executor / ApprovalManager
"""

from __future__ import annotations

import asyncio
import ctypes as c
import os
import subprocess
import sys
from ctypes import wintypes as w
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from ai_assistant.coding import (
    CODING_AGENT_TOOLS,
    CODING_EXECUTE,
    MOCK_AGENT_ID,
    MOCK_AGENT_VERSION,
    OPERATIONAL_CEILING_MICROUSD,
    CodingAgentDiscovery,
    CodingAgentError,
    CodingAgentTools,
    CodingApprovalBinding,
    CodingExecutionPolicy,
    CodingTaskRequest,
    DisabledRealCodingAgentAdapter,
    IsolatedWorkspaceGuard,
    MockCodingAgentAdapter,
    MockMode,
    build_minimal_child_env,
    discover_coding_agents,
    enforce_os_isolation_gate,
    run_bounded_process,
    snapshot_workspace,
    validate_agent_executable,
    validate_command_spec,
    verify_coding_result,
)
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.domain.lifecycle import IntakeAdmission, StopActive, TaskIntake
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.contracts import ToolProposal
from ai_assistant.runtime.control import ExecutionControl
from ai_assistant.runtime.executor import Executor
from ai_assistant.runtime.hardware import HardwareProfile
from ai_assistant.runtime.provisioning import inspect_environment
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords
from ai_assistant.storage.records import Task
from ai_assistant.storage.repositories import TaskRecords, TaskRepository
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import PHASE_ONE, Denied

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
_BUGGY_CALC = "def add(a: int, b: int) -> int:\n    return a - b\n"
_TEST_CALC = (
    "import unittest\n"
    "from calc import add\n\n"
    "class TestCalc(unittest.TestCase):\n"
    "    def test_add(self):\n"
    "        self.assertEqual(add(2, 3), 5)\n"
    "        self.assertEqual(add(-1, 4), 3)\n\n"
    "if __name__ == '__main__':\n"
    "    unittest.main()\n"
)


def _make_repo(base: Path) -> Path:
    repo = base / "Disposable Coding Repo With Spaces"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "calc.py").write_text(_BUGGY_CALC, encoding="utf-8")
    (repo / "test_calc.py").write_text(_TEST_CALC, encoding="utf-8")
    (repo / "README.md").write_text("Synthetic fixture repo.\n", encoding="utf-8")
    return repo


def _hw() -> HardwareProfile:
    return HardwareProfile(
        os_name="Windows",
        os_version="10.0.26100",
        windows_build=26100,
        supported_os=True,
        architecture="amd64",
        supported_arch=True,
        cpu_logical_cores=8,
        total_ram_mib=16384,
        available_ram_mib=8192,
        disk_drive="C:\\",
        disk_free_mib=50_000,
        disk_total_mib=100_000,
        is_admin=False,
        gpus=(),
        has_discrete_gpu=False,
    )


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel = c.WinDLL("kernel32", use_last_error=True)
        open_proc = kernel.OpenProcess
        open_proc.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        open_proc.restype = w.HANDLE
        close_handle = kernel.CloseHandle
        close_handle.argtypes = [w.HANDLE]
        close_handle.restype = w.BOOL
        wait = kernel.WaitForSingleObject
        wait.argtypes = [w.HANDLE, w.DWORD]
        wait.restype = w.DWORD
        # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        handle = open_proc(0x1000 | 0x00100000, False, pid)
        if not handle:
            return False
        try:
            # WAIT_TIMEOUT (258) means process is still running.
            return int(wait(handle, 0)) == 258
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _make_harness(
    tmp_path: Path,
    *,
    mode: MockMode = "fix_bug",
    repo_revision: str = "rev-0001",
    clock_box: list[datetime] | None = None,
    child_pid_sink: list[int] | None = None,
    run_tests: bool = True,
    allowed_paths: tuple[str, ...] = ("calc.py",),
    timeout_seconds: int = 10,
    cost_limit_microusd: int = 0,
    adapter_override=None,
) -> tuple[Database, Worker, ExecutionControl, CodingAgentTools, Path]:
    repo = _make_repo(tmp_path)
    db = Database()
    box = clock_box if clock_box is not None else [NOW]
    clock = lambda: box[0]  # noqa: E731
    adapter = adapter_override or MockCodingAgentAdapter(mode=mode, child_pid_sink=child_pid_sink)
    ver_cmd = (sys.executable, "-m", "unittest", "test_calc.py") if run_tests else ()
    coding_tools = CodingAgentTools(
        db,
        repo,
        repo_revision,
        adapter,
        clock,
        verification_command=ver_cmd,
        allowed_test_executables=frozenset({Path(sys.executable)}),
    )
    registry = PHASE_ONE.extended(CODING_AGENT_TOOLS)
    policy = Policy(registry)
    repository = TaskRepository(db)
    tasks = TaskManager(repository)
    approvals = ApprovalManager(
        repository,
        policy,
        transactional_evidence=coding_tools.evidence_in,
    )
    executor = Executor(db, tasks, policy, approvals, clock, coding_tools.fixtures())

    async def proposer(_task: Task) -> tuple[ToolProposal, ...]:
        caps = adapter.capabilities()
        disc = adapter.discover()
        return (
            ToolProposal(
                call_id="coding-call-1",
                name=CODING_EXECUTE,
                arguments={
                    "agent_id": caps.agent_id,
                    "agent_version": disc.version or "0.0.0",
                    "instruction": "Fix add() bug in calc.py to return a + b.",
                    "workspace_id": coding_tools.workspace_id,
                    "repo_revision": repo_revision,
                    "permitted_actions": ["inspect", "propose_patch", "run_verification_tests"],
                    "allowed_paths": list(allowed_paths),
                    "network_permission": "none",
                    "timeout_seconds": timeout_seconds,
                    "max_output_bytes": 16_384,
                    "cost_limit_microusd": cost_limit_microusd,
                    "run_tests": run_tests,
                },
            ),
        )

    worker = Worker(db, tasks, approvals, executor, policy, clock, proposer=proposer)
    control = ExecutionControl(db, ConversationManager(db), clock)
    return db, worker, control, coding_tools, repo


def _submit_coding_task(worker: Worker, clock: datetime) -> Task:
    task, replay = worker.tasks.submit(
        "owner",
        TaskIntake(instruction="fix calc bug via coding agent"),
        IntakeAdmission(deadline=clock + timedelta(minutes=10)),
        clock,
    )
    assert not replay
    return task


def _approve_pending(db: Database, worker: Worker, task_id, at: datetime):
    items, _ = worker.approvals.list("owner", None, task_id, 10, 0, at)
    assert len(items) == 1
    pending = items[0]
    assert pending.status == "PENDING"
    return worker.approvals.decide(
        "owner",
        pending.id,
        pending.step_version,
        pending.fingerprint,
        "approve",
        at,
    )


# ---------------------------------------------------------------------------
# 1. Portable discovery & executable trust validation (including spaces)
# ---------------------------------------------------------------------------


def test_discovery_portable_paths_with_spaces_and_trust_rejection(tmp_path: Path) -> None:
    install_dir = tmp_path / "Custom Program Files" / "Codex CLI"
    install_dir.mkdir(parents=True)
    fake_codex = install_dir / "codex.exe"
    fake_codex.write_bytes(b"MZ-fake-codex-binary-for-discovery-only")

    results = discover_coding_agents(
        search_dirs=(install_dir,),
        path_env="",
        probe_version=lambda _p: "codex-cli 0.1.0-test",
        allow_temp_fixture=True,
    )
    by_id = {d.agent_id: d for d in results}
    codex = by_id["codex"]
    assert codex.capability_state == "detected"
    assert codex.trust_verified is True
    assert codex.executable_path == str(fake_codex.resolve())
    assert codex.executable_sha256 == sha256(fake_codex.read_bytes()).hexdigest()
    assert codex.version == "codex-cli 0.1.0-test"
    # Detection alone MUST NEVER grant execution permission!
    assert codex.execution_permitted is False
    assert codex.os_isolation_verified is False

    # Missing agents report not_installed.
    assert by_id["gemini_cli"].capability_state == "not_installed"
    assert by_id["gemini_cli"].execution_permitted is False

    # Trust validation rejects relative, UNC, traversal, and CWD hijack paths.
    assert validate_agent_executable(Path("codex.exe"))[0] is False
    assert validate_agent_executable(Path(r"\\server\share\codex.exe"))[0] is False
    assert validate_agent_executable(install_dir / ".." / "Codex CLI" / "codex.exe")[0] is False
    # Current repo cwd check (disallow when allow_temp_fixture=False).
    repo_root_file = Path.cwd() / "pyproject.toml"
    ok, _digest, reason = validate_agent_executable(repo_root_file, allow_temp_fixture=False)
    assert ok is False
    assert reason == "CWD_HIJACK_DENIED"


def test_discovery_contract_blocks_execution_when_only_detected() -> None:
    with pytest.raises(ValidationError):
        CodingAgentDiscovery(
            agent_id="codex",
            display_name="OpenAI Codex CLI",
            capability_state="detected",
            trust_verified=True,
            os_isolation_verified=False,
            execution_permitted=True,
            simulated=False,
        )


# ---------------------------------------------------------------------------
# 2. Provisioning integration
# ---------------------------------------------------------------------------


def test_provisioning_integrates_coding_agent_discovery_without_mutation(tmp_path: Path) -> None:
    checkout = tmp_path / "Portable Checkout With Spaces"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]\nname='ai-assistant'\n", encoding="utf-8")
    (checkout / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (checkout / ".env").write_text("APP_ENV=local\n", encoding="utf-8")

    fake_discoveries = (
        CodingAgentDiscovery(
            agent_id="codex",
            display_name="OpenAI Codex CLI",
            capability_state="detected",
            executable_path=r"C:\Tools\Codex\codex.exe",
            executable_sha256="a" * 64,
            version="0.1.0",
            trust_verified=True,
            os_isolation_verified=False,
            execution_permitted=False,
        ),
        CodingAgentDiscovery(
            agent_id="gemini_cli",
            display_name="Google Gemini CLI",
            capability_state="not_installed",
            estimated_download_mb=35,
            estimated_disk_mb=110,
        ),
    )

    plan = inspect_environment(
        checkout,
        capabilities=("core", "coding-agent"),
        hardware_probe=lambda _p: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _p: True,
        browser_probe=lambda: None,
        coding_agent_probe=lambda: fake_discoveries,
    )
    assert plan.requires_admin is False
    step_map = {s.step_id: s for s in plan.steps}
    assert step_map["coding-agent-skip-codex"].action == "skip_compatible"
    assert step_map["coding-agent-plan-gemini_cli"].action == "manual_prerequisite"
    assert step_map["coding-agent-plan-gemini_cli"].estimated_download_mb == 35
    assert step_map["coding-agent-plan-gemini_cli"].requires_admin is False
    # Hardware recommendation stays separate from compatibility.
    assert plan.recommendation.tier == "local_eval_capable"
    # Existing .env preserved untouched.
    assert (checkout / ".env").read_text(encoding="utf-8") == "APP_ENV=local\n"


def test_project_local_pinned_codex_discovery_and_kit_restore(tmp_path: Path) -> None:
    from ai_assistant.coding.discovery import (
        CODEX_PINNED_EXE_SHA256,
        CODEX_PINNED_REL_PATH,
        CODEX_PINNED_RELEASE,
    )
    from ai_assistant.runtime.provisioning import ARTIFACT_PINS

    assert ARTIFACT_PINS[CODEX_PINNED_REL_PATH] == CODEX_PINNED_EXE_SHA256
    checkout = tmp_path / "Portable Codex Checkout"
    codex_dir = checkout / "vendor" / "codex" / CODEX_PINNED_RELEASE
    codex_dir.mkdir(parents=True)
    fake_codex = codex_dir / "codex.exe"
    fake_codex.write_bytes(b"MZ-project-local-codex-placeholder")

    # Project-local vendor/codex is discovered and trust-verified even if inside cwd,
    # while execution_permitted remains strictly False.
    prev_cwd = Path.cwd()
    import os

    os.chdir(checkout)
    try:
        results = discover_coding_agents(project_root=checkout, path_env="")
        by_id = {d.agent_id: d for d in results}
        assert by_id["codex"].capability_state == "detected"
        assert by_id["codex"].trust_verified is True
        assert by_id["codex"].execution_permitted is False
        assert by_id["codex"].executable_path == str(fake_codex.resolve())

        # Arbitrary CWD file outside vendor/codex MUST still fail CWD_HIJACK_DENIED.
        rogue = checkout / "codex.exe"
        rogue.write_bytes(b"MZ-rogue")
        ok, _digest, reason = validate_agent_executable(
            rogue, trusted_vendor_root=checkout / "vendor" / "codex"
        )
        assert ok is False and reason == "CWD_HIJACK_DENIED"
    finally:
        os.chdir(prev_cwd)

    # Plan mode with approved kit missing file hash verification fails closed.
    checkout2 = tmp_path / "Codex Kit Checkout"
    checkout2.mkdir()
    (checkout2 / "pyproject.toml").write_text("[project]\nname='ai-assistant'\n", encoding="utf-8")
    (checkout2 / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    kit = tmp_path / "approved-kit"
    kit_codex = kit / CODEX_PINNED_REL_PATH
    kit_codex.parent.mkdir(parents=True, exist_ok=True)
    kit_codex.write_bytes(b"MZ-tampered-codex")
    plan = inspect_environment(
        checkout2,
        capabilities=("core", "coding-agent"),
        approved_kit=kit,
        hardware_probe=lambda _p: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _p: True,
        coding_agent_probe=lambda: (
            CodingAgentDiscovery(
                agent_id="codex",
                display_name="OpenAI Codex CLI",
                capability_state="not_installed",
                estimated_download_mb=197,
                estimated_disk_mb=390,
            ),
        ),
    )
    step_map = {s.step_id: s for s in plan.steps}
    assert step_map["restore-codex-cli"].action == "restore_kit"
    assert step_map["restore-codex-cli"].requires_admin is False
    dep_map = {d.name: d for d in plan.dependencies}
    assert "powershell-7-msi" in dep_map


# ---------------------------------------------------------------------------
# 3. Unsupported, missing, detected-only, and disabled real agents
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_real_coding_agents_fail_closed_and_unsupported_rejected(tmp_path: Path) -> None:
    with pytest.raises(CodingAgentError) as exc:
        DisabledRealCodingAgentAdapter("unknown_agent")
    assert exc.value.code == "AGENT_UNSUPPORTED"

    repo = _make_repo(tmp_path)
    guard = IsolatedWorkspaceGuard(repo)
    policy = CodingExecutionPolicy(
        workspace_root=str(repo),
        workspace_id=guard.workspace_identity(),
        repo_revision="rev-1",
        permitted_actions=("inspect",),
        allowed_paths=("calc.py",),
        timeout_seconds=10,
        max_output_bytes=4096,
        cost_limit_microusd=0,
    )
    req = CodingTaskRequest(
        request_id=uuid4(),
        agent_id="codex",
        agent_version="0.1.0",
        instruction="Inspect calc.py",
        policy=policy,
    )
    for agent_id in ("codex", "gemini_cli", "claude_code", "antigravity"):
        real = DisabledRealCodingAgentAdapter(agent_id)
        caps = real.capabilities()
        assert caps.capability_state == "blocked"
        assert caps.os_isolation_verified is False
        assert real.discover().execution_permitted is False
        with pytest.raises(CodingAgentError) as err:
            await real.execute(req, repo)
        assert err.value.code == "AGENT_ISO_UNCOMMISSIONED"

    # Orchestrator blocks real agent even when proposed.
    db, worker, _control, _tools, _repo = _make_harness(
        tmp_path / "orch_real",
        adapter_override=DisabledRealCodingAgentAdapter("codex"),
    )
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()  # plan -> READY
        await worker.tick()  # policy evaluate -> BLOCKED (since codex is blocked)
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status == "BLOCKED"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Invalid permissions & policy flags
# ---------------------------------------------------------------------------


def test_invalid_permissions_and_paths_rejected(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    guard = IsolatedWorkspaceGuard(repo)
    base_kwargs = {
        "workspace_root": str(repo),
        "workspace_id": guard.workspace_identity(),
        "repo_revision": "rev-1",
        "permitted_actions": ("inspect",),
        "timeout_seconds": 10,
        "max_output_bytes": 4096,
        "cost_limit_microusd": 0,
    }
    for bad_flag in ("allow_git_mutations", "allow_auto_apply", "allow_shell_interpolation"):
        with pytest.raises(ValidationError):
            CodingExecutionPolicy(**base_kwargs, **{bad_flag: True})  # type: ignore[arg-type]

    for bad_path in (".git/config", ".env", "../escape.py", "secrets.json"):
        with pytest.raises(ValidationError):
            CodingExecutionPolicy(**base_kwargs, allowed_paths=(bad_path,))  # type: ignore[arg-type]

    net_policy = CodingExecutionPolicy(
        **base_kwargs,
        allowed_paths=("calc.py",),
        network_permission="approved_provider_only",
        os_isolation_verified=False,
    )
    with pytest.raises(CodingAgentError) as exc:
        enforce_os_isolation_gate(net_policy, simulated=True)
    assert exc.value.code == "NETWORK_PERMISSION_DENIED"


# ---------------------------------------------------------------------------
# 5. Approval expiration, binding mutation, and single-use replay
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_expiration_binding_and_replay_prevention(tmp_path: Path) -> None:
    clock_box = [NOW]
    db, worker, _control, tools, repo = _make_harness(tmp_path, clock_box=clock_box)
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()  # QUEUED -> READY
        await worker.tick()  # READY -> AWAITING_APPROVAL
        await worker.tick()  # create PENDING approval
        items, _ = worker.approvals.list("owner", None, task.id, 10, 0, NOW)
        assert len(items) == 1
        pending = items[0]

        # Approve and verify single-use execution succeeds.
        approved = worker.approvals.decide(
            "owner",
            pending.id,
            pending.step_version,
            pending.fingerprint,
            "approve",
            NOW,
        )
        assert approved.status == "APPROVED"
        await worker.tick()  # execute
        await worker.tick()  # verify
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status == "SUCCEEDED"

        # Replay of consumed approval is rejected.
        consumed = db.read(lambda c: TaskRecords(c).approval(pending.id))
        assert consumed is not None and consumed.status == "CONSUMED"
        with pytest.raises(Denied):
            worker.approvals.decide(
                "owner",
                pending.id,
                consumed.step_version,
                consumed.fingerprint,
                "approve",
                NOW,
            )

        # Expired approval cannot authorize a new task.
        clock_box[0] = NOW + timedelta(minutes=20)
        task2 = _submit_coding_task(worker, clock_box[0])
        await worker.tick()
        await worker.tick()
        await worker.tick()
        items2, _ = worker.approvals.list("owner", None, task2.id, 10, 0, clock_box[0])
        assert len(items2) == 1
        p2 = items2[0]
        clock_box[0] = p2.expires_at + timedelta(seconds=1)
        with pytest.raises(Denied):
            worker.approvals.decide(
                "owner",
                p2.id,
                p2.step_version,
                p2.fingerprint,
                "approve",
                clock_box[0],
            )

        # Verify CodingApprovalBinding digest changes on any mutated attribute.
        b1 = CodingApprovalBinding(
            agent_id=MOCK_AGENT_ID,
            agent_version=MOCK_AGENT_VERSION,
            task_digest="b" * 64,
            workspace_id=tools.workspace_id,
            repo_revision="rev-0001",
            permitted_actions=("inspect",),
            allowed_paths=("calc.py",),
            timeout_seconds=10,
            max_output_bytes=4096,
            cost_limit_microusd=0,
            expires_at=NOW + timedelta(minutes=5),
        )
        b2 = b1.model_copy(update={"repo_revision": "rev-0002"})
        assert b1.binding_digest() != b2.binding_digest()
        assert (repo / "calc.py").read_text(encoding="utf-8").find("return a + b") >= 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. Workspace escape attempts (real NTFS junction + hardlink + mock escape)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_workspace_escape_junction_hardlink_and_mock_mode(tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret_dir"
    outside.mkdir()
    outside_file = outside / "secret.txt"
    outside_file.write_text("TOP-SECRET-OUTSIDE\n", encoding="utf-8")

    # (a) Real NTFS hardlink escape inside disposable workspace.
    repo_hl = _make_repo(tmp_path / "hl")
    hardlink_path = repo_hl / "linked.txt"
    os.link(outside_file, hardlink_path)
    with pytest.raises(CodingAgentError) as exc_hl:
        snapshot_workspace(repo_hl)
    assert exc_hl.value.code == "HARDLINK_ESCAPE_DETECTED"

    # (b) Real NTFS directory junction escape inside disposable workspace (no admin required!).
    if os.name == "nt":
        repo_jn = _make_repo(tmp_path / "jn")
        junction = repo_jn / "escape_junction"
        res = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
        try:
            with pytest.raises(CodingAgentError) as exc_jn:
                snapshot_workspace(repo_jn)
            assert exc_jn.value.code == "WORKSPACE_ESCAPE_DETECTED"
            # Guard resolve_member also rejects traversing the junction.
            guard = IsolatedWorkspaceGuard(repo_jn)
            with pytest.raises(CodingAgentError) as exc_mem:
                guard.resolve_member("escape_junction/notes.txt")
            assert exc_mem.value.code == "WORKSPACE_ESCAPE_DETECTED"
        finally:
            subprocess.run(["cmd.exe", "/c", "rmdir", str(junction)], check=False)

    # (c) Mock workspace_escape mode fails closed and touches nothing outside.
    db, worker, _control, tools, _repo = _make_harness(
        tmp_path / "esc_mock",
        mode="workspace_escape",
    )
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()
        await worker.tick()
        await worker.tick()
        _approve_pending(db, worker, task.id, NOW)
        await worker.tick()
        await worker.tick()
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status != "SUCCEEDED"
        assert not (tools.workspace_root.parent / "outside_should_never_exist.txt").exists()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 7. Secret exposure prevention (env scrubbing + subprocess + output leak)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_secret_env_scrubbing_and_credential_leak_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_vars = {
        "OPENAI_API_KEY": "sk-test-openai-secret-12345678901234567890",
        "DEEPSEEK_API_KEY": "sk-test-deepseek-secret-12345678901234567890",
        "GEMINI_API_KEY": "AIzaSyTestSecretKey0000000000000000000",
        "TAVILY_API_KEY": "tvly-test-secret-00000000000000000000",
        "LOCAL_API_TOKEN": "local-api-token-secret-0123456789abcdef",
        "ANTHROPIC_API_KEY": "sk-ant-test-secret-0123456789abcdef",
        "CODEX_API_KEY": "sk-codex-test-secret-0123456789abcdef",
        "GITHUB_TOKEN": "ghp_testSecretToken0123456789abcdef",
        "HTTPS_PROXY": "http://proxy.invalid:8080",
    }
    for k, v in secret_vars.items():
        monkeypatch.setenv(k, v)

    repo = _make_repo(tmp_path)
    guard = IsolatedWorkspaceGuard(repo)
    env = build_minimal_child_env(guard.ensure_temp_dir())
    for k in secret_vars:
        assert k not in env

    # Launch a real harmless Python child subprocess and confirm zero secrets inherited!
    outcome = await run_bounded_process(
        Path(sys.executable),
        ["-c", "import json, os; print(json.dumps(sorted(os.environ.keys())))"],
        cwd=repo,
        env=env,
        timeout_seconds=5,
        max_output_bytes=4096,
    )
    assert outcome.exit_code == 0
    assert outcome.process_tree_quiesced is True
    child_keys = outcome.stdout.decode("utf-8")
    for k in secret_vars:
        assert k not in child_keys

    # Credential in task instruction rejected by schema validation.
    with pytest.raises(ValidationError):
        CodingTaskRequest(
            request_id=uuid4(),
            agent_id=MOCK_AGENT_ID,
            agent_version=MOCK_AGENT_VERSION,
            instruction="Use key sk-proj-0123456789abcdefghijklmnopqrstuvwxyz",
            policy=CodingExecutionPolicy(
                workspace_root=str(repo),
                workspace_id=guard.workspace_identity(),
                repo_revision="rev-1",
                permitted_actions=("inspect",),
                allowed_paths=("calc.py",),
                timeout_seconds=10,
                max_output_bytes=4096,
                cost_limit_microusd=0,
            ),
        )

    # Mock secret_leak mode rejected by independent verifier.
    db, worker, _control, _tools, _r = _make_harness(tmp_path / "leak", mode="secret_leak")
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()
        await worker.tick()
        await worker.tick()
        _approve_pending(db, worker, task.id, NOW)
        await worker.tick()
        await worker.tick()
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status != "SUCCEEDED"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 8. Invalid arguments & shell interpolation denial
# ---------------------------------------------------------------------------


def test_command_validation_rejects_shells_metachars_and_traversal() -> None:
    exe = Path(sys.executable)
    allowed = frozenset({exe})
    for bad_exe in (
        Path(r"C:\Windows\System32\cmd.exe"),
        Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"),
    ):
        if bad_exe.exists():
            with pytest.raises(CodingAgentError) as exc:
                validate_command_spec(bad_exe, ["-c", "echo hi"], allowed_executables={bad_exe})
            assert exc.value.code == "SHELL_EXECUTABLE_DENIED"

    for bad_arg in (
        "a; whoami",
        "a | b",
        "a && b",
        "$(id)",
        "foo/../bar",
        "sk-proj-0123456789abcdef",
    ):
        with pytest.raises(CodingAgentError):
            validate_command_spec(exe, [bad_arg], allowed_executables=allowed)


# ---------------------------------------------------------------------------
# 9. Malformed agent output
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_malformed_agent_output_fails_closed(tmp_path: Path) -> None:
    db, worker, _control, _tools, _repo = _make_harness(tmp_path, mode="malformed_output")
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()
        await worker.tick()
        await worker.tick()
        _approve_pending(db, worker, task.id, NOW)
        await worker.tick()
        await worker.tick()
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status != "SUCCEEDED"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 10. Unexpected file mutations, protected `.git`/`.env` & false success
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unexpected_mutation_and_false_success_caught_by_verifier(tmp_path: Path) -> None:
    # (a) Unexpected file mutation outside allowed_paths.
    db, worker, _control, _tools, _repo = _make_harness(
        tmp_path / "unexp",
        mode="unexpected_mutation",
        allowed_paths=("calc.py",),
    )
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()
        await worker.tick()
        await worker.tick()
        _approve_pending(db, worker, task.id, NOW)
        await worker.tick()
        await worker.tick()
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status != "SUCCEEDED"
    finally:
        db.close()

    # (b) Protected .env / .git mutation flagged as escape_detected=True.
    repo = _make_repo(tmp_path / "prot")
    (repo / ".env").write_text("SAFE=1\n", encoding="utf-8")
    before_snap, before_contents = snapshot_workspace(repo, repo_revision="rev-1")
    (repo / ".env").write_text("TAMPERED=1\n", encoding="utf-8")
    guard = IsolatedWorkspaceGuard(repo)
    req = CodingTaskRequest(
        request_id=uuid4(),
        agent_id=MOCK_AGENT_ID,
        agent_version=MOCK_AGENT_VERSION,
        instruction="Inspect calc.py",
        policy=CodingExecutionPolicy(
            workspace_root=str(repo),
            workspace_id=guard.workspace_identity(),
            repo_revision="rev-1",
            permitted_actions=("inspect", "propose_patch"),
            allowed_paths=("calc.py",),
            timeout_seconds=10,
            max_output_bytes=4096,
            cost_limit_microusd=0,
        ),
    )
    adapter = MockCodingAgentAdapter(mode="claim_false_success")
    fake_res = await adapter.execute(req, repo)
    ver = await verify_coding_result(
        request=req,
        agent_result=fake_res,
        before_snapshot=before_snap,
        before_contents=before_contents,
        workspace_root=repo,
    )
    assert ver.passed is False
    assert ver.escape_detected is True
    assert ver.reason_code == "PROTECTED_MUTATION_DETECTED"

    # (c) Agent claims success without fixing the bug -> real unittest catches it!
    db2, worker2, _control2, _tools2, _repo2 = _make_harness(
        tmp_path / "false_ok",
        mode="claim_false_success",
        run_tests=True,
    )
    try:
        task2 = _submit_coding_task(worker2, NOW)
        await worker2.tick()
        await worker2.tick()
        await worker2.tick()
        _approve_pending(db2, worker2, task2.id, NOW)
        await worker2.tick()
        await worker2.tick()
        detail2, _ = worker2.tasks.detail("owner", task2.id)
        assert detail2.status != "SUCCEEDED"
    finally:
        db2.close()


# ---------------------------------------------------------------------------
# 11. Timeout, cancellation & real WindowsJob process-tree cleanup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_timeout_and_cancellation_kill_process_tree(tmp_path: Path) -> None:
    # (a) Timeout kills both parent and grandchild sleepers inside WindowsJob.
    pids: list[int] = []
    repo = _make_repo(tmp_path / "timeout")
    guard = IsolatedWorkspaceGuard(repo)
    adapter = MockCodingAgentAdapter(mode="hang_process", child_pid_sink=pids)
    req = CodingTaskRequest(
        request_id=uuid4(),
        agent_id=MOCK_AGENT_ID,
        agent_version=MOCK_AGENT_VERSION,
        instruction="Simulate hung coding agent subprocess.",
        policy=CodingExecutionPolicy(
            workspace_root=str(repo),
            workspace_id=guard.workspace_identity(),
            repo_revision="rev-1",
            permitted_actions=("inspect",),
            allowed_paths=("calc.py",),
            timeout_seconds=1,
            max_output_bytes=4096,
            cost_limit_microusd=0,
        ),
    )
    result = await adapter.execute(req, repo)
    assert result.status == "timed_out"
    assert result.telemetry.timed_out is True
    assert result.telemetry.process_tree_quiesced is True
    assert len(pids) >= 1
    await asyncio.sleep(0.1)
    for pid in pids:
        assert not _pid_alive(pid), f"Orphan process survived timeout: PID {pid}"

    # (b) Explicit cancellation kills parent and grandchild cleanly.
    pids_cancel: list[int] = []
    repo_c = _make_repo(tmp_path / "cancel")
    guard_c = IsolatedWorkspaceGuard(repo_c)
    adapter_c = MockCodingAgentAdapter(mode="hang_process", child_pid_sink=pids_cancel)
    req_c = CodingTaskRequest(
        request_id=uuid4(),
        agent_id=MOCK_AGENT_ID,
        agent_version=MOCK_AGENT_VERSION,
        instruction="Simulate cancelled coding agent subprocess.",
        policy=CodingExecutionPolicy(
            workspace_root=str(repo_c),
            workspace_id=guard_c.workspace_identity(),
            repo_revision="rev-1",
            permitted_actions=("inspect",),
            allowed_paths=("calc.py",),
            timeout_seconds=10,
            max_output_bytes=4096,
            cost_limit_microusd=0,
        ),
    )
    cancel_event = asyncio.Event()
    task = asyncio.create_task(adapter_c.execute(req_c, repo_c, cancel_event=cancel_event))
    await asyncio.sleep(0.45)
    cancel_event.set()
    res_c = await task
    assert res_c.status == "cancelled"
    assert res_c.telemetry.cancelled is True
    assert res_c.telemetry.process_tree_quiesced is True
    assert len(pids_cancel) >= 1
    await asyncio.sleep(0.1)
    for pid in pids_cancel:
        assert not _pid_alive(pid), f"Orphan process survived cancel: PID {pid}"


# ---------------------------------------------------------------------------
# 12. Durable Emergency Stop
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_emergency_stop_blocks_coding_task_dispatch(tmp_path: Path) -> None:
    db, worker, control, _tools, _repo = _make_harness(tmp_path)
    try:
        queued_task = _submit_coding_task(worker, NOW)
        stop_state, _cnt, _act, _unres = control.stop("owner", activate=True, generation=None)
        assert stop_state.stop_latched is True
        # New submission is rejected immediately while Emergency Stop is latched.
        with pytest.raises(StopActive):
            _submit_coding_task(worker, NOW)
        # Worker must NOT dispatch the previously queued task.
        await worker.tick()
        detail, _ = worker.tasks.detail("owner", queued_task.id)
        assert detail.status == "CANCELLED"
        # Emergency Stop remains latched (never auto-resets).
        assert db.read(lambda c: TaskRecords(c).controls().stop_latched) is True
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 13. Cost-limit enforcement ($27 operational ceiling / $3 reserve)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cost_limit_enforced_against_operational_ceiling(tmp_path: Path) -> None:
    # (a) Pre-dispatch denial when requested cost_limit_microusd exceeds remaining $27 ceiling.
    db, worker, _control, _tools, _repo = _make_harness(
        tmp_path / "ceil",
        cost_limit_microusd=1_000,
    )
    try:
        # Exhaust operational ceiling minus 500 micro-USD using real LedgerRecords + Task FKs.
        from ai_assistant.storage.ledger import ProviderRate, ReservationRequest

        rate_id = uuid4()
        seed_task, _ = worker.tasks.submit(
            "owner",
            TaskIntake(instruction="seed ledger task"),
            IntakeAdmission(deadline=NOW + timedelta(minutes=10)),
            NOW,
        )
        rate = ProviderRate(
            id=rate_id,
            provider="openai",
            model="synthetic-seed-model",
            endpoint="https://api.openai.com/v1",
            tariff={"input_per_1m_microusd": 1},
            source="unit-test-seed",
            effective_from=NOW - timedelta(days=1),
            effective_until=NOW + timedelta(days=30),
            verified_at=NOW - timedelta(hours=1),
        )
        db.write(lambda conn: LedgerRecords(conn).register_rate(rate))
        db.write(
            lambda conn: LedgerRecords(conn).reserve(
                ReservationRequest(
                    id=uuid4(),
                    task_id=seed_task.id,
                    profile_id=rate_id,
                    maximum=OPERATIONAL_CEILING_MICROUSD - 500,
                    at=NOW,
                    possible_months=("2026-12",),
                )
            )
        )
        # Move seed_task out of QUEUED while keeping its budget reservation active.
        _control.cancel("owner", seed_task.id)
        bal = db.read(lambda c: LedgerRecords(c).balance("2026-12"))
        assert bal.available == 500
        task = _submit_coding_task(worker, NOW)
        await worker.tick()  # plan -> READY
        await worker.tick()  # policy denies (1000 > 500 available) -> BLOCKED
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status == "BLOCKED"
    finally:
        db.close()

    # (b) Post-execution denial when agent reports cost above approved limit.
    db2, worker2, _control2, _tools2, _repo2 = _make_harness(
        tmp_path / "over_cost",
        mode="over_budget",
        cost_limit_microusd=100,
    )
    try:
        task2 = _submit_coding_task(worker2, NOW)
        await worker2.tick()
        await worker2.tick()
        await worker2.tick()
        _approve_pending(db2, worker2, task2.id, NOW)
        await worker2.tick()
        await worker2.tick()
        detail2, _ = worker2.tasks.detail("owner", task2.id)
        assert detail2.status != "SUCCEEDED"
    finally:
        db2.close()


# ---------------------------------------------------------------------------
# 14. Full end-to-end deterministic workflow via real Worker / Executor
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_end_to_end_coding_workflow_with_independent_verification(tmp_path: Path) -> None:
    db, worker, _control, tools, repo = _make_harness(tmp_path, mode="fix_bug", run_tests=True)
    try:
        task = _submit_coding_task(worker, NOW)
        await worker.tick()  # QUEUED -> READY
        await worker.tick()  # READY -> AWAITING_APPROVAL
        await worker.tick()  # create PENDING R3 approval
        detail, _ = worker.tasks.detail("owner", task.id)
        assert detail.status == "AWAITING_APPROVAL"

        _approve_pending(db, worker, task.id, NOW)
        await worker.tick()  # execute inside isolated temp repo + verify_coding_result
        await worker.tick()  # Worker._verify independent postcondition check
        detail, steps = worker.tasks.detail("owner", task.id)
        assert detail.status == "SUCCEEDED"
        assert len(steps) == 1

        open_attempts = db.read(
            lambda c: [
                str(r[0])
                for r in c.execute(
                    "SELECT id FROM execution_attempts WHERE step_id=?", (str(steps[0].id),)
                ).fetchall()
            ]
        )
        assert len(open_attempts) == 1
        attempt_id = open_attempts[0]
        from uuid import UUID

        full = tools.last_result(UUID(attempt_id))
        assert full is not None
        assert full.simulated is True
        assert full.trust == "untrusted"
        assert full.verification is not None
        assert full.verification.passed is True
        assert full.verification.verdict == "verified"
        assert full.verification.tests_executed is True
        assert full.verification.test_exit_code == 0
        assert len(full.verification.verified_changes) == 1
        change = full.verification.verified_changes[0]
        assert change.path == "calc.py"
        assert change.kind == "modify"
        assert "-    return a - b" in change.unified_diff
        assert "+    return a + b" in change.unified_diff
        assert (repo / "calc.py").read_text(encoding="utf-8") == (
            "def add(a: int, b: int) -> int:\n    return a + b\n"
        )
    finally:
        db.close()
