"""Pin protected Windows storage paths and hold their stable database lock."""

import ctypes
import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Any


class StorageBoundaryError(RuntimeError):
    """The storage location or ownership cannot be trusted."""


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("internal", ctypes.c_size_t),
        ("internal_high", ctypes.c_size_t),
        ("offset", wintypes.DWORD),
        ("offset_high", wintypes.DWORD),
        ("event", wintypes.HANDLE),
    ]


class _FileId(ctypes.Structure):
    _fields_ = [("volume", ctypes.c_uint64), ("identifier", ctypes.c_ubyte * 16)]


def _api(dll: Any, name: str, arguments: list[Any], result: Any) -> Any:
    function = getattr(dll, name)
    function.argtypes = arguments
    function.restype = result
    return function


class WindowsFiles:
    def __init__(self) -> None:
        if os.name != "nt":
            raise StorageBoundaryError("File-backed storage requires Windows.")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        handle = wintypes.HANDLE
        word = wintypes.DWORD
        pointer = ctypes.c_void_p
        self.create = _api(
            kernel,
            "CreateFileW",
            [wintypes.LPCWSTR, word, word, pointer, word, word, handle],
            handle,
        )
        self.close = _api(kernel, "CloseHandle", [handle], wintypes.BOOL)
        self.drive_type = _api(kernel, "GetDriveTypeW", [wintypes.LPCWSTR], word)
        self.final_path = _api(
            kernel,
            "GetFinalPathNameByHandleW",
            [handle, wintypes.LPWSTR, word, word],
            word,
        )
        self.file_info = _api(
            kernel,
            "GetFileInformationByHandleEx",
            [handle, word, pointer, word],
            wintypes.BOOL,
        )
        self.lock = _api(
            kernel,
            "LockFileEx",
            [handle, word, word, word, word, ctypes.POINTER(_Overlapped)],
            wintypes.BOOL,
        )
        self.info = _api(
            security,
            "GetSecurityInfo",
            [
                handle,
                word,
                word,
                ctypes.POINTER(pointer),
                pointer,
                ctypes.POINTER(pointer),
                pointer,
                ctypes.POINTER(pointer),
            ],
            word,
        )
        self.ace = _api(
            security,
            "GetAce",
            [pointer, word, ctypes.POINTER(pointer)],
            wintypes.BOOL,
        )
        self.equal_sid = _api(security, "EqualSid", [pointer, pointer], wintypes.BOOL)
        self.well_known_sid = _api(
            security,
            "CreateWellKnownSid",
            [word, pointer, pointer, ctypes.POINTER(word)],
            wintypes.BOOL,
        )
        self.free = _api(kernel, "LocalFree", [pointer], pointer)
        self.sid_from_string = _api(
            security,
            "ConvertStringSidToSidW",
            [wintypes.LPCWSTR, ctypes.POINTER(pointer)],
            wintypes.BOOL,
        )
        self.volume = _api(
            kernel,
            "GetVolumeInformationByHandleW",
            [handle, pointer, word, pointer, pointer, pointer, wintypes.LPWSTR, word],
            wintypes.BOOL,
        )

    @contextmanager
    def pin(self, path: Path, *, writable: bool = False) -> Iterator[int]:
        # READ_CONTROL + READ_ATTRIBUTES, or GENERIC_READ/WRITE for the stable lock or DB.
        access = 0x20080 | (0xC0000000 if writable else 0)
        disposition = 4 if writable else 3  # OPEN_ALWAYS / OPEN_EXISTING
        # Share read/write only. Prevent deletion/rename while the handle is held.
        handle = self.create(str(path), access, 3, None, disposition, 0x02200000, None)
        if handle in {None, ctypes.c_void_p(-1).value}:
            raise StorageBoundaryError("Cannot open a trusted storage handle.")
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = self.final_path(handle, buffer, len(buffer), 0)
            if (
                not 0 < size < len(buffer)
                or buffer.value.casefold() != ("\\\\?\\" + str(path)).casefold()
            ):
                raise StorageBoundaryError("Storage path is redirected or aliased.")
            _check_node(path, directory=None)
            identity = _FileId()
            if not self.file_info(handle, 18, ctypes.byref(identity), ctypes.sizeof(identity)):
                raise StorageBoundaryError("Cannot verify canonical storage identity.")
            if not any(identity.identifier):
                raise StorageBoundaryError("Storage identity is empty.")
            yield int(handle)
        finally:
            self.close(handle)

    def verify_ntfs(self, handle: int) -> None:
        filesystem = ctypes.create_unicode_buffer(32)
        if not self.volume(handle, None, 0, None, None, None, filesystem, len(filesystem)):
            raise StorageBoundaryError("Cannot verify the storage filesystem.")
        if filesystem.value != "NTFS":
            raise StorageBoundaryError("Protected file storage requires local NTFS.")

    def verify_protection(self, handle: int, *, administrator_owned: bool = False) -> None:
        self.verify_ntfs(handle)
        owner, acl, descriptor, owner_rights, creator_owner = (ctypes.c_void_p() for _ in range(5))
        try:
            if (
                self.info(
                    handle,
                    1,
                    5,
                    ctypes.byref(owner),
                    None,
                    ctypes.byref(acl),
                    None,
                    ctypes.byref(descriptor),
                )
                or not owner.value
                or not acl.value
            ):
                raise StorageBoundaryError("Cannot verify storage ACL.")
            if not self.sid_from_string(
                "S-1-3-4", ctypes.byref(owner_rights)
            ) or not self.sid_from_string("S-1-3-0", ctypes.byref(creator_owner)):
                raise StorageBoundaryError("Cannot verify owner-relative SIDs.")
            allowed = [owner, owner_rights]
            well_known = []
            for sid_type in (22, 26):  # Local System and Builtin Administrators
                sid = ctypes.create_string_buffer(68)
                size = wintypes.DWORD(len(sid))
                if not self.well_known_sid(sid_type, None, sid, ctypes.byref(size)):
                    raise StorageBoundaryError("Cannot verify a privileged SID.")
                well_known.append(sid)
            if administrator_owned and not any(self.equal_sid(owner, sid) for sid in well_known):
                raise StorageBoundaryError("Runtime policy must be administrator-owned.")
            ace_count = ctypes.c_ushort.from_address(acl.value + 4).value
            for index in range(ace_count):
                ace = ctypes.c_void_p()
                if not self.ace(acl, index, ctypes.byref(ace)) or ace.value is None:
                    raise StorageBoundaryError("Cannot inspect a storage ACL entry.")
                ace_type, flags = ctypes.string_at(ace, 2)
                if ace_type == 1:  # Deny ACE
                    continue
                if (
                    ace_type == 0
                    and flags & 0x08
                    and self.equal_sid(
                        ace.value + 8,
                        creator_owner,
                    )
                ):
                    continue
                if administrator_owned and ace_type == 0:
                    mask = ctypes.c_uint32.from_address(ace.value + 4).value
                    # Permit read/execute access to standard users without allowing policy changes.
                    if not mask & ~0xA01200A9:
                        continue
                if ace_type != 0 or not any(
                    self.equal_sid(ace.value + 8, sid) for sid in (*allowed, *well_known)
                ):
                    raise StorageBoundaryError("Storage ACL grants access outside the owner.")
        finally:
            for pointer in (descriptor, owner_rights, creator_owner):
                if pointer.value:
                    self.free(pointer)

    def verify_directory_mode(self, handle: int) -> None:
        flags = wintypes.DWORD()
        if not self.file_info(handle, 23, ctypes.byref(flags), ctypes.sizeof(flags)) or flags.value:
            raise StorageBoundaryError("Cannot verify a case-insensitive storage directory.")


def _check_node(path: Path, *, directory: bool | None, allow_missing: bool = False) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        if allow_missing:
            return
        raise
    is_directory = stat.S_ISDIR(info.st_mode)
    if (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (directory is not None and is_directory != directory)
        or (not is_directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
    ):
        raise StorageBoundaryError("Storage path is not a plain directory or single-link file.")


def check_file(path: Path, *, allow_missing: bool = False) -> None:
    _check_node(path, directory=False, allow_missing=allow_missing)


def check_directory(path: Path) -> None:
    if (
        not path.is_absolute()
        or len(path.drive) != 2
        or path.drive[1] != ":"
        or any(
            part == ".." or ":" in part or part.endswith((".", " ")) or Path(part).is_reserved()
            for part in path.parts[1:]
        )
    ):
        raise StorageBoundaryError("Storage directory must be a canonical local path.")
    for ancestor in (*reversed(path.parents), path):
        _check_node(ancestor, directory=True)


@contextmanager
def own_database(path: Path, trusted_root: Path) -> Iterator[WindowsFiles]:
    if (
        not path.is_relative_to(trusted_root)
        or path == trusted_root
        or path.is_reserved()
        or ":" in path.name
        or path.name.casefold().endswith((".", " ", "-wal", "-shm", "-journal", ".lock"))
    ):
        raise StorageBoundaryError("Database is outside the trusted storage root.")
    check_directory(path.parent)
    files = WindowsFiles()
    if files.drive_type(path.anchor) != 3:  # DRIVE_FIXED
        raise StorageBoundaryError("SQLite requires a fixed local drive.")
    lock_path = path.with_name(path.name + ".lock")
    with ExitStack() as pins:
        for ancestor in (*reversed(path.parent.parents), path.parent):
            directory = pins.enter_context(files.pin(ancestor))
            files.verify_directory_mode(directory)
            if ancestor.is_relative_to(trusted_root):
                files.verify_protection(directory)
        check_file(lock_path, allow_missing=True)
        with files.pin(lock_path, writable=True) as handle:
            check_file(lock_path)
            files.verify_protection(handle)
            if not files.lock(handle, 3, 0, 1, 0, ctypes.byref(_Overlapped())):
                raise StorageBoundaryError("Database is already owned or the lock failed.")
            for suffix in ("", "-wal", "-shm", "-journal"):
                member = path.with_name(path.name + suffix)
                check_file(member, allow_missing=True)
                if member.exists():
                    with files.pin(member) as member_handle:
                        files.verify_protection(member_handle)
            yield files
