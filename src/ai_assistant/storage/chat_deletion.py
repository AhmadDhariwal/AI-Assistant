"""What a chat deletion must wait for, and the workflow text it removes."""

import json
import sqlite3
from typing import Any, Literal

from ai_assistant.storage.repositories import Conflict

Blocker = Literal["reply", "coding", "approval", "task", "workflow", "listed"]

_OPEN_STEP = {"pending", "running", "waiting"}
_OPEN_PLAN = {"preview", "clarify", "running", "waiting"}


class ActiveWork(Conflict):
    """The chat still has work that could write to it or needs an owner decision."""

    def __init__(self, blocker: Blocker) -> None:
        super().__init__("Conversation has active work.")
        self.blocker = blocker


def _mention(objective: str) -> str:
    """How a pending-task listing in any chat quotes a waiting workflow."""
    return f"Workflow “{objective[:80]}”"


def _plans(
    connection: sqlite3.Connection, identifier: str, owner: str
) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (row[0], row[1], json.loads(row[2]))
        for row in connection.execute(
            "SELECT id, status, snapshot FROM workflows WHERE conversation_id = ? AND owner_id = ?",
            (identifier, owner),
        )
    ]


def _listings(
    connection: sqlite3.Connection, identifier: str, owner: str, mentions: list[str]
) -> list[tuple[str, str, dict[str, Any]]]:
    """Workflows of other chats whose saved task list quotes this chat."""
    if not mentions:
        return []
    found = []
    for row in connection.execute(
        "SELECT id, status, snapshot FROM workflows WHERE conversation_id <> ? AND owner_id = ? "
        "AND instr(snapshot, 'Workflow “') > 0",
        (identifier, owner),
    ):
        plan = json.loads(row[2])
        if any(m in step.get("result", "") for step in plan["steps"] for m in mentions):
            found.append((row[0], row[1], plan))
    return found


def active_work(
    connection: sqlite3.Connection, identifier: str, owner: str, stamp: str
) -> Blocker | None:
    """The first reason to refuse deletion. Runs again inside the deleting transaction."""
    if connection.execute(
        "SELECT 1 FROM conversation_turns WHERE conversation_id = ? "
        "AND state IN ('QUEUED','GENERATING','STOP_REQUESTED')",
        (identifier,),
    ).fetchone():
        return "reply"
    plans = _plans(connection, identifier, owner)
    coding = [
        step["reference"]
        for _, _, plan in plans
        for step in plan["steps"]
        if step["action"] == "code" and step.get("reference")
    ]
    started = [
        row[0]
        for row in connection.execute(
            "SELECT linked_task_id FROM conversation_turns "
            "WHERE conversation_id = ? AND linked_task_id IS NOT NULL",
            (identifier,),
        )
    ]
    for task in (*coding, *started):
        row = connection.execute(
            "SELECT status, EXISTS(SELECT 1 FROM approvals WHERE task_id = tasks.id "
            "AND status = 'PENDING' AND expires_at > ?) FROM tasks WHERE id = ? AND owner_id = ?",
            (stamp, task, owner),
        ).fetchone()
        if row is None:
            continue
        if row[0] == "AWAITING_APPROVAL" or row[1]:
            return "approval"
        if row[0] in ("QUEUED", "PLANNING", "READY", "RUNNING", "VERIFYING", "CANCEL_REQUESTED"):
            return "coding" if task in coding else "task"
    if any(status in ("running", "waiting") for _, status, _ in plans):
        return "workflow"
    mentions = [_mention(plan["objective"]) for _, _, plan in plans if plan["objective"]]
    # A running workflow holds its own copy and would save the quoted text again.
    if any(s == "running" for _, s, _ in _listings(connection, identifier, owner, mentions)):
        return "listed"
    return None


def _store(connection: sqlite3.Connection, key: str, plan: dict[str, Any]) -> None:
    plan["revision"] += 1
    connection.execute(
        "UPDATE workflows SET revision = ?, status = ?, snapshot = ? WHERE id = ?",
        (plan["revision"], plan["status"], json.dumps(plan, ensure_ascii=False), key),
    )


def remove_workflow_text(connection: sqlite3.Connection, identifier: str, owner: str) -> None:
    """Keep each linked workflow as a valid record of what ran and what it cost, without text."""
    plans = _plans(connection, identifier, owner)
    mentions = [_mention(plan["objective"]) for _, _, plan in plans if plan["objective"]]
    for key, _, plan in _listings(connection, identifier, owner, mentions):
        for step in plan["steps"]:
            for mention in mentions:
                if step.get("result"):
                    step["result"] = step["result"].replace(mention, "Workflow in a deleted chat")
        _store(connection, key, plan)
    for key, _, plan in plans:
        plan.update(objective="", reason="Chat deleted.", candidates=[], planning_prompt=None)
        if plan["status"] in _OPEN_PLAN:
            plan["status"] = "cancelled"
        if planning := plan.get("planning"):
            planning["detail"] = ""
            if planning["state"] == "running":
                planning["state"] = "failed"
        for step in plan["steps"]:
            step.update(purpose="", instruction="", result="", output="", evidence=[])
            step["evidence_expires_at"] = None
            if step["status"] in _OPEN_STEP:
                step["status"] = "cancelled"
        _store(connection, key, plan)
