"""Disposable Windows LPAC boundary with no capabilities and no child processes."""

import ctypes as c
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from ai_assistant.storage.ownership import _api
from ai_assistant.tools.git_broker import WindowsGitCandidate, resolve_git_for_windows
from ai_assistant.tools.git_status import GitPlan, GitResult
from ai_assistant.tools.registry import Denied

P = c.c_void_p
SIZE = c.c_size_t
_DETACHED_PROCESS = 0x00000008
_DESKTOP_LPAC_MINIMAL = 0x00020081  # READ_CONTROL | DESKTOP_WRITEOBJECTS | DESKTOP_READOBJECTS
_DESKTOP_OWNER_ACCESS = 0x000F01FF


class Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", w.LPWSTR),
        ("desktop", w.LPWSTR),
        ("title", w.LPWSTR),
        *[
            (name, w.DWORD)
            for name in (
                "x",
                "y",
                "xs",
                "ys",
                "xc",
                "yc",
                "fill",
                "flags",
            )
        ],
        ("show", w.WORD),
        ("reserved_size", w.WORD),
        ("reserved_bytes", P),
        ("stdin", w.HANDLE),
        ("stdout", w.HANDLE),
        ("stderr", w.HANDLE),
    ]


class StartupEx(c.Structure):
    _fields_ = [("startup", Startup), ("attributes", P)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class Capabilities(c.Structure):
    _fields_ = [("sid", P), ("capabilities", P), ("count", w.DWORD), ("reserved", w.DWORD)]


class Security(c.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", P), ("inherit", w.BOOL)]


class GenericMapping(c.Structure):
    _fields_ = [("read", w.DWORD), ("write", w.DWORD), ("execute", w.DWORD), ("all", w.DWORD)]


class BasicLimit(c.Structure):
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


class ExtendedLimit(c.Structure):
    _fields_ = [
        ("basic", BasicLimit),
        ("io", c.c_uint64 * 6),
        ("process_memory", SIZE),
        ("job_memory", SIZE),
        ("peak_process", SIZE),
        ("peak_job", SIZE),
    ]


class ProcessMemoryCounters(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("page_fault_count", w.DWORD),
        ("peak_working_set_size", SIZE),
        ("working_set_size", SIZE),
        ("quota_peak_paged_pool_usage", SIZE),
        ("quota_paged_pool_usage", SIZE),
        ("quota_peak_non_paged_pool_usage", SIZE),
        ("quota_non_paged_pool_usage", SIZE),
        ("pagefile_usage", SIZE),
        ("peak_pagefile_usage", SIZE),
    ]


class FileTime(c.Structure):
    _fields_ = [("low", w.DWORD), ("high", w.DWORD)]

    @property
    def microseconds(self) -> int:
        return ((int(self.high) << 32) | int(self.low)) // 10


class LpacUnavailable(Denied):
    def __init__(self, operation: str, code: int) -> None:
        self.operation = operation
        self.code = code
        super().__init__(f"LPAC_{operation}_{code:08X}")


class WindowsLpac:
    """Only temporary fixture ACLs and a unique temporary profile are modified."""

    def __init__(self, *, enrolled: str | None = None) -> None:
        if os.name != "nt":
            raise Denied("WINDOWS_REQUIRED")
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.security = c.WinDLL("advapi32", use_last_error=True)
        self.user32 = c.WinDLL("user32", use_last_error=True)
        self.userenv = c.WinDLL("userenv", use_last_error=True)
        self.close = _api(self.kernel, "CloseHandle", [w.HANDLE], w.BOOL)
        self.free = _api(self.kernel, "LocalFree", [P], P)
        self._profile = "AI-Assistant-Git-" + uuid4().hex
        self.sid = P()
        self._temporary = enrolled is None
        if enrolled is not None:
            if enrolled not in {"DirectQ25", "Whisper", "SapiHost"}:
                raise Denied("LPAC_PROFILE_DENIED")
            self._profile = "AI.Assistant." + enrolled
            derive = _api(
                self.userenv,
                "DeriveAppContainerSidFromAppContainerName",
                [w.LPCWSTR, c.POINTER(P)],
                c.c_long,
            )
            status = derive(self._profile, c.byref(self.sid))
            if status or not self.sid:
                raise LpacUnavailable("DERIVE_SID", status & 0xFFFFFFFF)
            try:
                self.sid_text = self._sid_text(self.sid)
                self.owner = self._owner()
            except BaseException:
                self.close_profile()
                raise
            return
        create = _api(
            self.userenv,
            "CreateAppContainerProfile",
            [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, w.DWORD, c.POINTER(P)],
            c.c_long,
        )
        hr = create(
            self._profile, self._profile, "Temporary Git isolation", None, 0, c.byref(self.sid)
        )
        if hr:
            raise LpacUnavailable("PROFILE", hr & 0xFFFFFFFF)
        try:
            self.sid_text = self._sid_text(self.sid)
            self.owner = self._owner()
        except BaseException:
            self.close_profile()
            raise

    def _sid_text(self, sid: P) -> str:
        out = w.LPWSTR()
        convert = _api(self.security, "ConvertSidToStringSidW", [P, c.POINTER(w.LPWSTR)], w.BOOL)
        if not convert(sid, c.byref(out)):
            raise LpacUnavailable("SID", c.get_last_error())
        try:
            return out.value or ""
        finally:
            self.free(c.cast(out, P))

    def _owner(self) -> str:
        token = w.HANDLE()
        current = _api(self.kernel, "GetCurrentProcess", [], w.HANDLE)
        open_token = _api(
            self.security, "OpenProcessToken", [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)], w.BOOL
        )
        if not open_token(current(), 8, c.byref(token)):
            raise LpacUnavailable("TOKEN", c.get_last_error())
        try:
            buffer = self._token_info(token, 1)
            sid = c.cast(buffer, c.POINTER(P))[0]
            return self._sid_text(sid)
        finally:
            self.close(token)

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
        buffer = c.create_string_buffer(needed.value)
        if not get(token, kind, buffer, len(buffer), c.byref(needed)):
            raise LpacUnavailable("TOKEN_INFO", c.get_last_error())
        return buffer

    def _verify_aap_denied(self, token: w.HANDLE) -> None:
        """Check effective access to an owner plus ALL APPLICATION PACKAGES descriptor."""
        impersonation = w.HANDLE()
        duplicate = _api(
            self.security, "DuplicateToken", [w.HANDLE, c.c_int, c.POINTER(w.HANDLE)], w.BOOL
        )
        if not duplicate(token, 2, c.byref(impersonation)):
            raise LpacUnavailable("DUPLICATE_TOKEN", c.get_last_error())
        descriptor = P()
        convert = _api(
            self.security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
            w.BOOL,
        )
        try:
            sddl = f"O:{self.owner}G:{self.owner}D:(A;;FR;;;{self.owner})(A;;FR;;;AC)"
            if not convert(sddl, 1, c.byref(descriptor), None):
                raise LpacUnavailable("ACCESS_DESCRIPTOR", c.get_last_error())
            access_check = _api(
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
            privileges = c.create_string_buffer(1024)
            length, granted, allowed = w.DWORD(len(privileges)), w.DWORD(), w.BOOL()
            if not access_check(
                descriptor,
                impersonation,
                1,
                c.byref(mapping),
                privileges,
                c.byref(length),
                c.byref(granted),
                c.byref(allowed),
            ):
                raise LpacUnavailable("ACCESS_CHECK", c.get_last_error())
            if allowed.value:
                raise Denied("LPAC_AAP_ACCESS_NOT_DENIED")
        finally:
            if descriptor:
                self.free(descriptor)
            self.close(impersonation)

    @contextmanager
    def _isolated_desktop(self) -> Iterator[str]:
        """Create a private empty desktop so user32.dll initializes without host UI access."""
        get_winsta = _api(self.user32, "GetProcessWindowStation", [], w.HANDLE)
        get_name = _api(
            self.user32,
            "GetUserObjectInformationW",
            [w.HANDLE, c.c_int, P, w.DWORD, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        convert = _api(
            self.security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
            w.BOOL,
        )
        create_desktop = _api(
            self.user32,
            "CreateDesktopW",
            [w.LPCWSTR, w.LPCWSTR, P, w.DWORD, w.DWORD, c.POINTER(Security)],
            w.HANDLE,
        )
        close_desktop = _api(self.user32, "CloseDesktop", [w.HANDLE], w.BOOL)
        winsta = get_winsta()
        if not winsta:
            raise LpacUnavailable("WINSTA", c.get_last_error())
        winsta_buf = c.create_unicode_buffer(256)
        needed = w.DWORD()
        if not get_name(winsta, 2, winsta_buf, c.sizeof(winsta_buf), c.byref(needed)):
            raise LpacUnavailable("WINSTA_NAME", c.get_last_error())
        winsta_name = winsta_buf.value
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", winsta_name):
            raise Denied("LPAC_WINSTA_INVALID")
        desk_name = "AI-Assistant-LPAC-" + uuid4().hex
        descriptor = P()
        desktop = w.HANDLE()
        try:
            sddl = f"D:(A;;GA;;;{self.owner})(A;;0x{_DESKTOP_LPAC_MINIMAL:08X};;;{self.sid_text})"
            if not convert(sddl, 1, c.byref(descriptor), None):
                raise LpacUnavailable("DESKTOP_DESCRIPTOR", c.get_last_error())
            sa_desk = Security(c.sizeof(Security), descriptor, False)
            desktop = create_desktop(
                desk_name, None, None, 0, _DESKTOP_OWNER_ACCESS, c.byref(sa_desk)
            )
            if not desktop:
                raise LpacUnavailable("DESKTOP", c.get_last_error())
            yield f"{winsta_name}\\{desk_name}"
        finally:
            if desktop:
                close_desktop(desktop)
            if descriptor:
                self.free(descriptor)

    def grant_read(self, path: Path) -> None:
        """Apply a protected read/execute grant only to a disposable fixture directory."""
        import tempfile

        if not self._temporary or not path.resolve().is_relative_to(
            Path(tempfile.gettempdir()).resolve()
        ):
            raise Denied("LPAC_FIXTURE_PATH_REQUIRED")
        descriptor = P()
        convert = _api(
            self.security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(P), P],
            w.BOOL,
        )
        sddl = f"D:P(A;OICI;FA;;;{self.owner})(A;OICI;FA;;;SY)(A;OICI;GRGX;;;{self.sid_text})"
        if not convert(sddl, 1, c.byref(descriptor), None):
            raise LpacUnavailable("ACL_DESCRIPTOR", c.get_last_error())
        try:
            apply = _api(self.security, "SetFileSecurityW", [w.LPCWSTR, w.DWORD, P], w.BOOL)
            if not apply(str(path), 0x80000004, descriptor):
                raise LpacUnavailable("ACL", c.get_last_error())
        finally:
            self.free(descriptor)

    def close_profile(self) -> None:
        free_sid = _api(self.security, "FreeSid", [P], P)
        free_sid(self.sid)
        if not self._temporary:
            return
        delete = _api(self.userenv, "DeleteAppContainerProfile", [w.LPCWSTR], c.c_long)
        hr = delete(self._profile)
        if hr:
            raise LpacUnavailable("PROFILE_CLEANUP", hr & 0xFFFFFFFF)

    def _run_streams(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        cwd: Path,
        environment: dict[str, str],
        *,
        timeout: float = 3,
        cap: int = 32768,
        payload: bytes | None = None,
        before_resume: Callable[[int], None] | None = None,
        cancelled: Event | None = None,
        bootstrap: Callable[[int], None] | None = None,
        hold_input: bool = False,
        watch: Callable[[], None] | None = None,
        on_output: Callable[[bytes], None] | None = None,
        metrics: dict[str, int] | None = None,
    ) -> tuple[int, bytes, bytes, bool, bool]:
        """Create suspended, verify lowbox token, assign Job, then resume."""
        if payload is not None and (
            not 0 < len(payload) <= 1048576 or not before_resume or cancelled is None
        ):
            raise Denied("LPAC_INPUT_INVALID")
        if not 0 < timeout <= (120 if payload else 3) or not 0 < cap <= 32768:
            raise Denied("LPAC_LIMITS_INVALID")
        handles: list[int] = []
        attributes = c.create_string_buffer(1024)
        init = _api(
            self.kernel,
            "InitializeProcThreadAttributeList",
            [P, w.DWORD, w.DWORD, c.POINTER(SIZE)],
            w.BOOL,
        )
        update = _api(
            self.kernel, "UpdateProcThreadAttribute", [P, w.DWORD, SIZE, P, SIZE, P, P], w.BOOL
        )
        delete = _api(self.kernel, "DeleteProcThreadAttributeList", [P], None)
        size = SIZE(len(attributes))
        if not init(attributes, 5, 0, c.byref(size)):
            raise LpacUnavailable("ATTRIBUTES", c.get_last_error())
        caps = Capabilities(self.sid, None, 0, 0)
        lpac, children = w.DWORD(1), w.DWORD(1)
        out_r, out_w = w.HANDLE(), w.HANDLE()
        err_r, err_w = w.HANDLE(), w.HANDLE()
        sa = Security(c.sizeof(Security), None, True)
        create_pipe = _api(
            self.kernel,
            "CreatePipe",
            [c.POINTER(w.HANDLE), c.POINTER(w.HANDLE), c.POINTER(Security), w.DWORD],
            w.BOOL,
        )
        process = ProcessInfo()
        in_r, in_w = w.HANDLE(), w.HANDLE()
        writer = None
        written = w.DWORD()
        job = None
        try:
            make_job = _api(self.kernel, "CreateJobObjectW", [P, w.LPCWSTR], w.HANDLE)
            job = make_job(None, None)
            if not job:
                raise LpacUnavailable("JOB", c.get_last_error())
            limit = ExtendedLimit()
            limit.basic.flags = 0x2000 | 0x8  # KILL_ON_JOB_CLOSE, ACTIVE_PROCESS
            limit.basic.active = 1
            if payload:
                limit.basic.flags |= 0x100 | 0x2
                limit.process_memory = 4 * 1024**3
                cpu_seconds = 180 if timeout > 60 else 90
                limit.basic.process_time = cpu_seconds * 10_000_000
            set_job = _api(
                self.kernel, "SetInformationJobObject", [w.HANDLE, c.c_int, P, w.DWORD], w.BOOL
            )
            if not set_job(job, 9, c.byref(limit), c.sizeof(limit)):
                raise LpacUnavailable("JOB_LIMIT", c.get_last_error())
            jobs = (w.HANDLE * 1)(job)
            pipes = [(out_r, out_w), (err_r, err_w)]
            if payload:
                pipes.append((in_r, in_w))
            for r_pipe, w_pipe in pipes:
                if not create_pipe(c.byref(r_pipe), c.byref(w_pipe), c.byref(sa), 0):
                    raise LpacUnavailable("PIPE", c.get_last_error())
                assert r_pipe.value is not None and w_pipe.value is not None
                handles.extend((r_pipe.value, w_pipe.value))
            inherited = [out_w.value, err_w.value]
            if payload:
                inherited.append(in_r.value)
            inherit = (w.HANDLE * len(inherited))(*inherited)
            for key, value in (
                (0x2000D, jobs),
                (0x20009, caps),
                (0x2000F, lpac),
                (0x2000E, children),
                (0x20002, inherit),
            ):
                if not update(attributes, 0, key, c.byref(value), c.sizeof(value), None, None):
                    raise LpacUnavailable("ATTRIBUTE", c.get_last_error())

            with self._isolated_desktop() as desktop_name:
                start = StartupEx()
                start.startup.cb = c.sizeof(start)
                start.startup.desktop = desktop_name
                start.startup.flags = 0x100
                start.startup.stdout = out_w
                start.startup.stdin = in_r
                start.startup.stderr = err_w
                start.attributes = c.cast(attributes, P)
                command = c.create_unicode_buffer(
                    subprocess.list2cmdline([str(executable), *arguments])
                )
                env = c.create_unicode_buffer(
                    "\0".join(f"{key}={value}" for key, value in sorted(environment.items()))
                    + "\0\0"
                )
                create = _api(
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
                if not create(
                    str(executable),
                    command,
                    None,
                    None,
                    True,
                    0x00080000 | 0x00000400 | 0x00000004 | _DETACHED_PROCESS,
                    env,
                    str(cwd),
                    c.byref(start),
                    c.byref(process),
                ):
                    raise LpacUnavailable("CREATE_PROCESS", c.get_last_error())
                handles.extend((process.process, process.thread))
                token = w.HANDLE()
                open_token = _api(
                    self.security,
                    "OpenProcessToken",
                    [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)],
                    w.BOOL,
                )
                if not open_token(process.process, 10, c.byref(token)):
                    raise LpacUnavailable("CHILD_TOKEN", c.get_last_error())
                try:
                    if not c.cast(self._token_info(token, 29), c.POINTER(w.DWORD))[0]:
                        raise Denied("LPAC_TOKEN_MISMATCH")
                    self._verify_aap_denied(token)
                    if c.cast(self._token_info(token, 30), c.POINTER(w.DWORD))[0]:
                        raise Denied("LPAC_CAPABILITY_MISMATCH")
                    sid_buffer = self._token_info(token, 31)
                    if self._sid_text(c.cast(sid_buffer, c.POINTER(P))[0]) != self.sid_text:
                        raise Denied("LPAC_SID_MISMATCH")
                finally:
                    self.close(token)
                member = w.BOOL()
                is_in_job = _api(
                    self.kernel, "IsProcessInJob", [w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)], w.BOOL
                )
                if not is_in_job(process.process, job, c.byref(member)) or not member.value:
                    raise Denied("LPAC_JOB_MISMATCH")
                image = c.create_unicode_buffer(32768)
                length = w.DWORD(len(image))
                query_image = _api(
                    self.kernel,
                    "QueryFullProcessImageNameW",
                    [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)],
                    w.BOOL,
                )
                if (
                    not query_image(process.process, 0, image, c.byref(length))
                    or Path(image.value) != executable
                ):
                    raise Denied("LPAC_IMAGE_MISMATCH")
                resume = _api(self.kernel, "ResumeThread", [w.HANDLE], w.DWORD)
                if before_resume:
                    before_resume(process.pid)
                if cancelled and cancelled.is_set():
                    raise Denied("LPAC_CANCELLED")
                if resume(process.thread) != 1:
                    raise LpacUnavailable("RESUME", c.get_last_error())
                if bootstrap:
                    ready = c.create_string_buffer(4)
                    available = w.DWORD()
                    peek_ready = _api(
                        self.kernel,
                        "PeekNamedPipe",
                        [w.HANDLE, P, w.DWORD, P, c.POINTER(w.DWORD), P],
                        w.BOOL,
                    )
                    read_ready = _api(self.kernel, "ReadFile", [w.HANDLE, P, w.DWORD, P, P], w.BOOL)
                    end = monotonic() + 5
                    while available.value < 4:
                        if (
                            monotonic() >= end
                            or (cancelled and cancelled.is_set())
                            or not peek_ready(out_r, None, 0, None, c.byref(available), None)
                        ):
                            raise Denied("LPAC_BOOTSTRAP_TIMEOUT")
                        if available.value < 4:
                            sleep(0.01)
                    if (
                        available.value != 4
                        or not read_ready(out_r, ready, 4, c.byref(available), None)
                        or ready.raw != b"RDY1"
                    ):
                        raise Denied("LPAC_BOOTSTRAP_INVALID")
                    bootstrap(process.pid)
                    if cancelled and cancelled.is_set():
                        raise Denied("LPAC_CANCELLED")
                if payload:
                    self.close(in_r)
                    assert in_r.value is not None
                    handles.remove(in_r.value)
                    write = _api(self.kernel, "WriteFile", [w.HANDLE, P, w.DWORD, P, P], w.BOOL)

                    def feed(data: bytes) -> None:
                        try:
                            write(in_w, data, len(data), c.byref(written), None)
                        finally:
                            if not hold_input:
                                self.close(in_w)

                    writer = Thread(target=feed, args=(payload,), daemon=True)
                    assert in_w.value is not None
                    if not hold_input:
                        handles.remove(in_w.value)
                        try:
                            writer.start()
                        except BaseException:
                            self.close(in_w)
                            raise
                    else:
                        writer.start()
                for write_pipe in (out_w, err_w):
                    self.close(write_pipe)
                    assert write_pipe.value is not None
                    handles.remove(write_pipe.value)
                peek = _api(
                    self.kernel,
                    "PeekNamedPipe",
                    [w.HANDLE, P, w.DWORD, P, c.POINTER(w.DWORD), P],
                    w.BOOL,
                )
                read = _api(self.kernel, "ReadFile", [w.HANDLE, P, w.DWORD, P, P], w.BOOL)
                wait = _api(self.kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
                stdout_buf, stderr_buf = bytearray(), bytearray()
                out_open = err_open = True
                deadline = monotonic() + timeout
                timed_out = overflow = False
                next_check = monotonic() + 0.25
                while out_open or err_open:
                    if watch and monotonic() >= next_check:
                        watch()
                        next_check = monotonic() + 0.25
                    if cancelled and cancelled.is_set():
                        raise Denied("LPAC_CANCELLED")
                    if monotonic() >= deadline:
                        timed_out = True
                        break
                    progressed = False
                    for is_err, pipe_handle, target in (
                        (False, out_r, stdout_buf),
                        (True, err_r, stderr_buf),
                    ):
                        if not (err_open if is_err else out_open):
                            continue
                        available = w.DWORD()
                        ok = peek(pipe_handle, None, 0, None, c.byref(available), None)
                        if available.value:
                            data = c.create_string_buffer(min(4096, available.value))
                            count = w.DWORD()
                            if not read(pipe_handle, data, len(data), c.byref(count), None):
                                if is_err:
                                    err_open = False
                                else:
                                    out_open = False
                            else:
                                if len(stdout_buf) + len(stderr_buf) + count.value > cap:
                                    overflow = True
                                    break
                                target.extend(data.raw[: count.value])
                                if not is_err and on_output:
                                    on_output(data.raw[: count.value])
                                progressed = True
                        elif not ok:
                            if is_err:
                                err_open = False
                            else:
                                out_open = False
                    if overflow:
                        break
                    if not progressed:
                        if monotonic() >= deadline:
                            timed_out = True
                            break
                        wait(process.process, 10)
                if overflow or timed_out:
                    return -1, b"", b"", timed_out, overflow
                while wait(process.process, 10) != 0:
                    if cancelled and cancelled.is_set():
                        raise Denied("LPAC_CANCELLED")
                    if monotonic() >= deadline:
                        return -1, b"", b"", True, False
                if payload and writer:
                    writer.join(1)
                    if written.value != len(payload):
                        raise Denied("LPAC_INPUT_INCOMPLETE")
                code = w.DWORD()
                get_code = _api(self.kernel, "GetExitCodeProcess", [w.HANDLE, P], w.BOOL)
                if not get_code(process.process, c.byref(code)):
                    raise LpacUnavailable("EXIT_CODE", c.get_last_error())
                return code.value, bytes(stdout_buf), bytes(stderr_buf), False, False
        finally:
            confirmed = True
            if process.process:
                if metrics is not None:
                    counters = ProcessMemoryCounters()
                    counters.cb = c.sizeof(ProcessMemoryCounters)
                    mem_fn = _api(
                        self.kernel,
                        "K32GetProcessMemoryInfo",
                        [w.HANDLE, c.POINTER(ProcessMemoryCounters), w.DWORD],
                        w.BOOL,
                    )
                    if mem_fn(process.process, c.byref(counters), counters.cb):
                        metrics["peak_working_set_bytes"] = int(counters.peak_working_set_size)
                        metrics["peak_pagefile_bytes"] = int(counters.peak_pagefile_usage)
                    t_create, t_exit, t_kernel, t_user = (FileTime() for _ in range(4))
                    times_fn = _api(
                        self.kernel,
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
                    if times_fn(
                        process.process,
                        c.byref(t_create),
                        c.byref(t_exit),
                        c.byref(t_kernel),
                        c.byref(t_user),
                    ):
                        metrics["cpu_kernel_us"] = t_kernel.microseconds
                        metrics["cpu_user_us"] = t_user.microseconds
                terminate = _api(self.kernel, "TerminateProcess", [w.HANDLE, w.UINT], w.BOOL)
                terminate(process.process, 1)
                wait = _api(self.kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
                confirmed = wait(process.process, 5000) == 0
            if job:
                self.close(job)
            for handle in reversed(handles):
                self.close(handle)
            delete(attributes)
            if writer and writer.ident is not None:
                writer.join(2)
                confirmed = confirmed and not writer.is_alive()
            if not confirmed:
                raise Denied("LPAC_CLEANUP_UNCONFIRMED")

    def _run(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        cwd: Path,
        environment: dict[str, str],
        *,
        timeout: float = 3,
        cap: int = 32768,
    ) -> tuple[int, bytes, bool]:
        code, stdout, _stderr, timed_out, overflow = self._run_streams(
            executable, arguments, cwd, environment, timeout=timeout, cap=cap
        )
        return code, stdout, timed_out or overflow


@contextmanager
def lpac_fixture() -> Iterator[tuple[WindowsLpac, Path]]:
    resolved = resolve_git_for_windows(disposable_fixture=True)
    if resolved is None:
        raise LpacUnavailable("GIT_RUNTIME_MISSING", 2)
    _, source = resolved
    boundary = WindowsLpac()
    try:
        with TemporaryDirectory(prefix="assistant-lpac-") as temp:
            root = Path(temp).resolve()
            runtime = root / "runtime"
            runtime.mkdir()
            boundary.grant_read(runtime)
            shutil.copyfile(source / "git.exe", runtime / "git.exe")
            for dll in source.glob("*.dll"):
                info = os.lstat(dll)
                if (
                    (info.st_file_attributes & 0x400)
                    or not stat.S_ISREG(info.st_mode)
                    or not dll.resolve(strict=True).is_relative_to(source)
                ):
                    raise LpacUnavailable("GIT_RUNTIME_INVALID", 5)
                shutil.copyfile(dll, runtime / dll.name)
            yield boundary, root
    finally:
        boundary.close_profile()


class LpacGitCandidate(WindowsGitCandidate):
    """Fixture-only LPAC integration. Runtime attestation stays disabled pending evidence."""

    def __init__(self, fixture_root: Path, boundary: WindowsLpac, runtime: Path) -> None:
        super().__init__(fixture_root, disposable_fixture=True)
        self._boundary = boundary
        self._runtime = runtime
        boundary.grant_read(fixture_root)
        for path in fixture_root.rglob("*"):
            if path.is_symlink() or path.is_junction():
                raise Denied("LPAC_REPARSE_DENIED")
            boundary.grant_read(path)

    def _run_plan(self, plan: GitPlan, timeout: float, cap: int) -> GitResult:
        environment = dict(plan.environment)
        environment.update(
            {
                "WINDIR": os.environ["SystemRoot"],
                "SystemDrive": "C:",
                "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
                "TEMP": str(self._runtime),
                "TMP": str(self._runtime),
                "USERPROFILE": str(self._runtime),
                "LOCALAPPDATA": str(self._runtime),
                "APPDATA": str(self._runtime),
                "COMSPEC": str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"),
            }
        )
        # The fixed Git executable uses its staged DLLs. No executable comes from tool arguments.
        code, stdout, stderr, timed_out, overflow = self._boundary._run_streams(
            self._runtime / "git.exe",
            plan.command[1:],
            Path(plan.cwd),
            environment,
            timeout=timeout,
            cap=cap,
        )
        if code == 0xC0000142:
            raise LpacUnavailable("DLL_INITIALIZATION", code)
        return GitResult(
            code,
            b"" if (overflow or timed_out) else stdout,
            bool(stderr) or overflow,
            timed_out,
            False,
        )
