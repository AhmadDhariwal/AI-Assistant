"""Idempotent, permission-gated, hardware-aware provisioning planner and executor.

Reuses pinned artifact hashes from scripts/provision_runtime.py and never silently downloads,
installs, elevates privileges, modifies .env, or overwrites existing user databases.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.coding.contracts import CodingAgentDiscovery
from ai_assistant.coding.discovery import (
    CODEX_PINNED_EXE_SHA256,
    CODEX_PINNED_REL_PATH,
    CODEX_PINNED_RELEASE,
    PS7_MSI_SHA256,
    PS7_MSI_VERSION,
    build_coding_agent_install_plan,
    discover_coding_agents,
)
from ai_assistant.config import ProjectPaths, resolve_project_paths
from ai_assistant.retrieval.browser_adapter import discover_chromium_browser
from ai_assistant.runtime.hardware import (
    HardwareProfile,
    HardwareRecommendation,
    detect_hardware,
    recommend_profile,
)

CapabilityName = Literal["core", "cloud", "local", "voice", "browser", "coding-agent", "frontend"]
ALL_CAPABILITIES: tuple[CapabilityName, ...] = (
    "core",
    "cloud",
    "local",
    "voice",
    "browser",
    "coding-agent",
    "frontend",
)
MIN_PYTHON = (3, 12)
SAFETY_DISK_MARGIN_MB = 256
_STAGING_DIR_NAME = ".setup-staging"
_STATE_FILE_NAME = "state.json"

# Mirror of canonical approved binary/model SHA-256 pins from scripts/provision_runtime.py.
ARTIFACT_PINS: dict[str, str] = {
    "direct-worker/DirectWorker.exe": (
        "c01d39ac9ef8e265b9f0a74bd5084c10f6607adf68598ae26423aff9dad8d5c0"
    ),
    "sapi-host-native/SapiHostNative.exe": (
        "0d5ec0676f7767c112dfeea7756af7ba664c3dec7be6b6c43b7aa71c5469a190"
    ),
    "whisper-cpp-v1.8.4-lpac/whisper-cli.exe": (
        "c559b7fd19b4f30e29e83dfeee1dfa885ad93f2f05b662160fffae615fd7b4ad"
    ),
    "whisper-cpp-v1.8.4/ggml-base.en.bin": (
        "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"
    ),
    "whisper-cpp-v1.8.4/ggml-tiny.en.bin": (
        "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f"
    ),
    CODEX_PINNED_REL_PATH: CODEX_PINNED_EXE_SHA256,
}


class DependencyItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    category: CapabilityName
    required: bool
    status: Literal["compatible", "missing", "incompatible", "manual_required", "not_selected"]
    detected_version: str | None = None
    required_spec: str
    path: str | None = None
    detail: str = ""


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: str
    capability: CapabilityName
    action: Literal[
        "skip_compatible",
        "install",
        "create_dir",
        "restore_kit",
        "manual_prerequisite",
        "blocked",
    ]
    description: str
    destination: str
    estimated_download_mb: int = Field(ge=0)
    estimated_disk_mb: int = Field(ge=0)
    requires_admin: bool = False
    command_preview: tuple[str, ...] = ()


class SetupPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_root: str
    paths: dict[str, str]
    hardware: HardwareProfile
    recommendation: HardwareRecommendation
    selected_capabilities: tuple[CapabilityName, ...]
    dependencies: tuple[DependencyItem, ...]
    steps: tuple[PlanStep, ...]
    total_download_mb: int = Field(ge=0)
    total_disk_mb: int = Field(ge=0)
    requires_admin: bool
    blocked_reasons: tuple[str, ...] = ()
    partial_install_detected: bool = False
    changes_required: int = Field(ge=0)
    launch_commands: dict[str, str] = Field(default_factory=dict)


class StepOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: str
    status: Literal["skipped", "succeeded", "failed", "manual_required"]
    detail: str = ""


class SetupExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    success: bool
    outcomes: tuple[StepOutcome, ...]
    preserved_existing_files: tuple[str, ...]
    staging_cleaned: bool
    error: str | None = None


def _parse_version_tuple(text: str | None) -> tuple[int, ...] | None:
    if not text:
        return None
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def _default_version_probe(cmd: str) -> str | None:
    exe = shutil.which(cmd)
    if not exe:
        return None
    try:
        res = subprocess.run(
            [exe, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (res.stdout or res.stderr).strip().splitlines()
        return out[0][:120] if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def _dir_writable(path: Path) -> bool:
    if not path.is_dir():
        return False
    probe_file: Path | None = None
    try:
        fd, name = tempfile.mkstemp(prefix=".setup-write-check-", dir=path)
        os.close(fd)
        probe_file = Path(name)
        return True
    except OSError:
        return False
    finally:
        if probe_file is not None:
            try:
                probe_file.unlink(missing_ok=True)
            except OSError:
                pass


_FRONTEND_DIST_REL = ("dist", "ai-assistant", "browser")
_FRONTEND_ASSET_REF_RE = re.compile(
    r"""(?:src|href)=["']/?([A-Za-z0-9._-]+\.(?:js|css|svg))["']""",
    re.IGNORECASE,
)


def _parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", raw)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _is_compatible_node(version: tuple[int, int, int] | None) -> bool:
    if version is None:
        return False
    major, minor, _patch = version
    if major == 20:
        return minor >= 19
    if major == 22:
        return minor >= 12
    return major >= 24


def _is_compatible_npm(version: tuple[int, int, int] | None) -> bool:
    return version is not None and version[0] >= 10


def _probe_node_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found is None and os.name == "nt":
        program_files = os.environ.get("ProgramFiles")
        if program_files:
            candidate = Path(program_files) / "nodejs" / f"{name}.exe"
            if not candidate.is_file():
                candidate = Path(program_files) / "nodejs" / f"{name}.cmd"
            if candidate.is_file():
                found = str(candidate)
    if found is None:
        return None
    try:
        res = subprocess.run(
            [found, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (res.stdout or res.stderr).strip().splitlines()
        return out[0][:120] if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def _audit_frontend_lockfile(lockfile: Path) -> tuple[bool, str, tuple[str, ...]]:
    """Verify package-lock.json integrity hashes and list packages with install scripts."""
    if not lockfile.is_file():
        return False, "frontend/package-lock.json is missing.", ()
    try:
        data = json.loads(lockfile.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "frontend/package-lock.json could not be parsed.", ()
    lock_ver = data.get("lockfileVersion")
    if not isinstance(lock_ver, int) or lock_ver < 3:
        return False, f"Unsupported package-lock.json version: {lock_ver!r} (need >= 3).", ()
    packages = data.get("packages")
    if not isinstance(packages, dict) or len(packages) < 2:
        return False, "frontend/package-lock.json contains no resolved packages.", ()
    missing_integrity = 0
    install_scripts: list[str] = []
    for pkg_key, entry in packages.items():
        if pkg_key == "" or not isinstance(entry, dict):
            continue
        if entry.get("link") is True:
            continue
        resolved = entry.get("resolved")
        integrity = entry.get("integrity")
        if isinstance(resolved, str) and resolved.startswith("https://"):
            if not (isinstance(integrity, str) and integrity.startswith("sha512-")):
                missing_integrity += 1
        if entry.get("hasInstallScript") is True:
            install_scripts.append(pkg_key.removeprefix("node_modules/"))
    if missing_integrity > 0:
        return (
            False,
            f"{missing_integrity} package(s) in package-lock.json lack sha512 integrity hashes.",
            tuple(sorted(install_scripts)),
        )
    summary = (
        f"lockfileVersion={lock_ver}, integrity hashes verified; "
        f"{len(install_scripts)} package(s) declare install scripts "
        "(bypassed via --ignore-scripts)."
    )
    return True, summary, tuple(sorted(install_scripts))


def _is_angular_build_valid(frontend_dir: Path) -> bool:
    dist_dir = frontend_dir.joinpath(*_FRONTEND_DIST_REL)
    index_path = dist_dir / "index.html"
    if not dist_dir.is_dir() or not index_path.is_file():
        return False
    try:
        html_text = index_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    refs = _FRONTEND_ASSET_REF_RE.findall(html_text)
    if not refs:
        return False
    resolved_dist = dist_dir.resolve()
    for ref in refs:
        candidate = resolved_dist / ref
        if not candidate.is_file() or not candidate.resolve().is_relative_to(resolved_dist):
            return False
    return True


def _frontend_node_modules_synced(frontend_dir: Path) -> bool:
    lockfile = frontend_dir / "package-lock.json"
    installed_lock = frontend_dir / "node_modules" / ".package-lock.json"
    if not lockfile.is_file() or not installed_lock.is_file():
        return False
    try:
        return installed_lock.stat().st_mtime >= lockfile.stat().st_mtime
    except OSError:
        return False


def _frontend_build_fresh(frontend_dir: Path) -> bool:
    if not _is_angular_build_valid(frontend_dir):
        return False
    index_mtime = frontend_dir.joinpath(*_FRONTEND_DIST_REL, "index.html").stat().st_mtime
    for candidate in (
        frontend_dir / "package-lock.json",
        frontend_dir / "angular.json",
        frontend_dir / "tsconfig.json",
    ):
        if candidate.is_file() and candidate.stat().st_mtime > index_mtime:
            return False
    src_dir = frontend_dir / "src"
    if src_dir.is_dir():
        for src_file in src_dir.rglob("*"):
            if src_file.is_file() and src_file.stat().st_mtime > index_mtime:
                return False
    return True


def _resolve_npm_executable() -> str:
    found = shutil.which("npm.cmd") or shutil.which("npm")
    if found:
        return found
    if os.name == "nt":
        program_files = os.environ.get("ProgramFiles")
        if program_files:
            candidate = Path(program_files) / "nodejs" / "npm.cmd"
            if candidate.is_file():
                return str(candidate)
    return "npm"


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _protect_credentials_dir(path: Path) -> None:
    if os.name != "nt":
        return
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    whoami = Path(system_root) / "System32" / "whoami.exe"
    icacls = Path(system_root) / "System32" / "icacls.exe"
    if not whoami.is_file() or not icacls.is_file():
        return
    who = subprocess.run(
        [str(whoami), "/user", "/fo", "csv", "/nh"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    import csv

    sid = next(csv.reader(line for line in who.stdout.splitlines() if line.strip()))[1]
    res = subprocess.run(
        [str(icacls), str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0:
        raise PermissionError("Failed to apply owner-only ACLs to credentials directory.")


def _normalize_capabilities(
    capabilities: tuple[str, ...] | list[str],
) -> tuple[CapabilityName, ...]:
    selected: list[CapabilityName] = ["core"]
    for item in capabilities:
        norm = item.strip().lower()
        if norm not in ALL_CAPABILITIES:
            raise ValueError(f"Unsupported capability: {item!r}")
        if norm not in selected:
            selected.append(norm)  # type: ignore[arg-type]
    return tuple(selected)


def inspect_environment(
    project_root: Path,
    *,
    capabilities: tuple[str, ...] | list[str] = ("core",),
    offline: bool = False,
    approved_kit: Path | None = None,
    hardware_probe: Callable[[Path], HardwareProfile] | None = None,
    tool_probe: Callable[[str], str | None] | None = None,
    python_version: tuple[int, ...] | None = None,
    package_version_probe: Callable[[str], str | None] | None = None,
    writable_probe: Callable[[Path], bool] | None = None,
    browser_probe: Callable[[], Path | None] | None = None,
    coding_agent_probe: Callable[[], Sequence[CodingAgentDiscovery]] | None = None,
) -> SetupPlan:
    """Inspect checkout, hardware, and dependencies and return an idempotent read-only plan."""
    selected = _normalize_capabilities(capabilities)
    paths: ProjectPaths = resolve_project_paths(project_root, verify_filesystem=False)
    hw = detect_hardware(paths.project_root, probe=hardware_probe)
    rec = recommend_profile(hw)
    probe_tool = tool_probe or _default_version_probe
    py_ver = python_version or tuple(sys.version_info[:3])
    writable = (writable_probe or _dir_writable)(paths.project_root)
    chrome_path = (browser_probe or discover_chromium_browser)()

    def _pkg_ver(name: str) -> str | None:
        if package_version_probe is not None:
            return package_version_probe(name)
        try:
            return pkg_version(name)
        except PackageNotFoundError:
            return None

    deps: list[DependencyItem] = []
    steps: list[PlanStep] = []
    blocked: list[str] = []

    if not hw.supported_os or not hw.supported_arch:
        blocked.append(
            f"Unsupported host platform: {hw.os_name} build={hw.windows_build} "
            f"arch={hw.architecture} (Windows 11 x64 required)."
        )
    if not paths.project_root.is_dir():
        blocked.append(f"Project root directory does not exist: {paths.project_root}")
    elif not writable:
        blocked.append(f"Insufficient write permission in project root: {paths.project_root}")

    staging_state = paths.temp_dir / _STATE_FILE_NAME
    partial_detected = staging_state.is_file()

    # Core manifests
    has_pyproject = (paths.project_root / "pyproject.toml").is_file()
    has_lock = (paths.project_root / "uv.lock").is_file()
    deps.append(
        DependencyItem(
            name="manifests",
            category="core",
            required=True,
            status="compatible" if (has_pyproject and has_lock) else "missing",
            required_spec="pyproject.toml + uv.lock",
            path=str(paths.project_root),
            detail=""
            if (has_pyproject and has_lock)
            else "Missing repository dependency manifest.",
        )
    )
    if not (has_pyproject and has_lock):
        blocked.append("Repository manifests (pyproject.toml and/or uv.lock) are missing.")

    # Python 3.12+
    py_str = ".".join(str(p) for p in py_ver)
    py_ok = tuple(py_ver[:2]) >= MIN_PYTHON
    deps.append(
        DependencyItem(
            name="python",
            category="core",
            required=True,
            status="compatible" if py_ok else "incompatible",
            detected_version=py_str,
            required_spec=">=3.12",
            path=sys.executable,
            detail="" if py_ok else f"Detected Python {py_str}; Python 3.12+ is required.",
        )
    )
    if not py_ok:
        blocked.append(f"Incompatible Python version {py_str}; Python 3.12+ is required.")

    # uv
    uv_ver_raw = probe_tool("uv")
    uv_ok = bool(uv_ver_raw)
    deps.append(
        DependencyItem(
            name="uv",
            category="core",
            required=True,
            status="compatible" if uv_ok else "manual_required",
            detected_version=uv_ver_raw,
            required_spec="official uv CLI",
            detail="" if uv_ok else "Install official uv CLI before syncing locked dependencies.",
        )
    )
    if not uv_ok:
        steps.append(
            PlanStep(
                step_id="prereq-uv",
                capability="core",
                action="manual_prerequisite",
                description="Install the official uv CLI (no unverified auto-installer is run).",
                destination="user PATH",
                estimated_download_mb=0,
                estimated_disk_mb=0,
            )
        )

    # Git (optional informational)
    git_ver_raw = probe_tool("git")
    deps.append(
        DependencyItem(
            name="git",
            category="core",
            required=False,
            status="compatible" if git_ver_raw else "manual_required",
            detected_version=git_ver_raw,
            required_spec="recommended for checkout updates",
            detail="" if git_ver_raw else "Git CLI not found (optional for existing checkout).",
        )
    )

    # Virtual environment & locked dependencies
    venv_python = paths.project_root / ".venv" / "Scripts" / "python.exe"
    venv_ok = venv_python.is_file()
    if venv_ok:
        deps.append(
            DependencyItem(
                name="python-venv",
                category="core",
                required=True,
                status="compatible",
                detected_version=py_str,
                required_spec="uv.lock synchronized .venv",
                path=str(venv_python),
            )
        )
        steps.append(
            PlanStep(
                step_id="venv-sync",
                capability="core",
                action="skip_compatible",
                description="Existing .venv detected; skip redundant reinstall.",
                destination=str(paths.project_root / ".venv"),
                estimated_download_mb=0,
                estimated_disk_mb=0,
            )
        )
    else:
        deps.append(
            DependencyItem(
                name="python-venv",
                category="core",
                required=True,
                status="missing",
                required_spec="uv.lock synchronized .venv",
                path=str(paths.project_root / ".venv"),
                detail="Will synchronize locked dependencies with uv sync --locked.",
            )
        )
        sync_cmd = ["uv", "sync", "--locked", *(["--offline"] if offline else [])]
        if "voice" in selected:
            sync_cmd.extend(["--extra", "desktop-uia", "--extra", "voice-win"])
        steps.append(
            PlanStep(
                step_id="venv-sync",
                capability="core",
                action="install" if uv_ok else "blocked",
                description="Create .venv and synchronize pinned packages from uv.lock.",
                destination=str(paths.project_root / ".venv"),
                estimated_download_mb=0 if offline else 120,
                estimated_disk_mb=280,
                command_preview=tuple(sync_cmd),
            )
        )

    # Safe project directories (never overwrite existing DB or .env)
    safe_dirs = (
        ("dir-data", paths.data_dir, "Initialize SQLite data directory."),
        ("dir-backups", paths.backups_dir, "Initialize SQLite backup directory."),
        ("dir-workspace", paths.workspace_root, "Initialize allowlisted workspace directory."),
        (
            "dir-demo-repo",
            paths.isolated_repository,
            "Initialize synthetic demo repository folder.",
        ),
        ("dir-logs", paths.logs_dir, "Initialize structured logs directory."),
        ("dir-artifacts", paths.artifacts_dir, "Initialize artifacts directory."),
    )
    for step_id, directory, desc in safe_dirs:
        if directory.is_dir():
            steps.append(
                PlanStep(
                    step_id=step_id,
                    capability="core",
                    action="skip_compatible",
                    description=f"Directory already exists: {directory.name}",
                    destination=str(directory),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
        else:
            steps.append(
                PlanStep(
                    step_id=step_id,
                    capability="core",
                    action="create_dir",
                    description=desc,
                    destination=str(directory),
                    estimated_download_mb=0,
                    estimated_disk_mb=1,
                )
            )

    # Cloud capability
    env_file = paths.project_root / ".env"
    if "cloud" in selected:
        creds_ready = paths.credentials_dir.is_dir() or env_file.is_file()
        deps.append(
            DependencyItem(
                name="cloud-config",
                category="cloud",
                required=False,
                status="compatible" if env_file.is_file() else "manual_required",
                required_spec="owner-protected .env with provider API keys entered privately",
                path=str(env_file),
                detail=(
                    "Existing .env preserved untouched (contents never inspected)."
                    if env_file.is_file()
                    else "Copy .env.example to protected .env and enter API keys privately."
                ),
            )
        )
        if not creds_ready:
            steps.append(
                PlanStep(
                    step_id="dir-credentials",
                    capability="cloud",
                    action="create_dir",
                    description="Create owner-ACL credentials directory (no keys written).",
                    destination=str(paths.credentials_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=1,
                )
            )
        if not env_file.is_file():
            steps.append(
                PlanStep(
                    step_id="manual-cloud-keys",
                    capability="cloud",
                    action="manual_prerequisite",
                    description="Enter API keys privately in protected .env (zero-cost default).",
                    destination=str(env_file),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
    else:
        deps.append(
            DependencyItem(
                name="cloud-config",
                category="cloud",
                required=False,
                status="not_selected",
                required_spec="optional",
            )
        )

    # Browser capability
    if "browser" in selected:
        deps.append(
            DependencyItem(
                name="chromium",
                category="browser",
                required=False,
                status="compatible" if chrome_path is not None else "manual_required",
                required_spec="Chrome or Edge (read-only fixture mode only)",
                path=str(chrome_path) if chrome_path else None,
                detail=(
                    "Chromium detected; public browsing remains disabled pending OS isolation."
                    if chrome_path
                    else "Install official Google Chrome or Microsoft Edge."
                ),
            )
        )
        if chrome_path is None:
            steps.append(
                PlanStep(
                    step_id="prereq-chromium",
                    capability="browser",
                    action="manual_prerequisite",
                    description="Install official Google Chrome or Microsoft Edge.",
                    destination="Program Files",
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
    else:
        deps.append(
            DependencyItem(
                name="chromium",
                category="browser",
                required=False,
                status="not_selected",
                required_spec="optional",
            )
        )

    # Local AI capability
    if "local" in selected:
        direct_rel = "direct-worker/DirectWorker.exe"
        direct_target = paths.vendor_dir / direct_rel
        direct_ok = direct_target.is_file()
        deps.append(
            DependencyItem(
                name="direct-worker",
                category="local",
                required=False,
                status="compatible" if direct_ok else "missing",
                required_spec=f"SHA-256 {ARTIFACT_PINS[direct_rel][:12]}...",
                path=str(direct_target),
                detail=(
                    "Present locally (production commissioning still required)."
                    if direct_ok
                    else "Restore from --approved-kit or build via scripts/build_direct_worker.py."
                ),
            )
        )
        if not direct_ok:
            if approved_kit is not None and (approved_kit / direct_rel).is_file():
                steps.append(
                    PlanStep(
                        step_id="restore-direct-worker",
                        capability="local",
                        action="restore_kit",
                        description=(
                            "Verify SHA-256 and restore DirectWorker.exe from approved kit."
                        ),
                        destination=str(direct_target),
                        estimated_download_mb=0,
                        estimated_disk_mb=32,
                    )
                )
            else:
                steps.append(
                    PlanStep(
                        step_id="manual-direct-worker",
                        capability="local",
                        action="manual_prerequisite",
                        description=(
                            "Provide --approved-kit or build DirectWorker.exe "
                            "(production Direct requires personal-host commissioning)."
                        ),
                        destination=str(direct_target),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
        ollama_ver = probe_tool("ollama")
        deps.append(
            DependencyItem(
                name="ollama",
                category="local",
                required=False,
                status="compatible" if ollama_ver else "manual_required",
                detected_version=ollama_ver,
                required_spec="optional local model store (isolation uncommissioned)",
                detail="" if ollama_ver else "Optional Ollama CLI not installed.",
            )
        )
    else:
        deps.append(
            DependencyItem(
                name="direct-worker",
                category="local",
                required=False,
                status="not_selected",
                required_spec="optional",
            )
        )

    # Voice capability
    if "voice" in selected:
        comtypes_ver = _pkg_ver("comtypes")
        comtypes_ok = comtypes_ver == "1.5.0"
        deps.append(
            DependencyItem(
                name="comtypes",
                category="voice",
                required=False,
                status=(
                    "compatible" if comtypes_ok else ("incompatible" if comtypes_ver else "missing")
                ),
                detected_version=comtypes_ver,
                required_spec="==1.5.0 (voice-win extra)",
            )
        )
        whisper_rel = "whisper-cpp-v1.8.4-lpac/whisper-cli.exe"
        whisper_target = paths.vendor_dir / whisper_rel
        sapi_rel = "sapi-host-native/SapiHostNative.exe"
        sapi_target = paths.vendor_dir / sapi_rel
        for name, rel, target in (
            ("whisper-lpac", whisper_rel, whisper_target),
            ("sapi-host-native", sapi_rel, sapi_target),
        ):
            present = target.is_file()
            deps.append(
                DependencyItem(
                    name=name,
                    category="voice",
                    required=False,
                    status="compatible" if present else "manual_required",
                    required_spec=f"SHA-256 {ARTIFACT_PINS[rel][:12]}...",
                    path=str(target),
                    detail=(
                        "Present (VOICE-02 enrollment still required)."
                        if present
                        else "Restore from --approved-kit or run dedicated native build script."
                    ),
                )
            )
            if not present and approved_kit is not None and (approved_kit / rel).is_file():
                steps.append(
                    PlanStep(
                        step_id=f"restore-{name}",
                        capability="voice",
                        action="restore_kit",
                        description=f"Verify SHA-256 and restore {target.name} from approved kit.",
                        destination=str(target),
                        estimated_download_mb=0,
                        estimated_disk_mb=16,
                    )
                )
        if not comtypes_ok and venv_ok:
            extra_cmd = (
                "uv",
                "sync",
                "--locked",
                *(["--offline"] if offline else []),
                "--extra",
                "desktop-uia",
                "--extra",
                "voice-win",
            )
            steps.append(
                PlanStep(
                    step_id="install-voice-extras",
                    capability="voice",
                    action="install" if uv_ok else "blocked",
                    description="Install pinned voice-win and desktop-uia extras from uv.lock.",
                    destination=str(paths.project_root / ".venv"),
                    estimated_download_mb=0 if offline else 15,
                    estimated_disk_mb=25,
                    command_preview=extra_cmd,
                )
            )
    else:
        deps.append(
            DependencyItem(
                name="voice-components",
                category="voice",
                required=False,
                status="not_selected",
                required_spec="optional (ALLOW_LOCAL_VOICE=false by default)",
            )
        )

    # Optional specialist coding-agent discovery & approval-gated install plan
    # (real execution remains blocked until AGENT-ISO-01/02 pass in P3-04B).
    if "coding-agent" in selected:
        discoveries = (
            tuple(coding_agent_probe())
            if coding_agent_probe is not None
            else discover_coding_agents(project_root=paths.project_root)
        )
        entries = build_coding_agent_install_plan(
            discoveries,
            target_agent="codex",
            project_root=paths.project_root,
        )
        disc_by_id = {d.agent_id: d for d in discoveries}
        codex_target = paths.vendor_dir / CODEX_PINNED_REL_PATH
        codex_kit_present = (
            approved_kit is not None and (approved_kit / CODEX_PINNED_REL_PATH).is_file()
        )
        for entry in entries:
            disc = disc_by_id.get(entry.agent_id)
            dep_status: Literal[
                "compatible", "missing", "incompatible", "manual_required", "not_selected"
            ]
            if entry.status == "compatible":
                dep_status = "compatible"
            elif entry.status == "incompatible":
                dep_status = "incompatible"
            else:
                dep_status = "manual_required"
            deps.append(
                DependencyItem(
                    name=f"coding-agent-{entry.agent_id}",
                    category="coding-agent",
                    required=False,
                    status=dep_status,
                    detected_version=disc.version if disc else None,
                    required_spec="optional specialist coding agent (blocked until P3-04B)",
                    path=disc.executable_path if disc else None,
                    detail=entry.description,
                )
            )
            step_action: Literal[
                "skip_compatible",
                "install",
                "create_dir",
                "restore_kit",
                "manual_prerequisite",
                "blocked",
            ]
            if entry.action == "skip_compatible":
                step_action = "skip_compatible"
            elif entry.action == "blocked":
                step_action = "blocked"
            elif entry.agent_id == "codex" and codex_kit_present:
                step_action = "restore_kit"
            else:
                step_action = "manual_prerequisite"
            steps.append(
                PlanStep(
                    step_id=(
                        "restore-codex-cli" if step_action == "restore_kit" else entry.step_id
                    ),
                    capability="coding-agent",
                    action=step_action,
                    description=(
                        f"Verify SHA-256 and restore pinned OpenAI Codex CLI "
                        f"({CODEX_PINNED_RELEASE}) from approved kit."
                        if step_action == "restore_kit"
                        else entry.description
                    ),
                    destination=(
                        str(codex_target) if step_action == "restore_kit" else entry.destination
                    ),
                    estimated_download_mb=0
                    if step_action == "restore_kit"
                    else entry.estimated_download_mb,
                    estimated_disk_mb=entry.estimated_disk_mb,
                    requires_admin=entry.requires_admin,
                )
            )
        msi_pwsh = (
            Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
            / "PowerShell"
            / "7"
            / "pwsh.exe"
        )
        msi_pwsh_ok = msi_pwsh.is_file()
        deps.append(
            DependencyItem(
                name="powershell-7-msi",
                category="coding-agent",
                required=False,
                status="compatible" if msi_pwsh_ok else "manual_required",
                detected_version=str(msi_pwsh) if msi_pwsh_ok else None,
                required_spec=(
                    f"MSI PowerShell 7 (pinned v{PS7_MSI_VERSION}, "
                    f"SHA-256 {PS7_MSI_SHA256[:12]}...) for Codex elevated sandbox"
                ),
                path=str(msi_pwsh) if msi_pwsh_ok else None,
                detail=(
                    "System MSI PowerShell 7 detected."
                    if msi_pwsh_ok
                    else (
                        "Not installed at Program Files\\PowerShell\\7\\pwsh.exe. "
                        "Microsoft Store WindowsApps\\pwsh.exe is incompatible with "
                        "Codex elevated Windows sandbox; admin install requires owner approval."
                    )
                ),
            )
        )
    else:
        deps.append(
            DependencyItem(
                name="coding-agent",
                category="coding-agent",
                required=False,
                status="not_selected",
                required_spec="optional coding agent (real execution blocked until P3-04B)",
            )
        )

    # Optional Angular frontend capability (legacy UI remains usable without Node.js)
    if "frontend" in selected:
        frontend_dir = paths.project_root / "frontend"
        lockfile = frontend_dir / "package-lock.json"
        dist_dir = frontend_dir.joinpath(*_FRONTEND_DIST_REL)
        build_valid = _is_angular_build_valid(frontend_dir)
        node_raw = probe_tool("node") if tool_probe is not None else _probe_node_tool("node")
        npm_raw = probe_tool("npm") if tool_probe is not None else _probe_node_tool("npm")
        node_ver = _parse_semver(node_raw)
        npm_ver = _parse_semver(npm_raw)
        node_ok = _is_compatible_node(node_ver)
        npm_ok = _is_compatible_npm(npm_ver)

        deps.append(
            DependencyItem(
                name="node",
                category="frontend",
                required=not (offline and build_valid),
                status="compatible" if node_ok else ("incompatible" if node_raw else "missing"),
                detected_version=node_raw,
                required_spec=">=20.19 <21 || >=22.12 <23 || >=24.0",
                detail=(
                    "Reused existing compatible Node.js installation."
                    if node_ok
                    else "Optional for legacy UI; required to build Angular frontend."
                ),
            )
        )
        deps.append(
            DependencyItem(
                name="npm",
                category="frontend",
                required=not (offline and build_valid),
                status="compatible" if npm_ok else ("incompatible" if npm_raw else "missing"),
                detected_version=npm_raw,
                required_spec=">=10.0.0",
                detail=(
                    "Reused existing compatible npm installation (no global Angular CLI needed)."
                    if npm_ok
                    else "Optional for legacy UI; required to install frontend deps."
                ),
            )
        )

        if not node_ok and not (offline and build_valid):
            steps.append(
                PlanStep(
                    step_id="prereq-node",
                    capability="frontend",
                    action="manual_prerequisite",
                    description=(
                        "Install compatible Node.js LTS (>=20.19, >=22.12, or >=24.0) to build "
                        "Angular frontend; legacy UI remains runnable without Node.js."
                    ),
                    destination=str(frontend_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
        elif node_ok:
            steps.append(
                PlanStep(
                    step_id="prereq-node",
                    capability="frontend",
                    action="skip_compatible",
                    description=f"Compatible Node.js detected ({node_raw}).",
                    destination=str(frontend_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )

        if not npm_ok and not (offline and build_valid):
            steps.append(
                PlanStep(
                    step_id="prereq-npm",
                    capability="frontend",
                    action="manual_prerequisite",
                    description=(
                        "Ensure npm >=10.0.0 is available alongside Node.js "
                        "(no global @angular/cli required)."
                    ),
                    destination=str(frontend_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
        elif npm_ok:
            steps.append(
                PlanStep(
                    step_id="prereq-npm",
                    capability="frontend",
                    action="skip_compatible",
                    description=f"Compatible npm detected ({npm_raw}).",
                    destination=str(frontend_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )

        lock_ok, lock_detail, install_scripts = _audit_frontend_lockfile(lockfile)
        deps.append(
            DependencyItem(
                name="frontend-lockfile",
                category="frontend",
                required=True,
                status="compatible" if lock_ok else "missing",
                required_spec="package-lock.json lockfileVersion >= 3 with sha512 integrity",
                path=str(lockfile),
                detail=lock_detail,
            )
        )
        if not lock_ok:
            if not (offline and build_valid):
                blocked.append(f"Frontend lockfile check failed: {lock_detail}")
            steps.append(
                PlanStep(
                    step_id="frontend-lockfile-audit",
                    capability="frontend",
                    action="skip_compatible" if (offline and build_valid) else "blocked",
                    description=lock_detail,
                    destination=str(lockfile),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
        else:
            scripts_note = (
                f" Bypassed lifecycle scripts: {', '.join(install_scripts)}."
                if install_scripts
                else ""
            )
            steps.append(
                PlanStep(
                    step_id="frontend-lockfile-audit",
                    capability="frontend",
                    action="skip_compatible",
                    description=lock_detail + scripts_note,
                    destination=str(lockfile),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )

        deps_synced = _frontend_node_modules_synced(frontend_dir)
        if offline and build_valid:
            steps.append(
                PlanStep(
                    step_id="frontend-deps",
                    capability="frontend",
                    action="skip_compatible",
                    description="Offline mode: reusing prebuilt validated Angular assets.",
                    destination=str(frontend_dir / "node_modules"),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
            steps.append(
                PlanStep(
                    step_id="frontend-build",
                    capability="frontend",
                    action="skip_compatible",
                    description="Offline mode: validated Angular production build is ready.",
                    destination=str(dist_dir),
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                )
            )
        else:
            toolchain_ready = node_ok and npm_ok and lock_ok
            if deps_synced:
                steps.append(
                    PlanStep(
                        step_id="frontend-deps",
                        capability="frontend",
                        action="skip_compatible",
                        description="Reusing valid project-local frontend/node_modules.",
                        destination=str(frontend_dir / "node_modules"),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
            elif offline:
                blocked.append(
                    "Offline frontend setup requires prebuilt Angular assets or synced "
                    "frontend/node_modules."
                )
                steps.append(
                    PlanStep(
                        step_id="frontend-deps",
                        capability="frontend",
                        action="blocked",
                        description=(
                            "Cannot run npm ci in offline mode without synced node_modules."
                        ),
                        destination=str(frontend_dir / "node_modules"),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
            elif not toolchain_ready:
                blocked.append(
                    "Frontend dependency install requires compatible Node.js, npm, and valid "
                    "package-lock.json."
                )
                steps.append(
                    PlanStep(
                        step_id="frontend-deps",
                        capability="frontend",
                        action="blocked",
                        description="Blocked until Node.js, npm, and lockfile checks pass.",
                        destination=str(frontend_dir / "node_modules"),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
            else:
                steps.append(
                    PlanStep(
                        step_id="frontend-deps",
                        capability="frontend",
                        action="install",
                        description=(
                            "Install locked frontend dependencies with lifecycle scripts disabled "
                            "(npm ci --ignore-scripts --no-audit --no-fund)."
                        ),
                        destination=str(frontend_dir / "node_modules"),
                        estimated_download_mb=120,
                        estimated_disk_mb=320,
                        command_preview=(
                            "npm",
                            "ci",
                            "--ignore-scripts",
                            "--no-audit",
                            "--no-fund",
                        ),
                    )
                )

            build_fresh = _frontend_build_fresh(frontend_dir)
            if build_fresh:
                steps.append(
                    PlanStep(
                        step_id="frontend-build",
                        capability="frontend",
                        action="skip_compatible",
                        description="Validated Angular production build is up to date.",
                        destination=str(dist_dir),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
            elif not (node_ok and npm_ok):
                steps.append(
                    PlanStep(
                        step_id="frontend-build",
                        capability="frontend",
                        action="blocked",
                        description="Blocked until compatible Node.js and npm are available.",
                        destination=str(dist_dir),
                        estimated_download_mb=0,
                        estimated_disk_mb=0,
                    )
                )
            else:
                steps.append(
                    PlanStep(
                        step_id="frontend-build",
                        capability="frontend",
                        action="install",
                        description=(
                            "Build Angular production bundle into dist/ai-assistant/browser."
                        ),
                        destination=str(dist_dir),
                        estimated_download_mb=0,
                        estimated_disk_mb=2,
                        command_preview=("npm", "run", "build"),
                    )
                )
    else:
        deps.append(
            DependencyItem(
                name="frontend-angular",
                category="frontend",
                required=False,
                status="not_selected",
                required_spec="optional Angular 21 UI (legacy UI runs without Node.js)",
            )
        )

    total_download = sum(s.estimated_download_mb for s in steps)
    total_disk = sum(s.estimated_disk_mb for s in steps)
    if total_disk > 0 and hw.disk_free_mib < total_disk + SAFETY_DISK_MARGIN_MB:
        blocked.append(
            f"Insufficient disk space on {hw.disk_drive}: {hw.disk_free_mib} MiB free, "
            f"need at least {total_disk + SAFETY_DISK_MARGIN_MB} MiB."
        )

    changes_required = sum(1 for s in steps if s.action in {"install", "create_dir", "restore_kit"})
    root_str = str(paths.project_root)
    launch_commands = {
        "offline": f'.\\scripts\\Start-LocalAssistant.ps1 -ProjectRoot "{root_str}" '
        "-DatabaseUrl sqlite:///./data/assistant.db",
        "live": f'.\\scripts\\Start-LiveAssistant.ps1 -EnvFile "{root_str}\\.env"',
        "hybrid": f'.\\scripts\\Start-UnifiedAssistant.ps1 -EnvFile "{root_str}\\.env"',
    }

    return SetupPlan(
        project_root=root_str,
        paths={k: str(v) for k, v in paths.model_dump().items()},
        hardware=hw,
        recommendation=rec,
        selected_capabilities=selected,
        dependencies=tuple(deps),
        steps=tuple(steps),
        total_download_mb=total_download,
        total_disk_mb=total_disk,
        requires_admin=any(s.requires_admin for s in steps),
        blocked_reasons=tuple(blocked),
        partial_install_detected=partial_detected,
        changes_required=changes_required,
        launch_commands=launch_commands,
    )


def _write_staging_state(staging_dir: Path, payload: dict[str, Any]) -> None:
    staging_dir.mkdir(parents=True, exist_ok=True)
    state_file = staging_dir / _STATE_FILE_NAME
    tmp_file = staging_dir / (_STATE_FILE_NAME + ".tmp")
    tmp_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_file, state_file)


def execute_setup_plan(
    plan: SetupPlan,
    *,
    approved: bool,
    approved_kit: Path | None = None,
    runner: Callable[[tuple[str, ...], Path], int] | None = None,
) -> SetupExecutionResult:
    """Execute ONLY approved mutating plan steps with resumable staging and preservation."""
    if not approved:
        return SetupExecutionResult(
            success=False,
            outcomes=(),
            preserved_existing_files=(),
            staging_cleaned=False,
            error="Explicit owner approval is required before executing setup changes.",
        )
    if plan.blocked_reasons:
        return SetupExecutionResult(
            success=False,
            outcomes=(),
            preserved_existing_files=(),
            staging_cleaned=False,
            error="; ".join(plan.blocked_reasons),
        )

    root = Path(plan.project_root)
    staging_dir = Path(plan.paths["temp_dir"])
    preserved: list[str] = []
    for keep in (root / ".env", Path(plan.paths["database_path"])):
        if keep.is_file():
            preserved.append(str(keep))

    def _run_cmd(cmd: tuple[str, ...], cwd: Path) -> int:
        res = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return int(res.returncode)

    exec_cmd = runner or _run_cmd
    outcomes: list[StepOutcome] = []
    completed_ids: list[str] = []

    if plan.changes_required == 0:
        # Clean up stale staging marker if all checks are already compatible.
        if staging_dir.is_dir():
            shutil.rmtree(staging_dir, ignore_errors=True)
        for step in plan.steps:
            outcomes.append(
                StepOutcome(
                    step_id=step.step_id,
                    status="manual_required" if step.action == "manual_prerequisite" else "skipped",
                    detail=step.description,
                )
            )
        return SetupExecutionResult(
            success=True,
            outcomes=tuple(outcomes),
            preserved_existing_files=tuple(preserved),
            staging_cleaned=not staging_dir.exists(),
        )

    _write_staging_state(
        staging_dir,
        {
            "started_at": datetime.now(UTC).isoformat(),
            "completed_steps": completed_ids,
            "status": "in_progress",
        },
    )
    try:
        for step in plan.steps:
            if step.action == "skip_compatible":
                outcomes.append(
                    StepOutcome(step_id=step.step_id, status="skipped", detail=step.description)
                )
                continue
            if step.action == "manual_prerequisite":
                outcomes.append(
                    StepOutcome(
                        step_id=step.step_id, status="manual_required", detail=step.description
                    )
                )
                continue
            if step.action == "blocked":
                raise RuntimeError(f"Step {step.step_id} is blocked: {step.description}")

            if step.action == "create_dir":
                target_dir = Path(step.destination)
                target_dir.mkdir(parents=True, exist_ok=True)
                if step.step_id == "dir-credentials":
                    _protect_credentials_dir(target_dir)
                completed_ids.append(step.step_id)
                outcomes.append(
                    StepOutcome(step_id=step.step_id, status="succeeded", detail=step.destination)
                )
            elif step.action == "install":
                if not step.command_preview:
                    raise RuntimeError(f"Install step {step.step_id} lacks command preview.")
                cmd_cwd = root / "frontend" if step.capability == "frontend" else root
                cmd_args = step.command_preview
                if runner is None and cmd_args[0] == "npm":
                    cmd_args = (_resolve_npm_executable(), *cmd_args[1:])
                rc = exec_cmd(cmd_args, cmd_cwd)
                if rc != 0:
                    raise RuntimeError(f"Command failed (rc={rc}) for step {step.step_id}.")
                completed_ids.append(step.step_id)
                outcomes.append(
                    StepOutcome(step_id=step.step_id, status="succeeded", detail="synchronized")
                )
            elif step.action == "restore_kit":
                if approved_kit is None:
                    raise RuntimeError("Approved kit path required for restore_kit step.")
                target = Path(step.destination)
                rel = target.relative_to(Path(plan.paths["vendor_dir"])).as_posix()
                expected_sha = ARTIFACT_PINS.get(rel)
                if expected_sha is None:
                    raise RuntimeError(f"No approved SHA-256 pin for {rel}.")
                source = approved_kit / rel
                if not source.is_file() or source.is_symlink():
                    raise RuntimeError(f"Approved kit artifact missing or redirected: {rel}")
                if _file_sha256(source) != expected_sha:
                    raise RuntimeError(f"SHA-256 mismatch in approved kit for {rel}.")
                target.parent.mkdir(parents=True, exist_ok=True)
                staged = staging_dir / target.name
                shutil.copy2(source, staged)
                if _file_sha256(staged) != expected_sha:
                    staged.unlink(missing_ok=True)
                    raise RuntimeError(f"SHA-256 verification failed after copy for {rel}.")
                os.replace(staged, target)
                completed_ids.append(step.step_id)
                outcomes.append(StepOutcome(step_id=step.step_id, status="succeeded", detail=rel))

            _write_staging_state(
                staging_dir,
                {
                    "updated_at": datetime.now(UTC).isoformat(),
                    "completed_steps": completed_ids,
                    "status": "in_progress",
                },
            )
        shutil.rmtree(staging_dir, ignore_errors=True)
        return SetupExecutionResult(
            success=True,
            outcomes=tuple(outcomes),
            preserved_existing_files=tuple(preserved),
            staging_cleaned=not staging_dir.exists(),
        )
    except Exception as exc:
        _write_staging_state(
            staging_dir,
            {
                "updated_at": datetime.now(UTC).isoformat(),
                "completed_steps": completed_ids,
                "status": "failed",
                "error": str(exc)[:256],
            },
        )
        outcomes.append(StepOutcome(step_id="execution", status="failed", detail=str(exc)))
        return SetupExecutionResult(
            success=False,
            outcomes=tuple(outcomes),
            preserved_existing_files=tuple(preserved),
            staging_cleaned=False,
            error=str(exc),
        )


def _print_plan(plan: SetupPlan) -> None:
    hw = plan.hardware
    rec = plan.recommendation
    print("=== AI-Assistant Portable Setup Plan ===")
    print(f"Project root: {plan.project_root}")
    print(
        f"Host: {hw.os_name} build={hw.windows_build} arch={hw.architecture} | "
        f"{hw.cpu_logical_cores} logical cores | {hw.total_ram_mib} MiB RAM | "
        f"{hw.disk_free_mib} MiB free on {hw.disk_drive}"
    )
    print(f"Hardware tier: {rec.tier} ({rec.recommended_mode})")
    print(f"Selected capabilities: {', '.join(plan.selected_capabilities)}")
    print(
        f"Changes required: {plan.changes_required} | "
        f"Est. download: {plan.total_download_mb} MB | "
        f"Est. disk: {plan.total_disk_mb} MB | "
        f"Elevation required: {plan.requires_admin}"
    )
    if plan.partial_install_detected:
        print("Notice: Partial/interrupted setup state detected; rerun will resume safely.")
    print("Steps:")
    for step in plan.steps:
        print(f"  [{step.action}] {step.step_id}: {step.description}")
    if plan.blocked_reasons:
        print("Blocked reasons:")
        for reason in plan.blocked_reasons:
            print(f"  ! {reason}")
    print("Launch commands:")
    for mode, cmd in plan.launch_commands.items():
        print(f"  {mode}: {cmd}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Portable AI-Assistant setup planner/executor")
    parser.add_argument("--mode", choices=["plan", "install"], default="plan")
    parser.add_argument("--project-root", type=Path, default=None)
    parser.add_argument("--capabilities", default="core")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--approved-kit", type=Path, default=None)
    parser.add_argument("--approve-plan", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = args.project_root or Path(__file__).resolve().parents[3]
    caps = tuple(part.strip() for part in args.capabilities.split(",") if part.strip())
    plan = inspect_environment(
        root,
        capabilities=caps,
        offline=args.offline,
        approved_kit=args.approved_kit,
    )
    if args.mode == "plan":
        if args.json:
            print(json.dumps(plan.model_dump(mode="json"), indent=2))
        else:
            _print_plan(plan)
        return 1 if plan.blocked_reasons else 0

    result = execute_setup_plan(
        plan,
        approved=args.approve_plan,
        approved_kit=args.approved_kit,
    )
    if args.json:
        print(json.dumps(result.model_dump(mode="json"), indent=2))
    else:
        _print_plan(plan)
        print(f"Execution success={result.success} staging_cleaned={result.staging_cleaned}")
        if result.error:
            print(f"Error: {result.error}", file=sys.stderr)
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
