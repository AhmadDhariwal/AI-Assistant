"""Contain a trusted synthetic process tree from creation through cleanup."""

import asyncio
import ctypes as c
import os
import subprocess
from collections.abc import Callable
from ctypes import wintypes as w
from pathlib import Path
from time import monotonic

from ai_assistant.tools.windows_lpac import (
    SIZE,
    ExtendedLimit,
    P,
    ProcessInfo,
    StartupEx,
    _api,
)


class _Accounting(c.Structure):
    _fields_ = [
        ("times", c.c_longlong * 4),
        ("faults", w.DWORD),
        ("total", w.DWORD),
        ("active", w.DWORD),
        ("terminated", w.DWORD),
    ]


class _ProcessIdList(c.Structure):
    _fields_ = [
        ("assigned", w.DWORD),
        ("count", w.DWORD),
        ("pids", c.c_size_t * 16),
    ]


class WindowsJob:
    """Internal primitive. Only reviewed fixed fixture adapters may supply its command."""

    def __init__(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        cwd: Path,
        *,
        environment: dict[str, str] | None = None,
        streams: tuple[int, int, int] | None = None,
        extra_handles: tuple[int, ...] = (),
        restrict_children: bool = False,
    ) -> None:
        if os.name != "nt" or not executable.is_absolute() or not cwd.is_absolute():
            raise OSError("Windows process containment is unavailable.")
        self._kernel = c.WinDLL("kernel32", use_last_error=True)
        self._close = _api(self._kernel, "CloseHandle", [w.HANDLE], w.BOOL)
        make_job = _api(self._kernel, "CreateJobObjectW", [P, w.LPCWSTR], w.HANDLE)
        self._job = make_job(None, None)
        if not self._job:
            raise c.WinError(c.get_last_error())
        self._process = ProcessInfo()
        self._quiesced = False
        try:
            limit = ExtendedLimit()
            limit.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE; no breakaway flags.
            if restrict_children:
                # Kernel enforces a single active process in the Job, blocking grandchild
                # creation without non-AppContainer 0x2000E STATUS_DLL_INIT_FAILED.
                limit.basic.flags |= 0x8  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                limit.basic.active = 1
            configure = _api(
                self._kernel, "SetInformationJobObject", [w.HANDLE, c.c_int, P, w.DWORD], w.BOOL
            )
            if not configure(self._job, 9, c.byref(limit), c.sizeof(limit)):
                raise c.WinError(c.get_last_error())
            self._start(
                executable,
                arguments,
                cwd,
                environment,
                streams,
                extra_handles=extra_handles,
                restrict_children=restrict_children,
            )
        except BaseException:
            self._release()
            raise

    def _start(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        cwd: Path,
        environment: dict[str, str] | None,
        streams: tuple[int, int, int] | None,
        *,
        extra_handles: tuple[int, ...] = (),
        restrict_children: bool = False,
    ) -> None:
        handle_list = tuple(dict.fromkeys((*(streams or ()), *extra_handles)))
        init = _api(
            self._kernel,
            "InitializeProcThreadAttributeList",
            [P, w.DWORD, w.DWORD, c.POINTER(SIZE)],
            w.BOOL,
        )
        size = SIZE()
        count = 1 + int(bool(handle_list))
        init(None, count, 0, c.byref(size))
        attributes = c.create_string_buffer(size.value)
        if not init(attributes, count, 0, c.byref(size)):
            raise c.WinError(c.get_last_error())
        delete = _api(self._kernel, "DeleteProcThreadAttributeList", [P], None)
        try:
            update = _api(
                self._kernel,
                "UpdateProcThreadAttribute",
                [P, w.DWORD, SIZE, P, SIZE, P, P],
                w.BOOL,
            )
            handles = (w.HANDLE * 1)(self._job)
            # Assign at creation, including if the owner dies before ResumeThread.
            if not update(attributes, 0, 0x2000D, handles, c.sizeof(handles), None, None):
                raise c.WinError(c.get_last_error())
            _ = restrict_children
            startup = StartupEx()
            startup.startup.cb = c.sizeof(startup)
            startup.attributes = c.cast(attributes, P)
            if handle_list:
                inherited = (w.HANDLE * len(handle_list))(*handle_list)
                if not update(attributes, 0, 0x20002, inherited, c.sizeof(inherited), None, None):
                    raise c.WinError(c.get_last_error())
            if streams is not None:
                startup.startup.flags = 0x100
                startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = streams
            command = c.create_unicode_buffer(
                subprocess.list2cmdline([str(executable), *arguments])
            )
            values = (
                environment if environment is not None else {"SystemRoot": os.environ["SystemRoot"]}
            )
            block = c.create_unicode_buffer(
                "\0".join(f"{key}={value}" for key, value in sorted(values.items())) + "\0\0"
            )
            create = _api(
                self._kernel,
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
            flags = 0x00080000 | 0x00000400 | 0x00000004 | 0x08000000
            if not create(
                str(executable),
                command,
                None,
                None,
                bool(handle_list),
                flags,
                block,
                str(cwd),
                c.byref(startup),
                c.byref(self._process),
            ):
                raise c.WinError(c.get_last_error())
            resume = _api(self._kernel, "ResumeThread", [w.HANDLE], w.DWORD)
            if resume(self._process.thread) == 0xFFFFFFFF:
                raise c.WinError(c.get_last_error())
        finally:
            delete(attributes)

    def running(self) -> bool:
        if not self._job or not self._process.process:
            return False
        wait = _api(self._kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        return int(wait(self._process.process, 0)) == 258

    def active_count(self) -> int:
        if not self._job:
            raise OSError("Windows job handle is closed.")
        query = _api(
            self._kernel,
            "QueryInformationJobObject",
            [w.HANDLE, c.c_int, P, w.DWORD, P],
            w.BOOL,
        )
        status = _Accounting()
        if not query(self._job, 1, c.byref(status), c.sizeof(status), None):
            raise c.WinError(c.get_last_error())
        return int(status.active)

    def process_ids(self) -> tuple[int, ...]:
        if not self._job:
            raise OSError("Windows job handle is closed.")
        query = _api(
            self._kernel,
            "QueryInformationJobObject",
            [w.HANDLE, c.c_int, P, w.DWORD, P],
            w.BOOL,
        )
        listing = _ProcessIdList()
        if not query(self._job, 3, c.byref(listing), c.sizeof(listing), None):
            raise c.WinError(c.get_last_error())
        if listing.assigned != listing.count:
            raise OSError("Job object process list exceeded its bound.")
        return tuple(int(listing.pids[index]) for index in range(listing.count))

    def contains(self, process: w.HANDLE) -> bool:
        if not self._job:
            return False
        query = _api(self._kernel, "IsProcessInJob", [w.HANDLE, w.HANDLE, P], w.BOOL)
        member = w.BOOL()
        if not query(process, self._job, c.byref(member)):
            raise c.WinError(c.get_last_error())
        return bool(member.value)

    def terminate_sync(self) -> None:
        if not self._job:
            return
        terminate = _api(self._kernel, "TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL)
        if not terminate(self._job, 1):
            raise c.WinError(c.get_last_error())

    async def wait(self) -> int:
        wait = _api(self._kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        while (state := wait(self._process.process, 0)) == 258:
            await asyncio.sleep(0.02)
        code = w.DWORD()
        get_code = _api(self._kernel, "GetExitCodeProcess", [w.HANDLE, c.POINTER(w.DWORD)], w.BOOL)
        if state != 0 or not get_code(self._process.process, c.byref(code)):
            raise c.WinError(c.get_last_error())
        return int(code.value)

    async def cleanup(self, cooperate: Callable[[], None] | None = None) -> bool:
        if not self._job:
            return self._quiesced
        try:
            if cooperate is not None and self.active_count():
                cooperate()
                if await self._empty_by(monotonic() + 0.2):
                    self._quiesced = True
                    return True
            if self.active_count():
                terminate = _api(self._kernel, "TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL)
                if not terminate(self._job, 1):
                    self._quiesced = False
                    return False
            self._quiesced = await self._empty_by(monotonic() + 2)
            return self._quiesced
        finally:
            self._release()

    async def _empty_by(self, deadline: float) -> bool:
        while self.active_count():
            if monotonic() >= deadline:
                return False
            await asyncio.sleep(0.02)
        return True

    def _release(self) -> None:
        for handle in (self._job, self._process.thread, self._process.process):
            if handle:
                self._close(handle)
        self._job = None
