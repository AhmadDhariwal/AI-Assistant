"""Verified SQLite snapshots and offline restore under the database lock."""

import os
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

from ai_assistant.storage.conversations import apply_tombstone
from ai_assistant.storage.database import Database, DatabaseError, connect
from ai_assistant.storage.migrations import transaction, verify_schema
from ai_assistant.storage.ownership import WindowsFiles, check_directory, check_file, own_database
from ai_assistant.storage.records import AuditEntry, utc_text
from ai_assistant.storage.repositories import TaskRecords

_DAILY = re.compile(r"backup-(\d{4}-\d{2}-\d{2})\.sqlite")


def _standalone(path: Path) -> None:
    check_file(path)
    for suffix in ("-wal", "-shm", "-journal"):
        member = path.with_name(path.name + suffix)
        try:
            member.lstat()
        except FileNotFoundError:
            continue
        raise DatabaseError("Snapshot has SQLite sidecars.")


def _read_image(path: Path) -> sqlite3.Connection:
    _standalone(path)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, autocommit=True)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA foreign_keys=ON")
        verify_schema(connection)
        return connection
    except BaseException:
        connection.close()
        raise


def _write_image(source: sqlite3.Connection, path: Path) -> None:
    # A unique scratch filename is created exclusively under a pinned directory.
    path.touch(exist_ok=False)
    try:
        files = WindowsFiles()
        with files.pin(path) as handle:
            files.verify_protection(handle)
        with closing(sqlite3.connect(path, autocommit=True)) as target:
            target.execute("PRAGMA trusted_schema=OFF")
            target.execute("PRAGMA foreign_keys=ON")
            target.execute("PRAGMA synchronous=FULL")
            deadline = monotonic() + 30

            def progress(status: int, remaining: int, total: int) -> None:
                if monotonic() >= deadline:
                    raise TimeoutError("SQLite snapshot exceeded its deadline.")

            source.backup(target, pages=128, progress=progress, sleep=0.05)
            if target.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise DatabaseError("Could not produce a standalone SQLite snapshot.")
            verify_schema(target)
        _standalone(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _publish(source: sqlite3.Connection, destination: Path) -> None:
    scratch = destination.with_name(f".snapshot-{uuid4().hex}.tmp")
    _write_image(source, scratch)
    try:
        check_file(destination, allow_missing=True)
        os.replace(scratch, destination)
    finally:
        scratch.unlink(missing_ok=True)


def _daily_date(path: Path) -> date | None:
    match = _DAILY.fullmatch(path.name)
    if match is None:
        return None
    try:
        return date.fromisoformat(match[1])
    except ValueError:
        return None


def _prune(directory: Path, retain: int, current_day: date) -> None:
    verified: list[tuple[date, Path]] = []
    for candidate in directory.iterdir():
        day = _daily_date(candidate)
        if day is None or day > current_day:
            continue
        try:
            with closing(_read_image(candidate)):
                verified.append((day, candidate))
        except (sqlite3.Error, RuntimeError, OSError):
            continue
    for _, candidate in sorted(verified, reverse=True)[retain:]:
        candidate.unlink()


def backup_daily(
    database: Database, at: datetime, *, maintenance_ref: str, retain: int = 7
) -> Path:
    """Publish a verified daily snapshot and prune only verified managed images."""
    if database.path is None or not maintenance_ref.strip() or retain < 1:
        raise ValueError("Backup requires file storage, a maintenance reference and retention.")
    day = date.fromisoformat(utc_text(at)[:10])
    directory = database.path.parent / "backups"
    files = WindowsFiles()
    check_directory(directory)
    with database._backup_guard, files.pin(directory) as handle:
        files.verify_directory_mode(handle)
        files.verify_protection(handle)
        destination = directory / f"backup-{day.isoformat()}.sqlite"
        database.read(lambda source: _publish(source, destination))
        _prune(directory, retain, day)
    return destination


def restore_offline(
    path: Path, trusted_root: Path, image: Path, at: datetime, *, approval_ref: str
) -> Path:
    """Restore a verified image, retain rollback evidence and require reconciliation."""
    directory = path.parent / "backups"
    if not approval_ref.strip() or image.parent != directory or _daily_date(image) is None:
        raise ValueError("Restore requires an approved managed backup.")
    utc_text(at)
    rollback = directory / f"rollback-{uuid4().hex}.sqlite"
    staging = path.with_name(f".restore-{uuid4().hex}.tmp")
    with own_database(path, trusted_root) as files:
        check_directory(directory)
        with files.pin(directory) as backup_directory, files.pin(image) as image_handle:
            files.verify_directory_mode(backup_directory)
            files.verify_protection(backup_directory)
            files.verify_protection(image_handle)
            try:
                with closing(_read_image(image)) as source:
                    _write_image(source, staging)
                with files.pin(path) as live_handle, closing(connect(path)) as current:
                    files.verify_protection(live_handle)
                    verify_schema(current)
                    _publish(current, rollback)
                    _prepare_restored_image(staging, current, rollback.name, at, approval_ref)
                    if current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                        raise DatabaseError("Restore deferred because the current WAL is busy.")
                _standalone(path)
                _standalone(staging)
                os.replace(staging, path)
                with closing(_read_image(path)) as installed:
                    flags = installed.execute(
                        "SELECT stop_latched, restore_pending, billing_review_pending "
                        "FROM system_control WHERE singleton=1"
                    ).fetchone()
                    if flags is None or tuple(flags) != (1, 1, 1):
                        raise DatabaseError("Restored database did not retain its review markers.")
            finally:
                staging.unlink(missing_ok=True)
    return rollback


def _prepare_restored_image(
    staging: Path, current: sqlite3.Connection, rollback_name: str, at: datetime, approval_ref: str
) -> None:
    with closing(sqlite3.connect(staging, autocommit=True)) as restored:
        restored.execute("PRAGMA trusted_schema=OFF")
        restored.execute("PRAGMA foreign_keys=ON")
        restored.execute("PRAGMA synchronous=FULL")
        generation = current.execute("SELECT generation FROM system_control").fetchone()[0]
        with transaction(restored):
            for identifier, owner, created, deleted in current.execute(
                "SELECT id, owner_id, created_at, deleted_at FROM conversations "
                "WHERE deleted_at IS NOT NULL"
            ):
                restored.execute(
                    "INSERT INTO conversations VALUES (?, ?, '', 'ARCHIVED', 1, 1, ?, ?, ?) "
                    "ON CONFLICT(id) DO NOTHING",
                    (identifier, owner, created, deleted, deleted),
                )
                if (
                    restored.execute(
                        "SELECT owner_id FROM conversations WHERE id = ?", (identifier,)
                    ).fetchone()[0]
                    != owner
                ):
                    raise DatabaseError("Restore conflicts with a deletion record.")
                apply_tombstone(restored, identifier, owner, deleted)
            sequence = TaskRecords(restored).append_audit(
                AuditEntry(
                    actor="maintenance",
                    event_code="restore_reconciliation_required",
                    evidence_refs=(rollback_name, approval_ref),
                    occurred_at=at,
                )
            )
            restored.execute(
                "UPDATE system_control SET restore_pending=1, billing_review_pending=1, "
                "stop_latched=1, generation=MAX(?, generation)+1, "
                "reason_code='restore_pending', stop_audit_sequence=? WHERE singleton=1",
                (generation, sequence),
            )
            verify_schema(restored)
