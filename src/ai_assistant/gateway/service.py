"""The Windows service calls, through ctypes."""

import ctypes as c
from collections.abc import Callable
from ctypes import wintypes as w
from typing import Any, Protocol

from ai_assistant.remote.constants import SERVICE_NAME
from ai_assistant.remote.winpipe import api

_P = c.c_void_p
_RUNNING, _STOP_PENDING, _STOPPED = 4, 3, 1
_ACCEPT = 0x1 | 0x4  # Stop and system shutdown.
_FAILED = 1066  # ERROR_SERVICE_SPECIFIC_ERROR
_Main = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))
_Control = c.WINFUNCTYPE(w.DWORD, w.DWORD, w.DWORD, _P, _P)


class _Entry(c.Structure):
    _fields_ = [("name", w.LPWSTR), ("main", _Main)]


class _Status(c.Structure):
    _fields_ = [
        (name, w.DWORD)
        for name in ("kind", "state", "accepts", "exit", "specific", "checkpoint", "hint")
    ]


class Runnable(Protocol):
    def run(self, pipe: str) -> None: ...
    def stop(self) -> None: ...


class Native:
    """The four functions used. Tests replace this object."""

    def dispatch(self, main: Any) -> bool:
        table = (_Entry * 2)(_Entry(SERVICE_NAME, main), _Entry(None, _Main()))
        return bool(api("advapi32", "StartServiceCtrlDispatcherW", w.BOOL, _P)(table))

    def register(self, control: Any) -> Any:
        return api("advapi32", "RegisterServiceCtrlHandlerExW", _P, w.LPCWSTR, _Control, _P)(
            SERVICE_NAME, control, None
        )

    def report(self, handle: Any, status: Any) -> None:
        api("advapi32", "SetServiceStatus", w.BOOL, _P, _P)(handle, c.byref(status))


def serve(gateway: Callable[[], Runnable], native: Native | None = None) -> int:
    """Run as a service. Outside the service manager this returns 1 and does nothing."""
    windows = native or Native()
    running: list[Runnable] = []
    handles: list[Any] = []

    def report(state: int, code: int = 0) -> None:
        windows.report(
            handles[0],
            _Status(0x10, state, _ACCEPT if state == _RUNNING else 0, _FAILED if code else 0, code),
        )

    @_Control
    def control(code: int, _: int, __: Any, ___: Any) -> int:
        if code in (1, 5):
            report(_STOP_PENDING)
            for item in running:
                item.stop()
            return 0
        return 0 if code == 4 else 120  # Interrogate, else ERROR_CALL_NOT_IMPLEMENTED.

    @_Main
    def main(count: int, arguments: Any) -> None:
        handle = windows.register(control)
        if not handle:
            return
        handles.append(handle)
        failure = 0
        try:
            # The core passes one argument: this run's pipe name. Its format and the pipe's owner
            # are checked before use.
            if count != 2:
                raise RuntimeError("Expected one pipe name.")
            running.append(gateway())
            report(_RUNNING)
            running[0].run(arguments[1])
        except BaseException:
            failure = 1  # No details: the gateway has no log.
        report(_STOPPED, failure)

    return 0 if windows.dispatch(main) else 1
