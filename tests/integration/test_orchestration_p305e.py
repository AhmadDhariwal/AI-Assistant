"""Coordinated workflows over the real API with synthetic provider, search and agent output."""

import json
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import httpx
import pytest
from orchestration_fixture import (
    COMBINED,
    FIXED,
    MODEL,
    PRICING,
    PROFILE,
    Runtime,
    proposed,
)
from test_http_chat import BROWSER
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.services import Services

CLOUD = {"provider": "deepseek", "model": MODEL}
FULL = (
    ("retrieve", "pricing discount", ()),
    ("research", "PEP 695 type parameter syntax", ()),
    ("synthesize", "What does PEP 695 introduce?", (0, 1)),
    ("code", "Correct the discount divisor", (0, 1, 2)),
)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    return Runtime(tmp_path, monkeypatch)


def states(plan):
    return [(s["action"], s["status"]) for s in plan["steps"]]


def test_auto_and_action_interpretation(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        assert owner.ask("Hello")["steps"][0]["action"] == "chat"
        assert owner.ask("Hello", mode="action")["steps"][0]["action"] == "chat"
        assert owner.get("/workflows") == []
        plan = owner.ask("Sort out why sign-in feels unreliable lately", mode="action")
        assert plan["status"] == "clarify" and plan["planning"]["state"] == "available"
        # Clarification and preview never contact a provider.
        assert runtime.sent == []


def test_complete_connected_workflow(runtime):
    target = runtime.project / PRICING
    original = target.read_bytes()
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        assert [s["action"] for s in plan["steps"]] == ["retrieve", "research", "code"]
        runtime.reply = lambda _: proposed(*FULL)
        review = owner.review(plan)
        assert review["max_reservation_micro_usd"] == 1229
        assert [m["role"] for m in review["messages"]] == ["user"]
        assert runtime.sent == []
        plan = owner.propose(plan)
        assert plan["planning"]["state"] == "applied", plan["planning"]
        assert plan["planning"]["settled_micro_usd"] > 0
        assert plan["status"] == "preview" and len(runtime.sent) == 1
        assert {s["status"] for s in plan["steps"]} == {"pending"}
        assert plan["cost_cap_micro_usd"] == 51_229

        plan = owner.start(plan)
        assert states(plan)[0] == ("retrieve", "completed") and plan["status"] == "waiting"
        assert all(len(e["content_sha256"]) == 64 for e in plan["steps"][0]["evidence"])
        result = owner.research(plan)
        assert result["citations"]

        view = owner.handoff(plan)
        assert view["action"] == "synthesize" and view["ready"], view
        origins = {c["origin"].split("/")[0] for c in view["citations"]}
        assert "workspace" in origins and len(origins) > 1
        assert view["profile_key"] == PROFILE and view["selected_citation_ids"]
        runtime.reply = lambda _: "PEP 695 adds concise type parameters [src-1]."
        owner.synthesize(plan)
        assert len(runtime.sent) == 2

        view = owner.handoff(plan)
        assert view["action"] == "code" and view["ready"], view
        assert view["workspace_name"] == "demo-pricing" and PRICING in view["target_paths"]
        assert "untrusted information" in view["goal"] and "Cited summary" in view["goal"]
        assert len(view["goal"]) <= 2000
        task = owner.propose_code(plan)
        assert owner.workflow(plan)["status"] == "waiting"
        assert not (runtime.root / "started").exists()
        owner.decide(task, "approve")
        done = owner.finished(task)
        assert done["status"] == "ready_for_review", done
        assert target.read_bytes() == original
        assert owner.workflow(plan)["status"] == "waiting"
        owner.patch(done, "apply")
        assert target.read_bytes() == FIXED.encode()
        final = owner.workflow(plan)
        assert final["status"] == "completed"
        assert {s["status"] for s in final["steps"]} == {"completed"}

        changed = owner.start(owner.ask("Explain what you changed."))
        assert changed["status"] == "completed"
        assert f"modify {PRICING}: +1 −1" in changed["steps"][0]["result"]
        assert "was applied" in changed["steps"][0]["result"]
        again = owner.start(owner.ask("Review the proposed patch again."))
        assert "can no longer be applied" in again["steps"][0]["result"]
        owner.post(f"/coding/tasks/{task['task_id']}/rollback")
        assert target.read_bytes() == original
        assert len(runtime.sent) == 2
        # Planning exchanges stay out of later model context.
        chat = owner.post(
            f"/conversations/{owner.chat}/consent/review",
            profile_key=PROFILE,
            text="Thanks",
            expected_revision=owner.revision(),
            include_history=True,
        )
        assert "[Workflow planning request]" not in json.dumps(chat["messages"])


def test_coding_handoff_proposes_only_this_projects_source_files(runtime):
    """The live run received a test file as a target and another project's file as a reference."""
    other = runtime.workspace / "demo-project"
    other.mkdir()
    (other / "README.md").write_text("Pricing discount notes: pricing_calc.py discount.\n")
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask("Inspect my project's pricing discount in pricing_calc.py, propose a fix.")
        plan = owner.start(plan)
        origins = {e["origin"] for e in plan["steps"][0]["evidence"]}
        assert "workspace/demo-project/README.md" in origins
        assert "workspace/demo-pricing/test_pricing_calc.py" in origins
        view = owner.handoff(plan)
        assert view["ready"] and view["workspace_name"] == "demo-pricing", view
        assert view["target_paths"] == [PRICING]
        assert "demo-project" not in view["goal"] and "sha256" not in view["goal"]
        task = owner.propose_code(plan)
        assert [(f["path"], f["role"]) for f in task["context_files"]] == [
            (PRICING, "editable"),
            ("test_pricing_calc.py", "read_only"),
        ]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("I would start by looking around.", "JSON"),
        (proposed(("retrieve", "x", ()), status="approved"), "contract"),
        (proposed(("retrieve", "pricing", ()), ("code", "Run `del /q data`", (0,))), "command"),
        (proposed(("retrieve", "a", ()), ("research", "b", (3,))), "cyclic"),
        (proposed(*[("retrieve", "a b", ())] * 7), "6 steps"),
    ],
)
def test_rejected_model_plan_keeps_the_deterministic_plan(runtime, reply, reason):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        runtime.reply = lambda _: reply
        after = owner.propose(plan)
        assert after["planning"]["state"] == "rejected"
        assert reason in after["planning"]["detail"]
        assert after["steps"] == plan["steps"] and after["status"] == "preview"
        assert after["planning"]["settled_micro_usd"] > 0 and len(runtime.sent) == 1
        assert owner.get("/system/status")["held_micro_usd"] == 0


def test_planning_authorization_is_exact_and_single_use(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        runtime.reply = lambda _: proposed(*FULL[:2])
        owner.propose(plan, 409, digest="0" * 64)
        assert runtime.sent == []
        digest = owner.review(plan)["context_digest"]
        body = dict(
            revision=plan["revision"],
            conversation_revision=owner.revision(),
            profile_key=PROFILE,
            confirmed=True,
            review_digest=digest,
        )
        path = f"/api/v1/workflows/{plan['id']}/planning"
        with ThreadPoolExecutor(4) as pool:
            codes = sorted(
                pool.map(
                    lambda _: owner.http.post(path, headers=owner.headers, json=body).status_code,
                    range(4),
                )
            )
        assert codes == [200, 409, 409, 409]
        assert len(runtime.sent) == 1
        owner.post(f"/workflows/{plan['id']}/planning", 409, **body)
        assert len(runtime.sent) == 1


def test_provider_failure_is_reported_without_retry_or_substitution(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        runtime.reply = lambda _: httpx.Response(503, json={"error": {"message": "busy"}})
        after = owner.propose(plan)
        assert after["planning"]["state"] == "failed"
        assert after["steps"] == plan["steps"] and len(runtime.sent) == 1
        blocked = owner.ask(COMBINED + " Summarize it.", provider="gemini", model="missing")
        assert blocked["status"] == "blocked" and "explicitly" in blocked["reason"]
        assert len(runtime.sent) == 1


def test_edit_changes_scope_and_invalidates_the_reviewed_revision(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        digest = owner.review(plan)["context_digest"]
        path = f"/workflows/{plan['id']}/edit"
        steps = [{"action": "retrieve", "instruction": "authentication sessions", "depends_on": []}]
        edited = owner.post(path, revision=plan["revision"], steps=steps)
        assert edited["cost_cap_micro_usd"] == 0
        owner.start(plan, 409)
        owner.propose(plan, 409, digest=digest)
        owner.post(path, 409, revision=plan["revision"], steps=steps)
        bad = [{"action": "synthesize", "instruction": "Why?", "depends_on": []}]
        owner.post(path, 422, revision=edited["revision"], steps=bad)
        done = owner.start(edited)
        assert done["status"] == "completed"
        assert "authentication.md" in done["steps"][0]["evidence"][0]["origin"]
        owner.post(path, 409, revision=done["revision"], steps=steps)


def test_failed_prerequisite_stops_dependents_and_can_continue(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        steps = [
            {"action": "retrieve", "instruction": "zzqqxx unmatched", "depends_on": []},
            {"action": "code", "instruction": "Fix the divisor", "depends_on": [0]},
        ]
        plan = owner.post(f"/workflows/{plan['id']}/edit", revision=plan["revision"], steps=steps)
        plan = owner.start(plan)
        assert states(plan) == [("retrieve", "failed"), ("code", "blocked")]
        assert plan["status"] == "failed" and "0 of 2 steps completed" in plan["reason"]
        owner.handoff(plan, 409)
        again = owner.ask("Continue the previous task.")
        assert again["id"] != plan["id"] and again["previous_id"] == plan["id"]
        assert again["status"] == "preview" and states(again) == [
            ("retrieve", "pending"),
            ("code", "pending"),
        ]


def _researched(owner):
    plan = owner.start(owner.ask("Research PEP 695 syntax and summarize with citations.", **CLOUD))
    assert plan["status"] == "waiting"
    owner.research(plan)
    return owner.workflow(plan)


def test_research_reuse_expiry_and_refresh(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = _researched(owner)
        reused = owner.ask("Use the research results from earlier.", **CLOUD)
        assert states(reused) == [("research", "completed"), ("synthesize", "pending")]
        assert "No new search" in reused["steps"][0]["result"]
        reused = owner.start(reused)
        assert owner.handoff(reused)["ready"]
        body = owner.synthesis_body(owner.handoff(reused))
        runtime.pass_time(seconds=601)
        view = owner.handoff(plan)
        assert not view["ready"] and "Refresh evidence" in view["reason"]
        owner.synthesize(reused, 410, body=body)
        assert runtime.sent == []
        # Nothing was sent, so the step is still available after a new approved search.
        assert owner.workflow(reused)["status"] == "waiting"
        fresh = owner.post(f"/workflows/{plan['id']}/evidence/refresh")
        assert states(fresh) == [("research", "waiting"), ("synthesize", "pending")]


def test_changed_workspace_evidence_is_not_handed_to_a_specialist(runtime, monkeypatch):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask("Inspect my project's pricing discount, propose a fix.")
        plan = owner.start(plan)
        assert plan["status"] == "waiting", plan
        assert owner.handoff(plan)["ready"]
        target = runtime.project / PRICING
        target.write_text(target.read_text() + "\n# discount pricing note\n")
        assert not owner.handoff(plan)["ready"]
        owner.post(f"/workflows/{plan['id']}/evidence/refresh")
        assert owner.handoff(plan)["ready"]

        def locked(*_):
            raise PermissionError(13, "Locked by another program")

        monkeypatch.setattr(Services, "inspect_workspace", locked)
        view = owner.handoff(plan)
        assert not view["ready"] and "Workspace files changed" in view["reason"]


def test_coding_rejections_and_spend_limits(runtime):
    target = runtime.project / PRICING
    original = target.read_bytes()
    with runtime.boot() as owner:
        owner.open_chat()
        request = "Inspect my project's pricing discount, propose a fix."
        plan = owner.start(owner.ask(request))
        owner.propose_code(plan, 409, verification_profile="none")
        assert owner.workflow(plan)["status"] == "waiting"
        task = owner.propose_code(plan)
        owner.propose_code(plan, 409)
        owner.decide(task, "reject", 200)
        assert owner.workflow(plan)["status"] == "cancelled"
        owner.decide(task, "approve", 409)
        assert not (runtime.root / "started").exists()
        plan = owner.start(owner.ask(request))
        task = owner.propose_code(plan)
        owner.decide(task, "approve")
        done = owner.finished(task)
        owner.patch(done, "reject")
        owner.patch(done, "apply", 409)
        assert owner.workflow(plan)["status"] == "cancelled"
        assert target.read_bytes() == original


def test_restart_does_not_resume_or_reuse_approval(runtime):
    with runtime.boot() as owner:
        chat = owner.open_chat()
        request = "Inspect my project's pricing discount, propose a fix."
        plan = owner.start(owner.ask(request))
        task = owner.propose_code(plan)
        idle = _researched(owner)
    with runtime.boot() as owner:
        owner.chat = chat
        assert owner.workflow(idle)["status"] == "interrupted"
        assert owner.workflow(plan)["status"] in ("cancelled", "interrupted")
        owner.decide(task, "approve", 404)
        assert not (runtime.root / "started").exists()
        question = owner.ask("Continue the previous task.")
        assert question["status"] == "clarify" and len(question["candidates"]) == 2
        fresh = owner.ask("Continue the previous task.", previous_id=plan["id"])
        assert fresh["status"] == "preview"
        assert all(s["reference"] is None for s in fresh["steps"])
        # Evidence was in memory only, so public research needs a new approval.
        later = owner.ask("Use the research results from earlier.", previous_id=idle["id"], **CLOUD)
        assert later["steps"][0]["status"] == "pending" and "expired" in later["reason"]


def test_cancel_deadline_and_emergency_stop(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask(COMBINED, **CLOUD))
        assert owner.post(f"/workflows/{plan['id']}/cancel")["status"] == "cancelled"
        owner.handoff(plan, 409)
        late = owner.ask(COMBINED, **CLOUD)
        runtime.pass_time(minutes=21)
        owner.start(late, 409)
        waiting = owner.start(owner.ask(COMBINED, **CLOUD))
        owner.post("/system/emergency-stop", action="activate")
        assert owner.workflow(waiting)["status"] == "interrupted"
        assert owner.ask(COMBINED, **CLOUD)["status"] == "blocked"
        assert owner.start(owner.ask("Check system health."))["status"] == "completed"
        assert runtime.sent == []


def test_expired_session_cannot_plan_or_start(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        code = owner.post("/auth/pairings", 201)["code"]
        session = owner.http.post("/api/v1/auth/session", headers=BROWSER, json={"code": code})
        owner.headers = {**BROWSER, "Authorization": "Bearer " + session.json()["token"]}
        plan = owner.ask(COMBINED, **CLOUD)
        digest = owner.review(plan)["context_digest"]
        body = dict(
            revision=plan["revision"],
            conversation_revision=owner.revision(),
            profile_key=PROFILE,
            confirmed=True,
            review_digest=digest,
        )
        runtime.pass_time(minutes=16)
        owner.post(f"/workflows/{plan['id']}/planning", 401, **body)
        owner.start(plan, 401)
        assert runtime.sent == []


def test_recommendations_explain_and_never_select(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED)
        items = owner.get(f"/workflows/{plan['id']}/recommendations")
        planning = [i for i in items if i["target"] == "planning"]
        assert next(i for i in planning if i["recommended"])["profile_key"] == PROFILE
        assert all(i["reasons"] for i in items)
        coding = {i["provider"]: i for i in items if i["target"] == "code"}
        assert coding["codex"]["kind"] == "specialist" and coding["codex"]["recommended"]
        assert not coding["gemini_cli"]["eligible"]
        assert owner.workflow(plan)["provider"] is None and runtime.sent == []


def test_unavailable_specialist_is_explained_not_replaced(tmp_path, monkeypatch):
    with Runtime(tmp_path, monkeypatch, code=False).boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect my project's pricing discount, propose a fix."))
        view = owner.handoff(plan)
        assert not view["ready"] and "No commissioned coding specialist" in view["reason"]


def test_offline_fixture_cannot_plan(tmp_path, monkeypatch):
    runtime = Runtime(tmp_path, monkeypatch, live=False)
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED)
        owner.review(plan, 403)
        items = owner.get(f"/workflows/{plan['id']}/recommendations")
        assert not any(i["eligible"] for i in items if i["target"] == "planning")
        assert runtime.sent == []


@pytest.mark.parametrize("stop", ["cancel", "emergency"])
def test_planning_in_flight_can_be_stopped_once(runtime, stop):
    with runtime.boot() as owner, ThreadPoolExecutor(1) as pool:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        body = dict(
            revision=plan["revision"],
            conversation_revision=owner.revision(),
            profile_key=PROFILE,
            confirmed=True,
            review_digest=owner.review(plan)["context_digest"],
        )
        runtime.hold.set()
        path = f"/api/v1/workflows/{plan['id']}/planning"
        pending = pool.submit(owner.http.post, path, headers=owner.headers, json=body)
        limit = monotonic() + 10
        while not runtime.sent and monotonic() < limit:
            sleep(0.01)
        assert owner.workflow(plan)["planning"]["state"] == "running"
        owner.start(owner.workflow(plan), 409)
        if stop == "cancel":
            owner.post(f"/workflows/{plan['id']}/cancel")
        else:
            owner.post("/system/emergency-stop", action="activate")
        pending.result(15)
        runtime.hold.clear()
        after = owner.workflow(plan)
        assert after["status"] == ("cancelled" if stop == "cancel" else "interrupted")
        assert after["planning"]["state"] == "failed"
        assert [s["action"] for s in after["steps"]] == [s["action"] for s in plan["steps"]]
        assert len(runtime.sent) == 1
        # An interrupted paid request keeps its hold until billing is reconciled.
        assert "unconfirmed" in after["planning"]["detail"] or stop == "emergency"


def test_insufficient_budget_blocks_before_dispatch(runtime, monkeypatch):
    original = Services.status
    monkeypatch.setattr(
        Services,
        "status",
        lambda self: original(self).model_copy(update={"available_micro_usd": 1_000}),
    )
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        assert plan["status"] == "blocked" and "budget" in plan["reason"]
        owner.start(plan)
        question = "Research PEP 695 syntax and summarize with citations."
        assert "budget" in owner.ask(question, **CLOUD)["reason"]
        assert runtime.sent == []
