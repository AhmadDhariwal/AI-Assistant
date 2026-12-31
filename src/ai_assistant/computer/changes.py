"""Create a folder, move and rename: through held Windows handles, and never replacing anything.

This is separate from the path guard of the tools that read for a model, so that the guard gets no
function that writes. Nothing here deletes, copies or writes into a file.
"""

import ctypes as c
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath

from ai_assistant.computer import files
from ai_assistant.computer.contracts import OPENABLE
from ai_assistant.computer.settings import ComputerSettings, Folder
from ai_assistant.computer.words import Change, CreateFolder, Kind, MoveItem, RenameItem
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.ownership import _api
from ai_assistant.storage.records import Document
from ai_assistant.tools.policy import digest
from ai_assistant.tools.registry import _KEY_EXT, _PRIVATE, Denied, relative_path
from ai_assistant.tools.windows_path import (
    _ACCESS,
    _DIRECTORY,
    _INVALID,
    _REPARSE,
    Identity,
    WindowsPathGuard,
    _Attributes,
    _Io,
    _Name,
    _Opened,
    _Standard,
    _unsafe,
)

LIMIT = 500  # Files and folders inside a folder that is moved or renamed.
_LENGTH = 240
_LOOK = 0x00100080  # Only the properties. This also works while a file is open.
_CLOUD = 0x1000 | 0x40000 | 0x400000  # Offline, or fetched when it is opened or read.

_DELETE = 0x00010000  # The right that Windows wants for a new name. Nothing is deleted with it.
_SHARE_READ, _SHARE_WRITE = 1, 2
_OPEN, _CREATE = 1, 2
_RENAME_INFORMATION = 10
# Windows says "not done" with these. Anything else is looked at again before it is believed.
_STATUS = {
    0xC0000035: "NAME_TAKEN",
    0xC0000043: "IN_USE",
    0xC0000056: "IN_USE",
    0xC0000022: "ACCESS_DENIED",
    0xC000007F: "DISK_FULL",
    0xC00000D4: "OTHER_DRIVE",
    0xC0000034: "NAME_NOT_FOUND",
    0xC000003A: "NAME_NOT_FOUND",
}


_CERTAIN = frozenset({*_STATUS.values(), "WINDOWS_REFUSED"})


class _Basic(c.Structure):
    _fields_ = [
        ("created", c.c_int64),
        ("accessed", c.c_int64),
        ("written", c.c_int64),
        ("changed", c.c_int64),
        ("attributes", w.DWORD),
    ]


class _Rename(c.Structure):
    _fields_ = [
        ("replace", c.c_ubyte),
        ("folder", w.HANDLE),
        ("bytes", w.ULONG),
        ("name", w.WCHAR * 256),
    ]


class Handles(WindowsPathGuard):
    """The few calls that change something. Each starts from a held folder, not from a text."""

    def __init__(self) -> None:
        super().__init__()
        self._set = _api(
            c.WinDLL("ntdll"),
            "NtSetInformationFile",
            [w.HANDLE, c.POINTER(_Io), c.c_void_p, w.ULONG, c.c_int],
            c.c_long,
        )

    @contextmanager
    def _entry(
        self,
        parent: _Opened,
        name: str,
        *,
        directory: bool,
        access: int = _ACCESS,
        share: int = _SHARE_READ | _SHARE_WRITE,
        disposition: int = _OPEN,
    ) -> Iterator[_Opened]:
        """One name in a held folder. Never a link, and never shared for a deletion."""
        buffer = c.create_unicode_buffer(name)
        size = len(name.encode("utf-16-le"))
        native = _Name(size, size + 2, c.addressof(buffer))
        attributes = _Attributes(
            c.sizeof(_Attributes), parent.handle, c.pointer(native), 0x1000, None, None
        )
        handle, io = w.HANDLE(), _Io()
        status = self._open(
            c.byref(handle),
            access,
            c.byref(attributes),
            c.byref(io),
            None,
            0x80 if disposition == _CREATE else 0,
            share,
            disposition,
            0x00200020 | (1 if directory else 0x40),
            None,
            0,
        )
        if status != 0 or not handle.value:
            raise Denied(_STATUS.get(status & 0xFFFFFFFF, "WINDOWS_REFUSED"))
        try:
            try:
                opened = self._inspect(handle.value)
            except Denied as error:
                # A link, or a file with more than one name.
                raise Denied(
                    "LINK_REFUSED" if str(error) == "UNSAFE_HANDLE" else str(error)
                ) from None
            if (
                opened.identity.volume != parent.identity.volume
                or opened.identity.final != parent.identity.final.rstrip("\\") + "\\" + name
                or opened.directory != directory
            ):
                raise Denied("HANDLE_IDENTITY_MISMATCH")
            yield opened
        finally:
            self._files.close(handle)

    @contextmanager
    def place(
        self,
        root: Path,
        pinned: Identity | None = None,
        names: tuple[str, ...] = (),
        passed: list[str] | None = None,
    ) -> Iterator[_Opened]:
        """A folder, held with all folders above it. Names can be added, but nothing exchanged.

        ``passed`` receives the identity of ``root`` and of each folder below it on the way.
        """
        if any(_unsafe(name) for name in (*root.parts[1:], *names)):
            raise Denied("PATH_DENIED")
        with ExitStack() as held:
            current = held.enter_context(self._drive(root))
            for name in root.parts[1:]:
                current = held.enter_context(self._entry(current, name, directory=True))
            if pinned is not None and current.identity != pinned:
                raise Denied("ROOT_IDENTITY_MISMATCH")
            passed = [] if passed is None else passed
            passed.append(identified(current.identity))
            for name in names:
                exact, _ = self.listed(current, name)
                current = held.enter_context(self._entry(current, exact, directory=True))
                passed.append(identified(current.identity))
            yield current

    def listed(self, folder: _Opened, name: str) -> tuple[str, int]:
        """The stored spelling of a name and its attributes. A link is refused."""
        found = [
            (entry, attributes)
            for entry, attributes in self._names(folder.handle)
            if _same(entry, name)
        ]
        if len(found) != 1:
            raise Denied("NAME_NOT_FOUND" if not found else "NAME_TAKEN")
        if found[0][1] & _REPARSE:
            raise Denied("LINK_REFUSED")
        return found[0]

    def free(self, folder: _Opened, name: str) -> None:
        """Only for an early answer. Windows itself refuses a taken name at the end."""
        if any(_same(entry, name) for entry, _ in self._names(folder.handle)):
            raise Denied("NAME_TAKEN")

    def properties(self, item: _Opened) -> tuple[_Basic, int]:
        basic, standard = _Basic(), _Standard()
        self._info(item.handle, 0, basic)
        self._info(item.handle, 1, standard)
        return basic, 0 if item.directory else standard.length

    def inside(self, folder: _Opened, rows: list[Document], above: str = "") -> None:
        """Everything in a folder. All handles are closed again, or Windows would not move it."""
        for name, attributes in list(self._names(folder.handle)):
            if name in {".", ".."}:
                continue
            if len(rows) >= LIMIT:
                raise Denied("TOO_MANY_ENTRIES")
            if attributes & _REPARSE:
                raise Denied("LINK_REFUSED")
            if attributes & _CLOUD:
                raise Denied("CLOUD_ONLY")
            if _private(name):
                raise Denied("PRIVATE_INSIDE")
            directory = bool(attributes & _DIRECTORY)
            with self._entry(
                folder,
                name,
                directory=directory,
                access=_ACCESS if directory else _LOOK,
                share=7,
            ) as opened:
                basic, length = self.properties(opened)
                path = f"{above}{name}"
                rows.append(
                    {
                        "name": path,
                        "identity": identified(opened.identity),
                        "bytes": length,
                        "written": basic.written,
                        "changed": basic.changed,
                    }
                )
                if directory:
                    self.inside(opened, rows, path + "/")

    def final(self, path: Path) -> str | None:
        """Where a path of Studio really is, or None if there is nothing."""
        handle = self._files.create(str(path), 0, 7, None, 3, 0x02000000, None)
        if handle in {None, _INVALID}:
            if c.get_last_error() in {2, 3}:
                return None
            raise Denied("PLACE_UNCLEAR")
        try:
            text = c.create_unicode_buffer(32768)
            if not 0 < self._files.final_path(handle, text, len(text), 1) < len(text):
                raise Denied("PLACE_UNCLEAR")
            return text.value
        finally:
            self._files.close(handle)

    @contextmanager
    def movable(self, parent: _Opened, name: str, *, directory: bool = False) -> Iterator[_Opened]:
        """One file or folder, with the right to give it a new name. Refused if it is in use."""
        with self._entry(
            parent,
            name,
            directory=directory,
            access=_ACCESS | _DELETE,
            share=_SHARE_READ | (_SHARE_WRITE if directory else 0),
        ) as opened:
            yield opened

    def create_folder(self, parent: _Opened, name: str) -> Identity:
        """One call. Windows refuses if the name exists, whatever it is."""
        with self._entry(parent, name, directory=True, disposition=_CREATE) as made:
            return made.identity

    def rename(self, handle: int, folder: _Opened, name: str) -> None:
        """One call. The item of ``handle`` gets this name in the held folder, if it is free."""
        size = len(name.encode("utf-16-le"))
        if _unsafe(name) or size > 510:
            raise Denied("PATH_DENIED")
        order, io = _Rename(0, folder.handle, size, name), _Io()
        status = self._set(
            handle, c.byref(io), c.byref(order), c.sizeof(order), _RENAME_INFORMATION
        )
        if status != 0:
            raise Denied(_STATUS.get(status & 0xFFFFFFFF, "WINDOWS_REFUSED"))

    def where(self, handle: int) -> Identity:
        """What the item is called now, asked through its own handle."""
        return self._inspect(handle).identity


def identified(identity: Identity) -> str:
    return f"{identity.volume:016x}-{int.from_bytes(identity.file, 'little'):032x}"


def _same(entry: str, name: str) -> bool:
    """For Windows "stra\u00dfe" and "strasse" are two names. ``name`` has only plain letters."""
    return entry.isascii() and entry.lower() == name.lower()


def _private(name: str) -> bool:
    """The private names of the path rule. Inside a folder, other characters are fine."""
    lower = name.lower()
    return (
        lower in _PRIVATE
        or lower.partition(".")[0].rstrip(" ") in _PRIVATE
        or lower.startswith((".env", ".git", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
        or lower.endswith(tuple(_KEY_EXT))
        or contains_credential(name)
    )


def _within(path: str, folder: str) -> bool:
    """The same place, or a place below it. Both are final paths from Windows."""
    path, folder = path.casefold().rstrip("\\"), folder.casefold().rstrip("\\")
    return path == folder or path.startswith(folder + "\\")


def _reserved(parts: Iterable[str]) -> bool:
    """A name that Windows uses for its own folders."""
    return any(part.casefold() in files._NO_FOLDER for part in parts)


def _administrator() -> bool:
    return bool(_api(c.WinDLL("shell32"), "IsUserAnAdmin", [], w.BOOL)())


def _parts(name: str) -> tuple[str, ...]:
    relative_path(name)
    parts = tuple(name.split("/"))
    if _reserved(parts):
        raise Denied("PLACE_PROTECTED")
    return parts


@dataclass(frozen=True, slots=True)
class Prepared:
    """Everything is held and checked. ``shown`` is what the owner approves."""

    shown: Document
    commit: Callable[[], Document]


class Changes:
    """Checks one change completely and then makes it with one Windows call.

    ``protected`` are Studio's own folders. ``prepared`` runs twice: for the question, and again
    directly before the change. Only if both are the same may ``commit`` be called.
    """

    def __init__(self, protected: Sequence[Path] = ()) -> None:
        self._handles = Handles()
        self._protected = tuple(protected)

    def kind(self, folder: Folder, name: str) -> Kind | None:
        """Is there a file or a folder with this name? Nothing is changed or followed."""
        relative_path(name)
        *above, last = name.split("/")
        try:
            with self._handles.place(Path(folder.path), folder.identity(), tuple(above)) as held:
                for entry, attributes in self._handles._names(held.handle):
                    if _same(entry, last):
                        return "folder" if attributes & _DIRECTORY else "file"
        except Denied as error:
            if str(error) != "NAME_NOT_FOUND":
                raise
        return None

    @contextmanager
    def prepared(self, change: Change, settings: ComputerSettings) -> Iterator[Prepared]:
        if not settings.change:
            raise Denied("SETTINGS_CHANGED")
        if _administrator():
            raise Denied("STUDIO_IS_ADMINISTRATOR")
        if isinstance(change, CreateFolder):
            if "/" in change.name:
                raise Denied("PATH_DENIED")
            (name,) = _parts(change.name)
            with self._place(change.folder, change.place, settings) as held:
                where = _described(change.folder, held)
                path = _full(change.folder, held, name)
                self._handles.free(held, name)
                yield Prepared(
                    {
                        "operation": "create a folder",
                        "becomes": f"{where}/{name}",
                        "target": path,
                        "target_folder_identity": identified(held.identity),
                    },
                    lambda: self._create(held, name),
                )
            return
        *above, last = _parts(change.item)
        with ExitStack() as stack:
            start = stack.enter_context(self._place(change.folder, "/".join(above), settings))
            old, attributes = self._handles.listed(start, last)
            if attributes & _CLOUD:
                raise Denied("CLOUD_ONLY")
            directory = bool(attributes & _DIRECTORY)
            own = start.identity.final.rstrip("\\") + "\\" + old
            self._allowed(own, old, directory, settings)
            if isinstance(change, MoveItem):
                end, name = self._target(stack, change, own, start, settings), old
            else:
                end, name = start, _new_name(change, old, directory)
            place = change.target if isinstance(change, MoveItem) else change.folder
            source, target = _full(change.folder, start, old), _full(place, end, name)
            self._handles.free(end, name)
            item = stack.enter_context(self._handles.movable(start, old, directory=directory))
            rows: list[Document] = []
            if directory:
                self._handles.inside(item, rows)
                longest = max((len(str(row["name"])) for row in rows), default=-1)
                if len(target) + 1 + longest > _LENGTH:
                    raise Denied("PATH_TOO_LONG")
            # A listed folder may have another name by now, so its identity counts too.
            listed = {identified(line.identity()) for line in settings.folders}
            if listed & {identified(item.identity), *(str(row["identity"]) for row in rows)}:
                raise Denied("CONTAINS_ALLOWED")
            basic, length = self._handles.properties(item)
            state: Document = {"written": basic.written, "changed": basic.changed}
            moves = isinstance(change, MoveItem)
            yield Prepared(
                {
                    "operation": f"{'move' if moves else 'rename'}, never replace",
                    "kind": "folder" if directory else "file",
                    "item": f"{_described(change.folder, start)}/{old}",
                    "becomes": f"{_described(place, end)}/{name}",
                    "source": source,
                    "target": target,
                    "item_identity": identified(item.identity),
                    "source_folder_identity": identified(start.identity),
                    "target_folder_identity": identified(end.identity),
                    "bytes": length + sum(int(str(row["bytes"])) for row in rows),
                    "modified": _time(basic.written),
                    "entries": len(rows),
                    "state": _state(state, rows),
                },
                lambda: self._rename(item, end, name, "moved" if moves else "renamed"),
            )

    @contextmanager
    def _place(self, folder: Folder, inside: str, settings: ComputerSettings) -> Iterator[_Opened]:
        """A held folder in which the owner allowed changes."""
        if folder not in settings.folders or not folder.change:
            raise Denied("NOT_CHANGEABLE")
        if files.too_wide(Path(folder.path)):
            raise Denied("FOLDER_TOO_WIDE")
        parts = _parts(inside) if inside else ()
        passed: list[str] = []
        with self._handles.place(Path(folder.path), folder.identity(), parts, passed) as held:
            final = held.identity.final
            # The real place counts too. A drive letter made with "subst" hides what is above it.
            if _reserved(final.split("\\")) or any(_within(final, own) for own in self._own()):
                raise Denied("PLACE_PROTECTED")
            # The nearest folder from Settings decides, not one further up that has the tick.
            lines = [line for line in settings.folders if _within(final, line.final)]
            nearest = max((line.final.count("\\") for line in lines), default=0)
            if not all(line.change for line in lines if line.final.count("\\") == nearest):
                raise Denied("NOT_CHANGEABLE")
            # The same by identity, for a listed folder that was renamed or moved since.
            for identity in reversed(passed):
                same = [
                    line for line in settings.folders if identified(line.identity()) == identity
                ]
                if not all(line.change for line in same):
                    raise Denied("NOT_CHANGEABLE")
                if same:
                    break
            yield held

    def _own(self) -> list[str]:
        return [
            final for path in self._protected if (final := self._handles.final(path)) is not None
        ]

    def _allowed(self, own: str, name: str, directory: bool, settings: ComputerSettings) -> None:
        """May this one file or folder be moved or renamed at all?"""
        if any(_within(item, own) or _within(own, item) for item in self._own()):
            raise Denied("PLACE_PROTECTED")
        if any(_within(folder.final, own) for folder in settings.folders):
            raise Denied("CONTAINS_ALLOWED")
        if not directory and _ending(name) not in OPENABLE:
            raise Denied("FILE_TYPE_DENIED")

    def _target(
        self,
        stack: ExitStack[bool | None],
        change: MoveItem,
        own: str,
        start: _Opened,
        settings: ComputerSettings,
    ) -> _Opened:
        end = stack.enter_context(self._place(change.target, change.place, settings))
        if end.identity.volume != start.identity.volume:
            raise Denied("OTHER_DRIVE")
        if end.identity == start.identity:
            raise Denied("SAME_PLACE")
        if _within(end.identity.final, own):
            raise Denied("INTO_ITSELF")
        return end

    def _create(self, folder: _Opened, name: str) -> Document:
        try:
            self._handles.create_folder(folder, name)
        except Denied as error:
            if str(error) in _CERTAIN:
                return {"state": "refused", "code": str(error)}
            raise
        return {"state": "created"}

    def _rename(self, item: _Opened, folder: _Opened, name: str, done: str) -> Document:
        """The answer comes from the item's own handle, not from the call alone."""
        code = ""
        try:
            self._handles.rename(item.handle, folder, name)
        except Denied as error:
            code = str(error)
        now = self._handles.where(item.handle)
        if code and now == item.identity:
            return {"state": "refused", "code": code}
        if (now.volume, now.file) != (item.identity.volume, item.identity.file) or (
            now.final != folder.identity.final.rstrip("\\") + "\\" + name
        ):
            raise RuntimeError("The item is in a place that nobody asked for.")
        return {"state": done}


def _ending(name: str) -> str:
    return PureWindowsPath(name).suffix.lower().removeprefix(".")


def _new_name(change: RenameItem, old: str, directory: bool) -> str:
    if "/" in change.name:
        raise Denied("PATH_DENIED")
    (name,) = _parts(change.name)
    if name.casefold() == old.casefold():
        raise Denied("SAME_NAME")
    if not directory and _ending(name) != _ending(old):
        raise Denied("ENDING_CHANGED")
    return name


def _below(folder: Folder, held: _Opened) -> str:
    return held.identity.final[len(folder.final.rstrip("\\")) :].strip("\\")


def _described(folder: Folder, held: _Opened) -> str:
    """ "Work/2026", with the names as Windows stores them."""
    return "/".join((folder.name, *filter(None, _below(folder, held).split("\\"))))


def _full(folder: Folder, held: _Opened, name: str) -> str:
    path = str(Path(folder.path) / _below(folder, held) / name)
    if len(path) > _LENGTH:
        raise Denied("PATH_TOO_LONG")
    return path


def _time(value: int) -> str:
    try:
        at = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=value // 10)
    except OverflowError:
        raise Denied("DATE_NOT_USABLE") from None
    return at.isoformat(timespec="seconds")


def _state(own: Document, rows: list[Document]) -> str:
    """One fingerprint of the times of the item and of everything inside it."""
    found = digest(own)
    for row in sorted(rows, key=lambda row: str(row["name"])):
        found = digest({"before": found, "next": row})
    return found
