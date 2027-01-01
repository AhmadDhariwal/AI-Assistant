"""Read the actual Windows TCP listener identity without changing network policy."""

import ctypes as c
import socket
from ctypes import wintypes as w
from struct import Struct

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.storage.ownership import _api

_V4 = Struct("<IIIIII")
_V6 = Struct("<16sII16sIIII")


def ollama_listener_pid() -> int:
    """Require exactly one port 11434 listener, bound to 127.0.0.1."""
    table = _api(
        c.WinDLL("iphlpapi", use_last_error=True),
        "GetExtendedTcpTable",
        [c.c_void_p, c.POINTER(w.ULONG), w.BOOL, w.ULONG, c.c_int, w.ULONG],
        w.DWORD,
    )
    owners: list[int] = []
    for family, layout in ((socket.AF_INET, _V4), (socket.AF_INET6, _V6)):
        size = w.ULONG()
        if table(None, c.byref(size), False, family, 3, 0) != 122:
            raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
        if not 4 <= size.value <= 8 * 1024**2:
            raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
        rows = c.create_string_buffer(size.value)
        if table(rows, c.byref(size), False, family, 3, 0) != 0:
            raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
        count = int.from_bytes(rows.raw[:4], "little")
        if 4 + count * layout.size > size.value:
            raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
        for row in layout.iter_unpack(rows.raw[4 : 4 + count * layout.size]):
            address, port, pid = (
                (row[1], row[2], row[5]) if family == socket.AF_INET else (row[0], row[2], row[7])
            )
            if socket.ntohs(port & 0xFFFF) != 11434:
                continue
            if family != socket.AF_INET or address != 0x0100007F or pid <= 0:
                raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
            owners.append(pid)
    if len(owners) != 1:
        raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
    return owners[0]
