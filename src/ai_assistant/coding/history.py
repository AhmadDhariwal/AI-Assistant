"""Durable coding projections. History is never an execution capability."""

from datetime import datetime
from uuid import UUID

from ai_assistant.api.schemas import CodingTaskDetail, CodingTaskSummary
from ai_assistant.storage.records import AuditEntry, Task, TaskStatus
from ai_assistant.storage.repositories import Conflict, TaskRecords

TRANSITIONS = {
    "QUEUED": {"AWAITING_APPROVAL"},
    "AWAITING_APPROVAL": {"RUNNING", "CANCELLED", "FAILED", "SUCCEEDED"},
    "RUNNING": {"VERIFYING", "CANCELLED", "FAILED", "AWAITING_APPROVAL"},
    "VERIFYING": {"CANCELLED", "FAILED", "AWAITING_APPROVAL"},
    "SUCCEEDED": {"SUCCEEDED"},
}
STATUS: dict[str, TaskStatus] = {
    "awaiting_execution_approval": "AWAITING_APPROVAL",
    "running": "RUNNING",
    "ready_for_review": "AWAITING_APPROVAL",
    "applied": "SUCCEEDED",
    "rolled_back": "SUCCEEDED",
    "rejected": "CANCELLED",
    "cancelled": "CANCELLED",
    "timed_out": "FAILED",
    "failed": "FAILED",
    "interrupted": "INTERRUPTED",
}


def snapshot(detail: CodingTaskDetail) -> CodingTaskDetail:
    safe = detail.model_copy(deep=True)
    safe.can_rollback = False
    safe.backup_id = None
    safe.workflow_stages = []
    safe.summary = "Historical record. Disposable files and rollback handles are unavailable."
    safe.error_message = safe.error_code
    if safe.telemetry:
        safe.telemetry.thread_id = None
    if safe.verification:
        safe.verification.test_output_excerpt = ""
        for check in safe.verification.checks:
            check.detail = ""
    for change in safe.proposed_changes:
        change.unified_diff = ""
    for event in safe.events:
        event.message = event.stage
    for approval in (safe.execution_approval, safe.apply_approval):
        if approval:
            approval.summary = {}
    return safe


def save(records: TaskRecords, detail: CodingTaskDetail, at: datetime, stage: str) -> None:
    task = records.task(UUID(detail.task_id))
    if (
        task is None
        or task.owner_id != detail.execution_approval.summary.get("owner_id", task.owner_id)
        or task.execution_owner != "coding"
    ):
        raise Conflict("Invalid coding owner")
    status = STATUS[detail.status]
    if detail.status == "running" and (stage == "verifying_diff" or task.status == "VERIFYING"):
        status = "VERIFYING"
    if (
        status != task.status
        and status not in TRANSITIONS.get(task.status, set())
        and status != "INTERRUPTED"
    ):
        raise Conflict("Invalid coding transition")
    projection = snapshot(detail)
    records.save_task(
        task.model_copy(
            update=dict(
                status=status,
                updated_at=at,
                error_code=detail.error_code,
                version=task.version + 1,
                evidence={"coding": projection.model_dump(mode="json")},
            )
        ),
        task.version,
    )
    for step in records.steps(task.id):
        target = "SUCCEEDED" if step.ordinal == 1 and detail.apply_approval else status
        if target == "INTERRUPTED":
            target = "UNKNOWN_OUTCOME" if step.status in {"RUNNING", "VERIFYING"} else "CANCELLED"
        if step.status != target:
            records.save_step(
                step.model_copy(update={"status": target, "version": step.version + 1}),
                step.version,
            )
    records.append_audit(
        AuditEntry(
            actor="coding-workflow",
            task_id=task.id,
            event_code="coding_state_" + stage,
            occurred_at=at,
        )
    )


def read(task: Task | None, owner: str) -> CodingTaskDetail | None:
    if (
        task
        and task.owner_id == owner
        and task.execution_owner == "coding"
        and task.evidence.get("coding")
    ):
        return CodingTaskDetail.model_validate(task.evidence["coding"])
    return None


def summary(d: CodingTaskDetail) -> CodingTaskSummary:
    return CodingTaskSummary(
        task_id=d.task_id,
        agent_id=d.agent_id,
        workspace_id=d.workspace_id,
        workspace_name=d.workspace_name,
        goal=d.goal[:160],
        status=d.status,
        simulated_provider=d.simulated_provider,
        changed_file_count=len(d.proposed_changes),
        verification_passed=d.verification.passed if d.verification else None,
        settled_micro_usd=d.telemetry.settled_micro_usd if d.telemetry else 0,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


def interrupt(records: TaskRecords, task: Task, now: datetime) -> None:
    for approval in records.live_approvals(task.id):
        records.save_approval(
            approval.model_copy(update={"status": "REVOKED", "decided_at": now}), approval.status
        )
    detail = read(task, task.owner_id)
    if detail:
        for view in (detail.execution_approval, detail.apply_approval):
            if view:
                stored = records.approval(UUID(view.approval_id))
                if stored:
                    view.status = stored.status
        detail.status = "interrupted"
        detail.error_code = "ARTIFACTS_UNAVAILABLE" if detail.patch_digest else "CODING_INTERRUPTED"
        detail.updated_at = now.isoformat()
        save(records, detail, now, "interrupted")
    else:
        records.save_task(
            task.model_copy(
                update=dict(
                    status="INTERRUPTED",
                    updated_at=now,
                    version=task.version + 1,
                    error_code="INCOMPLETE_PROPOSAL",
                )
            ),
            task.version,
        )
        records.append_audit(
            AuditEntry(
                actor="coding-workflow",
                task_id=task.id,
                event_code="coding_incomplete_proposal",
                occurred_at=now,
            )
        )
