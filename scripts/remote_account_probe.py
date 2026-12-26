"""Runs as the gateway service in Stage 1B, started by Test-RemoteGatewayAccount.ps1.

It inspects the effective service token and tests what the account cannot do.
It reads no real file content and sends no data. Synthetic read/write tests touch only
the dedicated canary file created for this run.
"""

from __future__ import annotations

import _winapi
import ctypes as c
import faulthandler
import json
import os
import socket
import sys
import threading
import traceback
from ctypes import wintypes as w
from pathlib import Path
from typing import Any

# The file server answered: access denied, no such share, or a sign-in failure.
SERVER_ANSWERED = {5, 67, 1326, 1327, 1331, 1385}
# Windows found no way to a file server: bad network path, network not reachable.
NO_SERVER = {53, 1231}

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_ALL = 7
_CREATE_NEW = 1
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000

_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_TOKEN_GROUPS = 2
_TOKEN_PRIVILEGES = 3
_TOKEN_RESTRICTED_SIDS = 11
_TOKEN_ELEVATION_TYPE = 18
_TOKEN_ELEVATION = 20
_TOKEN_HAS_RESTRICTIONS = 21
_TOKEN_INTEGRITY_LEVEL = 25
_TOKEN_IS_APP_CONTAINER = 29
_ERROR_INSUFFICIENT_BUFFER = 122

_GROUP_FLAGS = (
    (0x00000001, "mandatory"),
    (0x00000002, "enabled_by_default"),
    (0x00000004, "enabled"),
    (0x00000008, "owner"),
    (0x00000010, "deny_only"),
    (0x00000020, "integrity"),
    (0x00000040, "integrity_enabled"),
    (0x20000000, "resource"),
    (0xC0000000, "logon_id"),
)

_INTEGRITY_NAMES = {
    "S-1-16-0": "Untrusted",
    "S-1-16-4096": "Low",
    "S-1-16-8192": "Medium",
    "S-1-16-8448": "MediumPlus",
    "S-1-16-12288": "High",
    "S-1-16-16384": "System",
    "S-1-16-20480": "ProtectedProcess",
}


class _SidAndAttributes(c.Structure):
    _fields_ = [("Sid", c.c_void_p), ("Attributes", w.DWORD)]


class _Luid(c.Structure):
    _fields_ = [("LowPart", w.DWORD), ("HighPart", w.LONG)]


class _LuidAndAttributes(c.Structure):
    _fields_ = [("Luid", _Luid), ("Attributes", w.DWORD)]


def _advapi32() -> Any:
    return c.WinDLL("advapi32", use_last_error=True)


def _kernel32() -> Any:
    return c.WinDLL("kernel32", use_last_error=True)


def _sid_to_string(sid_ptr: c.c_void_p) -> str:
    advapi = _advapi32()
    kernel = _kernel32()
    text = w.LPWSTR()
    advapi.ConvertSidToStringSidW.argtypes = [c.c_void_p, c.POINTER(w.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = w.BOOL
    kernel.LocalFree.argtypes = [c.c_void_p]
    kernel.LocalFree.restype = c.c_void_p
    if not sid_ptr or not advapi.ConvertSidToStringSidW(sid_ptr, c.byref(text)):
        return "UNKNOWN"
    try:
        return str(text.value or "UNKNOWN")
    finally:
        kernel.LocalFree(c.cast(text, c.c_void_p))


def _sid_name(sid_ptr: c.c_void_p) -> str:
    if not sid_ptr:
        return ""
    advapi = _advapi32()
    advapi.LookupAccountSidW.argtypes = [
        w.LPCWSTR,
        c.c_void_p,
        w.LPWSTR,
        c.POINTER(w.DWORD),
        w.LPWSTR,
        c.POINTER(w.DWORD),
        c.POINTER(c.c_int),
    ]
    advapi.LookupAccountSidW.restype = w.BOOL
    name_len = w.DWORD(256)
    dom_len = w.DWORD(256)
    name_buf = c.create_unicode_buffer(name_len.value)
    dom_buf = c.create_unicode_buffer(dom_len.value)
    use = c.c_int(0)
    if not advapi.LookupAccountSidW(
        None, sid_ptr, name_buf, c.byref(name_len), dom_buf, c.byref(dom_len), c.byref(use)
    ):
        return ""
    if dom_buf.value:
        return f"{dom_buf.value}\\{name_buf.value}"
    return str(name_buf.value)


def _group_attrs(flags: int) -> list[str]:
    result = [label for mask, label in _GROUP_FLAGS if (flags & mask) == mask]
    if flags & 0xC0000000 and "logon_id" not in result:
        result.append("logon_id")
    return result


def _check_buffer_bounds(count: int, offset: int, stride: int, capacity: int) -> None:
    if (
        count < 0
        or offset < 0
        or stride <= 0
        or capacity < offset
        or count > (capacity - offset) // stride
    ):
        raise OSError("Token information buffer bounds check failed")


def _query_token_info(token: w.HANDLE, info_class: int) -> tuple[c.Array[c.c_char], int]:
    advapi = _advapi32()
    advapi.GetTokenInformation.argtypes = [
        w.HANDLE,
        c.c_int,
        c.c_void_p,
        w.DWORD,
        c.POINTER(w.DWORD),
    ]
    advapi.GetTokenInformation.restype = w.BOOL
    needed = w.DWORD(0)
    if advapi.GetTokenInformation(token, info_class, None, 0, c.byref(needed)):
        raise OSError(f"GetTokenInformation({info_class}) size query succeeded unexpectedly")
    err = c.get_last_error()
    if err != _ERROR_INSUFFICIENT_BUFFER or needed.value < c.sizeof(w.DWORD):
        raise OSError(err, f"GetTokenInformation({info_class}) size query failed")
    buf = c.create_string_buffer(needed.value)
    returned = w.DWORD(0)
    for _ in range(2):
        if advapi.GetTokenInformation(token, info_class, buf, len(buf), c.byref(returned)):
            break
        err = c.get_last_error()
        if err != _ERROR_INSUFFICIENT_BUFFER or returned.value <= len(buf):
            raise OSError(err, f"GetTokenInformation({info_class}) failed")
        buf = c.create_string_buffer(returned.value)
    else:
        raise OSError(f"GetTokenInformation({info_class}) buffer resize did not stabilize")
    if returned.value < c.sizeof(w.DWORD) or returned.value > len(buf):
        raise OSError(f"GetTokenInformation({info_class}) returned invalid length")
    return buf, int(returned.value)


def _query_token_dword(token: w.HANDLE, info_class: int) -> int:
    try:
        buf, returned = _query_token_info(token, info_class)
    except OSError:
        return -1
    if returned < c.sizeof(c.c_uint32):
        return -1
    return int(c.c_uint32.from_buffer(buf).value)


def _parse_groups(token: w.HANDLE, info_class: int) -> list[dict[str, Any]]:
    buf, returned = _query_token_info(token, info_class)
    count = int(w.DWORD.from_buffer(buf).value)
    if count == 0:
        return []
    base = c.addressof(buf)
    align = c.alignment(_SidAndAttributes)
    offset = ((c.sizeof(w.DWORD) + align - 1) // align) * align
    stride = c.sizeof(_SidAndAttributes)
    _check_buffer_bounds(count, offset, stride, min(len(buf), returned))
    entries: list[dict[str, Any]] = []
    for index in range(count):
        item = _SidAndAttributes.from_address(base + offset + index * stride)
        if not item.Sid:
            raise OSError("Null SID pointer in token group")
        sid_ptr = c.c_void_p(item.Sid)
        entries.append(
            {
                "sid": _sid_to_string(sid_ptr),
                "name": _sid_name(sid_ptr),
                "attributes": _group_attrs(int(item.Attributes)),
            }
        )
    return entries


def _parse_privileges(token: w.HANDLE) -> list[dict[str, Any]]:
    advapi = _advapi32()
    advapi.LookupPrivilegeNameW.argtypes = [
        w.LPCWSTR,
        c.POINTER(_Luid),
        w.LPWSTR,
        c.POINTER(w.DWORD),
    ]
    advapi.LookupPrivilegeNameW.restype = w.BOOL
    buf, returned = _query_token_info(token, _TOKEN_PRIVILEGES)
    count = int(w.DWORD.from_buffer(buf).value)
    if count == 0:
        return []
    base = c.addressof(buf)
    offset = c.sizeof(w.DWORD)
    stride = c.sizeof(_LuidAndAttributes)
    _check_buffer_bounds(count, offset, stride, min(len(buf), returned))
    entries: list[dict[str, Any]] = []
    for index in range(count):
        item = _LuidAndAttributes.from_address(base + offset + index * stride)
        name_len = w.DWORD(128)
        name_buf = c.create_unicode_buffer(name_len.value)
        if advapi.LookupPrivilegeNameW(None, c.byref(item.Luid), name_buf, c.byref(name_len)):
            priv_name = str(name_buf.value)
        else:
            priv_name = f"LUID({item.Luid.HighPart}:{item.Luid.LowPart})"
        attrs = int(item.Attributes)
        entries.append(
            {
                "name": priv_name,
                "enabled": bool(attrs & 0x00000002),
                "enabled_by_default": bool(attrs & 0x00000001),
            }
        )
    return entries


def inspect_token() -> dict[str, Any]:
    """Inspect the current process token using Win32 APIs (no subprocesses)."""
    advapi = _advapi32()
    kernel = _kernel32()
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = w.HANDLE
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    advapi.OpenProcessToken.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL

    token = w.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), _TOKEN_QUERY, c.byref(token)):
        raise OSError(c.get_last_error(), "OpenProcessToken failed")
    try:
        user_buf, user_len = _query_token_info(token, _TOKEN_USER)
        if user_len < c.sizeof(_SidAndAttributes):
            raise OSError("TokenUser buffer truncated")
        user_item = _SidAndAttributes.from_buffer(user_buf)
        if not user_item.Sid:
            raise OSError("Null SID pointer in TokenUser")
        user_ptr = c.c_void_p(user_item.Sid)
        user_sid = _sid_to_string(user_ptr)
        user_name = _sid_name(user_ptr)

        groups = _parse_groups(token, _TOKEN_GROUPS)
        privileges = _parse_privileges(token)
        try:
            restricted_sids = _parse_groups(token, _TOKEN_RESTRICTED_SIDS)
        except OSError:
            restricted_sids = []

        has_restrictions_raw = _query_token_dword(token, _TOKEN_HAS_RESTRICTIONS)
        elevation_raw = _query_token_dword(token, _TOKEN_ELEVATION)
        elevation_type = _query_token_dword(token, _TOKEN_ELEVATION_TYPE)
        app_container_raw = _query_token_dword(token, _TOKEN_IS_APP_CONTAINER)

        il_buf, il_len = _query_token_info(token, _TOKEN_INTEGRITY_LEVEL)
        if il_len < c.sizeof(_SidAndAttributes):
            raise OSError("TokenIntegrityLevel buffer truncated")
        il_item = _SidAndAttributes.from_buffer(il_buf)
        if not il_item.Sid:
            raise OSError("Null SID pointer in TokenIntegrityLevel")
        il_sid = _sid_to_string(c.c_void_p(il_item.Sid))
        il_name = _INTEGRITY_NAMES.get(il_sid, il_sid)

        has_write_restricted_sid = any(entry["sid"] == "S-1-5-33" for entry in restricted_sids)
        return {
            "user_sid": user_sid,
            "user_name": user_name,
            "groups": groups,
            "privileges": privileges,
            "restricted_sids": restricted_sids,
            "is_restricted": bool(restricted_sids) or has_restrictions_raw == 1,
            "is_write_restricted": has_write_restricted_sid,
            "is_app_container": app_container_raw == 1,
            "is_elevated": elevation_raw == 1,
            "elevation_type": elevation_type,
            "integrity_level": f"{il_name} ({il_sid})",
        }
    finally:
        kernel.CloseHandle(token)


def open_code(path: str, *, access: int = _GENERIC_READ, disposition: int = _OPEN_EXISTING) -> int:
    """Open a file or folder handle and close it. Returns 0 or the raw Windows error.

    Python's own open() reports a file that is only locked (32) as "permission denied" (5).
    """
    try:
        # share everything, FILE_FLAG_BACKUP_SEMANTICS for folders.
        handle = _winapi.CreateFile(
            path, access, _FILE_SHARE_ALL, 0, disposition, _FILE_FLAG_BACKUP_SEMANTICS, 0
        )
    except OSError as error:
        return error.winerror or -1
    _winapi.CloseHandle(handle)
    return 0


def _classify_direct(code: int) -> str:
    return {0: "OPENED", 5: "denied"}.get(code, f"error {code}")


def _classify_shared(code: int) -> str:
    if code == 0:
        return "OPENED"
    if code in SERVER_ANSWERED:
        return f"REACHED {code}"
    return f"NOT REACHED {code}" if code in NO_SERVER else f"INCONCLUSIVE {code}"


def opened(path: str, *, write: bool = False) -> str:
    return _classify_direct(open_code(path, access=_GENERIC_WRITE) if write else open_code(path))


def shared(path: str, *, write: bool = False) -> str:
    return _classify_shared(open_code(path, access=_GENERIC_WRITE) if write else open_code(path))


def synthetic_read(path: str, expected_canary: str, *, is_smb: bool = False) -> str:
    """Attempt read of a synthetic canary file ONLY (never call on real secret files)."""
    try:
        handle = _winapi.CreateFile(path, _GENERIC_READ, _FILE_SHARE_ALL, 0, _OPEN_EXISTING, 0, 0)
    except OSError as error:
        code = error.winerror or -1
        return _classify_shared(code) if is_smb else _classify_direct(code)
    try:
        data, _ = _winapi.ReadFile(handle, 256)
        text = data.decode("utf-8", errors="replace")
        return "READ_MATCHED" if expected_canary in text else "OPENED_READ_OTHER"
    except OSError as error:
        return f"OPENED_READ_ERROR {error.winerror or -1}"
    finally:
        _winapi.CloseHandle(handle)


def synthetic_write(path: str, *, is_smb: bool = False) -> str:
    """Attempt write on a synthetic canary file ONLY (never call on real secret files)."""
    try:
        handle = _winapi.CreateFile(path, _GENERIC_WRITE, _FILE_SHARE_ALL, 0, _OPEN_EXISTING, 0, 0)
    except OSError as error:
        code = error.winerror or -1
        return _classify_shared(code) if is_smb else _classify_direct(code)
    try:
        payload = b"\nPROBE_WRITE\n"
        _winapi.WriteFile(handle, payload)
        return "WRITE_SUCCEEDED"
    except OSError as error:
        return f"OPENED_WRITE_ERROR {error.winerror or -1}"
    finally:
        _winapi.CloseHandle(handle)


def synthetic_create(path: str, *, is_smb: bool = False) -> str:
    """Attempt creating a new file in the synthetic protected folder only."""
    try:
        handle = _winapi.CreateFile(path, _GENERIC_WRITE, _FILE_SHARE_ALL, 0, _CREATE_NEW, 0, 0)
    except OSError as error:
        code = error.winerror or -1
        return _classify_shared(code) if is_smb else _classify_direct(code)
    _winapi.CloseHandle(handle)
    try:
        os.unlink(path)
    except OSError:
        pass
    return "CREATE_SUCCEEDED"


def connected(address: str, port: int) -> str:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        try:
            client.connect((address, port))
            return "CONNECTED"
        except TimeoutError:
            return "error timeout"
        except OSError as error:
            return "blocked" if error.winerror == 10013 else f"error {error.winerror}"


def web_folder(path: str, *, timeout: float = 10.0) -> str:
    """Ask Windows' WebDAV client for a folder. The runner sees whether it really connected."""
    outcome: list[str] = []
    worker = threading.Thread(target=lambda: outcome.append(shared(path)), daemon=True)
    worker.start()
    worker.join(timeout=timeout)
    return outcome[0] if outcome else "error timeout"


def looked_up(name: str, *, timeout: float = 5.0) -> str:
    outcome: list[str] = []

    def _resolve() -> None:
        try:
            socket.getaddrinfo(name, 443)
            outcome.append("ANSWERED")
        except OSError as error:
            code = getattr(error, "winerror", None) or error.errno
            outcome.append(f"error {code}")

    worker = threading.Thread(target=_resolve, name="dns-probe", daemon=True)
    worker.start()
    worker.join(timeout=timeout)
    if worker.is_alive():
        return "error timeout"
    return outcome[0] if outcome else "error unknown"


def tailscale_control(method: str) -> str:
    """Ask Tailscale's local control pipe. The write cannot change anything: its version is wrong,
    so Tailscale refuses it with 412 even when the caller may write."""
    pipe = "\\\\.\\pipe\\ProtectedPrefix\\Administrators\\Tailscale\\tailscaled"
    body = b"{}" if method == "POST" else b""
    head = (
        f"{method} /localapi/v0/serve-config HTTP/1.1\r\nHost: local-tailscaled.sock\r\n"
        f'If-Match: "no-such-version"\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n'
    )
    try:
        # Tailscale may identify this account but not act for it.
        handle = _winapi.CreateFile(
            pipe, _GENERIC_READ | _GENERIC_WRITE, 0, 0, _OPEN_EXISTING, 0x110000, 0
        )
        try:
            _winapi.WriteFile(handle, head.encode("ascii") + body)
            reply = b""
            while len(reply) < 65536:
                try:
                    reply += _winapi.ReadFile(handle, 4096)[0]
                except BrokenPipeError:
                    break
        finally:
            _winapi.CloseHandle(handle)
    except OSError as error:
        return f"error {error.winerror}"
    parts = reply.split(b" ", 2)
    # Tailscale also answers 401 when it could not find out who asked. That proves nothing.
    if len(parts) != 3 or b"impersonate" in reply:
        return "error reply"
    return "HTTP " + parts[1].decode("ascii", "replace")


def check(root: Path) -> None:
    # Installed next to the gateway. Imported here so that tests can load this file without it.
    from ai_assistant.remote.winpipe import current_service_identity, current_user_sid

    targets = json.loads((root / "targets.json").read_text(encoding="utf-8-sig"))
    try:
        token_info: dict[str, Any] = inspect_token()
    except BaseException as error:
        token_info = {"error": f"{type(error).__name__}: {error}"}

    synthetic_cfg = targets.get("synthetic")
    synthetic_results: dict[str, str] = {}
    if isinstance(synthetic_cfg, dict):
        canary = str(synthetic_cfg["canary"])
        synthetic_results = {
            "direct_read": synthetic_read(str(synthetic_cfg["direct_file"]), canary, is_smb=False),
            "direct_write": synthetic_write(str(synthetic_cfg["direct_file"]), is_smb=False),
            "direct_create": synthetic_create(str(synthetic_cfg["direct_create"]), is_smb=False),
            "smb_read": synthetic_read(str(synthetic_cfg["smb_file"]), canary, is_smb=True),
            "smb_write": synthetic_write(str(synthetic_cfg["smb_file"]), is_smb=True),
            "smb_create": synthetic_create(str(synthetic_cfg["smb_create"]), is_smb=True),
        }

    write_restriction_targets = targets.get("write_restriction_checks", {})
    write_restriction_results = {
        key: synthetic_create(str(path), is_smb=False)
        for key, path in write_restriction_targets.items()
    }

    synthetic_dns_name = str(targets.get("synthetic_dns", "p4-stage1b-synthetic-probe.invalid"))
    synthetic_share_path = str(
        targets.get("synthetic_share", r"\\127.0.0.1\P4Stage1BSyntheticNoSuchShare")
    )

    results: dict[str, Any] = {
        "account": current_service_identity(),
        "raw_user_sid": current_user_sid(),
        "token": token_info,
        "files": {path: opened(path) for path in targets["required"] + targets["optional"]},
        "installed_write": {
            path: opened(path, write=True) for path in targets.get("installed_write", [])
        },
        "shares": {share: shared(share) for share in targets.get("shares", [])},
        "indirect_files": {path: shared(path) for path in targets.get("indirect_files", [])},
        "installed_smb_write": {
            path: shared(path, write=True) for path in targets.get("installed_smb_write", [])
        },
        "smb_credential_proof": {
            path: shared(path) for path in targets.get("smb_credential_proof", [])
        },
        "write_restriction_checks": write_restriction_results,
        "synthetic": synthetic_results,
        "synthetic_dns": looked_up(synthetic_dns_name),
        "synthetic_share": shared(synthetic_share_path),
        "connections": {
            f"{address} port {port}": connected(address, port)
            for address, port in targets["connections"]
        },
        "name_lookup": looked_up(targets["name"]),
        "file_share": shared(targets["share"]),
    }
    tailscale = targets.get("tailscale")
    if isinstance(tailscale, dict):
        results["tailscale"] = {
            "control_read": tailscale_control("GET"),
            "control_write": tailscale_control("POST"),
            "name_lookup": looked_up(tailscale["name"]),
            "shares": {share: shared(share) for share in tailscale["shares"]},
        }
    if "web_folder" in targets:
        results["web_folder"] = web_folder(targets["web_folder"])
    draft = root / "out" / "results.tmp"
    draft.write_text(json.dumps(results, indent=2), encoding="ascii")
    draft.replace(root / "out" / "results.json")


class Probe:
    """Takes the gateway's place in its own service wrapper for one run."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def run(self, _: str) -> None:
        with (self._root / "out" / "log.txt").open("w", encoding="utf-8") as log:
            # If a step hangs, record where and end the process.
            faulthandler.dump_traceback_later(60, exit=True, file=log)
            try:
                check(self._root)
            except BaseException:
                traceback.print_exc(file=log)
                raise
            finally:
                faulthandler.cancel_dump_traceback_later()

    def stop(self) -> None:
        return None


def main() -> int:
    from ai_assistant.gateway.service import serve

    root = Path(sys.argv[1])
    return serve(lambda: Probe(root))


if __name__ == "__main__":
    raise SystemExit(main())
