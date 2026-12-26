"""C4: a repeated request has no second effect."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import test_research_synthesis as research
from orchestration_fixture import COMBINED, PRICING, PROFILE, Runtime, proposed
from test_chat_deletion import delete, review, rows, sign_in
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.services import Services
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.coding import history
from ai_assistant.coding.codex import CODEX_AGENT_ID
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator
from ai_assistant.storage.maintenance import backup_daily, restore_offline

CONFLICT = (409, "IDEMPOTENCY_CONFLICT")
CLOUD = {"provider": "deepseek", "model": "deepseek-flash"}


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    seen = []
    original = Services.__init__

    def keep(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    monkeypatch.setattr(Services, "__init__", keep)
    result = Runtime(tmp_path, monkeypatch)
    result.services = seen
    return result


def send(owner, path, key=None, **body):
    extra = {} if key is None else {"Idempotency-Key": key}
    return owner.http.post("/api/v1" + path, headers=owner.headers | extra, json=body)


def told(reply) -> tuple[int, str]:
    return reply.status_code, reply.json()["error"]["code"]


def at_once(count, work):
    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(lambda _: work(), range(count)))


def count(runtime, sql, *args) -> int:
    return rows(runtime.path, sql, *args)[0][0]


def chats(runtime) -> int:
    return count(runtime, "SELECT count(*) FROM conversations")


# POST /conversations


def test_repeated_new_chat_is_one_chat(runtime):
    with runtime.boot() as owner:
        first = send(owner, "/conversations", "new-1", title="Trip")
        assert first.status_code == 201
        for _ in range(3):
            again = send(owner, "/conversations", "new-1", title="Trip")
            assert again.status_code == 201
            assert again.json() == first.json()
        assert told(send(owner, "/conversations", "new-1", title="Other")) == CONFLICT
        assert told(send(owner, "/conversations", "new-1")) == CONFLICT
        other = send(owner, "/conversations", "new-2", title="Trip")
        assert other.json()["id"] != first.json()["id"]
        assert chats(runtime) == 2


def test_new_chat_without_a_key_works_as_before(runtime):
    with runtime.boot() as owner:
        ids = {send(owner, "/conversations", title="Trip").json()["id"] for _ in range(3)}
        assert len(ids) == 3
        for bad in ("", "with space", "x" * 129):
            assert told(send(owner, "/conversations", bad, title="x")) == (422, "INVALID_INPUT")
        assert chats(runtime) == 3


def test_twenty_new_chats_at_once_are_one_chat(runtime):
    with runtime.boot() as owner:
        replies = at_once(20, lambda: send(owner, "/conversations", "burst", title="Trip"))
        assert {r.status_code for r in replies} == {201}
        assert len({r.json()["id"] for r in replies}) == 1
        assert chats(runtime) == 1


def test_new_chat_repeat_after_a_restart(runtime):
    with runtime.boot() as owner:
        first = send(owner, "/conversations", "kept", title="Trip").json()
    with runtime.boot() as owner:
        assert send(owner, "/conversations", "kept", title="Trip").json() == first
        assert told(send(owner, "/conversations", "kept", title="Else")) == CONFLICT
        assert chats(runtime) == 1


def test_repeat_shows_the_chat_as_it_is_now(runtime):
    with runtime.boot() as owner:
        first = send(owner, "/conversations", "used", title="Trip").json()
        renamed = owner.http.patch(
            f"/api/v1/conversations/{first['id']}",
            headers=owner.headers,
            json={"title": "New name", "expected_revision": first["revision"]},
        )
        assert renamed.status_code == 200
        # The repeat still has the first content, so it is the same request.
        again = send(owner, "/conversations", "used", title="Trip")
        assert (again.status_code, again.json()) == (201, renamed.json())


def test_repeat_never_brings_a_deleted_chat_back(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.chat = send(owner, "/conversations", "gone", title="Trip").json()["id"]
        delete(owner, review(owner))
        gone = (404, "CONVERSATION_DELETED")
        assert told(send(owner, "/conversations", "gone", title="Trip")) == gone
        replies = at_once(20, lambda: send(owner, "/conversations", "gone", title="Trip"))
        assert {told(r) for r in replies} == {gone}
        # Other content must not tell whether the chat still exists, and creates nothing.
        assert send(owner, "/conversations", "gone", title="Else").status_code == 404
        assert owner.get("/conversations")["items"] == []
    with runtime.boot() as owner:
        assert told(send(owner, "/conversations", "gone", title="Trip")) == gone
        assert owner.get("/conversations")["items"] == []
        assert chats(runtime) == 1
        # The title is personal text. Deletion removes it, and the key record never had it.
        assert not [r for r in rows(runtime.path, "SELECT * FROM audit_events") if "Trip" in str(r)]


@pytest.mark.parametrize("in_backup", [True, False], ids=["older-copy", "newer-than-backup"])
def test_deleted_chat_stays_deleted_after_a_restore(runtime, in_backup):
    def backup():
        (runtime.path.parent / "backups").mkdir(exist_ok=True)
        return backup_daily(
            runtime.services[-1]._database, runtime.now, maintenance_ref="fixture-backup"
        )

    with runtime.boot() as owner:
        sign_in(owner)
        saved = None if in_backup else backup()
        owner.chat = send(owner, "/conversations", "gone", title="Trip").json()["id"]
        saved = saved or backup()
        delete(owner, review(owner))
    restore_offline(runtime.path, runtime.root, saved, runtime.now, approval_ref="fixture-restore")
    with runtime.boot() as owner:
        reply = send(owner, "/conversations", "gone", title="Trip")
        assert told(reply) == (404, "CONVERSATION_DELETED")
        assert owner.get("/conversations")["items"] == []


def test_key_belongs_to_one_owner(runtime):
    with runtime.boot():
        services = runtime.services[-1]
        mine = services.create_chat("owner", "Trip", key="same")
        other = services.create_chat("other", "Trip", key="same")
        assert mine.id != other.id


# POST /coding/tasks


def proposal(owner, **patch) -> dict:
    return {
        "agent_id": CODEX_AGENT_ID,
        "workspace_id": owner.get("/coding/agents")["workspaces"][0]["workspace_id"],
        "goal": "Fix the discount calculation",
        "target_paths": [PRICING],
        "verification_profile": "unittest",
        "requested_spend_cap_micro_usd": 50_000,
    } | patch


def proposals(runtime) -> tuple[int, int, int]:
    return tuple(
        count(runtime, sql)
        for sql in (
            "SELECT count(*) FROM tasks",
            "SELECT count(*) FROM approvals",
            "SELECT count(*) FROM audit_events WHERE event_code='coding_task_proposed'",
        )
    )


def test_repeated_coding_proposal_is_one_proposal(runtime):
    with runtime.boot() as owner:
        body = proposal(owner)
        first = send(owner, "/coding/tasks", "code-1", **body)
        assert first.status_code == 201, first.text
        again = send(owner, "/coding/tasks", "code-1", **body)
        assert again.status_code == 201
        for name in ("task_id", "execution_approval", "created_at", "events"):
            assert again.json()[name] == first.json()[name]
        for patch in (
            {"goal": "Another goal"},
            {"target_paths": ["test_pricing_calc.py"]},
            {"verification_profile": "none"},
            {"requested_spend_cap_micro_usd": 40_000},
        ):
            assert told(send(owner, "/coding/tasks", "code-1", **(body | patch))) == CONFLICT
        assert proposals(runtime) == (1, 1, 1)
        assert send(owner, "/coding/tasks", "code-2", **body).status_code == 201
        assert send(owner, "/coding/tasks", **body).status_code == 201
        assert send(owner, "/coding/tasks", **body).status_code == 201
        assert proposals(runtime) == (4, 4, 4)


def test_twenty_coding_proposals_at_once_are_one_proposal(runtime):
    with runtime.boot() as owner:
        body = proposal(owner)
        replies = at_once(20, lambda: send(owner, "/coding/tasks", "burst", **body))
        assert {r.status_code for r in replies} == {201}, [r.text for r in replies][:2]
        assert len({r.json()["task_id"] for r in replies}) == 1
        assert len({r.json()["execution_approval"]["approval_id"] for r in replies}) == 1
        assert proposals(runtime) == (1, 1, 1)


def test_coding_repeat_after_a_restart(runtime):
    with runtime.boot() as owner:
        body = proposal(owner)
        first = send(owner, "/coding/tasks", "kept", **body).json()
    with runtime.boot() as owner:
        again = send(owner, "/coding/tasks", "kept", **body)
        assert again.status_code == 201
        assert again.json()["task_id"] == first["task_id"]
        # The restart closed the proposal. The repeat says so and revives nothing.
        assert again.json()["status"] == "cancelled"
        assert again.json()["execution_approval"]["status"] == "REVOKED"
        assert told(send(owner, "/coding/tasks", "kept", **(body | {"goal": "New"}))) == CONFLICT
        assert proposals(runtime) == (1, 1, 1)


def test_coding_repeat_after_the_decision_starts_nothing(runtime):
    with runtime.boot() as owner:
        body = proposal(owner)
        task = send(owner, "/coding/tasks", "used", **body).json()
        owner.decide(task, "approve")
        assert owner.finished(task)["status"] == "ready_for_review"
        # The workspace or the budget may have changed since. A repeat does not look at them.
        (runtime.project / PRICING).write_text("changed = True\n", encoding="utf-8")
        again = send(owner, "/coding/tasks", "used", **body)
        assert (again.status_code, again.json()["task_id"]) == (201, task["task_id"])
        assert again.json()["status"] == "ready_for_review"
        assert count(runtime, "SELECT count(*) FROM tasks") == 1


def test_failed_coding_proposal_leaves_nothing_and_can_be_retried(runtime, monkeypatch):
    with runtime.boot() as owner:
        body = proposal(owner)
        real = history.save

        def broken(*_args, **_kwargs):
            raise sqlite3.OperationalError("disk I/O error")

        monkeypatch.setattr(history, "save", broken)
        assert send(owner, "/coding/tasks", "retry", **body).status_code >= 500
        assert proposals(runtime) == (0, 0, 0)
        monkeypatch.setattr(history, "save", real)
        assert send(owner, "/coding/tasks", "retry", **body).status_code == 201
        denied = proposal(owner, workspace_id="0" * 16)
        assert send(owner, "/coding/tasks", "denied", **denied).status_code == 403
        assert send(owner, "/coding/tasks", "denied", **body).status_code == 201
        assert proposals(runtime) == (2, 2, 2)


def test_key_of_a_planner_task_is_not_a_coding_proposal(runtime):
    with runtime.boot() as owner:
        task = send(owner, "/tasks", "shared", instruction="Synthetic")
        assert task.status_code == 202, task.text
        assert told(send(owner, "/coding/tasks", "shared", **proposal(owner))) == CONFLICT


def test_workflow_coding_step_repeat_returns_the_same_proposal(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect my project's pricing discount, propose a fix."))
        view = owner.handoff(plan)
        body = proposal(owner, goal=view["goal"], workspace_id=view["workspace_id"])
        path = f"/coding/tasks?workflow_id={plan['id']}"
        replies = at_once(20, lambda: send(owner, path, "step", **body))
        assert {r.status_code for r in replies} == {201}, {r.text[:200] for r in replies}
        (identifier,) = {r.json()["task_id"] for r in replies}
        current = owner.workflow(plan)
        assert current["status"] == "waiting"
        assert identifier in [s["reference"] for s in current["steps"]]
        # The same request outside this workflow, or in another one, is other content.
        assert told(send(owner, "/coding/tasks", "step", **body)) == CONFLICT
        other = f"/coding/tasks?workflow_id={uuid4()}"
        assert told(send(owner, other, "step", **body)) == CONFLICT
        assert proposals(runtime) == (1, 1, 1)


def test_workflow_repeat_links_a_proposal_whose_plan_was_not_saved(runtime, monkeypatch):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect my project's pricing discount, propose a fix."))
        view = owner.handoff(plan)
        body = proposal(owner, goal=view["goal"], workspace_id=view["workspace_id"])
        path = f"/coding/tasks?workflow_id={plan['id']}"
        real = WorkflowStore.save

        def broken(self, owner_id, item, event, **options):
            if event == "proposal":
                raise sqlite3.OperationalError("disk I/O error")
            return real(self, owner_id, item, event, **options)

        with monkeypatch.context() as patch:
            patch.setattr(WorkflowStore, "save", broken)
            assert send(owner, path, "step", **body).status_code == 503
        again = send(owner, path, "step", **body)
        assert again.status_code == 201
        current = owner.workflow(plan)
        assert current["status"] == "waiting"
        assert again.json()["task_id"] in [s["reference"] for s in current["steps"]]
        revision = current["revision"]
        assert send(owner, path, "step", **body).json()["task_id"] == again.json()["task_id"]
        assert owner.workflow(plan)["revision"] == revision  # Linked once only.
        assert proposals(runtime) == (1, 1, 1)


# POST /conversations/{id}/retrieve


def turns(runtime) -> int:
    return count(runtime, "SELECT count(*) FROM conversation_turns")


def lookup(owner, key, revision=1, **patch):
    body = {"query": "pricing discount", "expected_revision": revision} | patch
    return send(owner, f"/conversations/{owner.chat}/retrieve", key, **body)


def test_repeated_search_gives_the_first_result(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        first = lookup(owner, "find")
        assert first.status_code == 200, first.text
        revision = owner.revision()
        assert lookup(owner, "find").json() == first.json()
        for patch in ({"query": "other"}, {"max_results": 2}, {"subpath": "demo-pricing"}):
            assert told(lookup(owner, "find", **patch)) == CONFLICT
        assert (turns(runtime), owner.revision()) == (1, revision)
        # Without a key nothing changed: the revision check stops the repeat.
        assert lookup(owner, None).status_code == 409
        assert lookup(owner, None, revision).status_code == 200
        assert turns(runtime) == 2


def test_twenty_searches_at_once_are_one_search(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        replies = at_once(20, lambda: lookup(owner, "burst"))
        assert {r.status_code for r in replies} == {200}, {r.text[:200] for r in replies}
        assert len({r.text for r in replies}) == 1
        assert turns(runtime) == 1


def test_search_repeat_after_a_restart_does_no_second_search(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        assert lookup(owner, "find").status_code == 200
        chat, revision = owner.chat, owner.revision()
    with runtime.boot() as owner:
        owner.chat = chat
        # The citations were never stored, so the client reloads the chat instead.
        assert told(lookup(owner, "find")) == (409, "REQUEST_ALREADY_PROCESSED")
        assert told(lookup(owner, "find", query="other")) == CONFLICT
        assert (turns(runtime), owner.revision()) == (1, revision)


def test_refused_search_can_be_sent_again_with_its_key(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        assert lookup(owner, "find", 7).status_code == 409
        assert turns(runtime) == 0
        assert lookup(owner, "find").status_code == 200


def test_repeat_of_a_failed_search_does_not_promise_a_result(runtime, monkeypatch):
    async def broken(*_args, **_kwargs):
        raise RetrievalError("RETRIEVAL_UNAVAILABLE")

    with runtime.boot() as owner:
        owner.open_chat()
        with monkeypatch.context() as patch:
            patch.setattr(RetrievalOrchestrator, "answer", broken)
            assert lookup(owner, "find").status_code == 503
        again = lookup(owner, "find")
        assert told(again) == (409, "REQUEST_ALREADY_PROCESSED")
        assert "did not finish" in again.json()["error"]["message"]
        assert turns(runtime) == 1


def test_search_repeat_in_a_deleted_chat(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        assert lookup(owner, "find").status_code == 200
        services = runtime.services[-1]
        delete(owner, review(owner))
        assert told(lookup(owner, "find")) == (404, "CONVERSATION_DELETED")
        assert not services._retrievals  # The answer text is gone from memory too.


# POST /research/verify-account


@pytest.fixture
def usage(monkeypatch):
    """Counts the calls to the account endpoint and can make them fail."""
    calls = []
    make = research._make_tavily_factory

    def counted(**options):
        inner = make(**options)

        def factory(target):
            calls.append(target.url)
            if usage_state["broken"]:
                raise OSError("synthetic outage")
            return inner(target)

        return factory

    usage_state = {"broken": False}
    monkeypatch.setattr(research, "_make_tavily_factory", counted)
    return calls, usage_state


def test_repeated_account_check_makes_one_call(runtime, usage):
    calls, _ = usage
    with runtime.boot() as owner:
        replies = at_once(20, lambda: send(owner, "/research/verify-account", "check"))
        assert {r.status_code for r in replies} == {200}, {r.text for r in replies}
        assert len({r.text for r in replies}) == 1
        assert len(calls) == 1
        runtime.pass_time(seconds=5)
        assert send(owner, "/research/verify-account", "next").json() != replies[0].json()
        assert len(calls) == 2
        for _ in range(2):
            assert send(owner, "/research/verify-account").status_code == 200
        assert len(calls) == 4


def test_failed_account_check_is_not_remembered(runtime, usage):
    calls, state = usage
    with runtime.boot() as owner:
        state["broken"] = True
        assert send(owner, "/research/verify-account", "check").status_code >= 400
        state["broken"] = False
        assert send(owner, "/research/verify-account", "check").status_code == 200
        assert len(calls) == 2


# POST /workflows/{id}/evidence/refresh


def test_evidence_refresh_is_limited(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect my project's pricing discount, propose a fix."))
        path = f"/workflows/{plan['id']}/evidence/refresh"
        codes = [send(owner, path).status_code for _ in range(11)]
        assert codes == [200] * 10 + [429]
        refused = send(owner, path)
        assert told(refused) == (429, "RATE_LIMITED")
        assert int(refused.headers["retry-after"]) > 0
        runtime.pass_time(seconds=61)
        assert send(owner, path).status_code == 200


# One provider call and one reservation. These rows already had a key.


def reservations(runtime) -> int:
    (table,) = {
        r[0]
        for r in rows(runtime.path, "SELECT name FROM sqlite_master WHERE type='table'")
        if r[0] in {"provider_reservations", "budget_reservations", "ledger_reservations"}
    }
    return count(runtime, f"SELECT count(*) FROM {table}")  # noqa: S608


def test_twenty_messages_at_once_are_one_call_and_one_reservation(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        root = f"/conversations/{owner.chat}"
        ask = {"profile_key": PROFILE, "text": "Hello", "expected_revision": 1, "confirmed": True}
        grant = send(owner, root + "/consent", **ask).json()
        body = {
            "text": "Hello",
            "expected_revision": 1,
            "provider_profile": PROFILE,
            "consent_id": grant["consent_id"],
            "consent_digest": grant["context_digest"],
        }
        replies = at_once(20, lambda: send(owner, root + "/messages", "burst", **body))
        assert {r.status_code for r in replies} <= {200, 202}, {r.text for r in replies}
        assert len({r.json()["turn_id"] for r in replies}) == 1
        wait_for(lambda: owner.get(root)["messages"][-1]["role"] == "assistant")
        assert len(runtime.sent) == 1
        assert reservations(runtime) == 1


def test_repeated_planning_is_one_call(runtime):
    with runtime.boot() as owner:
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        runtime.reply = lambda _: proposed(("retrieve", "pricing discount", ()))
        review_digest = owner.review(plan)["context_digest"]
        body = {
            "revision": plan["revision"],
            "conversation_revision": owner.revision(),
            "profile_key": PROFILE,
            "confirmed": True,
            "review_digest": review_digest,
        }
        path = f"/workflows/{plan['id']}/planning"
        codes = sorted(r.status_code for r in at_once(20, lambda: send(owner, path, **body)))
        assert codes == [200] + [409] * 19
        assert len(runtime.sent) == 1
        assert reservations(runtime) == 1


def wait_for(check) -> None:
    import time

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    pytest.fail("The turn did not finish.")


def test_unsent_key_is_never_shown(runtime):
    """Keys are identifiers from a device. They do not belong in audit or error text."""
    with runtime.boot() as owner:
        owner.open_chat()
        key = "device-key-marker"
        send(owner, "/conversations", key, title="Trip")
        send(owner, "/coding/tasks", key, **proposal(owner))
        lookup(owner, key)
        reply = send(owner, "/conversations", key, title="Other")
        assert key not in reply.text
        for table in ("audit_events", "conversations", "conversation_turns"):
            assert key not in json.dumps(
                rows(runtime.path, f"SELECT * FROM {table}"),  # noqa: S608
                default=str,
            )


def test_missing_chat_is_still_not_found(runtime):
    with runtime.boot() as owner:
        owner.chat = str(uuid4())
        assert lookup(owner, "find").status_code == 404
