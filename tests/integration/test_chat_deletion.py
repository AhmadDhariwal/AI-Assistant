"""UI-01 chat deletion: reviewed, single-use, refused while busy, and gone after restart."""

import sqlite3
from uuid import UUID, uuid4

import pytest
from orchestration_fixture import COMBINED, PRICING, Runtime
from test_http_chat import BROWSER
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.planning import Workflow
from ai_assistant.api.services import Services
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.maintenance import backup_daily, restore_offline
from ai_assistant.storage.records import Conversation, TurnIntake

CLOUD = {"provider": "deepseek", "model": "deepseek-flash"}
SECRET = "Quartz-Heron"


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


def sign_in(owner):
    """The same requests from a paired browser session instead of the native token."""
    owner.native = owner.headers
    code = owner.post("/auth/pairings", 201)["code"]
    reply = owner.http.post("/api/v1/auth/session", headers=BROWSER, json={"code": code})
    assert reply.status_code == 200, reply.text
    owner.headers = {**BROWSER, "Authorization": "Bearer " + reply.json()["token"]}
    return owner


def review(owner, status=201, chat=None):
    return owner.post(f"/conversations/{chat or owner.chat}/deletion/review", status)


def delete(owner, approval, status=204, chat=None, **extra):
    body = {
        "approval_id": approval["approval_id"],
        "expected_revision": approval["revision"],
    } | extra
    reply = owner.http.post(
        f"/api/v1/conversations/{chat or owner.chat}/deletion", headers=owner.headers, json=body
    )
    assert reply.status_code == status, reply.text
    return reply.json() if reply.content else None


def rows(path, sql, *args):
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql, args).fetchall()
    finally:
        connection.close()


def tables(path):
    return [
        r[0]
        for r in rows(
            path, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def text_in(path, needle):
    """Every table and row that still contains the text."""
    return [
        table
        for table in tables(path)
        for row in rows(path, f'SELECT * FROM "{table}"')  # noqa: S608
        if any(needle in str(value) for value in row)
    ]


def money(path):
    known = [t for t in tables(path) if any(w in t for w in ("ledger", "usage", "reserv", "hold"))]
    assert known
    return {t: rows(path, f'SELECT * FROM "{t}"') for t in known}  # noqa: S608


def test_delete_removes_messages_and_text_but_keeps_costs_and_audit(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        plan = owner.ask(f"Research PEP 695 for {SECRET} and summarize with citations.", **CLOUD)
        plan = owner.start(plan)
        owner.research(plan)
        runtime.reply = lambda _: f"PEP 695 adds type parameters for {SECRET} [src-1]."
        owner.synthesize(plan)
        assert owner.workflow(plan)["status"] == "completed"
        services = runtime.services[-1]
        assert services._research_evidence
        assert "workflows" in text_in(runtime.path, SECRET)
        before, status = money(runtime.path), owner.get("/system/status")
        assert any(before.values())

        approval = review(owner)
        assert approval["revision"] == owner.revision()
        assert text_in(runtime.path, SECRET), "review deletes nothing"
        delete(owner, approval)

        assert text_in(runtime.path, SECRET) == []
        assert not services._research_evidence and not services._synthesis_consents
        assert not services._research_auths
        assert money(runtime.path) == before
        after = owner.get("/system/status")
        assert {k: v for k, v in after.items() if "micro_usd" in k} == {
            k: v for k, v in status.items() if "micro_usd" in k
        }
        assert owner.get("/conversations")["items"] == [] and owner.get("/workflows") == []
        for method, path in (
            ("GET", f"/conversations/{owner.chat}"),
            ("POST", f"/conversations/{owner.chat}/deletion/review"),
        ):
            assert owner.call(method, path, 404)["error"]["code"] == "CONVERSATION_DELETED"
        gone = owner.post(
            "/workflows", 404, conversation_id=owner.chat, objective="Hi", request_id=str(uuid4())
        )
        assert gone["error"]["code"] == "CONVERSATION_DELETED"
        owner.get(f"/workflows/{plan['id']}", 404)

        # The record stays valid, with its identifiers, costs and statuses.
        (snapshot,) = rows(runtime.path, "SELECT snapshot FROM workflows WHERE id = ?", plan["id"])[
            0
        ]
        kept = Workflow.model_validate_json(snapshot)
        assert kept.objective == "" and kept.status == "completed"
        assert [s.status for s in kept.steps] == ["completed", "completed"]
        assert all(not (s.instruction or s.result or s.output or s.evidence) for s in kept.steps)
        audit = rows(
            runtime.path,
            "SELECT event_code, evidence_refs FROM audit_events WHERE event_code LIKE "
            "'conversation_%' ORDER BY rowid",
        )
        assert [r[0] for r in audit] == ["conversation_delete_reviewed", "conversation_purged"]
        assert f"chat-deletion:{approval['approval_id']}" in audit[1][1]

    with runtime.boot() as owner:
        assert owner.get("/conversations")["items"] == [] and owner.get("/workflows") == []
        assert text_in(runtime.path, SECRET) == [] and money(runtime.path) == before


def test_approval_is_bound_single_use_and_short_lived(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        other = owner.open_chat()
        owner.open_chat()
        approval = review(owner)
        assert delete(owner, approval, 409, chat=other)["error"]["code"] == (
            "DELETION_APPROVAL_INVALID"
        )
        assert delete(owner, approval | {"approval_id": str(uuid4())}, 409)
        runtime.pass_time(seconds=120)
        assert "expired" in delete(owner, approval, 409)["error"]["message"]

        approval = review(owner)
        delete(owner, approval)
        assert delete(owner, approval, 404)["error"]["code"] == "CONVERSATION_DELETED"
        assert [c["id"] for c in owner.get("/conversations")["items"]] == [other]


def test_stale_revision_consumes_the_approval_and_deletes_nothing(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        approval = review(owner)
        assert delete(owner, approval, 409, expected_revision=approval["revision"] + 1)
        assert delete(owner, approval, 409)["error"]["code"] == "DELETION_APPROVAL_INVALID"

        approval = review(owner)
        renamed = owner.http.patch(
            f"/api/v1/conversations/{owner.chat}",
            headers=owner.headers,
            json={"title": "Renamed elsewhere", "expected_revision": approval["revision"]},
        )
        assert renamed.status_code == 200, renamed.text
        assert delete(owner, approval, 409)["error"]["code"] == "STALE_VERSION"
        assert owner.get(f"/conversations/{owner.chat}")["title"] == "Renamed elsewhere"
        delete(owner, review(owner))


def test_only_the_signed_in_browser_owner_can_delete(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        root = f"/api/v1/conversations/{owner.chat}/deletion"
        body = {k: review(owner)[k] for k in ("approval_id",)} | {"expected_revision": 1}
        for path, payload in ((root + "/review", {}), (root, body)):
            for headers, status in (
                (owner.native, 403),
                ({k: v for k, v in owner.headers.items() if k != "Authorization"}, 401),
                (owner.headers | {"Origin": "http://evil.example"}, 403),
                ({k: v for k, v in owner.headers.items() if k != "X-Assistant-Client"}, 403),
            ):
                reply = owner.http.post(path, headers=headers, json=payload)
                assert reply.status_code == status, (path, headers, reply.text)
        services = runtime.services[-1]
        foreign = Conversation(
            id=uuid4(),
            owner_id="someone-else",
            title="Theirs",
            created_at=runtime.now,
            updated_at=runtime.now,
        )
        ConversationRepository(services._database).create(foreign)
        assert review(owner, 404, chat=foreign.id)["error"]["code"] == "NOT_FOUND"
        assert delete(owner, {"approval_id": body["approval_id"], "revision": 1}, 404, foreign.id)
        assert owner.revision() == 1
        delete(owner, {"approval_id": body["approval_id"], "revision": 1})


def test_active_reply_blocks_review_and_delete(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        early = review(owner)
        chats = ConversationRepository(runtime.services[-1]._database)
        turn = chats.queue_turn(
            TurnIntake(
                conversation_id=UUID(owner.chat),
                owner_id="owner",
                request_key="held",
                expected_revision=1,
                content="Synthetic",
                received_at=runtime.now,
            )
        )
        refused = review(owner, 409)["error"]
        assert refused["code"] == "CHAT_BUSY" and "generating a reply" in refused["message"]
        assert delete(owner, early, 409)
        chats.save_turn(
            "owner",
            turn.model_copy(update={"state": "COMPLETED"}),
            expected_state="QUEUED",
            revision=2,
            at=runtime.now,
        )
        delete(owner, review(owner))


def test_waiting_workflow_coding_task_and_approvals_block_deletion(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        plan = owner.ask("Inspect my project's pricing discount, propose a fix.")
        early = review(owner)
        plan = owner.start(plan)
        assert plan["status"] == "waiting"

        def refused(word):
            error = review(owner, 409)["error"]
            assert error["code"] == "CHAT_BUSY" and word in error["message"], error

        refused("unfinished workflow")
        # The check runs again inside the deleting transaction.
        error = delete(owner, early, 409)["error"]
        assert error["code"] in ("CHAT_BUSY", "STALE_VERSION")
        task = owner.propose_code(plan)
        refused("pending approval")
        owner.decide(task, "approve")
        done = owner.finished(task)
        refused("pending approval")
        owner.patch(done, "reject")
        delete(owner, review(owner))
        # Coding history is a separate record that the dialog says is kept.
        kept = owner.get("/coding/tasks")
        assert [t["task_id"] for t in kept] == [task["task_id"]]
        assert (runtime.project / PRICING).is_file()


def test_running_coding_task_blocks_deletion(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        plan = owner.start(owner.ask("Inspect my project's pricing discount, propose a fix."))
        task = owner.propose_code(plan)
        connection = sqlite3.connect(runtime.path)
        with connection:
            changed = connection.execute(
                "UPDATE tasks SET status = 'RUNNING' WHERE id = ?", (task["task_id"],)
            ).rowcount
            connection.execute(
                "UPDATE approvals SET status = 'CONSUMED' WHERE task_id = ?", (task["task_id"],)
            )
        connection.close()
        assert changed == 1
        error = review(owner, 409)["error"]
        assert error["code"] == "CHAT_BUSY" and "coding task" in error["message"], error


def test_text_quoted_by_another_chat_is_removed(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        first = owner.chat
        plan = owner.start(owner.ask(f"Research PEP 695 {SECRET} and summarize it.", **CLOUD))
        assert plan["status"] == "waiting"
        owner.open_chat()
        listing = owner.start(owner.ask("What tasks are pending?"))
        assert SECRET in listing["steps"][0]["result"], listing
        owner.post(f"/workflows/{plan['id']}/cancel")
        delete(owner, review(owner, chat=first), chat=first)
        assert text_in(runtime.path, SECRET) == []
        view = owner.workflow(listing)
        assert "Workflow in a deleted chat" in view["steps"][0]["result"]


def test_unstarted_plan_does_not_block_and_is_closed(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        plan = owner.ask(COMBINED, **CLOUD)
        assert plan["status"] == "preview"
        delete(owner, review(owner))
        owner.post(f"/workflows/{plan['id']}/advance", 404, revision=plan["revision"])
        assert rows(runtime.path, "SELECT status FROM workflows") == [("cancelled",)]


def test_restoring_an_older_backup_does_not_bring_workflow_text_back(runtime):
    with runtime.boot() as owner:
        sign_in(owner)
        owner.open_chat()
        owner.ask(f"Research PEP 695 {SECRET} and summarize it.", **CLOUD)
        (runtime.path.parent / "backups").mkdir()
        backup = backup_daily(
            runtime.services[-1]._database, runtime.now, maintenance_ref="fixture-backup"
        )
        runtime.pass_time(minutes=1)
        delete(owner, review(owner))
    assert "workflows" in text_in(backup, SECRET), "existing backups are kept as they are"
    runtime.pass_time(minutes=1)
    restore_offline(runtime.path, runtime.root, backup, runtime.now, approval_ref="fixture-restore")
    Database(runtime.path, trusted_root=runtime.root).close()
    assert text_in(runtime.path, SECRET) == []
