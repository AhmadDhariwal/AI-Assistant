"""P1-07 acceptance using disposable storage and offline execution fixtures."""

import asyncio
import os
import sqlite3
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Literal
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from test_http_chat import BACKEND, BASE, NATIVE, TOKEN, _loop, _session
from test_model_gateway import NOW as PROVIDER_NOW
from test_model_gateway import scope

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.domain.lifecycle import (
    IntakeAdmission,
    StaleVersion,
    StopActive,
    TaskIntake,
    Verification,
)
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm import adapters, gateway
from ai_assistant.llm.contracts import GatewayError, ToolProposal
from ai_assistant.runtime.control import ExecutionControl
from ai_assistant.runtime.executor import METADATA, Executor, Fixture, RunningTool
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Attempt, Document, Step
from ai_assistant.storage.repositories import TaskRecords, TaskRepository
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import Empty, SafeMetadata, Tool, ToolRegistry

AT = datetime(2026, 12, 10, tzinfo=UTC)


def make_worker(
    db: Database,
    fixture: Fixture = METADATA,
    *,
    risk: Literal["R0", "R3"] = "R0",
    clock: Callable[[], datetime] = lambda: AT,
    proposer=None,
) -> tuple[Worker, ExecutionControl]:
    repository = TaskRepository(db)
    tasks = TaskManager(repository)
    policy = Policy(
        ToolRegistry(
            (
                Tool("fixture", Empty, SafeMetadata, risk, "none", 256, 1, enabled=True),
                Tool("second", Empty, SafeMetadata, "R0", "none", 256, 1, enabled=True),
            )
        )
    )
    approvals = ApprovalManager(repository, policy)
    executor = Executor(
        db, tasks, policy, approvals, clock, {"fixture": fixture, "second": METADATA}
    )
    return (
        Worker(db, tasks, approvals, executor, policy, clock, proposer=proposer),
        ExecutionControl(db, ConversationManager(db), clock),
    )


def submit(worker: Worker, instruction: str = "fixture") -> UUID:
    now = worker.clock()
    task, replay = worker.tasks.submit(
        "owner",
        TaskIntake(instruction=instruction),
        IntakeAdmission(deadline=now + timedelta(minutes=10)),
        now,
    )
    assert not replay
    return task.id


def attempts(db: Database, task: UUID) -> list[tuple[str, str, str | None]]:
    return db.read(
        lambda c: [
            tuple(row)
            for row in c.execute(
                "SELECT a.id,a.phase,a.outcome FROM execution_attempts a JOIN task_steps s "
                "ON a.step_id=s.id WHERE s.task_id=? ORDER BY s.ordinal,a.attempt_no",
                (str(task),),
            )
        ]
    )


def stop_records(db: Database) -> list[tuple[str, str]]:
    return db.read(
        lambda c: [
            tuple(row)
            for row in c.execute(
                "SELECT event_code, evidence_refs FROM audit_events "
                "WHERE event_code LIKE 'emergency_stop%' ORDER BY sequence"
            )
        ]
    )


@pytest.mark.parametrize(
    ("source", "recorded"),
    [
        ("phone", "phone"),
        ("laptop", "laptop"),
        (None, "unknown"),
        ("", "unknown"),
        ("a phone; or not", "unknown"),
        (7, "unknown"),
        (["phone"], "unknown"),
    ],
)
def test_stop_records_who_pressed_and_never_needs_it(source: object, recorded: str) -> None:
    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        worker, controls = make_worker(db)
        identifier = submit(worker)
        state, count, _, _ = controls.stop(
            "owner",
            activate=True,
            generation=None,
            source=source,  # type: ignore[arg-type]
        )
        assert state.stop_latched and count == 1
        assert stop_records(db) == [("emergency_stop_activated", f'["source:{recorded}"]')]
        # A second press changes nothing, whoever it was. The first one has stopped everything.
        again, _, _, _ = controls.stop("owner", activate=True, generation=None, source="laptop")
        assert again == state and len(stop_records(db)) == 1
        runner.run(worker.tick())
        assert worker.tasks.detail("owner", identifier)[0].status == "CANCELLED"
        assert attempts(db, identifier) == []


def test_exec01_cancel_wins_before_dispatch() -> None:
    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        worker, controls = make_worker(db)
        identifier = submit(worker)
        runner.run(worker.tick())
        task, (step,) = worker.tasks.detail("owner", identifier)
        claim = worker.tasks.claim_step(identifier, task.version, step.id, step.version, AT)
        assert controls.cancel("owner", identifier).status == "CANCEL_REQUESTED"
        with pytest.raises(StaleVersion):
            runner.run(worker.executor.execute(claim))
        runner.run(worker.tick())
        assert worker.tasks.detail("owner", identifier)[0].status == "CANCELLED"
        assert attempts(db, identifier) == []


@pytest.mark.parametrize("emergency", [False, True])
def test_exec02_cancel01_dispatch_wins_signals_active_work(emergency: bool) -> None:
    async def run(db: Database) -> None:
        entered, cleanup_entered, allow_cleanup = asyncio.Event(), asyncio.Event(), asyncio.Event()
        starts: list[UUID] = []

        async def wait() -> Document:
            entered.set()
            await asyncio.Future()
            raise AssertionError("Cancelled work returned.")

        async def cleanup() -> bool:
            cleanup_entered.set()
            await allow_cleanup.wait()
            return True

        def start(identifier: UUID, args: Document) -> RunningTool:
            starts.append(identifier)
            assert attempts(db, task_id) == [(str(identifier), "INTENT", None)]
            return RunningTool(wait, cleanup)

        worker, controls = make_worker(db, Fixture(start, METADATA.verify, no_external_effect=True))
        task_id = submit(worker)
        await worker.tick()
        job = asyncio.create_task(worker.tick())
        await asyncio.wait_for(entered.wait(), 3)
        if emergency:
            state, count, active, _ = controls.stop("owner", activate=True, generation=None)
            assert state.stop_latched and count == active == 1
        else:
            first = controls.cancel("owner", task_id)
            assert first.status == "CANCEL_REQUESTED"
            assert controls.cancel("owner", task_id) == first
        await asyncio.wait_for(cleanup_entered.wait(), 3)
        assert worker.tasks.detail("owner", task_id)[0].status == "CANCEL_REQUESTED"
        if emergency:
            from ai_assistant.domain.lifecycle import IllegalTransition

            with pytest.raises(IllegalTransition):
                controls.stop("owner", activate=False, generation=state.generation)
        allow_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await job
        await worker.tick()
        assert worker.tasks.detail("owner", task_id)[0].status == "CANCELLED"
        assert len(starts) == len(attempts(db, task_id)) == 1
        if emergency:
            with pytest.raises(StaleVersion):
                controls.stop("owner", activate=False, generation=0)
            reset, _, _, _ = controls.stop("owner", activate=False, generation=state.generation)
            assert not reset.stop_latched
            await worker.tick()
            assert len(starts) == 1

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run(db))


@pytest.mark.parametrize("emergency", [False, True])
def test_cancel02_unconfirmed_cleanup_is_durably_quarantined(
    tmp_path: Path, emergency: bool
) -> None:
    database = tmp_path / "runtime.sqlite3"
    starts: list[UUID] = []

    async def run(db: Database) -> UUID:
        entered = asyncio.Event()

        async def wait() -> Document:
            entered.set()
            await asyncio.Future()
            raise AssertionError("Cancelled work returned.")

        async def cleanup() -> bool:
            return False

        def start(identifier: UUID, args: Document) -> RunningTool:
            starts.append(identifier)
            return RunningTool(wait, cleanup)

        worker, controls = make_worker(db, Fixture(start, METADATA.verify))
        task_id = submit(worker)
        await worker.tick()
        job = asyncio.create_task(worker.tick())
        await asyncio.wait_for(entered.wait(), 3)
        if emergency:
            state, _, _, _ = controls.stop("owner", activate=True, generation=None)
            assert state.stop_latched
        else:
            controls.cancel("owner", task_id)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(job, 3)
        task, (step,) = worker.tasks.detail("owner", task_id)
        assert task.status == step.status == "UNKNOWN_OUTCOME"
        assert attempts(db, task_id) == [(str(starts[0]), "LAUNCHED", "UNKNOWN")]
        assert worker.gate.failed
        with pytest.raises(StopActive):
            await worker.tick()
        return task_id

    with (
        Database.open(database, trusted_root=tmp_path) as db,
        asyncio.Runner(loop_factory=_loop) as runner,
    ):
        task_id = runner.run(run(db))

    with (
        Database.open(database, trusted_root=tmp_path) as db,
        asyncio.Runner(loop_factory=_loop) as runner,
    ):
        worker, controls = make_worker(db)
        worker.tasks.reconcile_startup(AT)
        assert worker.gate.failed
        with pytest.raises(StopActive):
            runner.run(worker.tick())
        task, (step,) = worker.tasks.detail("owner", task_id)
        assert task.status == step.status == "UNKNOWN_OUTCOME"
        assert attempts(db, task_id) == [(str(starts[0]), "LAUNCHED", "UNKNOWN")]
        assert len(starts) == 1
        if emergency:
            from ai_assistant.domain.lifecycle import IllegalTransition

            with pytest.raises(IllegalTransition):
                controls.stop("owner", activate=False, generation=1)


@pytest.mark.parametrize("verdict", ["verified", "inconclusive"])
def test_rec01_restart_verifies_only_original_approved_attempt(
    tmp_path: Path, verdict: Literal["verified", "inconclusive"]
) -> None:
    database = tmp_path / "runtime.sqlite3"
    starts: list[UUID] = []
    verified: list[UUID] = []

    def start(identifier: UUID, args: Document) -> RunningTool:
        starts.append(identifier)
        return METADATA.start(identifier, args)

    def verify(attempt: Attempt, step: Step) -> Verification:
        verified.append(attempt.id)
        assert attempt.result_evidence == {"status": "ok"}
        return Verification(verdict=verdict, reference="independent_fixture_evidence")

    fixture = Fixture(start, verify, in_process=True)
    with asyncio.Runner(loop_factory=_loop) as runner:
        with Database.open(database, trusted_root=tmp_path) as db:
            worker, _ = make_worker(db, fixture, risk="R3")
            identifier = submit(worker)
            for _ in range(3):
                runner.run(worker.tick())
            task, (step,) = worker.tasks.detail("owner", identifier)
            approval = worker.approvals.list("owner", "PENDING", identifier, 10, 0, AT)[0][0]
            worker.approvals.decide(
                "owner",
                approval.id,
                step.version,
                approval.fingerprint,
                "approve",
                AT,
            )
            task, _ = worker.tasks.detail("owner", identifier)
            worker.tasks.claim_step(task.id, task.version, step.id, step.version, AT)
        with Database.open(database, trusted_root=tmp_path) as db:
            worker, _ = make_worker(db, fixture, risk="R3")
            worker.tasks.reconcile_startup(AT)
            runner.run(worker.tick())
            checkpoint = attempts(db, identifier)
            assert checkpoint == [(str(starts[0]), "RESULT", "STARTED")]
            task, _ = worker.tasks.detail("owner", identifier)
            assert task.status == "VERIFYING"
            worker.tasks.claim_verifier(identifier, task.version, AT)
        with Database.open(database, trusted_root=tmp_path) as db:
            worker, _ = make_worker(db, fixture, risk="R3")
            worker.tasks.reconcile_startup(AT)
            runner.run(worker.tick())
            runner.run(worker.tick())
            status = "SUCCEEDED" if verdict == "verified" else "UNKNOWN_OUTCOME"
            assert worker.tasks.detail("owner", identifier)[0].status == status
            assert starts == verified and len(starts) == 1
            assert attempts(db, identifier)[0][0] == checkpoint[0][0]
            events = db.read(lambda c: TaskRecords(c).audit(identifier))
            assert [event.event_code for event in events].count("APPROVAL_CONSUMED") == 1
            assert [event.event_code for event in events].count("execution_intent") == 1


def test_rec01_intent_survives_registration_failure_without_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "registration-crash.sqlite3"
    launched: list[UUID] = []

    def starter(attempt: UUID, arguments: Document) -> RunningTool:
        launched.append(attempt)
        return METADATA.start(attempt, arguments)

    def fail_registration(*_args: object) -> None:
        raise sqlite3.OperationalError("fixture launch-acknowledgment fault")

    fixture = Fixture(starter, METADATA.verify, in_process=True)
    with asyncio.Runner(loop_factory=_loop) as runner:
        with Database.open(path, trusted_root=tmp_path) as db:
            worker, _ = make_worker(db, fixture)
            identifier = submit(worker)
            runner.run(worker.tick())
            monkeypatch.setattr(worker.executor, "_registered", fail_registration)
            with pytest.raises(sqlite3.OperationalError):
                runner.run(worker.tick())
            assert db.execution_gate.failed
            assert attempts(db, identifier) == [(str(launched[0]), "INTENT", None)]
        with Database.open(path, trusted_root=tmp_path) as db:
            worker, _ = make_worker(db, fixture)
            worker.tasks.reconcile_startup(AT)
            runner.run(worker.tick())
            assert worker.tasks.detail("owner", identifier)[0].status == "UNKNOWN_OUTCOME"
            assert attempts(db, identifier) == [(str(launched[0]), "INTENT", "UNKNOWN")]
            assert len(launched) == 1


def test_exec02_stop_persists_across_restart_and_blocks_a_claim(tmp_path: Path) -> None:
    path = tmp_path / "stopped.sqlite3"
    with asyncio.Runner(loop_factory=_loop) as runner:
        with Database.open(path, trusted_root=tmp_path) as db:
            worker, controls = make_worker(db)
            identifier = submit(worker)
            runner.run(worker.tick())
            task, (step,) = worker.tasks.detail("owner", identifier)
            claim = worker.tasks.claim_step(identifier, task.version, step.id, step.version, AT)
            state, count, _, _ = controls.stop("owner", activate=True, generation=None)
            assert state.stop_latched and count == 1
            with pytest.raises(StaleVersion):
                runner.run(worker.executor.execute(claim))
            repeat, count, _, _ = controls.stop("owner", activate=True, generation=None)
            assert repeat == state and count == 0
        with Database.open(path, trusted_root=tmp_path) as db:
            worker, controls = make_worker(db)
            worker.tasks.reconcile_startup(AT)
            runner.run(worker.tick())
            assert db.read(lambda c: TaskRecords(c).controls()) == state
            assert worker.tasks.detail("owner", identifier)[0].status == "CANCELLED"
            assert attempts(db, identifier) == []
            with pytest.raises(StopActive):
                submit(worker)
            controls.stop("owner", activate=False, generation=state.generation)
            runner.run(worker.tick())
            assert attempts(db, identifier) == []


def test_exec01_cancel_beats_verifier_completion() -> None:
    async def run(db: Database) -> None:
        entered, release = Event(), Event()

        def verify(attempt: Attempt, step: Step) -> Verification:
            entered.set()
            assert release.wait(4)
            return METADATA.verify(attempt, step)

        fixture = Fixture(
            METADATA.start,
            verify,
            in_process=True,
            no_external_effect=True,
        )
        worker, controls = make_worker(db, fixture)
        identifier = submit(worker)
        await worker.tick()
        await worker.tick()
        assert worker.tasks.detail("owner", identifier)[0].status == "VERIFYING"
        verification = asyncio.create_task(worker.tick())
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert controls.cancel("owner", identifier).status == "CANCEL_REQUESTED"
            assert db.execution_gate.count(identifier) == 1
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await verification
        await worker.tick()
        assert worker.tasks.detail("owner", identifier)[0].status == "CANCELLED"
        assert [row[2] for row in attempts(db, identifier)] == ["FAILED"]

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run(db))


@pytest.mark.parametrize("decision", ["expire", "reject"])
def test_app02_pending_or_approved_retired_without_launch(decision: str) -> None:
    now = AT
    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        worker, _ = make_worker(db, risk="R3", clock=lambda: now)
        identifier = submit(worker)
        for _ in range(3):
            runner.run(worker.tick())
        approval = worker.approvals.list("owner", "PENDING", identifier, 10, 0, AT)[0][0]
        approval = worker.approvals.decide(
            "owner",
            approval.id,
            approval.step_version,
            approval.fingerprint,
            "approve" if decision == "expire" else "reject",
            AT,
        )
        if decision == "expire":
            now = approval.expires_at
        runner.run(worker.tick())
        assert worker.tasks.detail("owner", identifier)[0].status == "BLOCKED"
        assert attempts(db, identifier) == []


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_cancel02_provider_hold_remains_uncertain_without_late_delivery(provider: str) -> None:
    async def run(db: Database) -> None:
        gateway, dest, pricing, permit, request, grants = scope(db, provider)
        entered = asyncio.Event()
        calls = 0

        async def transport(_: object):
            nonlocal calls
            calls += 1
            entered.set()
            await asyncio.Future()
            raise AssertionError("Cancelled provider returned.")

        job = asyncio.create_task(
            gateway.paid_fixture(
                request,
                dest,
                grants,
                pricing,
                permit,
                transport,
            )
        )
        arrival = asyncio.create_task(entered.wait())
        await asyncio.wait({arrival, job}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
        if job.done():
            await job
        assert arrival.done(), "Mock transport did not reach the admitted boundary."
        before = gateway.ledger.read(lambda ledger: ledger.balance("2026-12"))
        assert 0 < before.held <= 27_000_000
        controls = ExecutionControl(db, ConversationManager(db), lambda: PROVIDER_NOW)
        state, _, _, _ = controls.stop("owner", activate=True, generation=None)
        assert state.stop_latched
        with pytest.raises(asyncio.CancelledError):
            await job
        after = gateway.ledger.read(lambda ledger: ledger.balance("2026-12"))
        assert after.held == before.held and after.settled == 0
        assert (
            db.read(lambda c: c.execute("SELECT status FROM budget_reservations").fetchone()[0])
            == "UNCERTAIN"
        )
        with pytest.raises((GatewayError, StopActive)):
            await gateway.paid_fixture(request, dest, grants, pricing, permit, transport)
        assert calls == 1

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run(db))


def test_int01_typed_proposals_execute_in_order_and_disabled_tools_block() -> None:
    async def propose(task):
        return tuple(
            ToolProposal(name=name, arguments={}, call_id=f"fixture-{i}")
            for i, name in enumerate(("fixture", "second"))
        )

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        worker, _ = make_worker(db, proposer=propose)
        identifier = submit(worker, "Plan a fixture task")
        for _ in range(5):
            runner.run(worker.tick())
        task, steps = worker.tasks.detail("owner", identifier)
        assert task.status == "SUCCEEDED"
        assert [(step.tool_id, step.status) for step in steps] == [
            ("fixture", "SUCCEEDED"),
            ("second", "SUCCEEDED"),
        ]
        assert [a[2] for a in attempts(db, identifier)] == ["CONFIRMED", "CONFIRMED"]


def test_exec02_failed_latch_write_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        worker, controls = make_worker(db)
        identifier = submit(worker)
        runner.run(worker.tick())
        task, (step,) = worker.tasks.detail("owner", identifier)
        claim = worker.tasks.claim_step(task.id, task.version, step.id, step.version, AT)

        def fail(_: object) -> None:
            raise sqlite3.OperationalError("fixture storage fault")

        with monkeypatch.context() as patch:
            patch.setattr(db, "write", fail)
            with pytest.raises(sqlite3.OperationalError):
                controls.stop("owner", activate=True, generation=None)
        assert not db.read(lambda c: TaskRecords(c).controls()).stop_latched
        with pytest.raises(StopActive):
            runner.run(worker.executor.execute(claim))
        assert attempts(db, identifier) == []


def test_chat02_explicit_handoff_progress_replay_and_emergency_reset() -> None:
    with (
        Database.open() as db,
        TestClient(
            create_app(Settings(local_api_token=TOKEN, default_model_provider="mock"), db),
            base_url=BASE,
            backend_options=BACKEND,
        ) as http,
    ):
        owner = _session(http)
        chat = http.post("/api/v1/conversations", json={}, headers=owner).json()
        path = f"/api/v1/conversations/{chat['id']}"
        payload = {"text": "/task system_health", "mode": "action", "expected_revision": 1}
        headers = {**owner, "Idempotency-Key": "explicit-fixture"}
        created = http.post(path + "/messages", headers=headers, json=payload)
        assert created.status_code == 202, created.text
        turn = created.json()
        assert turn["linked_task_id"] is not None
        assert http.post(path + "/messages", headers=headers, json=payload).json() == turn
        assert http.get("/api/v1/tasks", headers=owner).json()["total"] == 1
        events = http.get(turn["events_path"], headers=owner)
        assert events.status_code == 200
        assert '"status": "verified"' in events.text
        task = http.get(f"/api/v1/tasks/{turn['linked_task_id']}", headers=owner).json()
        assert task["status"] == "SUCCEEDED"
        system_stop = "/api/v1/system/emergency-stop"
        stopped = http.post(system_stop, headers=NATIVE, json={"action": "activate"})
        assert stopped.status_code == 200 and stopped.json()["stop_active"] is True
        assert stop_records(db) == [("emergency_stop_activated", '["source:laptop"]')]
        assert (
            http.post(
                system_stop,
                headers=NATIVE,
                json={
                    "action": "reset",
                    "expected_generation": stopped.json()["stop_generation"],
                },
            ).json()["stop_active"]
            is False
        )


@pytest.mark.parametrize("before_launch", [True, False])
def test_cancel01_turn_stop_orders_mock_boundary_and_suppresses_output(
    monkeypatch: pytest.MonkeyPatch,
    before_launch: bool,
) -> None:
    async def run(db: Database) -> None:
        entered = asyncio.Event()
        cancelled = asyncio.Event()
        starts = []
        exchange = gateway.exchange

        async def mocked_exchange(*args, **kwargs):
            if before_launch:
                entered.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return await exchange(*args, **kwargs)

        async def mocked_stream(*_):
            starts.append(True)
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
            yield "This late text must never appear."

        monkeypatch.setattr(gateway, "exchange", mocked_exchange)
        monkeypatch.setattr(adapters, "_mock_stream", mocked_stream)
        app = create_app(Settings(local_api_token=TOKEN, default_model_provider="mock"), db)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url=BASE,
            ) as http,
        ):
            chat = (await http.post("/api/v1/conversations", headers=NATIVE, json={})).json()
            path = f"/api/v1/conversations/{chat['id']}"
            submitted = asyncio.create_task(
                http.post(
                    path + "/messages",
                    headers={**NATIVE, "Idempotency-Key": "stop-fixture"},
                    json={"text": "synthetic", "expected_revision": 1, "mode": "conversation"},
                )
            )
            await asyncio.wait_for(entered.wait(), 5)
            turn = (await http.get(path, headers=NATIVE)).json()["active_turn"]
            stop = await http.post(
                path + "/stop",
                headers=NATIVE,
                json={"turn_id": turn["turn_id"]},
            )
            assert stop.status_code == 202 and stop.json()["state"] == "STOP_REQUESTED"
            result = await submitted
            assert result.json()["state"] == "INTERRUPTED" and cancelled.is_set()
            repeat = await http.post(
                path + "/stop",
                headers=NATIVE,
                json={"turn_id": turn["turn_id"]},
            )
            assert repeat.status_code == 200 and repeat.json() == result.json()
            events = await http.get(turn["events_path"], headers=NATIVE)
            assert "text_delta" not in events.text and "interrupted" in events.text
            assert len(starts) == (0 if before_launch else 1)

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run(db))


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects require Windows")
def test_cancel02_windows_job_observes_descendant_cleanup(tmp_path: Path) -> None:
    parent = tmp_path / "parent.py"
    child = tmp_path / "child.py"
    child.write_text("import time\ntime.sleep(30)\n", encoding="ascii")
    parent.write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "subprocess.Popen([sys.executable, '-I', '-B', str(Path('child.py').resolve())])\n"
        "time.sleep(30)\n",
        encoding="ascii",
    )

    async def run(db: Database) -> None:
        stopped: list[bool] = []

        def start(attempt: UUID, arguments: Document) -> RunningTool:
            job = WindowsJob(Path(sys.executable), ("-I", "-B", str(parent)), tmp_path)
            jobs.append(job)

            async def wait() -> Document:
                await job.wait()
                return {"status": "ok"}

            async def cleanup() -> bool:
                proof = await job.cleanup(lambda: cooperative.append(True))
                stopped.append(proof)
                return proof

            return RunningTool(wait, cleanup)

        jobs: list[WindowsJob] = []
        cooperative: list[bool] = []
        worker, controls = make_worker(db, Fixture(start, METADATA.verify, no_external_effect=True))
        identifier = submit(worker)
        await worker.tick()
        task = asyncio.create_task(worker.tick())
        try:
            async with asyncio.timeout(4):
                while not jobs or jobs[0].active_count() < 2:
                    assert not task.done(), "Disposable child exited before joining the job."
                    await asyncio.sleep(0.02)
            state, _, active, _ = controls.stop("owner", activate=True, generation=None)
            assert state.stop_latched and active == 1
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        assert cooperative == stopped == [True]
        await worker.tick()
        assert worker.tasks.detail("owner", identifier)[0].status == "CANCELLED"

    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run(db))
