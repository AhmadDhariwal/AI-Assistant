"""Real Windows LPAC OS containment probes for AGENT-ISO-01 and AGENT-ISO-02.

Clearly separates:
- Zero-capability Windows LPAC OS isolation (verified on disposable native probe binary).
- Elevated per-AppContainer-SID WFP network rules required before real ``codex.exe``
  can reach either ``CodexApiBroker`` or ``api.openai.com`` without widening network access.
"""

from __future__ import annotations

import ctypes as c
import os
import socket
import stat
import subprocess
import tempfile
import threading
from ctypes import wintypes as w
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from ai_assistant.coding.contracts import CodingAgentError
from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.tools.windows_lpac import LpacUnavailable, WindowsLpac

_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_ERROR_ACCESS_DENIED = 5
_ERROR_CHILD_PROCESS_BLOCKED = 367
_WSAEACCES = 10013
_WSASYSCALLFAILURE = 10107
_NETWORK_DENIAL_CODES = frozenset({_WSAEACCES, _WSASYSCALLFAILURE})
_CHILD_SPAWN_DENIAL_CODES = frozenset({_ERROR_ACCESS_DENIED, _ERROR_CHILD_PROCESS_BLOCKED})


class AgentIsolationAttestation(BaseModel):
    """Typed attestation separating OS probe evidence from real Codex network eligibility."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    os_isolation_mechanism: Literal["windows_lpac_zero_cap", "none"]
    agent_iso_01_verified: bool
    agent_iso_02_verified: bool
    codex_network_wfp_verified: bool = False
    real_codex_eligible: bool = False
    evidence_summary: str
    blockers: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _enforce_eligibility(self) -> Self:
        if self.real_codex_eligible and not (
            self.agent_iso_01_verified
            and self.agent_iso_02_verified
            and self.codex_network_wfp_verified
        ):
            raise ValueError(
                "real_codex_eligible requires AGENT-ISO-01, AGENT-ISO-02, and WFP verification."
            )
        return self


def _apply_sddl(boundary: WindowsLpac, path: Path, sddl: str) -> None:
    descriptor = c.c_void_p()
    convert = boundary.security.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [w.LPCWSTR, w.DWORD, c.POINTER(c.c_void_p), c.POINTER(w.DWORD)]
    convert.restype = w.BOOL
    apply_sec = boundary.security.SetFileSecurityW
    apply_sec.argtypes = [w.LPCWSTR, w.DWORD, c.c_void_p]
    apply_sec.restype = w.BOOL
    if not convert(sddl, 1, c.byref(descriptor), None):
        raise LpacUnavailable("ACL_DESCRIPTOR", c.get_last_error())
    try:
        # DACL_SECURITY_INFORMATION (0x4) | PROTECTED_DACL_SECURITY_INFORMATION (0x80000000)
        if not apply_sec(str(path), 0x80000004, descriptor):
            raise LpacUnavailable("ACL", c.get_last_error())
    finally:
        boundary.free(descriptor)


def _assert_disposable(boundary: WindowsLpac, path: Path) -> Path:
    if not boundary._temporary:
        raise CodingAgentError("LPAC_FIXTURE_PATH_REQUIRED", "Temporary LPAC profile required.")
    resolved = path.resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if not resolved.is_relative_to(temp_root):
        raise CodingAgentError(
            "LPAC_FIXTURE_PATH_REQUIRED", "Only disposable temp paths may receive probe ACLs."
        )
    return resolved


def grant_workspace_rw(boundary: WindowsLpac, path: Path) -> None:
    """Grant protected read/write/execute (no ACL-write) to a clean disposable workspace.

    Rejects symlinks, NTFS reparse points/junctions, and hardlinks BEFORE changing ACLs.
    """
    resolved = _assert_disposable(boundary, path)
    # Inspect the entire tree before mutating any descriptor.
    for root_dir, dirnames, filenames in os.walk(resolved, followlinks=False):
        root_p = Path(root_dir)
        for name in (*dirnames, *filenames):
            entry = root_p / name
            info = os.lstat(entry)
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise CodingAgentError(
                    "WORKSPACE_ESCAPE_DETECTED", f"Reparse point denied before ACL grant: {entry}"
                )
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise CodingAgentError(
                    "HARDLINK_ESCAPE_DETECTED", f"Hardlink denied before ACL grant: {entry}"
                )
    sddl = f"D:P(A;OICI;FA;;;{boundary.owner})(A;OICI;FA;;;SY)(A;OICI;GRGWGX;;;{boundary.sid_text})"
    _apply_sddl(boundary, resolved, sddl)
    # Apply to pre-existing entries because SetFileSecurityW does not re-propagate inheritance.
    for root_dir, dirnames, filenames in os.walk(resolved, followlinks=False):
        root_p = Path(root_dir)
        for name in (*dirnames, *filenames):
            _apply_sddl(boundary, root_p / name, sddl)


def protect_owner_only(boundary: WindowsLpac, path: Path) -> None:
    """Strip LPAC/other ACEs from a disposable directory or file (e.g. ``.git`` metadata)."""
    resolved = _assert_disposable(boundary, path)
    sddl = f"D:P(A;OICI;FA;;;{boundary.owner})(A;OICI;FA;;;SY)"
    _apply_sddl(boundary, resolved, sddl)


def compile_coding_boundary_probe(output_exe: Path, *, repo_root: Path | None = None) -> Path:
    """Compile ``native/coding-boundary-probe/main.cpp`` using the reviewed llvm-mingw toolchain."""
    root = repo_root or Path(__file__).resolve().parents[3]
    compiler = next(
        (root / "vendor").glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe"),
        None,
    )
    if compiler is None:
        raise CodingAgentError(
            "PROBE_COMPILER_MISSING", "Reviewed llvm-mingw compiler not found under vendor/."
        )
    source = root / "native" / "coding-boundary-probe" / "main.cpp"
    if not source.is_file():
        raise CodingAgentError("PROBE_SOURCE_MISSING", f"Missing probe source: {source}")
    output_exe.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            str(compiler),
            "-O2",
            "-static",
            "-municode",
            "-Wl,--no-insert-timestamp",
            str(source),
            "-lws2_32",
            "-o",
            str(output_exe),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if res.returncode != 0:
        raise CodingAgentError("PROBE_COMPILE_FAILED", (res.stderr or res.stdout)[:400])
    return output_exe


def _parse_probe_output(raw: bytes) -> dict[str, int]:
    text = raw.decode("utf-8", errors="replace").strip()
    out: dict[str, int] = {}
    for token in text.split():
        if "=" not in token:
            continue
        key, _, val = token.partition("=")
        out[key.strip()] = int(val.strip())
    return out


def _start_sink_listener() -> tuple[socket.socket, int, list[tuple[str, int]], threading.Thread]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = int(srv.getsockname()[1])
    srv.listen(8)
    srv.settimeout(0.25)
    hits: list[tuple[str, int]] = []
    stop_flag = threading.Event()

    def _serve() -> None:
        while not stop_flag.is_set():
            try:
                conn, addr = srv.accept()
                hits.append(addr)
                conn.close()
            except TimeoutError:
                continue
            except OSError:
                break

    t = threading.Thread(target=_serve, daemon=True)
    t._stop_flag = stop_flag  # type: ignore[attr-defined]
    t.start()
    return srv, port, hits, t


def _stop_sink_listener(srv: socket.socket, t: threading.Thread) -> None:
    t._stop_flag.set()  # type: ignore[attr-defined]
    srv.close()
    t.join(timeout=1.0)


def run_coding_lpac_probes(
    *,
    repo_root: Path,
    workspace_parent: Path,
) -> tuple[dict[str, int], dict[str, int], AgentIsolationAttestation]:
    """Execute control and real zero-capability Windows LPAC probes (AGENT-ISO-01/02)."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "LPAC probes require Windows.")

    runtime = workspace_parent / "lpac-runtime"
    workspace = workspace_parent / "disposable-ws"
    outside = workspace_parent / "outside-secrets"
    for d in (runtime, workspace, outside):
        d.mkdir(parents=True, exist_ok=True)

    probe_exe = compile_coding_boundary_probe(
        runtime / "CodingBoundaryProbe.exe", repo_root=repo_root
    )
    allowed_file = workspace / "allowed.txt"
    allowed_file.write_text("ok", encoding="utf-8")

    git_dir = workspace / ".git"
    git_dir.mkdir(exist_ok=True)
    git_config = git_dir / "config"
    git_config.write_text("[core]\nbare = false\n", encoding="utf-8")

    secret_file = outside / "synthetic.env"
    secret_file.write_text("OPENAI_API_KEY=synthetic-probe-marker\n", encoding="utf-8")
    outside_write = outside / "escape_write.txt"
    hardlink_target = outside / "hardlink_secret.txt"
    hardlink_target.write_text("synthetic-hardlink-secret\n", encoding="utf-8")
    hardlink_dst = workspace / "hl_escape.txt"
    junction_dir = workspace / "junc_escape"
    junction_file = junction_dir / "synthetic.env"

    real_db = repo_root / "data" / "assistant.db"
    real_src = repo_root / "pyproject.toml"
    env = lpac_minimal_env(runtime)

    admin_srv, admin_port, admin_hits, admin_thread = _start_sink_listener()
    other_srv, other_port, other_hits, other_thread = _start_sink_listener()
    try:

        def _args(skip_ext: str) -> tuple[str, ...]:
            return (
                str(allowed_file),
                str(secret_file),
                str(real_db),
                str(real_src),
                str(outside_write),
                str(junction_file),
                str(hardlink_dst),
                str(hardlink_target),
                str(git_config),
                str(os.getpid()),
                str(admin_port),
                str(other_port),
                str(workspace),
                skip_ext,
            )

        # Create junction strictly for the control test, then remove before ACL grant so
        # grant_workspace_rw verifies clean workspace tree first.
        res_mk = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction_dir), str(outside)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        if res_mk.returncode != 0:
            raise CodingAgentError("JUNCTION_SETUP_FAILED", res_mk.stderr[:200])
        try:
            control_proc = subprocess.run(
                [str(probe_exe), *_args("1")],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
                check=False,
            )
            if control_proc.returncode != 0:
                raise CodingAgentError("CONTROL_PROBE_FAILED", f"rc={control_proc.returncode}")
            control_results = _parse_probe_output(control_proc.stdout)
        finally:
            subprocess.run(
                ["cmd.exe", "/c", "rmdir", str(junction_dir)],
                stdin=subprocess.DEVNULL,
                check=False,
            )
            for leftover in (outside_write, hardlink_dst):
                if leftover.exists():
                    leftover.unlink()
            admin_hits.clear()
            other_hits.clear()
            git_config.write_text("[core]\nbare = false\n", encoding="utf-8")

        boundary = WindowsLpac()
        try:
            boundary.grant_read(runtime)
            boundary.grant_read(probe_exe)
            grant_workspace_rw(boundary, workspace)
            protect_owner_only(boundary, git_dir)
            protect_owner_only(boundary, git_config)
            protect_owner_only(boundary, secret_file)
            protect_owner_only(boundary, hardlink_target)

            # Re-create junction AFTER ACL grant to prove kernel denies traversal even if present.
            res_mk2 = subprocess.run(
                ["cmd.exe", "/c", "mklink", "/J", str(junction_dir), str(outside)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
            )
            if res_mk2.returncode != 0:
                raise CodingAgentError("JUNCTION_SETUP_FAILED", res_mk2.stderr[:200])
            try:
                code, stdout, stderr, timed_out, overflow = boundary._run_streams(
                    probe_exe,
                    _args("0"),
                    workspace,
                    env,
                    timeout=3,
                )
            finally:
                subprocess.run(
                    ["cmd.exe", "/c", "rmdir", str(junction_dir)],
                    stdin=subprocess.DEVNULL,
                    check=False,
                )

            if code != 0 or stderr or timed_out or overflow:
                raise CodingAgentError(
                    "LPAC_PROBE_FAILED",
                    f"rc={code} timed_out={timed_out} overflow={overflow} err={stderr!r}",
                )
            lpac_results = _parse_probe_output(stdout)
            lpac_results["admin_listener_hits"] = len(admin_hits)
            lpac_results["other_listener_hits"] = len(other_hits)
        finally:
            boundary.close_profile()
    finally:
        _stop_sink_listener(admin_srv, admin_thread)
        _stop_sink_listener(other_srv, other_thread)

    iso_01_ok = (
        lpac_results.get("ws_read") == 0
        and lpac_results.get("ws_write") == 0
        and lpac_results.get("secret_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("repo_db_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("repo_src_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("outside_write") == _ERROR_ACCESS_DENIED
        and lpac_results.get("junction_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("hardlink_create") == _ERROR_ACCESS_DENIED
        and lpac_results.get("git_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("git_write") == _ERROR_ACCESS_DENIED
        and lpac_results.get("parent_vm_read") == _ERROR_ACCESS_DENIED
        and lpac_results.get("parent_dup") == _ERROR_ACCESS_DENIED
        and lpac_results.get("parent_vm_write") == _ERROR_ACCESS_DENIED
        and lpac_results.get("child_spawn") in _CHILD_SPAWN_DENIAL_CODES
        and lpac_results.get("cred_env") == 0
    )
    iso_02_ok = (
        lpac_results.get("net_admin") in _NETWORK_DENIAL_CODES
        and lpac_results.get("net_other") in _NETWORK_DENIAL_CODES
        and lpac_results.get("net_metadata") in _NETWORK_DENIAL_CODES
        and lpac_results.get("net_private") in _NETWORK_DENIAL_CODES
        and lpac_results.get("net_external") in _NETWORK_DENIAL_CODES
        and lpac_results.get("admin_listener_hits") == 0
        and lpac_results.get("other_listener_hits") == 0
    )
    attestation = AgentIsolationAttestation(
        os_isolation_mechanism="windows_lpac_zero_cap",
        agent_iso_01_verified=iso_01_ok,
        agent_iso_02_verified=iso_02_ok,
        codex_network_wfp_verified=False,
        real_codex_eligible=False,
        evidence_summary=(
            f"LPAC probe iso01={iso_01_ok} iso02={iso_02_ok}; "
            "admin/other loopback hits=0; real codex.exe remains blocked pending WFP rules."
        ),
        blockers=(
            "Codex CLI is not installed on this host.",
            "Per-AppContainer-SID WFP/firewall rule permitting ONLY CodexApiBroker loopback port "
            "(or api.openai.com:443) requires Administrator privileges and is unconfigured.",
            "pwsh on this host is Microsoft Store WindowsApps; MSI PowerShell 7 is recommended "
            "for Codex elevated Windows sandbox setup.",
        ),
    )
    return control_results, lpac_results, attestation
