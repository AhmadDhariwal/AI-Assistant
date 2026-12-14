"""Observe and pin the standard-user console logon associated with a pipe peer."""

import ctypes as c
import json
import os
from ctypes import wintypes as w
from pathlib import Path
from typing import Protocol

from ai_assistant.desktop.protocol import IPCError, WireModel
from ai_assistant.storage.ownership import _api

P = c.c_void_p
MEDIUM_INTEGRITY = "S-1-16-8192"


class Identity(WireModel):
    pid: int
    created: int
    image: str
    user: str
    logon: str
    session: int
    integrity: str
    elevated: bool
    ui_access: bool


def require_standard_user(peer: Identity) -> None:
    if (
        peer.pid <= 0
        or peer.created <= 0
        or peer.session <= 0
        or peer.integrity != MEDIUM_INTEGRITY
        or peer.elevated
        or peer.ui_access
        or not peer.user.startswith("S-1-")
        or not peer.logon.startswith("S-1-5-5-")
        or not peer.image
    ):
        raise IPCError("IPC requires an enrolled standard-user session.")


def validate_pair(core: Identity, agent: Identity) -> bytes:
    require_standard_user(core)
    require_standard_user(agent)
    if core.pid == agent.pid or (core.image, core.user, core.logon, core.session) != (
        agent.image,
        agent.user,
        agent.logon,
        agent.session,
    ):
        raise IPCError("IPC peer identity mismatch.")
    return json.dumps(
        [core.model_dump(), agent.model_dump()], sort_keys=True, separators=(",", ":")
    ).encode()


class Process(Protocol):
    @property
    def handle(self) -> w.HANDLE: ...
    def identity(self) -> Identity: ...
    def close(self) -> None: ...


class _SidAndAttributes(c.Structure):
    _fields_ = [("sid", P), ("attributes", w.DWORD)]


class _TokenGroups(c.Structure):
    _fields_ = [("count", w.DWORD), ("first", _SidAndAttributes)]


class _SessionLevel(c.Structure):
    # Align to the complete WTSINFOEX_LEVEL1_W layout, which includes LARGE_INTEGER fields.
    _fields_ = [
        ("session", w.DWORD),
        ("state", c.c_int),
        ("flags", w.LONG),
        ("_alignment", c.c_int64),
    ]


class _SessionInfo(c.Structure):
    _fields_ = [("level", w.DWORD), ("data", _SessionLevel)]


class WindowsIdentity:
    def __init__(self) -> None:
        if os.name != "nt":
            raise IPCError("Windows IPC is unavailable.")
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.security = c.WinDLL("advapi32", use_last_error=True)
        self.user32 = c.WinDLL("user32", use_last_error=True)
        self.wts = c.WinDLL("wtsapi32", use_last_error=True)
        self.close = _api(self.kernel, "CloseHandle", [w.HANDLE], w.BOOL)

    def pin(self, pid: int) -> Process:
        open_process = _api(self.kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
        handle = open_process(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            raise IPCError("IPC process identity unavailable.")
        return _PinnedProcess(self, pid, handle)

    def _token_info(self, token: w.HANDLE, kind: int) -> c.Array[c.c_char]:
        size = w.DWORD()
        query = _api(
            self.security, "GetTokenInformation", [w.HANDLE, c.c_int, P, w.DWORD, P], w.BOOL
        )
        query(token, kind, None, 0, c.byref(size))
        if not 0 < size.value <= 65536:
            raise IPCError("IPC process token unavailable.")
        buffer = c.create_string_buffer(size.value)
        if not query(token, kind, buffer, size, c.byref(size)):
            raise IPCError("IPC process token unavailable.")
        return buffer

    def _sid(self, sid: P) -> str:
        value = w.LPWSTR()
        convert = _api(self.security, "ConvertSidToStringSidW", [P, P], w.BOOL)
        if not convert(sid, c.byref(value)):
            raise IPCError("IPC process SID unavailable.")
        try:
            return value.value or ""
        finally:
            _api(self.kernel, "LocalFree", [P], P)(c.cast(value, P))

    def token_fields(self, process: w.HANDLE) -> tuple[str, str, int, str, bool, bool]:
        token = w.HANDLE()
        open_token = _api(self.security, "OpenProcessToken", [w.HANDLE, w.DWORD, P], w.BOOL)
        if not open_token(process, 8, c.byref(token)):
            raise IPCError("IPC process token unavailable.")
        try:
            user = self._token_info(token, 1)
            logon = self._token_info(token, 28)
            integrity = self._token_info(token, 25)
            group = _TokenGroups.from_buffer(logon)
            if group.count != 1:
                raise IPCError("IPC logon SID unavailable.")
            return (
                self._sid(_SidAndAttributes.from_buffer(user).sid),
                self._sid(group.first.sid),
                w.DWORD.from_buffer(self._token_info(token, 12)).value,
                self._sid(_SidAndAttributes.from_buffer(integrity).sid),
                bool(w.DWORD.from_buffer(self._token_info(token, 20)).value),
                bool(w.DWORD.from_buffer(self._token_info(token, 26)).value),
            )
        finally:
            self.close(token)

    def require_console(self, session: int) -> None:
        active = _api(self.kernel, "WTSGetActiveConsoleSessionId", [], w.DWORD)()
        if session <= 0 or session != active:
            raise IPCError("Interactive console session unavailable.")
        query = _api(
            self.wts, "WTSQuerySessionInformationW", [w.HANDLE, w.DWORD, c.c_int, P, P], w.BOOL
        )
        free = _api(self.wts, "WTSFreeMemory", [P], None)
        value = P()
        size = w.DWORD()
        if not query(None, session, 25, c.byref(value), c.byref(size)):
            raise IPCError("Interactive session state unavailable.")
        try:
            if size.value < c.sizeof(_SessionInfo):
                raise IPCError("Interactive session state unavailable.")
            info = c.cast(value, c.POINTER(_SessionInfo)).contents
            if (
                info.level != 1
                or info.data.session != session
                or info.data.state != 0
                or info.data.flags != 1
            ):
                raise IPCError("Interactive session is locked or disconnected.")
        finally:
            free(value)

        if not query(None, session, 16, c.byref(value), c.byref(size)):
            raise IPCError("Interactive session protocol unavailable.")
        try:
            if size.value != c.sizeof(w.WORD) or c.cast(value, c.POINTER(w.WORD))[0] != 0:
                raise IPCError("Remote interactive sessions are unavailable.")
        finally:
            free(value)

        station = _api(self.user32, "GetProcessWindowStation", [], w.HANDLE)()
        if not station or self._object_name(station) != "WinSta0":
            raise IPCError("Interactive window station unavailable.")
        desktop = _api(self.user32, "OpenInputDesktop", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)(
            0, False, 1
        )
        if not desktop:
            raise IPCError("Input desktop unavailable.")
        try:
            if self._object_name(desktop) != "Default":
                raise IPCError("Input desktop unavailable.")
        finally:
            _api(self.user32, "CloseDesktop", [w.HANDLE], w.BOOL)(desktop)

    def _object_name(self, handle: w.HANDLE) -> str:
        query = _api(
            self.user32, "GetUserObjectInformationW", [w.HANDLE, c.c_int, P, w.DWORD, P], w.BOOL
        )
        name = c.create_unicode_buffer(256)
        size = w.DWORD()
        if not query(handle, 2, name, c.sizeof(name), c.byref(size)):
            raise IPCError("Interactive desktop identity unavailable.")
        return name.value


class _PinnedProcess:
    def __init__(self, native: WindowsIdentity, pid: int, handle: w.HANDLE) -> None:
        self._native = native
        self._pid = pid
        self._handle = handle

    @property
    def handle(self) -> w.HANDLE:
        return self._handle

    def identity(self) -> Identity:
        kernel, handle = self._native.kernel, self._handle
        wait = _api(kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        if not handle or wait(handle, 0) != 258:
            raise IPCError("IPC process exited.")
        created, exited, kernel_time, user_time = (w.FILETIME() for _ in range(4))
        times = _api(kernel, "GetProcessTimes", [w.HANDLE, P, P, P, P], w.BOOL)
        if not times(handle, *(c.byref(t) for t in (created, exited, kernel_time, user_time))):
            raise IPCError("IPC process lifetime unavailable.")
        image = c.create_unicode_buffer(32768)
        size = w.DWORD(len(image))
        query = _api(kernel, "QueryFullProcessImageNameW", [w.HANDLE, w.DWORD, P, P], w.BOOL)
        if not query(handle, 0, image, c.byref(size)):
            raise IPCError("IPC process image unavailable.")
        user, logon, session, integrity, elevated, ui_access = self._native.token_fields(handle)
        return Identity(
            pid=self._pid,
            created=(created.dwHighDateTime << 32) | created.dwLowDateTime,
            image=os.path.normcase(str(Path(image.value).resolve(strict=True))),
            user=user,
            logon=logon,
            session=session,
            integrity=integrity,
            elevated=elevated,
            ui_access=ui_access,
        )

    def close(self) -> None:
        if self._handle:
            self._native.close(self._handle)
            self._handle = w.HANDLE()
