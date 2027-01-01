"""C1: reading approvals must never cancel an approval owned by the coding workflow."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_coding_workflow_p304c import (
    BASE,
    NATIVE,
    _make_demo_workspace,
    _mock_attestation,
    _settings,
)

from ai_assistant.api.app import create_app
from ai_assistant.api.schemas import CodingFileChangeView, CodingVerificationView
from ai_assistant.api.services import ApprovalControls
from ai_assistant.coding import workflow
from ai_assistant.coding.workflow import CodingWorkflowManager
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Attempt, Step, Task
from ai_assistant.storage.repositories import TaskRepository
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Permission, Policy, Scope, digest
from ai_assistant.tools.registry import Denied, ReadArgs, TextResult, Tool, ToolRegistry

STAGES = ("execution", "apply")


@dataclass
class Clock:
    offset: timedelta = field(default_factory=timedelta)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


@dataclass
class App:
    http: TestClient
    repository: TaskRepository
    approvals: ApprovalManager
    coding: CodingWorkflowManager
    clock: Clock
    source: Path
    runs: list[UUID]

    def get(self, path: str) -> Any:
        response = self.http.get("/api/v1" + path, headers=NATIVE)
        assert response.status_code == 200, response.text
        return response.json()

    def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        return self.http.post("/api/v1" + path, headers=NATIVE, json=body)

    def propose(self) -> dict[str, Any]:
        workspace = self.get("/coding/agents")["workspaces"][0]["workspace_id"]
        created = self.post(
            "/coding/tasks",
            {
                "agent_id": "codex",
                "workspace_id": workspace,
                "goal": "Fix the discount divisor",
                "target_paths": ["pricing_calc.py"],
            },
        )
        assert created.status_code == 201, created.text
        return dict(created.json())

    def pending(self, stage: str) -> tuple[str, dict[str, Any]]:
        """Return the task and its pending approval for the requested stage."""
        task = self.propose()
        task_id = task["task_id"]
        if stage == "execution":
            return task_id, task["execution_approval"]
        assert self.approve(task_id, task["execution_approval"]).status_code == 202
        deadline = time.monotonic() + 10
        while (task := self.get(f"/coding/tasks/{task_id}"))["status"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert task["status"] == "ready_for_review", task
        return task_id, task["apply_approval"]

    def approve(
        self, task_id: str, approval: dict[str, Any], decision: str = "approve"
    ) -> httpx.Response:
        return self.post(
            f"/coding/tasks/{task_id}/approve",
            {
                "approval_id": approval["approval_id"],
                "fingerprint": approval["fingerprint"],
                "decision": decision,
            },
        )

    def accept(self, stage: str, task_id: str, approval: dict[str, Any]) -> httpx.Response:
        if stage == "execution":
            return self.approve(task_id, approval)
        return self.post(
            f"/coding/tasks/{task_id}/apply",
            {
                "approval_id": approval["approval_id"],
                "fingerprint": approval["fingerprint"],
                "decision": "apply",
            },
        )

    def stored(self, approval: dict[str, Any]) -> Approval:
        record = self.repository.read(lambda rows: rows.approval(UUID(approval["approval_id"])))
        assert record is not None
        return record

    def set_status(self, approval: dict[str, Any], status: str) -> None:
        record = self.stored(approval)
        self.repository.write(
            lambda rows: rows.save_approval(
                record.model_copy(update={"status": status, "decided_at": self.clock()}),
                record.status,
            )
        )

    def ordinary(self) -> Approval:
        """Create a valid approval in the general format, owned by a planner task."""
        now = self.clock()
        task = Task(
            id=uuid4(),
            owner_id="owner",
            instruction="Synthetic review",
            request_hash="fixture",
            status="AWAITING_APPROVAL",
            deadline=now + timedelta(hours=2),
            created_at=now,
            updated_at=now,
        )
        step = Step(
            id=uuid4(),
            task_id=task.id,
            ordinal=0,
            tool_id="review_fixture",
            tool_version="1",
            arguments={"path": "public.txt"},
            risk="R3",
            status="AWAITING_APPROVAL",
        )
        # The background worker blocks a waiting task that has no approval yet, so keep it out.
        with self.repository.database.execution_gate.lock:
            self.repository.write(lambda rows: (rows.create_task(task), rows.create_step(step)))
            return self.approvals.request("owner", task.id, 1, step.id, 1, now)


def _evidence(task: Task, step: Step) -> tuple[Scope, Permission]:
    scope = Scope(boundary="workspace", root_identity="a" * 64, target_identity="b" * 64)
    return scope, Permission(
        owner=task.owner_id,
        task=task.id,
        step=step.id,
        step_version=step.version,
        tool_id=step.tool_id,
        tool_version=step.tool_version,
        scope=scope,
        arguments_digest=digest(step.arguments),
        expires_at=task.deadline,
    )


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    root = _make_demo_workspace(tmp_path)
    source = root / "demo-pricing" / "pricing_calc.py"
    clock = Clock()
    managers: list[CodingWorkflowManager] = []
    runs: list[UUID] = []

    class Captured(CodingWorkflowManager):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            managers.append(self)

        async def _run_isolated_execution(self, state: Any, att: Any) -> None:
            """Stand in for the sandbox: produce one verified change without running anything."""
            runs.append(state.task_id)
            before = source.read_bytes()
            after = before.replace(b"// 10\n", b"// 100\n").replace(b"// 10\r", b"// 100\r")
            state.staged_changes = (
                CodingFileChangeView(
                    path="pricing_calc.py",
                    kind="modify",
                    before_sha256=sha256(before).hexdigest(),
                    after_sha256=sha256(after).hexdigest(),
                    unified_diff="synthetic",
                    added_lines=1,
                    removed_lines=1,
                ),
            )
            state.staged_after_bytes = {"pricing_calc.py": after}
            state.verification = CodingVerificationView(passed=True)
            self._active_exec_task_id = None
            self._prepare_review(state)

    monkeypatch.setattr(workflow, "CodingWorkflowManager", Captured)
    policy = Policy(
        ToolRegistry(
            (Tool("review_fixture", ReadArgs, TextResult, "R3", "workspace", 256, 1, enabled=True),)
        )
    )
    with Database.open() as database:
        repository = TaskRepository(database)
        approvals = ApprovalManager(repository, policy, evidence=_evidence)
        with TestClient(
            create_app(
                _settings(),
                database,
                clock=clock,
                workspace_root=root,
                controls=ApprovalControls(repository, clock, manager=approvals),
                codex_upstream_transport=httpx.MockTransport(lambda _: httpx.Response(500)),
                codex_attestation_fn=_mock_attestation(),
            ),
            base_url=BASE,
        ) as http:
            yield App(http, repository, approvals, managers[0], clock, source, runs)


def _page_refresh(app: App) -> None:
    """The requests that app.component.ts sends at start and after a refresh."""
    app.get("/system/status")
    app.get("/tasks?limit=50&offset=0")
    app.get("/approvals?limit=50&offset=0&status=PENDING")
    app.get("/conversations")


def _open_tasks(app: App) -> None:
    app.get("/tasks?limit=50&offset=0")
    app.get("/approvals?limit=50&offset=0&status=PENDING")


def _open_task_details(app: App) -> None:
    for task in app.get("/tasks?limit=50&offset=0")["items"]:
        app.get(f"/tasks/{task['task_id']}")
        app.get(f"/tasks/{task['task_id']}/audit")


def _open_approvals(app: App) -> None:
    app.get("/approvals?limit=50&offset=0&status=PENDING")


def _change_filter(app: App) -> None:
    for status in ("", "PENDING", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"):
        app.get("/approvals?limit=50&offset=0" + (f"&status={status}" if status else ""))
    for task in app.get("/tasks?limit=50&offset=0")["items"]:
        app.get(f"/approvals?task_id={task['task_id']}")


def _decide_other(app: App, decision: str) -> None:
    other = app.ordinary()
    listed = app.get("/approvals?limit=50&offset=0&status=PENDING")
    assert [item["approval_id"] for item in listed["items"]] == [str(other.id)]
    assert listed["total"] == 1
    decided = app.post(
        f"/approvals/{other.id}/decision",
        {"decision": decision, "fingerprint": other.fingerprint, "expected_version": 1},
    )
    assert decided.status_code == 200, decided.text
    app.get("/approvals?limit=50&offset=0&status=PENDING")
    app.get(f"/tasks/{other.task_id}")


TRIGGERS: dict[str, Callable[[App], None]] = {
    "app start or page refresh": _page_refresh,
    "open Tasks": _open_tasks,
    "open task details": _open_task_details,
    "open Approvals": _open_approvals,
    "change Approvals filter": _change_filter,
    "approve a different approval": lambda app: _decide_other(app, "approve"),
    "reject a different approval": lambda app: _decide_other(app, "reject"),
}


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("trigger", TRIGGERS)
def test_reads_leave_coding_approval_pending_and_approvable(
    app: App, stage: str, trigger: str
) -> None:
    task_id, approval = app.pending(stage)
    before = app.repository.read(lambda rows: (rows.task(UUID(task_id)), rows.steps(UUID(task_id))))
    TRIGGERS[trigger](app)
    TRIGGERS[trigger](app)
    assert app.stored(approval).status == "PENDING"
    after = app.repository.read(lambda rows: (rows.task(UUID(task_id)), rows.steps(UUID(task_id))))
    assert after == before

    accepted = app.accept(stage, task_id, approval)
    assert accepted.status_code == (202 if stage == "execution" else 200), accepted.text
    assert app.stored(approval).status == "CONSUMED"
    # Single use and replay protection still hold, also after more reads.
    TRIGGERS[trigger](app)
    replay = app.accept(stage, task_id, approval)
    assert replay.status_code == 409
    assert len(app.runs) == 1
    assert app.stored(approval).status == "CONSUMED"
    if stage == "apply":
        assert b"// 100" in app.source.read_bytes()


@pytest.mark.parametrize("stage", STAGES)
def test_reads_leave_approved_coding_approval_unchanged(app: App, stage: str) -> None:
    task_id, approval = app.pending(stage)
    app.set_status(approval, "APPROVED")
    for trigger in TRIGGERS.values():
        trigger(app)
    assert app.stored(approval).status == "APPROVED"
    # An approval that is already decided cannot be decided again.
    replay = app.accept(stage, task_id, approval)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "APPROVAL_REPLAY_DENIED"


@pytest.mark.parametrize("decision", ("approve", "reject"))
@pytest.mark.parametrize("status", ("PENDING", "APPROVED"))
@pytest.mark.parametrize("stage", STAGES)
def test_general_decision_route_refuses_coding_without_cancelling(
    app: App, stage: str, status: str, decision: str
) -> None:
    task_id, approval = app.pending(stage)
    if status == "APPROVED":
        app.set_status(approval, status)
    body = {
        "decision": decision,
        "fingerprint": approval["fingerprint"],
        "expected_version": 1,
    }
    refused = app.post(f"/approvals/{approval['approval_id']}/decision", body)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "APPROVAL_CONFLICT"
    record = app.stored(approval)
    assert record.status == status
    with pytest.raises(Denied, match="APPROVAL_NOT_FOUND"):
        app.approvals.decide(
            "someone-else", record.id, 1, record.fingerprint, "approve", app.clock()
        )
    assert app.stored(approval).status == status
    if status == "PENDING":
        assert app.accept(stage, task_id, approval).status_code in {200, 202}


@pytest.mark.parametrize("status", ("PENDING", "APPROVED"))
@pytest.mark.parametrize("stage", STAGES)
def test_general_request_and_consume_refuse_coding_without_cancelling(
    app: App, stage: str, status: str
) -> None:
    task_id, approval = app.pending(stage)
    if status == "APPROVED":
        app.set_status(approval, status)
    record = app.stored(approval)
    task = app.repository.read(lambda rows: rows.task(UUID(task_id)))
    assert task is not None
    now = app.clock()
    with pytest.raises(Denied):
        app.approvals.request("owner", task.id, task.version, record.step_id, 1, now)
    attempt = Attempt(
        id=uuid4(),
        step_id=record.step_id,
        approval_id=record.id,
        fingerprint=record.fingerprint,
        created_at=now,
        updated_at=now,
        attempt_no=1,
    )
    with pytest.raises(Denied, match="APPROVAL_CONFLICT"):
        app.repository.write(
            lambda rows: app.approvals.consume_in(
                rows, attempt=attempt, owner="owner", task_version=task.version, at=now
            )
        )
    assert app.stored(approval) == record


@pytest.mark.parametrize("change", ("snapshot", "fingerprint"))
def test_altered_ordinary_approval_is_still_revoked(app: App, change: str) -> None:
    _, coding = app.pending("execution")
    other = app.ordinary()
    value = '{"stage":"isolated_execution","risk_tier":"R3"}' if change == "snapshot" else "0" * 64
    app.repository.database.write(
        lambda db: db.execute(
            f"UPDATE approvals SET {change} = ? WHERE id = ?", (value, str(other.id))
        )
    )
    assert app.get("/approvals")["items"] == []
    stored = app.repository.read(lambda rows: rows.approval(other.id))
    task = app.repository.read(lambda rows: rows.task(other.task_id))
    assert stored is not None and stored.status == "REVOKED"
    assert task is not None and task.status == "BLOCKED"
    assert app.stored(coding).status == "PENDING"


@pytest.mark.parametrize("evicted", (False, True), ids=("tracked", "history only"))
@pytest.mark.parametrize("status", ("PENDING", "APPROVED"))
@pytest.mark.parametrize("stage", STAGES)
def test_expired_coding_approval_expires_consistently(
    app: App, stage: str, status: str, evicted: bool
) -> None:
    task_id, approval = app.pending(stage)
    if status == "APPROVED":
        app.set_status(approval, status)
    app.clock.offset = timedelta(hours=1)
    if evicted:
        app.coding._state.clear()
    app.get("/approvals")
    app.get("/approvals")
    assert app.stored(approval).status == "EXPIRED"
    task = app.repository.read(lambda rows: rows.task(UUID(task_id)))
    assert task is not None
    assert (task.status, task.error_code) == ("FAILED", "APPROVAL_EXPIRED")
    detail = app.get(f"/coding/tasks/{task_id}")
    assert (detail["status"], detail["error_code"]) == ("failed", "APPROVAL_EXPIRED")
    view = detail["execution_approval" if stage == "execution" else "apply_approval"]
    assert view["status"] == "EXPIRED"
    assert app.accept(stage, task_id, approval).status_code in {404, 409}
    assert len(app.runs) == (0 if stage == "execution" else 1)
    assert b"// 10\n" in app.source.read_bytes().replace(b"\r\n", b"\n")


@pytest.mark.parametrize("stage", STAGES)
def test_expiry_is_still_reported_when_the_decision_arrives_late(app: App, stage: str) -> None:
    task_id, approval = app.pending(stage)
    app.clock.offset = timedelta(hours=1)
    late = app.accept(stage, task_id, approval)
    assert late.status_code == 410
    assert app.stored(approval).status == "EXPIRED"
    assert app.get(f"/coding/tasks/{task_id}")["error_code"] == "APPROVAL_EXPIRED"


@pytest.mark.parametrize("stage", STAGES)
def test_emergency_stop_still_revokes_after_reads(app: App, stage: str) -> None:
    task_id, approval = app.pending(stage)
    for trigger in (_page_refresh, _open_tasks, _open_approvals, _change_filter):
        trigger(app)
    assert app.post("/system/emergency-stop", {"action": "activate"}).status_code == 200
    assert app.stored(approval).status == "REVOKED"
    assert app.get(f"/coding/tasks/{task_id}")["status"] == "cancelled"
    assert app.accept(stage, task_id, approval).status_code in {409, 503}


@pytest.mark.parametrize("stage", STAGES)
def test_wrong_fingerprint_still_refused_after_reads(app: App, stage: str) -> None:
    task_id, approval = app.pending(stage)
    _open_approvals(app)
    wrong = app.accept(stage, task_id, {**approval, "fingerprint": "0" * 64})
    assert wrong.status_code == 409
    assert app.stored(approval).status == "PENDING"
