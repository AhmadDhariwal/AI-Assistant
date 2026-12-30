"""Persistent emergency stop and scoped cancellation."""

import sqlite3
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.domain.lifecycle import TERMINAL_TASKS, IllegalTransition, StaleVersion
from ai_assistant.domain.tasks import load_task, request_cancel
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry, SystemControl, Task
from ai_assistant.storage.repositories import TaskRecords

# Who pressed Emergency Stop. Anything else is recorded as unknown, and stops all the same.
STOP_SOURCES = ("laptop", "phone")


def stop_source(source: object) -> str:
    return next((f"source:{known}" for known in STOP_SOURCES if source == known), "source:unknown")


def unresolved_local(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT (SELECT COUNT(*) FROM execution_attempts WHERE outcome='UNKNOWN') "
        "+ (SELECT COUNT(*) FROM conversation_turns WHERE state='STOP_REQUESTED' "
        "AND started_at IS NOT NULL)"
    ).fetchone()
    return int(row[0])


class ExecutionControl:
    def __init__(
        self, database: Database, chat: ConversationManager, clock: Callable[[], datetime]
    ) -> None:
        self.db = database
        self.gate = database.execution_gate
        self.chat = chat
        self.clock = clock

    def cancel(
        self, owner: str, task_id: UUID, *, check: Callable[[], None] = lambda: None
    ) -> Task:
        def cancel_in(connection: sqlite3.Connection) -> Task:
            records = TaskRecords(connection)
            task = load_task(records, task_id, owner=owner)
            return request_cancel(records, task, self.clock())

        with self.gate.lock:
            check()
            result = self.gate.write(self.db, cancel_in)
            self.gate.signal(task_id)
            return result

    def stop(
        self,
        owner: str,
        *,
        activate: bool,
        generation: int | None,
        source: str | None = None,
    ) -> tuple[SystemControl, int, int, int]:
        with self.gate.lock:
            active = self.gate.count()

            def change(connection: sqlite3.Connection) -> tuple[SystemControl, int, int]:
                records = TaskRecords(connection)
                control = records.controls()
                at = self.clock()
                unresolved = unresolved_local(connection)
                if activate and control.stop_latched:
                    return control, 0, unresolved
                if not activate:
                    if generation != control.generation:
                        raise StaleVersion("Stop generation has changed.")
                    if (
                        self.gate.failed
                        or self.gate.closing
                        or control.restore_pending
                        or active
                        or unresolved
                        or connection.execute(
                            "SELECT 1 FROM tasks WHERE status='CANCEL_REQUESTED' LIMIT 1"
                        ).fetchone()
                    ):
                        raise IllegalTransition("Local execution has not been reconciled.")
                    if not control.stop_latched:
                        return control, 0, unresolved
                audit_id = records.append_audit(
                    AuditEntry(
                        actor=owner,
                        event_code="emergency_stop_activated"
                        if activate
                        else "emergency_stop_reset",
                        # In the record that is written anyway, so it costs the stop nothing.
                        evidence_refs=(stop_source(source),),
                        occurred_at=at,
                    )
                )
                updated = control.model_copy(
                    update={
                        "stop_latched": activate,
                        "generation": control.generation + 1,
                        "reason_code": "OWNER_STOP" if activate else None,
                        ("stop_audit_sequence" if activate else "reset_audit_sequence"): audit_id,
                    }
                )
                records.save_controls(updated, control.generation)
                count = 0
                if activate:
                    for task in records.tasks(active_only=True, limit=-1):
                        if task.execution_owner != "planner":
                            continue
                        if task.status not in TERMINAL_TASKS | {
                            "CANCEL_REQUESTED",
                            "UNKNOWN_OUTCOME",
                        }:
                            request_cancel(records, task, at, reason="emergency_stop")
                            count += 1
                    count += self.chat.stop_active_in(connection, at)
                return updated, count, unresolved_local(connection)

            control, count, unresolved = self.gate.write(self.db, change)
            if activate:
                self.gate.signal()
            return control, count, active, unresolved
