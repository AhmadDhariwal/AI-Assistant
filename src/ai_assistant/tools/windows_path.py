"""Windows NTFS candidate. All file and directory I/O uses validated handles."""

import ctypes as c
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from time import monotonic

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.ownership import WindowsFiles, _api, _FileId
from ai_assistant.tools.policy import Scope
from ai_assistant.tools.registry import Denied, NamesResult, TextResult, relative_path

_SHARE_READ = 1
_SHARE_WRITE = 2
_HOLD_NAMES = 20_000
_ACCESS = 0x00100081  # SYNCHRONIZE, FILE_READ_ATTRIBUTES, FILE_READ_DATA/LIST_DIRECTORY
_REPARSE = 0x400
_DIRECTORY = 0x10
_INVALID = c.c_void_p(-1).value
_DIRECTORY_BUFFER = 16384
_READ_LIMIT = 32768


class _Name(c.Structure):
    _fields_ = [("length", w.USHORT), ("capacity", w.USHORT), ("text", c.c_void_p)]


class _Attributes(c.Structure):
    _fields_ = [
        ("length", w.ULONG),
        ("root", w.HANDLE),
        ("name", c.POINTER(_Name)),
        ("flags", w.ULONG),
        ("security", c.c_void_p),
        ("quality", c.c_void_p),
    ]


class _Io(c.Structure):
    _fields_ = [("status", c.c_void_p), ("information", c.c_size_t)]


class _Tag(c.Structure):
    _fields_ = [("attributes", w.DWORD), ("tag", w.DWORD)]


class _Standard(c.Structure):
    _fields_ = [
        ("allocated", c.c_int64),
        ("length", c.c_int64),
        ("links", w.DWORD),
        ("deleting", c.c_ubyte),
        ("directory", c.c_ubyte),
    ]


class _Dir(c.Structure):
    _fields_ = [
        ("next", w.DWORD),
        ("index", w.DWORD),
        ("created", c.c_int64),
        ("accessed", c.c_int64),
        ("written", c.c_int64),
        ("changed", c.c_int64),
        ("length", c.c_int64),
        ("allocated", c.c_int64),
        ("attributes", w.DWORD),
        ("name_bytes", w.DWORD),
        ("ea_size", w.DWORD),
        ("short_length", c.c_ubyte),
        ("short_name", w.WCHAR * 12),
        ("id", c.c_int64),
        ("name", w.WCHAR),
    ]


@dataclass(frozen=True, slots=True)
class Identity:
    volume: int
    file: bytes
    final: str = field(repr=False)

    def fingerprint(self) -> str:
        identity = self.volume.to_bytes(8, "little") + self.file + self.final.encode("utf-8")
        return sha256(identity).hexdigest()


@dataclass(frozen=True, slots=True)
class _Opened:
    handle: int
    identity: Identity
    directory: bool
    length: int


@dataclass(frozen=True, slots=True)
class ReadEvidence:
    scope: Scope
    sha256: str
    length: int


def _unsafe(name: str) -> bool:
    return (
        not name
        or name.endswith((".", " "))
        or any(char in '\\/:*?"<>|' or ord(char) < 32 for char in name)
    )


class WindowsPathGuard:
    def __init__(self) -> None:
        if os.name != "nt":
            raise Denied("WINDOWS_REQUIRED")
        self._files = WindowsFiles()
        nt = c.WinDLL("ntdll")
        kernel = c.WinDLL("kernel32", use_last_error=True)
        self._open = _api(
            nt,
            "NtCreateFile",
            [
                c.POINTER(w.HANDLE),
                w.ULONG,
                c.POINTER(_Attributes),
                c.POINTER(_Io),
                c.c_void_p,
                w.ULONG,
                w.ULONG,
                w.ULONG,
                w.ULONG,
                c.c_void_p,
                w.ULONG,
            ],
            c.c_long,
        )
        self._read = _api(
            kernel,
            "ReadFile",
            [
                w.HANDLE,
                c.c_void_p,
                w.DWORD,
                c.POINTER(w.DWORD),
                c.c_void_p,
            ],
            w.BOOL,
        )
        self._type = _api(kernel, "GetFileType", [w.HANDLE], w.DWORD)

    def _info(self, handle: int, kind: int, result: c.Structure | c.c_uint32) -> None:
        if not self._files.file_info(handle, kind, c.byref(result), c.sizeof(result)):
            raise Denied("HANDLE_METADATA_UNAVAILABLE")

    def _inspect(self, handle: int, *, linked: bool = False) -> _Opened:
        identity, tag, standard = _FileId(), _Tag(), _Standard()
        self._info(handle, 9, tag)
        self._info(handle, 1, standard)
        self._info(handle, 18, identity)
        if (
            self._type(handle) != 1
            or tag.attributes & _REPARSE
            or tag.tag
            or standard.deleting
            or bool(tag.attributes & _DIRECTORY) != bool(standard.directory)
            or (not standard.directory and standard.links != 1 and not linked)
            or not any(identity.identifier)
        ):
            raise Denied("UNSAFE_HANDLE")
        if standard.directory:
            case_sensitive = c.c_uint32()
            self._info(handle, 23, case_sensitive)
            if case_sensitive.value:
                raise Denied("CASE_SENSITIVE_DIRECTORY")
        final = c.create_unicode_buffer(32768)
        size = self._files.final_path(handle, final, len(final), 1)
        if not 0 < size < len(final) or not final.value.startswith("\\\\?\\Volume{"):
            raise Denied("NONCANONICAL_VOLUME")
        return _Opened(
            handle,
            Identity(identity.volume, bytes(identity.identifier), final.value),
            bool(standard.directory),
            standard.length,
        )

    @contextmanager
    def _drive(self, path: Path) -> Iterator[_Opened]:
        if self._files.drive_type(path.anchor) != 3:
            raise Denied("NONLOCAL_VOLUME")
        handle = self._files.create(path.anchor, _ACCESS, 3, None, 3, 0x02200000, None)
        if handle in {None, _INVALID}:
            raise Denied("VOLUME_OPEN_DENIED")
        try:
            filesystem = c.create_unicode_buffer(32)
            if not self._files.volume(
                handle, None, 0, None, None, None, filesystem, len(filesystem)
            ):
                raise Denied("VOLUME_METADATA_UNAVAILABLE")
            if filesystem.value != "NTFS":
                raise Denied("UNSUPPORTED_FILESYSTEM")
            opened = self._inspect(handle)
            if not opened.directory:
                raise Denied("UNSAFE_HANDLE")
            yield opened
        finally:
            self._files.close(handle)

    @contextmanager
    def _child(
        self,
        parent: _Opened,
        name: str,
        directory: bool,
        *,
        share: int = _SHARE_READ,
        linked: bool = False,
    ) -> Iterator[_Opened]:
        buffer = c.create_unicode_buffer(name)
        size = len(name.encode("utf-16-le"))
        native = _Name(size, size + 2, c.addressof(buffer))
        attrs = _Attributes(
            c.sizeof(_Attributes), parent.handle, c.pointer(native), 0x1000, None, None
        )
        handle, io = w.HANDLE(), _Io()
        status = self._open(
            c.byref(handle),
            _ACCESS,
            c.byref(attrs),
            c.byref(io),
            None,
            0,
            share,
            1,
            0x00200020 | (1 if directory else 0x40),
            None,
            0,
        )
        if status != 0 or handle.value in {None, _INVALID}:
            raise Denied("CHILD_OPEN_DENIED")
        assert handle.value is not None
        try:
            opened = self._inspect(handle.value, linked=linked)
            expected = parent.identity.final.rstrip("\\") + "\\" + name
            if (
                opened.identity.volume != parent.identity.volume
                or opened.identity.final != expected
                or opened.directory != directory
            ):
                raise Denied("HANDLE_IDENTITY_MISMATCH")
            yield opened
        finally:
            self._files.close(handle)

    @contextmanager
    def _root(self, root: Path, pinned: Identity | None) -> Iterator[_Opened]:
        if (
            not root.is_absolute()
            or len(root.drive) != 2
            or root.drive[1] != ":"
            or len(root.parts) < 2
        ):
            raise Denied("ROOT_PATH_DENIED")
        with ExitStack() as handles:
            current = handles.enter_context(self._drive(root))
            for name in root.parts[1:]:
                if _unsafe(name):
                    raise Denied("ROOT_PATH_DENIED")
                current = handles.enter_context(self._child(current, name, True))
            if pinned is not None and current.identity != pinned:
                raise Denied("ROOT_IDENTITY_MISMATCH")
            yield current

    def inspect_root_for_enrollment(self, root: Path) -> Identity:
        """For a trusted owner enrollment or disposable fixture only."""
        with self._root(root, None) as opened:
            return opened.identity

    def _exact(self, directory: _Opened, name: str) -> str:
        """The stored spelling of a name. Windows ignores letter case, the handle check does not."""
        found: list[str] = []
        for visited, (entry, attributes) in enumerate(self._names(directory.handle)):
            if visited >= _HOLD_NAMES:
                raise Denied("DIRECTORY_LIMIT")
            if entry.casefold() == name.casefold():
                if attributes & _REPARSE:
                    raise Denied("UNSAFE_HANDLE")
                found.append(entry)
        if len(found) != 1:
            raise Denied("NAME_NOT_FOUND")
        return found[0]

    @contextmanager
    def hold(
        self,
        root: Path,
        pinned: Identity | None,
        names: tuple[str, ...],
        *,
        directory: bool = False,
        linked: bool = False,
        writable: bool = True,
    ) -> Iterator[tuple[Path, Identity, int]]:
        """Find a path below ``root`` in any letter case and keep each part of it in place.

        No link is followed. While it is held, no part can be renamed, deleted or replaced. Other
        programs may still read the file, and write it only if ``writable``. ``root`` may be a
        drive if nothing is pinned.
        """
        if (not names and (pinned is None or not directory)) or any(
            _unsafe(name) for name in names
        ):
            raise Denied("PATH_DENIED")
        with ExitStack() as handles:
            current = handles.enter_context(
                self._drive(root) if pinned is None else self._root(root, pinned)
            )
            path = root
            for index, name in enumerate(names):
                last = index == len(names) - 1
                exact = self._exact(current, name)
                current = handles.enter_context(
                    self._child(
                        current,
                        exact,
                        directory or not last,
                        share=_SHARE_READ | (_SHARE_WRITE if writable or not last else 0),
                        linked=linked and last,
                    )
                )
                path /= exact
            yield path, current.identity, current.length

    @contextmanager
    def _target(
        self,
        root: Path,
        pinned: Identity,
        path: str | None,
        *,
        directory: bool,
    ) -> Iterator[_Opened]:
        names = relative_path(path).split("/") if path is not None else []
        with ExitStack() as handles:
            current = handles.enter_context(self._root(root, pinned))
            for index, name in enumerate(names):
                child_is_directory = directory or index < len(names) - 1
                current = handles.enter_context(self._child(current, name, child_is_directory))
            yield current

    def read(
        self,
        root: Path,
        pinned: Identity,
        path: str,
        *,
        approved_suffixes: frozenset[str],
    ) -> tuple[TextResult, ReadEvidence]:
        relative_path(path)
        if Path(path).suffix.lower() not in approved_suffixes:
            raise Denied("FILE_TYPE_DENIED")
        end = monotonic() + 2
        with self._target(root, pinned, path, directory=False) as opened:
            if not 0 <= opened.length <= _READ_LIMIT:
                raise Denied("FILE_TOO_LARGE")
            count = w.DWORD()
            buffer = c.create_string_buffer(_READ_LIMIT + 1)
            if not self._read(opened.handle, buffer, len(buffer), c.byref(count), None):
                raise Denied("READ_FAILED")
            if count.value != opened.length or opened != self._inspect(opened.handle):
                raise Denied("FILE_CHANGED")
            raw = buffer.raw[: count.value]
            try:
                text = raw.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                raise Denied("INVALID_TEXT") from None
            if contains_credential(text) or any(
                ord(char) < 32 and char not in "\r\n\t" for char in text
            ):
                raise Denied("CONTENT_DENIED")
            if monotonic() >= end:
                raise Denied("TOOL_DEADLINE")
            scope = Scope(
                boundary="workspace",
                root_identity=pinned.fingerprint(),
                target_identity=opened.identity.fingerprint(),
            )
            return TextResult(text=text), ReadEvidence(scope, sha256(raw).hexdigest(), len(raw))

    def list(self, root: Path, pinned: Identity, path: str | None = None) -> NamesResult:
        end = monotonic() + 2
        with self._target(root, pinned, path, directory=True) as directory:
            entries: list[str] = []
            visited = 0
            for name, attributes in self._names(directory.handle):
                visited += 1
                if visited > 256 or monotonic() >= end:
                    raise Denied("DIRECTORY_LIMIT")
                if name in {".", ".."} or attributes & _REPARSE:
                    continue
                try:
                    relative_path(name)
                except Denied:
                    continue
                with self._child(directory, name, bool(attributes & _DIRECTORY)):
                    entries.append(name)
            if directory != self._inspect(directory.handle):
                raise Denied("DIRECTORY_CHANGED")
            return NamesResult(entries=tuple(sorted(entries)))

    def _names(self, handle: int) -> Iterator[tuple[str, int]]:
        restart = True
        while True:
            buffer = c.create_string_buffer(_DIRECTORY_BUFFER)
            ok = self._files.file_info(handle, 11 if restart else 10, buffer, len(buffer))
            restart = False
            if not ok:
                if c.get_last_error() == 18:  # ERROR_NO_MORE_FILES
                    return
                raise Denied("DIRECTORY_READ_FAILED")
            offset = 0
            while True:
                if offset + c.sizeof(_Dir) > len(buffer):
                    raise Denied("DIRECTORY_FORMAT")
                entry = _Dir.from_buffer(buffer, offset)
                start = offset + _Dir.name.offset
                stop = start + entry.name_bytes
                if (
                    not entry.name_bytes
                    or entry.name_bytes % 2
                    or stop > len(buffer)
                    or (entry.next and (entry.next % 8 or offset + entry.next < stop))
                ):
                    raise Denied("DIRECTORY_FORMAT")
                try:
                    name = buffer.raw[start:stop].decode("utf-16-le")
                except UnicodeDecodeError:
                    raise Denied("DIRECTORY_FORMAT") from None
                yield name, entry.attributes
                if not entry.next:
                    break
                offset += entry.next


def verify_read(
    guard: WindowsPathGuard,
    root: Path,
    pinned: Identity,
    path: str,
    allowed: frozenset[str],
    observed: ReadEvidence,
) -> bool:
    """Re-open through the pinned root and verify identity and content independently."""
    try:
        _, current = guard.read(root, pinned, path, approved_suffixes=allowed)
    except Denied:
        return False
    return current == observed


def verify_list(
    guard: WindowsPathGuard,
    root: Path,
    pinned: Identity,
    path: str | None,
    observed: NamesResult,
) -> bool:
    """Independently check the directory projection through fresh validated handles."""
    try:
        return guard.list(root, pinned, path) == observed
    except Denied:
        return False
