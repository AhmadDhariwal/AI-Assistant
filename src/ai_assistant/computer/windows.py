"""The one place where a computer action reaches Windows.

The real adapter starts a short helper process for one action. The core gives it the exact job over
a private pipe at the last moment, so nothing happens before that and the helper can be ended.
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from time import monotonic
from typing import Literal, Protocol

from ai_assistant.config import ConfigurationError, Settings, is_ci_environment

JobKind = Literal["url", "file", "folder", "program", "lock", "sleep", "chat"]


@dataclass(frozen=True, slots=True)
class Job:
    """The complete message to the helper. ``target`` is empty for lock and sleep."""

    kind: JobKind
    target: str = field(default="", repr=False)

    def line(self) -> bytes:
        return json.dumps({"kind": self.kind, "target": self.target}).encode("ascii") + b"\n"


class Errand(Protocol):
    """One prepared helper that has done nothing yet."""

    def send(self, job: Job) -> None: ...

    def result(self, seconds: float) -> dict[str, str] | None:
        """What the helper saw, or None if it gave no clear answer in this time."""
        ...

    def end(self) -> bool:
        """End the helper. True once it is really gone."""
        ...


class ComputerAdapter(Protocol):
    def begin(self) -> Errand: ...


def _test_run() -> bool:
    return "pytest" in sys.modules or any(name.startswith("PYTEST_") for name in os.environ)


class WindowsComputer:
    """The real adapter. Only the program that serves port 8000 creates it."""

    def __init__(self, settings: Settings) -> None:
        if (
            os.name != "nt"
            or settings.app_env != "local"
            or settings.ci
            or is_ci_environment()
            or _test_run()
        ):
            raise ConfigurationError("Computer control needs the owner's own Windows session.")

    def begin(self) -> Errand:
        return _Helper()


def production(settings: Settings, database: Path | None) -> ComputerAdapter | None:
    """For the listener only. Without a stored database or outside the owner's session: none."""
    if database is None:
        return None
    try:
        return WindowsComputer(settings)
    except ConfigurationError:
        return None


class _Helper:
    def __init__(self) -> None:
        if _test_run():
            raise ConfigurationError("Computer control needs the owner's own Windows session.")
        # The base interpreter, not the virtual environment's launcher: that one would start a
        # second process that this handle could not end.
        python = str(getattr(sys, "_base_executable", "") or sys.executable)
        self._process = subprocess.Popen(
            [python, "-I", "-S", "-B", str(Path(__file__).with_name("helper.py"))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ},
            cwd=os.environ.get("SystemRoot"),
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def send(self, job: Job) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(job.line())
        self._process.stdin.close()

    def result(self, seconds: float) -> dict[str, str] | None:
        try:
            self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None
        assert self._process.stdout is not None
        # One line after the end, never "until closed". The pipe holds it: it is far below its size.
        line = self._process.stdout.readline(513)
        try:
            value = json.loads(line)
        except ValueError:
            return None
        if not isinstance(value, dict) or not all(isinstance(item, str) for item in value.values()):
            return None
        return value

    def end(self) -> bool:
        if self._process.poll() is None:
            self._process.kill()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            return False
        for pipe in (self._process.stdin, self._process.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        return True


class SimulatedComputer:
    """For tests. It records the jobs and answers from a script, and never touches Windows."""

    def __init__(self) -> None:
        self.jobs: list[Job] = []
        self.answer: dict[str, str] | None = None
        self.started = 0
        self.ended = 0
        self.fail_begin = False
        self.fail_send = False
        self.stuck = False
        self.sent = Event()
        self.prepared = Event()
        self.release_begin = Event()
        self.release_begin.set()
        self.release = Event()
        self.release.set()
        self.lock = Lock()

    def begin(self) -> Errand:
        if self.fail_begin:
            raise OSError("simulated")
        with self.lock:
            self.started += 1
        self.prepared.set()
        self.release_begin.wait(30)
        return _SimulatedErrand(self)


_SIMULATED: dict[JobKind, str] = {
    "url": "accepted",
    "file": "accepted",
    "folder": "accepted",
    "program": "started",
    "lock": "locked",
    "sleep": "slept",
    "chat": "accepted",
}


class _SimulatedErrand:
    def __init__(self, computer: SimulatedComputer) -> None:
        self._computer = computer
        self._gone = Event()
        self._job: Job | None = None

    def send(self, job: Job) -> None:
        if self._computer.fail_send:
            raise BrokenPipeError("simulated")
        self._job = job
        with self._computer.lock:
            self._computer.jobs.append(job)
        self._computer.sent.set()

    def result(self, seconds: float) -> dict[str, str] | None:
        limit = monotonic() + seconds
        while not self._computer.release.wait(0.01):
            if self._gone.is_set() or monotonic() >= limit:
                return None
        if self._job is None or self._gone.is_set():
            return None
        if self._computer.answer is not None:
            return self._computer.answer or None
        return {"state": _SIMULATED[self._job.kind]}

    def end(self) -> bool:
        self._gone.set()
        with self._computer.lock:
            self._computer.ended += 1
        return not self._computer.stuck
