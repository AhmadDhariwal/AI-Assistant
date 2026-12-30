"""Which programs, folders and files may be opened, checked through held Windows handles."""

import mmap
import re
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path, PureWindowsPath

from ai_assistant.computer.contracts import OPENABLE
from ai_assistant.tools.registry import Denied, relative_path
from ai_assistant.tools.windows_path import Identity, WindowsPathGuard

_PROGRAM_LIMIT = 512 * 1024 * 1024
# A large program is searched in parts, so that Emergency Stop never waits for one long search.
_PART = 1024 * 1024
_OVERLAP = 4096
_DRIVE = re.compile(r"[A-Za-z]:\\", re.ASCII)
# The manifest is XML, so its spelling is fixed. It is stored in UTF-8 or, rarely, in UTF-16.
_ELEVATED = re.compile(rb"level\s*=\s*[\"'](?:requireAdministrator|highestAvailable)[\"']")
_ELEVATED_WIDE = re.compile(
    "level".encode("utf-16-le")
    + rb"(?:\s\x00)*=\x00(?:\s\x00)*[\"']\x00(?:"
    + b"|".join(name.encode("utf-16-le") for name in ("requireAdministrator", "highestAvailable"))
    + b")"
)
_ORIGINAL = re.compile(
    b"(?:"
    + b"|".join(name.encode("utf-16-le") for name in ("OriginalFilename", "InternalName"))
    + rb")(?:\x00\x00)+((?:[^\x00]\x00){1,260})"
)
# Shells, script hosts, terminals, installers and tools that start other things or change Windows.
_NEVER = frozenset(
    "cmd powershell powershell_ise pwsh wscript cscript mshta bash sh zsh wsl wslg wslhost "
    "rundll32 regsvr32 regasm regsvcs msiexec wt windowsterminal openconsole conhost python "
    "pythonw py pyw pyshellext node deno bun java javaw javaws perl wperl ruby rubyw php "
    "php-win tclsh wish lua regedit regedt32 mmc control hh installutil msbuild csc vbc forfiles "
    "pcalua schtasks at sc certutil bitsadmin runas ftp telnet ssh putty git-bash git-cmd "
    "mintty msys2 cygwin alacritty conemu conemuc cmder hyper tabby wezterm wezterm-gui winget "
    "choco appinstaller taskmgr msconfig wmic net netsh reg dism useraccountcontrolsettings "
    "computerdefaults fodhelper eventvwr psexec procmon".split()
)
_NEVER_PREFIX = ("autohotkey", "autoit", "powershell", "python", "pwsh")
_NEVER_PART = ("setup", "install", "unins", "update", "patch")
_NO_FOLDER = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "appdata",
    "$recycle.bin",
    "system volume information",
    "recovery",
}


def local_parts(value: str) -> tuple[Path, tuple[str, ...]]:
    """A full path on a local drive: no share, no device, no stream, no '..'."""
    if not 4 <= len(value) <= 1024 or not _DRIVE.match(value) or "/" in value:
        raise Denied("PATH_DENIED")
    names = tuple(value[3:].rstrip("\\").split("\\"))
    if any(
        name in {"", ".", ".."}
        or name.endswith((".", " "))
        or any(char in '/:*?"<>|' or ord(char) < 32 for char in name)
        for name in names
    ):
        raise Denied("PATH_DENIED")
    return Path(value[:3].upper()), names


def _stem(name: str) -> str:
    return PureWindowsPath(name.casefold().removesuffix(".mui")).name.removesuffix(".exe").strip()


def known_tool(name: str) -> bool:
    """Exactly the name of a shell, script host or system tool, with or without a version."""
    stem = _stem(name)
    return stem in _NEVER or stem.rstrip("0123456789._-") in _NEVER


def forbidden_program(name: str) -> bool:
    stem = _stem(name)
    return (
        known_tool(name)
        or stem.startswith(_NEVER_PREFIX)
        or any(part in stem for part in _NEVER_PART)
    )


def _check_program(name: str, data: mmap.mmap) -> None:
    """A plain window program for this user. Console programs, shells and installers are out."""
    try:
        if data[:2] != b"MZ":
            raise Denied("PROGRAM_NOT_SUPPORTED")
        (start,) = struct.unpack_from("<I", data, 0x3C)
        if data[start : start + 4] != b"PE\0\0":
            raise Denied("PROGRAM_NOT_SUPPORTED")
        (flags,) = struct.unpack_from("<H", data, start + 22)
        (subsystem,) = struct.unpack_from("<H", data, start + 24 + 68)
    except (struct.error, IndexError):
        raise Denied("PROGRAM_NOT_SUPPORTED") from None
    if flags & 0x2000 or subsystem != 2:
        raise Denied("PROGRAM_NOT_SUPPORTED")
    names = {name}
    for begin in range(0, len(data), _PART):
        part = data[begin : begin + _PART + _OVERLAP]
        if _ELEVATED.search(part) or _ELEVATED_WIDE.search(part):
            raise Denied("PROGRAM_NEEDS_ADMINISTRATOR")
        # A match that begins in the overlap may be cut off. The next part has it completely.
        names.update(
            match[1].decode("utf-16-le", "replace")
            for match in _ORIGINAL.finditer(part)
            if match.start() < _PART
        )
    if any(forbidden_program(item) for item in names):
        raise Denied("PROGRAM_FORBIDDEN")


class Files:
    """The laptop's own files. Nothing here opens, starts or changes anything."""

    def __init__(self) -> None:
        self._guard = WindowsPathGuard()

    @contextmanager
    def program(self, path: str, expected: str | None = None) -> Iterator[tuple[Path, str]]:
        """The checked program and its fingerprint. It cannot be exchanged while this is held."""
        root, names = local_parts(path)
        if not names[-1].lower().endswith(".exe") or forbidden_program(names[-1]):
            raise Denied("PROGRAM_FORBIDDEN")
        with self._guard.hold(root, None, names, linked=True, writable=False) as held:
            exact, _, length = held
            if not 1024 <= length <= _PROGRAM_LIMIT:
                raise Denied("PROGRAM_NOT_SUPPORTED")
            with (
                exact.open("rb") as file,
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                found = sha256(data).hexdigest()
                if expected is None:
                    _check_program(exact.name, data)
                elif found != expected:
                    raise Denied("PROGRAM_CHANGED")
            yield exact, found

    def folder(self, path: str) -> tuple[Path, Identity]:
        root, names = local_parts(path)
        if any(name.casefold() in _NO_FOLDER for name in names):
            raise Denied("FOLDER_FORBIDDEN")
        with self._guard.hold(root, None, names, directory=True) as (exact, identity, _):
            return exact, identity

    @contextmanager
    def file(self, folder: Path, pinned: Identity, name: str) -> Iterator[tuple[Path, Identity]]:
        """One known document, picture, audio or video in an allowed folder."""
        relative_path(name)
        if PureWindowsPath(name).suffix.lower().removeprefix(".") not in OPENABLE:
            raise Denied("FILE_TYPE_DENIED")
        with self._guard.hold(folder, pinned, tuple(name.split("/"))) as (exact, identity, _):
            yield exact, identity
