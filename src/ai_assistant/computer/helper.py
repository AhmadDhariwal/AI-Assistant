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
# One number and one text, completely encoded. No other link of WhatsApp and no web address.
_CHAT = re.compile(
    r"whatsapp://send\?phone=[1-9][0-9]{7,14}&text=(?:[A-Za-z0-9._~-]|%[0-9A-F]{2})+"
)
_CHAT_LIMIT = 2000
WHATSAPP = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"  # The app from the Microsoft Store.
# The two parts of Windows that start an app from a package.
_PACKAGE_STARTERS = {
    "{4ED3A719-CEA8-4BD9-910D-E252F997AFC2}",
    "{A56A841F-E974-45C1-8001-7E3F8A085917}",
}
_COMMAND, _EXECUTABLE, _DELEGATE, _PROGRAM_ID, _APP_ID = 1, 2, 18, 20, 21
_NONE = 0x80070483  # "There is no such entry". Every other error means: not certain.
_FROM_STORE = 3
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


def _folder(target: str) -> dict[str, str]:
    """Open one real directory (never a file or reparse point) in Windows Explorer.

    Precondition: ``ComputerControl`` holds the directory and its ancestors with ``_SHARE_READ``
    so they cannot be renamed, deleted, or replaced between this check and ``_open``.
    """
    try:
        info = os.lstat(target)
    except OSError:
        return _refused("NOT_FOUND")
    attrs = getattr(info, "st_file_attributes", 0)
    if not (attrs & 0x10) or (attrs & 0x400):
        return _refused("BAD_JOB")
    return _open(target)


def _association(scheme: str, what: int) -> str | None:
    """One thing that Windows knows about the user's program for a kind of link. It only reads.

    None means that there is none. If the question fails in another way, this is an error.
    """
    query = _api(
        c.WinDLL("shlwapi"),
        "AssocQueryStringW",
        [w.DWORD, c.c_int, w.LPCWSTR, w.LPCWSTR, P, P],
        c.c_long,
    )
    text, size = c.create_unicode_buffer(2048), w.DWORD(2048)
    result = query(0x1000, what, scheme, "open", text, c.byref(size)) & 0xFFFFFFFF  # As a link.
    if result not in {0, _NONE}:
        raise OSError("association")
    return None if result else text.value


def _origins(family: str) -> list[int]:
    """Where each installed package of this app came from. It only reads."""
    find = _api(
        c.WinDLL("kernel32"),
        "GetPackagesByPackageFamily",
        [w.LPCWSTR, P, P, P, P],
        c.c_long,
    )
    count, length = c.c_uint32(), c.c_uint32()
    find(family, c.byref(count), None, c.byref(length), None)
    if not count.value or not length.value:
        return []
    names, text = (w.LPWSTR * count.value)(), c.create_unicode_buffer(length.value)
    if find(family, c.byref(count), names, c.byref(length), text) != 0:
        return []
    ask = _api(c.WinDLL("kernelbase"), "GetStagedPackageOrigin", [w.LPCWSTR, P], c.c_long)
    origins = []
    for name in names:
        origin = c.c_int(0)
        origins.append(origin.value if ask(name, c.byref(origin)) == 0 else 0)
    return origins


def _app_for(scheme: str) -> str | None:
    """The app from the Microsoft Store that opens this kind of link, or None if not certain.

    A classic program could write the name of another app beside its own command. So there must be
    no command at all, and the package itself must be installed from the Store.
    """
    app = _association(scheme, _APP_ID)
    if (
        app is None
        or "!" not in app
        or not re.fullmatch(r"AppX[a-z0-9]{32}", _association(scheme, _PROGRAM_ID) or "")
        or (_association(scheme, _DELEGATE) or "").upper() not in _PACKAGE_STARTERS
        or _association(scheme, _COMMAND) is not None
        or _association(scheme, _EXECUTABLE) is not None
    ):
        return None
    origins = _origins(app.partition("!")[0])
    return app if origins and set(origins) == {_FROM_STORE} else None


def _chat(link: str) -> dict[str, str]:
    """Opens the chat with the text in its box. Nothing here can send it."""
    try:
        certain = _app_for("whatsapp") == WHATSAPP
    except (OSError, AttributeError, ValueError, c.ArgumentError):
        certain = False
    return _open(link) if certain else _refused("NOT_WHATSAPP")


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


def _administrator() -> bool:
    return bool(_api(c.WinDLL("shell32"), "IsUserAnAdmin", [], w.BOOL)())


def _run(line: bytes) -> dict[str, str]:
    job = json.loads(line)
    if not line.endswith(b"\n") or set(job) != {"kind", "target"}:
        return _refused("BAD_JOB")
    kind, target = job["kind"], job["target"]
    if kind == "lock" and target == "":
        return _lock()
    if kind == "sleep" and target == "":
        return _sleep()
    patterns = {"url": _ADDRESS, "file": _PATH, "folder": _PATH, "program": _PATH, "chat": _CHAT}
    if (
        kind not in patterns
        or not patterns[kind].fullmatch(target)
        or (kind == "chat" and len(target) > _CHAT_LIMIT)
    ):
        return _refused("BAD_JOB")
    # Studio may have been started as administrator. Nothing that it opens may be one.
    if _administrator():
        return _refused("STUDIO_IS_ADMINISTRATOR")
    environment = _user_environment()
    os.environ.clear()
    os.environ.update(environment)
    if kind == "chat":
        return _chat(target)
    if kind == "folder":
        return _folder(target)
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
