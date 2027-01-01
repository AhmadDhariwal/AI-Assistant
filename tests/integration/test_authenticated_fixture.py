"""End-to-end authenticated permit tests against the real Win32 Indicator Fixture."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic_ns
from uuid import UUID, uuid4

import pytest

from ai_assistant.desktop.cooperative import (
    FixturePermitGate,
    sign_fixture_permit,
)
from ai_assistant.desktop.protocol import IPCError
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Attempt, Step, Task
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.desktop_fixture import (
    SET_ON,
    AuthorizedNativeFixtureBridge,
)
from ai_assistant.tools.policy import digest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests" / "fixtures" / "windows_indicator.py"
AT = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def _seed_consumed_attempt(
    db: Database,
    *,
    scope_dict: dict[str, object],
    task_id: UUID | None = None,
    step_id: UUID | None = None,
    approval_id: UUID | None = None,
    attempt_id: UUID | None = None,
) -> tuple[UUID, UUID]:
    t_id = task_id or uuid4()
    s_id = step_id or uuid4()
    a_id = approval_id or uuid4()
    att_id = attempt_id or uuid4()
    scope = scope_dict
    fp = digest({"tool": SET_ON, "scope": scope})

    def seed(conn: sqlite3.Connection) -> None:
        records = TaskRecords(conn)
        records.create_task(
            Task(
                id=t_id,
                owner_id="owner",
                instruction=f"/task {SET_ON}",
                status="RUNNING",
                deadline=AT + timedelta(minutes=5),
                request_hash=fp,
                created_at=AT,
                updated_at=AT,
            )
        )
        records.create_step(
            Step(
                id=s_id,
                task_id=t_id,
                ordinal=0,
                tool_id=SET_ON,
                tool_version="1",
                arguments={},
                risk="R3",
                status="INTENT_PERSISTED",
            )
        )
        records.create_approval(
            Approval(
                id=a_id,
                task_id=t_id,
                step_id=s_id,
                step_version=1,
                owner_id="owner",
                snapshot={"scope": scope},
                fingerprint=fp,
                expires_at=AT + timedelta(minutes=5),
                status="CONSUMED",
                decided_at=AT,
                consumed_at=AT,
            )
        )
        records.create_attempt(
            Attempt(
                id=att_id,
                step_id=s_id,
                attempt_no=1,
                approval_id=a_id,
                fingerprint=fp,
                phase="INTENT",
                outcome="UNKNOWN",
                created_at=AT,
                updated_at=AT,
            )
        )

    db.write(seed)
    return t_id, att_id


@pytest.mark.asyncio
async def test_authenticated_fixture_executes_readback_and_rejects_replay() -> None:
    if os.name != "nt":
        pytest.skip("Native Win32 Indicator Fixture requires Windows.")
    bridge = await AuthorizedNativeFixtureBridge.launch(
        executable=Path(sys.executable),
        script=SCRIPT,
    )
    try:
        assert bridge.observe_native() == "off"
        with Database.open() as db:
            task_id, attempt_id = _seed_consumed_attempt(
                db, scope_dict=bridge.scope.model_dump(mode="json")
            )
            observed, disposition, verification = await bridge.run_approved_fixture(
                db,
                task_id,
                attempt_id,
                AT + timedelta(minutes=5),
                lambda: AT,
            )
            assert observed == "on"
            assert disposition == "awaiting_verification"
            assert verification.verdict == "verified"
            assert bridge.observe_native() == "on"

            # Single-use replay over the same channel must fail closed inside fixture gate.
            issued = db.read(lambda c: TaskRecords(c).attempt(attempt_id))
            assert issued is not None and issued.launch_evidence
            permit_id = str(issued.launch_evidence["permit_id"])
            assert await bridge.channel.invoke(permit_id) is False

            # Consumed DB attempt cannot be re-executed.
            with pytest.raises(IPCError):
                await bridge.run_approved_fixture(
                    db,
                    task_id,
                    attempt_id,
                    AT + timedelta(minutes=5),
                    lambda: AT,
                )
    finally:
        assert await bridge.close() is True
        assert bridge.job.running() is False


@pytest.mark.asyncio
async def test_authenticated_fixture_stop_before_claim_vs_post_claim_unknown_no_replay() -> None:
    if os.name != "nt":
        pytest.skip("Native Win32 Indicator Fixture requires Windows.")
    bridge = await AuthorizedNativeFixtureBridge.launch(
        executable=Path(sys.executable),
        script=SCRIPT,
    )
    try:
        with Database.open() as db:

            def set_stop(conn: sqlite3.Connection, latched: bool) -> None:
                records = TaskRecords(conn)
                ctrl = records.controls()
                records.save_controls(
                    ctrl.model_copy(
                        update={
                            "stop_latched": latched,
                            "generation": ctrl.generation + 1,
                            "updated_at": AT,
                        }
                    ),
                    ctrl.generation,
                )

            # 1. Stop active before claim -> rejected immediately without issuing permit.
            t1, att1 = _seed_consumed_attempt(db, scope_dict=bridge.scope.model_dump(mode="json"))
            db.write(lambda c: set_stop(c, True))
            with pytest.raises((IPCError, StopActive)):
                await bridge.run_approved_fixture(
                    db, t1, att1, AT + timedelta(minutes=5), lambda: AT
                )
            assert bridge.observe_native() == "off"

            # Clear stop for next independent scenario.
            db.write(lambda c: set_stop(c, False))

            # 2. Stop after claim & permit delivery, right before invoke ->
            #    channel revokes permit, returns unknown_outcome, and forbids automatic replay.
            t2, att2 = _seed_consumed_attempt(db, scope_dict=bridge.scope.model_dump(mode="json"))
            observed, disposition, verification = await bridge.run_approved_fixture(
                db,
                t2,
                att2,
                AT + timedelta(minutes=5),
                lambda: AT,
                on_before_invoke=lambda: db.write(lambda c: set_stop(c, True)),
            )
            assert observed is None
            assert disposition == "unknown_outcome"
            assert verification.verdict == "inconclusive"
            assert bridge.observe_native() == "off"

            # Even if stop is cleared later, the attempt phase is LAUNCHED and permit was revoked.
            db.write(lambda c: set_stop(c, False))
            with pytest.raises(IPCError):
                await bridge.run_approved_fixture(
                    db, t2, att2, AT + timedelta(minutes=5), lambda: AT
                )
    finally:
        assert await bridge.close() is True
        assert bridge.job.running() is False


@pytest.mark.asyncio
async def test_authenticated_fixture_rejects_expired_tampered_wrong_scope_and_disconnect() -> None:
    if os.name != "nt":
        pytest.skip("Native Win32 Indicator Fixture requires Windows.")
    bridge = await AuthorizedNativeFixtureBridge.launch(
        executable=Path(sys.executable),
        script=SCRIPT,
    )
    try:
        # 1. Expired permit is rejected on delivery.
        expired = bridge.sign_permit(
            task_id=uuid4(),
            attempt_id=uuid4(),
            stop_generation=1,
            ttl_seconds=0.0,
        )
        # Ensure expired timestamp
        expired_past = sign_fixture_permit(
            task_id=expired.task_id,
            attempt_id=expired.attempt_id,
            fixture_pid=bridge.pid,
            fixture_created=bridge.created,
            fixture_hwnd=bridge.hwnd,
            fixture_instance=bridge.instance,
            stop_generation=1,
            issued_at_ns=10,
            expires_at_ns=20,
            secret=os.urandom(32),
        )
        assert await bridge.channel.deliver(expired_past) is False
        assert await bridge.channel.invoke(expired_past.permit_id) is False

        # 2. Tampered MAC & wrong target identity are rejected cleanly over live pipe.
        valid = bridge.sign_permit(
            task_id=uuid4(),
            attempt_id=uuid4(),
            stop_generation=1,
            ttl_seconds=30.0,
        )
        tampered = valid.model_copy(
            update={"mac": ("f" if valid.mac[0] != "f" else "0") + valid.mac[1:]}
        )
        wrong_pid = valid.model_copy(update={"fixture_pid": valid.fixture_pid + 1})
        wrong_inst = valid.model_copy(
            update={"fixture_instance": ("0" if valid.fixture_instance[0] != "0" else "1") * 32}
        )
        assert await bridge.channel.deliver(tampered) is False
        assert await bridge.channel.deliver(wrong_pid) is False
        assert await bridge.channel.deliver(wrong_inst) is False
        assert bridge.observe_native() == "off"

        # 3. Arm valid permit, then abruptly sever supervisor pipe -> fixture revokes & exits.
        assert await bridge.channel.deliver(valid) is True
        bridge.channel.close()
        exit_code = await asyncio.wait_for(bridge.job.wait(), 5.0)
        assert exit_code == 0
    finally:
        await bridge.job.cleanup()
        assert bridge.job.running() is False


def test_fixture_permit_gate_concurrency_barrier_allows_at_most_one_mutation() -> None:
    secret = os.urandom(32)
    now = monotonic_ns()
    gate = FixturePermitGate(
        secret=secret,
        pid=1234,
        created=5678,
        hwnd=9999,
        instance="a" * 32,
        clock=lambda: now,
    )
    permit = sign_fixture_permit(
        task_id=str(uuid4()),
        attempt_id=str(uuid4()),
        fixture_pid=1234,
        fixture_created=5678,
        fixture_hwnd=9999,
        fixture_instance="a" * 32,
        stop_generation=3,
        issued_at_ns=now - 10,
        expires_at_ns=now + 10_000_000_000,
        secret=secret,
    )
    assert gate.arm(permit, now_ns=now) is True

    count = 0

    def mutate() -> bool:
        nonlocal count
        count += 1
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: gate.consume_and_mutate(
                    permit.permit_id, "fixture.set_indicator_on", mutate, now_ns=now
                ),
                range(16),
            )
        )
    assert sum(1 for item in results if item) == 1
    assert count == 1


@pytest.mark.asyncio
async def test_authenticated_fixture_emergency_stop_revokes_permit_and_blocks_third_party_uia() -> (
    None
):
    if os.name != "nt":
        pytest.skip("Native Win32 Indicator Fixture requires Windows.")
    from ai_assistant.desktop.protocol import FixtureContractVerifiedPayload
    from ai_assistant.domain.conversations import ConversationManager
    from ai_assistant.runtime.control import ExecutionControl
    from ai_assistant.tools.desktop_fixture import IpcIndicatorBridge

    assert not hasattr(IpcIndicatorBridge, "invoke_native")
    assert (
        FixtureContractVerifiedPayload(
            attempt_id=str(uuid4()), target_digest="a" * 64, indicator="off"
        ).native_mutation_enabled
        is False
    )
    bridge = await AuthorizedNativeFixtureBridge.launch(
        executable=Path(sys.executable),
        script=SCRIPT,
    )
    try:
        with Database.open() as db:
            now = AT
            task_id, attempt_id = _seed_consumed_attempt(
                db, scope_dict=bridge.scope.model_dump(mode="json")
            )
            exec_control = ExecutionControl(db, ConversationManager(db), lambda: now)

            def trigger_estop() -> None:
                exec_control.stop("owner", activate=True, generation=None)

            observed, disposition, verification = await bridge.run_approved_fixture(
                db,
                task_id,
                attempt_id,
                AT + timedelta(minutes=2),
                lambda: now,
                on_before_invoke=trigger_estop,
            )
            assert observed is None
            assert disposition == "unknown_outcome"
            assert verification.verdict == "inconclusive"
            assert bridge.observe_native() == "off"
            assert db.read(lambda c: TaskRecords(c).controls().stop_latched) is True

            # Resetting stop while an uncertain local effect remains un-reconciled is blocked,
            # and the already-launched attempt cannot be replayed.
            from ai_assistant.domain.lifecycle import IllegalTransition

            with pytest.raises(IllegalTransition, match="reconciled"):
                exec_control.stop("owner", activate=False, generation=1)
            with pytest.raises(IPCError, match="approval is unavailable"):
                await bridge.run_approved_fixture(
                    db,
                    task_id,
                    attempt_id,
                    AT + timedelta(minutes=2),
                    lambda: now,
                )
    finally:
        await bridge.close()
