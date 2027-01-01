"""Offline APP-01/02, ROUTE-01, and Phase 1 Git policy boundary tests."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import PureWindowsPath
from uuid import uuid4

import pytest

from ai_assistant.api.errors import PublicError
from ai_assistant.api.schemas import ApprovalDecision
from ai_assistant.api.services import ApprovalControls
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.contracts import ModelRequest, ToolProposal
from ai_assistant.llm.routing import route
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Attempt, Step, Task
from ai_assistant.storage.repositories import TaskRepository
from ai_assistant.tools.approvals import ApprovalManager, audit_candidate_outcome, read_snapshot
from ai_assistant.tools.git_status import GitObservation, GitResult, GitStatus
from ai_assistant.tools.policy import Permission, Policy, Scope, digest
from ai_assistant.tools.registry import Denied, ReadArgs, TextResult, Tool, ToolRegistry

NOW = datetime(2026, 12, 7, tzinfo=UTC)


@pytest.fixture
def approval_case():
    with Database.open() as db:
        repository = TaskRepository(db)
        task = Task(
            id=uuid4(),
            owner_id="owner",
            instruction="Synthetic review",
            request_hash="fixture",
            status="AWAITING_APPROVAL",
            deadline=NOW + timedelta(hours=2),
            created_at=NOW,
            updated_at=NOW,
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
        repository.write(lambda records: (records.create_task(task), records.create_step(step)))
        scope = Scope(boundary="workspace", root_identity="a" * 64, target_identity="b" * 64)
        grant = Permission(
            owner=task.owner_id,
            task=task.id,
            step=step.id,
            step_version=step.version,
            tool_id=step.tool_id,
            tool_version=step.tool_version,
            scope=scope,
            arguments_digest=digest(step.arguments),
            expires_at=NOW + timedelta(hours=1),
        )
        # Synthetic R3 fixture only. The production registry keeps all scoped candidates disabled.
        policy = Policy(
            ToolRegistry(
                (
                    Tool(
                        "review_fixture",
                        ReadArgs,
                        TextResult,
                        "R3",
                        "workspace",
                        256,
                        1,
                        enabled=True,
                    ),
                )
            )
        )
        evidence = [scope, grant]
        manager = ApprovalManager(repository, policy, evidence=lambda *_: tuple(evidence))
        yield repository, task, step, manager, evidence


def _request(case):
    _, task, step, manager, _ = case
    return manager.request(task.owner_id, task.id, task.version, step.id, step.version, NOW)


def _decide(case, approval, decision="approve", at=NOW):
    return case[3].decide(
        "owner", approval.id, approval.step_version, approval.fingerprint, decision, at
    )


def _consume(case, approval, attempt_id, *, now=NOW, task_version=2):
    repositories, _, step, manager, _ = case
    attempt = Attempt(
        id=attempt_id,
        step_id=step.id,
        approval_id=approval.id,
        fingerprint=approval.fingerprint,
        created_at=now,
        updated_at=now,
        attempt_no=1,
    )
    return repositories.write(
        lambda records: manager.consume_in(
            records, attempt=attempt, owner="owner", task_version=task_version, at=now
        )
    )


def test_app01_exact_preview_version_and_one_atomic_consumption(approval_case):
    repository, task, step, manager, _ = approval_case
    pending = _request(approval_case)
    snapshot = read_snapshot(pending)
    assert snapshot.arguments == step.arguments and snapshot.owner_id == task.owner_id
    assert snapshot.task_version == task.version and snapshot.step_version == step.version
    assert snapshot.scope == approval_case[4][0] and len(snapshot.fingerprint()) == 64
    for version, fingerprint in ((2, pending.fingerprint), (1, "0" * 64)):
        with pytest.raises(Denied, match="APPROVAL_CONFLICT"):
            manager.decide("owner", pending.id, version, fingerprint, "approve", NOW)
    with pytest.raises(Denied, match="APPROVAL_NOT_FOUND"):
        manager.decide("different-owner", pending.id, 1, pending.fingerprint, "approve", NOW)
    approved = _decide(approval_case, pending)
    assert approved.status == "APPROVED" and approved.consumed_at is None
    assert repository.read(lambda rows: rows.task(task.id)).status == "READY"

    def claim():
        try:
            _consume(approval_case, approved, uuid4())
            return True
        except Denied:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: claim(), range(2))) == [False, True]
    attempts = repository.read(lambda rows: rows.open_attempts(task.id))
    assert len(attempts) == 1
    assert repository.read(lambda rows: rows.approval(approved.id)).status == "CONSUMED"
    with pytest.raises(Denied, match="APPROVAL_CONFLICT"):
        _decide(approval_case, pending)


def test_app01_rolls_back_intent_consumption_and_audits_only_ids(approval_case):
    repository, task, step, manager, _ = approval_case
    approved = _decide(approval_case, _request(approval_case))
    attempt = Attempt(
        id=uuid4(),
        step_id=step.id,
        approval_id=approved.id,
        fingerprint=approved.fingerprint,
        created_at=NOW,
        updated_at=NOW,
        attempt_no=1,
    )

    def abort(records):
        manager.consume_in(records, attempt=attempt, owner="owner", task_version=2, at=NOW)
        raise RuntimeError("synthetic rollback")

    with pytest.raises(RuntimeError, match="rollback"):
        repository.write(abort)
    assert repository.read(lambda rows: rows.approval(approved.id)).status == "APPROVED"
    assert repository.read(lambda rows: rows.attempt(attempt.id)) is None
    _consume(approval_case, approved, attempt.id)
    with pytest.raises(Denied, match="VERIFICATION_EVIDENCE_REQUIRED"):
        repository.write(
            lambda rows: audit_candidate_outcome(
                rows, task.id, step.id, attempt.id, NOW, "verified"
            )
        )
    repository.write(
        lambda rows: rows.save_attempt(attempt.model_copy(update={"phase": "RESULT"}), "INTENT")
    )
    repository.write(
        lambda rows: audit_candidate_outcome(rows, task.id, step.id, attempt.id, NOW, "verified")
    )
    audit = repository.read(lambda rows: rows.audit(task.id))
    assert audit[-1].event_code == "TOOL_VERIFIED"
    assert all("public.txt" not in entry.model_dump_json() for entry in audit)


@pytest.mark.parametrize("stage", ("pending", "approved"))
def test_app02_exact_expiry_removes_actionability(approval_case, stage):
    repository, task, _, manager, _ = approval_case
    approval = _request(approval_case)
    if stage == "approved":
        approval = _decide(approval_case, approval)
        with pytest.raises(Denied, match="APPROVAL_EXPIRED"):
            _consume(approval_case, approval, uuid4(), now=approval.expires_at)
    assert manager.list("owner", "PENDING", None, 10, 0, approval.expires_at) == ([], 0)
    with pytest.raises(Denied, match="APPROVAL_EXPIRED"):
        _decide(approval_case, approval, at=approval.expires_at)
    assert repository.read(lambda rows: rows.approval(approval.id)).status == "EXPIRED"
    assert repository.read(lambda rows: rows.task(task.id)).status == "BLOCKED"


@pytest.mark.parametrize("drift", ("arguments", "target", "version", "cancel", "reject", "stopped"))
def test_app02_revocation_and_stop_order(approval_case, drift):
    repository, task, step, manager, evidence = approval_case
    approval = _request(approval_case)
    if drift == "cancel":
        TaskManager(repository).request_cancel("owner", task.id, NOW)
    elif drift == "arguments":
        repository.write(
            lambda records: records.save_step(
                step.model_copy(update={"version": 2, "arguments": {"path": "other.txt"}}), 1
            )
        )
    elif drift == "version":
        repository.write(
            lambda records: records.save_task(task.model_copy(update={"version": 2}), 1)
        )
    elif drift == "target":
        evidence[0] = evidence[0].model_copy(update={"target_identity": "d" * 64})
    elif drift in {"reject", "stopped"}:
        if drift == "stopped":

            def stop(records):
                current = records.controls()
                records.save_controls(
                    current.model_copy(
                        update={
                            "generation": current.generation + 1,
                            "stop_latched": True,
                        }
                    ),
                    current.generation,
                )

            repository.write(stop)
            with pytest.raises(Denied, match="STOP_ACTIVE"):
                _decide(approval_case, approval)
        assert _decide(approval_case, approval, "reject").status == "REJECTED"
    with pytest.raises(Denied, match="APPROVAL_CONFLICT"):
        _decide(approval_case, approval)
    expected = "REJECTED" if drift in {"reject", "stopped"} else "REVOKED"
    assert repository.read(lambda records: records.approval(approval.id)).status == expected


def test_route01_direct_or_model_payload_has_no_authority(approval_case):
    _, task, step, _, _ = approval_case
    request = ModelRequest(owner="owner", subject=task.id, purpose="planning", messages=())
    direct = ToolProposal(
        name="scoped_fs_write", call_id="sample", arguments={"path": "fixture.txt"}
    )
    proposal = route(request, exact_skills=(direct,)).skill
    policy = Policy()
    assert proposal is direct
    for name, risk, args, code in (
        (direct.name, "R2", direct.arguments, "UNKNOWN_TOOL"),
        ("scoped_fs_read", "R1", {"path": "a.txt"}, "CAPABILITY_DISABLED"),
        ("scoped_git_diff_names", "R3", {}, "CAPABILITY_DISABLED"),
        ("system_health", "R0", {"allow": True}, "TOOL_ARGUMENTS_INVALID"),
        ("system_health", "R4", {}, "TASK_SCOPE_DENIED"),
        ("system_health", "R0", {}, "POLICY_ALLOWED"),
    ):
        candidate = step.model_copy(update={"tool_id": name, "risk": risk, "arguments": args})
        assert policy.evaluate(task, candidate, owner="owner", now=NOW, stopped=False).code == code
    health = step.model_copy(update={"tool_id": "system_health", "risk": "R0", "arguments": {}})
    assert policy.evaluate(task, health, owner="other", now=NOW, stopped=False).result == "deny"
    assert policy.evaluate(task, health, owner="owner", now=NOW, stopped=True).result == "deny"


class GitFixture:
    def __init__(self, profile):
        worktree = profile.workspace / "demo-project"
        self.observation = GitObservation(
            worktree,
            worktree / ".git",
            worktree / ".git",
            profile.executable,
            "[core]\nrepositoryformatversion = 0\nignorecase = true\n",
            "a" * 64,
            False,
        )
        self.result = GitResult(0, b"?? note.txt\n", False, False, False)
        self.isolated = True
        self.mutate = False
        self.calls = []

    def attest_read_only_offline(self):
        return self.isolated

    def inspect(self):
        return self.observation

    def run(self, plan):
        self.calls.append(plan)
        if self.mutate:
            self.observation = replace(self.observation, state_digest="b" * 64)
        return self.result


def _git_profile():
    return GitStatus(
        *map(
            PureWindowsPath,
            (
                "C:/fixture/root",
                "C:/fixture/trusted/git.exe",
                "C:/fixture/trusted/empty",
                "C:/Windows",
            ),
        )
    )


def test_http_approval_service_projects_exact_review_and_maps_staleness(approval_case, monkeypatch):
    repository, task, _, manager, _ = approval_case
    pending = _request(approval_case)
    controls = ApprovalControls(repository, lambda: NOW)
    monkeypatch.setattr(controls, "_manager", manager)
    page = controls.approvals("owner", "PENDING", task.id, 50, 0)
    assert page.total == 1
    preview = page.items[0]
    assert preview.fingerprint == pending.fingerprint
    assert preview.reviewed_args["path"] == "public.txt"
    assert preview.reviewed_args["scope"] == read_snapshot(pending).scope.model_dump(mode="json")
    decision = ApprovalDecision(
        decision="approve", fingerprint=preview.fingerprint, expected_version=preview.version
    )
    assert controls.decision("owner", preview.approval_id, decision).status == "APPROVED"
    with pytest.raises(PublicError) as error:
        controls.decision("owner", preview.approval_id, decision)
    assert error.value.status == 409


def test_sec_ws02_mocked_fixed_status_checks_index_and_has_no_diff_authority():
    profile = _git_profile()
    with pytest.raises(Denied, match="GIT_ISOLATION_REQUIRED"):
        profile.status()
    broker = GitFixture(profile)
    result = profile.status(broker)
    assert result.trust == "untrusted" and result.text == "?? note.txt\n"
    plan = broker.calls[0]
    assert plan.command[-3:] == ("status", "--porcelain=v1", "--ignore-submodules=all")
    assert plan.cwd == broker.observation.worktree
    assert dict(plan.environment)["GIT_OPTIONAL_LOCKS"] == "0"
    assert dict(plan.environment)["GIT_ALLOW_PROTOCOL"] == ""
    assert not {
        "PATH",
        "GIT_INDEX_FILE",
        "GIT_CONFIG_COUNT",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    } & (set(dict(plan.environment)))


@pytest.mark.parametrize(
    "scenario", ("parent", "common", "include", "alternate", "exec", "unisolated")
)
def test_sec_ws11_preflight_denies_untrusted_repo_metadata_without_launch(scenario):
    profile = _git_profile()
    broker = GitFixture(profile)
    updates = {
        "parent": {"worktree": profile.workspace},
        "common": {"common_dir": profile.workspace},
        "include": {"config": "[include]\npath = ../other\n"},
        "alternate": {"has_redirects_or_filters": True},
        "exec": {"executable": PureWindowsPath("C:/x/git.exe")},
    }
    if scenario == "unisolated":
        broker.isolated = False
    else:
        broker.observation = replace(broker.observation, **updates[scenario])
    with pytest.raises(Denied, match="GIT_"):
        profile.status(broker)
    assert broker.calls == []


@pytest.mark.parametrize("scenario", ("changed", "writes", "timeout", "credential"))
def test_sec_ws14_git_verifies_observations_and_never_returns_unsafe_output(scenario):
    profile = _git_profile()
    broker = GitFixture(profile)
    if scenario == "changed":
        broker.mutate = True
    elif scenario == "writes":
        broker.result = replace(broker.result, write_or_network_observed=True)
    elif scenario == "timeout":
        broker.result = replace(broker.result, timed_out=True)
    else:
        broker.result = replace(broker.result, output=b"?? .env.fixture\n")
    with pytest.raises(Denied):
        profile.status(broker)
    assert len(broker.calls) == 1
