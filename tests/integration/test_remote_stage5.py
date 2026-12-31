"""Offline Stage 5. No app startup, sockets, browser, real credentials or external work."""

import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_coding_approval_reads_c1 import App, Clock, _evidence
from test_coding_workflow_p304c import _make_demo_workspace, _mock_attestation

from ai_assistant.api import schemas as api
from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import Coordinator, Handoff, PlanningConfirm
from ai_assistant.api.errors import PublicError
from ai_assistant.api.events import ProgressLog, ProgressStreams
from ai_assistant.api.services import ApprovalControls, Services
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.coding.workflow import _patch_digest, list_authorized_workspaces
from ai_assistant.config import Settings
from ai_assistant.llm.privacy import contains_sensitive_data
from ai_assistant.llm.profiles import QUALIFIED_LIVE_CHAT_KEYS
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.identity import Device
from ai_assistant.remote.permissions import BY_NAME, TABLE, Refused, check, find, needs_confirmation
from ai_assistant.remote.reading import reading_handlers
from ai_assistant.remote.tasking import _safe, tasking_handlers
from ai_assistant.storage.database import Database
from ai_assistant.storage.repositories import TaskRepository
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import ReadArgs, TextResult, Tool, ToolRegistry

PHONE = Principal("remote", 7)
DEVICE = Device(7, 8)
ID = str(UUID(int=1))
DIGEST = "b" * 64
PROFILE = QUALIFIED_LIVE_CHAT_KEYS[0]
LEAK = r"C:\private\secret.txt token=never"
KEY = "private-repeat-key"
SEARCH = dict(query="docs", allowed_origins=["https://docs.python.org"], expected_revision=1)
SYNTH = dict(evidence_id=ID, citation_ids=["c1"], question="Why?", expected_revision=1)
PLAN = dict(revision=1, conversation_revision=1, profile_key=PROFILE)
CODE = dict(
    agent_id="codex", workspace_id="12345678", goal="Review", target_paths=["pricing_calc.py"]
)
CASES = {
    "approvals.list": None,
    "approvals.decide": dict(task_id=ID, decision="reject", expected_version=1),
    "coding.agents": None,
    "coding.prepare": CODE,
    "coding.proposals": None,
    "coding.create": CODE,
    "coding.approve": dict(approval_id=ID, decision="reject", expected_version=1),
    "coding.events": None,
    "coding.cancel": {},
    "research.verify_account": {},
    "research.authorize": dict(**SEARCH, confirmed=True),
    "research.run": dict(**SEARCH, approval_ref=ID, binding_digest=DIGEST),
    "research.select": dict(question="Why?", evidence_id=ID, profile_key="mock"),
    "research.consent": dict(
        **SYNTH, profile_key=PROFILE, confirmed=True, max_reservation_micro_usd=100
    ),
    "research.synthesize": dict(
        **SYNTH, provider_profile=PROFILE, consent_id=ID, synthesis_digest=DIGEST
    ),
    "chats.retrieve": dict(query="x", expected_revision=1),
    "tasks.create": {"instruction": "Check health"},
    "tasks.resume": dict(action="retry", expected_version=1),
    "tasks.cancel": {},
    "workflows.create": dict(request_id=ID, conversation_id=ID, objective="health"),
    "workflows.edit": dict(revision=1, steps=[{"action": "health"}]),
    "workflows.cancel": {},
    "workflows.advance": {"revision": 1},
    "workflows.refresh": {},
    "workflows.plan_review": PLAN,
    "workflows.plan": dict(**PLAN, confirmed=True, review_digest=DIGEST),
    "workflows.recommendations": None,
    "workflows.handoff": None,
}
FIXES = frozenset(("C1", "C2", "C3", "C4"))


def request(name, **params):
    op = BY_NAME[name]
    return Admitted(
        op,
        DEVICE,
        {k: ID for k in op.params if "{" + k + "}" in op.path} | params,
        CASES.get(name),
        KEY,
    )


async def invoke(handlers, name, body=None, **params):
    call = request(name, **params)
    result = await handlers[name](PHONE, call if body is None else replace(call, body=body))
    assert isinstance(result, bytes)
    for canary in (b"private", b"never", b"hidden", KEY.encode(), b"phone:7:8"):
        assert canary not in result
    return json.loads(result)


def test_stage_4_denies_every_stage_5_operation():
    assert len(TABLE) == 66
    assert {op.name for op in TABLE if op.stage == 5} == set(CASES)
    assert len(CASES) == 28
    for name in CASES:
        with pytest.raises(Refused, match="NOT_ENABLED"):
            find(name, stage=4)


@pytest.mark.parametrize(
    "name", ["coding.apply", "coding.rollback", "chats.delete", "chats.delete_review"]
)
def test_laptop_only(name):
    with pytest.raises(Refused, match="LAPTOP_ONLY"):
        find(name, stage=5, fixes=FIXES)


@pytest.mark.parametrize("name,action", [("tasks.resume", "reconcile"), ("system.stop", "reset")])
def test_special_rules(name, action):
    op = find(name, stage=5, fixes=FIXES)
    with pytest.raises(Refused, match="LAPTOP_ONLY"):
        check(op, request(name).params, {"action": action}, None)


def view(**fields):
    return SimpleNamespace(**fields, model_dump=lambda **_: {**fields, "hidden": LEAK})


@pytest.fixture
def doubles():
    services = Mock(spec=Services)
    coordinator = Mock(spec=Coordinator)
    item = view(
        task_id=ID,
        status="PLANNING",
        steps=[{"action": "health", "depends_on": [], "limits": {"hidden": LEAK}, "hidden": LEAK}],
        planning={"state": "available", "detail": LEAK},
        version=1,
    )
    code = api.CodingTaskDetail.model_construct(
        task_id=ID,
        status="cancelled",
        goal="done",
        execution_approval=api.CodingApprovalView(
            approval_id=ID,
            status="PENDING",
            fingerprint=DIGEST,
            stage="isolated_execution",
            expires_at="2030-01-01T00:00:00Z",
        ),
    )
    approval = api.ApprovalView(
        approval_id=UUID(ID),
        task_id=UUID(ID),
        step_id=UUID(ID),
        version=1,
        tool_id="inspect",
        tool_version="1",
        risk="R3",
        fingerprint=DIGEST,
        status="PENDING",
        expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        reviewed_args={"hidden": LEAK},
    )
    services.approvals.return_value = view(items=[approval], total=1, limit=50, offset=0)
    services.controls = Mock()
    services.controls.decision.return_value = approval.model_copy(update={"status": "REJECTED"})
    services.submit_task.return_value = (item, False)
    services.resume.return_value = services.cancel.return_value = item
    services.get_coding_task.return_value = services.create_coding_task.return_value = code
    services.cancel_coding_task.return_value = code
    services.list_coding_agents.return_value = view(agents=[view(agent_id="codex")], workspaces=[])
    services.prepare_coding_task.return_value = view(
        status="ready",
        normalized_target_paths=["a.py"],
        context_files=[],
        policy_summary={"hidden": LEAK},
    )
    services.coding_proposals.return_value = view(
        proposals=[{"task_id": ID, "hidden": LEAK}],
        verification_results=[{"task_id": ID, "hidden": LEAK}],
    )
    services.decide_coding_execution.return_value = (code, 200)
    services.verify_tavily_account.return_value = view(verified=True)
    services.authorize_public_research.return_value = view(
        approval_ref=ID, allowed_domains=[], allowed_origins=SEARCH["allowed_origins"]
    )
    services.select_research_citations.return_value = view(citation_ids=["c1"])
    services.request_research_synthesis_consent.return_value = view(
        consent_id=ID, citation_ids=["c1"], max_reservation_micro_usd=100
    )
    result = view(turn_id=ID, citations=[view(citation_id="c1", source_id=LEAK)])
    services.execute_public_research.return_value = result
    services.execute_research_synthesis.return_value = result
    services.run_workspace_retrieval.return_value = result
    for name in ("advance", "cancel", "preview", "edit", "run_planning", "refresh_evidence"):
        getattr(coordinator, name).return_value = item
    coordinator.current.return_value = view(
        objective="done", status="preview", revision=1, steps=[], planning=None
    )
    coordinator.handoff.return_value = Handoff(workflow_id=UUID(ID), revision=1, action="health")
    coordinator.recommendations.return_value = [view(kind="search")]
    coordinator.review_planning.return_value = view(
        context_digest=DIGEST, messages=[{"role": "user", "text": "hello", "hidden": LEAK}]
    )
    log, streams = ProgressLog(4), ProgressStreams()
    log.add(
        "coding_progress",
        json.dumps({"stage": "patch_applied", "message": "Backup private", "hidden": LEAK}),
        ended=False,
    )
    services.subscribe_coding_events.side_effect = lambda owner, task, **kw: streams.subscribe(
        log, kw["active"], kw["after"]
    )
    state = SimpleNamespace(live=True, services=services, coordinator=coordinator, streams=streams)
    state.handlers = tasking_handlers(services, coordinator, active=lambda call: state.live)
    return state


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("scenario", ["valid", "malformed", "foreign", "ended"])
async def test_matrix(doubles, name, scenario):
    d = doubles
    assert d.handlers.keys() == CASES.keys()
    call = request(name)
    if scenario != "valid":
        d.live = scenario != "ended"
        who = replace(PHONE, owner_id="intruder") if scenario == "foreign" else PHONE
        if scenario == "malformed":
            call = (
                replace(call, params={"hidden": LEAK})
                if call.body is None
                else replace(call, body={**call.body, "hidden": LEAK})
            )
        with pytest.raises(Refused) as failure:
            await d.handlers[name](who, call)
        assert failure.value.status == (422 if scenario == "malformed" else 401)
        assert not d.services.mock_calls and not d.coordinator.mock_calls
        return
    if name == "coding.events":
        stream = await d.handlers[name](PHONE, call)
        assert (
            await anext(stream)
            == b'id: 1\nevent: coding_progress\ndata: {"stage":"patch_applied"}\n\n'
        )
        d.live = False
        assert await anext(stream, None) is None
        assert not d.streams.active()
        return
    data = await invoke(d.handlers, name)
    # Before the start of a workflow, the plan is checked in the same way as its reply.
    assert d.services.guard_workflow_input.call_count == 1 + (name == "workflows.advance")
    calls = [c for c in d.services.mock_calls if c[0] != "guard_workflow_input"]
    assert data and (calls or d.coordinator.mock_calls)
    if name in (
        "research.authorize",
        "research.run",
        "research.consent",
        "research.synthesize",
        "workflows.plan",
    ):
        assert (calls or d.coordinator.mock_calls)[-1].kwargs["session"] == "phone:7:8"
    if name in ("workflows.plan", "workflows.refresh", "workflows.advance"):
        live = d.coordinator.mock_calls[-1].kwargs["active"]
        assert live()
        d.live = False
        assert not live()
    if name in ("chats.retrieve", "coding.create", "research.verify_account"):
        assert calls[-1].kwargs["key"] == KEY
    if name == "tasks.create":
        assert d.services.submit_task.call_args.args[-1] == KEY


@pytest.fixture
def core(tmp_path, monkeypatch):
    clock = Clock()
    root = _make_demo_workspace(tmp_path)
    with Database.open() as db:
        repo = TaskRepository(db)
        registry = ToolRegistry(
            (Tool("review_fixture", ReadArgs, TextResult, "R3", "workspace", 256, 1, enabled=True),)
        )
        manager = ApprovalManager(repo, Policy(registry), evidence=_evidence)
        settings = Settings.model_construct(
            local_api_token=SecretStr("synthetic-test-only-" * 3),
            app_env="test",
            default_model_provider="mock",
            database_url="sqlite:///:memory:",
        )
        services = Services(
            db,
            settings,
            ApprovalControls(repo, clock, manager=manager),
            clock,
            workspace_root=root,
            codex_upstream_transport=httpx.MockTransport(
                lambda _: pytest.fail("Unexpected external work")
            ),
            codex_attestation_fn=_mock_attestation(),
        )
        coding = services._coding
        # Two ordinary test data files satisfy discovery. Nothing can launch a process.
        source = root / "demo-pricing" / "pricing_calc.py"
        monkeypatch.setattr(coding, "_codex_paths", lambda: (source, source))
        runner = AsyncMock()
        monkeypatch.setattr(coding, "_run_isolated_execution", runner)
        fixture = App(None, repo, manager, coding, clock, source, [])
        co = Coordinator(WorkflowStore(db, clock), services, Mock())
        handlers = tasking_handlers(services, co, active=lambda _: True, registry=registry)
        yield SimpleNamespace(
            handlers=handlers,
            app=fixture,
            services=services,
            co=co,
            runner=runner,
            workspace=list_authorized_workspaces(root)[0].workspace_id,
        )


async def vote(core):
    pending = core.app.ordinary()
    page = await invoke(core.handlers, "approvals.list", task_id=str(pending.task_id))
    item = page["items"][0]
    assert item["review_digest"] == sha256(item["review"].encode()).hexdigest()
    assert json.loads(item["review"])["reviewed_args"]["path"] == "public.txt"
    return pending, dict(
        task_id=item["task_id"],
        expected_version=item["version"],
        fingerprint=item["fingerprint"],
        review_digest=item["review_digest"],
        decision="approve",
    )


@pytest.mark.parametrize(
    "case", ["used", "expired", "changed", "version", "missing", "rejected", "wrong_hash"]
)
async def test_decisions(core, case, monkeypatch):
    pending, body = await vote(core)

    async def decide():
        return await invoke(core.handlers, "approvals.decide", body, approval_id=str(pending.id))

    if case == "expired":
        core.app.clock.offset += timedelta(hours=1)
    if case == "changed":
        original = core.services.approvals

        def change(*args):
            page = original(*args)
            page.items[0].reviewed_args["path"] = "different.txt"
            return page

        monkeypatch.setattr(core.services, "approvals", change)
    if case == "version":
        body["expected_version"] += 1
    if case == "wrong_hash":
        body["fingerprint"] = "0" * 64
    if case == "missing":
        body.pop("review_digest")
    if case == "rejected":
        body.pop("fingerprint")
        body.pop("review_digest")
        body["decision"] = "reject"
        assert not needs_confirmation(BY_NAME["approvals.decide"], body)
        assert (await decide())["status"] == "REJECTED"
        body["decision"] = "approve"
    if case == "used":
        assert (await decide())["status"] == "APPROVED"
    with pytest.raises(Refused) as denied:
        await decide()
    assert denied.value.status in (409, 410)
    if case in ("changed", "version", "wrong_hash", "missing"):
        assert (
            core.app.repository.read(lambda rows, ref=pending.id: rows.approval(ref)).status
            == "PENDING"
        )


async def test_fifty_first_writer_races(core, monkeypatch):
    controls = core.services.controls
    original = controls.decision

    def simultaneous(*args, **sign_in):
        barrier.wait(timeout=5)
        return original(*args, **sign_in)

    monkeypatch.setattr(controls, "decision", simultaneous)
    for _ in range(50):
        pending, body = await vote(core)
        barrier = Barrier(2)
        phone = invoke(core.handlers, "approvals.decide", body, approval_id=str(pending.id))
        laptop = asyncio.to_thread(
            controls.decision,
            "owner",
            pending.id,
            api.ApprovalDecision(
                decision="reject",
                fingerprint=pending.fingerprint,
                expected_version=pending.step_version,
            ),
        )
        a, b = await asyncio.gather(phone, laptop, return_exceptions=True)
        stored = core.app.repository.read(lambda rows, ref=pending.id: rows.approval(ref))
        if isinstance(a, dict):
            assert a["status"] == stored.status == "APPROVED"
            assert isinstance(b, PublicError) and b.status == 409
        else:
            assert isinstance(a, Refused) and a.status == 409
            assert b.status == stored.status == "REJECTED"


async def test_repeat_and_stop_during_claimed_phone_task(core):
    first = await invoke(core.handlers, "tasks.create")
    assert first == await invoke(core.handlers, "tasks.create")
    claim = core.services._tasks.claim_next(core.app.clock())
    assert str(claim.task_id) == first["task_id"]
    assert core.services.task("owner", claim.task_id).status == "PLANNING"
    stop = reading_handlers(core.services, core.co)
    response = await invoke(stop, "system.stop", {"action": "activate"})
    assert response["stop_active"]
    assert core.services.task("owner", claim.task_id).status == "CANCEL_REQUESTED"
    await core.services.worker.tick()
    assert core.services.task("owner", claim.task_id).status == "CANCELLED"
    assert core.services.tasks("owner", None, 10, 0).total == 1


async def propose(core):
    body = CODE | {"workspace_id": core.workspace}
    task = await invoke(core.handlers, "coding.create", body)
    assert task == await invoke(core.handlers, "coding.create", body)
    assert len(core.services.list_coding_tasks("owner")) == 1
    approval = task["approval"]
    facts = json.loads(approval["review"])
    assert facts["files"] == body["target_paths"]
    assert facts["action"] == body["goal"]
    assert facts["destination"] and facts["context_files"] and facts["spend_cap_micro_usd"]
    return task["task_id"], dict(
        decision="approve",
        approval_id=approval["approval_id"],
        expected_version=approval["version"],
        fingerprint=approval["fingerprint"],
        review_digest=approval["review_digest"],
    )


@pytest.mark.parametrize(
    "case", ["ok", "content", "missing", "reject", "version", "expired", "mismatch"]
)
async def test_coding_review(core, case):
    task, body = await propose(core)
    state = core.app.coding._state[UUID(task)]

    async def decide():
        return await invoke(core.handlers, "coding.approve", body, task_id=task)

    if case == "content":
        core.app.source.write_text("# changed", encoding="utf-8")
    if case == "missing":
        del state.exec_snapshot["model"]
    if case == "mismatch":
        body["review_digest"] = "1" * 64
    if case == "version":
        body["expected_version"] = 2
    if case == "expired":
        core.app.clock.offset += timedelta(hours=1)
    if case == "reject":
        body = {"decision": "reject", "approval_id": body["approval_id"], "expected_version": 1}
        assert (await decide())["status"] == "rejected"
    if case == "ok":
        assert (await decide())["status"] == "running"
        await state.runner_task
        core.runner.assert_awaited_once()
    with pytest.raises(Refused) as failure:
        await decide()
    assert failure.value.status in (409, 410)
    if case != "ok":
        core.runner.assert_not_called()


async def test_entire_diff_and_no_application_authority(core):
    task, body = await propose(core)
    state = core.app.coding._state[UUID(task)]
    diff = "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+" + "<script>test()</script>" * 4000
    state.staged_changes = (
        api.CodingFileChangeView(
            path="a.py", kind="modify", unified_diff=diff, added_lines=1, removed_lines=1
        ),
    )
    state.patch_digest = _patch_digest(state.staged_changes)
    result = await invoke(core.handlers, "coding.proposals")
    assert result["items"][0]["changes"][0]["unified_diff"] == diff
    assert "approval" not in result["items"][0]
    state.staged_changes[0].unified_diff = diff.replace("-old", "-/home/owner/private.txt")
    state.patch_digest = _patch_digest(state.staged_changes)
    result = await invoke(core.handlers, "coding.proposals")
    assert "changes" not in result["items"][0]
    assert result["items"][0]["approval"]["laptop_only"]
    state.staged_changes[0].unified_diff = diff[:300]
    result = await invoke(core.handlers, "coding.proposals")
    assert "changes" not in result["items"][0]
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        await invoke(core.handlers, "coding.approve", body, task_id=task)


async def test_invalid_stream_stage_releases_place(doubles):
    log = ProgressLog(2)
    log.add("coding_progress", json.dumps({"stage": LEAK}), ended=False)
    doubles.services.subscribe_coding_events.side_effect = lambda owner, task, **kw: (
        doubles.streams.subscribe(log, kw["active"], kw["after"])
    )
    stream = await doubles.handlers["coding.events"](PHONE, request("coding.events"))
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        await anext(stream)
    assert not doubles.streams.active()


@pytest.mark.parametrize("device", [None, Device(7, 0), Device(6, 8)])
async def test_wrong_device_never_reaches_service(doubles, device):
    with pytest.raises(Refused, match="UNAUTHORIZED"):
        await doubles.handlers["tasks.create"](
            PHONE, replace(request("tasks.create"), device=device)
        )
    doubles.services.submit_task.assert_not_called()


async def test_stream_close_cancel_and_end(doubles):
    d = doubles

    async def open_stream():
        return await d.handlers["coding.events"](PHONE, request("coding.events"))

    first = await open_stream()
    await first.aclose()
    assert not d.streams.active()
    second = await open_stream()
    await anext(second)
    pending = asyncio.create_task(anext(second))
    await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert not d.streams.active()
    third = await open_stream()
    await anext(third)
    d.live = False
    assert await asyncio.wait_for(anext(third, None), 0.5) is None
    assert not d.streams.active()


async def test_coordinator_uses_only_the_right_channel(core):
    co = core.co
    plan = SimpleNamespace(deadline=core.app.clock() + timedelta(hours=1))
    laptop = Principal("browser", 3)
    co.auth.active.return_value = False
    with pytest.raises(PublicError):
        co.check(laptop, plan, active=lambda: True)
    co.auth.active.return_value = True
    co.check(laptop, plan, active=lambda: False)
    co.check(PHONE, plan, active=lambda: True)
    for callback in (None, lambda: False):
        with pytest.raises(PublicError) as error:
            co.check(PHONE, plan, active=callback)
        assert error.value.status == 401
        with pytest.raises(PublicError):
            co.claim(PHONE, uuid4(), "research", active=callback)
        with pytest.raises(PublicError):
            await co.advance(PHONE, uuid4(), active=callback)
        with pytest.raises(PublicError):
            await co.refresh_evidence(PHONE, uuid4(), active=callback)
        with pytest.raises(PublicError):
            await co.run_planning(
                PHONE,
                uuid4(),
                PlanningConfirm(**CASES["workflows.plan"]),
                session="phone:7:8",
                active=callback,
            )


@pytest.mark.parametrize("name", ["coding.create", "research.run", "research.synthesize"])
async def test_workflow_cannot_fall_through(doubles, name):
    with pytest.raises(Refused, match="NOT_AVAILABLE"):
        await invoke(doubles.handlers, name, workflow_id=ID)
    assert not doubles.services.mock_calls


async def test_remote_workflow_advances_without_laptop_sign_in(core):
    core.co.auth.active.return_value = False
    chat = core.services.create_chat("owner", "workflow")
    created = await invoke(
        core.handlers,
        "workflows.create",
        {
            "request_id": ID,
            "conversation_id": str(chat.id),
            "objective": "Check system health",
            "mode": "action",
        },
    )
    plan = await invoke(
        core.handlers,
        "workflows.advance",
        {"revision": created["revision"]},
        identifier=created["id"],
    )
    assert plan["steps"][0]["action"] == "health"
    assert plan["steps"][0]["status"] == "completed"
    core.co.auth.active.assert_not_called()


@pytest.mark.parametrize("name", ["coding.create", "research.run", "research.synthesize"])
async def test_linked_work_delegates_with_own_check(doubles, name):
    services = doubles.services
    actions = SimpleNamespace(
        propose=services.create_coding_task,
        research=services.execute_public_research,
        synthesize=services.execute_research_synthesis,
    )
    handlers = tasking_handlers(
        services, doubles.coordinator, active=lambda call: doubles.live, workflows=actions
    )
    await invoke(handlers, name, workflow_id=ID)
    sent = services.mock_calls[-2]
    assert sent.args[:2] == (PHONE, UUID(ID))
    assert sent.kwargs["active"]()
    if name == "coding.create":
        assert sent.kwargs["key"] == KEY
    else:
        assert sent.kwargs["session"] == "phone:7:8"
    doubles.live = False
    assert not sent.kwargs["active"]()


@pytest.mark.parametrize(
    "canary",
    [
        "//server/share/name",
        r"\Users\owner\file",
        "path:/home/owner/id",
        "secret=value",
        r"D:\local\path",
        "Bearer test-only",
        "sk-1234567890abcdef",
        "file:///private",
    ],
)
async def test_no_private_data_in_allowed_fields(doubles, canary):
    doubles.coordinator.preview.return_value = view(objective=canary, steps=[], planning=None)
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        await invoke(doubles.handlers, "workflows.create")


@pytest.mark.parametrize(
    "text",
    [
        "Read </etc/passwd",
        "Read <//server/share",
        "sort </home/owner/list>",
        "Open https:///etc/passwd",
        "Open https:/etc/passwd",
        r"Read C:Users\owner\notes.txt",
        r"Read Users\owner\notes.txt",
        "a\rb",
        "a\x00b",
        "a\u00adb",
        "a\u034fb",
        "a\u115fb",
        "a\u180bb",
        "a\u2800b",
        "a\u3164b",
        "a\ufe0fb",
        "\ufe0fb",
        "a\ufff9b",
        "a\ue000b",
        "a\ud800b",
        "a\U000e0101b",
        "a\U0001d173b",
        "\u26a0\ufe0f\ufe0f",
        "+x = 1\n... [diff capped]\n",
    ],
)
def test_hidden_characters_and_paths_are_reviewed_on_the_laptop(text):
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        _safe({"diff": [text]})


@pytest.mark.parametrize(
    "text",
    [
        "+  return <div>Hello</div>",
        "-<br /><app-card></app-card ></>",
        "+total = a // b  # half / whole\r\n+next = 1\tcomment",
        "+import {x} from 'src/app/main.ts'",
        "See https://docs.python.org/3/library/re.html and http://example.org",
        "\u26a0\ufe0f Gr\u00f6\u00dfe, \u65e5\u672c, \u2013 \u201cdone\u201d",
        "The users and their orders",
    ],
)
def test_normal_code_and_text_are_shown(text):
    _safe({"diff": [text]})


def test_a_long_run_of_spaces_is_checked_quickly():
    """The slow check held the whole core for 17 seconds, and Emergency Stop with it."""
    began = time.monotonic()
    for word in ("+token", "+passport"):
        _safe(word + " " * 32_000)
        assert not contains_sensitive_data(word + " " * 32_000)
        with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
            _safe("+token" + " " * 16_000 + "' " + " " * 15_000 + "= x")
    assert time.monotonic() - began < 2


@pytest.mark.parametrize("change", ["laptop_only", "revision"])
async def test_only_the_plan_that_was_shown_completely_can_start(doubles, change):
    """The core refuses it as well, not only the page."""
    shown = {"objective": "done", "status": "preview", "revision": 1, "steps": [], "planning": None}
    shown |= {"objective": "Read /etc/passwd"} if change == "laptop_only" else {"revision": 2}
    doubles.coordinator.current.return_value = view(**shown)
    with pytest.raises(Refused) as refusal:
        await invoke(doubles.handlers, "workflows.advance")
    assert refusal.value.status == 409
    assert (refusal.value.code == "REVIEW_ON_LAPTOP") == (change == "laptop_only")
    doubles.coordinator.advance.assert_not_called()


async def test_unknown_tool_even_with_valid_scope_is_laptop_only(core):
    pending, body = await vote(core)
    handlers = tasking_handlers(core.services, core.co, active=lambda _: True)
    row = (await invoke(handlers, "approvals.list"))["items"][0]
    assert row["laptop_only"] and "review" not in row
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        await invoke(handlers, "approvals.decide", body, approval_id=str(pending.id))


async def test_sanitized_failures_and_timeout(doubles):
    for error in (TimeoutError(LEAK), RuntimeError(LEAK), PublicError(409, "CONFLICT", LEAK)):
        doubles.services.submit_task.side_effect = error
        with pytest.raises(Refused) as failure:
            await invoke(doubles.handlers, "tasks.create")
        assert failure.value.code in {"STORAGE_UNAVAILABLE", "INTERNAL_ERROR", "CONFLICT"}
    doubles.coordinator.preview.return_value = view(objective=LEAK, steps=[], planning=None)
    with pytest.raises(Refused, match="REVIEW_ON_LAPTOP"):
        await invoke(doubles.handlers, "workflows.create")
