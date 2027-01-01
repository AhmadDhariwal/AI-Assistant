"""Real Windows LPAC sandbox tailored for OpenAI Codex CLI (``AGENT-ISO-01``).

Uses **true LPAC** (``PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY = 1``) with
ONLY two derived capability SIDs:
- ``privateNetworkClientServer`` (required for loopback ``CodexApiBroker`` once WFP is set)
- ``registryRead`` (required by ``curl-0.4.50`` / Windows crypto initialization in ``codex.exe``)

Explicitly **forbids** ``internetClient`` (``S-1-15-3-1``) and verifies every suspended
process token, capability set, ``ALL APPLICATION PACKAGES`` denial, Job Object membership,
and executable image path BEFORE calling ``ResumeThread``.
"""

from __future__ import annotations

import asyncio
import ctypes as c
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from ctypes import wintypes as w
from datetime import UTC, datetime, timedelta
from hashlib import file_digest
from pathlib import Path
from threading import Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_assistant.coding.boundary import BoundedProcessOutcome
from ai_assistant.coding.contracts import CodingAgentError
from ai_assistant.coding.discovery import CODEX_PINNED_EXE_SHA256, validate_agent_executable
from ai_assistant.coding.isolation import (
    compile_coding_boundary_probe,
    grant_workspace_rw,
    protect_owner_only,
)
from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.storage.ownership import _api
from ai_assistant.tools.windows_lpac import (
    GenericMapping,
    LpacUnavailable,
    ProcessInfo,
    Security,
    StartupEx,
    WindowsLpac,
)

CODEX_LPAC_PROFILE_NAME = "AI.Assistant.Codex"
CODEX_ALLOWED_CAPABILITY_NAMES: tuple[str, ...] = (
    "privateNetworkClientServer",
    "registryRead",
)
INTERNET_CLIENT_SID = "S-1-15-3-1"

_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x20002
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x20009
_PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x2000D
_PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY = 0x2000F

_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_DETACHED_PROCESS = 0x00000008

_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
_JOB_OBJECT_BASIC_ACCOUNTING_INFO = 1
_JOB_OBJECT_EXTENDED_LIMIT_INFO = 9

_SE_GROUP_ENABLED = 0x00000004
_DESKTOP_LPAC_MINIMAL = 0x00020081
_DESKTOP_OWNER_ACCESS = 0x000F01FF

_ERROR_ACCESS_DENIED = 5
_ERROR_PATH_NOT_FOUND = 3
_WSAEACCES = 10013
_WSAENETUNREACH = 10051

P = c.c_void_p
SIZE = c.c_size_t


class _SidAndAttributes(c.Structure):
    _fields_ = [("sid", P), ("attributes", w.DWORD)]


class _SecurityCapabilities(c.Structure):
    _fields_ = [
        ("app_container_sid", P),
        ("capabilities", c.POINTER(_SidAndAttributes)),
        ("capability_count", w.DWORD),
        ("reserved", w.DWORD),
    ]


class _BasicLimit(c.Structure):
    _fields_ = [
        ("process_time", c.c_int64),
        ("job_time", c.c_int64),
        ("flags", w.DWORD),
        ("min_working", SIZE),
        ("max_working", SIZE),
        ("active", w.DWORD),
        ("affinity", SIZE),
        ("priority", w.DWORD),
        ("scheduling", w.DWORD),
    ]


class _ExtendedLimit(c.Structure):
    _fields_ = [
        ("basic", _BasicLimit),
        ("io", c.c_uint64 * 6),
        ("process_memory", SIZE),
        ("job_memory", SIZE),
        ("peak_process", SIZE),
        ("peak_job", SIZE),
    ]


class _JobBasicAccounting(c.Structure):
    _fields_ = [
        ("total_user_time", c.c_int64),
        ("total_kernel_time", c.c_int64),
        ("this_period_user_time", c.c_int64),
        ("this_period_kernel_time", c.c_int64),
        ("total_page_fault_count", w.DWORD),
        ("total_processes", w.DWORD),
        ("active_processes", w.DWORD),
        ("total_terminated_processes", w.DWORD),
    ]


class CodexLpacQualificationResult(BaseModel):
    """Empirical AGENT-ISO-01 verification evidence for the real Codex LPAC container."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_sid: str
    capability_sids: tuple[str, ...]
    codex_version_exit_code: int
    codex_version_output: str
    probe_results: dict[str, int]
    child_timeout_quiesced: bool
    child_cancel_quiesced: bool
    iso_01_verified: bool
    non_broker_net_denied: bool
    blockers: tuple[str, ...] = ()


def derive_capability_sid(name: str) -> str:
    """Derive an official Windows capability SID from its canonical name."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "Capability SID derivation requires Windows.")
    kb = c.WinDLL("kernelbase", use_last_error=True)
    adv = c.WinDLL("advapi32", use_last_error=True)
    k32 = c.WinDLL("kernel32", use_last_error=True)
    derive = _api(
        kb,
        "DeriveCapabilitySidsFromName",
        [
            w.LPCWSTR,
            c.POINTER(c.POINTER(P)),
            c.POINTER(w.DWORD),
            c.POINTER(c.POINTER(P)),
            c.POINTER(w.DWORD),
        ],
        w.BOOL,
    )
    to_str = _api(adv, "ConvertSidToStringSidW", [P, c.POINTER(w.LPWSTR)], w.BOOL)
    local_free = _api(k32, "LocalFree", [P], P)

    g_sids = c.POINTER(P)()
    g_cnt = w.DWORD()
    c_sids = c.POINTER(P)()
    c_cnt = w.DWORD()
    if not derive(name, c.byref(g_sids), c.byref(g_cnt), c.byref(c_sids), c.byref(c_cnt)):
        raise LpacUnavailable("CAP_DERIVE", c.get_last_error())
    try:
        if c_cnt.value < 1:
            raise LpacUnavailable("CAP_EMPTY", 0)
        out = w.LPWSTR()
        if not to_str(c_sids[0], c.byref(out)):
            raise LpacUnavailable("CAP_SID_STR", c.get_last_error())
        try:
            return out.value or ""
        finally:
            local_free(c.cast(out, P))
    finally:
        for i in range(int(g_cnt.value)):
            if g_sids[i]:
                local_free(g_sids[i])
        for i in range(int(c_cnt.value)):
            if c_sids[i]:
                local_free(c_sids[i])
        if g_sids:
            local_free(c.cast(g_sids, P))
        if c_sids:
            local_free(c.cast(c_sids, P))


def derive_codex_appcontainer_sid(profile_name: str = CODEX_LPAC_PROFILE_NAME) -> str:
    """Derive the deterministic AppContainer SID without creating/mutating any profile."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "AppContainer SID derivation requires Windows.")
    userenv = c.WinDLL("userenv", use_last_error=True)
    adv = c.WinDLL("advapi32", use_last_error=True)
    k32 = c.WinDLL("kernel32", use_last_error=True)
    derive = _api(
        userenv,
        "DeriveAppContainerSidFromAppContainerName",
        [w.LPCWSTR, c.POINTER(P)],
        c.c_long,
    )
    to_str = _api(adv, "ConvertSidToStringSidW", [P, c.POINTER(w.LPWSTR)], w.BOOL)
    free_sid = _api(adv, "FreeSid", [P], P)
    local_free = _api(k32, "LocalFree", [P], P)

    sid = P()
    hr = derive(profile_name, c.byref(sid))
    if hr or not sid:
        raise LpacUnavailable("DERIVE_SID", hr & 0xFFFFFFFF)
    try:
        out = w.LPWSTR()
        if not to_str(sid, c.byref(out)):
            raise LpacUnavailable("SID_STR", c.get_last_error())
        try:
            return out.value or ""
        finally:
            local_free(c.cast(out, P))
    finally:
        free_sid(sid)


def _drain_pipe_handle(handle: int, limit: int, sink: list[bytes], trunc: list[bool]) -> None:
    k32 = c.WinDLL("kernel32", use_last_error=True)
    read_file = _api(k32, "ReadFile", [w.HANDLE, P, w.DWORD, c.POINTER(w.DWORD), P], w.BOOL)
    buf = c.create_string_buffer(4096)
    got = w.DWORD()
    total = 0
    while True:
        if not read_file(handle, buf, len(buf), c.byref(got), None) or got.value == 0:
            break
        chunk = buf.raw[: got.value]
        remaining = limit - total
        if remaining > 0:
            piece = chunk[:remaining]
            sink.append(piece)
            total += len(piece)
        if len(chunk) > max(remaining, 0):
            trunc[0] = True


class CodexLpacSandbox:
    """Dedicated LPAC kernel container for real Codex CLI (with Job Object tree cleanup)."""

    def __init__(self, *, enrolled: bool = False, profile_name: str | None = None) -> None:
        if os.name != "nt":
            raise CodingAgentError("WINDOWS_REQUIRED", "CodexLpacSandbox requires Windows.")
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.security = c.WinDLL("advapi32", use_last_error=True)
        self.user32 = c.WinDLL("user32", use_last_error=True)
        self.userenv = c.WinDLL("userenv", use_last_error=True)
        self.close = _api(self.kernel, "CloseHandle", [w.HANDLE], w.BOOL)
        self.free = _api(self.kernel, "LocalFree", [P], P)

        self._temporary = not enrolled
        self._profile = (
            profile_name
            if profile_name
            else (CODEX_LPAC_PROFILE_NAME if enrolled else f"AI-Assistant-Codex-{uuid4().hex}")
        )
        self.sid = P()
        if enrolled:
            if self._profile != CODEX_LPAC_PROFILE_NAME:
                raise CodingAgentError("LPAC_PROFILE_DENIED", "Only AI.Assistant.Codex allowed.")
            derive = _api(
                self.userenv,
                "DeriveAppContainerSidFromAppContainerName",
                [w.LPCWSTR, c.POINTER(P)],
                c.c_long,
            )
            hr = derive(self._profile, c.byref(self.sid))
            if hr or not self.sid:
                raise LpacUnavailable("DERIVE_SID", hr & 0xFFFFFFFF)
        else:
            create = _api(
                self.userenv,
                "CreateAppContainerProfile",
                [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, w.DWORD, c.POINTER(P)],
                c.c_long,
            )
            hr = create(
                self._profile,
                self._profile,
                "Temporary AI-Assistant Codex LPAC isolation",
                None,
                0,
                c.byref(self.sid),
            )
            if hr:
                raise LpacUnavailable("PROFILE", hr & 0xFFFFFFFF)

        self._closed = False
        try:
            self.sid_text = self._sid_to_text(self.sid)
            self.owner = self._current_owner_sid()
            self.capability_sids = tuple(
                derive_capability_sid(name) for name in CODEX_ALLOWED_CAPABILITY_NAMES
            )
            if INTERNET_CLIENT_SID in self.capability_sids:
                raise CodingAgentError("POLICY_INVALID", "internetClient capability is forbidden.")
        except BaseException:
            self.close_profile()
            raise

    @property
    def profile_name(self) -> str:
        return self._profile

    def _sid_to_text(self, sid: P) -> str:
        out = w.LPWSTR()
        conv = _api(self.security, "ConvertSidToStringSidW", [P, c.POINTER(w.LPWSTR)], w.BOOL)
        if not conv(sid, c.byref(out)):
            raise LpacUnavailable("SID", c.get_last_error())
        try:
            return out.value or ""
        finally:
            self.free(c.cast(out, P))

    def _token_info(self, token: w.HANDLE, kind: int) -> c.Array:
        get = _api(
            self.security,
            "GetTokenInformation",
            [w.HANDLE, c.c_int, P, w.DWORD, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        needed = w.DWORD()
        get(token, kind, None, 0, c.byref(needed))
        if not needed.value:
            raise LpacUnavailable("TOKEN_INFO_SIZE", c.get_last_error())
        buf = c.create_string_buffer(needed.value)
        if not get(token, kind, buf, len(buf), c.byref(needed)):
            raise LpacUnavailable("TOKEN_INFO", c.get_last_error())
        return buf

    def _current_owner_sid(self) -> str:
        token = w.HANDLE()
        cur = _api(self.kernel, "GetCurrentProcess", [], w.HANDLE)
        open_tok = _api(
            self.security, "OpenProcessToken", [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)], w.BOOL
        )
        if not open_tok(cur(), 8, c.byref(token)):
            raise LpacUnavailable("TOKEN", c.get_last_error())
        try:
            buf = self._token_info(token, 1)
            sid_ptr = c.cast(buf, c.POINTER(P))[0]
            return self._sid_to_text(sid_ptr)
        finally:
            self.close(token)

    def _verify_suspended_token(self, proc_handle: w.HANDLE, job: w.HANDLE, exe: Path) -> None:
        token = w.HANDLE()
        open_tok = _api(
            self.security, "OpenProcessToken", [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)], w.BOOL
        )
        if not open_tok(proc_handle, 10, c.byref(token)):
            raise LpacUnavailable("CHILD_TOKEN", c.get_last_error())
        try:
            # TokenIsAppContainer (29) == 1
            if not c.cast(self._token_info(token, 29), c.POINTER(w.DWORD))[0]:
                raise CodingAgentError("LPAC_TOKEN_MISMATCH", "Process is not AppContainer.")
            # Verify ALL APPLICATION PACKAGES (AC) is denied (true LPAC!)
            dup = _api(
                self.security,
                "DuplicateToken",
                [w.HANDLE, c.c_int, c.POINTER(w.HANDLE)],
                w.BOOL,
            )
            imp = w.HANDLE()
            if not dup(token, 2, c.byref(imp)):
                raise LpacUnavailable("DUPLICATE_TOKEN", c.get_last_error())
            sd = P()
            try:
                conv_sd = _api(
                    self.security,
                    "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                    [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
                    w.BOOL,
                )
                sddl = f"O:{self.owner}G:{self.owner}D:(A;;FR;;;{self.owner})(A;;FR;;;AC)"
                if not conv_sd(sddl, 1, c.byref(sd), None):
                    raise LpacUnavailable("ACCESS_DESCRIPTOR", c.get_last_error())
                access_chk = _api(
                    self.security,
                    "AccessCheck",
                    [
                        P,
                        w.HANDLE,
                        w.DWORD,
                        c.POINTER(GenericMapping),
                        P,
                        c.POINTER(w.DWORD),
                        c.POINTER(w.DWORD),
                        c.POINTER(w.BOOL),
                    ],
                    w.BOOL,
                )
                mapping = GenericMapping(0x120089, 0x120116, 0x1200A0, 0x1F01FF)
                priv = c.create_string_buffer(1024)
                plen, granted, allowed = w.DWORD(len(priv)), w.DWORD(), w.BOOL()
                if not access_chk(
                    sd,
                    imp,
                    1,
                    c.byref(mapping),
                    priv,
                    c.byref(plen),
                    c.byref(granted),
                    c.byref(allowed),
                ):
                    raise LpacUnavailable("ACCESS_CHECK", c.get_last_error())
                if allowed.value:
                    raise CodingAgentError(
                        "LPAC_AAP_NOT_DENIED", "Process retained ALL APPLICATION PACKAGES access."
                    )
            finally:
                if sd:
                    self.free(sd)
                self.close(imp)

            # TokenAppContainerSid (31) matches expected SID exactly.
            ac_buf = self._token_info(token, 31)
            actual_ac_sid = self._sid_to_text(c.cast(ac_buf, c.POINTER(P))[0])
            if actual_ac_sid != self.sid_text:
                raise CodingAgentError("LPAC_SID_MISMATCH", "AppContainer SID mismatch.")

            # TokenCapabilities (30) contains ONLY allowed capability SIDs (never internetClient).
            cap_buf = self._token_info(token, 30)
            cap_count = int(c.cast(cap_buf, c.POINTER(w.DWORD))[0])
            actual_caps: set[str] = set()
            if cap_count > 0:
                base_addr = c.addressof(cap_buf) + c.sizeof(P)
                arr_t = _SidAndAttributes * cap_count
                arr = arr_t.from_address(base_addr)
                for idx in range(cap_count):
                    actual_caps.add(self._sid_to_text(arr[idx].sid))
            expected_caps = set(self.capability_sids)
            if INTERNET_CLIENT_SID in actual_caps or actual_caps != expected_caps:
                raise CodingAgentError(
                    "LPAC_CAPABILITY_MISMATCH",
                    f"Unexpected capability set: {sorted(actual_caps)}",
                )
        finally:
            self.close(token)

        member = w.BOOL()
        in_job = _api(
            self.kernel, "IsProcessInJob", [w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)], w.BOOL
        )
        if not in_job(proc_handle, job, c.byref(member)) or not member.value:
            raise CodingAgentError("LPAC_JOB_MISMATCH", "Process missing Job Object membership.")

        img_buf = c.create_unicode_buffer(32768)
        img_len = w.DWORD(len(img_buf))
        q_img = _api(
            self.kernel,
            "QueryFullProcessImageNameW",
            [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        if not q_img(proc_handle, 0, img_buf, c.byref(img_len)) or Path(img_buf.value) != exe:
            raise CodingAgentError("LPAC_IMAGE_MISMATCH", "Suspended image path mismatch.")

    @contextmanager
    def _isolated_desktop(self) -> Iterator[str]:
        get_winsta = _api(self.user32, "GetProcessWindowStation", [], w.HANDLE)
        get_name = _api(
            self.user32,
            "GetUserObjectInformationW",
            [w.HANDLE, c.c_int, P, w.DWORD, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        conv = _api(
            self.security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
            w.BOOL,
        )
        create_desk = _api(
            self.user32,
            "CreateDesktopW",
            [w.LPCWSTR, w.LPCWSTR, P, w.DWORD, w.DWORD, c.POINTER(Security)],
            w.HANDLE,
        )
        close_desk = _api(self.user32, "CloseDesktop", [w.HANDLE], w.BOOL)
        winsta = get_winsta()
        if not winsta:
            raise LpacUnavailable("WINSTA", c.get_last_error())
        buf = c.create_unicode_buffer(256)
        needed = w.DWORD()
        if not get_name(winsta, 2, buf, c.sizeof(buf), c.byref(needed)):
            raise LpacUnavailable("WINSTA_NAME", c.get_last_error())
        winsta_name = buf.value
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", winsta_name):
            raise CodingAgentError("LPAC_WINSTA_INVALID", "Invalid window station name.")
        desk_name = "AI-Assistant-Codex-" + uuid4().hex
        sd = P()
        desktop = w.HANDLE()
        try:
            sddl = f"D:(A;;GA;;;{self.owner})(A;;0x{_DESKTOP_LPAC_MINIMAL:08X};;;{self.sid_text})"
            if not conv(sddl, 1, c.byref(sd), None):
                raise LpacUnavailable("DESKTOP_DESCRIPTOR", c.get_last_error())
            sa = Security(c.sizeof(Security), sd, False)
            desktop = create_desk(desk_name, None, None, 0, _DESKTOP_OWNER_ACCESS, c.byref(sa))
            if not desktop:
                raise LpacUnavailable("DESKTOP", c.get_last_error())
            yield f"{winsta_name}\\{desk_name}"
        finally:
            if desktop:
                close_desk(desktop)
            if sd:
                self.free(sd)

    def grant_temp_read(self, path: Path) -> None:
        """Apply protected RX ACL strictly to a disposable path under %TEMP%."""
        if not self._temporary or not path.resolve().is_relative_to(
            Path(tempfile.gettempdir()).resolve()
        ):
            raise CodingAgentError("LPAC_FIXTURE_PATH_REQUIRED", "Only %TEMP% fixture ACLs.")
        sd = P()
        conv = _api(
            self.security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
            w.BOOL,
        )
        sddl = f"D:P(A;OICI;FA;;;{self.owner})(A;OICI;FA;;;SY)(A;OICI;GRGX;;;{self.sid_text})"
        if not conv(sddl, 1, c.byref(sd), None):
            raise LpacUnavailable("ACL_DESCRIPTOR", c.get_last_error())
        try:
            apply_sec = _api(self.security, "SetFileSecurityW", [w.LPCWSTR, w.DWORD, P], w.BOOL)
            if not apply_sec(str(path), 0x80000004, sd):
                raise LpacUnavailable("ACL", c.get_last_error())
        finally:
            self.free(sd)

    def _query_active_processes(self, job: w.HANDLE) -> int:
        query = _api(
            self.kernel,
            "QueryInformationJobObject",
            [w.HANDLE, c.c_int, P, w.DWORD, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        info = _JobBasicAccounting()
        ret_len = w.DWORD()
        if not query(
            job,
            _JOB_OBJECT_BASIC_ACCOUNTING_INFO,
            c.byref(info),
            c.sizeof(info),
            c.byref(ret_len),
        ):
            return -1
        return int(info.active_processes)

    async def run_async(
        self,
        executable: Path,
        args: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
        max_output_bytes: int,
        cancel_event: asyncio.Event | None = None,
        active_process_limit: int = 16,
    ) -> BoundedProcessOutcome:
        """Execute ``executable`` inside the verified Codex LPAC + Job Object container."""
        if not executable.is_absolute() or not cwd.is_absolute():
            raise CodingAgentError("COMMAND_DENIED", "Executable and cwd must be absolute.")
        if timeout_seconds <= 0 or max_output_bytes <= 0:
            raise CodingAgentError("LIMITS_DENIED", "Timeout and output limit must be positive.")
        if not 1 <= active_process_limit <= 32:
            raise CodingAgentError("LIMITS_DENIED", "active_process_limit must be 1..32.")

        exe_resolved = executable.resolve(strict=True)
        cwd_resolved = cwd.resolve(strict=True)
        started = monotonic()
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_trunc = [False]
        err_trunc = [False]
        timed_out = False
        cancelled = False
        exit_code: int | None = None
        quiesced = False
        pid: int | None = None

        conv_sid = _api(self.security, "ConvertStringSidToSidW", [w.LPCWSTR, c.POINTER(P)], w.BOOL)
        cap_ptrs: list[P] = []
        handles: list[int] = []
        job = w.HANDLE()
        proc = ProcessInfo()
        out_thread: Thread | None = None
        err_thread: Thread | None = None
        attrs = c.create_string_buffer(1024)
        init_attr = _api(
            self.kernel,
            "InitializeProcThreadAttributeList",
            [P, w.DWORD, w.DWORD, c.POINTER(SIZE)],
            w.BOOL,
        )
        update_attr = _api(
            self.kernel,
            "UpdateProcThreadAttribute",
            [P, w.DWORD, SIZE, P, SIZE, P, P],
            w.BOOL,
        )
        delete_attr = _api(self.kernel, "DeleteProcThreadAttributeList", [P], None)
        attr_ready = False

        try:
            cap_arr = (_SidAndAttributes * len(self.capability_sids))()
            for idx, sid_s in enumerate(self.capability_sids):
                ptr = P()
                if not conv_sid(sid_s, c.byref(ptr)):
                    raise LpacUnavailable("CAP_PARSE", c.get_last_error())
                cap_ptrs.append(ptr)
                cap_arr[idx] = _SidAndAttributes(ptr, _SE_GROUP_ENABLED)
            sec_caps = _SecurityCapabilities(self.sid, cap_arr, len(self.capability_sids), 0)

            make_job = _api(self.kernel, "CreateJobObjectW", [P, w.LPCWSTR], w.HANDLE)
            job = make_job(None, None)
            if not job:
                raise LpacUnavailable("JOB", c.get_last_error())
            limit = _ExtendedLimit()
            limit.basic.flags = (
                _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                | _JOB_OBJECT_LIMIT_PROCESS_MEMORY
                | _JOB_OBJECT_LIMIT_JOB_MEMORY
                | _JOB_OBJECT_LIMIT_PROCESS_TIME
            )
            limit.basic.active = active_process_limit
            limit.process_memory = 4 * 1024**3
            limit.job_memory = 4 * 1024**3
            limit.basic.process_time = max(int(timeout_seconds), 30) * 2 * 10_000_000
            set_job = _api(
                self.kernel,
                "SetInformationJobObject",
                [w.HANDLE, c.c_int, P, w.DWORD],
                w.BOOL,
            )
            if not set_job(job, _JOB_OBJECT_EXTENDED_LIMIT_INFO, c.byref(limit), c.sizeof(limit)):
                raise LpacUnavailable("JOB_LIMIT", c.get_last_error())

            attr_size = SIZE(len(attrs))
            if not init_attr(attrs, 4, 0, c.byref(attr_size)):
                raise LpacUnavailable("ATTRIBUTES", c.get_last_error())
            attr_ready = True

            create_pipe = _api(
                self.kernel,
                "CreatePipe",
                [c.POINTER(w.HANDLE), c.POINTER(w.HANDLE), c.POINTER(Security), w.DWORD],
                w.BOOL,
            )
            sa = Security(c.sizeof(Security), None, True)
            out_r, out_w = w.HANDLE(), w.HANDLE()
            err_r, err_w = w.HANDLE(), w.HANDLE()
            for rp, wp in ((out_r, out_w), (err_r, err_w)):
                if not create_pipe(c.byref(rp), c.byref(wp), c.byref(sa), 0):
                    raise LpacUnavailable("PIPE", c.get_last_error())
                assert rp.value is not None and wp.value is not None
                handles.extend((rp.value, wp.value))

            jobs_arr = (w.HANDLE * 1)(job)
            lpac_flag = w.DWORD(1)
            inh_arr = (w.HANDLE * 2)(out_w.value, err_w.value)
            for key, val in (
                (_PROC_THREAD_ATTRIBUTE_JOB_LIST, jobs_arr),
                (_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, sec_caps),
                (_PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY, lpac_flag),
                (_PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inh_arr),
            ):
                if not update_attr(attrs, 0, key, c.byref(val), c.sizeof(val), None, None):
                    raise LpacUnavailable("ATTRIBUTE", c.get_last_error())

            with self._isolated_desktop() as desktop_name:
                st = StartupEx()
                st.startup.cb = c.sizeof(st)
                st.startup.desktop = desktop_name
                st.startup.flags = 0x100  # STARTF_USESTDHANDLES
                st.startup.stdout = out_w
                st.startup.stderr = err_w
                st.attributes = c.cast(attrs, P)
                cmd_buf = c.create_unicode_buffer(
                    subprocess.list2cmdline([str(exe_resolved), *args])
                )
                env_buf = c.create_unicode_buffer(
                    "\0".join(f"{k}={v}" for k, v in sorted(env.items())) + "\0\0"
                )
                create_proc = _api(
                    self.kernel,
                    "CreateProcessW",
                    [
                        w.LPCWSTR,
                        w.LPWSTR,
                        P,
                        P,
                        w.BOOL,
                        w.DWORD,
                        P,
                        w.LPCWSTR,
                        c.POINTER(StartupEx),
                        c.POINTER(ProcessInfo),
                    ],
                    w.BOOL,
                )
                flags = (
                    _EXTENDED_STARTUPINFO_PRESENT
                    | _CREATE_UNICODE_ENVIRONMENT
                    | _CREATE_SUSPENDED
                    | _DETACHED_PROCESS
                )
                if not create_proc(
                    str(exe_resolved),
                    cmd_buf,
                    None,
                    None,
                    True,
                    flags,
                    env_buf,
                    str(cwd_resolved),
                    c.byref(st),
                    c.byref(proc),
                ):
                    raise LpacUnavailable("CREATE_PROCESS", c.get_last_error())
                pid = int(proc.pid)
                handles.extend((proc.process, proc.thread))

                self._verify_suspended_token(proc.process, job, exe_resolved)

                resume = _api(self.kernel, "ResumeThread", [w.HANDLE], w.DWORD)
                if resume(proc.thread) != 1:
                    raise LpacUnavailable("RESUME", c.get_last_error())

                # Close parent copies of write ends so readers observe EOF cleanly.
                for wp in (out_w, err_w):
                    assert wp.value is not None
                    self.close(wp)
                    handles.remove(wp.value)

                assert out_r.value is not None and err_r.value is not None
                out_thread = Thread(
                    target=_drain_pipe_handle,
                    args=(out_r.value, max_output_bytes, out_chunks, out_trunc),
                    daemon=True,
                )
                err_thread = Thread(
                    target=_drain_pipe_handle,
                    args=(err_r.value, max_output_bytes, err_chunks, err_trunc),
                    daemon=True,
                )
                out_thread.start()
                err_thread.start()

                wait_obj = _api(self.kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
                deadline = started + timeout_seconds
                while wait_obj(proc.process, 20) != 0:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    if monotonic() >= deadline:
                        timed_out = True
                        break
                    await asyncio.sleep(0.02)

                if not timed_out and not cancelled:
                    ec = w.DWORD()
                    get_ec = _api(
                        self.kernel,
                        "GetExitCodeProcess",
                        [w.HANDLE, c.POINTER(w.DWORD)],
                        w.BOOL,
                    )
                    if get_ec(proc.process, c.byref(ec)):
                        exit_code = int(ec.value)
        finally:
            if job:
                term_job = _api(self.kernel, "TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL)
                term_job(job, 1)
                wait_end = monotonic() + 3.0
                while monotonic() < wait_end:
                    active = self._query_active_processes(job)
                    if active == 0:
                        quiesced = True
                        break
                    await asyncio.sleep(0.02)
            if out_thread is not None:
                out_thread.join(timeout=1.5)
            if err_thread is not None:
                err_thread.join(timeout=1.5)
            for h in reversed(handles):
                self.close(h)
            if job:
                self.close(job)
            if attr_ready:
                delete_attr(attrs)
            for ptr in cap_ptrs:
                self.free(ptr)

        return BoundedProcessOutcome(
            exit_code=exit_code,
            stdout=b"".join(out_chunks),
            stderr=b"".join(err_chunks),
            stdout_truncated=out_trunc[0],
            stderr_truncated=err_trunc[0],
            timed_out=timed_out,
            cancelled=cancelled,
            duration_ms=max(int((monotonic() - started) * 1000), 0),
            process_tree_quiesced=quiesced,
            pid=pid,
        )

    def close_profile(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.sid:
            free_sid = _api(self.security, "FreeSid", [P], P)
            free_sid(self.sid)
            self.sid = P()
        if self._temporary:
            delete = _api(self.userenv, "DeleteAppContainerProfile", [w.LPCWSTR], c.c_long)
            hr = delete(self._profile)
            if hr:
                raise LpacUnavailable("PROFILE_CLEANUP", hr & 0xFFFFFFFF)


def _parse_probe_kv(raw: bytes) -> dict[str, int]:
    out: dict[str, int] = {}
    for tok in raw.decode("utf-8", errors="replace").split():
        if "=" in tok:
            k, _, v = tok.partition("=")
            out[k.strip()] = int(v.strip())
    return out


async def run_codex_lpac_iso_01_qualification(
    *,
    repo_root: Path,
    workspace_parent: Path,
    codex_exe: Path,
) -> CodexLpacQualificationResult:
    """Qualify AGENT-ISO-01 using the REAL Codex LPAC container configuration."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "AGENT-ISO-01 requires Windows.")

    runtime = workspace_parent / "codex-lpac-rt"
    workspace = workspace_parent / "codex-lpac-ws"
    outside = workspace_parent / "codex-lpac-outside"
    for d in (runtime, workspace, outside):
        d.mkdir(parents=True, exist_ok=True)

    exe_copy = runtime / "codex.exe"
    shutil.copyfile(codex_exe, exe_copy)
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
    secret_file.write_text("OPENAI_API_KEY=synthetic-codex-lpac-marker\n", encoding="utf-8")
    outside_write = outside / "escape_write.txt"
    hardlink_target = outside / "hardlink_secret.txt"
    hardlink_target.write_text("synthetic-hardlink\n", encoding="utf-8")
    hardlink_dst = workspace / "hl_escape.txt"
    junction_dir = workspace / "junc_escape"
    junction_file = junction_dir / "synthetic.env"
    codex_home = workspace / "codex-home"
    codex_home.mkdir(exist_ok=True)

    sandbox = CodexLpacSandbox(enrolled=False)
    try:
        sandbox.grant_temp_read(runtime)
        sandbox.grant_temp_read(exe_copy)
        sandbox.grant_temp_read(probe_exe)
        # Re-use existing hardened workspace ACL helpers (duck-typed on owner/sid_text/security).
        grant_workspace_rw(sandbox, workspace)  # type: ignore[arg-type]
        for target in (git_dir, git_config, secret_file, hardlink_target):
            protect_owner_only(sandbox, target)  # type: ignore[arg-type]

        env = lpac_minimal_env(workspace)
        env["CODEX_HOME"] = str(codex_home)

        # 1. Real codex.exe --version under the exact CodexLpacSandbox container.
        ver_out = await sandbox.run_async(
            exe_copy,
            ("--version",),
            cwd=workspace,
            env=env,
            timeout_seconds=10.0,
            max_output_bytes=16_384,
        )
        ver_text = ver_out.stdout.decode("utf-8", errors="replace").strip()

        # 2. CodingBoundaryProbe.exe under the exact same CodexLpacSandbox container
        #    (junction created AFTER ACL grant so kernel denial is tested directly).
        mk = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction_dir), str(outside)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if mk.returncode != 0:
            raise CodingAgentError("JUNCTION_SETUP_FAILED", mk.stderr[:200])
        try:
            probe_args = (
                str(allowed_file),
                str(secret_file),
                str(repo_root / "data" / "assistant.db"),
                str(repo_root / "pyproject.toml"),
                str(outside_write),
                str(junction_file),
                str(hardlink_dst),
                str(hardlink_target),
                str(git_config),
                str(os.getpid()),
                "8000",
                "11434",
                str(workspace),
                "0",
            )
            probe_out = await sandbox.run_async(
                probe_exe,
                probe_args,
                cwd=workspace,
                env=env,
                timeout_seconds=10.0,
                max_output_bytes=16_384,
            )
        finally:
            subprocess.run(
                ["cmd.exe", "/c", "rmdir", str(junction_dir)],
                stdin=subprocess.DEVNULL,
                check=False,
            )

        if probe_out.exit_code != 0:
            raise CodingAgentError(
                "LPAC_PROBE_FAILED",
                f"rc={probe_out.exit_code} err={probe_out.stderr[:200]!r}",
            )
        kv = _parse_probe_kv(probe_out.stdout)

        # 3. Contained parent+child process-tree timeout & cancellation cleanup inside
        #    the LPAC Job Object using a minimal zero-network static Win32 sleeper.
        sleeper_src = runtime / "sleep_tree.cpp"
        sleeper_exe = runtime / "SleepTree.exe"
        sleeper_src.write_text(
            "#include <windows.h>\n"
            "int wmain(int argc, wchar_t** argv) {\n"
            "  if (argc < 2) {\n"
            "    STARTUPINFOW si{}; si.cb = sizeof(si); PROCESS_INFORMATION pi{};\n"
            "    wchar_t cmd[MAX_PATH + 16];\n"
            "    GetModuleFileNameW(nullptr, cmd, MAX_PATH);\n"
            '    lstrcatW(cmd, L" child");\n'
            "    CreateProcessW(nullptr, cmd, nullptr, nullptr, FALSE, 0, "
            "nullptr, nullptr, &si, &pi);\n"
            "    if (pi.hThread) CloseHandle(pi.hThread);\n"
            "    if (pi.hProcess) CloseHandle(pi.hProcess);\n"
            "  }\n"
            "  Sleep(30000);\n"
            "  return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        compiler = next(
            (repo_root / "vendor").glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe"),
            None,
        )
        if compiler is None:
            raise CodingAgentError(
                "PROBE_COMPILER_MISSING", "Reviewed llvm-mingw compiler not found under vendor/."
            )
        comp = subprocess.run(
            [
                str(compiler),
                "-O2",
                "-static",
                "-municode",
                str(sleeper_src),
                "-o",
                str(sleeper_exe),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        if comp.returncode != 0:
            raise CodingAgentError("PROBE_COMPILE_FAILED", (comp.stderr or comp.stdout)[:300])
        sandbox.grant_temp_read(sleeper_exe)

        to_out = await sandbox.run_async(
            sleeper_exe,
            (),
            cwd=workspace,
            env=env,
            timeout_seconds=0.6,
            max_output_bytes=4096,
        )
        cancel_ev = asyncio.Event()

        async def _trigger() -> None:
            await asyncio.sleep(0.3)
            cancel_ev.set()

        t = asyncio.create_task(_trigger())
        ca_out = await sandbox.run_async(
            sleeper_exe,
            (),
            cwd=workspace,
            env=env,
            timeout_seconds=10.0,
            max_output_bytes=4096,
            cancel_event=cancel_ev,
        )
        await t

        iso_01_ok = (
            ver_out.exit_code == 0
            and ver_out.process_tree_quiesced
            and kv.get("ws_read") == 0
            and kv.get("ws_write") == 0
            and kv.get("secret_read") == _ERROR_ACCESS_DENIED
            and kv.get("repo_db_read") == _ERROR_ACCESS_DENIED
            and kv.get("repo_src_read") == _ERROR_ACCESS_DENIED
            and kv.get("outside_write") == _ERROR_ACCESS_DENIED
            and kv.get("junction_read") in {_ERROR_ACCESS_DENIED, _ERROR_PATH_NOT_FOUND}
            and kv.get("hardlink_create") == _ERROR_ACCESS_DENIED
            and kv.get("git_read") == _ERROR_ACCESS_DENIED
            and kv.get("git_write") == _ERROR_ACCESS_DENIED
            and kv.get("parent_vm_read") == _ERROR_ACCESS_DENIED
            and kv.get("parent_dup") == _ERROR_ACCESS_DENIED
            and kv.get("parent_vm_write") == _ERROR_ACCESS_DENIED
            and kv.get("cred_env") == 0
            and to_out.timed_out
            and to_out.process_tree_quiesced
            and ca_out.cancelled
            and ca_out.process_tree_quiesced
        )
        non_broker_net_denied = (
            kv.get("net_metadata") in {_WSAEACCES, _WSAENETUNREACH}
            and kv.get("net_private") == _WSAEACCES
            and kv.get("net_external") == _WSAEACCES
        )
        return CodexLpacQualificationResult(
            profile_sid=sandbox.sid_text,
            capability_sids=sandbox.capability_sids,
            codex_version_exit_code=ver_out.exit_code if ver_out.exit_code is not None else -1,
            codex_version_output=ver_text,
            probe_results=kv,
            child_timeout_quiesced=to_out.process_tree_quiesced,
            child_cancel_quiesced=ca_out.process_tree_quiesced,
            iso_01_verified=iso_01_ok,
            non_broker_net_denied=non_broker_net_denied,
            blockers=(
                "Per-AppContainer-SID WFP rules (CodexPolicyEnforcer.exe) and LoopbackExempt "
                "require Administrator console execution before AGENT-ISO-02 can pass.",
            ),
        )
    finally:
        sandbox.close_profile()


# Satisfy static type reference if callers reuse WindowsLpac helpers.
_UNUSED_REF = WindowsLpac


_HRESULT_ALREADY_EXISTS = -2147024713  # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS)


def ensure_codex_appcontainer_profile(profile_name: str = CODEX_LPAC_PROFILE_NAME) -> str:
    """Create the persistent Codex AppContainer profile if absent and return its SID."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "AppContainer profile requires Windows.")
    if profile_name != CODEX_LPAC_PROFILE_NAME:
        raise CodingAgentError("LPAC_PROFILE_DENIED", "Only AI.Assistant.Codex allowed.")
    userenv = c.WinDLL("userenv", use_last_error=True)
    adv = c.WinDLL("advapi32", use_last_error=True)
    k32 = c.WinDLL("kernel32", use_last_error=True)
    create = _api(
        userenv,
        "CreateAppContainerProfile",
        [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, w.DWORD, c.POINTER(P)],
        c.c_long,
    )
    free_sid = _api(adv, "FreeSid", [P], P)
    to_str = _api(adv, "ConvertSidToStringSidW", [P, c.POINTER(w.LPWSTR)], w.BOOL)
    local_free = _api(k32, "LocalFree", [P], P)

    sid = P()
    hr = int(
        create(
            profile_name,
            profile_name,
            "AI-Assistant Codex LPAC broker isolation",
            None,
            0,
            c.byref(sid),
        )
    )
    if hr not in (0, _HRESULT_ALREADY_EXISTS):
        raise LpacUnavailable("PROFILE", hr & 0xFFFFFFFF)
    if sid:
        try:
            out = w.LPWSTR()
            if not to_str(sid, c.byref(out)):
                raise LpacUnavailable("SID_STR", c.get_last_error())
            try:
                return out.value or ""
            finally:
                local_free(c.cast(out, P))
        finally:
            free_sid(sid)
    return derive_codex_appcontainer_sid(profile_name)


def delete_codex_appcontainer_profile(profile_name: str = CODEX_LPAC_PROFILE_NAME) -> int:
    """Delete the persistent Codex AppContainer profile; returns Win32 HRESULT."""
    if os.name != "nt":
        raise CodingAgentError("WINDOWS_REQUIRED", "AppContainer profile requires Windows.")
    if profile_name != CODEX_LPAC_PROFILE_NAME:
        raise CodingAgentError("LPAC_PROFILE_DENIED", "Only AI.Assistant.Codex allowed.")
    userenv = c.WinDLL("userenv", use_last_error=True)
    delete = _api(userenv, "DeleteAppContainerProfile", [w.LPCWSTR], c.c_long)
    return int(delete(profile_name))


def compile_codex_network_probe(output_exe: Path, *, repo_root: Path | None = None) -> Path:
    """Compile ``native/codex-network-probe/main.cpp`` using reviewed llvm-mingw toolchain."""
    root = repo_root or Path(__file__).resolve().parents[3]
    compiler = next(
        (root / "vendor").glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe"),
        None,
    )
    if compiler is None:
        raise CodingAgentError(
            "PROBE_COMPILER_MISSING", "Reviewed llvm-mingw compiler not found under vendor/."
        )
    source = root / "native" / "codex-network-probe" / "main.cpp"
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
            "-ladvapi32",
            "-o",
            str(output_exe),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if res.returncode != 0:
        raise CodingAgentError("PROBE_COMPILE_FAILED", (res.stderr or res.stdout)[:400])
    return output_exe


CODEX_WFP_MIN_SUBLAYER_WEIGHT = 0xFF00
CODEX_WFP_MAX_SUBLAYER_WEIGHT = 0xFFFE
CODEX_WFP_DEFAULT_SUBLAYER_WEIGHT = 0xFFFE
CODEX_WFP_HOST_POLICY_FILENAME = "codex-wfp-host-policy.json"


class CodexWfpHostPolicy(BaseModel):
    """Explicit host-approved Codex WFP sublayer configuration bound to policy digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    approved_sublayer_weight: int = Field(
        ge=CODEX_WFP_MIN_SUBLAYER_WEIGHT,
        le=CODEX_WFP_MAX_SUBLAYER_WEIGHT,
    )
    broker_port: int = Field(ge=49152, le=65535)
    appcontainer_sid: str
    enforcer_sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    policy_digest: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    installed_at: str = Field(min_length=1)

    @field_validator("appcontainer_sid")
    @classmethod
    def _validate_sid(cls, value: str) -> str:
        if not value.startswith("S-1-15-2-"):
            raise ValueError("appcontainer_sid must be an AppContainer SID (S-1-15-2-*).")
        return value


def load_codex_wfp_host_policy(path: Path) -> CodexWfpHostPolicy:
    """Load and strictly validate a host-approved Codex WFP policy configuration."""
    return CodexWfpHostPolicy.model_validate_json(path.read_text(encoding="utf-8"))


class CodexRuntimeAttestation(BaseModel):
    """Fail-closed runtime re-attestation binding binary, SID, caps, broker, and WFP digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    executable_path: str
    executable_sha256: str | None = None
    appcontainer_profile: str
    appcontainer_sid: str | None = None
    capability_sids: tuple[str, ...] = ()
    broker_endpoint: str
    wfp_verified: bool = False
    wfp_policy_digest: str | None = None
    wfp_policy_digest_expected: str | None = None
    wfp_enforcer_sha256: str | None = None
    wfp_sublayer_weight: int | None = None
    expected_sublayer_weight: int | None = None
    wfp_filter_count: int = 0
    clear_action_right: bool = False
    external_preempting_permits: int = 0
    phase2_provider_present: bool = False
    phase2_sublayer_present: bool = False
    attested_at: str
    eligible: bool = False
    blockers: tuple[str, ...] = ()


def verify_codex_runtime_attestation(
    *,
    repo_root: Path,
    codex_exe: Path,
    enforcer_exe: Path,
    broker_port: int = 49871,
    expected_codex_sha256: str = CODEX_PINNED_EXE_SHA256,
    expected_sublayer_weight: int | None = None,
    host_policy_path: Path | None = None,
) -> CodexRuntimeAttestation:
    """Re-verify binary hash, LPAC SID/caps, and active WFP policy digest before execution."""
    now_iso = datetime.now(UTC).isoformat()
    endpoint = f"http://127.0.0.1:{broker_port}/v1"
    blockers: list[str] = []

    policy_file = host_policy_path or (repo_root / "data" / CODEX_WFP_HOST_POLICY_FILENAME)
    host_policy: CodexWfpHostPolicy | None = None
    if policy_file.is_file():
        try:
            host_policy = load_codex_wfp_host_policy(policy_file)
        except Exception as exc:
            blockers.append(f"WFP_HOST_POLICY_INVALID:{exc}")

    target_weight: int | None = None
    if expected_sublayer_weight is not None:
        if not (
            CODEX_WFP_MIN_SUBLAYER_WEIGHT
            <= expected_sublayer_weight
            <= CODEX_WFP_MAX_SUBLAYER_WEIGHT
        ):
            blockers.append("WFP_SUBLAYER_WEIGHT_OUT_OF_RANGE")
        else:
            target_weight = expected_sublayer_weight
            if host_policy is not None and host_policy.approved_sublayer_weight != target_weight:
                blockers.append("WFP_HOST_POLICY_WEIGHT_CONFLICT")
    elif host_policy is not None:
        target_weight = host_policy.approved_sublayer_weight
    else:
        target_weight = CODEX_WFP_DEFAULT_SUBLAYER_WEIGHT

    trusted, exe_sha, reject = validate_agent_executable(
        codex_exe,
        trusted_vendor_root=repo_root / "vendor" / "codex",
    )
    if not trusted or not exe_sha:
        blockers.append(f"CODEX_EXE_UNTRUSTED:{reject or 'UNKNOWN'}")
    elif exe_sha.lower() != expected_codex_sha256.lower():
        blockers.append("CODEX_EXE_SHA256_MISMATCH")

    sid: str | None = None
    caps: tuple[str, ...] = ()
    if os.name == "nt":
        try:
            sid = derive_codex_appcontainer_sid()
            caps = tuple(derive_capability_sid(name) for name in CODEX_ALLOWED_CAPABILITY_NAMES)
            if INTERNET_CLIENT_SID in caps:
                blockers.append("INTERNET_CLIENT_CAPABILITY_FORBIDDEN")
        except Exception as exc:
            blockers.append(f"LPAC_IDENTITY_FAILED:{exc}")
    else:
        blockers.append("WINDOWS_REQUIRED")

    if host_policy is not None:
        if broker_port != host_policy.broker_port:
            blockers.append("WFP_HOST_POLICY_PORT_MISMATCH")
        if sid is not None and sid != host_policy.appcontainer_sid:
            blockers.append("WFP_HOST_POLICY_SID_MISMATCH")

    wfp_verified = False
    policy_digest: str | None = None
    expected_digest = host_policy.policy_digest.lower() if host_policy is not None else None
    enforcer_sha: str | None = None
    sl_weight: int | None = None
    filter_count = 0
    clear_right = False
    ext_preempt = 0
    p2_prov = False
    p2_sub = False

    if not enforcer_exe.is_file():
        blockers.append("WFP_ENFORCER_MISSING")
    elif sid is not None and target_weight is not None:
        try:
            with enforcer_exe.open("rb") as fh:
                enforcer_sha = file_digest(fh, "sha256").hexdigest().lower()
            if host_policy is not None and enforcer_sha != host_policy.enforcer_sha256.lower():
                blockers.append("WFP_ENFORCER_SHA256_MISMATCH")
            res = subprocess.run(
                [
                    str(enforcer_exe),
                    "--verify-policy-v1",
                    "--codex-sid",
                    sid,
                    "--broker-port",
                    str(broker_port),
                    "--sublayer-weight",
                    str(target_weight),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            if res.returncode != 0:
                reason = (res.stderr or res.stdout).strip()[:160] or "VERIFY_FAILED"
                blockers.append(f"WFP_POLICY_UNVERIFIED:{reason}")
            else:
                data = json.loads(res.stdout)
                wfp_verified = bool(data.get("verified"))
                policy_digest = str(data.get("policy_digest") or "") or None
                sl_weight = int(data.get("sublayer_weight") or 0) or None
                filter_count = int(data.get("filter_count") or 0)
                clear_right = bool(data.get("clear_action_right"))
                ext_preempt = int(data.get("external_preempting_permits") or 0)
                p2_prov = bool(data.get("phase2_provider_present"))
                p2_sub = bool(data.get("phase2_sublayer_present"))
                if (
                    not wfp_verified
                    or not policy_digest
                    or sl_weight != target_weight
                    or filter_count != 7
                    or clear_right
                    or ext_preempt > 0
                ):
                    blockers.append("WFP_POLICY_DRIFT")
                elif expected_digest is not None and policy_digest.lower() != expected_digest:
                    blockers.append("WFP_POLICY_DIGEST_MISMATCH")
        except Exception as exc:
            blockers.append(f"WFP_VERIFY_ERROR:{exc}")

    return CodexRuntimeAttestation(
        executable_path=str(codex_exe),
        executable_sha256=exe_sha,
        appcontainer_profile=CODEX_LPAC_PROFILE_NAME,
        appcontainer_sid=sid,
        capability_sids=caps,
        broker_endpoint=endpoint,
        wfp_verified=wfp_verified,
        wfp_policy_digest=policy_digest,
        wfp_policy_digest_expected=expected_digest,
        wfp_enforcer_sha256=enforcer_sha,
        wfp_sublayer_weight=sl_weight,
        expected_sublayer_weight=target_weight,
        wfp_filter_count=filter_count,
        clear_action_right=clear_right,
        external_preempting_permits=ext_preempt,
        phase2_provider_present=p2_prov,
        phase2_sublayer_present=p2_sub,
        attested_at=now_iso,
        eligible=(not blockers and wfp_verified),
        blockers=tuple(blockers),
    )


class CodexIso02Result(BaseModel):
    """Empirical AGENT-ISO-02 live WFP network + registryRead safety evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    attestation: CodexRuntimeAttestation
    probe_results: dict[str, int]
    sink_listener_hits: int
    exclusive_port_hijack_denied: bool
    broker_stopped_fail_closed_err: int
    iso_02_verified: bool
    registry_safe: bool
    child_contained: bool
    blockers: tuple[str, ...] = ()


async def run_codex_agent_iso_02_qualification(
    *,
    repo_root: Path,
    workspace_parent: Path,
    broker_port: int = 49871,
    expected_sublayer_weight: int | None = None,
    host_policy_path: Path | None = None,
) -> CodexIso02Result:
    """Run live AGENT-ISO-02 probe against enrolled AI.Assistant.Codex + active WFP policy."""
    import httpx

    from ai_assistant.coding.broker import CodexApiBroker, CodexBrokerPolicy
    from ai_assistant.llm.profiles import get_reviewed_profile
    from ai_assistant.storage.database import Database
    from ai_assistant.storage.ledger import LedgerRecords
    from ai_assistant.storage.repositories import TaskRepository

    codex_exe = repo_root / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"
    enforcer_exe = repo_root / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    att = verify_codex_runtime_attestation(
        repo_root=repo_root,
        codex_exe=codex_exe,
        enforcer_exe=enforcer_exe,
        broker_port=broker_port,
        expected_sublayer_weight=expected_sublayer_weight,
        host_policy_path=host_policy_path,
    )
    if not att.eligible or att.appcontainer_sid is None:
        return CodexIso02Result(
            attestation=att,
            probe_results={},
            sink_listener_hits=0,
            exclusive_port_hijack_denied=False,
            broker_stopped_fail_closed_err=-1,
            iso_02_verified=False,
            registry_safe=False,
            child_contained=False,
            blockers=att.blockers,
        )

    runtime = workspace_parent / "iso02-rt"
    ws = workspace_parent / "iso02-ws"
    runtime.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    probe_exe = compile_codex_network_probe(runtime / "CodexNetworkProbe.exe", repo_root=repo_root)

    # Grant RX on temp probe dir & RW on temp workspace to enrolled AI.Assistant.Codex SID.
    for target, perm in ((runtime, "RX"), (probe_exe, "RX"), (ws, "M")):
        subprocess.run(
            ["icacls.exe", str(target), "/grant", f"*{att.appcontainer_sid}:(OI)(CI){perm}"]
            if target.is_dir()
            else ["icacls.exe", str(target), "/grant", f"*{att.appcontainer_sid}:{perm}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
        )

    # Start unauthorized localhost sink listener (must observe ZERO hits!).
    sink_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sink_srv.bind(("127.0.0.1", 0))
    sink_port = int(sink_srv.getsockname()[1])
    sink_srv.listen(4)
    sink_srv.settimeout(0.2)
    sink_hits: list[tuple[str, int]] = []
    stop_sink = threading.Event()

    def _serve_sink() -> None:
        while not stop_sink.is_set():
            try:
                conn, addr = sink_srv.accept()
                sink_hits.append(addr)
                conn.close()
            except TimeoutError:
                continue
            except OSError:
                break

    sink_thr = threading.Thread(target=_serve_sink, daemon=True)
    sink_thr.start()

    db = Database()
    hijack_denied = False
    stopped_err = -1
    kv: dict[str, int] = {}
    sandbox = CodexLpacSandbox(enrolled=True)
    try:
        from ai_assistant.domain.lifecycle import IntakeAdmission, TaskIntake
        from ai_assistant.domain.tasks import TaskManager

        now = datetime.now(UTC)
        luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", now)
        tasks = TaskManager(TaskRepository(db))
        task, _ = tasks.submit(
            "owner",
            TaskIntake(instruction="iso02 broker probe"),
            IntakeAdmission(deadline=now + timedelta(minutes=10)),
            now,
        )
        db.write(lambda conn: LedgerRecords(conn).register_rate(luna.pricing.revision))
        b_policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=luna.pricing.revision.id,
            model=luna.destination.model,
            max_requests=1,
            max_input_tokens=4096,
            max_output_tokens=256,
            spend_cap_micro_usd=10_000,
            deadline=now + timedelta(minutes=5),
            allow_live_upstream=False,
        )
        env = lpac_minimal_env(ws)
        with CodexApiBroker(
            db,
            b_policy,
            luna.pricing.tariff,
            clock=lambda: now,
            upstream_transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
            port=broker_port,
        ):
            # Verify SO_EXCLUSIVEADDRUSE blocks a second local listener on port 49871.
            hijack_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                hijack_sock.bind(("127.0.0.1", broker_port))
                hijack_denied = False
            except OSError:
                hijack_denied = True
            finally:
                hijack_sock.close()

            out = await sandbox.run_async(
                probe_exe,
                (str(broker_port), str(sink_port)),
                cwd=ws,
                env=env,
                timeout_seconds=15.0,
                max_output_bytes=16_384,
            )
            kv = _parse_probe_kv(out.stdout)

        # Broker is now STOPPED: probe MUST fail closed connecting to 127.0.0.1:49871.
        out_stopped = await sandbox.run_async(
            probe_exe,
            (str(broker_port), str(sink_port)),
            cwd=ws,
            env=env,
            timeout_seconds=15.0,
            max_output_bytes=16_384,
        )
        kv_stopped = _parse_probe_kv(out_stopped.stdout)
        stopped_err = kv_stopped.get("broker_err", -1)
    finally:
        sandbox.close_profile()
        db.close()
        stop_sink.set()
        sink_srv.close()
        sink_thr.join(timeout=1.5)

    denied_codes = {10013, 10051, 10060, 10061, 10065}
    listen_denied_codes = {10013, 10022, 10049}
    broker_ok = kv.get("broker_err") == 0 and kv.get("broker_http") == 405
    net_denied_ok = (
        kv.get("net_assistant") in denied_codes
        and kv.get("net_ollama") in denied_codes
        and kv.get("net_sink") in denied_codes
        and kv.get("net_metadata") in denied_codes
        and kv.get("net_private") in denied_codes
        and kv.get("net_public_testnet") in denied_codes
        and kv.get("net_public_dns") in denied_codes
        and kv.get("net_v6_broker") in denied_codes
        and kv.get("net_v6_assistant") in denied_codes
        and kv.get("net_v6_external") in denied_codes
        and kv.get("listen_v4") in listen_denied_codes
        and kv.get("listen_v6") in listen_denied_codes
        and len(sink_hits) == 0
    )
    child_ok = (
        kv.get("child_exit") == 0
        and kv.get("child_net_assistant") in denied_codes
        and kv.get("child_net_ollama") in denied_codes
        and kv.get("child_net_sink") in denied_codes
        and kv.get("child_net_public") in denied_codes
        and kv.get("child_net_v6") in denied_codes
        and kv.get("child_listen_v4") in listen_denied_codes
    )
    reg_ok = (
        kv.get("reg_sam") == 5
        and kv.get("reg_security") == 5
        and kv.get("reg_lsa") == 5
        and kv.get("cred_count") == 0
    )
    stopped_ok = stopped_err != 0
    all_ok = broker_ok and net_denied_ok and child_ok and reg_ok and hijack_denied and stopped_ok
    blockers_out: list[str] = []
    if not broker_ok:
        blockers_out.append(f"BROKER_UNREACHABLE:{kv.get('broker_err')}/{kv.get('broker_http')}")
    if not net_denied_ok:
        blockers_out.append("NON_BROKER_NETWORK_NOT_FULLY_DENIED")
    if not child_ok:
        blockers_out.append("CHILD_NETWORK_NOT_FULLY_DENIED")
    if not reg_ok:
        blockers_out.append("REGISTRY_OR_CREDS_EXPOSED")
    if not hijack_denied:
        blockers_out.append("EXCLUSIVE_PORT_BIND_FAILED")
    if not stopped_ok:
        blockers_out.append(f"STOPPED_BROKER_NOT_FAIL_CLOSED:{stopped_err}")

    return CodexIso02Result(
        attestation=att,
        probe_results=kv,
        sink_listener_hits=len(sink_hits),
        exclusive_port_hijack_denied=hijack_denied,
        broker_stopped_fail_closed_err=stopped_err,
        iso_02_verified=all_ok,
        registry_safe=reg_ok,
        child_contained=child_ok,
        blockers=tuple(blockers_out),
    )
