"""P2-03 scoped fixture admission, execution, and independent reads."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from test_http_chat import BACKEND, BASE, NATIVE, TOKEN
from test_p107_runtime import AT, attempts, submit

from ai_assistant.api.app import create_app
from ai_assistant.api.services import Services
from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.desktop.protocol import IPCError
from ai_assistant.desktop.session import Identity
from ai_assistant.desktop.target import (
    BUTTON,
    INDICATOR_ID,
    SET_ON_ID,
    TEXT,
    WINDOW_CLASS,
    Control,
    Snapshot,
    Window,
    inspect_target,
    require_target,
)
from ai_assistant.desktop.uia import ComtypesControls
from ai_assistant.runtime.executor import RunningTool
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Document
from ai_assistant.storage.repositories import TaskRecords
from ai_assistant.tools.desktop_fixture import OBSERVE, SET_ON, SyntheticIndicator
from ai_assistant.tools.registry import PHASE_ONE, Denied


def snapshot() -> Snapshot:
    who = Identity(
        pid=12,
        created=800,
        image=r"C:\Fixture\python.exe",
        user="S-1-5-21-1",
        logon="S-1-5-5-1-2",
        session=4,
        integrity="S-1-16-8192",
        elevated=False,
        ui_access=False,
    )
    return Snapshot(
        window=Window(process=who, hwnd=201, window_class=WINDOW_CLASS, instance="a" * 32),
        controls=(
            Control(
                hwnd=202,
                parent=201,
                pid=12,
                identifier=INDICATOR_ID,
                control_type=TEXT,
                invoke=False,
                enabled=True,
                runtime_id=(0, 202),
            ),
            Control(
                hwnd=203,
                parent=201,
                pid=12,
                identifier=SET_ON_ID,
                control_type=BUTTON,
                invoke=True,
                enabled=True,
                runtime_id=(0, 203),
            ),
        ),
        interactive=True,
    )


def test_control_reader_inspects_contract_without_invoking() -> None:
    class Element:
        CurrentNativeWindowHandle = 203
        CurrentControlType = BUTTON
        CurrentProcessId = 12
        CurrentIsEnabled = True

        def GetCurrentPropertyValue(self, prop_id: int) -> bool:
            return prop_id == 30031

        def GetCurrentPattern(self, pattern_id: int) -> object | None:
            return object() if pattern_id == 10000 else None

        def GetRuntimeId(self) -> tuple[int, ...]:
            return (0, 203)

    class Automation:
        def ElementFromHandle(self, hwnd: int) -> Element:
            assert hwnd in (203, 204)
            return Element()

    reader = ComtypesControls(Automation())
    assert reader.describe(203, 201, SET_ON_ID) == snapshot().controls[1]
    with pytest.raises(IPCError, match="handle changed"):
        reader.describe(204, 201, SET_ON_ID)


@pytest.mark.parametrize(
    "change",
    [
        "pid",
        "created",
        "image",
        "user",
        "logon",
        "session",
        "elevated",
        "hwnd",
        "window_class",
        "instance",
        "locked",
        "disconnected",
        "duplicate",
        "substituted",
        "parent",
        "control_pid",
        "control_type",
        "invoke",
        "disabled",
        "runtime_id",
    ],
)
def test_target_rejects_substitution_and_stale_scope(change: str) -> None:
    original = snapshot()
    window = original.window
    indicator, button = original.controls
    expected = inspect_target(original)

    process_changes = {
        "pid": 13,
        "created": 801,
        "image": r"C:\Other\python.exe",
        "user": "S-1-5-21-2",
        "logon": "S-1-5-5-3-4",
        "session": 5,
        "elevated": True,
    }
    window_changes = {"hwnd": 211, "window_class": "Other", "instance": "b" * 32}
    control_changes: dict[str, dict[str, object]] = {
        "substituted": {"hwnd": 219},
        "parent": {"parent": 19},
        "control_pid": {"pid": 13},
        "control_type": {"control_type": TEXT},
        "invoke": {"invoke": False},
        "disabled": {"enabled": False},
        "runtime_id": {"runtime_id": (0, 7)},
    }
    if change in process_changes:
        value = window.process.model_copy(update={change: process_changes[change]})
        original = original.model_copy(
            update={"window": window.model_copy(update={"process": value})}
        )
    elif change in window_changes:
        original = original.model_copy(
            update={"window": window.model_copy(update={change: window_changes[change]})}
        )
    elif change in ("locked", "disconnected"):
        original = original.model_copy(update={"interactive": False})
    elif change == "duplicate":
        original = original.model_copy(update={"controls": (indicator, button, button)})
    else:
        original = original.model_copy(
            update={
                "controls": (
                    indicator,
                    button.model_copy(update=control_changes[change]),
                )
            }
        )
    with pytest.raises(IPCError):
        require_target(expected, original)


def setup(
    db: Database,
    *,
    clock: Callable[[], datetime] = lambda: AT,
    before_result: Callable[[], Awaitable[None]] | None = None,
    target: Snapshot | None = None,
) -> tuple[Services, SyntheticIndicator]:
    fixture = SyntheticIndicator(target or snapshot(), before_result=before_result)
    settings = Settings(local_api_token=TOKEN, app_env="test", database_url=":memory:")
    return Services(db, settings, clock=clock, indicator_fixture=fixture), fixture


async def pending(services: Services, task: UUID) -> Approval:
    for _ in range(3):
        await services.worker.tick()
    approvals, _ = services.worker.approvals.list("owner", "PENDING", task, 5, 0, AT)
    assert len(approvals) == 1 and approvals[0].snapshot["risk"] == "R3"
    return approvals[0]


def approve(services: Services, record: Approval, fingerprint: str | None = None) -> Approval:
    return services.worker.approvals.decide(
        "owner", record.id, record.step_version, fingerprint or record.fingerprint, "approve", AT
    )


def status(services: Services, task: UUID) -> str:
    return services.worker.tasks.detail("owner", task)[0].status


async def test_scoped_observation_has_no_approval_and_requires_verification() -> None:
    with Database.open() as db:
        services, indicator = setup(db)
        task_id = submit(services.worker, OBSERVE)
        await services.worker.tick()
        await services.worker.tick()
        assert status(services, task_id) == "VERIFYING"
        attempt = db.read(lambda c: TaskRecords(c).open_attempts(task_id)[0])
        assert attempt.approval_id is None and attempt.result_evidence == {"indicator": "off"}
        await services.worker.tick()
        assert status(services, task_id) == "SUCCEEDED"
        assert indicator.read().indicator == "off"


async def test_approved_transition_uses_exact_scope_once_and_verifies_independently() -> None:
    with Database.open() as db:
        services, indicator = setup(db)
        task_id = submit(services.worker, SET_ON)
        approval = await pending(services, task_id)
        assert approval.snapshot["arguments"] == {"target": "Indicator Fixture", "expected": "off"}
        assert isinstance(approval.snapshot["scope"], dict)
        assert approval.snapshot["scope"]["boundary"] == "indicator_fixture"
        assert approve(services, approval).status == "APPROVED"
        await services.worker.tick()
        assert status(services, task_id) == "VERIFYING"
        running = db.read(lambda c: TaskRecords(c).open_attempts(task_id)[0])
        assert running.fingerprint == approval.fingerprint
        assert indicator.read().last_mutation == running.id
        await services.worker.tick()
        assert status(services, task_id) == "SUCCEEDED"
        assert len(attempts(db, task_id)) == 1
        consumed = db.read(lambda c: TaskRecords(c).approval(approval.id))
        assert consumed is not None and consumed.status == "CONSUMED"
        new_task = submit(services.worker, SET_ON)
        await services.worker.tick()
        await services.worker.tick()
        assert status(services, new_task) == "BLOCKED"
        assert not attempts(db, new_task)


@pytest.mark.parametrize("case", ["missing", "expired", "mismatched", "drift", "cancel", "stop"])
async def test_mutation_requires_current_approval_scope_and_live_gate(case: str) -> None:
    now = AT
    with Database.open() as db:
        services, indicator = setup(db, clock=lambda: now)
        task = submit(services.worker, SET_ON)
        approval = await pending(services, task)
        if case == "mismatched":
            with pytest.raises(Denied):
                approve(services, approval, "0" * 64)
        elif case != "missing":
            approve(services, approval)
        if case == "expired":
            now = approval.expires_at
        elif case == "drift":
            indicator.update_snapshot(snapshot().model_copy(update={"interactive": False}))
        elif case == "cancel":
            services.execution.cancel("owner", task)
        elif case == "stop":
            services.execution.stop("owner", activate=True, generation=None)
        await services.worker.tick()
        assert not attempts(db, task)
        if case == "drift":
            indicator.update_snapshot(snapshot())
        assert indicator.read().indicator == "off"


@pytest.mark.parametrize("fault", ["disconnect", "timeout", "verifier_drift", "restart"])
async def test_uncertain_result_or_verifier_never_replays(fault: str) -> None:
    entered = asyncio.Event()

    async def lost_result() -> None:
        entered.set()
        if fault == "timeout":
            await asyncio.Event().wait()
        elif fault == "disconnect":
            indicator.update_snapshot(None)
            raise IPCError("Synthetic transport disconnected.")

    with Database.open() as db:
        services, indicator = setup(db, before_result=lost_result)
        task = submit(services.worker, SET_ON)
        approval = await pending(services, task)
        approve(services, approval)
        await services.worker.tick()
        assert entered.is_set()
        if fault == "verifier_drift":
            assert status(services, task) == "VERIFYING"
            updated = snapshot().window.model_copy(update={"instance": "b" * 32})
            indicator.update_snapshot(snapshot().model_copy(update={"window": updated}))
        elif fault == "restart":
            assert status(services, task) == "VERIFYING"
            target = snapshot()
            replacement_window = target.window.model_copy(update={"instance": "b" * 32})
            services, replacement = setup(
                db,
                target=target.model_copy(
                    update={"window": replacement_window},
                ),
            )
            assert replacement.read().last_mutation is None
            services.reconcile_startup()
        await services.worker.tick()
        assert status(services, task) == "UNKNOWN_OUTCOME"
        await services.worker.tick()
        assert len(attempts(db, task)) == 1


async def test_forged_acknowledgement_fails_independent_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Database.open() as db:
        services, fixture = setup(db)
        task = submit(services.worker, SET_ON)
        approval = await pending(services, task)
        approve(services, approval)
        scope = approval.snapshot["scope"]
        assert isinstance(scope, dict)

        async def false_result() -> Document:
            return {"indicator": "on"}

        def false_start(_id: UUID, _args: Document) -> RunningTool:
            return RunningTool(
                false_result,
                launch_evidence={"target": scope["target_identity"], "before": "off"},
            )

        fixtures = services.worker.executor._fixtures
        monkeypatch.setitem(fixtures, SET_ON, replace(fixtures[SET_ON], start=false_start))
        await services.worker.tick()
        assert status(services, task) == "VERIFYING"
        await services.worker.tick()
        assert fixture.read().indicator == "off"
        assert status(services, task) == "FAILED"
        assert len(attempts(db, task)) == 1


def test_authenticated_http_entry_surfaces_exact_approval_and_verified_task() -> None:
    fixture = SyntheticIndicator(snapshot())
    settings = Settings(local_api_token=TOKEN, app_env="test", database_url=":memory:")
    with (
        Database.open() as db,
        TestClient(
            create_app(settings, db, clock=lambda: AT, indicator_fixture=fixture),
            base_url=BASE,
            backend_options=BACKEND,
        ) as client,
    ):
        submitted = client.post(
            "/api/v1/tasks",
            headers={**NATIVE, "Idempotency-Key": "indicator-fixture"},
            json={"instruction": f"/task {SET_ON}"},
        )
        assert submitted.status_code == 202
        task_id = submitted.json()["task_id"]
        for phase in ("approval", "verification"):
            until = monotonic() + 4
            while monotonic() < until:
                if phase == "approval":
                    response = client.get(f"/api/v1/approvals?task_id={task_id}", headers=NATIVE)
                    assert response.status_code == 200
                    entries = response.json()["items"]
                    if entries:
                        record = entries[0]
                        assert record["reviewed_args"]["expected"] == "off"
                        assert record["reviewed_args"]["scope"]["boundary"] == "indicator_fixture"
                        decision = client.post(
                            f"/api/v1/approvals/{record['approval_id']}/decision",
                            headers=NATIVE,
                            json={
                                "decision": "approve",
                                "expected_version": record["version"],
                                "fingerprint": record["fingerprint"],
                            },
                        )
                        assert decision.status_code == 200
                        break
                else:
                    response = client.get(f"/api/v1/tasks/{task_id}", headers=NATIVE)
                    assert response.status_code == 200
                    if response.json()["status"] == "SUCCEEDED":
                        break
                sleep(0.02)
            else:
                pytest.fail(f"The {phase} did not reach its expected state.")
        assert fixture.read().indicator == "on"


async def test_real_defaults_have_no_fixture_or_mutation_route(tmp_path: Path) -> None:
    for operation in (OBSERVE, SET_ON):
        with pytest.raises(Denied):
            PHASE_ONE.resolve(operation, "1")
    with Database.open() as db:
        settings = Settings(local_api_token=TOKEN)
        assert not settings.allow_desktop_actions
        services = Services(db, settings, clock=lambda: AT)
        task = submit(services.worker, SET_ON)
        await services.worker.tick()
        assert status(services, task) == "BLOCKED"
        with pytest.raises(ConfigurationError):
            create_app(settings, db, indicator_fixture=SyntheticIndicator(snapshot()))
    with Database.open(tmp_path / "fixture.db", trusted_root=tmp_path) as db:
        settings = Settings(local_api_token=TOKEN, app_env="test", database_url=":memory:")
        with pytest.raises(ConfigurationError):
            create_app(settings, db, indicator_fixture=SyntheticIndicator(snapshot()))
