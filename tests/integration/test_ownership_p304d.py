"""Offline claim, restart and coding history guarantees."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from test_sqlite_storage import protected  # noqa: F401

from ai_assistant.api.schemas import CodingApprovalView, CodingFileChangeView, CodingTaskDetail
from ai_assistant.coding import history
from ai_assistant.coding.workflow import CodingWorkflowManager
from ai_assistant.config import Settings
from ai_assistant.domain.lifecycle import IntakeAdmission, TaskIntake
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.storage.database import Database
from ai_assistant.storage.migrations import migrate, packaged_migrations, verify_integrity
from ai_assistant.storage.repositories import Conflict, TaskRepository

NOW = datetime(2026, 12, 21, tzinfo=UTC)
ADMISSION = IntakeAdmission(deadline=NOW + timedelta(minutes=5))
REQUEST = TaskIntake(instruction="Identical task regardless of execution owner")


def test_atomic_ownership() -> None:
    with Database.open() as db:
        manager = TaskManager(TaskRepository(db))
        others = [
            manager.submit("fixture", REQUEST, ADMISSION, NOW, execution_owner=k)[0]
            for k in ("coding", "research", "retrieval", "specialist", "legacy")
        ]
        planned, _ = manager.submit("fixture", REQUEST, ADMISSION, NOW)
        with ThreadPoolExecutor(4) as pool:
            claims = list(pool.map(manager.claim_next, [NOW] * 4))
        assert [claim.task_id for claim in claims if claim] == [planned.id]
        assert manager.claim_next(NOW + timedelta(days=1)) is None
        for item in others:
            assert manager.detail("fixture", item.id)[0] == item


def test_history_restart(protected: Path) -> None:  # noqa: F811
    path = protected / "history.db"
    with Database.open(path, trusted_root=protected) as db:
        repo = TaskRepository(db)
        manager = TaskManager(repo)
        items = [
            manager.submit("fixture", REQUEST, ADMISSION, NOW, execution_owner="coding")[0]
            for _ in range(2)
        ]
        for index, item in enumerate(items):
            detail = CodingTaskDetail(
                task_id=str(item.id),
                agent_id="codex",
                display_name="fixture",
                workspace_id="abc",
                workspace_name="repo",
                goal=REQUEST.instruction,
                status="awaiting_execution_approval",
                created_at=NOW.isoformat(),
                updated_at=NOW.isoformat(),
                execution_approval=CodingApprovalView(
                    approval_id=str(uuid4()),
                    stage="isolated_execution",
                    status="PENDING",
                    fingerprint="a" * 64,
                    expires_at=NOW.isoformat(),
                ),
            )
            with pytest.raises(Conflict):
                repo.write(
                    lambda r, d=detail: history.save(
                        r, d.model_copy(update={"status": "applied"}), NOW, "apply"
                    )
                )

            def save(status, stage, d=detail):
                d.status = status
                repo.write(lambda r: history.save(r, d, NOW, stage))

            save("awaiting_execution_approval", "proposal_created")
            detail.execution_approval.status = "CONSUMED"
            save("running", "approval_consumed")
            save("running", "verifying_diff")
            detail.apply_approval = detail.execution_approval.model_copy(
                update={"stage": "explicit_application", "status": "PENDING"}
            )
            detail.patch_digest = "f" * 64
            detail.proposed_changes = [
                CodingFileChangeView(
                    path="example.py",
                    kind="modify",
                    unified_diff="private diff",
                    added_lines=1,
                    removed_lines=1,
                )
            ]
            save("ready_for_review", "ready_for_review")
            if index:
                detail.apply_approval.status = "CONSUMED"
                save("applied", "patch_applied")
    with Database.open(path, trusted_root=protected) as db:
        coding = CodingWorkflowManager(
            database=db,
            settings=Settings(app_env="test", local_api_token="abc123XYZ_-" * 4),
            project_root=protected,
            workspace_root=protected,
            clock=lambda: NOW,
        )
        coding.recover()
        coding.recover()
        assert coding.list_tasks("other") == []
        assert len(coding.list_tasks("fixture")) == 2
        reviewed = coding.get_task("fixture", items[0].id)
        assert reviewed.status == "interrupted" and reviewed.error_code == "ARTIFACTS_UNAVAILABLE"
        assert reviewed.patch_digest == "f" * 64 and not reviewed.proposed_changes[0].unified_diff
        assert coding.get_task("fixture", items[1].id).status == "applied"
        assert not coding._state


def test_legacy_upgrade_backup(tmp_path: Path) -> None:
    plan = packaged_migrations()
    with (
        closing(sqlite3.connect(tmp_path / "fixture.db", autocommit=True)) as db,
        closing(sqlite3.connect(tmp_path / "backup.db", autocommit=True)) as copy,
    ):
        migrate(db, plan[:3])
        db.execute("""INSERT INTO tasks
        (id,owner_id,instruction,routing,metadata,status,version,cursor,
        deadline,recovery_count,plan,evidence,request_hash,normalized_intake,created_at,updated_at)
        VALUES ('id','owner','old','{}','{}','FAILED',1,0,'date',0,
        '{}','{}','old','{}','date','date')""")
        db.backup(copy)
        verify_integrity(copy)
        migrate(db)
        verify_integrity(db)
        assert db.execute("SELECT status,execution_owner FROM tasks").fetchone() == (
            "FAILED",
            "legacy",
        )
        assert copy.execute("PRAGMA user_version").fetchone() == (3,)
        assert copy.execute("SELECT status FROM tasks").fetchone() == ("FAILED",)


def test_qualification_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from run_p304c_live_browser_qualification import _fetch_task_detail

    def response(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tasks"):
            return httpx.Response(200, json=[{"task_id": "fixture"}])
        assert request.url.path.endswith("/tasks/fixture")
        return httpx.Response(200, json={"status": "ready_for_review"})

    with httpx.Client(transport=httpx.MockTransport(response)) as http:
        rows, detail = _fetch_task_detail(http, 8000, "fixture")
        assert len(rows) == 1 and detail == {"status": "ready_for_review"}
