"""The gateway pipe: one instance, no remote clients, proven identity at both ends.

Blocking calls run in worker threads. ``close`` wakes them. The desktop and voice pipes in
ai_assistant.desktop.ipc are separate and unchanged.
"""

import ctypes as c
import re
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes as w
from functools import cache
from secrets import token_hex
from threading import Lock
from typing import Any

from ai_assistant.remote.clock import awake
from ai_assistant.remote.wire import MAX_FRAME, WireError, size

PREFIX = "\\\\.\\pipe\\ai-assistant-remote-"
IO_SECONDS = 2.0
_P = c.c_void_p
_INVALID = _P(-1).value
# SYNCHRONIZE | READ_CONTROL | FILE_READ_ATTRIBUTES | FILE_WRITE_DATA | FILE_READ_DATA.
# No FILE_CREATE_PIPE_INSTANCE (4), WRITE_DAC or WRITE_OWNER.
_CLIENT_ALLOWED = 0x00120083
_CLIENT_ACCESS = 0x00120003
_NAME = re.compile(re.escape(PREFIX) + r"[0-9a-f]{32}")
_SID = re.compile(r"S-1-5-(?:80-\d+-\d+-\d+-\d+-\d+|21-\d+-\d+-\d+-\d+)")


class PipeError(WireError):
    """An intentionally short pipe failure."""


class PipeTimeout(PipeError):
    pass


class _Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("internal_high", c.c_size_t),
        ("offset", w.DWORD),
        ("offset_high", w.DWORD),
        ("event", w.HANDLE),
    ]


class _Security(c.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", _P), ("inherit", w.BOOL)]


@cache
def _dll(name: str) -> Any:
    return c.WinDLL(name, use_last_error=True)


@cache
def api(library: str, name: str, result: Any, *arguments: Any) -> Any:
    function = getattr(_dll(library), name)
    function.argtypes, function.restype = list(arguments), result
    return function


def close_handle(handle: Any) -> None:
    api("kernel32", "CloseHandle", w.BOOL, w.HANDLE)(handle)


def _event() -> w.HANDLE:
    handle = api("kernel32", "CreateEventW", w.HANDLE, _P, w.BOOL, w.BOOL, w.LPCWSTR)(
        None, True, False, None
    )
    if not handle:
        raise PipeError("PIPE_UNAVAILABLE")
    return w.HANDLE(handle)


def _sid_text(sid: Any) -> str:
    text = w.LPWSTR()
    if not api("advapi32", "ConvertSidToStringSidW", w.BOOL, _P, _P)(sid, c.byref(text)):
        raise PipeError("IDENTITY_UNAVAILABLE")
    try:
        return text.value or ""
    finally:
        api("kernel32", "LocalFree", _P, _P)(c.cast(text, _P))


def _token_user(token: w.HANDLE) -> str:
    buffer, length = c.create_string_buffer(256), w.DWORD()
    query = api("advapi32", "GetTokenInformation", w.BOOL, w.HANDLE, c.c_int, _P, w.DWORD, _P)
    if not query(token, 1, buffer, len(buffer), c.byref(length)):
        raise PipeError("IDENTITY_UNAVAILABLE")
    return _sid_text(_P.from_buffer(buffer))


def current_user_sid() -> str:
    token = w.HANDLE()
    process = api("kernel32", "GetCurrentProcess", w.HANDLE)()
    if not api("advapi32", "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, _P)(
        process, 8, c.byref(token)
    ):
        raise PipeError("IDENTITY_UNAVAILABLE")
    try:
        return _token_user(token)
    finally:
        close_handle(token)


def new_name() -> str:
    return PREFIX + token_hex(16)


def _check_name(name: str) -> None:
    if not _NAME.fullmatch(name):
        raise PipeError("INVALID_PIPE_NAME")


class Pipe:
    def __init__(self, handle: Any) -> None:
        if not handle or handle == _INVALID:
            raise PipeError("PIPE_UNAVAILABLE")
        self._handle = w.HANDLE(handle)
        self._lock = Lock()
        self._users = 0
        self._closed = False
        try:
            self._stop = _event()
        except BaseException:
            close_handle(self._handle)
            raise

    @classmethod
    def server(cls, name: str, *, client_sid: str) -> "Pipe":
        """Create the only instance. The owner is stated, so the gateway can check it."""
        _check_name(name)
        if not _SID.fullmatch(client_sid):
            raise PipeError("INVALID_IDENTITY")
        descriptor = _P()
        sddl = f"O:{current_user_sid()}D:P(A;;0x{_CLIENT_ALLOWED:08x};;;{client_sid})"
        convert = api(
            "advapi32",
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            w.BOOL,
            w.LPCWSTR,
            w.DWORD,
            _P,
            _P,
        )
        if not convert(sddl, 1, c.byref(descriptor), None):
            raise PipeError("PIPE_UNAVAILABLE")
        try:
            attributes = _Security(c.sizeof(_Security), descriptor, False)
            create = api("kernel32", "CreateNamedPipeW", w.HANDLE, w.LPCWSTR, *([w.DWORD] * 6), _P)
            # DUPLEX | FIRST_PIPE_INSTANCE | OVERLAPPED; bytes | REJECT_REMOTE_CLIENTS; 1 instance.
            handle = create(
                name, 0x40080003, 0x8, 1, MAX_FRAME + 4, MAX_FRAME + 4, 2000, c.byref(attributes)
            )
        finally:
            api("kernel32", "LocalFree", _P, _P)(descriptor)
        return cls(handle)

    @classmethod
    def client(cls, name: str, *, owner_sid: str) -> "Pipe":
        """Open the pipe and prove who created it before any byte is sent."""
        _check_name(name)
        create = api(
            "kernel32",
            "CreateFileW",
            w.HANDLE,
            w.LPCWSTR,
            w.DWORD,
            w.DWORD,
            _P,
            w.DWORD,
            w.DWORD,
            w.HANDLE,
        )
        # OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION: the server may read who we
        # are but cannot act as us.
        pipe = cls(create(name, _CLIENT_ACCESS, 0, None, 3, 0x40110000, None))
        try:
            if pipe.owner() != owner_sid:
                raise PipeError("WRONG_PIPE_OWNER")
        except BaseException:
            pipe.close()
            raise
        return pipe

    @contextmanager
    def _use(self) -> Iterator[w.HANDLE]:
        """Keep the handle valid while a thread uses it; the last user closes it."""
        with self._lock:
            if self._closed:
                raise PipeError("PIPE_CLOSED")
            self._users += 1
        try:
            yield self._handle
        finally:
            with self._lock:
                self._users -= 1
                last = self._closed and self._users == 0
            if last:
                self._release()

    def _release(self) -> None:
        close_handle(self._handle)
        close_handle(self._stop)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            api("kernel32", "SetEvent", w.BOOL, w.HANDLE)(self._stop)
            idle = self._users == 0
        if idle:
            self._release()

    def owner(self) -> str:
        owner, descriptor = _P(), _P()
        query = api("advapi32", "GetSecurityInfo", w.DWORD, w.HANDLE, c.c_int, w.DWORD, *([_P] * 5))
        with self._use() as handle:
            code = query(handle, 6, 1, c.byref(owner), None, None, None, c.byref(descriptor))
        if code or not owner:
            raise PipeError("IDENTITY_UNAVAILABLE")
        try:
            return _sid_text(owner)
        finally:
            api("kernel32", "LocalFree", _P, _P)(descriptor)

    def client_pid(self) -> int:
        pid = w.ULONG()
        with self._use() as handle:
            ok = api("kernel32", "GetNamedPipeClientProcessId", w.BOOL, w.HANDLE, _P)(
                handle, c.byref(pid)
            )
        if not ok or not pid.value:
            raise PipeError("IDENTITY_UNAVAILABLE")
        return pid.value

    def client_sid(self) -> str:
        """Read the connected client's account. Needs at least one byte read from the pipe.

        Nothing else runs on this thread while it holds the client's identity.
        """
        token = w.HANDLE()
        thread = api("kernel32", "GetCurrentThread", w.HANDLE)()
        become = api("advapi32", "ImpersonateNamedPipeClient", w.BOOL, w.HANDLE)
        read = api("advapi32", "OpenThreadToken", w.BOOL, w.HANDLE, w.DWORD, w.BOOL, _P)
        with self._use() as handle:
            if not become(handle):
                raise PipeError("IDENTITY_UNAVAILABLE")
            try:
                ok = read(thread, 8, True, c.byref(token))
            finally:
                if not api("advapi32", "RevertToSelf", w.BOOL)():
                    api("kernel32", "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)(
                        api("kernel32", "GetCurrentProcess", w.HANDLE)(), 1
                    )
        if not ok:
            raise PipeError("IDENTITY_UNAVAILABLE")
        try:
            return _token_user(token)
        finally:
            close_handle(token)

    def connect(self, timeout: float) -> None:
        self._run("ConnectNamedPipe", None, 0, timeout)

    def read_frame(self, first: float | None = None) -> bytes:
        """Wait for a frame. Once it starts, all of it must arrive within the I/O limit."""
        start = self._read(4, first)
        deadline = awake() + IO_SECONDS
        header = start + self._fill(4 - len(start), deadline)
        return self._fill(size(header), deadline)

    def write(self, data: bytes) -> None:
        deadline = awake() + IO_SECONDS
        while data:
            sent = self._run(
                "WriteFile", c.create_string_buffer(data, len(data)), len(data), _until(deadline)
            )
            if not sent:
                raise PipeError("PIPE_FAILED")
            data = data[sent:]

    def _fill(self, count: int, deadline: float) -> bytes:
        parts = bytearray()
        while len(parts) < count:
            parts += self._read(count - len(parts), _until(deadline))
        return bytes(parts)

    def _read(self, count: int, timeout: float | None) -> bytes:
        buffer = c.create_string_buffer(count)
        length = self._run("ReadFile", buffer, count, timeout)
        if not length:
            raise PipeError("PIPE_FAILED")
        return buffer.raw[:length]

    def _run(self, name: str, buffer: Any, count: int, timeout: float | None) -> int:
        with self._use() as handle:
            event = _event()
            request, length = _Overlapped(event=event), w.DWORD()
            try:
                if name == "ConnectNamedPipe":
                    started = api("kernel32", name, w.BOOL, w.HANDLE, _P)(handle, c.byref(request))
                else:
                    started = api("kernel32", name, w.BOOL, w.HANDLE, _P, w.DWORD, _P, _P)(
                        handle, buffer, count, None, c.byref(request)
                    )
                error = 0 if started else c.get_last_error()
                if error == 535:  # ERROR_PIPE_CONNECTED
                    return 0
                if error not in (0, 997):  # ERROR_IO_PENDING
                    raise PipeError("PIPE_FAILED")
                # Windows does not count time asleep in this wait.
                state = api(
                    "kernel32", "WaitForMultipleObjects", w.DWORD, w.DWORD, _P, w.BOOL, w.DWORD
                )(
                    2,
                    (w.HANDLE * 2)(event, self._stop),
                    False,
                    0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000)),
                )
                if state != 0:
                    api("kernel32", "CancelIoEx", w.BOOL, w.HANDLE, _P)(handle, c.byref(request))
                # After a cancel this waits until Windows no longer uses the buffer.
                done = api("kernel32", "GetOverlappedResult", w.BOOL, w.HANDLE, _P, _P, w.BOOL)(
                    handle, c.byref(request), c.byref(length), True
                )
                if state == 258:
                    raise PipeTimeout("PIPE_TIMEOUT")
                if state != 0 or not done:
                    raise PipeError("PIPE_CLOSED")
                return length.value
            finally:
                close_handle(event)


def _until(deadline: float) -> float:
    return max(0.0, deadline - awake())
