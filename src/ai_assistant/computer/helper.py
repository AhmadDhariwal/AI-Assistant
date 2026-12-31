"""One Windows call for one job, then the end. Started by windows.py, never imported by Studio.

Only the standard library is used. The job comes as one line on standard input. Without a complete
line this program does nothing. It writes one line with what it saw.
"""

import ctypes as c
import json
import msvcrt
import os
import re
import subprocess
import sys
from ctypes import wintypes as w
from time import monotonic, sleep
from typing import Any

_PATH = re.compile(r"[A-Za-z]:\\[^\x00-\x1f/:*?\"<>|]+")
_ADDRESS = re.compile(r"https://[a-z0-9.-]+(?:[/?#][!-~]*)?")
P = c.c_void_p


def _api(dll: c.CDLL, name: str, arguments: list[object], result: object) -> Any:
    function = getattr(dll, name)
    function.argtypes = arguments
    function.restype = result
    return function


class _Execute(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("mask", w.ULONG),
        ("window", w.HWND),
        ("verb", w.LPCWSTR),
        ("file", w.LPCWSTR),
        ("parameters", w.LPCWSTR),
        ("directory", w.LPCWSTR),
        ("show", c.c_int),
        ("instance", P),
        ("list", P),
        ("class_name", w.LPCWSTR),
        ("key", P),
        ("hot_key", w.DWORD),
        ("icon", P),
        ("process", w.HANDLE),
    ]


class _SessionLevel(c.Structure):
    _fields_ = [("session", w.DWORD), ("state", c.c_int), ("flags", w.LONG)]


class _SessionInfo(c.Structure):
    # The real structure holds 64-bit times, so its second part starts at offset 8.
    _fields_ = [("level", w.DWORD), ("padding", w.DWORD), ("data", _SessionLevel)]


class _Privilege(c.Structure):
    _fields_ = [
        ("count", w.DWORD),
        ("low", w.DWORD),
        ("high", w.LONG),
        ("attributes", w.DWORD),
    ]


def _own_token(access: int) -> w.HANDLE:
    advapi = c.WinDLL("advapi32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    token = w.HANDLE()
    current = _api(kernel, "GetCurrentProcess", [], w.HANDLE)()
    opened = _api(advapi, "OpenProcessToken", [w.HANDLE, w.DWORD, P], w.BOOL)
    if not opened(current, access, c.byref(token)):
        raise OSError("token")
    return token


def _user_environment() -> dict[str, str]:
    """The signed-in user's own environment. Studio's nearly empty one never reaches a program."""
    userenv = c.WinDLL("userenv", use_last_error=True)
    block = P()
    create = _api(userenv, "CreateEnvironmentBlock", [P, w.HANDLE, w.BOOL], w.BOOL)
    if not create(c.byref(block), _own_token(0x000A), False) or block.value is None:
        raise OSError("environment")
    values: dict[str, str] = {}
    try:
        place = block.value
        while text := c.wstring_at(place):
            place += (len(text.encode("utf-16-le")) // 2 + 1) * 2
            name, equals, value = text.partition("=")
            if name and equals:
                values[name] = value
    finally:
        _api(userenv, "DestroyEnvironmentBlock", [P], w.BOOL)(block)
    return values


def _open(target: str) -> dict[str, str]:
    ole = c.WinDLL("ole32")
    shell = c.WinDLL("shell32", use_last_error=True)
    _api(ole, "CoInitializeEx", [P, w.DWORD], c.c_long)(None, 0x2 | 0x4)
    info = _Execute()
    info.size = c.sizeof(_Execute)
    info.mask = 0x100 | 0x400  # Wait for the hand-over; no message boxes.
    info.verb = "open"
    info.file = target
    info.show = 1
    if _api(shell, "ShellExecuteExW", [P], w.BOOL)(c.byref(info)):
        return {"state": "accepted"}
    error = c.get_last_error()
    return _refused(
        {2: "NOT_FOUND", 3: "NOT_FOUND", 5: "ACCESS_DENIED", 1155: "NO_PROGRAM"}.get(
            error, "WINDOWS_REFUSED"
        )
    )


def _start(path: str) -> dict[str, str]:
    try:
        process = subprocess.Popen(
            [path],
            executable=path,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            cwd=os.environ.get("USERPROFILE"),
        )
    except OSError as error:
        code = getattr(error, "winerror", None)
        return _refused(
            {
                2: "NOT_FOUND",
                5: "ACCESS_DENIED",
                740: "NEEDS_ADMINISTRATOR",
                1260: "BLOCKED_BY_POLICY",
            }.get(code or 0, "WINDOWS_REFUSED")
        )
    kernel = c.WinDLL("kernel32", use_last_error=True)
    query = _api(kernel, "QueryFullProcessImageNameW", [w.HANDLE, w.DWORD, P, P], w.BOOL)
    name, size = c.create_unicode_buffer(32768), w.DWORD(32768)
    handle = int(process._handle)  # type: ignore[attr-defined]
    same = query(handle, 0, name, c.byref(size)) and name.value.casefold() == path.casefold()
    return {"state": "started" if same else "accepted"}


def _locked() -> bool:
    wts = c.WinDLL("wtsapi32", use_last_error=True)
    query = _api(wts, "WTSQuerySessionInformationW", [w.HANDLE, w.DWORD, c.c_int, P, P], w.BOOL)
    value, size = P(), w.DWORD()
    if not query(None, 0xFFFFFFFF, 25, c.byref(value), c.byref(size)):
        return False
    try:
        if size.value < c.sizeof(_SessionInfo):
            return False
        info = c.cast(value, c.POINTER(_SessionInfo)).contents
        return bool(info.level == 1 and info.data.flags == 0)
    finally:
        _api(wts, "WTSFreeMemory", [P], None)(value)


def _lock() -> dict[str, str]:
    user = c.WinDLL("user32", use_last_error=True)
    if not _api(user, "LockWorkStation", [], w.BOOL)():
        return _refused("WINDOWS_REFUSED")
    limit = monotonic() + 5
    while monotonic() < limit:
        if _locked():
            return {"state": "locked"}
        sleep(0.1)
    return {"state": "accepted"}


def _sleep() -> dict[str, str]:
    advapi = c.WinDLL("advapi32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    power = c.WinDLL("powrprof", use_last_error=True)
    name = w.LARGE_INTEGER()
    if not _api(advapi, "LookupPrivilegeValueW", [w.LPCWSTR, w.LPCWSTR, P], w.BOOL)(
        None, "SeShutdownPrivilege", c.byref(name)
    ):
        return _refused("WINDOWS_REFUSED")
    wanted = _Privilege(1, name.value & 0xFFFFFFFF, name.value >> 32, 2)
    adjust = _api(advapi, "AdjustTokenPrivileges", [w.HANDLE, w.BOOL, P, w.DWORD, P, P], w.BOOL)
    if not adjust(_own_token(0x0028), False, c.byref(wanted), 0, None, None) or c.get_last_error():
        return _refused("WINDOWS_REFUSED")
    ticks = _api(kernel, "GetTickCount64", [], c.c_uint64)
    awake = _api(kernel, "QueryUnbiasedInterruptTime", [P], w.BOOL)

    def asleep() -> float:
        """Seconds that this computer has slept since it was started."""
        value = c.c_uint64()
        if not awake(c.byref(value)):
            return 0.0
        return float(ticks() / 1000 - value.value / 10_000_000)

    before = asleep()
    # Not hibernate, not forced, and timers may wake the laptop as usual. It returns after waking.
    if not _api(power, "SetSuspendState", [c.c_ubyte] * 3, c.c_ubyte)(0, 0, 0):
        return _refused("WINDOWS_REFUSED")
    return {"state": "slept" if asleep() - before > 0.5 else "accepted"}


def _refused(code: str) -> dict[str, str]:
    return {"state": "refused", "code": code}


def _run(line: bytes) -> dict[str, str]:
    job = json.loads(line)
    if not line.endswith(b"\n") or set(job) != {"kind", "target"}:
        return _refused("BAD_JOB")
    kind, target = job["kind"], job["target"]
    if kind == "lock" and target == "":
        return _lock()
    if kind == "sleep" and target == "":
        return _sleep()
    pattern = _ADDRESS if kind == "url" else _PATH
    if kind not in {"url", "file", "program"} or not pattern.fullmatch(target):
        return _refused("BAD_JOB")
    # Studio may have been started as administrator. Nothing that it opens may be one.
    if _api(c.WinDLL("shell32"), "IsUserAnAdmin", [], w.BOOL)():
        return _refused("STUDIO_IS_ADMINISTRATOR")
    environment = _user_environment()
    os.environ.clear()
    os.environ.update(environment)
    return _start(target) if kind == "program" else _open(target)


def main() -> None:
    for stream in (sys.stdin, sys.stdout):
        os.set_handle_inheritable(msvcrt.get_osfhandle(stream.fileno()), False)
    line = sys.stdin.buffer.readline(16384)
    if not line:
        return
    sys.stdout.write(json.dumps(_run(line)) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
