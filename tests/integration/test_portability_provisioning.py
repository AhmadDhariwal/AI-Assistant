"""Deterministic portability, hardware-detection, and idempotent provisioning tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from ai_assistant.config import (
    ConfigurationError,
    Settings,
    resolve_project_paths,
)
from ai_assistant.retrieval.browser_adapter import discover_chromium_browser
from ai_assistant.runtime.hardware import GpuInfo, HardwareProfile, recommend_profile
from ai_assistant.runtime.provisioning import (
    ARTIFACT_PINS,
    execute_setup_plan,
    inspect_environment,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SETUP_SCRIPT = REPO_ROOT / "scripts" / "Setup-AIAssistant.ps1"
TOKEN = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


def _hw(
    *,
    os_name: str = "Windows",
    build: int | None = 26100,
    arch: str = "amd64",
    cores: int = 8,
    ram_mib: int = 16384,
    disk_free_mib: int = 50_000,
    gpus: tuple[GpuInfo, ...] = (),
    is_admin: bool = False,
) -> HardwareProfile:
    supported_os = os_name == "Windows" and (build is not None and build >= 22000)
    supported_arch = arch.lower() in {"amd64", "x86_64"}
    has_discrete = any(
        g.acceleration in {"cuda", "vulkan", "directml"} and (g.vram_mib or 0) >= 2048 for g in gpus
    )
    return HardwareProfile(
        os_name=os_name,
        os_version="10.0.26100",
        windows_build=build,
        supported_os=supported_os,
        architecture=arch,
        supported_arch=supported_arch,
        cpu_logical_cores=cores,
        total_ram_mib=ram_mib,
        available_ram_mib=ram_mib // 2,
        disk_drive="C:\\",
        disk_free_mib=disk_free_mib,
        disk_total_mib=max(disk_free_mib, 100_000),
        is_admin=is_admin,
        gpus=gpus,
        has_discrete_gpu=has_discrete,
    )


def _make_checkout(root: Path, *, with_venv: bool = False) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text("[project]\nname='ai-assistant'\n", encoding="utf-8")
    (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    if with_venv:
        py = root / ".venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"stub")
    return root


def _make_dirs(root: Path) -> None:
    for rel in (
        "data",
        "data/backups",
        "workspace",
        "workspace/demo-project",
        "logs",
        "artifacts",
    ):
        (root / rel).mkdir(parents=True, exist_ok=True)


def test_portable_workspace_paths_accept_other_drives_and_spaces() -> None:
    spaced_ws = r"C:\My Projects\AI Assistant Checkout\workspace"
    spaced_repo = r"C:\My Projects\AI Assistant Checkout\workspace\demo-project"
    settings = Settings(
        local_api_token=TOKEN,  # type: ignore[arg-type]
        allowlisted_workspace_root=spaced_ws,
        isolated_test_repository=spaced_repo,
    )
    assert settings.allowlisted_workspace_root == spaced_ws
    assert settings.isolated_test_repository == spaced_repo

    for bad_ws, bad_repo in (
        (r"C:\Windows\workspace", r"C:\Windows\workspace\demo-project"),
        (r"C:\workspace", r"C:\workspace\demo-project"),
        (r"C:\Projects\workspace\..", r"C:\Projects\workspace\demo-project"),
        (spaced_ws, r"C:\My Projects\AI Assistant Checkout\workspace\other"),
    ):
        with pytest.raises(ConfigurationError):
            Settings(
                local_api_token=TOKEN,  # type: ignore[arg-type]
                allowlisted_workspace_root=bad_ws,
                isolated_test_repository=bad_repo,
            )


def test_resolve_project_paths_handles_spaces(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Secondary Checkout With Spaces")
    paths = resolve_project_paths(checkout, verify_filesystem=False)
    assert paths.project_root == checkout
    assert paths.workspace_root == checkout / "workspace"
    assert paths.isolated_repository == checkout / "workspace" / "demo-project"
    assert paths.database_path == checkout / "data" / "assistant.db"
    assert paths.backups_dir == checkout / "data" / "backups"
    assert paths.credentials_dir == checkout / "credentials"


def test_discover_chromium_browser_prefers_explicit_and_ignores_missing(tmp_path: Path) -> None:
    fake_chrome = tmp_path / "chrome.exe"
    fake_chrome.write_bytes(b"MZ")
    assert discover_chromium_browser(fake_chrome) == fake_chrome
    assert discover_chromium_browser(tmp_path / "missing.exe") is None or (
        discover_chromium_browser(tmp_path / "missing.exe") != tmp_path / "missing.exe"
    )


def test_hardware_recommendations_adapt_across_profiles() -> None:
    arm = recommend_profile(_hw(arch="arm64"))
    assert arm.tier == "unsupported"
    assert arm.commissioning_required is True

    win10 = recommend_profile(_hw(build=19045))
    assert win10.tier == "unsupported"

    light = recommend_profile(_hw(cores=2, ram_mib=4096))
    assert light.tier == "cloud_lightweight"
    assert "cloud_only" in light.eligible_model_classes

    mid = recommend_profile(
        _hw(
            cores=8,
            ram_mib=16384,
            gpus=(GpuInfo(name="Intel UHD 620", vendor="intel", acceleration="igpu"),),
        )
    )
    assert mid.tier == "local_eval_capable"
    assert mid.commissioning_required is True

    high_gpu = recommend_profile(
        _hw(
            cores=16,
            ram_mib=32768,
            gpus=(
                GpuInfo(
                    name="NVIDIA GeForce RTX 4070",
                    vendor="nvidia",
                    acceleration="cuda",
                    vram_mib=12288,
                ),
            ),
        )
    )
    assert high_gpu.tier == "local_standard_capable"
    assert high_gpu.commissioning_required is True


def test_fresh_checkout_plan_install_and_idempotence(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Fresh Checkout With Spaces")
    commands_seen: list[tuple[str, ...]] = []

    def fake_runner(cmd: tuple[str, ...], cwd: Path) -> int:
        commands_seen.append(cmd)
        py = cwd / ".venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"stub")
        return 0

    plan1 = inspect_environment(
        checkout,
        capabilities=("core",),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
        browser_probe=lambda: None,
    )
    assert not plan1.blocked_reasons
    assert plan1.changes_required > 0
    assert plan1.requires_admin is False

    # Denied without explicit owner approval.
    denied = execute_setup_plan(plan1, approved=False, runner=fake_runner)
    assert denied.success is False
    assert commands_seen == []

    # Approved install succeeds and cleans staging.
    res1 = execute_setup_plan(plan1, approved=True, runner=fake_runner)
    assert res1.success is True
    assert res1.staging_cleaned is True
    assert len(commands_seen) == 1
    assert commands_seen[0][:3] == ("uv", "sync", "--locked")

    # Repeated planning is strictly idempotent (zero changes required!).
    plan2 = inspect_environment(
        checkout,
        capabilities=("core",),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
        browser_probe=lambda: None,
    )
    assert plan2.changes_required == 0
    assert not plan2.blocked_reasons


def test_missing_incompatible_permission_disk_and_offline_scenarios(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Edge Cases")

    # Missing uv CLI -> manual_prerequisite and blocked venv step.
    no_uv = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: None,
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert any(s.action == "manual_prerequisite" and s.step_id == "prereq-uv" for s in no_uv.steps)

    # Incompatible Python 3.11 -> blocked.
    old_py = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 11, 9),
        writable_probe=lambda _: True,
    )
    assert any("3.11.9" in r for r in old_py.blocked_reasons)

    # Permission denied -> blocked.
    ro = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: False,
    )
    assert any("write permission" in r.lower() for r in ro.blocked_reasons)

    # Insufficient disk space -> blocked.
    low_disk = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(disk_free_mib=100),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert any("disk space" in r.lower() for r in low_disk.blocked_reasons)

    # Offline mode -> zero download estimate and --offline flag.
    offline_plan = inspect_environment(
        checkout,
        offline=True,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert offline_plan.total_download_mb == 0
    venv_step = next(s for s in offline_plan.steps if s.step_id == "venv-sync")
    assert "--offline" in venv_step.command_preview


def test_interrupted_setup_preserves_env_and_db_and_resumes(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Resume Checkout")
    env_file = checkout / ".env"
    env_file.write_text("APP_ENV=local\n", encoding="utf-8")
    (checkout / "data").mkdir(parents=True)
    db_file = checkout / "data" / "assistant.db"
    db_file.write_bytes(b"existing-sqlite-bytes")

    # Simulate failure during uv sync (e.g., offline / unavailable download source).
    plan = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    failed = execute_setup_plan(plan, approved=True, runner=lambda *_: 2)
    assert failed.success is False
    assert failed.staging_cleaned is False
    assert env_file.read_text(encoding="utf-8") == "APP_ENV=local\n"
    assert db_file.read_bytes() == b"existing-sqlite-bytes"

    # Subsequent inspect detects partial/interrupted setup state.
    resumed_plan = inspect_environment(
        checkout,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert resumed_plan.partial_install_detected is True

    # Resuming succeeds, cleans staging, and preserves .env and assistant.db untouched.
    def ok_runner(cmd: tuple[str, ...], cwd: Path) -> int:
        py = cwd / ".venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"ok")
        return 0

    done = execute_setup_plan(resumed_plan, approved=True, runner=ok_runner)
    assert done.success is True
    assert done.staging_cleaned is True
    assert env_file.read_text(encoding="utf-8") == "APP_ENV=local\n"
    assert db_file.read_bytes() == b"existing-sqlite-bytes"


def test_optional_capabilities_omitted_and_kit_sha_verified(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Optional Caps", with_venv=True)
    _make_dirs(checkout)
    core_only = inspect_environment(
        checkout,
        capabilities=("core",),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    statuses = {d.name: d.status for d in core_only.dependencies}
    assert statuses["chromium"] == "not_selected"
    assert statuses["direct-worker"] == "not_selected"
    assert statuses["voice-components"] == "not_selected"
    assert statuses["coding-agent"] == "not_selected"
    assert core_only.changes_required == 0

    # Bad kit hash fails closed.
    bad_kit = tmp_path / "bad-kit"
    target_rel = "direct-worker/DirectWorker.exe"
    bad_file = bad_kit / target_rel
    bad_file.parent.mkdir(parents=True, exist_ok=True)
    bad_file.write_bytes(b"tampered")
    assert sha256(b"tampered").hexdigest() != ARTIFACT_PINS[target_rel]
    local_plan = inspect_environment(
        checkout,
        capabilities=("core", "local"),
        approved_kit=bad_kit,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda _: "uv 0.5.0",
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    res = execute_setup_plan(local_plan, approved=True, approved_kit=bad_kit)
    assert res.success is False
    assert "SHA-256" in (res.error or "")


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell checks only")
def test_setup_script_plan_mode_and_ps_syntax_validation() -> None:
    shells = [sh for sh in ("powershell.exe", "pwsh") if shutil.which(sh)]
    assert shells
    for shell in shells:
        # AST syntax check over ALL scripts/*.ps1.
        ast = subprocess.run(
            [
                shell,
                "-NoProfile",
                "-Command",
                "$errs = 0; Get-ChildItem -Path 'scripts' -Filter '*.ps1' | ForEach-Object { "
                "$e = $null; [System.Management.Automation.Language.Parser]::ParseFile("
                "$_.FullName, [ref]$null, [ref]$e) | Out-Null; "
                'if ($e.Count -gt 0) { Write-Error "$($_.Name): $($e[0].Message)"; $errs++ } }; '
                "exit $errs",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert ast.returncode == 0, f"{shell} AST failed: {ast.stderr}"

        # Read-only Plan mode returns valid JSON without mutating repo.
        plan_cmd = [
            shell,
            "-NoProfile",
            *(["-ExecutionPolicy", "Bypass"] if "powershell" in shell.lower() else []),
            "-File",
            str(SETUP_SCRIPT),
            "-Mode",
            "Plan",
            "-Json",
        ]
        res = subprocess.run(plan_cmd, capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, res.stderr
        payload = json.loads(res.stdout)
        assert payload["requires_admin"] is False
        assert payload["project_root"] == str(REPO_ROOT)


def _make_fake_frontend(root: Path, *, with_lock: bool = True, with_dist: bool = False) -> Path:
    fe = root / "frontend"
    fe.mkdir(parents=True, exist_ok=True)
    if with_lock:
        lock = {
            "name": "ai-assistant-frontend",
            "lockfileVersion": 3,
            "packages": {
                "": {"name": "ai-assistant-frontend"},
                "node_modules/esbuild": {
                    "version": "0.28.1",
                    "resolved": "https://registry.npmjs.org/esbuild/-/esbuild-0.28.1.tgz",
                    "integrity": "sha512-FAKEINTEGRITYHASH==",
                    "hasInstallScript": True,
                },
                "node_modules/@angular/core": {
                    "version": "21.0.0",
                    "resolved": "https://registry.npmjs.org/@angular/core/-/core-21.0.0.tgz",
                    "integrity": "sha512-FAKECOREHASH==",
                },
            },
        }
        (fe / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    if with_dist:
        dist = fe / "dist" / "ai-assistant" / "browser"
        dist.mkdir(parents=True, exist_ok=True)
        (dist / "main-ABCDEF12.js").write_text("console.log('ok');", encoding="utf-8")
        (dist / "styles-12345678.css").write_text("body{}", encoding="utf-8")
        (dist / "index.html").write_text(
            '<!doctype html><html><head><link rel="stylesheet" href="styles-12345678.css">'
            '</head><body><script type="module" src="main-ABCDEF12.js"></script></body></html>',
            encoding="utf-8",
        )
    return fe


def test_frontend_provisioning_reuse_lifecycle_audit_and_approval(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Frontend Checkout With Spaces", with_venv=True)
    _make_dirs(checkout)
    fe = _make_fake_frontend(checkout, with_lock=True, with_dist=False)
    commands_seen: list[tuple[tuple[str, ...], Path]] = []

    def fake_runner(cmd: tuple[str, ...], cwd: Path) -> int:
        commands_seen.append((cmd, cwd))
        if cmd[:2] == ("npm", "ci"):
            nm = cwd / "node_modules"
            nm.mkdir(parents=True, exist_ok=True)
            (nm / ".package-lock.json").write_text("{}", encoding="utf-8")
        elif cmd[:3] == ("npm", "run", "build"):
            _make_fake_frontend(checkout, with_lock=False, with_dist=True)
        return 0

    plan = inspect_environment(
        checkout,
        capabilities=("core", "frontend"),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: {
            "uv": "uv 0.5.0",
            "node": "v24.19.0",
            "npm": "11.17.0",
        }.get(name),
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
        browser_probe=lambda: None,
    )
    assert not plan.blocked_reasons
    assert plan.requires_admin is False
    step_by_id = {s.step_id: s for s in plan.steps}
    assert step_by_id["prereq-node"].action == "skip_compatible"
    assert step_by_id["prereq-npm"].action == "skip_compatible"
    assert "esbuild" in step_by_id["frontend-lockfile-audit"].description
    assert "--ignore-scripts" in step_by_id["frontend-deps"].command_preview

    # Approval gate blocks execution until explicitly approved.
    denied = execute_setup_plan(plan, approved=False, runner=fake_runner)
    assert denied.success is False
    assert commands_seen == []

    # Approved install executes inside frontend/ directory (handles spaces!).
    res = execute_setup_plan(plan, approved=True, runner=fake_runner)
    assert res.success is True
    assert all(cwd == fe for _cmd, cwd in commands_seen)
    assert commands_seen[0][0] == ("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund")
    assert commands_seen[1][0] == ("npm", "run", "build")

    # Repeated plan reuses node_modules and dist idempotently.
    plan2 = inspect_environment(
        checkout,
        capabilities=("core", "frontend"),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: {
            "uv": "uv 0.5.0",
            "node": "v24.19.0",
            "npm": "11.17.0",
        }.get(name),
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
        browser_probe=lambda: None,
    )
    assert plan2.changes_required == 0


def test_frontend_missing_node_blocks_frontend_but_core_stays_usable(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "No Node Checkout", with_venv=True)
    _make_dirs(checkout)
    _make_fake_frontend(checkout, with_lock=True, with_dist=False)

    core_plan = inspect_environment(
        checkout,
        capabilities=("core",),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert not core_plan.blocked_reasons

    fe_plan = inspect_environment(
        checkout,
        capabilities=("core", "frontend"),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: {"uv": "uv 0.5.0", "node": "v18.19.0"}.get(name),
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert fe_plan.blocked_reasons
    step_by_id = {s.step_id: s for s in fe_plan.steps}
    assert step_by_id["prereq-node"].action == "manual_prerequisite"
    assert step_by_id["frontend-deps"].action == "blocked"


def test_frontend_offline_reuses_valid_prebuilt_dist(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Offline Built UI", with_venv=True)
    _make_dirs(checkout)
    _make_fake_frontend(checkout, with_lock=True, with_dist=True)

    plan = inspect_environment(
        checkout,
        capabilities=("core", "frontend"),
        offline=True,
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: "uv 0.5.0" if name == "uv" else None,
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert not plan.blocked_reasons
    assert plan.changes_required == 0
    step_by_id = {s.step_id: s for s in plan.steps}
    assert step_by_id["frontend-deps"].action == "skip_compatible"
    assert step_by_id["frontend-build"].action == "skip_compatible"


def test_frontend_lockfile_missing_integrity_blocks(tmp_path: Path) -> None:
    checkout = _make_checkout(tmp_path / "Bad Lockfile", with_venv=True)
    _make_dirs(checkout)
    fe = checkout / "frontend"
    fe.mkdir(parents=True, exist_ok=True)
    (fe / "package-lock.json").write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"name": "fe"},
                    "node_modules/evil": {
                        "version": "1.0.0",
                        "resolved": "https://registry.npmjs.org/evil/-/evil-1.0.0.tgz",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    plan = inspect_environment(
        checkout,
        capabilities=("core", "frontend"),
        hardware_probe=lambda _: _hw(),
        tool_probe=lambda name: {
            "uv": "uv 0.5.0",
            "node": "v24.19.0",
            "npm": "11.17.0",
        }.get(name),
        python_version=(3, 12, 10),
        writable_probe=lambda _: True,
    )
    assert any("integrity" in r.lower() for r in plan.blocked_reasons)
