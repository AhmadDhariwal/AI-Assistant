"""Check who signed a Windows program, through the same Windows call that Explorer uses."""

import ctypes as c
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path
from typing import Any

from ai_assistant.remote.winpipe import api, close_handle

_P = c.c_void_p
_INVALID = _P(-1).value
# WINTRUST_ACTION_GENERIC_VERIFY_V2
_ACTION = bytes.fromhex("6bc5aa0044cdd0118cc200c04fc295ee")
_ORGANIZATION = b"2.5.4.10"


class _File(c.Structure):
    _fields_ = [("size", w.DWORD), ("path", w.LPCWSTR), ("handle", w.HANDLE), ("subject", _P)]


class _Trust(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("policy", _P),
        ("sip", _P),
        ("ui", w.DWORD),
        ("revocation", w.DWORD),
        ("choice", w.DWORD),
        ("file", _P),
        ("action", w.DWORD),
        ("state", w.HANDLE),
        ("url", w.LPCWSTR),
        ("flags", w.DWORD),
        ("context", w.DWORD),
        ("settings", _P),
    ]


class _Certificate(c.Structure):
    _fields_ = [("size", w.DWORD), ("context", _P)]


def _signer(state: Any) -> str:
    provider = api("wintrust", "WTHelperProvDataFromStateData", _P, w.HANDLE)(state)
    signer = provider and api(
        "wintrust", "WTHelperGetProvSignerFromChain", _P, _P, w.DWORD, w.BOOL, w.DWORD
    )(provider, 0, False, 0)
    certificate = signer and api("wintrust", "WTHelperGetProvCertFromChain", _P, _P, w.DWORD)(
        signer, 0
    )
    if not certificate:
        return ""
    name = c.create_unicode_buffer(256)
    api("crypt32", "CertGetNameStringW", w.DWORD, _P, w.DWORD, w.DWORD, _P, w.LPWSTR, w.DWORD)(
        _Certificate.from_address(certificate).context,
        3,  # CERT_NAME_ATTR_TYPE
        0,
        c.cast(c.c_char_p(_ORGANIZATION), _P),
        name,
        len(name),
    )
    return name.value


@contextmanager
def signed_by(path: Path, organization: str) -> Iterator[None]:
    """Verify the program, and keep it from being changed or replaced while the block runs."""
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
    # GENERIC_READ, FILE_SHARE_READ only, OPEN_EXISTING.
    handle = create(str(path), 0x80000000, 1, None, 3, 0, None)
    if not handle or handle == _INVALID:
        raise OSError("The program cannot be opened.")
    try:
        file = _File(c.sizeof(_File), str(path), handle, None)
        # No window, no network revocation lookup, one file, keep the state for the signer's name.
        trust = _Trust(size=c.sizeof(_Trust), ui=2, choice=1, action=1, flags=0x1010)
        trust.file = c.cast(c.pointer(file), _P)
        action = c.create_string_buffer(_ACTION, 16)
        verify = api("wintrust", "WinVerifyTrust", w.LONG, w.HANDLE, _P, _P)
        try:
            code = verify(_INVALID, action, c.byref(trust))
            if code != 0 or _signer(trust.state) != organization:
                raise OSError("The program is not signed by the expected company.")
        finally:
            trust.action = 2  # Free the state.
            verify(_INVALID, action, c.byref(trust))
        yield
    finally:
        close_handle(handle)
