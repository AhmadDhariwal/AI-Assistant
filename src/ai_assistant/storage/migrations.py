"""Load and apply immutable SQLite schema migrations."""

import hashlib
import re
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files


class MigrationError(RuntimeError):
    """The stored or packaged schema is invalid."""


@dataclass(frozen=True)
class Migration:
    name: str
    sql: bytes

    @property
    def source(self) -> bytes:
        """Use the same SQL and digest in LF and CRLF checkouts."""
        return self.sql.replace(b"\r\n", b"\n")

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.source).hexdigest()


def packaged_migrations() -> tuple[Migration, ...]:
    directory = files("ai_assistant.storage").joinpath("migrations")
    return tuple(
        Migration(file.name, file.read_bytes())
        for file in sorted(directory.iterdir(), key=lambda file: file.name)
        if file.name.endswith(".sql")
    )


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def verify_integrity(connection: sqlite3.Connection) -> None:
    integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
    if integrity != ["ok"] or connection.execute("PRAGMA foreign_key_check").fetchone():
        raise MigrationError("Database integrity or foreign key check failed.")


def _statements(script: str) -> Iterable[str]:
    start = 0
    for position, character in enumerate(script):
        if character == ";" and sqlite3.complete_statement(script[start : position + 1]):
            yield script[start : position + 1]
            start = position + 1
    if script[start:].strip():
        raise MigrationError("Migration has an incomplete statement.")


_MIGRATION_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_CREATE_TRIGGER,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_REINDEX,  # SQLite issues this callback while creating an index.
    }
)


def _authorize(
    action: int, target: str | None, detail: str | None, schema: str | None, source: str | None
) -> int:
    if action not in _MIGRATION_ACTIONS or schema not in {None, "main"}:
        return sqlite3.SQLITE_DENY
    if "_schema_migrations" in {target, detail}:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and detail == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _history(connection: sqlite3.Connection, migrations: Sequence[Migration]) -> int:
    if not migrations:
        raise MigrationError("Packaged migrations are missing.")
    for version, migration in enumerate(migrations, start=1):
        if not re.fullmatch(rf"{version:04d}_[a-z][a-z0-9_]*\.sql", migration.name):
            raise MigrationError("Invalid migration sequence.")
    version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if not 0 <= version <= len(migrations):
        raise MigrationError("Unsupported schema version.")
    if version == 0:
        if connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
            raise MigrationError("Database has an unversioned schema.")
        return version
    try:
        recorded = [
            tuple(row)
            for row in connection.execute(
                "SELECT version, name, checksum FROM _schema_migrations ORDER BY version"
            )
        ]
    except sqlite3.Error as exc:
        raise MigrationError("Migration history is unavailable.") from exc
    expected = [(i, m.name, m.checksum) for i, m in enumerate(migrations[:version], 1)]
    if recorded != expected:
        raise MigrationError("Migration history does not match the package.")
    return version


def _authorize_rate_upgrade(
    action: int, target: str | None, detail: str | None, schema: str | None, source: str | None
) -> int:
    """Permit only the reviewed rate-table rebuild's additional DDL operations."""
    # SQLite's RENAME implementation inspects and updates its temporary catalog,
    # even when this connection has no temporary application tables.
    if (
        schema == "temp"
        and target == "sqlite_temp_master"
        and action in {sqlite3.SQLITE_READ, sqlite3.SQLITE_UPDATE}
    ):
        return sqlite3.SQLITE_OK
    if schema in {None, "main"} and (
        (action == sqlite3.SQLITE_DROP_TABLE and target == "provider_rates")
        or (action == sqlite3.SQLITE_DELETE and target in {"provider_rates", "sqlite_master"})
        or (
            action == sqlite3.SQLITE_ALTER_TABLE
            and target == "main"
            and detail == "provider_rates_new"
        )
    ):
        return sqlite3.SQLITE_OK
    return _authorize(action, target, detail, schema, source)


def _authorize_task_owner(
    action: int, target: str | None, detail: str | None, schema: str | None, source: str | None
) -> int:
    if (action, target, detail, schema) in {
        (sqlite3.SQLITE_ALTER_TABLE, "main", "tasks", None),
        (sqlite3.SQLITE_PRAGMA, "quick_check", "tasks", "main"),
    }:
        return sqlite3.SQLITE_OK
    return _authorize(action, target, detail, schema, source)


def verify_schema(connection: sqlite3.Connection) -> None:
    migrations = packaged_migrations()
    if _history(connection, migrations) != len(migrations):
        raise MigrationError("Backup schema is not current.")
    verify_integrity(connection)


def migrate(connection: sqlite3.Connection, migrations: Sequence[Migration] | None = None) -> None:
    """Apply pending DDL, its checksum and schema version in the same transaction."""
    plan = packaged_migrations() if migrations is None else migrations
    version = _history(connection, plan)
    for number, migration in enumerate(plan[version:], start=version + 1):
        rebuild = migration.name == "0003_deepseek_rates.sql"
        if rebuild and migration not in packaged_migrations():
            raise MigrationError("Rate migration does not match the package.")
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        if rebuild:
            connection.execute("PRAGMA foreign_keys=OFF")
        try:
            _apply(connection, number, migration, rebuild=rebuild)
        finally:
            if rebuild:
                connection.execute(f"PRAGMA foreign_keys={int(foreign_keys)}")


def _apply(
    connection: sqlite3.Connection, number: int, migration: Migration, *, rebuild: bool
) -> None:
    with transaction(connection):
        if number == 1:
            connection.execute(
                "CREATE TABLE _schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, "
                "checksum TEXT NOT NULL) STRICT"
            )
        authorizer = _authorize_rate_upgrade if rebuild else _authorize
        if migration.name == "0004_execution_owner.sql":
            if migration not in packaged_migrations():
                raise MigrationError("Task ownership migration does not match the package.")
            authorizer = _authorize_task_owner
        connection.set_authorizer(authorizer)
        try:
            for statement in _statements(migration.source.decode("utf-8")):
                connection.execute(statement)
        finally:
            connection.set_authorizer(None)
        verify_integrity(connection)
        connection.execute(
            "INSERT INTO _schema_migrations VALUES (?, ?, ?)",
            (number, migration.name, migration.checksum),
        )
        connection.execute(f"PRAGMA user_version = {number}")
