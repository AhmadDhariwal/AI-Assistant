"""Immutable approval snapshots and writer-scoped approval consumption."""

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from hmac import compare_digest
from json import dumps
from typing import Literal
from uuid import UUID, uuid4

from pydantic import ValidationError

from ai_assistant.domain.tasks import (
    RECOVERED_READY,
    approved_by,
    change_step,
    change_task,
    load_step,
    load_task,
)
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.records import Approval, Attempt, AuditEntry, Step, Task
from ai_assistant.storage.repositories import TaskRecords, TaskRepository
from ai_assistant.tools.policy import Decision, Permission, Policy, Scope, Snapshot, digest
from ai_assistant.tools.registry import Denied

type Evidence = Callable[[Task, Step], tuple[Scope | None, Permission | None]]
type TransactionalEvidence = Callable[
    [sqlite3.Connection, Task, Step], tuple[Scope | None, Permission | None]
]
type Stale = Literal["EXPIRED", "REVOKED"]


def read_snapshot(approval: Approval) -> Snapshot:
    try:
        snapshot = Snapshot.model_validate_json(dumps(approval.snapshot, allow_nan=False))
        if (
            snapshot.task_id != approval.task_id
            or snapshot.step_id != approval.step_id
            or snapshot.step_version != approval.step_version
            or snapshot.owner_id != approval.owner_id
            or snapshot.expires_at != approval.expires_at
            or contains_credential(dumps(snapshot.arguments, ensure_ascii=False))
            or not compare_digest(snapshot.fingerprint(), approval.fingerprint)
        ):
            raise Denied("APPROVAL_SNAPSHOT_INVALID")
        return snapshot
    except (ValidationError, ValueError, TypeError):
        raise Denied("APPROVAL_SNAPSHOT_INVALID") from None


def _audit(
    records: TaskRecords,
    event: str,
    at: datetime,
    *,
    task: Task | None = None,
    step: Step | None = None,
    approval: Approval | None = None,
    attempt: Attempt | None = None,
    actor: Literal["policy", "owner", "verifier"] = "policy",
) -> None:
    records.append_audit(
        AuditEntry(
            actor=actor,
            event_code=event,
            occurred_at=at,
            task_id=task.id if task else None,
            step_id=step.id if step else None,
            attempt_id=attempt.id if attempt else None,
            evidence_refs=(str(approval.id),) if approval else (),
        )
    )


def audit_candidate_outcome(
    records: TaskRecords,
    task_id: UUID,
    step_id: UUID,
    attempt_id: UUID,
    at: datetime,
    outcome: Literal["verified", "mismatch", "denied"],
) -> None:
    """Persist only reviewed outcome codes and durable identifiers."""
    task = load_task(records, task_id)
    step = load_step(records, task, step_id)
    attempt = records.attempt(attempt_id)
    if outcome not in {"verified", "mismatch", "denied"} or (
        attempt is None or attempt.step_id != step.id or attempt.phase not in {"RESULT", "CLOSED"}
    ):
        raise Denied("VERIFICATION_EVIDENCE_REQUIRED")
    _audit(
        records,
        "TOOL_" + outcome.upper(),
        at,
        task=task,
        step=step,
        attempt=attempt,
        actor="verifier",
    )


class ApprovalManager:
    def __init__(
        self,
        repository: TaskRepository,
        policy: Policy | None = None,
        *,
        evidence: Evidence = lambda task, step: (None, None),
        transactional_evidence: TransactionalEvidence | None = None,
    ) -> None:
        self._repository = repository
        self._policy = policy or Policy()
        self._evidence = evidence
        self._transactional_evidence = transactional_evidence

    def evaluate(self, owner: str, task_id: UUID, step_id: UUID, at: datetime) -> Decision:
        def inspect(records: TaskRecords) -> Decision:
            task = load_task(records, task_id, owner=owner)
            step = load_step(records, task, step_id)
            result, _, _ = self.evaluate_in(records, task, step, at, ignore_stop=False)
            _audit(records, result.code, at, task=task, step=step)
            return result

        return self._repository.write(inspect)

    def evaluate_in(
        self,
        records: TaskRecords,
        task: Task,
        step: Step,
        at: datetime,
        *,
        ignore_stop: bool,
    ) -> tuple[Decision, Scope | None, Permission | None]:
        scope, permission = (
            self._transactional_evidence(records._connection, task, step)
            if self._transactional_evidence is not None
            else self._evidence(task, step)
        )
        control = records.controls()
        result = self._policy.evaluate(
            task,
            step,
            owner=task.owner_id,
            now=at,
            stopped=not ignore_stop and (control.stop_latched or control.restore_pending),
            scope=scope,
            permission=permission,
        )
        return result, scope, permission

    def request(
        self,
        owner: str,
        task_id: UUID,
        task_version: int,
        step_id: UUID,
        step_version: int,
        at: datetime,
    ) -> Approval:
        def request_in(records: TaskRecords) -> Approval | Denied:
            task = load_task(records, task_id, owner=owner, version=task_version)
            step = load_step(records, task, step_id, step_version)
            decision, scope, permission = self.evaluate_in(
                records, task, step, at, ignore_stop=False
            )
            if (
                task.execution_owner == "coding"
                or task.status != "AWAITING_APPROVAL"
                or step.status != "AWAITING_APPROVAL"
                or decision.result != "approval_required"
                or decision.arguments is None
            ):
                _audit(records, "APPROVAL_REQUEST_DENIED", at, task=task, step=step)
                return Denied(decision.code if decision.result == "deny" else "APPROVAL_CONFLICT")
            active = records.live_approvals(task.id)
            for previous in active:
                if previous.step_id == step.id and previous.step_version == step.version:
                    expired = self._retire(records, previous, task, step, at)
                    if expired is not None:
                        return Denied(
                            "APPROVAL_EXPIRED"
                            if expired.status == "EXPIRED"
                            else "APPROVAL_CONFLICT"
                        )
                    return previous
            expires_at = min(at + timedelta(minutes=15), task.deadline)
            if permission is not None:
                expires_at = min(expires_at, permission.expires_at)
            snapshot = Snapshot(
                task_id=task.id,
                task_version=task.version,
                step_id=step.id,
                step_version=step.version,
                owner_id=owner,
                tool_id=step.tool_id,
                tool_version=step.tool_version,
                risk=step.risk,
                arguments=decision.arguments,
                scope=scope,
                permission_digest=digest(permission.model_dump(mode="json"))
                if permission
                else None,
                requested_at=at,
                expires_at=expires_at,
            )
            record = Approval(
                id=uuid4(),
                task_id=task.id,
                step_id=step.id,
                step_version=step.version,
                owner_id=owner,
                snapshot=snapshot.model_dump(mode="json"),
                fingerprint=snapshot.fingerprint(),
                expires_at=expires_at,
                status="PENDING",
            )
            records.create_approval(record)
            _audit(records, "APPROVAL_REQUESTED", at, task=task, step=step, approval=record)
            return record

        return self._finish(self._repository.write(request_in))

    @staticmethod
    def _finish(result: Approval | Denied) -> Approval:
        if isinstance(result, Denied):
            raise result
        return result

    def _matches(
        self,
        records: TaskRecords,
        approval: Approval,
        task: Task,
        step: Step,
        at: datetime,
    ) -> bool:
        try:
            snapshot = read_snapshot(approval)
        except Denied:
            return False
        if approval.status == "PENDING":
            eligible = task.status == "AWAITING_APPROVAL" and task.version == snapshot.task_version
        else:
            claim = task.evidence.get("lifecycle_claim")
            recovery = task.evidence.get(RECOVERED_READY)
            ready_version = snapshot.task_version + 1
            if (
                isinstance(recovery, dict)
                and recovery.get("origin_version") == ready_version + 1
                and recovery.get("step_id") == str(step.id)
                and recovery.get("step_version") == step.version
                and type(recovery.get("ready_version")) is int
            ):
                recovered_version = recovery.get("ready_version")
                assert isinstance(recovered_version, int)
                ready_version = recovered_version
            eligible = task.status == "READY" and (
                task.version == ready_version
                or (
                    task.version == ready_version + 1
                    and isinstance(claim, dict)
                    and claim.get("kind") == "ready_step"
                    and claim.get("step_id") == str(step.id)
                    and claim.get("step_version") == step.version
                    and claim.get("version") == task.version
                )
            )
        decision, scope, permission = self.evaluate_in(records, task, step, at, ignore_stop=True)
        return (
            eligible
            and snapshot.requested_at <= at
            and step.status == "AWAITING_APPROVAL"
            and task.cancellation_at is None
            and decision.result == "approval_required"
            and decision.arguments == snapshot.arguments
            and snapshot.step_version == step.version
            and snapshot.tool_id == step.tool_id
            and snapshot.tool_version == step.tool_version
            and snapshot.risk == step.risk
            and snapshot.scope == scope
            and snapshot.permission_digest
            == (digest(permission.model_dump(mode="json")) if permission else None)
        )

    def _retire(
        self,
        records: TaskRecords,
        approval: Approval,
        task: Task,
        step: Step,
        at: datetime,
    ) -> Approval | None:
        status: Stale
        if approval.expires_at <= at:
            status = "EXPIRED"
        elif not self._matches(records, approval, task, step, at):
            status = "REVOKED"
        else:
            return None
        updated = self._save(records, approval, status, at)
        if (
            task.status in {"AWAITING_APPROVAL", "READY"}
            and step.status == "AWAITING_APPROVAL"
            and task.cursor == step.ordinal
            and step.version == approval.step_version
            and not records.open_attempts(task.id)
        ):
            change_step(records, step, "BLOCKED")
            change_task(records, task, "BLOCKED", at, changes={"error_code": f"APPROVAL_{status}"})
        _audit(records, f"APPROVAL_{status}", at, task=task, step=step, approval=updated)
        return updated

    @staticmethod
    def _save(
        records: TaskRecords,
        approval: Approval,
        status: Literal["APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"],
        at: datetime,
    ) -> Approval:
        date_field = "consumed_at" if status == "CONSUMED" else "decided_at"
        updated = approval.model_copy(update={"status": status, date_field: at})
        records.save_approval(updated, approval.status)
        return updated

    def decide(
        self,
        owner: str,
        approval_id: UUID,
        expected_version: int,
        fingerprint: str,
        decision: Literal["approve", "reject"],
        at: datetime,
        *,
        session: str | None = None,
    ) -> Approval:
        def apply(records: TaskRecords) -> Approval | Denied:
            approval = records.approval(approval_id)
            if approval is None or approval.owner_id != owner:
                _audit(records, "APPROVAL_NOT_FOUND", at, actor="owner")
                return Denied("APPROVAL_NOT_FOUND")
            task = load_task(records, approval.task_id, owner=owner)
            step = load_step(records, task, approval.step_id)
            if task.execution_owner == "coding":
                # Only the coding workflow may decide, expire or revoke its approvals.
                _audit(
                    records,
                    "APPROVAL_CONFLICT",
                    at,
                    task=task,
                    step=step,
                    approval=approval,
                    actor="owner",
                )
                return Denied("APPROVAL_CONFLICT")
            if approval.status in {"PENDING", "APPROVED"}:
                approval = self._retire(records, approval, task, step, at) or approval
            if approval.status == "EXPIRED":
                return Denied("APPROVAL_EXPIRED")
            if (
                approval.status != "PENDING"
                or expected_version != approval.step_version
                or fingerprint != approval.fingerprint
                or decision not in {"approve", "reject"}
            ):
                _audit(
                    records,
                    "APPROVAL_CONFLICT",
                    at,
                    task=task,
                    step=step,
                    approval=approval,
                    actor="owner",
                )
                return Denied("APPROVAL_CONFLICT")
            control = records.controls()
            if decision == "approve" and (control.stop_latched or control.restore_pending):
                _audit(
                    records,
                    "STOP_ACTIVE",
                    at,
                    task=task,
                    step=step,
                    approval=approval,
                    actor="owner",
                )
                return Denied("STOP_ACTIVE")
            if decision == "approve":
                updated = self._save(records, approval, "APPROVED", at)
                change_task(
                    records,
                    task,
                    "READY",
                    at,
                    changes={"evidence": approved_by(task.evidence, session)},
                )
            else:
                updated = self._save(records, approval, "REJECTED", at)
                change_step(records, step, "BLOCKED")
                change_task(
                    records, task, "BLOCKED", at, changes={"error_code": "APPROVAL_REJECTED"}
                )
            _audit(
                records,
                f"APPROVAL_{updated.status}",
                at,
                task=task,
                step=step,
                approval=updated,
                actor="owner",
            )
            return updated

        return self._finish(self._repository.write(apply))

    def list(
        self,
        owner: str,
        status: str | None,
        task_id: UUID | None,
        limit: int,
        offset: int,
        at: datetime,
    ) -> tuple[list[Approval], int]:
        def current(records: TaskRecords) -> tuple[list[Approval], int]:
            active, _ = records.owner_approvals(owner, task_id=task_id, live=True)
            for approval in active:
                task = load_task(records, approval.task_id, owner=owner)
                step = load_step(records, task, approval.step_id)
                self._retire(records, approval, task, step, at)
            found, total = records.owner_approvals(
                owner, status=status, task_id=task_id, limit=limit, offset=offset
            )
            return found, total

        if not 1 <= limit <= 100 or not 0 <= offset <= 100_000:
            raise Denied("APPROVAL_CONFLICT")
        return self._repository.write(current)

    def consume_in(
        self,
        records: TaskRecords,
        *,
        attempt: Attempt,
        owner: str,
        task_version: int,
        at: datetime,
    ) -> None:
        """Caller must hold the gate and own this writer transaction. Performs no I/O."""
        if attempt.approval_id is None:
            raise Denied("APPROVAL_CONFLICT")
        approval = records.approval(attempt.approval_id)
        if approval is None or approval.owner_id != owner:
            raise Denied("APPROVAL_NOT_FOUND")
        task = load_task(records, approval.task_id, owner=owner, version=task_version)
        step = load_step(records, task, approval.step_id)
        control = records.controls()
        if control.stop_latched or control.restore_pending:
            raise Denied("STOP_ACTIVE")
        if approval.status == "EXPIRED" or at >= approval.expires_at:
            raise Denied("APPROVAL_EXPIRED")
        if (
            approval.status != "APPROVED"
            or attempt.step_id != step.id
            or attempt.fingerprint != approval.fingerprint
            or attempt.phase != "INTENT"
            or attempt.outcome is not None
            or attempt.created_at != at
            or attempt.updated_at != at
            or records.open_attempts(task.id)
            or records.unresolved_provider_holds(task.id)
            or not self._matches(records, approval, task, step, at)
        ):
            raise Denied("APPROVAL_CONFLICT")
        records.create_attempt(attempt)
        updated = self._save(records, approval, "CONSUMED", at)
        _audit(
            records,
            "APPROVAL_CONSUMED",
            at,
            task=task,
            step=step,
            approval=updated,
            attempt=attempt,
        )
