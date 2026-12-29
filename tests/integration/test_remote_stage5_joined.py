"""Stage 5 joined: on in the code, locked outside the phone test (docs/phase-4/P4_STAGE5.md).

REAL here: create_app, Services, Coordinator, SQLite, the pipe, the gateway process, the phone's
keys, passkey checks, confirmations and the laptop's HTTP routes. SIMULATED here: the phone
(software), Tailscale, the service account, every provider and the coding agent.
"""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from orchestration_fixture import COMBINED
from remote_fixture import rig, sample
from stage5_fixture import SEARCH, decision, indicator, read_events, studio
from test_remote_integration_review import end_session
from test_research_synthesis import DEEPSEEK_PROFILE, block_real_network  # noqa: F401

from ai_assistant.api import schemas as api
from ai_assistant.api.auth import Principal, RateWindow
from ai_assistant.api.coordinator import Coordinator, PlanningConfirm
from ai_assistant.api.errors import PublicError
from ai_assistant.api.plan_contract import EditPlan
from ai_assistant.api.planning import RequestPlan
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.coding.workflow import CodingWorkflowManager, _patch_digest
from ai_assistant.domain.tasks import PHONE, TaskManager
from ai_assistant.remote.constants import DONE_FIXES, ENABLED_STAGE
from ai_assistant.remote.permissions import TABLE
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Approval, Task
from ai_assistant.storage.repositories import TaskRepository
from ai_assistant.tools.desktop_fixture import SET_ON, Reading

STAGE_5 = {operation.name for operation in TABLE if operation.stage == 5}
# Written out here, not read from the table.
OPEN_AT_STAGE_4 = {
    "chats.consent",
    "chats.consent_review",
    "chats.create",
    "chats.events",
    "chats.list",
    "chats.read",
    "chats.rename",
    "chats.send",
    "chats.stop",
    "coding.list",
    "coding.read",
    "system.status",
    "system.stop",
    "tasks.audit",
    "tasks.list",
    "tasks.read",
    "workflows.list",
    "workflows.read",
}
OPEN_AT_STAGE_5 = OPEN_AT_STAGE_4 | {
    "approvals.decide",
    "approvals.list",
    "chats.retrieve",
    "coding.agents",
    "coding.approve",
    "coding.cancel",
    "coding.create",
    "coding.events",
    "coding.prepare",
    "coding.proposals",
    "research.authorize",
    "research.consent",
    "research.run",
    "research.select",
    "research.synthesize",
    "research.verify_account",
    "tasks.cancel",
    "tasks.create",
    "tasks.resume",
    "workflows.advance",
    "workflows.cancel",
    "workflows.create",
    "workflows.edit",
    "workflows.handoff",
    "workflows.plan",
    "workflows.plan_review",
    "workflows.recommendations",
    "workflows.refresh",
}
LAPTOP_ONLY = {
    "account.activity",
    "account.devices",
    "account.enroll",
    "account.login",
    "account.password",
    "account.recover",
    "account.revoke",
    "auth.pairings",
    "auth.revoke",
    "auth.session",
    "chats.delete",
    "chats.delete_review",
    "coding.apply",
    "coding.rollback",
    "system.environment",
    "voice.capture",
    "voice.command",
    "voice.lease",
    "voice.speak",
    "voice.status",
}


# Which operations are open.


def test_the_switches() -> None:
    assert ENABLED_STAGE == 5
    assert DONE_FIXES == {"C1", "C2", "C3", "C4"}
    assert len(STAGE_5) == 28


@pytest.mark.parametrize("gateway", [4, 5], ids=["the-gateway", "the-core"])
async def test_all_28_are_refused_at_stage_4(tmp_path, monkeypatch, gateway) -> None:
    """With a wrong gateway that lets everything through, the core alone refuses them as well."""
    async with studio(tmp_path, monkeypatch, stage=4) as desk:
        controller = desk.item.controller
        assert controller._handlers.keys() >= STAGE_5  # Attached, and still closed.
        if gateway == 5:
            await controller.turn_off()
            desk.item.service.options["stage"] = 5
            await controller.turn_on()
            assert (await desk.phone.sign_in())[0] == 200
        authority, opened = controller._authority, {"system.stop"}
        for operation in TABLE:
            if operation.name == "system.stop":
                continue
            params, body = sample(operation)
            refused = authority.refused
            status, reply = await desk.ask(
                operation.name, body, key=None if operation.read else "k", **params
            )
            code = reply.get("error", {}).get("code") if status != 200 else None
            if code not in ("NOT_ENABLED", "LAPTOP_ONLY"):
                opened.add(operation.name)
            elif operation.stage == 5:
                assert (status, code) == (403, "NOT_ENABLED"), operation.name
                # Refused by the gateway itself, or by the core behind it.
                assert authority.refused == refused + (gateway == 5), operation.name
        assert opened == OPEN_AT_STAGE_4
        assert (await desk.phone.emergency_stop())[0] == 200


@pytest.mark.parametrize("who", ["the-gateway", "the-core"])
async def test_exactly_46_are_open_with_the_switches_of_the_code(
    tmp_path, monkeypatch, who
) -> None:
    """ENABLED_STAGE and DONE_FIXES as they are, only in this test. The other 20 are refused by
    the gateway, and by the core alone behind a gateway that lets everything through."""
    assert (len(OPEN_AT_STAGE_5), len(LAPTOP_ONLY)) == (46, 20)
    alone = who == "the-core"
    async with studio(tmp_path, monkeypatch, stage=ENABLED_STAGE, fixes=DONE_FIXES) as desk:
        if alone:
            await desk.item.controller.turn_off()
            desk.item.service.options["lets_all_through"] = True
            await desk.item.controller.turn_on()
            assert (await desk.phone.sign_in())[0] == 200
        assert (await desk.phone.read())[1]["stage"] == 5
        authority = desk.item.controller._authority
        opened, laptop_only = set(), set()
        for operation in TABLE:
            if operation.name == "system.stop":
                continue  # Last, because it ends all other work.
            params, body = sample(operation)
            before = authority.refused
            status, reply = await desk.ask(
                operation.name, body, key=None if operation.read else "k", **params
            )
            code = reply.get("error", {}).get("code") if status != 200 else None
            assert code not in ("NOT_ENABLED", "UNKNOWN_OPERATION", "UNAUTHORIZED"), operation.name
            if code == "LAPTOP_ONLY":
                assert status == 403 and authority.refused == before + alone, operation.name
                laptop_only.add(operation.name)
            else:
                opened.add(operation.name)
        status, reply = await desk.ask(
            "system.stop", {"action": "reset", "expected_generation": 1}, key="k"
        )
        assert (status, reply["error"]["code"]) == (403, "LAPTOP_ONLY")
        assert (await desk.phone.emergency_stop())[0] == 200
        assert opened | {"system.stop"} == OPEN_AT_STAGE_5
        assert laptop_only == LAPTOP_ONLY


# At Stage 5.


async def test_all_28_work_through_the_real_gateway(tmp_path, monkeypatch) -> None:
    worked: set[str] = set()
    async with studio(tmp_path, monkeypatch) as desk:
        where = {"conversation_id": await desk.open_chat()}

        # Research: two fingerprints for four steps.
        found = await desk.search()
        assert found["status"] == "answered" and found["credits_consumed"] == 1
        chosen = await desk.do(
            "research.select",
            {
                "question": "What does PEP 695 add?",
                "evidence_id": found["evidence_id"],
                "profile_key": DEEPSEEK_PROFILE,
            },
            **where,
        )
        assert chosen["citation_ids"]
        _, body, token = await desk.consent(found)
        reply = await desk.do("research.synthesize", body, token=token, **where)
        assert reply["status"] == "answered" and reply["provider"] == "deepseek"
        looked = await desk.do(
            "chats.retrieve",
            {"query": "owner sessions", "expected_revision": await desk.revision()},
            key="look",
            **where,
        )
        assert looked["evidence_id"]

        # A workflow. The model's plan is refused as unusable, so the owner's own plan stays.
        plan = await desk.do(
            "workflows.create",
            {"request_id": str(uuid4()), "conversation_id": desk.chat, "objective": COMBINED},
        )
        here = {"identifier": plan["id"]}
        model = {
            "revision": plan["revision"],
            "conversation_revision": await desk.revision(),
            "profile_key": DEEPSEEK_PROFILE,
        }
        review = await desk.do("workflows.plan_review", model, **here)
        assert review["messages"] and review["max_reservation_micro_usd"] > 0
        plan = await desk.do(
            "workflows.plan",
            {**model, "confirmed": True, "review_digest": review["context_digest"]},
            **here,
        )
        steps = [
            {
                "action": step["action"],
                "instruction": step["instruction"] or "Fix the discount",
                "depends_on": list(range(at)) if step["action"] in ("synthesize", "code") else [],
            }
            for at, step in enumerate(plan["steps"])
        ]
        plan = await desk.do(
            "workflows.edit", {"revision": plan["revision"], "steps": steps}, **here
        )
        assert (await desk.do("workflows.recommendations", **here))["items"]
        plan = await desk.do("workflows.advance", {"revision": plan["revision"]}, **here)
        assert plan["status"] == "waiting"
        assert (await desk.do("workflows.handoff", **here))["action"] == "research"
        plan = await desk.do("workflows.refresh", {}, **here)
        plan = await desk.do("workflows.cancel", {}, **here)
        assert plan["status"] == "cancelled"

        # A coding proposal, its approval and its progress.
        space = await desk.workspace()
        prepared = await desk.do(
            "coding.prepare",
            {
                "agent_id": "codex",
                "workspace_id": space["workspace_id"],
                "goal": "Fix the discount",
                "target_paths": ["pricing_calc.py"],
            },
        )
        assert prepared["execution_permitted"] is True
        task = await desk.propose()
        assert (await desk.do("coding.approve", decision(task), task_id=task["task_id"]))[
            "status"
        ] == "running"
        await desk.finished(task["task_id"], "ready_for_review")
        assert (await desk.do("coding.proposals"))["items"][0]["task_id"] == task["task_id"]
        reader, writer = await desk.events(task["task_id"])
        names = [data["stage"] for _, _, data in await read_events(reader, 3)]
        assert names[:2] == ["proposal_created", "approval_consumed"]
        writer.close()
        desk.worked.add("coding.events")
        seen = await desk.do("coding.read", task_id=task["task_id"])
        assert seen["changes"][0]["path"] == "pricing_calc.py" and seen["laptop_only"] is True
        other = await desk.propose("cancel fixture")
        gone = await desk.do("coding.cancel", {}, task_id=other["task_id"])
        assert gone["status"] == "cancelled"
        worked |= desk.worked

    async with indicator(monkeypatch) as desk:
        made = await desk.do("tasks.create", {"instruction": f"/task {SET_ON}"}, key="lamp")
        waiting = await pending(desk, made["task_id"])
        body = {**decision({"approval": waiting}), "task_id": made["task_id"]}
        del body["approval_id"]
        done = await desk.do("approvals.decide", body, approval_id=waiting["approval_id"])
        assert done["status"] in ("APPROVED", "CONSUMED")
        await settled(desk, made["task_id"], "SUCCEEDED")
        stuck = interrupted(desk)
        again = await desk.do(
            "tasks.resume",
            {"action": "retry", "expected_version": stuck.version},
            task_id=str(stuck.id),
        )
        assert again["status"] in ("QUEUED", "PLANNING", "READY")
        desk.lamp._reading = Reading(indicator="off")
        extra, _ = await lamp_task(desk, "lamp-2")
        extra_task = str(record(desk, extra).task_id)
        assert (await desk.do("tasks.cancel", {}, task_id=extra_task))["status"] in (
            "CANCEL_REQUESTED",
            "CANCELLED",
        )
        worked |= desk.worked
    assert worked >= STAGE_5


@pytest.mark.parametrize("stage", [4, 5])
async def test_a_plan_is_read_completely_or_reviewed_on_the_laptop(
    tmp_path, monkeypatch, stage
) -> None:
    async with studio(tmp_path, monkeypatch, stage=stage) as desk:
        chat = await desk.open_chat()
        ids = {
            text: (
                await desk.laptop.post(
                    "/workflows", request_id=str(uuid4()), conversation_id=chat, objective=text
                )
            )["id"]
            for text in (COMBINED, "Inspect the code in /home/owner/secret and research PEP 695")
        }
        whole, unsafe = [await desk.do("workflows.read", identifier=item) for item in ids.values()]
        full = {"instruction", "purpose", "depends_on", "limits"}
        if stage == 4:
            assert not {"planning", "laptop_only"} & (whole.keys() | unsafe.keys())
            assert not any(full & step.keys() for step in whole["steps"] + unsafe["steps"])
            return
        assert all(full <= step.keys() for step in whole["steps"])
        assert whole["planning"] == "available" and "laptop_only" not in whole
        assert not any("result" in step or "evidence" in step for step in whole["steps"])
        # Not shortened: either everything, or the same as at Stage 3 and nothing to start.
        assert unsafe["laptop_only"] is True
        assert not any(full & step.keys() for step in unsafe["steps"])


async def pending(desk, task: str) -> dict:
    async with asyncio.timeout(10):
        while True:
            page = await desk.do("approvals.list", task_id=task, status="PENDING")
            if page["items"]:
                return page["items"][0]
            await asyncio.sleep(0.05)


async def settled(desk, task: str, *wanted: str) -> str:
    async with asyncio.timeout(10):
        while (status := (await desk.laptop.get(f"/tasks/{task}"))["status"]) not in wanted:
            await asyncio.sleep(0.02)
    return status


def interrupted(desk, **changes) -> Task:
    """A task that a restart had stopped before it began."""
    now = desk.services._clock()
    task = Task(
        id=uuid4(),
        owner_id="owner",
        instruction=f"/task {SET_ON}",
        request_hash="fixture",
        normalized_intake={},
        **{
            "status": "INTERRUPTED",
            "evidence": {"safe_checkpoint_ref": "startup_orphaned_planning"},
            "deadline": now + timedelta(minutes=10),
            "created_at": now,
            "updated_at": now,
            **changes,
        },
    )
    TaskRepository(desk.services._database).write(lambda records: records.create_task(task))
    return task


async def lamp_task(desk, key: str) -> tuple[str, dict]:
    """A phone task that waits for its approval, and the body that approves it."""
    made = await desk.do("tasks.create", {"instruction": f"/task {SET_ON}"}, key=key)
    waiting = await pending(desk, made["task_id"])
    body = {**decision({"approval": waiting}), "task_id": made["task_id"]}
    return body.pop("approval_id"), body


def record(desk, approval: str) -> Approval:
    found = TaskRepository(desk.services._database).read(
        lambda records: records.approval(UUID(approval))
    )
    assert found is not None
    return found


def decisions(desk, approval: str) -> list[str]:
    """What the audit says was decided about one approval."""
    rows = desk.services._database.read(
        lambda connection: connection.execute(
            "SELECT event_code FROM audit_events WHERE evidence_refs LIKE ? AND event_code IN "
            "('APPROVAL_APPROVED','APPROVAL_REJECTED','coding_execution_approved',"
            "'coding_execution_rejected')",
            (f"%{approval}%",),
        ).fetchall()
    )
    return [row[0] for row in rows]


# Exactly one decision.


async def test_fifty_races_for_one_approval(monkeypatch) -> None:
    won = {"phone": 0, "laptop": 0}
    async with indicator(monkeypatch) as desk:
        desk.services._intakes = RateWindow(1000)
        for number in range(50):
            approval, body = await lamp_task(desk, f"race-{number}")
            mine = "approve" if number % 2 else "reject"
            theirs = "reject" if number % 2 else "approve"
            token = None
            if mine == "reject":
                body = {k: v for k, v in body.items() if k in ("task_id", "expected_version")}
                body["decision"] = "reject"
            else:
                token = await desk.scan("approvals.decide", body, approval_id=approval)
            known = record(desk, approval)
            desk.run.fresh_minute()
            phone, laptop = await asyncio.gather(
                desk.phone.act(
                    "approvals.decide", body, params={"approval_id": approval}, confirmation=token
                ),
                desk.laptop.post(
                    f"/approvals/{approval}/decision",
                    None,
                    decision=theirs,
                    expected_version=known.step_version,
                    fingerprint=known.fingerprint,
                ),
            )
            answers = (phone[0], laptop.status_code)
            assert sorted(answers) == [200, 409], (number, phone, laptop.text)
            winner = mine if answers[0] == 200 else theirs
            won["phone" if answers[0] == 200 else "laptop"] += 1
            assert decisions(desk, approval) == [
                f"APPROVAL_{winner.upper()}ED".replace("EED", "ED")
            ]
            await settled(desk, body["task_id"], "SUCCEEDED" if winner == "approve" else "BLOCKED")
            desk.lamp._reading = Reading(indicator="off")
    assert sum(won.values()) == 50


async def test_fifty_races_for_one_coding_approval(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        desk.services._intakes = RateWindow(1000)
        space = await desk.workspace()
        for number in range(50):
            made = await desk.laptop.post(
                "/coding/tasks",
                201,
                agent_id="codex",
                workspace_id=space["workspace_id"],
                goal=f"cancel fixture {number}",
                target_paths=["pricing_calc.py"],
                verification_profile="unittest",
                requested_spend_cap_micro_usd=50_000,
            )
            seen = await desk.do("coding.read", task_id=made["task_id"])
            mine = "approve" if number % 2 else "reject"
            theirs = "reject" if number % 2 else "approve"
            body = decision(seen, mine)
            where = {"task_id": made["task_id"]}
            token = await desk.scan("coding.approve", body, **where) if number % 2 else None
            desk.run.fresh_minute()
            phone, laptop = await asyncio.gather(
                desk.phone.act("coding.approve", body, params=where, confirmation=token),
                desk.laptop.post(
                    f"/coding/tasks/{made['task_id']}/approve",
                    None,
                    approval_id=made["execution_approval"]["approval_id"],
                    fingerprint=made["execution_approval"]["fingerprint"],
                    decision=theirs,
                ),
            )
            passed = (phone[0] == 200, laptop.status_code in (200, 202))
            assert sum(passed) == 1, (number, phone, laptop.text)
            assert (laptop.status_code if passed[0] else phone[0]) == 409
            winner = mine if passed[0] else theirs
            code = "approved" if winner == "approve" else "rejected"
            approval = made["execution_approval"]["approval_id"]
            assert decisions(desk, approval) == [f"coding_execution_{code}"]
            if winner == "approve":
                await desk.laptop.post(f"/coding/tasks/{made['task_id']}/cancel", None)


# Refused approvals.


async def test_refused_task_approvals(monkeypatch) -> None:
    async with indicator(monkeypatch) as desk:
        approval, body = await lamp_task(desk, "one")
        other, _ = await lamp_task(desk, "two")
        where = {"approval_id": approval}

        async def refused(body: dict, code: str, token: str | None = None, **changed) -> None:
            if token is None:
                token = await desk.scan("approvals.decide", body, **{**where, **changed})
            status, reply = await desk.ask(
                "approvals.decide", body, token=token, **{**where, **changed}
            )
            assert (status, reply["error"]["code"]) != (200, None)
            assert reply["error"]["code"] == code, reply
            assert record(desk, approval).status == record(desk, other).status == "PENDING"

        await refused({**body, "expected_version": body["expected_version"] + 1}, "STALE_VERSION")
        await refused({**body, "fingerprint": "0" * 64}, "REVIEW_ON_LAPTOP")
        await refused({**body, "review_digest": "0" * 64}, "REVIEW_ON_LAPTOP")
        await refused({**body, "review_digest": None}, "REVIEW_ON_LAPTOP")
        await refused(body, "APPROVAL_UNAVAILABLE", approval_id=other)  # Of another task.
        await refused(body, "APPROVAL_UNAVAILABLE", approval_id=str(uuid4()))
        # A fingerprint for something else, and none at all.
        token = await desk.scan("approvals.decide", body, approval_id=other)
        await refused(body, "CONFIRMATION_REQUIRED", token)
        status, reply = await desk.ask("approvals.decide", body, **where)
        assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED")
        # Too old.
        token = await desk.scan("approvals.decide", body, **where)
        desk.item.clock.now += 61
        await refused(body, "CONFIRMATION_REQUIRED", token)
        # A fingerprint of an earlier sign-in.
        token = await desk.scan("approvals.decide", body, **where)
        assert (await desk.phone.sign_in())[0] == 200
        await refused(body, "CONFIRMATION_REQUIRED", token)
        # Used twice.
        token = await desk.scan("approvals.decide", body, **where)
        assert (await desk.ask("approvals.decide", body, token=token, **where))[0] == 200
        status, reply = await desk.ask("approvals.decide", body, token=token, **where)
        assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED")
        assert decisions(desk, approval) == ["APPROVAL_APPROVED"]


async def test_the_second_step_is_only_what_the_first_one_gave(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        first = await desk.open_chat()
        await desk.open_chat()
        where = {"conversation_id": desk.chat}
        grant, body, token = await desk.authorize()
        changes = [
            ({"query": "Something else"}, {}),
            ({"expected_revision": body["expected_revision"] + 1}, {}),
            ({"max_pages_to_fetch": 0}, {}),
            ({"allowed_domains": ["docs.python.org"]}, {}),
            ({"binding_digest": "0" * 64}, {}),
            ({"approval_ref": str(uuid4())}, {}),
            ({}, {"conversation_id": first}),
            ({}, {"workflow_id": str(uuid4())}),
        ]
        for change, place in changes:
            status, reply = await desk.ask(
                "research.run", {**body, **change}, token=token, **{**where, **place}
            )
            assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED"), change
        assert desk.services._research_cancels == {}
        found = await desk.do("research.run", body, token=token, **where)
        status, reply = await desk.ask("research.run", body, token=token, **where)
        assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED")
        # Even a fingerprint of its own cannot use the same approval twice.
        fresh = await desk.scan("research.run", body, **where)
        status, reply = await desk.ask("research.run", body, token=fresh, **where)
        assert (status, reply["error"]["code"]) == (409, "RETRIEVAL_AUTH_REPLAY")

        # A price that is not the current one covers nothing and creates no use.
        asked = {
            "evidence_id": found["evidence_id"],
            "citation_ids": [found["citations"][0]["citation_id"]],
            "question": "What is new?",
            "expected_revision": await desk.revision(),
            "profile_key": DEEPSEEK_PROFILE,
            "max_reservation_micro_usd": await desk.price() - 1,
            "confirmed": True,
        }
        token = await desk.scan("research.consent", asked, **where)
        status, reply = await desk.ask("research.consent", asked, token=token, **where)
        assert (status, reply["error"]["code"]) == (409, "PRICE_CHANGED")
        assert not desk.services._synthesis_consents and "synthesis" not in audited(desk)
        assert token not in desk.item.controller._confirmations._tokens

        # The approval belongs to the sign-in. A new one cannot use it, not even with a scan.
        _, body, token = await desk.consent(found)
        assert (await desk.phone.sign_in())[0] == 200
        status, reply = await desk.ask("research.synthesize", body, token=token, **where)
        assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED")
        fresh = await desk.scan("research.synthesize", body, **where)
        status, reply = await desk.ask("research.synthesize", body, token=fresh, **where)
        assert (status, reply["error"]["code"]) == (403, "CONSENT_REQUIRED")
        assert desk.runtime.sent == []  # Nothing was sent to the provider.


async def test_a_workflow_step_uses_the_same_two_step_fingerprint(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        await desk.open_chat()
        plan = await desk.do(
            "workflows.create",
            {
                "request_id": str(uuid4()),
                "conversation_id": desk.chat,
                "objective": "Research the PEP 695 type parameter syntax.",
            },
        )
        plan = await desk.do(
            "workflows.advance", {"revision": plan["revision"]}, identifier=plan["id"]
        )
        assert plan["status"] == "waiting"
        _, body, token = await desk.authorize(workflow_id=plan["id"])
        status, reply = await desk.ask("research.run", body, token=token, conversation_id=desk.chat)
        assert (status, reply["error"]["code"]) == (403, "CONFIRMATION_REQUIRED")
        await desk.do(
            "research.run", body, token=token, conversation_id=desk.chat, workflow_id=plan["id"]
        )
        # The laptop's page sees the finished step of the same workflow.
        seen = await desk.laptop.get(f"/workflows/{plan['id']}")
        assert next(s for s in seen["steps"] if s["action"] == "research")["status"] == "completed"


def audited(desk) -> str:
    rows = desk.services._database.read(
        lambda connection: connection.execute("SELECT event_code FROM audit_events").fetchall()
    )
    return " ".join(row[0] for row in rows)


async def coding_step(desk) -> tuple[dict, dict]:
    """A started workflow whose coding proposal waits for its approval."""
    await desk.open_chat()
    plan = await desk.do(
        "workflows.create",
        {
            "request_id": str(uuid4()),
            "conversation_id": desk.chat,
            "objective": "Fix the bug in pricing_calc.py",
        },
    )
    plan = await desk.do("workflows.advance", {"revision": plan["revision"]}, identifier=plan["id"])
    space = await desk.workspace()
    task = await desk.do(
        "coding.create",
        {
            "agent_id": "codex",
            "workspace_id": space["workspace_id"],
            "goal": "Fix the discount",
            "target_paths": ["pricing_calc.py"],
            "verification_profile": "unittest",
            "requested_spend_cap_micro_usd": 50_000,
        },
        key=str(uuid4()),
        workflow_id=plan["id"],
    )
    return await desk.do("workflows.read", identifier=plan["id"]), task


# The end of a sign-in, of the remote period and Emergency Stop.

ENDS = ["sign_out", "new_sign_in", "revoke", "remote_off", "period", "stop"]


async def finish_with(desk, end: str) -> None:
    if end == "period":
        desk.item.clock.now += 12 * 3600 + 1
        await desk.item.until("off")
    elif end == "stop":
        assert (await desk.phone.emergency_stop())[0] == 200
    else:
        await end_session(desk.run, end)


def phone_approvals(desk) -> list[str]:
    held = (desk.services._research_auths, desk.services._synthesis_consents)
    entries = [item for group in (*held, desk.services._consents) for item in group.values()]
    return [item.session for item in entries if item.session.startswith("phone:")]


async def until(true, seconds: float = 10) -> None:
    async with asyncio.timeout(seconds):
        while not true():
            await asyncio.sleep(0.02)


@pytest.mark.parametrize("end", ENDS)
async def test_end_while_a_search_runs(tmp_path, monkeypatch, end) -> None:
    gate = Event()
    async with studio(tmp_path, monkeypatch, gate=gate) as desk:
        await desk.open_chat()
        await desk.authorize()  # Approved, never used.
        unused = desk.chat
        await desk.open_chat()
        # Approved on the laptop: it must survive the end of the phone's sign-in.
        await desk.laptop.post(
            f"/conversations/{unused}/research/authorize",
            201,
            **SEARCH,
            expected_revision=1,
            max_https_requests=2,
            confirmed=True,
        )
        _, body, token = await desk.authorize()
        desk.run.fresh_minute()
        running = asyncio.create_task(
            desk.phone.act(
                "research.run",
                body,
                params={"conversation_id": desk.chat},
                confirmation=token,
            )
        )
        try:
            await until(lambda: desk.services._research_cancels)
            await finish_with(desk, end)
            await until(lambda: len(phone_approvals(desk)) <= (end != "stop"))
        finally:
            gate.set()
        status, reply = await running
        assert status in (401, 409, 503), reply
        await until(lambda: not desk.services._research_cancels)
        await until(lambda: not phone_approvals(desk))
        laptop = [i.session for i in desk.services._research_auths.values()]
        assert len(laptop) == 1 and not laptop[0].startswith("phone:")
        turns = desk.services._database.read(
            lambda connection: connection.execute("SELECT state FROM conversation_turns").fetchall()
        )
        # The search that had begun ended by itself, or by the stop. No other step began.
        assert [row[0] for row in turns] == ["INTERRUPTED" if end == "stop" else "COMPLETED"]
        assert desk.runtime.sent == []


@pytest.mark.parametrize("end", ENDS)
async def test_end_while_a_coding_run_is_followed(tmp_path, monkeypatch, end) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        task = await desk.propose("cancel fixture")
        waiting = await desk.propose("Still waits for a decision")
        await desk.do("coding.approve", decision(task), task_id=task["task_id"])
        reader, writer = await desk.events(task["task_id"])
        await read_events(reader, 2)
        assert desk.services._coding.open_streams() == 1
        await finish_with(desk, end)
        began = time.monotonic()  # From here on nothing of the phone's sign-in counts any more.
        async with asyncio.timeout(5):
            while await reader.read(4096):
                pass
        await until(lambda: desk.services._coding.open_streams() == 0)
        assert time.monotonic() - began < 2
        writer.close()
        # ADR-0017: a run that has begun continues on the laptop, within its own limits.
        seen = await desk.laptop.get(f"/coding/tasks/{task['task_id']}")
        left = await desk.laptop.get(f"/coding/tasks/{waiting['task_id']}")
        if end == "stop":
            await desk.finished(task["task_id"], "cancelled")
            assert left["status"] == "cancelled"
        else:
            assert seen["status"] == "running"
            assert left["status"] == "awaiting_execution_approval"
            await desk.laptop.post(f"/coding/tasks/{task['task_id']}/cancel", None)
            await desk.finished(task["task_id"], "cancelled")


@pytest.mark.parametrize("end", ENDS)
async def test_end_while_a_task_runs(monkeypatch, end) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        entered.set()
        await release.wait()

    async with indicator(monkeypatch, before_result=hold) as desk:
        kept, _ = await lamp_task(desk, "kept")
        kept_task = str(record(desk, kept).task_id)
        approval, body = await lamp_task(desk, "runs")
        await desk.do("approvals.decide", body, approval_id=approval)
        await asyncio.wait_for(entered.wait(), 10)
        # The worker is busy, so this one has not begun. The laptop's own task waits as well.
        queued = (await desk.do("tasks.create", {"instruction": f"/task {SET_ON}"}, key="queued"))[
            "task_id"
        ]
        own = await desk.laptop.post("/tasks", 202, instruction="/task system_health")
        await finish_with(desk, end)
        release.set()
        if end == "stop":
            for task in (body["task_id"], kept_task, queued, own["task_id"]):
                assert await settled(desk, task, "CANCELLED", "UNKNOWN_OUTCOME", "SUCCEEDED")
            assert record(desk, kept).status == "REVOKED"
            assert (await desk.laptop.get(f"/tasks/{queued}"))["status"] == "CANCELLED"
            return
        await settled(desk, body["task_id"], "SUCCEEDED")  # It had begun.
        await settled(desk, queued, "CANCELLED")
        await settled(desk, own["task_id"], "SUCCEEDED")
        # A pending approval stays for the laptop, and from then on the task is the laptop's.
        held = record(desk, kept)
        assert held.status == "PENDING"
        desk.lamp._reading = Reading(indicator="off")
        await desk.laptop.post(
            f"/approvals/{kept}/decision",
            decision="reject",
            expected_version=held.step_version,
            fingerprint=held.fingerprint,
        )
        assert record(desk, kept).status == "REJECTED"


async def test_a_task_that_the_laptop_approves_no_longer_depends_on_the_phone(monkeypatch) -> None:
    async with indicator(monkeypatch) as desk:
        approval, body = await lamp_task(desk, "mine")
        held = record(desk, approval)
        await desk.item.controller.turn_off()
        await desk.laptop.post(
            f"/approvals/{approval}/decision",
            decision="approve",
            expected_version=held.step_version,
            fingerprint=held.fingerprint,
        )
        await settled(desk, body["task_id"], "SUCCEEDED")


@pytest.mark.parametrize("status", ["QUEUED", "PLANNING", "READY", "AWAITING_APPROVAL"])
@pytest.mark.parametrize("phone", [True, False])
def test_a_restart_cancels_only_phone_work_that_had_not_begun(status, phone) -> None:
    now = datetime(2026, 12, 28, tzinfo=UTC)
    task = Task(
        id=uuid4(),
        owner_id="owner",
        instruction="/task system_health",
        request_hash="fixture",
        normalized_intake={},
        status=status,
        evidence={PHONE: "phone:1:1"} if phone else {},
        deadline=now + timedelta(minutes=10),
        created_at=now,
        updated_at=now,
    )
    with Database.open() as database:
        repository = TaskRepository(database)
        repository.write(lambda records: records.create_task(task))
        manager = TaskManager(repository)
        manager.reconcile_startup(now)
        after, _ = manager.detail("owner", task.id)
        if phone:
            assert after.status in ("CANCELLED", "CANCEL_REQUESTED")
            assert after.cancellation_cause == "phone_session_ended"
        else:
            assert after.status == ("INTERRUPTED" if status == "PLANNING" else status)


def everything(services) -> str:
    """All that a call can change: the tables and the approvals in memory."""
    tables = (
        "tasks",
        "approvals",
        "conversation_turns",
        "audit_events",
        "workflows",
    )
    rows = services._database.read(
        lambda connection: [
            [tuple(row) for row in connection.execute(f"SELECT * FROM {name}")] for name in tables
        ]
    )
    held = [sorted(map(str, services._research_auths)), len(services._synthesis_consents)]
    return json.dumps([rows, held, len(services._consents)], default=str)


async def test_no_effect_after_the_sign_in_ended_in_the_last_moment(tmp_path, monkeypatch) -> None:
    """Every service asks again directly before its effect (the rule of 2026-12-28)."""
    async with studio(tmp_path, monkeypatch) as desk:
        await desk.open_chat()
        found = await desk.search()
        _, synthesis, _ = await desk.consent(found)
        grant, run, _ = await desk.authorize()
        task = await desk.propose()
        stuck = interrupted(desk)
        chat, services = UUID(desk.chat), desk.services
        space = await desk.workspace()
        revision = await desk.revision()
        scope = {**SEARCH, "expected_revision": revision, "max_https_requests": 1}
        ended = {"still": lambda: False}
        mine = {"session": "phone:1:1", **ended}
        approve = api.CodingApprovalActionRequest(
            approval_id=UUID(task["approval"]["approval_id"]),
            fingerprint=task["approval"]["fingerprint"],
            decision="approve",
        )
        reject = approve.model_copy(update={"decision": "reject"})
        wire = {k: v for k, v in synthesis.items() if k not in ("provider_profile", "consent_id")}
        wire = {k: v for k, v in wire.items() if k != "synthesis_digest"}
        calls = {
            "task": lambda: services.submit_task(
                "owner", api.TaskRequest(instruction="/task system_health"), "late", **mine
            ),
            "resume": lambda: services.resume(
                "owner", stuck.id, api.Retry(action="retry", expected_version=1), **mine
            ),
            "account": lambda: services.verify_tavily_account("owner", key="late", **ended),
            "authorize": lambda: services.authorize_public_research(
                "owner", chat, api.ResearchAuthorizeRequest(**scope, confirmed=True), **mine
            ),
            "run": lambda: services.execute_public_research(
                "owner", chat, api.ResearchExecuteRequest(**run), **mine
            ),
            "consent": lambda: services.request_research_synthesis_consent(
                "owner",
                chat,
                api.ResearchSynthesisConsentRequest(
                    **wire, profile_key=DEEPSEEK_PROFILE, confirmed=True
                ),
                **mine,
            ),
            "synthesize": lambda: services.execute_research_synthesis(
                "owner", chat, api.ResearchSynthesisExecuteRequest(**synthesis), **mine
            ),
            "mock": lambda: services.execute_research_synthesis(
                "owner",
                chat,
                api.ResearchSynthesisExecuteRequest(**wire, provider_profile="mock"),
                **mine,
            ),
            "retrieve": lambda: services.run_workspace_retrieval(
                "owner",
                chat,
                api.WorkspaceRetrieveRequest(query="owner sessions", expected_revision=revision),
                key="late",
                **ended,
            ),
            "propose": lambda: services.create_coding_task(
                "owner",
                api.CodingTaskCreateRequest(
                    agent_id="codex",
                    workspace_id=space["workspace_id"],
                    goal="Late",
                    target_paths=["pricing_calc.py"],
                ),
                key="late",
                **ended,
            ),
            "approve": lambda: services.decide_coding_execution(
                "owner", UUID(task["task_id"]), approve, **ended
            ),
            "reject": lambda: services.decide_coding_execution(
                "owner", UUID(task["task_id"]), reject, **ended
            ),
            "cancel": lambda: services.cancel_coding_task("owner", UUID(task["task_id"]), **ended),
        }

        # Nothing else may change the database while this looks at it.
        before = everything(services)
        for name, call in calls.items():
            with pytest.raises(PublicError) as refusal:
                result = call()
                if asyncio.iscoroutine(result):
                    await result
            assert refusal.value.code == "SESSION_ENDED", name
            assert everything(services) == before, name


async def test_no_effect_of_a_workflow_a_chat_consent_or_a_cancel_after_the_end(
    tmp_path, monkeypatch
) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        started, _ = await coding_step(desk)
        chat, services = UUID(desk.chat), desk.services
        store = WorkflowStore(services._database, services._clock)
        coordinator = Coordinator(store, services, Mock())  # It never asks the laptop's sign-in.
        plan = await desk.do(
            "workflows.create",
            {"request_id": str(uuid4()), "conversation_id": desk.chat, "objective": COMBINED},
        )
        look = await desk.do(
            "workflows.create",
            {
                "request_id": str(uuid4()),
                "conversation_id": desk.chat,
                "objective": "Inspect the workspace for owner sessions, then search the web for "
                "PEP 695",
            },
        )
        look = await desk.do(
            "workflows.advance", {"revision": look["revision"]}, identifier=look["id"]
        )
        assert look["status"] == "waiting"
        stuck = interrupted(desk)
        revision = await desk.revision()
        asked = {
            "revision": plan["revision"],
            "conversation_revision": revision,
            "profile_key": DEEPSEEK_PROFILE,
        }
        review = await desk.do("workflows.plan_review", asked, identifier=plan["id"])
        phone = Principal("remote", 1)
        steps = [
            {
                "action": step["action"],
                "instruction": step["instruction"],
                "depends_on": step["depends_on"],
            }
            for step in plan["steps"]
        ]
        calls = {
            "create": lambda active: coordinator.preview(
                "owner",
                RequestPlan(request_id=uuid4(), conversation_id=chat, objective=COMBINED),
                still=active,
            ),
            "edit": lambda active: coordinator.edit(
                "owner",
                UUID(plan["id"]),
                EditPlan(revision=plan["revision"], steps=steps),
                still=active,
            ),
            "advance": lambda active: coordinator.advance(
                phone, UUID(plan["id"]), plan["revision"], active=active
            ),
            "plan": lambda active: coordinator.run_planning(
                phone,
                UUID(plan["id"]),
                PlanningConfirm(**asked, review_digest=review["context_digest"], confirmed=True),
                session="phone:1:1",
                active=active,
            ),
            "refresh": lambda active: coordinator.refresh_evidence(
                phone, UUID(look["id"]), active=active
            ),
            "cancel": lambda active: coordinator.cancel(phone, UUID(plan["id"]), active=active),
            "cancel a proposal": lambda active: coordinator.cancel(
                phone, UUID(started["id"]), active=active
            ),
            "chat consent": lambda active: services.request_live_consent(
                "owner",
                chat,
                api.ChatConsentRequest(
                    profile_key=DEEPSEEK_PROFILE,
                    text="Hello",
                    expected_revision=revision,
                    include_history=False,
                    confirmed=True,
                ),
                session="phone:1:1",
                still=active,
            ),
            "cancel a task": lambda active: services.cancel("owner", stuck.id, still=active),
        }
        before = everything(services)
        # How often the sign-in still counts before it ends: at least once in every last moment.
        checks = {"advance": 2, "plan": 2, "refresh": 3, "cancel a proposal": 2}
        for name, call in calls.items():
            for good in range(checks.get(name, 1)):
                left = [True] * good
                with pytest.raises(PublicError) as refusal:
                    result = call(lambda left=left: bool(left and left.pop()))
                    if asyncio.iscoroutine(result):
                        await result
                assert refusal.value.status == 401, (name, good)
                assert everything(services) == before, (name, good)
        # The same calls do work while the sign-in counts.
        for name in ("edit", "refresh", "cancel a proposal", "chat consent", "cancel a task"):
            result = calls[name](lambda: True)
            if asyncio.iscoroutine(result):
                await result
        assert everything(services) != before


# Progress of a coding run.


async def test_coding_stream_cursor_limit_and_lost_connection(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        task = (await desk.propose("cancel fixture"))["task_id"]
        first, first_writer = await desk.events(task)
        assert [n for n, _, _ in await read_events(first, 1)] == [1]
        # The phone loses the connection. Its place is free again and it continues where it was.
        first_writer.close()
        # The gateway notices it when a sign of life cannot be delivered, within about 30 seconds.
        await until(lambda: desk.services._coding.open_streams() == 0, 45)
        seen = await desk.do("coding.read", task_id=task)
        await desk.do("coding.approve", decision(seen), task_id=task)
        second, second_writer = await desk.events(task, cursor=1)
        found = await read_events(second, 1)
        assert found[0][0] == 2 and found[0][2] == {"stage": "approval_consumed"}
        # A position that does not exist: reload.
        lost, lost_writer = await desk.events(task, cursor=99)
        head = await lost.read(4096)
        assert b" 409 " in head.split(b"\r\n")[0] and b"RESYNC_REQUIRED" in head
        # Two readers on the phone. The laptop keeps its own two places.
        third, third_writer = await desk.events(task)
        await read_events(third, 2)
        full, full_writer = await desk.events(task)
        assert b" 429 " in (await full.read(4096)).split(b"\r\n")[0]
        log = desk.services._coding._state[UUID(task)].log
        own = [desk.services._coding._streams.subscribe(log, lambda: True, None) for _ in range(2)]
        with pytest.raises(PublicError):
            desk.services._coding._streams.subscribe(log, lambda: True, None)
        for stream in own:
            await stream.aclose()
        for writer in (second_writer, lost_writer, third_writer, full_writer):
            writer.close()
        assert (await desk.phone.act("remote.sign_out", {}))[0] == 200
        await until(lambda: desk.services._coding.open_streams() == 0)
        # The link counts its stream down one step later.
        await until(lambda: desk.item.controller._authority.streams == 0, 2)


async def test_a_slow_check_of_the_sandbox_does_not_stop_the_gateway(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        task = await desk.propose()
        quick = CodingWorkflowManager.evaluate_codex_eligibility

        def slow(self, now=None):
            time.sleep(4)  # Longer than the gateway waits for the core.
            return quick(self, now)

        token = await desk.scan("coding.approve", decision(task), task_id=task["task_id"])
        with monkeypatch.context() as patch:
            patch.setattr(CodingWorkflowManager, "evaluate_codex_eligibility", slow)
            link = desk.item.controller._link
            await desk.do("coding.approve", decision(task), token=token, task_id=task["task_id"])
        assert desk.item.controller._link is link and not link.closed


async def test_a_slow_check_does_not_stop_the_gateway_during_a_workflow(
    tmp_path, monkeypatch
) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        plan, _ = await coding_step(desk)
        here = {"identifier": plan["id"]}
        model = {
            "revision": plan["revision"],
            "conversation_revision": await desk.revision(),
            "profile_key": DEEPSEEK_PROFILE,
            "review_digest": "0" * 64,
            "confirmed": True,
        }
        token = await desk.scan("workflows.plan", model, **here)
        quick = CodingWorkflowManager.evaluate_codex_eligibility
        checks = []

        def slow(self, now=None):
            checks.append(1)
            time.sleep(4)  # Longer than the gateway waits for the core.
            return quick(self, now)

        with monkeypatch.context() as patch:
            patch.setattr(CodingWorkflowManager, "evaluate_codex_eligibility", slow)
            link = desk.item.controller._link
            for name, body, wanted, more in (
                ("workflows.advance", {"revision": plan["revision"]}, 200, {}),
                ("workflows.refresh", {}, 409, {}),
                ("workflows.plan", model, 409, {"token": token}),
                ("workflows.cancel", {}, 200, {}),
                ("workflows.cancel", {}, 200, {}),
            ):
                before = len(checks)
                status, reply = await desk.ask(name, body, **more, **here)
                assert status == wanted, (name, reply)
                assert len(checks) > before, name  # It really was slow.
                assert desk.item.controller._link is link and not link.closed, name
        assert reply["status"] == "cancelled"


# What the phone may never see.


@pytest.mark.parametrize(
    "goal",
    [
        r"Read C:\private\notes.txt",
        "Read /etc/passwd",
        r"Copy \\server\share",
        "Fix it\u200b now",
        "Fix it \u202egnp.exe",
        "Fix it\u2028now",
        "Fix it\x9bnow",
    ],
)
async def test_unsafe_goal_is_reviewed_on_the_laptop(tmp_path, monkeypatch, goal) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        space = await desk.workspace()
        made = await desk.laptop.post(
            "/coding/tasks",
            201,
            agent_id="codex",
            workspace_id=space["workspace_id"],
            goal=goal,
            target_paths=["pricing_calc.py"],
            verification_profile="unittest",
            requested_spend_cap_micro_usd=50_000,
        )
        seen = await desk.do("coding.read", task_id=made["task_id"])
        assert seen["approval"]["laptop_only"] is True
        assert "review" not in seen["approval"] and "fingerprint" not in seen["approval"]
        body = {
            "approval_id": made["execution_approval"]["approval_id"],
            "decision": "approve",
            "expected_version": 1,
            "fingerprint": made["execution_approval"]["fingerprint"],
            "review_digest": "0" * 64,
        }
        token = await desk.scan("coding.approve", body, task_id=made["task_id"])
        status, reply = await desk.ask("coding.approve", body, token=token, task_id=made["task_id"])
        assert (status, reply["error"]["code"]) == (409, "REVIEW_ON_LAPTOP")
        # To refuse it needs no review.
        await desk.do("coding.approve", decision(seen, "reject"), task_id=made["task_id"])


@pytest.mark.parametrize(
    "line",
    [
        r"+PATH = 'C:\Users\someone\secret.txt'",
        "+KEY = 'sk-" + "a" * 48 + "'",
        "+x = 1  # \u202e reversed",
        "+" + "y" * (2 * 1024 * 1024),
    ],
    ids=["path", "key", "direction", "too-long"],
)
async def test_unsafe_changes_are_not_shown_and_not_shortened(tmp_path, monkeypatch, line) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        task = await desk.propose()
        await desk.do("coding.approve", decision(task), task_id=task["task_id"])
        await desk.finished(task["task_id"], "ready_for_review")
        state = desk.services._coding._state[UUID(task["task_id"])]
        change = state.staged_changes[0]
        bad = change.model_copy(update={"unified_diff": change.unified_diff + line + "\n"})
        state.staged_changes = (bad,)
        state.patch_digest = _patch_digest((bad,))
        seen = await desk.do("coding.read", task_id=task["task_id"])
        assert "changes" not in seen
        assert seen.get("laptop_only") or seen["approval"]["laptop_only"]
        assert line[1:40] not in json.dumps(seen, ensure_ascii=False)


async def test_a_text_that_only_the_laptop_may_show_has_no_effect(tmp_path, monkeypatch) -> None:
    async with studio(tmp_path, monkeypatch) as desk:
        await desk.open_chat()
        body = {
            "request_id": str(uuid4()),
            "conversation_id": desk.chat,
            "objective": r"Research C:\private\plan",
        }
        status, reply = await desk.ask("workflows.create", body)
        assert (status, reply["error"]["code"]) == (409, "REVIEW_ON_LAPTOP")
        assert await desk.laptop.get("/workflows") == []


@pytest.mark.parametrize("name", ["coding.apply", "coding.rollback", "chats.delete"])
async def test_what_stays_on_the_laptop_at_every_stage(monkeypatch, name) -> None:
    async with rig(stage=5, fixes=DONE_FIXES) as item:
        await item.on()
        operation = next(o for o in TABLE if o.name == name)
        params, body = sample(operation)
        status, reply = await item.op(name, params=params, body=body)
        assert (status, reply["error"]["code"]) == (403, "LAPTOP_ONLY")
        assert item.calls == []
