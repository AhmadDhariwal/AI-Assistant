"""P1-02 acceptance exercises on disposable SQLite profiles."""

import csv
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    BudgetDenied,
    Ledger,
    LiveTestRun,
    ProviderRate,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.maintenance import backup_daily, restore_offline
from ai_assistant.storage.migrations import Migration, MigrationError, migrate, packaged_migrations
from ai_assistant.storage.ownership import StorageBoundaryError, check_file
from ai_assistant.storage.records import (
    Approval,
    Attempt,
    AuditEntry,
    Conversation,
    Message,
    Step,
    Task,
    TurnIntake,
)
from ai_assistant.storage.repositories import Conflict, TaskRecords, TaskRepository

NOW = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
NEXT_MONTH = NOW + timedelta(minutes=2)


@pytest.fixture
def protected(tmp_path: Path) -> Path:
    if os.name != "nt":
        pytest.skip("File-backed acceptance requires Windows NTFS.")
    system = Path(os.environ["SystemRoot"]) / "System32"
    owner = subprocess.run(
        [str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    sid = next(csv.reader(line for line in owner.stdout.splitlines() if line.strip()))[1]
    subprocess.run(
        [
            str(system / "icacls.exe"),
            str(tmp_path),
            "/inheritance:r",
            "/grant:r",
            f"*{sid}:(OI)(CI)F",
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    (tmp_path / "backups").mkdir()
    return tmp_path


@pytest.fixture
def memory() -> Iterator[Database]:
    with Database.open() as database:
        yield database


def _settings(connection: sqlite3.Connection) -> tuple[object, ...]:
    return tuple(
        connection.execute(f"PRAGMA {name}").fetchone()[0]
        for name in (
            "journal_mode",
            "synchronous",
            "busy_timeout",
            "foreign_keys",
            "user_version",
        )
    )


def _task(repository: TaskRepository) -> Task:
    task = Task(
        id=uuid4(),
        owner_id="fixture",
        instruction="Synthetic task",
        request_hash="fixture",
        deadline=NEXT_MONTH,
        created_at=NOW,
        updated_at=NOW,
    )
    return repository.write(lambda records: records.create_task(task))


def _rate(ledger: Ledger, provider: str = "openai") -> ProviderRate:
    rate = ProviderRate.model_validate(
        {
            "id": uuid4(),
            "provider": provider,
            "model": "fixture-model",
            "endpoint": "fixture",
            "tariff": {"input_units": 1, "output_units": 1},
            "source": "fixture-tariff",
            "effective_from": NOW - timedelta(days=1),
            "effective_until": NEXT_MONTH + timedelta(days=1),
            "verified_at": NOW,
        }
    )
    ledger.write(lambda records: records.register_rate(rate))
    return rate


def test_db01_migrations_and_rollback(tmp_path: Path) -> None:
    path = tmp_path / "migration.sqlite"
    plan = packaged_migrations()
    with closing(sqlite3.connect(path, autocommit=True)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        next_id = f"{len(plan) + 1:04d}"
        broken = Migration(
            f"{next_id}_fault.sql", b"CREATE TABLE test_marker(id INTEGER); INSERT BAD;"
        )
        with pytest.raises(sqlite3.Error):
            migrate(connection, (*plan, broken))
        assert connection.execute("PRAGMA user_version").fetchone()[0] == len(plan)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE name = 'test_marker'"
            ).fetchone()
            is None
        )
        assert connection.execute("SELECT COUNT(*) FROM _schema_migrations").fetchone()[0] == len(
            plan
        )
        with pytest.raises(MigrationError):
            migrate(connection, (plan[0], Migration(plan[1].name, plan[1].sql + b" ")))
        with pytest.raises(MigrationError):
            migrate(connection, (plan[1], plan[0]))
        with pytest.raises(MigrationError):
            migrate(connection, (plan[0], plan[0]))
        with pytest.raises(MigrationError):
            migrate(connection, plan[:1])
        with pytest.raises(sqlite3.Error):
            migrate(connection, (*plan, Migration(f"{next_id}_denied.sql", b"COMMIT;")))
        connection.execute("PRAGMA user_version=99")
        with pytest.raises(MigrationError):
            migrate(connection)


def test_db02_memory_connection_and_pragmas(memory: Database) -> None:
    assert memory.read(_settings) == ("memory", 2, 5000, 1, len(packaged_migrations()))
    writer = memory.write(lambda connection: (id(connection), get_ident()))
    assert memory.read(lambda connection: (id(connection), get_ident())) == writer
    with pytest.raises(sqlite3.OperationalError):
        memory.read(lambda connection: connection.execute("CREATE TABLE forbidden(n)"))
    with pytest.raises(sqlite3.IntegrityError):
        memory.write(
            lambda connection: connection.execute(
                "INSERT INTO budget_month_holds VALUES ('missing', '2026-12', 1)"
            )
        )


def test_db02_wal_snapshot_busy_checkpoint_and_serial_writer(protected: Path) -> None:
    with Database.open(protected / "fixture.sqlite", trusted_root=protected) as database:
        assert (
            database.read(_settings)
            == database.write(_settings)
            == ("wal", 2, 5000, 1, len(packaged_migrations()))
        )
        assert database.read(lambda connection: connection.in_transaction)
        assert database.write(lambda connection: connection.in_transaction)
        started, release = Event(), Event()

        def hold(connection: sqlite3.Connection) -> None:
            connection.execute("SELECT * FROM system_control").fetchall()
            started.set()
            assert release.wait(timeout=12)

        with ThreadPoolExecutor(max_workers=3) as calls:
            snapshot = calls.submit(database.read, hold)
            try:
                assert started.wait(timeout=5)
                futures = [
                    calls.submit(
                        database.write,
                        lambda connection: (
                            connection.execute("UPDATE system_control SET generation=generation+1"),
                            get_ident(),
                        )[1],
                    )
                    for _ in range(2)
                ]
                assert len({future.result(timeout=5) for future in futures}) == 1
                assert database.checkpoint() is False
            finally:
                release.set()
            snapshot.result(timeout=5)
        assert database.checkpoint() is True


def test_db03_lock_other_process_and_alias(protected: Path) -> None:
    path = protected / "fixture.sqlite"
    script = """
from pathlib import Path
import sys
from ai_assistant.storage.database import Database
path = Path(sys.argv[1])
with Database.open(path, trusted_root=path.parent):
    print("opened")
"""
    environment = {"SystemRoot": os.environ["SystemRoot"]}

    def child() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", script, str(path)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    with Database.open(path, trusted_root=protected):
        contested = child()
        assert contested.returncode != 0
        assert "already owned" in contested.stderr
        with pytest.raises(StorageBoundaryError):
            with Database.open(path.with_name("FIXTURE.SQLITE"), trusted_root=protected):
                pytest.fail("a second owner was admitted")
    reopened = child()
    assert (reopened.returncode, reopened.stdout.strip()) == (0, "opened")
    assert path.with_name(path.name + ".lock").is_file()
    with pytest.raises(StorageBoundaryError):
        with Database.open(path.with_name(path.name + "."), trusted_root=protected):
            pytest.fail("an NTFS trailing-dot alias was admitted")


def test_db03_rejects_multiple_link_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "fixture.sqlite"
    path.touch()
    original = Path.lstat

    def multiple_links(target: Path) -> os.stat_result | SimpleNamespace:
        metadata = original(target)
        if target != path:
            return metadata
        return SimpleNamespace(
            st_nlink=2,
            st_mode=metadata.st_mode,
            st_file_attributes=getattr(metadata, "st_file_attributes", 0),
        )

    monkeypatch.setattr(Path, "lstat", multiple_links)
    with pytest.raises(StorageBoundaryError):
        check_file(path)


def test_rec01_durable_checkpoint_and_atomic_rollback(protected: Path) -> None:
    path = protected / "recovery.sqlite"
    with Database.open(path, trusted_root=protected) as database:
        repository = TaskRepository(database)
        task = _task(repository)
        step = Step(
            id=uuid4(),
            task_id=task.id,
            ordinal=0,
            tool_id="fixture",
            tool_version="1",
            risk="R3",
            status="RUNNING",
        )
        approval = Approval(
            id=uuid4(),
            task_id=task.id,
            step_id=step.id,
            step_version=1,
            owner_id=task.owner_id,
            snapshot={},
            fingerprint="fixture",
            expires_at=NEXT_MONTH,
            status="APPROVED",
        )
        attempt = Attempt(
            id=uuid4(),
            step_id=step.id,
            attempt_no=1,
            approval_id=approval.id,
            fingerprint="fixture",
            created_at=NOW,
            updated_at=NOW,
            phase="LAUNCHED",
        )
        repository.write(
            lambda records: (
                records.create_step(step),
                records.create_approval(approval),
                records.save_approval(
                    approval.model_copy(update={"status": "CONSUMED"}), "APPROVED"
                ),
                records.create_attempt(attempt),
            )
        )
        result = attempt.model_copy(update={"phase": "RESULT", "result_evidence": {"receipt": "x"}})

        def record_result(records: TaskRecords, *, fail: bool = False) -> None:
            records.save_attempt(result, "LAUNCHED")
            records.save_task(task.model_copy(update={"status": "VERIFYING", "version": 2}), 1)
            records.save_step(step.model_copy(update={"status": "VERIFYING", "version": 2}), 1)
            if fail:
                raise RuntimeError("injected failure before commit")
            records.append_audit(
                AuditEntry(
                    actor="fixture",
                    task_id=task.id,
                    step_id=step.id,
                    attempt_id=attempt.id,
                    event_code="result_recorded",
                    occurred_at=NOW,
                )
            )

        with pytest.raises(RuntimeError, match="injected"):
            repository.write(lambda records: record_result(records, fail=True))
        assert repository.read(lambda records: records.attempt(attempt.id)) == attempt
        assert repository.read(lambda records: records.task(task.id)) == task
        repository.write(record_result)
    with Database.open(path, trusted_root=protected) as database:
        repository = TaskRepository(database)
        assert repository.read(lambda records: records.recovery_attempts()) == [result]
        assert repository.read(lambda records: records.task(task.id)).status == "VERIFYING"
        assert repository.read(lambda records: records.step(step.id)).status == "VERIFYING"
        assert repository.read(lambda records: records.approval(approval.id)).status == "CONSUMED"
        assert len(repository.read(lambda records: records.audit(task.id))) == 1


def test_cost01_shared_ceiling_run_caps_and_concurrent_admission(memory: Database) -> None:
    ledger = Ledger(memory)
    task = _task(TaskRepository(memory))
    rates = [_rate(ledger, "openai"), _rate(ledger, "gemini")]
    run = LiveTestRun(
        id=uuid4(),
        profile_id=rates[0].id,
        authorization_ref="fixture-auth",
        scope_ref="fixture-scope",
        deadline=NEXT_MONTH,
        request_cap=1,
        spend_cap=20_000_000,
    )
    ledger.write(lambda records: records.register_run(run))
    requests = [
        ReservationRequest(
            id=uuid4(),
            task_id=task.id,
            profile_id=rate.id,
            at=NOW,
            maximum=20_000_000,
            possible_months=("2026-12",),
            run_id=run.id if index == 0 else None,
        )
        for index, rate in enumerate(rates)
    ]

    def admit(request: ReservationRequest) -> bool:
        try:
            ledger.write(lambda records: records.reserve(request))
        except BudgetDenied:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        admitted = list(pool.map(admit, requests))
    assert sum(admitted) == 1
    assert ledger.read(lambda records: records.balance("2026-12")).available == 7_000_000
    winner = requests[admitted.index(True)]
    ledger.write(
        lambda records: records.record_sending(winner.id, NOW, possible_months=("2026-12",))
    )
    usage = Usage(
        reservation_id=winner.id,
        month="2026-12",
        input_tokens=12,
        output_tokens=4,
        charge=20_000_000,
        provenance_ref="verified",
        settled_at=NOW,
    )
    for _ in range(2):
        assert (
            ledger.write(lambda records: records.settle(usage, provider_request_id="fixture"))
            == usage
        )
    assert ledger.read(lambda records: records.holds(winner.id)) == {}
    final = requests[1].model_copy(update={"id": uuid4(), "maximum": 7_000_000})
    assert admit(final)
    assert not admit(final.model_copy(update={"id": uuid4(), "maximum": 1}))
    balance = ledger.read(lambda records: records.balance("2026-12"))
    assert (balance.settled, balance.held, balance.available) == (20_000_000, 7_000_000, 0)


def test_cost02_rollover_restart_and_uncertain_settlement(protected: Path) -> None:
    path = protected / "ledger.sqlite"
    with Database.open(path, trusted_root=protected) as database:
        ledger = Ledger(database)
        task = _task(TaskRepository(database))
        rate = _rate(ledger)
        base = ReservationRequest(
            id=uuid4(),
            task_id=task.id,
            profile_id=rate.id,
            at=NOW,
            maximum=1_000_000,
            possible_months=("2026-12", "2027-01"),
        )
        other = base.model_copy(update={"id": uuid4()})
        with pytest.raises(BudgetDenied):
            ledger.write(
                lambda records: records.reserve(base.model_copy(update={"profile_id": uuid4()}))
            )
        ledger.write(lambda records: records.reserve(base))
        ledger.write(lambda records: records.reserve(other))
        with pytest.raises(BudgetDenied):
            ledger.write(
                lambda records: records.record_sending(base.id, NOW, possible_months=("2026-12",))
            )
        ledger.write(
            lambda records: records.record_sending(
                base.id, NOW, possible_months=base.possible_months
            )
        )
        with pytest.raises(BudgetDenied):
            ledger.write(
                lambda records: records.record_sending(
                    other.id, NEXT_MONTH, possible_months=("2027-01",)
                )
            )
    with Database.open(path, trusted_root=protected) as database:
        ledger = Ledger(database)
        assert ledger.read(lambda records: records.reservation(base.id)).status == "UNCERTAIN"
        assert ledger.read(lambda records: records.reservation(other.id)).status == "RELEASED"
        for _ in range(2):
            ledger.write(lambda records: records.reconcile_restart(NEXT_MONTH))
        assert ledger.read(lambda records: records.reservation(base.id)).status == "UNCERTAIN"
        assert ledger.read(lambda records: records.reservation(other.id)).status == "RELEASED"
        assert ledger.read(lambda records: records.holds(base.id)) == {
            "2026-12": 1_000_000,
            "2027-01": 1_000_000,
        }
        with pytest.raises(Conflict):
            ledger.write(lambda records: records.release(base.id, NEXT_MONTH))
        usage = Usage(
            reservation_id=base.id,
            month="2027-01",
            input_tokens=5,
            output_tokens=3,
            charge=1_000_001,
            provenance_ref="verified-overrun",
            settled_at=NEXT_MONTH,
        )
        ledger.write(lambda records: records.settle(usage))
        assert ledger.read(lambda records: records.balance("2027-01")).settled == 1_000_001
        assert (
            TaskRepository(database).read(lambda records: records.controls()).billing_review_pending
        )


def test_cost_run_cap_and_proven_pre_send_release(memory: Database) -> None:
    ledger = Ledger(memory)
    task = _task(TaskRepository(memory))
    rate = _rate(ledger)
    run = LiveTestRun(
        id=uuid4(),
        profile_id=rate.id,
        authorization_ref="fixture",
        scope_ref="fixture",
        deadline=NEXT_MONTH,
        request_cap=1,
        spend_cap=2,
    )
    ledger.write(lambda records: records.register_run(run))
    request = ReservationRequest(
        id=uuid4(),
        task_id=task.id,
        profile_id=rate.id,
        at=NOW,
        maximum=2,
        possible_months=("2026-12",),
        run_id=run.id,
    )
    with pytest.raises(BudgetDenied, match="spending cap"):
        ledger.write(lambda records: records.reserve(request.model_copy(update={"maximum": 3})))
    ledger.write(lambda records: records.reserve(request))
    ledger.write(
        lambda records: records.record_sending(
            request.id, NOW, possible_months=request.possible_months
        )
    )
    with pytest.raises(Conflict):
        ledger.write(lambda records: records.release(request.id, NOW))
    ledger.write(lambda records: records.release(request.id, NOW, pre_send_proof_ref="fixture"))
    assert ledger.read(lambda records: records.holds(request.id)) == {}
    with pytest.raises(BudgetDenied, match="request"):
        ledger.write(lambda records: records.reserve(request.model_copy(update={"id": uuid4()})))


def test_chat01_revision_replay_and_provider_turn_association(memory: Database) -> None:
    chats = ConversationRepository(memory)
    chat = Conversation(
        id=uuid4(), owner_id="fixture", title="Example", created_at=NOW, updated_at=NOW
    )
    chats.create(chat)
    intake = TurnIntake(
        conversation_id=chat.id,
        owner_id=chat.owner_id,
        request_key="same",
        expected_revision=1,
        content="Synthetic user text",
        received_at=NOW,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = pool.map(chats.queue_turn, (intake, intake))
    assert first == replay
    with pytest.raises(Conflict):
        chats.queue_turn(intake.model_copy(update={"content": "different"}))
    with pytest.raises(Conflict):
        chats.queue_turn(intake.model_copy(update={"request_key": "stale"}))
    with pytest.raises(Conflict):
        chats.get("other-owner", chat.id)
    assert chats.history("other-owner", chat.id) == []
    ledger = Ledger(memory)
    rate = _rate(ledger)
    request = ReservationRequest(
        id=uuid4(),
        turn_id=first.id,
        profile_id=rate.id,
        at=NOW,
        maximum=1,
        possible_months=("2026-12",),
    )
    held = ledger.write(lambda records: records.reserve(request))
    assert held.turn_id == first.id and held.task_id is None
    message = Message(
        id=uuid4(),
        conversation_id=chat.id,
        turn_id=first.id,
        sequence=2,
        role="assistant",
        content="Synthetic reply",
        created_at=NOW,
    )
    chats.save_turn(
        chat.owner_id,
        first.model_copy(update={"state": "COMPLETED"}),
        expected_state="QUEUED",
        revision=2,
        at=NOW,
        message=message,
    )
    assert chats.history(chat.owner_id, chat.id, after=1, limit=1) == [message]
    chats.archive(chat.owner_id, chat.id, 3, NOW)
    assert chats.queue_turn(intake).id == first.id
    chats.purge(chat.owner_id, chat.id, 4, NOW, approval_ref="fixture-delete")
    assert chats.history(chat.owner_id, chat.id) == []
    assert chats.queue_turn(intake).user_message_id is None
    assert ledger.read(lambda records: records.reservation(held.id)).turn_id == first.id


def test_db03_backup_retention_and_restore_respects_deletion(protected: Path) -> None:
    path = protected / "backup-test.sqlite"
    with Database.open(path, trusted_root=protected) as database:
        chats = ConversationRepository(database)
        chat = Conversation(
            id=uuid4(), owner_id="fixture", title="Synthetic", created_at=NOW, updated_at=NOW
        )
        chats.create(chat)
        turn = chats.queue_turn(
            TurnIntake(
                conversation_id=chat.id,
                owner_id=chat.owner_id,
                request_key="snapshot",
                expected_revision=1,
                content="Synthetic message",
                received_at=NOW,
            )
        )
        chats.save_turn(
            chat.owner_id,
            turn.model_copy(update={"state": "COMPLETED"}),
            expected_state="QUEUED",
            revision=2,
            at=NOW,
        )
        backup = backup_daily(database, NOW, maintenance_ref="fixture-backup")
        chats.purge(chat.owner_id, chat.id, 3, NEXT_MONTH, approval_ref="fixture-delete")
        with pytest.raises(StorageBoundaryError):
            restore_offline(path, protected, backup, NEXT_MONTH, approval_ref="fixture-restore")
    invalid = protected / "backups" / "backup-2026-12-30.sqlite"
    invalid.write_bytes(b"malformed fixture")
    with pytest.raises(sqlite3.DatabaseError):
        restore_offline(path, protected, invalid, NEXT_MONTH, approval_ref="fixture-restore")
    rollback = restore_offline(path, protected, backup, NEXT_MONTH, approval_ref="fixture-restore")
    assert rollback.is_file()
    with Database.open(path, trusted_root=protected) as database:
        assert ConversationRepository(database).history(chat.owner_id, chat.id) == []
        assert ConversationRepository(database).get(chat.owner_id, chat.id).deleted_at is not None
        controls = TaskRepository(database).read(lambda records: records.controls())
        assert (
            controls.restore_pending and controls.billing_review_pending and controls.stop_latched
        )
        for offset in range(1, 8):
            backup_daily(
                database, NOW + timedelta(days=offset), maintenance_ref="fixture-retention"
            )
    assert len(list((protected / "backups").glob("backup-*.sqlite"))) == 8
    assert not backup.exists()
    assert rollback.exists()
    assert invalid.read_bytes() == b"malformed fixture"
