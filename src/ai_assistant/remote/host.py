"""Read and control the one gateway service, and see which program holds its port."""

import ctypes as c
import os
import socket
import time
from contextlib import ExitStack
from ctypes import wintypes as w
from pathlib import Path
from struct import Struct
from typing import Any, Protocol

from ai_assistant.remote.constants import SERVICE_NAME
from ai_assistant.remote.winpipe import api, close_handle

_P = c.c_void_p
_QUERY, _START, _STOP = 0x4, 0x10, 0x20
_NOT_INSTALLED, _NOT_ACTIVE = 1060, 1062
_STOPPED = 1
_V4 = Struct("<IIIIII")
_V6 = Struct("<16sII16sIIII")


class HostError(OSError):
    """The service manager or the port table did not answer as expected."""


class Service(Protocol):
    def installed(self) -> bool: ...
    def pid(self) -> int | None: ...
    def start(self, pipe: str) -> None: ...
    def stop(self) -> bool: ...


class WindowsService:
    """Uses only the start, stop and status rights that setup gives the owner."""

    def __init__(self, name: str = SERVICE_NAME) -> None:
        self._name = name

    def _open(self, stack: ExitStack, access: int) -> Any:
        close = api("advapi32", "CloseServiceHandle", w.BOOL, w.HANDLE)
        manager = api("advapi32", "OpenSCManagerW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, w.DWORD)(
            None, None, 1
        )
        if not manager:
            raise HostError("Service manager unavailable.")
        stack.callback(close, manager)
        service = api("advapi32", "OpenServiceW", w.HANDLE, w.HANDLE, w.LPCWSTR, w.DWORD)(
            manager, self._name, access
        )
        if not service:
            if c.get_last_error() == _NOT_INSTALLED:
                return None
            raise HostError("Service unavailable.")
        stack.callback(close, service)
        return service

    def installed(self) -> bool:
        with ExitStack() as stack:
            return self._open(stack, _QUERY) is not None

    def _status(self, service: Any) -> tuple[int, int]:
        status, needed = (w.DWORD * 9)(), w.DWORD()
        if not api("advapi32", "QueryServiceStatusEx", w.BOOL, w.HANDLE, c.c_int, _P, w.DWORD, _P)(
            service, 0, status, c.sizeof(status), c.byref(needed)
        ):
            raise HostError("Service status unavailable.")
        return status[1], status[7]

    def pid(self) -> int | None:
        with ExitStack() as stack:
            service = self._open(stack, _QUERY)
            if service is None:
                return None
            state, pid = self._status(service)
            return pid if state != _STOPPED and pid else None

    def start(self, pipe: str) -> None:
        with ExitStack() as stack:
            service = self._open(stack, _START)
            arguments = (w.LPCWSTR * 1)(pipe)
            if service is None or not api(
                "advapi32", "StartServiceW", w.BOOL, w.HANDLE, w.DWORD, _P
            )(service, 1, arguments):
                raise HostError("The gateway service did not start.")

    def stop(self) -> bool:
        """Ask the service to stop and wait up to 5 seconds for proof."""
        with ExitStack() as stack:
            service = self._open(stack, _QUERY | _STOP)
            if service is None:
                return True
            control = api("advapi32", "ControlService", w.BOOL, w.HANDLE, w.DWORD, _P)
            asked = False
            for _ in range(50):
                if self._status(service)[0] == _STOPPED:
                    return True
                if not asked:
                    # Refused while the service is still starting, so it is tried again.
                    asked = bool(control(service, 1, (w.DWORD * 7)()))
                    if not asked and c.get_last_error() == _NOT_ACTIVE:
                        return True
                time.sleep(0.1)
            return False


def listeners(port: int) -> list[tuple[str, int]]:
    """Every TCP listener on a port as (address, process ID)."""
    found: list[tuple[str, int]] = []
    table = api(
        "iphlpapi", "GetExtendedTcpTable", w.DWORD, _P, _P, w.BOOL, w.ULONG, c.c_int, w.ULONG
    )
    for family, row in ((socket.AF_INET, _V4), (socket.AF_INET6, _V6)):
        size = w.ULONG()
        for _ in range(5):  # The table can grow between the two calls.
            data = c.create_string_buffer(max(4, size.value))
            code = table(data, c.byref(size), False, int(family), 3, 0)
            if code != 122:
                break
            size.value += 4096
        if code or size.value > 8 * 1024**2:
            raise HostError("Port table unavailable.")
        count = int.from_bytes(data.raw[:4], "little")
        for values in row.iter_unpack(data.raw[4 : 4 + count * row.size]):
            if family == socket.AF_INET:
                address, raw, pid = values[1].to_bytes(4, "little"), values[2], values[5]
            else:
                address, raw, pid = values[0], values[2], values[7]
            if socket.ntohs(raw & 0xFFFF) == port:
                found.append((socket.inet_ntop(family, address), pid))
    return found


def program(pid: int) -> str:
    """File name of a process for the laptop's warning. Never its full path."""
    handle = api("kernel32", "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)(0x1000, False, pid)
    if not handle:
        return "unknown program"
    try:
        image, size = c.create_unicode_buffer(32768), w.DWORD(32768)
        query = api(
            "kernel32", "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, _P
        )
        if not query(handle, 0, image, c.byref(size)):
            return "unknown program"
        return Path(image.value).name
    finally:
        close_handle(handle)


def supported() -> bool:
    return os.name == "nt"
