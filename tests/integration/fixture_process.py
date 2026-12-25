"""Own disposable Windows fixture trees, including their redirected pipe handles."""

import ctypes as c
import os
import stat
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import TextIO

from ai_assistant.runtime.windows_job import (
    SIZE,
    ExtendedLimit,
    P,
    ProcessInfo,
    StartupEx,
    WindowsJob,
)
from ai_assistant.tools.windows_lpac import _api

_IO_REPARSE_TAG_APPEXECLINK = 0x8000001B


def _is_app_exec_alias(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return bool(
        info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and getattr(info, "st_reparse_tag", 0) == _IO_REPARSE_TAG_APPEXECLINK
    )


def _start_app_exec_alias(
    executable: Path,
    arguments: tuple[str, ...],
    cwd: Path,
    environment: dict[str, str],
    streams: tuple[int, int, int],
) -> WindowsJob:
    job = object.__new__(WindowsJob)
    job._kernel = c.WinDLL("kernel32", use_last_error=True)
    job._close = _api(job._kernel, "CloseHandle", [w.HANDLE], w.BOOL)
    make_job = _api(job._kernel, "CreateJobObjectW", [P, w.LPCWSTR], w.HANDLE)
    job._job = make_job(None, None)
    if not job._job:
        raise c.WinError(c.get_last_error())
    job._process = ProcessInfo()
    try:
        limit = ExtendedLimit()
        limit.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE; no breakaway flags.
        configure = _api(
            job._kernel, "SetInformationJobObject", [w.HANDLE, c.c_int, P, w.DWORD], w.BOOL
        )
        if not configure(job._job, 9, c.byref(limit), c.sizeof(limit)):
            raise c.WinError(c.get_last_error())
        init = _api(
            job._kernel,
            "InitializeProcThreadAttributeList",
            [P, w.DWORD, w.DWORD, c.POINTER(SIZE)],
            w.BOOL,
        )
        update = _api(
            job._kernel, "UpdateProcThreadAttribute", [P, w.DWORD, SIZE, P, SIZE, P, P], w.BOOL
        )
        delete = _api(job._kernel, "DeleteProcThreadAttributeList", [P], None)
        size = SIZE()
        init(None, 1, 0, c.byref(size))
        attributes = c.create_string_buffer(size.value)
        if not init(attributes, 1, 0, c.byref(size)):
            raise c.WinError(c.get_last_error())
        try:
            inherited = (w.HANDLE * 3)(*streams)
            if not update(attributes, 0, 0x20002, inherited, c.sizeof(inherited), None, None):
                raise c.WinError(c.get_last_error())
            startup = StartupEx()
            startup.startup.cb = c.sizeof(startup)
            startup.attributes = c.cast(attributes, P)
            startup.startup.flags = 0x100
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = streams
            command = c.create_unicode_buffer(
                subprocess.list2cmdline([str(executable), *arguments])
            )
            block = c.create_unicode_buffer(
                "\0".join(f"{key}={value}" for key, value in sorted(environment.items())) + "\0\0"
            )
            create = _api(
                job._kernel,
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
                True,
                flags,
                block,
                str(cwd),
                c.byref(startup),
                c.byref(job._process),
            ):
                raise c.WinError(c.get_last_error())
        finally:
            delete(attributes)
        assign = _api(job._kernel, "AssignProcessToJobObject", [w.HANDLE, w.HANDLE], w.BOOL)
        if not assign(job._job, job._process.process):
            raise c.WinError(c.get_last_error())
        resume = _api(job._kernel, "ResumeThread", [w.HANDLE], w.DWORD)
        if resume(job._process.thread) == 0xFFFFFFFF:
            raise c.WinError(c.get_last_error())
        return job
    except BaseException:
        if job._process.process:
            terminate = _api(job._kernel, "TerminateProcess", [w.HANDLE, w.UINT], w.BOOL)
            wait = _api(job._kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
            terminate(job._process.process, 1)
            wait(job._process.process, 2000)
        job._release()
        raise


class FixtureProcess:
    """Create inside a job before resume, and reap every descendant on every exit."""

    def __init__(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        stdin: int | None = None,
        stdout: int | Path | None = None,
        stderr: int | Path | None = None,
    ) -> None:
        import msvcrt

        self.args = args
        self.stdin: TextIO | None = None
        self.stdout: TextIO | None = None
        self.stderr: TextIO | None = None
        self.returncode: int | None = None
        with ExitStack() as children, ExitStack() as parents:
            handles = []
            for name, direction, selected in (
                ("stdin", "r", stdin),
                ("stdout", "w", stdout),
                ("stderr", "w", stderr),
            ):
                if isinstance(selected, Path):
                    if direction != "w":
                        raise ValueError("Path redirection supports output streams only.")
                    child_fd = os.open(
                        selected,
                        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                        0o600,
                    )
                    children.callback(os.close, child_fd)
                elif selected == subprocess.PIPE:
                    read_fd, write_fd = os.pipe()
                    child_fd, parent_fd = (
                        (read_fd, write_fd) if direction == "r" else (write_fd, read_fd)
                    )
                    children.callback(os.close, child_fd)
                    stream = os.fdopen(parent_fd, "w" if direction == "r" else "r")
                    parents.callback(stream.close)
                    setattr(self, name, stream)
                else:
                    child_fd = os.open(os.devnull, os.O_RDONLY if direction == "r" else os.O_WRONLY)
                    children.callback(os.close, child_fd)
                handle = msvcrt.get_osfhandle(child_fd)
                os.set_handle_inheritable(handle, True)
                handles.append(handle)
            executable = Path(args[0]).resolve()
            arguments = tuple(args[1:])
            working_dir = cwd.resolve()
            stream_handles = (handles[0], handles[1], handles[2])
            try:
                self.job = WindowsJob(
                    executable,
                    arguments,
                    working_dir,
                    environment=env,
                    streams=stream_handles,
                )
            except PermissionError as error:
                if error.winerror != 5 or not _is_app_exec_alias(executable):
                    raise
                # Windows denies PROC_THREAD_ATTRIBUTE_JOB_LIST on MSIX app execution aliases;
                # assign the same kill-on-close job while suspended before ResumeThread.
                self.job = _start_app_exec_alias(
                    executable, arguments, working_dir, env, stream_handles
                )
            self.pid = int(self.job._process.pid)
            # Child ends close here so no parent copy can hold a pipe open.
            parents.pop_all()
        self._closed = False

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        wait = _api(self.job._kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        state = wait(self.job._process.process, 0)
        if state == 0:
            code = w.DWORD()
            get_code = _api(
                self.job._kernel, "GetExitCodeProcess", [w.HANDLE, c.POINTER(w.DWORD)], w.BOOL
            )
            if not get_code(self.job._process.process, c.byref(code)):
                raise c.WinError(c.get_last_error())
            self.returncode = int(code.value)
        elif state != 258:
            raise c.WinError(c.get_last_error())
        return self.returncode

    def wait(self, timeout: float) -> int:
        deadline = monotonic() + timeout
        while self.poll() is None:
            if monotonic() >= deadline:
                raise subprocess.TimeoutExpired(self.args, timeout)
            sleep(0.02)
        assert self.returncode is not None
        return self.returncode

    def terminate(self) -> None:
        terminate = _api(self.job._kernel, "TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL)
        if not terminate(self.job._job, 1):
            raise c.WinError(c.get_last_error())

    kill = terminate

    def communicate(self, input: str = "", timeout: float = 15) -> tuple[str, str]:
        output = ["", ""]

        def read(index: int, stream: TextIO) -> None:
            output[index] = stream.read()

        readers = []
        for index, stream in enumerate((self.stdout, self.stderr)):
            if stream is not None:
                thread = Thread(target=read, args=(index, stream), daemon=True)
                thread.start()
                readers.append(thread)
        if self.stdin is not None and not self.stdin.closed:
            try:
                self.stdin.write(input)
                self.stdin.flush()
            except BrokenPipeError:
                pass
            self.stdin.close()
        deadline = monotonic() + timeout
        self.wait(timeout)
        for thread in readers:
            thread.join(max(0, deadline - monotonic()))
            if thread.is_alive():
                raise subprocess.TimeoutExpired(self.args, timeout)
        return output[0], output[1]

    def close(self) -> None:
        if self._closed:
            return
        try:
            if self.job.active_count():
                self.terminate()
            deadline = monotonic() + 2
            while self.job.active_count():
                if monotonic() >= deadline:
                    raise AssertionError("Disposable process job did not become empty.")
                sleep(0.02)
        finally:
            self.job._release()
            # Child descriptors were closed immediately after native startup.
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None and not stream.closed:
                    stream.close()
            self._closed = True


@contextmanager
def fixture_process(args: list[str], **kwargs) -> Iterator[FixtureProcess]:
    process = FixtureProcess(args, **kwargs)
    try:
        yield process
    finally:
        process.close()


def run_fixture(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    input: str = "",
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    with fixture_process(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        stdout, stderr = process.communicate(input, timeout)
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
