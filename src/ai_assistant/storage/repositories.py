"""Typed task, execution, approval, audit and control storage."""

import json
import sqlite3
from collections.abc import Callable
from typing import Any
from uuid import UUID

from ai_assistant.storage.database import Database
from ai_assistant.storage.records import (
    Approval,
    Attempt,
    AuditEntry,
    AuditEvent,
    Record,
    Step,
    SystemControl,
    Task,
)


class Conflict(RuntimeError):
    """A stored revision or idempotency key conflicts with the requested write."""


def columns(record: Record, structured: tuple[str, ...] = ()) -> dict[str, Any]:
    data = record.model_dump(mode="json")
    for name in structured:
        data[name] = json.dumps(data[name], ensure_ascii=True, sort_keys=True, allow_nan=False)
    return data


def decode[T: Record](model: type[T], row: sqlite3.Row, structured: tuple[str, ...] = ()) -> T:
    data = dict(row)
    for name in structured:
        data[name] = json.loads(data[name])
    return model.model_validate(data)


def insert(connection: sqlite3.Connection, table: str, data: dict[str, Any]) -> sqlite3.Cursor:
    names = ", ".join(data)
    placeholders = ", ".join("?" for _ in data)
    return connection.execute(
        f"INSERT INTO {table} ({names}) VALUES ({placeholders})", tuple(data.values())
    )


def update(
    connection: sqlite3.Connection,
    table: str,
    data: dict[str, Any],
    predicate: str,
    parameters: tuple[object, ...],
) -> None:
    assignments = ", ".join(f"{name} = ?" for name in data)
    result = connection.execute(
        f"UPDATE {table} SET {assignments} WHERE {predicate}",
        (*data.values(), *parameters),
    )
    if result.rowcount != 1:
        raise Conflict("Record is unavailable or its revision has changed.")


_TASK_JSON = ("routing", "metadata", "plan", "evidence", "normalized_intake")
_STEP_JSON = ("arguments", "evidence")
_ATTEMPT_JSON = ("launch_evidence", "result_evidence")


class TaskRecords:
    """Operations scoped to one caller-owned writer transaction or read snapshot."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _get[T: Record](
        self, table: str, model: type[T], identifier: UUID, structured: tuple[str, ...] = ()
    ) -> T | None:
        row = self._connection.execute(
            f"SELECT * FROM {table} WHERE id = ?", (str(identifier),)
        ).fetchone()
        return None if row is None else decode(model, row, structured)

    def task(self, identifier: UUID) -> Task | None:
        return self._get("tasks", Task, identifier, _TASK_JSON)

    def task_by_key(self, owner: str, key: str) -> Task | None:
        row = self._connection.execute(
            "SELECT * FROM tasks WHERE owner_id = ? AND idempotency_key = ?", (owner, key)
        ).fetchone()
        return None if row is None else decode(Task, row, _TASK_JSON)

    def tasks(
        self,
        owner: str | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
        active_only: bool = False,
    ) -> list[Task]:
        rows = self._connection.execute(
            "SELECT * FROM tasks WHERE (? IS NULL OR owner_id = ?) AND "
            "(? = 0 OR status NOT IN ('SUCCEEDED','FAILED','CANCELLED','BLOCKED')) "
            "ORDER BY created_at, id LIMIT ? OFFSET ?",
            (owner, owner, int(active_only), limit, offset),
        )
        return [decode(Task, row, _TASK_JSON) for row in rows]

    def queued_tasks(self, *, limit: int = 32) -> list[Task]:
        rows = self._connection.execute(
            "SELECT * FROM tasks WHERE execution_owner='planner' AND status = 'QUEUED' "
            "ORDER BY created_at, id LIMIT ?",
            (limit,),
        )
        return [decode(Task, row, _TASK_JSON) for row in rows]

    def completed_without_effect(self, task_id: UUID, ordinal: int) -> bool:
        row = self._connection.execute(
            "SELECT a.phase, a.outcome FROM execution_attempts a "
            "JOIN task_steps s ON s.id = a.step_id WHERE s.task_id = ? AND s.ordinal = ? "
            "ORDER BY a.attempt_no DESC LIMIT 1",
            (str(task_id), ordinal),
        ).fetchone()
        return row is not None and tuple(row) == ("CLOSED", "NOT_EXECUTED")

    def live_approvals(self, task_id: UUID) -> list[Approval]:
        rows = self._connection.execute(
            "SELECT * FROM approvals WHERE task_id = ? AND status IN ('PENDING','APPROVED')",
            (str(task_id),),
        )
        return [decode(Approval, row, ("snapshot",)) for row in rows]

    def open_attempts(self, task_id: UUID) -> list[Attempt]:
        rows = self._connection.execute(
            "SELECT a.* FROM execution_attempts a JOIN task_steps s ON s.id = a.step_id "
            "WHERE s.task_id = ? AND (a.phase <> 'CLOSED' OR a.outcome = 'UNKNOWN') "
            "ORDER BY a.created_at, a.id",
            (str(task_id),),
        )
        return [decode(Attempt, row, _ATTEMPT_JSON) for row in rows]

    def unresolved_provider_holds(self, task_id: UUID) -> bool:
        return (
            self._connection.execute(
                "SELECT 1 FROM budget_reservations WHERE task_id = ? "
                "AND status IN ('SENDING','UNCERTAIN') LIMIT 1",
                (str(task_id),),
            ).fetchone()
            is not None
        )

    def create_task(self, task: Task) -> Task:
        if task.idempotency_key is not None:
            existing = self.task_by_key(task.owner_id, task.idempotency_key)
            if existing is not None:
                if (
                    existing.request_hash != task.request_hash
                    or existing.normalized_intake != task.normalized_intake
                ):
                    raise Conflict("Task idempotency key has a different request.")
                return existing
        insert(self._connection, "tasks", columns(task, _TASK_JSON))
        return task

    def save_task(self, task: Task, expected_version: int) -> None:
        self._save_revision(
            "tasks",
            columns(task, _TASK_JSON),
            expected_version,
            (
                "owner_id",
                "created_at",
                "instruction",
                "execution_owner",
                "idempotency_key",
                "request_hash",
                "normalized_intake",
            ),
        )

    def step(self, identifier: UUID) -> Step | None:
        return self._get("task_steps", Step, identifier, _STEP_JSON)

    def steps(self, task_id: UUID) -> list[Step]:
        rows = self._connection.execute(
            "SELECT * FROM task_steps WHERE task_id = ? ORDER BY ordinal", (str(task_id),)
        )
        return [decode(Step, row, _STEP_JSON) for row in rows]

    def create_step(self, step: Step) -> None:
        insert(self._connection, "task_steps", columns(step, _STEP_JSON))

    def save_step(self, step: Step, expected_version: int) -> None:
        self._save_revision(
            "task_steps", columns(step, _STEP_JSON), expected_version, ("task_id", "ordinal")
        )

    def _save_revision(
        self, table: str, data: dict[str, Any], expected_version: int, immutable: tuple[str, ...]
    ) -> None:
        identifier = data.pop("id")
        if data["version"] != expected_version + 1:
            raise Conflict("Updates must advance the version by one.")
        for field in immutable:
            del data[field]
        update(
            self._connection, table, data, "id = ? AND version = ?", (identifier, expected_version)
        )

    def approval(self, identifier: UUID) -> Approval | None:
        return self._get("approvals", Approval, identifier, ("snapshot",))

    def owner_approvals(
        self,
        owner: str,
        *,
        status: str | None = None,
        task_id: UUID | None = None,
        limit: int | None = None,
        offset: int = 0,
        live: bool = False,
        coding: bool = False,
    ) -> tuple[list[Approval], int]:
        # The immutable task owner column decides which component may manage an approval.
        clauses = [
            "a.owner_id = ?",
            "t.owner_id = a.owner_id",
            f"t.execution_owner {'=' if coding else '<>'} 'coding'",
        ]
        params: list[object] = [owner]
        if task_id is not None:
            clauses.append("a.task_id = ?")
            params.append(str(task_id))
        if status is not None:
            clauses.append("a.status = ?")
            params.append(status)
        if live:
            clauses.append("a.status IN ('PENDING','APPROVED')")
        condition = "FROM approvals a JOIN tasks t ON t.id = a.task_id WHERE " + " AND ".join(
            clauses
        )
        total = self._connection.execute("SELECT count(*) " + condition, params).fetchone()[0]
        query = (
            "SELECT a.* "
            + condition
            + " ORDER BY COALESCE(json_extract(a.snapshot, '$.requested_at'), a.expires_at)"
            " DESC, a.id"
        )
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params.extend((limit, offset))
        rows = self._connection.execute(query, params)
        return [decode(Approval, row, ("snapshot",)) for row in rows], total

    def create_approval(self, approval: Approval) -> None:
        step = self.step(approval.step_id)
        task = self.task(approval.task_id)
        if (
            step is None
            or task is None
            or step.task_id != task.id
            or step.version != approval.step_version
            or task.owner_id != approval.owner_id
        ):
            raise Conflict("Approval does not refer to the stored owner and step version.")
        insert(self._connection, "approvals", columns(approval, ("snapshot",)))

    def save_approval(self, approval: Approval, expected_status: str) -> None:
        data = columns(approval)
        update(
            self._connection,
            "approvals",
            {name: data[name] for name in ("status", "decided_at", "consumed_at")},
            "id = ? AND status = ?",
            (str(approval.id), expected_status),
        )

    def attempt(self, identifier: UUID) -> Attempt | None:
        return self._get("execution_attempts", Attempt, identifier, _ATTEMPT_JSON)

    def create_attempt(self, attempt: Attempt) -> None:
        if attempt.approval_id is not None:
            approval = self.approval(attempt.approval_id)
            if approval is None or approval.step_id != attempt.step_id:
                raise Conflict("Attempt does not refer to the approval's step.")
        if attempt.attempt_no != self.next_attempt_number(attempt.step_id):
            raise Conflict("Attempt sequence is not contiguous.")
        insert(self._connection, "execution_attempts", columns(attempt, _ATTEMPT_JSON))

    def next_attempt_number(self, step_id: UUID) -> int:
        previous = self._connection.execute(
            "SELECT COALESCE(MAX(attempt_no), 0) FROM execution_attempts WHERE step_id = ?",
            (str(step_id),),
        ).fetchone()[0]
        return int(previous) + 1

    def save_attempt(self, attempt: Attempt, expected_phase: str) -> None:
        data = columns(attempt, _ATTEMPT_JSON)
        update(
            self._connection,
            "execution_attempts",
            {
                name: data[name]
                for name in ("phase", "launch_evidence", "result_evidence", "outcome", "updated_at")
            },
            "id = ? AND phase = ?",
            (str(attempt.id), expected_phase),
        )

    def recovery_attempts(self) -> list[Attempt]:
        rows = self._connection.execute(
            "SELECT * FROM execution_attempts WHERE phase <> 'CLOSED' ORDER BY created_at, id"
        )
        return [decode(Attempt, row, _ATTEMPT_JSON) for row in rows]

    def append_audit(self, entry: AuditEntry) -> int:
        result = insert(self._connection, "audit_events", columns(entry, ("evidence_refs",)))
        if result.lastrowid is None:
            raise RuntimeError("Audit append did not return a sequence.")
        return result.lastrowid

    def audit(self, task_id: UUID, *, after: int = 0, limit: int = 100) -> list[AuditEvent]:
        if not 1 <= limit <= 1000:
            raise ValueError("Audit page size is out of bounds.")
        rows = self._connection.execute(
            "SELECT * FROM audit_events WHERE task_id = ? AND sequence > ? "
            "ORDER BY sequence LIMIT ?",
            (str(task_id), after, limit),
        )
        return [decode(AuditEvent, row, ("evidence_refs",)) for row in rows]

    def controls(self) -> SystemControl:
        row = self._connection.execute(
            "SELECT * FROM system_control WHERE singleton = 1"
        ).fetchone()
        if row is None:
            raise RuntimeError("System control row is missing.")
        values = dict(row)
        del values["singleton"]
        return SystemControl.model_validate(values)

    def save_controls(self, control: SystemControl, expected_generation: int) -> None:
        if control.generation != expected_generation + 1:
            raise Conflict("Control writes must advance the generation by one.")
        data = columns(control)
        del data["restore_pending"], data["billing_review_pending"]
        update(
            self._connection,
            "system_control",
            data,
            "singleton = 1 AND generation = ? AND (restore_pending = 0 OR ? = 1)",
            (expected_generation, int(control.stop_latched)),
        )


class TaskRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def database(self) -> Database:
        return self._database

    def read[T](self, operation: Callable[[TaskRecords], T]) -> T:
        return self._database.read(lambda connection: operation(TaskRecords(connection)))

    def write[T](self, operation: Callable[[TaskRecords], T]) -> T:
        return self._database.write(lambda connection: operation(TaskRecords(connection)))
