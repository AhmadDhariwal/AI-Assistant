"""Interpretation, dependency and model-proposal rules without storage or network."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ai_assistant.api.plan_contract import EditPlan, PlanRejected, accept, edit, prompt
from ai_assistant.api.planning import (
    Workflow,
    build_steps,
    classify,
    follow_up,
    needs_interpretation,
    settle,
    topic,
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)
COMPLEX = (
    "Inspect my project's authentication implementation, research the recommended approach, "
    "identify a defect, propose a fix and run the relevant tests."
)
CAPS = {"code": 50_000, "synthesize": 1_229}


def plan(actions=("retrieve", "research", "code"), allowed=None, **extra) -> Workflow:
    return Workflow(
        id=uuid4(),
        conversation_id=uuid4(),
        objective=COMPLEX,
        intent="multi_step",
        provider=None,
        model=None,
        workspace_id=None,
        steps=build_steps(list(actions)),
        created_at=NOW,
        updated_at=NOW,
        deadline=NOW + timedelta(minutes=20),
        generation=0,
        allowed=list(allowed or ("health", "tasks", "retrieve", "research", "synthesize", "code")),
        **extra,
    )


def step(action, depends_on=(), **extra):
    texts = {
        "retrieve": "authentication session",
        "research": "session fixation guidance",
        "synthesize": "Which approach is recommended?",
        "code": "Rotate the session identifier after sign-in",
    }
    return {
        "action": action,
        "purpose": f"Collect input for {action}",
        "instruction": texts.get(action, ""),
        "depends_on": list(depends_on),
        "evidence": [],
        "verification": "Owner reviews the outcome",
        **extra,
    }


def proposal(steps, **extra):
    return json.dumps(
        {
            "objective": "Improve authentication",
            "intent": "multi step",
            "capabilities": sorted({s["action"] for s in steps}),
            "steps": steps,
            **extra,
        }
    )


GOOD = [
    step("retrieve", evidence=["workspace"], specialist="local"),
    step("research", evidence=["public"], specialist="tavily"),
    step("synthesize", (0, 1), evidence=["workspace", "public"], specialist="model"),
    step("code", (0, 1, 2), specialist="codex", cost_micro_usd=50_000),
]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello", ["chat"]),
        ("How do I check system health in Linux?", ["chat"]),
        ("Explain PowerShell remoting", ["chat"]),
        ("Run PowerShell to delete temporary files", ["restricted"]),
        ("What is a repository?", ["chat"]),
        ("Fix this function: ```def f(): return x```", ["chat"]),
        ("Fix the grammar in this sentence", ["chat"]),
        ("Write a Python function that sorts a list", ["chat"]),
        ("What tasks are still pending?", ["tasks"]),
        ("How does sign-in work in my project?", ["retrieve"]),
        ("Inspect my project and do not research or change anything", ["retrieve"]),
        (COMPLEX, ["retrieve", "research", "code"]),
        ("Fix the pricing calculation error and show me the diff.", ["code"]),
    ],
)
def test_auto_interpretation(text, expected):
    assert classify(text)[1] == expected


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Continue the previous task.", "continue"),
        ("Explain what you changed.", "changes"),
        ("Run the remaining tests.", "tests"),
        ("Use the research results from earlier.", "evidence"),
        ("Review the proposed patch again.", "patch"),
        ("What tasks are still pending?", None),
        ("Explain what you changed your mind about in the essay outline", "changes"),
        ("Continue writing the story about dragons", None),
        ("Research how sessions work", None),
    ],
)
def test_follow_up_recognition(text, kind):
    assert follow_up(text) == kind


def test_topics_use_only_the_owner_words():
    assert topic(COMPLEX, "retrieve") == "authentication implementation"
    assert topic(COMPLEX, "research") == "authentication implementation recommended approach"
    assert needs_interpretation("Sort out why sign-in is unreliable")
    assert not needs_interpretation("Hello there, how are you")


def test_valid_proposal_gets_server_permissions():
    steps = accept(proposal(GOOD), plan(), step_caps=CAPS, workspaces=set())
    assert [s.action for s in steps] == ["retrieve", "research", "synthesize", "code"]
    assert steps[3].depends_on == [0, 1, 2]
    assert steps[3].permission == "Separate R3 execution and patch decisions"
    assert all(s.status == "pending" and s.reference is None and not s.evidence for s in steps)


def test_local_steps_run_first_with_remapped_dependencies():
    raw = proposal([step("research"), step("retrieve"), step("code", (0, 1))])
    steps = accept(raw, plan(), step_caps=CAPS, workspaces=set())
    assert [s.action for s in steps] == ["retrieve", "research", "code"]
    assert steps[2].depends_on == [0, 1]


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (proposal([step("powershell")]), "contract"),
        (proposal([step("retrieve", (0,))]), "cyclic"),
        (proposal([step("synthesize", (1,)), step("retrieve")]), "cyclic"),
        (proposal([step("retrieve", (-1,))]), "cyclic"),
        (proposal([step("retrieve"), step("code", (0, 0))]), "cyclic"),
        (proposal([step("retrieve")] * 7), "exceeds 6 steps"),
        (proposal([step("retrieve")] * 4), "repeats"),
        (proposal([step("code"), step("retrieve")]), "last"),
        (proposal([step("research"), step("code")]), "must depend"),
        (proposal([step("synthesize")]), "prerequisite"),
        (proposal([step("retrieve", instruction="")]), "needs an instruction"),
        (proposal([step("retrieve", instruction="x && del /q data")]), "command"),
        (proposal([step("code", instruction="Run `pip install jwt`")]), "command"),
        (proposal([step("code", instruction="Edit ..\\other\\app.py")]), "location"),
        (proposal([step("retrieve", purpose="Verified evidence: src-1 shows it")]), "evidence"),
        (proposal([step("research", instruction="see https://example.com")]), "evidence"),
        (proposal([step("retrieve", verification="hash " + "a" * 64)]), "evidence"),
        (proposal([step("retrieve"), step("code", (0,), evidence=["public"])]), "no prerequisite"),
        (proposal([step("retrieve", specialist="codex")]), "specialist"),
        (proposal([step("code", cost_micro_usd=50_001)]), "cost limit"),
        (proposal([step("retrieve", cost_micro_usd=1)]), "cost limit"),
        (proposal([step("retrieve")], deadline_minutes=21), "20-minute"),
        (proposal([step("retrieve")], workspace_id="deadbeefdeadbeef"), "workspace"),
        (proposal([step("retrieve")], capabilities=["code"]), "capabilities"),
        (proposal([step("retrieve")], approved=True), "contract"),
        (proposal([step("retrieve", status="completed")]), "contract"),
        (proposal([step("research", instruction="mail me at a.person@example.com")]), "personal"),
        ("Sure! Here is the plan.", "JSON"),
        (proposal([step("retrieve")])[:-20], "JSON"),
        ('{"steps":[],"steps":[]}', "repeats a field"),
    ],
)
def test_rejected_proposals(raw, reason):
    with pytest.raises(PlanRejected, match=reason):
        accept(raw, plan(), step_caps=CAPS, workspaces={"a" * 16})


def test_proposal_cannot_extend_the_request():
    with pytest.raises(PlanRejected, match="does not allow"):
        accept(
            proposal(GOOD),
            plan(("retrieve",), allowed=("health", "tasks", "retrieve")),
            step_caps=CAPS,
            workspaces=set(),
        )


def test_prompt_fits_the_smallest_reviewed_profile():
    assert len(json.dumps(prompt(plan())).encode()) + 200 <= 2048 - 256


def test_failure_blocks_dependents_and_keeps_independent_work():
    item = plan(("health", "retrieve", "research", "code"))
    item.steps[0].status = "completed"
    item.steps[1].status, item.steps[1].result = "failed", "No match."
    settle(item)
    assert [s.status for s in item.steps] == ["completed", "failed", "waiting", "blocked"]
    assert item.status == "waiting"
    item.steps[2].status = "completed"
    settle(item)
    assert item.status == "failed"
    assert item.reason.startswith("2 of 4 steps completed. retrieve did not complete: No match.")


def test_owner_edit_uses_the_same_rules():
    current = plan()
    body = {
        "revision": 0,
        "steps": [{"action": "retrieve", "instruction": "session cookie", "depends_on": []}],
    }
    assert edit(EditPlan(**body), current)[0].instruction == "session cookie"
    body["steps"].append({"action": "synthesize", "instruction": "Why?", "depends_on": []})
    with pytest.raises(PlanRejected):
        edit(EditPlan(**body), current)


def test_snapshots_from_earlier_releases_stay_readable():
    old = json.loads(plan().model_dump_json())
    for name in ("allowed", "planning", "candidates"):
        old.pop(name)
    old["planning_prompt"] = "Return only JSON"
    for item in old["steps"]:
        for name in set(item) - {
            "action",
            "depends_on",
            "status",
            "permission",
            "verification",
            "result",
            "reference",
        }:
            item.pop(name)
    assert Workflow.model_validate_json(json.dumps(old)).allowed == []


def test_prompt_specifies_json_array_evidence_and_fits_deepseek_wire_limit():
    item = plan(
        ("retrieve", "research"),
        allowed=("health", "tasks", "retrieve", "research", "synthesize"),
    ).model_copy(
        update={
            "objective": (
                "Inspect the demonstration project's documentation, identify its authentication "
                "approach, research an improvement and propose a verified implementation plan."
            )
        }
    )
    text = prompt(item)
    assert 'evidence (JSON array of "workspace","public","none"' in text
    assert "max 60 chars" in text
    assert "capabilities (JSON array: exactly the actions used)" in text
    assert "[] for health/tasks/retrieve" in text
    # Every graph rule that accept() enforces is stated, so a compliant reply is not rejected.
    assert "max 3 retrieve, 1 of each other" in text
    assert "synthesize depends on retrieve/research" in text
    assert "only what it or its dependencies collect" in text
    assert ("code is last, depends on all research/synthesize" in text) == ("code" in item.allowed)
    # The model cannot know these server-side values, and a guess is rejected.
    assert "workspace_id" not in text and "cost_micro_usd" not in text
    assert "Example: " in text
    wire_bytes = len(json.dumps(text, ensure_ascii=False).encode("utf-8"))
    assert wire_bytes + 200 <= 1792

    long_item = plan(
        ("retrieve", "research", "synthesize", "code"),
        allowed=("health", "tasks", "retrieve", "research", "synthesize", "code"),
    ).model_copy(
        update={
            "objective": (
                "Inspect my local demonstration repository authentication handlers and tests, "
                "research official Python session rotation guidance, synthesize a cited "
                "recommendation, and prepare a minimal verified coding patch for review."
            )
        }
    )
    long_text = prompt(long_item)
    long_wire = len(json.dumps(long_text, ensure_ascii=False).encode("utf-8"))
    assert long_wire + 200 <= 1792


@pytest.mark.parametrize(
    "allowed",
    [
        ("retrieve",),
        ("health", "tasks", "retrieve", "research", "synthesize"),
        ("health", "tasks", "retrieve", "research", "synthesize", "code"),
    ],
)
def test_prompt_embedded_example_is_valid_under_strict_contract(allowed):
    item = plan((allowed[0],), allowed=allowed)
    text = prompt(item)
    example = text.split("Example: ", 1)[1].split("\nObjective:", 1)[0]
    steps = accept(example, item, step_caps=CAPS, workspaces=set())
    assert len(steps) >= 1
    assert all(s.status == "pending" for s in steps)
    assert all(s.action in allowed for s in steps)


def test_p305e_rejected_deepseek_defects_stay_strictly_rejected():
    # Exact 4-defect replay from P3-05E live qualification (Item A):
    # intent > 60 chars, disallowed "code", string "evidence", local step depends_on=[0, 1].
    wf = plan(
        ("retrieve", "research"),
        allowed=("health", "tasks", "retrieve", "research", "synthesize"),
    )
    combined = json.dumps(
        {
            "objective": "Inspect authentication docs and propose plan",
            "intent": (
                "inspect project documentation identify authentication approach "
                "research improvement and propose verified implementation plan"
            ),
            "capabilities": ["retrieve", "research", "code"],
            "steps": [
                step("retrieve", evidence="workspace", depends_on=[0, 1]),
                step("research", evidence=["public"]),
                step("code", depends_on=[0, 1]),
            ],
        }
    )
    with pytest.raises(PlanRejected):
        accept(combined, wf, step_caps=CAPS, workspaces=set())

    # Each individual defect must also be rejected with zero silent repair.
    with pytest.raises(PlanRejected, match="contract"):
        accept(
            proposal([step("retrieve")], intent="a" * 61),
            wf,
            step_caps=CAPS,
            workspaces=set(),
        )
    with pytest.raises(PlanRejected, match="does not allow"):
        accept(
            proposal([step("retrieve"), step("code", (0,))]),
            wf,
            step_caps=CAPS,
            workspaces=set(),
        )
    with pytest.raises(PlanRejected, match="contract"):
        accept(
            proposal([step("retrieve", evidence="workspace")]),
            wf,
            step_caps=CAPS,
            workspaces=set(),
        )
    with pytest.raises(PlanRejected, match="cyclic"):
        accept(
            proposal([step("retrieve", depends_on=(0, 1))]),
            wf,
            step_caps=CAPS,
            workspaces=set(),
        )


def test_valid_plan_with_optional_fields_omitted_vs_present():
    wf = plan()
    minimal = json.dumps(
        {
            "objective": "Check auth",
            "intent": "inspect",
            "capabilities": ["retrieve"],
            "steps": [
                {
                    "action": "retrieve",
                    "purpose": "Read auth module",
                    "instruction": "auth login",
                    "depends_on": [],
                    "evidence": ["workspace"],
                    "verification": "Owner reviews files",
                }
            ],
        }
    )
    min_steps = accept(minimal, wf, step_caps=CAPS, workspaces=set())
    assert len(min_steps) == 1
    assert min_steps[0].status == "pending"

    full = json.dumps(
        {
            "objective": "Check auth",
            "intent": "inspect",
            "capabilities": ["retrieve"],
            "deadline_minutes": 15,
            "steps": [
                {
                    "action": "retrieve",
                    "purpose": "Read auth module",
                    "instruction": "auth login",
                    "depends_on": [],
                    "evidence": ["workspace"],
                    "specialist": "local",
                    "cost_micro_usd": 0,
                    "verification": "Owner reviews files",
                }
            ],
        }
    )
    full_steps = accept(full, wf, step_caps=CAPS, workspaces=set())
    assert len(full_steps) == 1
    assert full_steps[0].status == "pending"
