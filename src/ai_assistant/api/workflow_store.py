"""Owner-scoped workflow snapshots, serialized via the existing SQLite writer."""

import sqlite3
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from ai_assistant.api.errors import PublicError, chat_deleted
from ai_assistant.api.planning import Status, Workflow
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

_VISIBLE = (
    " AND NOT EXISTS (SELECT 1 FROM conversations d "
    "WHERE d.id=workflows.conversation_id AND d.deleted_at IS NOT NULL)"
)


def conflict(reason: str) -> PublicError:
    return PublicError(409, "WORKFLOW_CONFLICT", reason)


def terminate(plan: Workflow, status: Status, reason: str) -> None:
    plan.status = status
    plan.reason = reason
    for step in plan.steps:
        if step.status in ("running", "waiting", "pending"):
            step.status = (
                "cancelled"
                if status == "cancelled"
                else "interrupted"
                if status == "interrupted"
                else "failed"
                if step.status == "running"
                else "blocked"
            )


class WorkflowStore:
    def __init__(self, db: Database, clock: Callable[[], datetime]):
        self.db = db
        self.clock = clock

    def check_chat(self, owner: str, chat: UUID) -> None:
        row = self.db.read(
            lambda c: c.execute(
                "SELECT status,deleted_at FROM conversations WHERE owner_id=? AND id=?",
                (owner, str(chat)),
            ).fetchone()
        )
        if row and row[1]:
            raise chat_deleted()
        if not row or row[0] != "OPEN":
            raise PublicError(404, "NOT_FOUND", "Conversation not found.")

    def history(self, owner: str, chat: UUID | None = None) -> list[Workflow]:
        sql = "SELECT snapshot FROM workflows WHERE owner_id=?" + _VISIBLE
        args: tuple[str, ...] = (owner,)
        if chat:
            sql += " AND conversation_id=?"
            args = (owner, str(chat))
        sql += " ORDER BY updated_at DESC,id LIMIT 30"
        return self.db.read(
            lambda c: [Workflow.model_validate_json(row[0]) for row in c.execute(sql, args)]
        )

    def unfinished(self, owner: str, chat: UUID) -> list[Workflow]:
        return self.db.read(
            lambda c: [
                Workflow.model_validate_json(row[0])
                for row in c.execute(
                    "SELECT snapshot FROM workflows WHERE owner_id=? AND conversation_id=? "
                    "AND status IN ('running','waiting')",
                    (owner, str(chat)),
                )
            ]
        )

    def find(self, owner: str, identifier: UUID, fingerprint: str | None = None) -> Workflow | None:
        row = self.db.read(
            lambda c: c.execute(
                "SELECT snapshot,fingerprint FROM workflows WHERE owner_id=? AND id=?" + _VISIBLE,
                (owner, str(identifier)),
            ).fetchone()
        )
        if not row:
            return None
        if fingerprint is not None and fingerprint != row[1]:
            raise conflict("Request identifier already used with different input.")
        return Workflow.model_validate_json(row[0])

    def get(self, owner: str, identifier: UUID) -> Workflow:
        plan = self.find(owner, identifier)
        if not plan:
            if self.db.read(
                lambda c: c.execute(
                    "SELECT 1 FROM workflows WHERE owner_id=? AND id=?", (owner, str(identifier))
                ).fetchone()
            ):
                raise chat_deleted()
            raise PublicError(404, "NOT_FOUND", "Workflow not found.")
        return plan

    def _persist(
        self,
        c: sqlite3.Connection,
        owner: str,
        plan: Workflow,
        event: str,
        fingerprint: str | None = None,
    ) -> None:
        plan.updated_at = self.clock()
        version = plan.revision
        plan.revision += 1
        values = (plan.revision, plan.status, plan.updated_at.isoformat(), plan.model_dump_json())
        if fingerprint:
            # The chat may have been deleted while this request was being interpreted.
            if c.execute(
                "SELECT 1 FROM conversations WHERE id=? AND deleted_at IS NOT NULL",
                (str(plan.conversation_id),),
            ).fetchone():
                raise chat_deleted()
            cursor = c.execute(
                "INSERT INTO "
                "workflows(id,owner_id,conversation_id,fingerprint,revision,status,updated_at,"
                "snapshot) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                (str(plan.id), owner, str(plan.conversation_id), fingerprint, *values),
            )
        else:
            cursor = c.execute(
                "UPDATE workflows SET "
                "revision=?,status=?,updated_at=?,snapshot=? "
                "WHERE id=? AND owner_id=? AND revision=?",
                (*values, str(plan.id), owner, version),
            )
        if not cursor.rowcount:
            raise conflict("Workflow has changed. Refresh its history.")
        TaskRecords(c).append_audit(
            AuditEntry(
                actor=owner,
                event_code="workflow_" + event,
                request_id=str(plan.id),
                evidence_refs=(plan.status, str(plan.revision)),
                occurred_at=plan.updated_at,
            )
        )

    def save(
        self,
        owner: str,
        plan: Workflow,
        event: str,
        fingerprint: str | None = None,
        *,
        claim: bool = False,
    ) -> Workflow:
        def persist(c: sqlite3.Connection) -> None:
            if claim:
                state = TaskRecords(c).controls()
                if self.clock() >= plan.deadline:
                    raise conflict("Workflow deadline passed.")
                if (
                    state.generation != plan.generation
                    or state.stop_latched
                    or state.restore_pending
                ) and any(
                    s.action not in ("health", "tasks", "changes", "patch") for s in plan.steps
                ):
                    raise conflict("Stop generation changed. Prepare a new plan.")
            self._persist(c, owner, plan, event, fingerprint)

        self.db.write(persist)
        return plan

    def interrupt(self, reason: str, *, startup: bool = False) -> None:
        def batch(c: sqlite3.Connection) -> int:
            rows = c.execute(
                "SELECT owner_id,snapshot FROM workflows WHERE status IN "
                "('running','waiting','preview') LIMIT 32"
            ).fetchall()
            for owner, snapshot in rows:
                plan = Workflow.model_validate_json(snapshot)
                terminate(plan, "interrupted", reason)
                self._persist(c, owner, plan, "restart" if startup else "stop")
            return len(rows)

        while self.db.write(batch) == 32:
            pass
