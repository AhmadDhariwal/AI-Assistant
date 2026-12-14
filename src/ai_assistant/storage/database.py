"""Own thread-affine SQLite connections and serialize storage transactions."""

import os
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

from ai_assistant.config import DATA_ROOT, PROJECT_ROOT, Settings
from ai_assistant.storage.migrations import migrate, transaction, verify_schema
from ai_assistant.storage.ownership import WindowsFiles, check_directory, check_file, own_database

if TYPE_CHECKING:
    from ai_assistant.runtime.gate import ExecutionGate


class DatabaseError(RuntimeError):
    """The storage operation cannot proceed."""


def connect(path: Path | None, *, reader: bool = False) -> sqlite3.Connection:
    target = ":memory:" if path is None else path.as_uri() + ("?mode=ro" if reader else "?mode=rw")
    connection = sqlite3.connect(target, uri=path is not None, autocommit=True)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        if reader:
            connection.execute("PRAGMA query_only=ON")
        journal = "memory" if path is None else "wal"
        journal_query = "PRAGMA journal_mode" if reader else f"PRAGMA journal_mode={journal}"
        if connection.execute(journal_query).fetchone()[0] != journal:
            raise DatabaseError("SQLite journal mode does not match the storage profile.")
        _verify_settings(connection, reader=reader)
        return connection
    except BaseException:
        connection.close()
        raise


def _verify_settings(connection: sqlite3.Connection, *, reader: bool) -> None:
    for pragma, value in {
        "synchronous": 2,
        "busy_timeout": 5000,
        "foreign_keys": 1,
        "trusted_schema": 0,
        "query_only": int(reader),
    }.items():
        if connection.execute(f"PRAGMA {pragma}").fetchone()[0] != value:
            raise DatabaseError("SQLite connection settings could not be verified.")


class Database:
    """A synchronous internal boundary for short, trusted repository operations."""

    def __init__(
        self, path: Path | None = None, *, trusted_root: Path | None = None, readers: int = 2
    ) -> None:
        if not 1 <= readers <= 8 or (path is not None and trusted_root is None):
            raise ValueError("File storage requires a trusted root and a bounded reader count.")
        self._path = path
        self._backup_guard = Lock()
        self._mutex = Lock()
        self._closed = False
        with ExitStack() as resources:
            if path is not None and trusted_root is not None:
                files = resources.enter_context(own_database(path, trusted_root))
                handle = resources.enter_context(files.pin(path, writable=True))
                check_file(path)
                files.verify_protection(handle)
            self._writer = resources.enter_context(
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite-writer")
            )
            self._readers = (
                resources.enter_context(
                    ThreadPoolExecutor(max_workers=readers, thread_name_prefix="sqlite-reader")
                )
                if path is not None
                else None
            )
            self._connection = self._writer.submit(self._initialize).result()
            self._resources = resources.pop_all()

    def _initialize(self) -> sqlite3.Connection:
        from ai_assistant.runtime.gate import ExecutionGate
        from ai_assistant.storage.ledger import LedgerRecords

        connection = connect(self._path)
        try:
            migrate(connection)
            verify_schema(connection)
            with transaction(connection):
                LedgerRecords(connection).reconcile_restart(datetime.now(UTC))
            self._execution_gate = ExecutionGate()
            self._execution_gate.failed = (
                connection.execute(
                    "SELECT 1 FROM execution_attempts WHERE outcome='UNKNOWN' AND phase<>'CLOSED' "
                    "AND json_extract(launch_evidence,'$.cleanup_unconfirmed')=1 LIMIT 1"
                ).fetchone()
                is not None
            )
            return connection
        except BaseException:
            connection.close()
            raise

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def execution_gate(self) -> "ExecutionGate":
        return self._execution_gate

    @classmethod
    @contextmanager
    def open(
        cls, path: Path | None = None, *, trusted_root: Path | None = None, readers: int = 2
    ) -> Iterator["Database"]:
        database = cls(path, trusted_root=trusted_root, readers=readers)
        try:
            yield database
        finally:
            database.close()

    @classmethod
    def for_settings(
        cls, settings: Settings, *, project_root: Path | None = None
    ) -> AbstractContextManager["Database"]:
        url = settings.database_url
        if url in {":memory:", "sqlite:///:memory:"}:
            return cls.open()
        local_path = url.removeprefix("sqlite:///")
        if project_root is None:
            path = (
                Path(PROJECT_ROOT / local_path[2:])
                if local_path.startswith("./")
                else Path(local_path)
            )
            return cls.open(path, trusted_root=Path(DATA_ROOT))
        if not project_root.is_absolute():
            raise DatabaseError("Project root for storage must be absolute.")
        data_root = project_root / "data"
        path = project_root / local_path[2:] if local_path.startswith("./") else Path(local_path)
        if not path.is_relative_to(data_root) or path == data_root:
            raise DatabaseError("SQLite file must reside inside the project data directory.")
        return cls.open(path, trusted_root=data_root)

    def read[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        def read_snapshot() -> T:
            if self._path is None:
                self._connection.execute("PRAGMA query_only=ON")
                try:
                    return operation(self._connection)
                finally:
                    self._connection.execute("PRAGMA query_only=OFF")
            with closing(connect(self._path, reader=True)) as reader:
                reader.execute("BEGIN")
                try:
                    return operation(reader)
                finally:
                    if reader.in_transaction:
                        reader.execute("ROLLBACK")

        with self._mutex:
            if self._closed:
                raise DatabaseError("Database is closed.")
            result = (self._readers or self._writer).submit(read_snapshot)
        return result.result()

    def write[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Run one immediate transaction on the dedicated writer."""

        def write_transaction() -> T:
            with transaction(self._connection):
                return operation(self._connection)

        return self._maintain(write_transaction)

    def _maintain[T](self, operation: Callable[[], T]) -> T:
        with self._mutex:
            if self._closed:
                raise DatabaseError("Database is closed.")
            result = self._writer.submit(operation)
        return result.result()

    def checkpoint(self) -> bool:
        """Return False if a WAL reader holds a required page."""
        return self._maintain(self._checkpoint)

    def _checkpoint(self) -> bool:
        if self._path is None:
            return True
        return int(self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]) == 0

    def close(self) -> None:
        def close_writer() -> None:
            try:
                if not self._checkpoint():
                    raise DatabaseError("WAL checkpoint deferred because storage is busy.")
            finally:
                self._connection.close()

        with self._backup_guard:
            with self._mutex:
                if self._closed:
                    return
                self._closed = True
            if self._readers is not None:
                self._readers.shutdown()
            try:
                self._writer.submit(close_writer).result()
            finally:
                self._resources.close()


@contextmanager
def open_project_database(settings: Settings, *, project_root: Path) -> Iterator[Database]:
    """Open and verify a file-backed SQLite database anchored under an explicit project root."""
    if settings.database_url in {":memory:", "sqlite:///:memory:"}:
        raise DatabaseError("File-backed project storage requires a file SQLite URL.")
    if not isinstance(project_root, Path) or not project_root.is_absolute():
        raise DatabaseError("Project root for storage must be absolute.")

    check_directory(project_root)
    if os.name == "nt":
        files = WindowsFiles()
        with files.pin(project_root) as handle:
            files.verify_directory_mode(handle)
            files.verify_protection(handle)
    data_root = project_root / "data"
    if not data_root.exists():
        data_root.mkdir()
    check_directory(data_root)
    with Database.for_settings(settings, project_root=project_root) as database:
        yield database


@contextmanager
def open_durable_live_ledger(settings: Settings, *, project_root: Path) -> Iterator[Database]:
    """Open and verify a durable file-backed ledger for live provider qualification."""
    if settings.database_url in {":memory:", "sqlite:///:memory:"}:
        raise DatabaseError("Paid live tests require a durable file-backed ledger.")
    if not isinstance(project_root, Path) or not project_root.is_absolute():
        raise DatabaseError("Project root for durable live ledger must be absolute.")
    with open_project_database(settings, project_root=project_root) as database:
        yield database
