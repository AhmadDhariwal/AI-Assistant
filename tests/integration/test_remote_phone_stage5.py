"""Rehearsal of the Stage 5 steps of the owner's live test. The phone, Tailscale, the service
account and the owner's answers are SIMULATED, and so is everything that Stage 5 calls. Nothing here
is a real-phone result."""

import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
from remote_fixture import LOGIN
from test_remote_phone_qual import (
    INVENTED,
    LAPTOP_PART,
    PAGES,
    PHONE,
    ROOT,
    Rehearsal,
    free_ports,  # noqa: F401
    names_missing_on_the_pages,
    qual,
)

from ai_assistant.remote import host
from ai_assistant.remote.constants import GATEWAY_PORT
from ai_assistant.remote.permissions import BY_NAME, needs_confirmation

APP = ROOT / "frontend/src/app"
PAGES_5 = [
    *PAGES,
    *(p for p in (ROOT / "frontend/src/phone/work").glob("*.ts") if ".spec." not in p.name),
    *(p for p in (APP / "features").rglob("coding*") if p.suffix in (".html", ".ts")),
    *APP.rglob("app-shell.component.ts"),
]
# As in work-client.ts: the laptop asks for a key, so that an action never counts twice.
KEYED = {"tasks.create", "coding.create", "chats.retrieve", "research.verify_account"}
INVENTED_5 = INVENTED | {
    qual.SUMMARY_TEXT,
    qual.CHANGED_STEP,
    "Fix the discount",
    "Second change",
    "Second change, try 2",
    "Run to stop",
    "Last run",
}


@pytest.fixture(autouse=True)
def quick_owner(monkeypatch) -> None:
    """The software phone answers at once. A step that hangs must not hang for 15 minutes."""
    monkeypatch.setattr(qual, "OWNER_SECONDS", 60)


class Item:
    """Counts what the limit of ten writes a minute counts."""

    def __init__(self, real) -> None:
        self.real, self.writes = real, 0

    def __getattr__(self, name: str):
        return getattr(self.real, name)

    async def http(self, method: str, path: str, body: object = None, **headers: str):
        name = path.rpartition("/")[2]
        known = BY_NAME.get(name)
        own = name.startswith(("remote.pair", "remote.sign_in")) or name == "system.stop"
        self.writes += known is not None and not known.read and not own
        return await self.real.http(method, path, body, **headers)


class Stage5(Rehearsal):
    cloud_reply = 12
    coding_seconds = 4
    long_run = 200
    many = False  # The real limits. A test that repeats everything turns them off.

    def __init__(
        self,
        place: Path,
        answers: dict[str, list[int]] | None = None,
        parts: tuple[str, ...] = qual.STAGE_5_PARTS,
    ) -> None:
        super().__init__(place, answers, 5)
        self.parts = parts
        self.patch = (
            f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); import "
            f"rehearsal_core; rehearsal_core.install_production({str(place)!r}, 5, True, "
            f"{self.many}); "
        )
        if self.many:
            self.minute = 0
        self.item = self.phone.item = Item(self.phone.item)
        self.counted, self.audited, self.dialogs = 0, [], []

    def choose(self, question: str, options: list[str]) -> int:
        if "turn flight mode ON" in question and self.lost_text == "Second change":
            self.questions.append(question)
            return 2  # Too slow the first time.
        return super().choose(question, options)

    def wrote(self, writes: int) -> None:
        """The number in the test must never be lower than what the phone really sends."""
        sent, self.counted = self.item.writes - self.counted, self.item.writes
        assert sent <= writes, (sent, writes)
        super().wrote(writes)

    def old_keys(self) -> str:
        if not self.many:
            time.sleep(self.minute)  # The laptop has just sent 66 requests of its own.
        return super().old_keys()

    def close(self) -> None:
        try:
            self.audited = self.rows("SELECT event_code FROM audit_entries")
        except (OSError, sqlite3.Error):
            pass
        super().close()

    # What the page sends.

    async def do_it(self, operation: str, body=None, *, token=None, key=None, **params):
        """One tap: with a fingerprint if the operation needs one."""
        if token is None and needs_confirmation(BY_NAME[operation], body):
            token = await self.scan(operation, body, **params)
        if operation in KEYED:
            key = key or uuid4().hex
        return await self.good(
            self.phone.act(operation, body, params=params, idempotency_key=key, confirmation=token)
        )

    async def scan(self, operation: str, body, **params) -> str:
        return (await self.good(self.phone.confirm(operation, params, body)))["confirmation"]

    async def read(self, operation: str, **params):
        return await self.good(self.phone.read(operation, **params))

    async def revision(self) -> int:
        return (await self.read("chats.read", conversation_id=self.open_chat))["revision"]

    async def do_cloud_and_stop(self) -> None:
        turn = await self.do_cloud()
        self.follow(turn, b"word 2 ")
        params = {"conversation_id": self.open_chat}
        await self.good(self.phone.act("chats.stop", {"turn_id": turn}, params=params))

    async def need_chat(self) -> None:
        if not self.open_chat:  # Only if the test runs without the step before it.
            await self.create()
            self.item.writes -= 1

    async def approve_search(self) -> tuple[dict, str]:
        await self.need_chat()
        asked = {
            "query": "PEP 695",
            "expected_revision": await self.revision(),
            "allowed_domains": ["peps.python.org"],
            "allowed_origins": ["https://peps.python.org"],
            "max_search_results": 3,
            "max_pages_to_fetch": 1,
            "max_https_requests": 2,
            "confirmed": True,
        }
        where = {"conversation_id": self.open_chat}
        token = await self.scan("research.authorize", asked, **where)
        grant = await self.do_it("research.authorize", asked, token=token, **where)
        run = {k: v for k, v in asked.items() if k not in ("max_https_requests", "confirmed")}
        return run | {k: grant[k] for k in ("approval_ref", "binding_digest")}, token

    async def do_search(self) -> None:
        account = await self.do_it("research.verify_account", {})
        assert account["verified"] and account["free_tier_eligible"]
        body, token = await self.approve_search()
        self.found = await self.do_it(
            "research.run", body, token=token, conversation_id=self.open_chat
        )
        assert self.found["citations"]

    async def do_summary(self) -> None:
        where = {"conversation_id": self.open_chat}
        (model,) = (await self.read("remote.models"))["models"]
        chosen = {
            "evidence_id": self.found["evidence_id"],
            "profile_key": model["profile_key"],
            "question": "PEP 695",
        }
        picked = await self.do_it("research.select", chosen, **where)
        sources = {
            "evidence_id": self.found["evidence_id"],
            "citation_ids": picked["citation_ids"],
            "question": "PEP 695",
            "expected_revision": await self.revision(),
        }
        self.price = model["max_reservation_micro_usd"]
        asked = sources | {
            "profile_key": model["profile_key"],
            "confirmed": True,
            "max_reservation_micro_usd": self.price,
        }
        token = await self.scan("research.consent", asked, **where)
        grant = await self.do_it("research.consent", asked, token=token, **where)
        body = sources | {
            "provider_profile": model["profile_key"],
            "consent_id": grant["consent_id"],
            "synthesis_digest": grant["synthesis_digest"],
        }
        reply = await self.do_it("research.synthesize", body, token=token, **where)
        assert reply["status"] == "answered"

    async def do_approve_a_search_only(self) -> None:
        await self.approve_search()

    async def start_task(self, text: str) -> str:
        body = {"instruction": text, "routing_profile": "offline"}
        return (await self.do_it("tasks.create", body))["task_id"]

    async def do_two_steps(self) -> None:
        await self.start_task("Two steps")

    async def review(self, text: str) -> tuple[dict, dict]:
        task = await self.start_task(text)
        for _ in range(100):
            detail = await self.read("tasks.read", task_id=task)
            if detail["pending_approval_ids"]:
                break
            await asyncio.sleep(0.2)
        asked = {"task_id": task, "status": "PENDING", "limit": 20, "offset": 0}
        (item,) = (await self.read("approvals.list", **asked))["items"]
        ids = {"task_id": task, "expected_version": item["version"]}
        return item, ids

    @staticmethod
    def yes(item: dict, ids: dict) -> dict:
        assert json.loads(item["review"])
        given = {k: item[k] for k in ("fingerprint", "review_digest")}
        return ids | {"decision": "approve"} | given

    async def do_approve_a_task(self) -> None:
        item, ids = await self.review("Lamp one")
        where = {"approval_id": item["approval_id"]}
        await self.do_it("approvals.decide", self.yes(item, ids), **where)

    async def do_reject_a_task(self) -> None:
        item, ids = await self.review("Lamp two")
        where = {"approval_id": item["approval_id"]}
        await self.do_it("approvals.decide", ids | {"decision": "reject"}, **where)

    async def do_read_an_approval(self) -> None:
        self.shown = await self.review("Lamp three")

    async def do_approve_too_late(self) -> None:
        item, ids = self.shown
        body, where = self.yes(item, ids), {"approval_id": item["approval_id"]}
        status, reply = await self.phone.confirm("approvals.decide", where, body)
        if status == 200:
            status, reply = await self.phone.act(
                "approvals.decide", body, params=where, confirmation=reply["confirmation"]
            )
        assert reply["error"]["code"] in ("APPROVAL_UNAVAILABLE", "NOT_FOUND"), reply

    async def proposal(self, goal: str) -> dict:
        space = (await self.read("coding.agents"))["workspaces"][0]["workspace_id"]
        return {
            "agent_id": "codex",
            "workspace_id": space,
            "goal": goal,
            "target_paths": [qual.CODE_FILE],
            "verification_profile": "unittest",
            "requested_spend_cap_micro_usd": 50_000,
        }

    async def do_coding(self) -> None:
        body = await self.proposal("Fix the discount")
        made = await self.do_it("coding.create", body)
        where = {"task_id": made["task_id"]}
        task = await self.read("coding.read", **where)
        asked = task["approval"]
        given = {k: asked[k] for k in ("approval_id", "fingerprint", "review_digest")}
        given |= {"decision": "approve", "expected_version": asked["version"]}
        await self.do_it("coding.approve", given, **where)
        while (task := await self.read("coding.read", **where))["status"] == "running":
            await asyncio.sleep(0.5)
        assert task["status"] == "ready_for_review", task
        self.on_phone = task["changes"]

    def shown_change(self) -> list[str]:
        """The change on the phone is the change on the laptop."""
        lines = super().shown_change()
        (change,) = self.on_phone
        assert all(line in change["unified_diff"].splitlines() for line in lines)
        assert any(self.number in line for line in lines) and len(lines) > 2
        return lines

    def laptop(self, path: str) -> None:
        task = self.api("GET", f"/coding/tasks/{self.change}")
        body = {}
        if path == "apply":
            approval = task["apply_approval"]
            body = {
                "approval_id": approval["approval_id"],
                "fingerprint": approval["fingerprint"],
                "decision": "apply",
            }
        self.api("POST", f"/coding/tasks/{self.change}/{path}", body)

    async def do_apply(self) -> None:
        """SIMULATED: the buttons of the Studio window are tested in a browser below."""
        self.laptop("apply")

    async def do_roll_back(self) -> None:
        self.laptop("rollback")

    async def do_plan(self) -> None:
        await self.need_chat()
        chat = (await self.read("chats.list", limit=20, offset=0))["items"][0]["id"]
        plan = await self.do_it(
            "workflows.create",
            {"request_id": str(uuid4()), "conversation_id": chat, "objective": qual.OBJECTIVE},
        )
        here = {"identifier": plan["id"]}
        steps = [
            {
                "action": step["action"],
                "instruction": qual.CHANGED_STEP
                if step["action"] == "retrieve"
                else step["instruction"],
                "depends_on": step["depends_on"],
            }
            for step in plan["steps"]
        ]
        plan = await self.do_it(
            "workflows.edit", {"revision": plan["revision"], "steps": steps}, **here
        )
        plan = await self.do_it("workflows.advance", {"revision": plan["revision"]}, **here)
        assert plan["status"] == "waiting", plan
        await self.do_it("workflows.cancel", {}, **here)

    async def do_propose_in_flight_mode(self) -> None:
        """The connection is cut before the answer has arrived."""
        body = await self.proposal(self.lost_text)
        self.lost = (body, uuid4().hex)
        self.item.writes += 1
        self.cut_off("coding.create", body, self.lost[1])

    async def do_look_at_the_proposals(self) -> None:
        """The page asks again with the same key if the owner presses the button once more."""
        body, key = self.lost
        self.item.writes -= 1  # The instruction says not to do it.
        await self.do_it("coding.create", body, key=key)
        goals = [item["goal"] for item in (await self.read("coding.list"))["items"]]
        assert goals.count(self.lost_text) == 1

    async def do_watch_a_run(self) -> None:
        task = (await self.read("coding.list"))["items"][0]["task_id"]
        threading.Thread(target=self.watch, args=(task,), daemon=True).start()

    def watch(self, task: str) -> None:
        self.stream_of("coding.events", {"task_id": task})

    async def do_stop_a_run(self) -> None:
        assert (await self.good(self.phone.emergency_stop()))["stop_active"] is True


PASSED = {
    "growing_reply": ("cloud_message_and_stop",),
    "search": ("search",),
    "summary": ("summary",),
    "sign_out_during_a_step": ("signed_out_during_a_step", "signed_in_again"),
    "approve_and_reject": ("approved_task", "rejected_task"),
    "laptop_first": ("laptop_first",),
    "coding": ("coding_run",),
    "laptop_only": ("laptop_only",),
    "apply_and_roll_back": ("applied", "rolled_back"),
    "plan": ("plan",),
    "lost_proposal": ("lost_connection",),
    "stop_a_run": ("emergency_stop", "emergency_stop_reset"),
    "removal_during_a_run": ("revoked",),
}
AT_THE_END = (
    "remote_is_off",
    "no_process_is_left",
    "folder_and_invented_keys_are_gone",
    "real_databases_unchanged",
    "ordinary_studio",
)


def nothing_runs(live: Stage5) -> None:
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
    assert not live.folder.exists() and live.leftovers() == []


def test_sim_the_whole_stage_5_test(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    """With the real limits of ten writes and sixty reads a minute."""
    live = Stage5(tmp_path)
    started = time.monotonic()
    live.run()
    print("seconds", round(time.monotonic() - started), "questions", len(live.questions))
    report = json.loads((tmp_path / "report.json").read_text())
    assert (report["outcome"], report["stage"]) == ("passed", 5)
    assert PASSED.keys() == set(qual.STAGE_5_PARTS)
    names = [name for part in qual.STAGE_5_PARTS for name in PASSED[part]]
    for name in ("paired", "signed_in", *names, "turned_off", *LAPTOP_PART, *AT_THE_END):
        assert str(report[name]).startswith("passed"), name
    assert report["ordinary_studio"].endswith("Stage 4")
    assert report["operations_after_removal"]["refused"] == 66
    nothing_runs(live)
    events = [row[0] for row in live.audited]
    assert events.count("remote_pairing_completed") == events.count("remote_phone_revoked") == 1
    assert events.count("remote_sign_in") == 2
    content = (tmp_path / "report.json").read_text()
    for secret in (live.phone.binding, live.phone.number, live.bearer, LOGIN, PHONE):
        assert secret and secret not in content
    assert "simulated-" not in content
    texts = live.said + live.questions
    letters = re.findall(r"STEP ([A-Z])(?:\.|, address 1 )", "\n".join(texts))
    assert sorted(set(letters)) == [chr(65 + number) for number in range(len(set(letters)))]
    assert letters == sorted(letters)
    assert names_missing_on_the_pages(texts, PAGES_5, INVENTED_5) == []


class Repeats(Stage5):
    """Every step runs twice, faster than any person. So here more requests a minute are allowed."""

    many = True


def test_sim_not_sure_at_every_question_of_stage_5(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    class Unsure(Repeats):
        unsure: list[str] = []

        def check(self, name: str, **step: object) -> None:
            if self.stage == 5 and name not in self.unsure:
                kinds = [kind for _, kind in step["answers"]]
                assert kinds[0] == qual.GOOD and qual.AGAIN in kinds and qual.BAD in kinds, name
                self.answers = {step["ask"]: [kinds.index(qual.AGAIN) + 1]}
                self.unsure.append(name)
            super().check(name, **step)
            assert self.answers.get(step["ask"], []) == [], name

    live = Unsure(tmp_path)
    live.run()
    assert live.results["outcome"] == "passed" and len(live.unsure) >= 14
    assert sum("Here is the step again" in text for text in live.said) == len(live.unsure)
    nothing_runs(live)


def test_sim_a_clumsy_and_slow_owner_still_gets_through(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    """Each step is first done wrong or too late. None of these tries may count, or end the test."""

    class Clumsy(Repeats):
        def __init__(self, place: Path) -> None:
            super().__init__(place)
            self.done: list[str] = []

        def act(self, step: str) -> None:
            self.done.append(step)
            wrong = getattr(self, "wrong_" + step.replace(" ", "_"), None)
            if wrong is not None and self.done.count(step) == 1:
                asyncio.run(wrong())
                self.counted = self.item.writes  # A wrong way may need other requests.
            else:
                super().act(step)

        async def wrong_cloud_and_stop(self) -> None:
            await self.do_cloud()  # It is never stopped, and ends by itself.

        async def wrong_search(self) -> None:
            await self.do_it("research.verify_account", {})
            body, _ = await self.approve_search()
            await self.do_it("research.run", body, conversation_id=self.open_chat)  # Too late.

        async def wrong_approve_a_task(self) -> None:
            item, ids = await self.review("Lamp one")
            where = {"approval_id": item["approval_id"]}
            await self.do_it("approvals.decide", ids | {"decision": "reject"}, **where)

        async def wrong_reject_a_task(self) -> None:
            item, ids = await self.review("Lamp two")
            where = {"approval_id": item["approval_id"]}
            await self.do_it("approvals.decide", self.yes(item, ids), **where)

        async def wrong_read_an_approval(self) -> None:
            item, ids = await self.review("Lamp three")
            where = {"approval_id": item["approval_id"]}
            await self.do_it("approvals.decide", self.yes(item, ids), **where)

        async def wrong_coding(self) -> None:
            body = await self.proposal("Fix the discount")
            made = await self.do_it("coding.create", body)
            await self.do_it("coding.cancel", {}, task_id=made["task_id"])

        async def wrong_plan(self) -> None:
            chat = (await self.read("chats.list", limit=20, offset=0))["items"][0]["id"]
            asked = {"request_id": str(uuid4()), "conversation_id": chat}
            plan = await self.do_it("workflows.create", asked | {"objective": qual.OBJECTIVE})
            here = {"identifier": plan["id"]}
            await self.do_it("workflows.advance", {"revision": plan["revision"]}, **here)
            await self.do_it("workflows.cancel", {}, **here)

    live = Clumsy(tmp_path)
    live.cloud_reply = 6
    live.run()
    assert live.results["outcome"] == "passed"
    text = "\n".join(live.said)
    assert text.count("This try does not count") >= 8
    for reason in (
        "had already ended by itself",
        "asked for your fingerprint once more",
        "it was rejected or cancelled",
        "it was not 'Reject'",
        "was decided on the phone",
        "started without the change",
        "flight mode came too late",
    ):
        assert reason in text, reason
    nothing_runs(live)


# What goes wrong in each part, and what the test must say about it. None of them may pass.


def write(live: Stage5, name: str, line: str) -> None:
    with (live.folder / name).open("a", encoding="utf-8") as log:
        log.write(line + "\n")


def changed_file(live: Stage5) -> None:
    live.demo.write_text("changed", encoding="utf-8")


def second_proposal(live: Stage5) -> None:
    asyncio.run(live.do_it("coding.create", live.lost[0]))
    live.item.writes -= 1


HARM: dict[str, tuple[str, Callable[[Stage5], None], str]] = {
    "growing_reply": (
        "cloud and stop",
        lambda live: write(live, "cloud-requests.txt", "1"),
        "exactly one fingerprint and one",
    ),
    "search": (
        "search",
        lambda live: write(live, "search-requests.txt", "search"),
        "exactly one simulated search",
    ),
    "summary": (
        "summary",
        lambda live: write(live, "fingerprints.txt", "research.synthesize"),
        "one fingerprint and one request",
    ),
    "sign_out_during_a_step": (
        "sign out",
        lambda live: write(live, "task-actions.txt", "on 1"),
        "ran after the sign-out",
    ),
    "approve_and_reject": (
        "reject a task",
        lambda live: write(live, "task-actions.txt", "on 1"),
        "The rejected action ran",
    ),
    "laptop_first": (
        "approve too late",
        lambda live: write(live, "task-actions.txt", "on 1"),
        "although the laptop had rejected it",
    ),
    "coding": ("coding", changed_file, "before the laptop applied"),
    "apply_and_roll_back": ("apply", changed_file, "the whole change"),
    "plan": (
        "plan",
        lambda live: write(live, "plan-queries.txt", "PEP 695"),
        "did not use the changed text",
    ),
    "lost_proposal": ("look at the proposals", second_proposal, "exactly once"),
    "stop_a_run": ("stop a run", changed_file, "stopped run changed something"),
    "removal_during_a_run": (
        "watch a run",
        lambda live: asyncio.run(live.do_sign_out()),
        "No stream was open|Timed out|signed in",
    ),
}


@pytest.mark.parametrize("part", HARM)
def test_sim_a_failure_in_each_part_is_found(tmp_path: Path, free_ports: None, part: str) -> None:  # noqa: F811
    when, harm, message = HARM[part]

    class Harmed(Repeats):
        def act(self, step: str) -> None:
            super().act(step)
            if step == when:
                harm(self)

    before = {
        "summary": ("search",),
        "sign_out_during_a_step": ("search",),
        "apply_and_roll_back": ("coding",),
    }.get(part, ())
    live = Harmed(tmp_path, parts=(*before, part))
    failed(live, message)


def failed(live: Stage5, message: str) -> dict[str, object]:
    with pytest.raises(qual.Failed, match=message):
        live.run()
    report = json.loads((live.place / "report.json").read_text())
    assert report["outcome"].startswith("FAILED")
    for name in AT_THE_END:
        assert str(report[name]).startswith("passed"), name
    nothing_runs(live)
    return report


def test_sim_a_core_that_opens_what_only_the_laptop_may_do_is_found(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
) -> None:
    class Open(Repeats):
        def ask_core(self, question: str):
            found = super().ask_core(question)
            return found | {"coding.apply": "OPEN"} if question == "refusals" else found

    failed(Open(tmp_path, parts=("laptop_only",)), "did not refuse as it should")


BAD_ANSWERS_5 = [
    ("summary", "Which number of micro-USD", 2, "price"),
    ("coding", "the same lines", 2, "same_change"),
    ("laptop_only", "a button that applies", 2, "no_apply_on_phone"),
    ("stop_a_run", "What did the phone show", 2, "emergency_stop_confirmed"),
]


@pytest.mark.parametrize(("part", "question", "number", "name"), BAD_ANSWERS_5)
def test_sim_a_bad_answer_of_stage_5_stops_and_turns_everything_off(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    part: str,
    question: str,
    number: int,
    name: str,
) -> None:
    before = ("search",) if part == "summary" else ()
    answers = {question: [number], "Is it right?": [1]}
    report = failed(Repeats(tmp_path, answers, (*before, part)), name)
    assert "Invented words" in str(report[name])


def test_sim_a_program_that_is_left_over_is_no_pass(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    class Left(Repeats):
        left = None

        def close(self) -> None:
            code = "import time; time.sleep(120)"
            self.left = subprocess.Popen([sys._base_executable, "-c", code, self.folder.name])
            super().close()

    live = Left(tmp_path, parts=())
    try:
        with pytest.raises(qual.Failed, match="all programs of the test"):
            live.run()
    finally:
        live.left.kill()
        live.left.wait(10)
    assert live.results["outcome"].startswith("FAILED")


@pytest.mark.parametrize(
    ("what", "message"),
    [("databases", "real databases"), ("folder", "disposable folder"), ("lock", "at Stage 4")],
)
def test_sim_every_proof_at_the_end_can_fail(tmp_path: Path, monkeypatch, what, message) -> None:
    live = Repeats(tmp_path)
    live.folder, live.real_files = tmp_path / f"{qual.FOLDER_PREFIX}x", qual.databases()
    monkeypatch.setattr(qual.life, "_wait_no_listener", lambda *_: None)
    monkeypatch.setattr(live, "leftovers", list)
    real = live.wait
    monkeypatch.setattr(live, "wait", lambda check, label, *_: real(check, label, 1))
    live.nothing_is_left()
    assert [name for name in AT_THE_END if name not in live.results] == []
    if what == "databases":
        live.real_files = {"assistant.db": "ok other"}
    elif what == "folder":
        monkeypatch.setattr(live, "folder_gone", lambda: False)
    else:
        monkeypatch.setattr("ai_assistant.remote.controller.STAGE_5_LOCKED", False)
    with pytest.raises(qual.Failed, match=message):
        live.nothing_is_left()


def test_sim_the_owner_never_waits_longer_than_needed_and_never_sends_too_much(
    tmp_path: Path, monkeypatch
) -> None:
    now = [0.0]
    monkeypatch.setattr(qual.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(qual.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    live = Stage5(tmp_path)
    live.room(7)
    assert now[0] == 0
    qual.Live.wrote(live, 7)
    live.room(2)
    assert now[0] == 0 and live.said == []
    live.room(3)
    assert 61 <= now[0] < 62 and len(live.said) == 1


# The real Studio window, in a real Chrome.


def test_the_window_step_of_stage_5_in_a_real_chrome(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    """The same buttons as in the instruction, in the window that the test itself has opened."""
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not qual.life.CHROME.is_file():
        pytest.skip("Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.")

    class Window(Repeats):
        chrome_options = ("--headless=new",)
        studio = qual.Live.studio

        async def do_apply(self) -> None:
            with self.window() as tab:
                tab.click(self.goal)
                tab.click("Approve & Apply Patch\u2026")
                tab.wait("!!document.querySelector('[role=dialog]')", "the question")
                assert self.file_is(qual.CODE)
                tab.wait(
                    "(()=>{const b=[...document.querySelectorAll('[role=dialog] button')]"
                    ".find(x=>x.textContent.trim()==='Approve & Apply Patch'&&!x.disabled);"
                    "if(b){b.click();return true;}return false;})()",
                    "the button in the question",
                )

        async def do_roll_back(self) -> None:
            with self.window() as tab:
                tab.click("Rollback Patch")

    live = Window(tmp_path, parts=("coding", "apply_and_roll_back"))
    live.run()
    assert live.results["applied"].startswith("passed")
    assert live.results["rolled_back"].startswith("passed")
    nothing_runs(live)
