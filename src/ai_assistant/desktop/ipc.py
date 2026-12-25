"""Single-instance Windows byte pipes with explicit logon ACL and cancellable I/O."""

import asyncio
import ctypes as c
import os
import re
from ctypes import wintypes as w
from secrets import token_hex

from ai_assistant.desktop.protocol import IO_SECONDS, MAX_FRAME, IPCError
from ai_assistant.storage.ownership import _api
from ai_assistant.tools.windows_lpac import SIZE, P, Security

PIPE_PREFIX = "\\\\.\\pipe\\ai-assistant-desktop-"
_INVALID = P(-1).value
# SYNCHRONIZE | FILE_READ_ATTRIBUTES | FILE_WRITE_DATA | FILE_READ_DATA:
# omits FILE_CREATE_PIPE_INSTANCE (0x0004), READ_CONTROL, WRITE_ATTRIBUTES, and EA rights.
_PIPE_CLIENT_DACL = 0x00100083
# SYNCHRONIZE | FILE_WRITE_DATA | FILE_READ_DATA (minimum individual client rights).
_PIPE_CLIENT_ACCESS = 0x00100003
# Buffers must survive a cancelled OVERLAPPED until the kernel signals completion.
_PENDING: list[tuple[w.HANDLE, "_Overlapped", object]] = []


class _Overlapped(c.Structure):
    _fields_ = [
        ("internal", SIZE),
        ("internal_high", SIZE),
        ("offset", w.DWORD),
        ("offset_high", w.DWORD),
        ("event", w.HANDLE),
    ]


def pipe_name() -> str:
    return PIPE_PREFIX + token_hex(16)


class WindowsPipe:
    def __init__(self) -> None:
        if os.name != "nt":
            raise IPCError("Windows pipe transport unavailable.")
        self._kernel = c.WinDLL("kernel32", use_last_error=True)
        self._handle = w.HANDLE()
        self._close = _api(self._kernel, "CloseHandle", [w.HANDLE], w.BOOL)
        self._wait = _api(self._kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        for item in _PENDING.copy():
            if self._wait(item[0], 0) == 0:
                _PENDING.remove(item)
                self._close(item[0])
        if _PENDING:
            raise IPCError("Previous pipe I/O has not quiesced.")

    @classmethod
    def server(cls, name: str, logon: str) -> "WindowsPipe":
        cls._validate_name(name)
        if not re.fullmatch(r"S-1-5-5-[0-9]+-[0-9]+", logon):
            raise IPCError("Invalid pipe logon SID.")
        pipe = cls()
        security = c.WinDLL("advapi32", use_last_error=True)
        convert = _api(
            security,
            "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, P, P],
            w.BOOL,
        )
        descriptor = P()
        # Only the enrolled logon SID with minimal read/write/sync/read-attributes rights.
        if not convert(
            f"D:P(A;;0x{_PIPE_CLIENT_DACL:08x};;;{logon})", 1, c.byref(descriptor), None
        ):
            raise IPCError("Pipe ACL unavailable.")
        try:
            attributes = Security(c.sizeof(Security), descriptor, False)
            create = _api(
                pipe._kernel,
                "CreateNamedPipeW",
                [w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, P],
                w.HANDLE,
            )
            # DUPLEX | FIRST_PIPE_INSTANCE | OVERLAPPED; byte mode | REJECT_REMOTE_CLIENTS.
            pipe._handle = create(
                name, 0x40080003, 0x8, 1, MAX_FRAME + 4, MAX_FRAME + 4, 2000, c.byref(attributes)
            )
        finally:
            _api(pipe._kernel, "LocalFree", [P], P)(descriptor)
        pipe._require_handle()
        return pipe

    @classmethod
    def client(cls, name: str) -> "WindowsPipe":
        cls._validate_name(name)
        pipe = cls()
        create = _api(
            pipe._kernel,
            "CreateFileW",
            [w.LPCWSTR, w.DWORD, w.DWORD, P, w.DWORD, w.DWORD, w.HANDLE],
            w.HANDLE,
        )
        # Specific data rights with identification-level SQOS, never GENERIC_WRITE.
        pipe._handle = create(name, _PIPE_CLIENT_ACCESS, 0, None, 3, 0x40110000, None)
        pipe._require_handle()
        return pipe

    @staticmethod
    def _validate_name(name: str) -> None:
        if not re.fullmatch(re.escape(PIPE_PREFIX) + r"[0-9a-f]{32}", name):
            raise IPCError("Invalid local pipe name.")

    def _require_handle(self) -> None:
        if not self._handle or self._handle == _INVALID:
            raise IPCError("Windows pipe unavailable.")

    def peer_pid(self, *, server: bool) -> int:
        self._require_handle()
        name = "GetNamedPipeClientProcessId" if server else "GetNamedPipeServerProcessId"
        query = _api(self._kernel, name, [w.HANDLE, P], w.BOOL)
        pid = w.ULONG()
        if not query(self._handle, c.byref(pid)) or not pid.value:
            raise IPCError("Windows pipe peer unavailable.")
        return pid.value

    async def connect(self, *, timeout: float) -> None:
        await self._operation("ConnectNamedPipe", None, 0, timeout=timeout)

    async def read(self, count: int) -> bytes:
        if not 0 < count <= MAX_FRAME:
            raise IPCError("Invalid pipe read size.")
        buffer = c.create_string_buffer(count)
        length = await self._operation("ReadFile", buffer, count)
        return buffer.raw[:length]

    async def write(self, data: bytes) -> None:
        if not 0 < len(data) <= MAX_FRAME + 4:
            raise IPCError("Invalid pipe write size.")
        buffer = c.create_string_buffer(data)
        if await self._operation("WriteFile", buffer, len(data)) != len(data):
            raise IPCError("Incomplete pipe write.")

    async def _operation(
        self, name: str, buffer: c.Array[c.c_char] | None, size: int, *, timeout: float = IO_SECONDS
    ) -> int:
        self._require_handle()
        event = _api(self._kernel, "CreateEventW", [P, w.BOOL, w.BOOL, w.LPCWSTR], w.HANDLE)(
            None, True, False, None
        )
        if not event:
            raise IPCError("Pipe completion event unavailable.")
        request = _Overlapped(event=event)
        address = c.byref(request)
        result = _api(self._kernel, "GetOverlappedResult", [w.HANDLE, P, P, w.BOOL], w.BOOL)
        count = w.DWORD()
        pending = False
        try:
            if name == "ConnectNamedPipe":
                started = _api(self._kernel, name, [w.HANDLE, P], w.BOOL)(self._handle, address)
            else:
                started = _api(self._kernel, name, [w.HANDLE, P, w.DWORD, P, P], w.BOOL)(
                    self._handle, buffer, size, None, address
                )
            if not started:
                error = c.get_last_error()
                if name == "ConnectNamedPipe" and error == 535:  # ERROR_PIPE_CONNECTED
                    return 0
                if error != 997:  # ERROR_IO_PENDING
                    raise IPCError("Windows pipe operation failed.")
                pending = True
                async with asyncio.timeout(timeout):
                    while (state := self._wait(event, 0)) == 258:
                        await asyncio.sleep(0.005)
                if state != 0:
                    raise IPCError("Windows pipe completion failed.")
                pending = False
            if not result(self._handle, address, c.byref(count), False):
                raise IPCError("Windows pipe operation failed.")
            return count.value
        finally:
            if pending:
                _api(self._kernel, "CancelIoEx", [w.HANDLE, P], w.BOOL)(self._handle, address)
            if pending and self._wait(event, 0) != 0:
                _PENDING.append((event, request, buffer))
            else:
                self._close(event)

    def close(self) -> None:
        if self._handle and self._handle != _INVALID:
            self._close(self._handle)
            self._handle = w.HANDLE()
