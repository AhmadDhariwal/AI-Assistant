"""What the owner allowed. A missing, damaged or strange file means: everything is off."""

import json
import os
import stat
from collections.abc import Callable
from pathlib import Path
from threading import RLock
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ai_assistant.computer.addresses import NUMBER, default_search, search_template
from ai_assistant.computer.contracts import Address, Place
from ai_assistant.computer.files import Files
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_path import Identity

FILE = "computer-control.json"
_LIMIT = 256 * 1024
_ENTRIES = 20
_REPARSE = 0x400
# Letters, digits and single separators, so that a name can never look like a second command.
EntryName = Annotated[
    str, Field(max_length=40, pattern=r"^[A-Za-z0-9]+(?:[ .+_-][A-Za-z0-9]+)*\+{0,2}$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)


class _Named(_Model):
    name: EntryName
    short: list[EntryName] = Field(default_factory=list, max_length=5)

    def names(self) -> tuple[str, ...]:
        return (self.name, *self.short)


class Site(_Named):
    url: Address
    # A website without this can be opened but not searched.
    search: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def _usual_search(cls, data: Any) -> Any:
        """A line from before search addresses has no such entry. "null" means: no search."""
        if not isinstance(data, dict) or "search" in data:
            return data
        name, url = data.get("name"), data.get("url")
        if not isinstance(name, str) or not isinstance(url, str):
            return data
        return {**data, "search": default_search(name, url)}

    @model_validator(mode="after")
    def _search_is_safe(self) -> Self:
        if self.search is not None:
            search_template(self.search, self.url)
        return self


class Program(_Named):
    path: Place
    sha256: Digest


class Folder(_Model):
    name: EntryName
    path: Place
    volume: int = Field(ge=0, lt=2**64)
    file: str = Field(pattern=r"^[a-f0-9]{32}$")
    final: str = Field(min_length=1, max_length=2048, repr=False)
    change: bool = False  # "May be changed". Opening files in it does not need this.

    def identity(self) -> Identity:
        return Identity(self.volume, bytes.fromhex(self.file), self.final)


class Person(_Model):
    """For WhatsApp. The owner writes each line. Studio reads no contacts."""

    name: EntryName
    number: str = Field(max_length=16, pattern=NUMBER, repr=False)


KNOWN_SITES = [
    Site(name="YouTube", url="https://www.youtube.com/"),
    Site(name="Google", url="https://www.google.com/"),
    Site(name="GitHub", url="https://github.com/"),
]


class ComputerSettings(_Model):
    schema_version: Literal[1] = 1
    revision: int = Field(default=0, ge=0, lt=2**53)
    open: bool = False
    power: bool = False
    change: bool = False
    whatsapp: bool = False
    sites: list[Site] = Field(default_factory=lambda: list(KNOWN_SITES), max_length=_ENTRIES)
    programs: list[Program] = Field(default_factory=list, max_length=_ENTRIES)
    folders: list[Folder] = Field(default_factory=list, max_length=_ENTRIES)
    people: list[Person] = Field(default_factory=list, max_length=_ENTRIES)

    def any_on(self) -> bool:
        return self.open or self.power or self.change or self.whatsapp

    @model_validator(mode="after")
    def _names_differ(self) -> Self:
        for names in (
            [name for site in self.sites for name in site.names()],
            [name for program in self.programs for name in program.names()],
            [folder.name for folder in self.folders],
            [person.name for person in self.people],
        ):
            if len({name.casefold() for name in names}) != len(names):
                raise ValueError("NAME_USED_TWICE")
        return self


class NamedPath(_Model):
    name: EntryName
    path: Place
    change: bool = False


class NamedProgram(_Named):
    path: Place


class SettingsChange(_Model):
    """What the Settings page may send. It never sends a fingerprint."""

    revision: int = Field(ge=0, lt=2**53)
    open: bool
    power: bool
    change: bool = False
    whatsapp: bool = False
    sites: list[Site] = Field(max_length=_ENTRIES)
    programs: list[NamedProgram] = Field(max_length=_ENTRIES)
    folders: list[NamedPath] = Field(max_length=_ENTRIES)
    # Without it, for example from an older page, the list stays as it is.
    people: list[Person] | None = Field(default=None, max_length=_ENTRIES)


class SettingsRefused(RuntimeError):
    """``entry`` is the owner's own name for the line that was not accepted."""

    def __init__(self, code: str, entry: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.entry = entry


class SettingsStore:
    def __init__(self, path: Path, files: Callable[[], Files] = Files) -> None:
        self.path = path
        self._files = files
        self._lock = RLock()

    def load(self) -> tuple[ComputerSettings, bool]:
        """The settings, and whether a file was there that cannot be used."""
        with self._lock:
            try:
                info = os.lstat(self.path)
            except FileNotFoundError:
                return ComputerSettings(), False
            except OSError:
                return ComputerSettings(), True
            try:
                if (
                    not stat.S_ISREG(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & _REPARSE
                    or info.st_nlink != 1
                    or not 0 < info.st_size <= _LIMIT
                ):
                    return ComputerSettings(), True
                return ComputerSettings.model_validate_json(self.path.read_bytes()), False
            except (OSError, ValueError, ValidationError):
                return ComputerSettings(), True

    def prepare(self, change: SettingsChange) -> ComputerSettings:
        """Read and check every new line. This can take seconds, so the caller holds no lock."""
        current, _ = self.load()
        if change.revision != current.revision:
            raise SettingsRefused("SETTINGS_CHANGED")
        try:
            return ComputerSettings(
                revision=current.revision + 1,
                open=change.open,
                power=change.power,
                change=change.change,
                whatsapp=change.whatsapp,
                sites=change.sites,
                programs=[self._program(entry, current) for entry in change.programs],
                folders=[self._folder(entry, current) for entry in change.folders],
                people=current.people if change.people is None else change.people,
            )
        except ValidationError:
            raise SettingsRefused("NAME_USED_TWICE") from None

    def commit(self, prepared: ComputerSettings) -> None:
        with self._lock:
            if self.load()[0].revision != prepared.revision - 1:
                raise SettingsRefused("SETTINGS_CHANGED")
            self._write(prepared)

    def _program(self, entry: NamedProgram, current: ComputerSettings) -> Program:
        """A line that did not change keeps its fingerprint. A new one is read and checked now."""
        for known in current.programs:
            if (known.name, known.path) == (entry.name, entry.path):
                return known.model_copy(update={"short": entry.short})
        try:
            with self._files().program(entry.path) as (path, found):
                return Program(name=entry.name, short=entry.short, path=str(path), sha256=found)
        except (Denied, OSError, ValueError) as error:
            raise SettingsRefused(_reason(error, "PROGRAM_NOT_FOUND"), entry.name) from None

    def _folder(self, entry: NamedPath, current: ComputerSettings) -> Folder:
        """A line that did not change stays, so that switching off always works. ``Files`` checks
        it again at each use."""
        for known in current.folders:
            if (known.name, known.path) == (entry.name, entry.path):
                return known.model_copy(update={"change": entry.change})
        try:
            path, identity = self._files().folder(entry.path)
        except (Denied, OSError, ValueError) as error:
            raise SettingsRefused(_reason(error, "FOLDER_NOT_FOUND"), entry.name) from None
        return Folder(
            name=entry.name,
            path=str(path),
            volume=identity.volume,
            file=identity.file.hex(),
            final=identity.final,
            change=entry.change,
        )

    def _write(self, settings: ComputerSettings) -> None:
        data = json.dumps(settings.model_dump(mode="json"), ensure_ascii=True, indent=1)
        temporary = self.path.with_name(self.path.name + ".new")
        temporary.unlink(missing_ok=True)
        try:
            with temporary.open("xb") as file:
                file.write(data.encode("ascii"))
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


_REASONS = {
    "PROGRAM_FORBIDDEN",
    "PROGRAM_NOT_SUPPORTED",
    "PROGRAM_NEEDS_ADMINISTRATOR",
    "FOLDER_FORBIDDEN",
    "FOLDER_TOO_WIDE",
    "PATH_DENIED",
}


def _reason(error: Exception, otherwise: str) -> str:
    code = str(error)
    return code if isinstance(error, Denied) and code in _REASONS else otherwise
