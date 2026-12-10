"""Own disposable Windows fixture trees, including their redirected pipe handles."""

import ctypes as c
import os
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from typing import TextIO

from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.tools.windows_lpac import _api


class FixtureProcess:
    """Create inside a job before resume, and reap every descendant on every exit."""

    def __init__(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        stdin: int | None = None,
        stdout: int | None = None,
        stderr: int | None = None,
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
                if selected == subprocess.PIPE:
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
            self.job = WindowsJob(
                Path(args[0]).resolve(),
                tuple(args[1:]),
                cwd.resolve(),
                environment=env,
                streams=(handles[0], handles[1], handles[2]),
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
