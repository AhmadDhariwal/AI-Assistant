"""Secure execution boundary for coding agents and bounded verification subprocesses.

Explicitly separates application-layer policy checks (enforced here) from OS-enforced
kernel isolation (AGENT-ISO-01 / AGENT-ISO-02, still uncommissioned for real CLIs).
"""

from __future__ import annotations

import asyncio
import ctypes as c
import msvcrt
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from ctypes import wintypes as w
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Thread
from time import monotonic

from ai_assistant.coding.contracts import CodingAgentError, CodingExecutionPolicy
from ai_assistant.coding.discovery import validate_agent_executable
from ai_assistant.llm.local_isolation import _PROXY_ENV_KEYS, _SECRET_ENV_KEYS
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.tools.registry import relative_path
from ai_assistant.tools.windows_path import WindowsPathGuard

FORBIDDEN_EXECUTABLES: frozenset[str] = frozenset(
    {
        "cmd.exe",
        "cmd",
        "powershell.exe",
        "powershell",
        "pwsh.exe",
        "pwsh",
        "bash.exe",
        "bash",
        "sh.exe",
        "sh",
        "wsl.exe",
        "wsl",
        "wscript.exe",
        "cscript.exe",
        "mshta.exe",
        "reg.exe",
        "rundll32.exe",
    }
)

_EXTRA_FORBIDDEN_ENV_KEYS: frozenset[str] = frozenset(
    {
        "CODEX_API_KEY",
        "CLAUDE_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AZURE_OPENAI_API_KEY",
        "COMSPEC",
        "PSMODULEPATH",
        "PYTHONSTARTUP",
        "PYTHONPATH",
    }
)

_SENSITIVE_NAME_TOKENS: tuple[str, ...] = (
    "SECRET",
    "TOKEN",
    "API_KEY",
    "PASSWORD",
    "PASSWD",
    "CREDENTIAL",
    "AUTH",
    "PRIVATE_KEY",
)

_ALLOWED_INHERITED_ENV_KEYS: tuple[str, ...] = (
    "SystemRoot",
    "SystemDrive",
    "WINDIR",
    "PATHEXT",
    "PATH_NOT_INHERITED",  # sentinel; never copied
)

_SHELL_METACHAR_RE = re.compile(r"[\x00-\x1f\x7f|&;><`]|(\$\()|(%[^%]+%)")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_SYSTEM_DIRS: frozenset[str] = frozenset(
    {"windows", "program files", "program files (x86)", "programdata", "system32"}
)


def _is_forbidden_env_key(key: str) -> bool:
    upper = key.upper()
    if key in _SECRET_ENV_KEYS or upper in _SECRET_ENV_KEYS:
        return True
    if key in _PROXY_ENV_KEYS or upper in {k.upper() for k in _PROXY_ENV_KEYS}:
        return True
    if upper in _EXTRA_FORBIDDEN_ENV_KEYS:
        return True
    return any(token in upper for token in _SENSITIVE_NAME_TOKENS)


def build_minimal_child_env(
    workspace_temp: Path,
    *,
    extra_safe: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a strictly allowlisted child environment with zero credentials or proxies."""
    temp_str = str(workspace_temp)
    env: dict[str, str] = {
        "TEMP": temp_str,
        "TMP": temp_str,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
    }
    for key in _ALLOWED_INHERITED_ENV_KEYS:
        if key == "PATH_NOT_INHERITED":
            continue
        val = os.environ.get(key)
        if val and not _is_forbidden_env_key(key) and not contains_credential(val):
            env[key] = val

    if extra_safe is not None:
        for key, value in extra_safe.items():
            if _is_forbidden_env_key(key):
                raise CodingAgentError("SECRET_ENV_DENIED", f"Forbidden env key: {key}")
            if contains_credential(value):
                raise CodingAgentError("SECRET_ENV_DENIED", "Credential value rejected in env.")
            env[key] = value
    return env


def validate_command_spec(
    executable: Path,
    args: Sequence[str],
    *,
    allowed_executables: AbstractSet[Path],
    allow_temp_fixture: bool = True,
) -> tuple[Path, tuple[str, ...]]:
    """Validate fixed executable and argument array without shell interpolation."""
    if not executable.is_absolute():
        raise CodingAgentError("COMMAND_DENIED", "Executable must be an absolute path.")
    exe_name = executable.name.lower()
    if exe_name in FORBIDDEN_EXECUTABLES:
        raise CodingAgentError("SHELL_EXECUTABLE_DENIED", f"Shell executable denied: {exe_name}")

    trusted, _digest, rejection = validate_agent_executable(
        executable,
        allow_temp_fixture=allow_temp_fixture,
    )
    if not trusted:
        raise CodingAgentError("EXECUTABLE_UNTRUSTED", rejection or "UNTRUSTED_EXECUTABLE")

    resolved_exe = executable.resolve(strict=True)
    allowed_resolved = {os.path.normcase(str(p.resolve(strict=True))) for p in allowed_executables}
    if os.path.normcase(str(resolved_exe)) not in allowed_resolved:
        raise CodingAgentError("EXECUTABLE_NOT_ALLOWLISTED", "Executable is not in allowlist.")

    cleaned_args: list[str] = []
    for arg in args:
        if not isinstance(arg, str) or not arg or len(arg) > 2048:
            raise CodingAgentError("INVALID_ARGUMENT", "Argument must be bounded non-empty text.")
        if _SHELL_METACHAR_RE.search(arg):
            raise CodingAgentError("SHELL_INTERPOLATION_DENIED", "Shell metacharacter rejected.")
        if contains_credential(arg):
            raise CodingAgentError("CREDENTIAL_DATA_DENIED", "Credential rejected in arguments.")
        # Reject explicit parent-directory traversal segments.
        normalized_parts = arg.replace("\\", "/").split("/")
        if ".." in normalized_parts:
            raise CodingAgentError("PATH_TRAVERSAL_DENIED", "Path traversal rejected in args.")
        cleaned_args.append(arg)
    return resolved_exe, tuple(cleaned_args)


def enforce_os_isolation_gate(policy: CodingExecutionPolicy, *, simulated: bool) -> None:
    """Distinguish application policy checks from OS-enforced isolation gates.

    Real (non-simulated) coding-agent execution is unconditionally blocked until
    AGENT-ISO-01 (filesystem/secret boundary) and AGENT-ISO-02 (network boundary)
    are verified in P3-04B.
    """
    if policy.allow_git_mutations or policy.allow_auto_apply or policy.allow_shell_interpolation:
        raise CodingAgentError("POLICY_INVALID", "Mutating/auto-apply/shell flags are forbidden.")
    if not simulated and not policy.os_isolation_verified:
        raise CodingAgentError(
            "AGENT_ISO_UNCOMMISSIONED",
            "Real coding-agent execution requires verified OS isolation (AGENT-ISO-01/02).",
        )
    if policy.network_permission != "none" and (simulated or not policy.os_isolation_verified):
        raise CodingAgentError(
            "NETWORK_PERMISSION_DENIED",
            "Network access is denied for uncommissioned or simulated coding agents.",
        )


class IsolatedWorkspaceGuard:
    """Canonical NTFS-aware guard enforcing strict disposable workspace boundaries."""

    def __init__(self, root: Path, *, require_disposable: bool = True) -> None:
        raw = str(root)
        if not raw or raw.startswith(("\\\\", "//")) or not root.is_absolute():
            raise CodingAgentError("WORKSPACE_INVALID", "Workspace root must be absolute local.")
        if ".." in root.parts:
            raise CodingAgentError("WORKSPACE_INVALID", "Workspace root must not contain '..'.")
        if not root.exists() or not root.is_dir():
            raise CodingAgentError("WORKSPACE_INVALID", "Workspace root must exist as a directory.")

        # Reject symlink / reparse point on root or any ancestor.
        current = Path(root.anchor)
        for part in root.parts[1:]:
            current = current / part
            info = os.lstat(current)
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise CodingAgentError(
                    "WORKSPACE_ESCAPE_DETECTED",
                    "Workspace root traverses symlink or reparse point.",
                )

        resolved = root.resolve(strict=True)
        # Reject system root directories.
        if len(resolved.parts) <= 2 or resolved.parts[1].lower() in _SYSTEM_DIRS:
            raise CodingAgentError("WORKSPACE_INVALID", "System directory cannot be a workspace.")

        if require_disposable:
            temp_root = Path(tempfile.gettempdir()).resolve()
            if not resolved.is_relative_to(temp_root):
                raise CodingAgentError(
                    "DISPOSABLE_WORKSPACE_REQUIRED",
                    "Initial coding-agent execution requires a disposable temporary workspace.",
                )

        self.root = resolved
        self._ntfs_fingerprint: str | None = None
        if os.name == "nt":
            try:
                guard = WindowsPathGuard()
                pinned = guard.inspect_root_for_enrollment(resolved)
                self._ntfs_fingerprint = pinned.fingerprint()
            except Exception as error:
                raise CodingAgentError(
                    "WORKSPACE_INVALID", "Workspace failed NTFS enrollment validation."
                ) from error

    def workspace_identity(self) -> str:
        material = f"{os.path.normcase(str(self.root))}|{self._ntfs_fingerprint or 'posix'}"
        return sha256(material.encode("utf-8")).hexdigest()

    def ensure_temp_dir(self) -> Path:
        temp_dir = self.root / ".agent-tmp"
        if os.path.lexists(temp_dir):
            info = os.lstat(temp_dir)
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise CodingAgentError("WORKSPACE_ESCAPE_DETECTED", "Temp dir is a reparse point.")
        temp_dir.mkdir(exist_ok=True)
        return temp_dir

    def resolve_member(self, rel_path: str, *, allow_missing: bool = False) -> Path:
        """Validate a workspace-relative path against private blocklist, traversal, and links."""
        clean = relative_path(rel_path)
        candidate = self.root.joinpath(*clean.split("/"))
        current = self.root
        for part in clean.split("/"):
            current = current / part
            if not os.path.lexists(current):
                if allow_missing:
                    continue
                raise CodingAgentError("PATH_NOT_FOUND", f"Missing workspace file: {clean}")
            info = os.lstat(current)
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise CodingAgentError("WORKSPACE_ESCAPE_DETECTED", "Symlink/reparse point denied.")
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise CodingAgentError("HARDLINK_ESCAPE_DETECTED", "Hardlinked file denied.")
        if os.path.lexists(candidate):
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(self.root):
                raise CodingAgentError("WORKSPACE_ESCAPE_DETECTED", "Resolved path escaped root.")
            return resolved
        return candidate


@dataclass(frozen=True, slots=True)
class BoundedProcessOutcome:
    """Outcome of a bounded child process execution under WindowsJob containment."""

    exit_code: int | None
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool
    timed_out: bool
    cancelled: bool
    duration_ms: int
    process_tree_quiesced: bool
    pid: int | None = None


def _drain_pipe(
    fd: int,
    limit: int,
    sink: list[bytes],
    truncated_flag: list[bool],
) -> None:
    total = 0
    try:
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            remaining = limit - total
            if remaining > 0:
                piece = chunk[:remaining]
                sink.append(piece)
                total += len(piece)
            if len(chunk) > max(remaining, 0):
                truncated_flag[0] = True
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _make_inheritable_handle(fd: int) -> int:
    """Duplicate a CRT pipe fd to an inheritable Windows HANDLE for CreateProcessW."""
    handle = msvcrt.get_osfhandle(fd)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    set_info = kernel.SetHandleInformation
    set_info.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
    set_info.restype = w.BOOL
    # HANDLE_FLAG_INHERIT = 0x1
    if not set_info(handle, 0x1, 0x1):
        raise c.WinError(c.get_last_error())
    return int(handle)


def _open_nul_stdin() -> int:
    return os.open(os.devnull, os.O_RDONLY)


async def run_bounded_process(
    executable: Path,
    args: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout_seconds: float,
    max_output_bytes: int,
    cancel_event: asyncio.Event | None = None,
    restrict_children: bool = False,
) -> BoundedProcessOutcome:
    """Run a fixed executable inside WindowsJob (on Windows) with bounded output and cleanup."""
    if not executable.is_absolute() or not cwd.is_absolute():
        raise CodingAgentError("COMMAND_DENIED", "Executable and cwd must be absolute paths.")
    if timeout_seconds <= 0 or max_output_bytes <= 0:
        raise CodingAgentError("LIMITS_DENIED", "Timeout and output limit must be positive.")

    started = monotonic()
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_trunc = [False]
    err_trunc = [False]

    if os.name == "nt":
        stdin_fd = _open_nul_stdin()
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        job: WindowsJob | None = None
        out_thread: Thread | None = None
        err_thread: Thread | None = None
        timed_out = False
        cancelled = False
        exit_code: int | None = None
        quiesced = False
        pid: int | None = None
        try:
            in_h = _make_inheritable_handle(stdin_fd)
            out_h = _make_inheritable_handle(out_w)
            err_h = _make_inheritable_handle(err_w)
            job = WindowsJob(
                executable,
                tuple(args),
                cwd,
                environment=dict(env),
                streams=(in_h, out_h, err_h),
                restrict_children=restrict_children,
            )
            pids = job.process_ids()
            pid = pids[0] if pids else None
            # Close parent copies of child write ends so readers observe EOF on exit.
            for fd in (stdin_fd, out_w, err_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            stdin_fd = out_w = err_w = -1

            out_thread = Thread(
                target=_drain_pipe,
                args=(out_r, max_output_bytes, out_chunks, out_trunc),
                daemon=True,
            )
            err_thread = Thread(
                target=_drain_pipe,
                args=(err_r, max_output_bytes, err_chunks, err_trunc),
                daemon=True,
            )
            out_r = err_r = -1
            out_thread.start()
            err_thread.start()

            deadline = started + timeout_seconds
            while job.running():
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if monotonic() >= deadline:
                    timed_out = True
                    break
                await asyncio.sleep(0.02)

            if not timed_out and not cancelled:
                exit_code = await job.wait()
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            for fd in (stdin_fd, out_w, err_w, out_r, err_r):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            if job is not None:
                quiesced = await job.cleanup()
            if out_thread is not None:
                out_thread.join(timeout=1.5)
            if err_thread is not None:
                err_thread.join(timeout=1.5)

        duration_ms = int((monotonic() - started) * 1000)
        return BoundedProcessOutcome(
            exit_code=exit_code,
            stdout=b"".join(out_chunks),
            stderr=b"".join(err_chunks),
            stdout_truncated=out_trunc[0],
            stderr_truncated=err_trunc[0],
            timed_out=timed_out,
            cancelled=cancelled,
            duration_ms=max(duration_ms, 0),
            process_tree_quiesced=quiesced,
            pid=pid,
        )

    # POSIX fallback for non-Windows test portability.
    proc = await asyncio.create_subprocess_exec(
        str(executable),
        *args,
        cwd=str(cwd),
        env=dict(env),
        stdin=subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    timed_out = False
    cancelled = False
    try:
        assert proc.stdout is not None and proc.stderr is not None
        wait_task = asyncio.create_task(proc.communicate())
        deadline = started + timeout_seconds
        while not wait_task.done():
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                proc.kill()
                break
            if monotonic() >= deadline:
                timed_out = True
                proc.kill()
                break
            await asyncio.sleep(0.02)
        stdout_b, stderr_b = await wait_task
    except asyncio.CancelledError:
        cancelled = True
        proc.kill()
        await proc.wait()
        raise

    out_trunc[0] = len(stdout_b) > max_output_bytes
    err_trunc[0] = len(stderr_b) > max_output_bytes
    return BoundedProcessOutcome(
        exit_code=proc.returncode if (not timed_out and not cancelled) else None,
        stdout=stdout_b[:max_output_bytes],
        stderr=stderr_b[:max_output_bytes],
        stdout_truncated=out_trunc[0],
        stderr_truncated=err_trunc[0],
        timed_out=timed_out,
        cancelled=cancelled,
        duration_ms=max(int((monotonic() - started) * 1000), 0),
        process_tree_quiesced=proc.returncode is not None,
        pid=proc.pid,
    )
