"""Portable, zero-hardcoded-path discovery and trust validation for coding agents.

Never installs packages, elevates privileges, or executes unverified binaries.
Detection alone always leaves ``execution_permitted=False`` for real coding agents.
"""

from __future__ import annotations

import ctypes as c
import os
import stat
from collections.abc import Callable, Sequence
from ctypes import wintypes as w
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

from ai_assistant.coding.contracts import CapabilityState, CodingAgentDiscovery

MAX_AGENT_EXECUTABLE_BYTES = 512 * 1024 * 1024
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_DRIVE_FIXED = 3


@dataclass(frozen=True, slots=True)
class CodingAgentSpec:
    agent_id: str
    display_name: str
    executable_names: tuple[str, ...]
    official_docs_url: str
    install_hint: str
    estimated_download_mb: int
    estimated_disk_mb: int
    requires_admin: bool = False
    recommended: bool = False


CODING_AGENT_SPECS: tuple[CodingAgentSpec, ...] = (
    CodingAgentSpec(
        agent_id="codex",
        display_name="OpenAI Codex CLI",
        executable_names=("codex.exe", "codex"),
        official_docs_url="https://developers.openai.com/codex/cli/",
        install_hint=(
            "Recommended P3-04B candidate. Owner-approved manual install only "
            "(pinned GitHub/OpenAI release binary or `npm install -g @openai/codex`; "
            "~400 MB download / ~550 MB disk). Elevated Windows sandbox setup separately "
            "requires Administrator privileges and MSI PowerShell 7. Real execution remains "
            "blocked until AGENT-ISO-01/02 and WFP network controls pass."
        ),
        estimated_download_mb=400,
        estimated_disk_mb=550,
        requires_admin=False,
        recommended=True,
    ),
    CodingAgentSpec(
        agent_id="gemini_cli",
        display_name="Google Gemini CLI",
        executable_names=("gemini.exe", "gemini.cmd", "gemini"),
        official_docs_url="https://github.com/google-gemini/gemini-cli",
        install_hint=(
            "Optional (@google/gemini-cli). Requires Node/npm; container sandbox "
            "deferred (no Docker ADR)."
        ),
        estimated_download_mb=35,
        estimated_disk_mb=110,
        requires_admin=False,
    ),
    CodingAgentSpec(
        agent_id="claude_code",
        display_name="Anthropic Claude Code",
        executable_names=("claude.exe", "claude.cmd", "claude"),
        official_docs_url="https://docs.anthropic.com/en/docs/claude-code",
        install_hint=(
            "Optional vendor CLI. Adds a separate Anthropic vendor billing/subscription pipeline."
        ),
        estimated_download_mb=60,
        estimated_disk_mb=160,
        requires_admin=False,
    ),
    CodingAgentSpec(
        agent_id="antigravity",
        display_name="Google Antigravity CLI",
        executable_names=("agy.exe", "agy.cmd", "agy"),
        official_docs_url="https://antigravity.google/docs",
        install_hint=(
            "Optional local interactive CLI. Coupled to user sign-in session; "
            "blocked for scrubbed headless execution."
        ),
        estimated_download_mb=0,
        estimated_disk_mb=0,
        requires_admin=False,
    ),
)

SPEC_BY_ID: dict[str, CodingAgentSpec] = {spec.agent_id: spec for spec in CODING_AGENT_SPECS}


def _is_reparse_point(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def _is_fixed_local_drive(path: Path) -> bool:
    if os.name != "nt":
        return True
    drive = path.drive
    if not drive or len(drive) != 2 or drive[1] != ":" or not drive[0].isalpha():
        return False
    root = drive + "\\"
    try:
        kernel = c.WinDLL("kernel32", use_last_error=True)
        get_drive_type = kernel.GetDriveTypeW
        get_drive_type.argtypes = [w.LPCWSTR]
        get_drive_type.restype = w.UINT
        return int(get_drive_type(root)) == _DRIVE_FIXED
    except OSError:
        return False


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def validate_agent_executable(
    candidate: Path,
    *,
    allow_temp_fixture: bool = False,
) -> tuple[bool, str | None, str | None]:
    """Validate executable path trust without invoking it.

    Returns ``(trusted, sha256_hex_or_none, rejection_reason_or_none)``.
    """
    raw = str(candidate)
    if not raw or "\x00" in raw:
        return False, None, "INVALID_PATH"
    if raw.startswith("\\\\") or raw.startswith("//"):
        return False, None, "UNC_PATH_DENIED"
    if not candidate.is_absolute():
        return False, None, "RELATIVE_PATH_DENIED"
    if ".." in candidate.parts:
        return False, None, "PATH_TRAVERSAL_DENIED"
    if not _is_fixed_local_drive(candidate):
        return False, None, "NON_FIXED_DRIVE_DENIED"

    try:
        # Reject symlink/junction on executable or any ancestor component.
        current = Path(candidate.anchor)
        for part in candidate.parts[1:]:
            current = current / part
            info = os.lstat(current)
            if _is_reparse_point(info):
                return False, None, "SYMLINK_OR_REPARSE_DENIED"
        target_info = os.lstat(candidate)
        if not stat.S_ISREG(target_info.st_mode):
            return False, None, "NOT_REGULAR_FILE"
        if target_info.st_size <= 0 or target_info.st_size > MAX_AGENT_EXECUTABLE_BYTES:
            return False, None, "EXECUTABLE_SIZE_DENIED"
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False, None, "EXECUTABLE_UNREADABLE"

    if not allow_temp_fixture:
        try:
            cwd = Path.cwd().resolve(strict=True)
            if resolved.is_relative_to(cwd):
                return False, None, "CWD_HIJACK_DENIED"
        except OSError:
            return False, None, "CWD_CHECK_FAILED"

    try:
        digest = _file_sha256(resolved)
    except OSError:
        return False, None, "HASH_FAILED"
    return True, digest, None


def _windows_shell_folder(csidl: int) -> Path | None:
    if os.name != "nt":
        return None
    try:
        shell32 = c.WinDLL("shell32", use_last_error=True)
        get_folder = shell32.SHGetFolderPathW
        get_folder.argtypes = [w.HWND, c.c_int, w.HANDLE, w.DWORD, w.LPWSTR]
        get_folder.restype = c.c_long
        buf = c.create_unicode_buffer(260)
        if get_folder(None, csidl, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except OSError:
        return None
    return None


def _default_search_dirs(path_env: str | None = None) -> tuple[Path, ...]:
    """Collect candidate install roots dynamically (no hardcoded drives or usernames)."""
    dirs: list[Path] = []
    if os.name == "nt":
        for csidl, suffixes in (
            (0x26, ((), ("OpenAI", "Codex"), ("Claude",), ("Antigravity",))),  # Program Files
            (0x2A, ((),)),  # Program Files (x86)
            (
                0x1C,  # Local AppData
                (
                    ("Programs", "OpenAI", "Codex"),
                    ("Programs", "Codex"),
                    ("Programs", "Claude"),
                    ("Programs", "Antigravity"),
                    ("Programs", "Microsoft VS Code", "bin"),
                    ("Microsoft", "WinGet", "Links"),
                    ("OpenAI", "Codex"),
                ),
            ),
            (
                0x1A,  # Roaming AppData
                (
                    ("npm",),
                    ("npm", "node_modules", "@openai", "codex", "bin"),
                ),
            ),
        ):
            base = _windows_shell_folder(csidl)
            if base is not None:
                for suffix in suffixes:
                    dirs.append(base.joinpath(*suffix) if suffix else base)
    raw_path = os.environ.get("PATH", "") if path_env is None else path_env
    for entry in raw_path.split(os.pathsep):
        cleaned = entry.strip().strip('"')
        if not cleaned:
            continue
        candidate = Path(cleaned)
        if candidate.is_absolute() and not cleaned.startswith(("\\\\", "//")):
            dirs.append(candidate)

    # Deduplicate while preserving order.
    deduped: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        key = os.path.normcase(str(directory))
        if key not in seen:
            seen.add(key)
            deduped.append(directory)
    return tuple(deduped)


def discover_coding_agents(
    *,
    search_dirs: Sequence[Path] | None = None,
    path_env: str | None = None,
    probe_version: Callable[[Path], str | None] | None = None,
    allow_temp_fixture: bool = False,
) -> tuple[CodingAgentDiscovery, ...]:
    """Dynamically discover optional coding-agent CLIs without executing untrusted binaries.

    In P3-04A no live binary probe is invoked unless an explicit ``probe_version``
    callback is supplied by the caller.
    """
    candidates_dirs = (
        tuple(search_dirs) if search_dirs is not None else _default_search_dirs(path_env)
    )
    results: list[CodingAgentDiscovery] = []

    for spec in CODING_AGENT_SPECS:
        found_path: Path | None = None
        for directory in candidates_dirs:
            for exe_name in spec.executable_names:
                probe = directory / exe_name
                if os.path.lexists(probe):
                    found_path = probe
                    break
            if found_path is not None:
                break

        if found_path is None:
            results.append(
                CodingAgentDiscovery(
                    agent_id=spec.agent_id,
                    display_name=spec.display_name,
                    capability_state="not_installed",
                    trust_verified=False,
                    os_isolation_verified=False,
                    execution_permitted=False,
                    simulated=False,
                    install_hint=spec.install_hint,
                    official_docs_url=spec.official_docs_url,
                    estimated_download_mb=spec.estimated_download_mb,
                    estimated_disk_mb=spec.estimated_disk_mb,
                    requires_admin=spec.requires_admin,
                )
            )
            continue

        trusted, digest, rejection = validate_agent_executable(
            found_path,
            allow_temp_fixture=allow_temp_fixture,
        )
        if not trusted:
            results.append(
                CodingAgentDiscovery(
                    agent_id=spec.agent_id,
                    display_name=spec.display_name,
                    capability_state="blocked",
                    executable_path=str(found_path),
                    trust_verified=False,
                    trust_rejection_reason=rejection,
                    os_isolation_verified=False,
                    execution_permitted=False,
                    simulated=False,
                    install_hint=spec.install_hint,
                    official_docs_url=spec.official_docs_url,
                    estimated_download_mb=spec.estimated_download_mb,
                    estimated_disk_mb=spec.estimated_disk_mb,
                    requires_admin=spec.requires_admin,
                )
            )
            continue

        detected_version: str | None = None
        if probe_version is not None:
            raw_ver = probe_version(found_path.resolve(strict=True))
            if raw_ver:
                detected_version = raw_ver.strip()[:128]

        state: CapabilityState = "detected"
        results.append(
            CodingAgentDiscovery(
                agent_id=spec.agent_id,
                display_name=spec.display_name,
                capability_state=state,
                executable_path=str(found_path.resolve(strict=True)),
                executable_sha256=digest,
                version=detected_version,
                trust_verified=True,
                os_isolation_verified=False,
                execution_permitted=False,  # Detection NEVER grants execution authority.
                simulated=False,
                install_hint=spec.install_hint,
                official_docs_url=spec.official_docs_url,
                estimated_download_mb=0,
                estimated_disk_mb=0,
                requires_admin=spec.requires_admin,
            )
        )

    return tuple(results)


@dataclass(frozen=True, slots=True)
class CodingInstallPlanEntry:
    step_id: str
    agent_id: str
    status: str
    action: str
    description: str
    destination: str
    estimated_download_mb: int
    estimated_disk_mb: int
    requires_admin: bool


def build_coding_agent_install_plan(
    discoveries: Sequence[CodingAgentDiscovery],
    *,
    target_agent: str = "codex",
) -> tuple[CodingInstallPlanEntry, ...]:
    """Translate discovery records into idempotent, approval-gated provisioning plan entries."""
    entries: list[CodingInstallPlanEntry] = []
    for item in discoveries:
        spec = SPEC_BY_ID.get(item.agent_id)
        if item.capability_state == "detected" and item.trust_verified:
            entries.append(
                CodingInstallPlanEntry(
                    step_id=f"coding-agent-skip-{item.agent_id}",
                    agent_id=item.agent_id,
                    status="compatible",
                    action="skip_compatible",
                    description=(
                        f"{item.display_name} detected (trusted executable); skipped install. "
                        "Real execution remains blocked until AGENT-ISO-01/02 pass in P3-04B."
                    ),
                    destination=item.executable_path or "user PATH",
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                    requires_admin=False,
                )
            )
        elif item.capability_state == "blocked":
            entries.append(
                CodingInstallPlanEntry(
                    step_id=f"coding-agent-blocked-{item.agent_id}",
                    agent_id=item.agent_id,
                    status="incompatible",
                    action="blocked",
                    description=(
                        f"{item.display_name} executable failed trust validation "
                        f"({item.trust_rejection_reason or 'UNTRUSTED_EXECUTABLE'})."
                    ),
                    destination=item.executable_path or "unknown",
                    estimated_download_mb=0,
                    estimated_disk_mb=0,
                    requires_admin=False,
                )
            )
        elif item.agent_id == target_agent or item.capability_state == "not_installed":
            dl = spec.estimated_download_mb if spec else item.estimated_download_mb
            disk = spec.estimated_disk_mb if spec else item.estimated_disk_mb
            req_admin = spec.requires_admin if spec else item.requires_admin
            suffix = " (recommended for P3-04B)" if (spec and spec.recommended) else " (optional)"
            entries.append(
                CodingInstallPlanEntry(
                    step_id=f"coding-agent-plan-{item.agent_id}",
                    agent_id=item.agent_id,
                    status="manual_required",
                    action="manual_prerequisite",
                    description=(
                        f"{item.display_name}{suffix} is not installed. Explicit owner approval "
                        f"and manual prerequisite required; no auto-install or elevation. "
                        f"{item.install_hint}"
                    ).strip(),
                    destination="user-local install (owner approved)",
                    estimated_download_mb=dl,
                    estimated_disk_mb=disk,
                    requires_admin=req_admin,
                )
            )
    return tuple(entries)
