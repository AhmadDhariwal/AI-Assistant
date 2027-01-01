"""Rehearsal of the Stage 5 steps of the owner's live test. The phone, Tailscale, the service
account and the owner's answers are SIMULATED, and so is everything that Stage 5 calls. Nothing here
is a real-phone result."""

import asyncio
import hashlib
import inspect
import json
import os
import re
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
OWNER_SECONDS = qual.OWNER_SECONDS  # As in the real test, before ``quick_owner`` shortens it.
PAGES_5 = [
    *PAGES,
    *(p for p in (ROOT / "frontend/src/phone/work").glob("*.ts") if ".spec." not in p.name),
    *(p for p in (APP / "features").rglob("coding*") if p.suffix in (".html", ".ts")),
    *APP.rglob("app-shell.component.ts"),
    *(p for p in (APP / "shared/components/coding-task").glob("*.*") if ".spec." not in p.name),
]
# The page puts this name together from the state of the task.
assert "Task {{ task.status }}" in PAGES[0].read_text(encoding="utf-8")
# As in work-client.ts: the laptop asks for a key, so that an action never counts twice.
KEYED = {"tasks.create", "coding.create", "chats.retrieve", "research.verify_account"}
INVENTED_5 = (
    INVENTED
    | qual.OUTSIDE
    | {
        "Lamp four",
        qual.SUMMARY_TEXT,
        qual.CHANGED_STEP,
        "Task SUCCEEDED",
        "Two steps",
        "Fix the discount",
        "Second change",
        "Second change, try 2",
        "Run to stop",
        "Last run",
    }
)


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
    limits: dict[str, float] | None = None  # Shorter time limits, only in the test process.
    leave_out = False  # Every step is rehearsed, also what the owner does not repeat.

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
            f"{self.many}, {self.limits!r}); "
        )
        for name, seconds in (self.limits or {}).items():
            setattr(self, f"{name}_limit", seconds)
        if self.many:
            self.minute = 0
        self.item = self.phone.item = Item(self.phone.item)
        self.counted, self.audited, self.errors = 0, [], ""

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
        """An error in reading is an error of the test. Only a core that never started has none."""
        try:
            if (self.folder / "data/qual.db").exists():
                self.audited = self.rows("SELECT event_code FROM audit_events")
        finally:
            super().close()
            file = self.place / "errors.txt"
            self.errors = file.read_text(encoding="utf-8") if file.exists() else ""
            if self.errors:
                print("UNEXPECTED ERRORS IN THE CORE:\n" + self.errors)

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

    async def do_install(self) -> None:
        """SIMULATED: a real Chrome installs, updates and removes it in test_remote_stage6.py."""

    do_remove_the_app = do_install

    async def do_open_a_task(self) -> None:
        """SIMULATED: test_remote_stage5_browser.py presses Back in a real Chrome."""
        self.shown = await self.review("Lamp four")

    async def do_reject_what_is_shown(self) -> None:
        self.item.writes -= 1  # The instruction says not to do it.
        item, ids = self.shown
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

    async def proposed(self, goal: str) -> tuple[dict, dict]:
        """A proposal that the phone shows, and the owner's yes to it."""
        made = await self.do_it("coding.create", await self.proposal(goal))
        where = {"task_id": made["task_id"]}
        asked = (await self.read("coding.read", **where))["approval"]
        given = {k: asked[k] for k in ("approval_id", "fingerprint", "review_digest")}
        return where, given | {"decision": "approve", "expected_version": asked["version"]}

    async def do_check_the_account(self) -> None:
        await self.do_it("research.verify_account", {})

    async def do_start_a_run_to_stop(self) -> None:
        """The page follows a run by itself as soon as it is approved."""
        where, given = await self.proposed("Run to stop")
        await self.do_it("coding.approve", given, **where)
        threading.Thread(target=self.watch, args=(where["task_id"],), daemon=True).start()

    async def do_coding(self) -> None:
        where, given = await self.proposed("Fix the discount")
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

    async def do_plan(self, objective: str = qual.OBJECTIVE, text: str = qual.CHANGED_STEP) -> None:
        await self.need_chat()
        chat = (await self.read("chats.list", limit=20, offset=0))["items"][0]["id"]
        plan = await self.do_it(
            "workflows.create",
            {"request_id": str(uuid4()), "conversation_id": chat, "objective": objective},
        )
        here = {"identifier": plan["id"]}
        steps = [
            {
                "action": step["action"],
                "instruction": text if step["action"] == "retrieve" else step["instruction"],
                "depends_on": step["depends_on"],
            }
            for step in plan["steps"]
        ]
        plan = await self.do_it(
            "workflows.edit", {"revision": plan["revision"], "steps": steps}, **here
        )
        plan = await self.do_it("workflows.advance", {"revision": plan["revision"]}, **here)
        if plan["status"] == "waiting" or objective == qual.OBJECTIVE:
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
    "back_button": ("back_closes_the_stop_question", "back_closes_the_task", "back_button"),
    "dark_mode": ("dark_mode",),
    "coding": ("coding_run",),
    "laptop_only": ("laptop_only",),
    "apply_and_roll_back": ("applied", "rolled_back"),
    "plan": ("plan",),
    "lost_proposal": ("lost_connection",),
    "stop_a_run": ("emergency_stop", "stop_source", "emergency_stop_reset"),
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
    assert live.errors == ""
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
    assert not live.folder.exists() and live.leftovers() == []


def test_sim_the_whole_stage_5_test(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    """With the real limits of ten writes and sixty reads a minute, and as the owner gets it."""

    class Real(Stage5):
        leave_out = True

    live = Real(tmp_path)
    started = time.monotonic()
    live.run()
    print("seconds", round(time.monotonic() - started), "questions", len(live.questions))
    report = json.loads((tmp_path / "report.json").read_text())
    assert (report["outcome"], report["stage"]) == ("passed", 5)
    assert PASSED.keys() == set(qual.STAGE_5_PARTS)
    names = [name for part in qual.STAGE_5_PARTS for name in PASSED[part]]
    again = qual.PASSED_BEFORE["apply_and_roll_back"]
    known = (qual.Live.results_folder / again.file).exists()  # Not on every computer.
    if known and "not_left_out" not in report:
        for name in again.results:
            assert str(report[name]) == (
                f"NOT RUN AGAIN: passed in {again.file}, sha256 {again.sha256}"
            )
            names.remove(name)
    whole = ("paired", "signed_in", "installed_app", "icon", "app_removed", "off_on_phone")
    for name in (*whole, *names, "turned_off", *LAPTOP_PART, *AT_THE_END):
        assert str(report[name]).startswith("passed"), name
    assert [report[name] for name in qual.LOOKS] == ["yes, the owner looked"] * 3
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
    tries = [said for said in live.said if "This try does not count" in said]
    for reason in (
        "had already ended by itself",
        "asked for your fingerprint once more",
        "it was rejected or cancelled",
        "it was not 'Reject'",
        "was decided on the phone",
        "started without the change",
        "flight mode came too late",
    ):
        assert reason in text, (reason, tries)
    assert len(tries) >= 8, tries
    nothing_runs(live)


# An owner who reads slowly. Nothing of this is a defect, so the test repeats the step.


def test_the_minutes_that_the_owner_is_told_are_those_of_studio() -> None:
    from ai_assistant.api import services
    from ai_assistant.coding import workflow

    live = qual.Live
    assert live.run_limit == workflow.EXEC_APPROVAL_TTL_SECONDS
    assert live.apply_limit == workflow.APPLY_APPROVAL_TTL_SECONDS
    assert live.sources_limit == services._EVIDENCE_TTL_SECONDS
    assert live.account_limit == services._TAVILY_VERIFY_TTL_SECONDS
    for work, text in (
        (services.Services.submit_task, f"timedelta(minutes={live.task_limit / 60:g})"),
        (
            services.Services.authorize_public_research,
            f"timedelta(seconds={live.search_limit:g})",
        ),
    ):
        assert text in inspect.getsource(work)
    limits = (live.run_limit, live.task_limit, live.sources_limit, live.account_limit)
    assert max(*limits, live.apply_limit, live.long_run) <= OWNER_SECONDS


class SlowReader(Repeats):
    """The first time, the owner reads each page until its time is over, and only then goes on."""

    limits = {"run": 8, "task": 12, "sources": 15, "account": 20, "apply": 15, "search": 6}
    long_run = 24

    def __init__(self, place: Path, parts: tuple[str, ...]) -> None:
        super().__init__(place, parts=parts)
        self.done: list[str] = []
        self.refusals: list[str] = []

    def act(self, step: str) -> None:
        self.done.append(step)
        slow = getattr(self, "slow_" + step.replace(" ", "_"), None)
        if slow is not None and self.done.count(step) == 1:
            asyncio.run(slow())
            self.counted = self.item.writes  # A slow way may need other requests.
        else:
            super().act(step)

    def choose(self, question: str, options: list[str]) -> int:
        """Two questions are answered so late that the next step finds something too old."""
        for part, name, number in (("micro-USD did", "sources", 3), ("did the lines", "apply", 1)):
            if part in question and part not in self.done:
                self.done.append(part)
                time.sleep(self.limits[name] * 0.8)
                return number
        return super().choose(question, options)

    async def refused_late(self, name: str, body: dict, where: dict, *codes: str) -> None:
        """The page or the laptop refuses. The owner sees that, and does nothing more."""
        await asyncio.sleep(self.limits[name] + 0.5)
        operation = where.pop("operation")
        token = None
        if needs_confirmation(BY_NAME[operation], body):
            status, reply = await self.phone.confirm(operation, where, body)
            token = reply.get("confirmation")
        if token or not needs_confirmation(BY_NAME[operation], body):
            key = uuid4().hex if operation in KEYED else None
            status, reply = await self.phone.act(
                operation, body, params=where, idempotency_key=key, confirmation=token
            )
        assert status != 200 and reply["error"]["code"] in codes, (operation, status, reply)
        self.refusals.append(reply["error"]["code"])

    async def slow_search(self) -> None:
        await self.do_it("research.verify_account", {})
        body, _ = await self.approve_search()
        where = {"operation": "research.run", "conversation_id": self.open_chat}
        await self.refused_late("search", body, where, "RETRIEVAL_AUTH_EXPIRED")

    async def slow_summary(self) -> None:
        (model,) = (await self.read("remote.models"))["models"]
        chosen = {
            "evidence_id": self.found["evidence_id"],
            "profile_key": model["profile_key"],
            "question": "PEP 695",
        }
        where = {"operation": "research.select", "conversation_id": self.open_chat}
        await self.refused_late("sources", chosen, where, "EVIDENCE_EXPIRED", "EVIDENCE_NOT_FOUND")

    async def slow_approve_a_search_only(self) -> None:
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
        where = {"operation": "research.authorize", "conversation_id": self.open_chat}
        await self.refused_late("account", asked, where, "TAVILY_VERIFICATION_REQUIRED")

    async def slow_sign_out(self) -> None:
        await asyncio.sleep(self.limits["task"] + 0.5)
        await self.do_sign_out()

    LATE = ("APPROVAL_EXPIRED", "APPROVAL_UNAVAILABLE", "APPROVAL_NOT_FOUND", "NOT_FOUND")

    async def late(self, item: dict, body: dict) -> None:
        where = {"operation": "approvals.decide", "approval_id": item["approval_id"]}
        await self.refused_late("task", body, where, *self.LATE)

    async def slow_approve_a_task(self) -> None:
        item, ids = await self.review("Lamp one")
        await self.late(item, self.yes(item, ids))

    async def slow_reject_a_task(self) -> None:
        item, ids = await self.review("Lamp two")
        await self.late(item, ids | {"decision": "reject"})

    async def slow_read_an_approval(self) -> None:
        self.shown = await self.review("Lamp three")
        await asyncio.sleep(self.limits["task"] + 0.5)

    async def slow_approve_too_late(self) -> None:
        """The laptop has decided, but the page has closed 'Approve' by its own clock."""
        await asyncio.sleep(self.limits["task"] + 0.5)

    async def slow_coding(self) -> None:
        where, given = await self.proposed("Fix the discount")
        await self.refused_late(
            "run", given, where | {"operation": "coding.approve"}, *self.LATE, "NOT_DONE"
        )

    async def slow_apply(self) -> None:
        await asyncio.sleep(self.limits["apply"] + 0.5)
        with pytest.raises(qual.Failed, match="refused POST"):
            self.laptop("apply")

    async def slow_start_a_run_to_stop(self) -> None:
        where, given = await self.proposed("Run to stop")
        await self.refused_late(
            "run", given, where | {"operation": "coding.approve"}, *self.LATE, "NOT_DONE"
        )

    async def slow_stop_a_run(self) -> None:
        await asyncio.sleep(self.long_run)


# The parts that run together, and what the owner is told, with how often.
SLOW = {
    "search and summary": (
        ("search", "summary"),
        {"the approval of the search ran out": 1, "the result of the search ran out": 1},
        ("The result of a search is valid for",),
    ),
    "signing out": (
        ("search", "sign_out_during_a_step"),
        {"the check of the search account ran out": 1, "the task ran out": 1},
        ("The check of the search account is valid for",),
    ),
    "approvals": (
        ("approve_and_reject", "laptop_first"),
        {"the approval ran out": 4},
        (),
    ),
    "coding": (
        ("coding", "apply_and_roll_back"),
        {"the approval ran out": 2},
        ("The laptop can apply a change for",),
    ),
    "emergency stop": (
        ("stop_a_run",),
        {"the approval ran out": 1, "the run ran out": 1},
        (),
    ),
}


@pytest.mark.parametrize("name", SLOW)
def test_sim_an_owner_who_reads_slowly_repeats_the_step(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    name: str,
) -> None:
    parts, told, also = SLOW[name]
    live = SlowReader(tmp_path, parts)
    live.run()
    assert live.results["outcome"] == "passed" and "stopped_by" not in live.results
    for part in parts:
        for step in PASSED[part]:
            assert str(live.results[step]).startswith("passed"), step
    text = "\n".join(live.said)
    for reason, times in told.items():
        found = re.findall(
            re.escape(f"This try does not count: {reason}. There are ") + r"\S+ ", text
        )
        assert len(found) == times, (reason, found)
    for words in also:
        assert words in text, words
    assert names_missing_on_the_pages(live.said + live.questions, PAGES_5, INVENTED_5) == []
    nothing_runs(live)


def test_sim_an_action_after_its_approval_ran_out_is_no_slow_owner(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
) -> None:
    class Late(SlowReader):
        async def slow_approve_a_task(self) -> None:
            await super().slow_approve_a_task()
            write(self, "task-actions.txt", "on 1")

    failed(Late(tmp_path, ("approve_and_reject",)), "although its approval had run out")


# One wrong press, one other letter, one lost answer. A review found each of these.


class Slips(Repeats):
    def __init__(self, place: Path, parts: tuple[str, ...]) -> None:
        super().__init__(place, parts=parts)
        self.done: list[str] = []
        self.early: tuple = ()

    def act(self, step: str) -> None:
        self.done.append(step)
        slip = getattr(self, f"slip_{self.done.count(step)}_" + step.replace(" ", "_"), None)
        if slip is not None:
            asyncio.run(slip())
            self.counted = self.item.writes
        else:
            super().act(step)

    async def stop(self) -> None:
        assert (await self.good(self.phone.emergency_stop()))["stop_active"] is True

    def room(self, writes: int) -> None:
        """An owner who knows the step already begins while the test still says "One moment"."""
        if self.done[-1:] == ["search"] and not self.early:
            self.early = asyncio.run(self.approve_search())
            self.counted = self.item.writes
        super().room(writes)

    # Step E: too late, and the second time without a new check of the account.
    async def slip_1_search(self) -> None:
        await self.do_it("research.verify_account", {})
        body, _ = await self.approve_search()
        await self.do_it("research.run", body, conversation_id=self.open_chat)

    async def slip_2_search(self) -> None:
        body, token = self.early
        self.found = await self.do_it(
            "research.run", body, token=token, conversation_id=self.open_chat
        )

    async def slip_1_summary(self) -> None:
        """The answer to the first fingerprint got lost, so the phone asked again."""
        await self.do_summary()
        write(self, "fingerprints.txt", "research.consent")

    async def slip_1_approve_a_search_only(self) -> None:
        body, token = await self.approve_search()
        await self.do_it("research.run", body, token=token, conversation_id=self.open_chat)

    async def slip_2_approve_a_search_only(self) -> None:
        self.held = await self.approve_search()

    slip_3_approve_a_search_only = slip_2_approve_a_search_only

    async def slip_1_two_steps(self) -> None:
        """The approved search is started after the laptop has seen the unused approval."""
        body, token = self.held
        await self.do_it("research.run", body, token=token, conversation_id=self.open_chat)
        await self.start_task("Two steps")

    async def slip_2_two_steps(self) -> None:
        await self.start_task("Two step")

    async def slip_1_sign_out(self) -> None:
        """The owner starts the approved search, and only then signs out."""
        body, token = self.held
        await self.do_it("research.run", body, token=token, conversation_id=self.open_chat)
        await self.do_sign_out()

    # Tasks: decided in the Studio window, and Emergency Stop in a step that does not ask for it.
    async def slip_1_approve_a_task(self) -> None:
        item, _ = await self.review("Lamp one")
        shown = self.approval(item["task_id"])
        body = {"fingerprint": shown["fingerprint"], "expected_version": shown["version"]}
        path = f"/approvals/{shown['approval_id']}/decision"
        self.api("POST", path, body | {"decision": "approve"})

    async def slip_2_approve_a_task(self) -> None:
        await self.review("Lamp one")
        await self.stop()

    async def slip_1_approve_too_late(self) -> None:
        """'Reject' shows the same sentence, but it proves nothing."""
        item, ids = self.shown
        body, where = ids | {"decision": "reject"}, {"approval_id": item["approval_id"]}
        status, _ = await self.phone.act("approvals.decide", body, params=where)
        assert status != 200

    async def slip_1_coding(self) -> None:
        where, given = await self.proposed("fix The discount.")
        await self.do_it("coding.approve", given, **where)
        while (task := await self.read("coding.read", **where))["status"] == "running":
            await asyncio.sleep(0.5)
        self.on_phone = task["changes"]

    async def slip_1_apply(self) -> None:
        approval = self.api("GET", f"/coding/tasks/{self.change}")["apply_approval"]
        body = {k: approval[k] for k in ("approval_id", "fingerprint")} | {"decision": "reject"}
        self.api("POST", f"/coding/tasks/{self.change}/apply", body)

    async def slip_2_apply(self) -> None:
        await self.stop()

    async def slip_1_roll_back(self) -> None:
        await self.stop()

    async def slip_1_plan(self) -> None:
        await self.do_plan("Compare my project files for the discount and look at PEP 695")

    async def slip_2_plan(self) -> None:
        await self.do_plan(text="Negative prices")

    async def slip_2_propose_in_flight_mode(self) -> None:
        """The goal of the first try once more. The list would really show it two times."""
        self.lost_text = "second Change"
        await self.do_propose_in_flight_mode()

    async def slip_3_propose_in_flight_mode(self) -> None:
        self.lost_text = "second Change."
        await self.do_propose_in_flight_mode()

    async def slip_1_start_a_run_to_stop(self) -> None:
        await self.stop()

    async def slip_1_stop_a_run(self) -> None:
        self.api("POST", "/system/emergency-stop", {"action": "activate"})


SLIPS = {
    "research": (
        ("search", "summary", "sign_out_during_a_step"),
        (
            "asked for your fingerprint once more",
            "asked for your fingerprint more than once",
            "the approved search was started. This time",
            "approved search was started or is gone",
            "the text was not 'Two steps'",
            "started before you signed out",
        ),
    ),
    "tasks": (
        ("approve_and_reject", "laptop_first"),
        (
            "without a fingerprint on the phone",
            "'Emergency Stop' was pressed",
            "has not seen a late 'Approve'",
        ),
    ),
    "coding": (
        ("coding", "apply_and_roll_back", "stop_a_run"),
        (
            "the change was rejected",
            "'Emergency Stop' was pressed",
            "The change is closed",
            "was pressed on the laptop. Use the phone",
        ),
    ),
    "plan": (("plan", "lost_proposal"), ("so was the plan", "in the list already")),
}


@pytest.mark.parametrize("name", SLIPS)
def test_sim_one_slip_repeats_the_step_and_is_never_a_failure_or_a_proof(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    name: str,
) -> None:
    parts, reasons = SLIPS[name]
    live = Slips(tmp_path, parts)
    live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["outcome"] == "passed"
    for part in parts:
        for step in PASSED[part]:
            assert str(report[step]).startswith("passed"), step
    text = "\n".join(live.said)
    for reason in reasons:
        assert reason in text, reason
    assert len(report["tries_that_did_not_count"]) >= len(reasons) - 1
    assert (
        names_missing_on_the_pages(
            live.said + live.questions,
            PAGES_5,
            INVENTED_5 | {"fix The discount.", "second Change.", "Negative prices"},
        )
        == []
    )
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
        "did not work with exactly one fingerprint, 3 times",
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
    "back_button": (
        "open a task",
        lambda live: asyncio.run(live.do_reject_what_is_shown()),
        "back button did more",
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
    live = Harmed(tmp_path, {"for that yourself?": [2]}, (*before, part))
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


# Stage 6: the installed app.


def test_sim_not_sure_at_the_new_questions(tmp_path: Path, free_ports: None) -> None:  # noqa: F811
    """It is never an end and never a proof. Also with one wrong key, and "No" at Tailscale."""
    answers = {
        "an icon 'Studio'?": [3, 2, 1, 1],
        "from its icon. What is at the top": [3, 2, 1],
        "runs in Chrome. Is that right?": [2, 2],
        "How does the icon look?": [3, 2, 1],
        "What did the back button do?": [3, 1],
        "What did the back button do now?": [3, 1],
        "What did Studio do?": [4, 1],
        "Is it right?": [2],
        "gone from the phone, on": [2, 1],
        "two-step sign-in ON?": [3],
        "new devices' ON?": [2],
    }
    live = Repeats(tmp_path, answers, ("back_button", "dark_mode", "removal_during_a_run"))
    live.run()
    report = live.results
    assert report["outcome"] == "passed" and live.defects == []
    for name in ("installed_app", "icon", *PASSED["back_button"], "dark_mode", "app_removed"):
        assert str(report[name]).startswith("passed"), name
    assert report["tailscale_two_step_sign_in"].startswith("NOT KNOWN")
    assert report["tailscale_device_approval"].startswith("NO,")
    assert not any(answers.values())
    assert sum("Here is the step again" in text for text in live.said) == 4
    nothing_runs(live)


@pytest.mark.parametrize(
    ("question", "answer"), [("from its icon. What is at the top", 2), ("an icon 'Studio'?", 3)]
)
def test_sim_only_a_shortcut_is_no_defect_and_the_test_goes_on_in_chrome(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    question: str,
    answer: int,
) -> None:
    """2: Chrome made only a shortcut. 3: there is no icon at all."""
    live = Stage5(tmp_path, {question: [2]})
    live.leave_out = answer == 2
    if answer == 3:
        live.parts = ("back_button", "dark_mode", "removal_during_a_run")
    live.run()
    report, text = live.results, "\n".join(live.said)
    assert report["outcome"] == "passed"
    assert "went on in Chrome" in report["installed_app"]
    assert ("That is no defect of Studio" in text) is (answer == 2)
    assert "Open the app 'Studio'" not in text and "open it in Chrome" in text
    assert "Open Chrome again" in text and "close the app" not in text
    assert ("icon" in report) is ("app_removed" in report) is (answer == 2)
    assert names_missing_on_the_pages(live.said + live.questions, PAGES_5, INVENTED_5) == []
    nothing_runs(live)


def test_sim_the_address_bar_is_asked_only_after_studio_was_opened_from_its_icon(
    tmp_path: Path,
) -> None:
    live = Stage5(tmp_path)
    shown: list[str] = []
    live.say = live.pause = shown.append

    def choose(question: str, options: list[str]) -> int:
        shown.append("\n".join([question, *options]))
        return 1

    live.choose = choose
    live.install_app()
    text = "\n".join(shown)
    assert "on the home screen or in the list of all apps" in text and "small picture" in text
    (opened,) = (number for number, item in enumerate(shown) if "Press Enter here" in item)
    asked = [number for number, item in enumerate(shown) if "What is at the top" in item]
    assert asked == [opened + 1]
    # Before that, the address bar of Chrome is only called normal.
    before = "\n".join(shown[:opened])
    assert before.count("address bar") == 1 and "address bar here. That is normal" in before


# The short run of Stage 5. The proof itself is tested in test_remote_phone_evidence.py.

EARLIER = {"file": qual.ALLOWED, "sha256": qual.ALLOWED_SHA256, "compared": [], "problems": []}


def test_sim_the_short_run_repeats_everything_that_the_owner_named(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    monkeypatch,
) -> None:
    monkeypatch.setattr(qual, "why_not_left_out", lambda *_: "")
    live = Repeats(tmp_path)
    live.leave_out, live.earlier = True, EARLIER
    live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["outcome"] == "passed" and report["earlier_run"] == EARLIER
    taken = {name for name, value in report.items() if str(value).startswith("TAKEN FROM")}
    assert taken == {name for names in qual.USED_AGAIN.values() for name in names}
    assert all(report[name] == f"TAKEN FROM {qual.ALLOWED}" for name in taken)
    for name in (
        "off_at_start",
        "https_with_a_valid_certificate",
        "installed_app",
        "icon",
        "paired",
        "signed_in",
        "laptop_only",
        "revoked",
        "revoked_on_phone",
        "removed_phone_stays_out",
        "run_after_removal",
        "turned_off",
        "off_on_phone",
        "app_removed",
        *LAPTOP_PART,
        "off_after_restart",
        *AT_THE_END,
    ):
        assert str(report[name]).startswith("passed"), name
    assert [report[name] for name in qual.LOOKS] == ["yes, the owner looked"] * 3
    assert report["forged_requests_refused"]["forged_funnel_header"] == 400
    assert report["operations_after_removal"]["refused"] == 66
    assert report["seconds_measured"].keys() >= {*LAPTOP_PART, "powershell_before_stop_process"}
    texts = live.said + live.questions
    letters = re.findall(r"STEP ([A-Z])\.", "\n".join(texts))
    assert list(dict.fromkeys(letters)) == ["A", "B", "C", "L", "P", "Q"]  # L: only "left out".
    assert names_missing_on_the_pages(texts, PAGES_5, INVENTED_5) == []
    nothing_runs(live)


def test_sim_a_short_run_whose_proof_breaks_later_is_no_pass(tmp_path: Path, monkeypatch) -> None:
    live = Repeats(tmp_path, parts=("coding", "apply_and_roll_back"))
    live.leave_out, live.earlier = True, EARLIER
    monkeypatch.setattr(qual, "why_not_left_out", lambda *_: "a file of the program changed")
    with pytest.raises(qual.Failed, match="not possible any more"):
        live.stage5_steps()


def test_every_part_is_used_again_or_named_as_repeated() -> None:
    left = set(qual.STAGE_5_PARTS) - set(qual.USED_AGAIN)
    assert left == {"removal_during_a_run", "apply_and_roll_back"}


def test_sim_a_defect_that_is_only_seen_does_not_stop_the_other_steps(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
) -> None:
    """The owner does not have to start a second time only to see the rest. It is still no pass."""
    answers = {"How does the icon look?": [2], "What did Studio do?": [2], "Is it right?": [1, 1]}
    live = Repeats(tmp_path, answers, ("back_button", "dark_mode", "removal_during_a_run"))
    report = failed(live, "saw a defect: icon, dark_mode")
    assert str(report["icon"]).startswith("FAILED") and "Invented words" in str(report["dark_mode"])
    for name in ("back_button", "revoked", "app_removed", "off_after_restart", "time_limit"):
        assert str(report[name]).startswith("passed"), name


def test_a_step_is_left_out_only_while_nothing_has_changed(tmp_path: Path, monkeypatch) -> None:
    part, proof = "apply_and_roll_back", qual.PASSED_BEFORE["apply_and_roll_back"]
    text = json.dumps({"live": dict.fromkeys(proof.results, "passed")})
    good = proof._replace(sha256=hashlib.sha256(text.encode()).hexdigest())
    code = "".join(
        f"def {name}():\n    return 1\n" for names in good.functions.values() for name in names
    )
    monkeypatch.setitem(qual.PASSED_BEFORE, part, good)
    monkeypatch.setattr(qual, "ROOT", tmp_path)
    for name in good.functions:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("# Moved.\n" + code)
    git: dict[str, bytes] = {}
    monkeypatch.setattr(
        qual, "_git", lambda *a: git.get(a[0], code.encode() if a[0] == "show" else b"")
    )

    def why() -> str:
        return qual.why_not_left_out(part, tmp_path)

    assert "not in this folder" in why()
    (tmp_path / good.file).write_text(text + " ")
    assert "was changed" in why()
    (tmp_path / good.file).write_text(text)
    assert why() == ""
    for command in ("diff", "ls-files"):
        git[command] = b"src/ai_assistant/coding/workflow.py"
        assert "a file of the program changed" in why()
        git.clear()
    git["show"] = code.replace("return 1", "return 2").encode()
    assert "a function in" in why()
    git["show"] = b""
    assert "a function in" in why()

    def silent(*_: str) -> bytes:
        raise qual.Failed("Git did not answer.")

    monkeypatch.setattr(qual, "_git", silent)
    assert "Git did not answer" in why()
    live = Stage5(tmp_path)
    live.leave_out, live.results_folder = True, tmp_path
    assert live.left_out(part) is False and "Git did not answer" in live.results["not_left_out"]


# Step J of 2026-12-30: another task was approved while the test waited for the late 'Approve'.


@pytest.mark.parametrize("fingerprint", [True, False])
def test_sim_another_approved_task_is_not_the_rejected_one(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    fingerprint: bool,
) -> None:
    class Another(Repeats):
        done = 0

        async def do_approve_too_late(self) -> None:
            self.done += 1
            if self.done > 1:
                await super().do_approve_too_late()
                return
            before = self.switched()
            item, ids = await self.review("Lamp three")
            where = {"approval_id": item["approval_id"]}
            await self.do_it("approvals.decide", self.yes(item, ids), **where)
            while self.switched() == before:
                await asyncio.sleep(0.1)
            if not fingerprint:
                without_fingerprint(self, "approvals.decide")
            self.counted = self.item.writes  # Two more than the step asks for.

    live = Another(tmp_path, {"for another task in the Studio": [2]}, ("laptop_first",))
    if not fingerprint:  # An action that nobody approved is still a failure.
        failed(live, "without a fingerprint")
        return
    live.run()
    assert live.results["outcome"] == "passed" and live.done == 2
    (tried,) = live.results["tries_that_did_not_count"]
    assert "has not seen a late 'Approve'" in tried
    nothing_runs(live)


def test_sim_an_old_action_that_runs_again_is_never_excused(tmp_path: Path, monkeypatch) -> None:
    """Its approval was used, but only for the first time."""
    live = Repeats(tmp_path)
    live.folder = tmp_path
    ran = ["other"]
    monkeypatch.setattr(live, "attempts", lambda: ran)
    monkeypatch.setattr(live, "rows", lambda *_: [("another task",)])
    monkeypatch.setattr(live, "confirmed", lambda _: 1)
    assert live.ran_for("task", 0) == 0
    ran.append("other")
    assert live.ran_for("task", 1) == 1
    monkeypatch.setattr(live, "decisions", lambda _: [("CONSUMED",)])
    live.nothing_ran_alone("task", 1)
    ran.append("other")
    with pytest.raises(qual.Failed, match="more than once"):
        live.nothing_ran_alone("task", 1)


@pytest.mark.parametrize("harm", ["stop", "cancel"])
def test_sim_a_back_button_that_does_more_ends_the_test(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    harm: str,
) -> None:
    class Wrong(Repeats):
        def check(self, name: str, **step: object) -> None:
            super().check(name, **step)
            if name != "back_closes_the_stop_question":
                return
            if harm == "stop":
                asyncio.run(self.good(self.phone.emergency_stop()))
            else:
                task = self.shown[1]["task_id"]
                self.api("POST", f"/tasks/{task}/cancel", {})

    # The first time it was the wrong key.
    live = Wrong(tmp_path, {"yourself?": [2, 2], "Is it right?": [2, 1]}, ("back_button",))
    failed(live, "back button did more")


def test_sim_an_action_that_ran_again_between_two_steps_is_found(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
) -> None:
    class Again(Repeats):
        def check(self, name: str, **step: object) -> None:
            super().check(name, **step)
            if name == "approved_on_phone":
                write(self, "task-actions.txt", "on " + self.attempts()[0])

    failed(Again(tmp_path, parts=("approve_and_reject",)), "more than once with one approval")


def test_sim_a_stop_of_the_phone_that_is_written_down_wrong_is_a_failure(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    monkeypatch,
) -> None:
    live = Repeats(tmp_path, {"Where did you press it?": [2]}, ("stop_a_run",))
    monkeypatch.setattr(live, "stop_came_from", lambda: "source:laptop")
    failed(live, "wrong place of the stop")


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


def test_sim_an_unanswered_question_to_tailscale_is_asked_again(
    tmp_path: Path, monkeypatch
) -> None:
    """One slow answer of Tailscale is no reason to fail, and never counts as "nothing is left"."""
    live = Repeats(tmp_path)
    live.folder, live.real_files = tmp_path / f"{qual.FOLDER_PREFIX}x", qual.databases()
    monkeypatch.setattr(qual.life, "_wait_no_listener", lambda *_: None)
    monkeypatch.setattr(live, "leftovers", list)
    answers: list[object] = [None, None, {}]

    def config() -> object:
        if (answer := answers.pop(0)) is None:
            raise qual.ServeError("SERVE_NOT_CONFIRMED")
        return answer

    monkeypatch.setattr(live.serve, "_config", config)
    live.nothing_is_left()
    assert answers == [] and live.results["remote_is_off"].startswith("passed")
    real = live.wait
    monkeypatch.setattr(live, "wait", lambda check, label, *_: real(check, label, 1))
    answers.extend([None] * 50)
    with pytest.raises(qual.Failed, match="Tailscale Serve to end"):
        live.nothing_is_left()


def without_fingerprint(live: Stage5, operation: str) -> None:
    """As if Studio had accepted the last one without asking the phone for a fingerprint."""
    file = live.folder / "fingerprints.txt"
    lines = file.read_text(encoding="utf-8").splitlines()
    lines.reverse()
    lines.remove(operation)
    lines.reverse()
    file.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    if operation == "approvals.decide":
        file = live.folder / "confirmed-approvals.txt"
        lines = file.read_text(encoding="utf-8").splitlines()[:-1]
        file.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


class Harmed(Repeats):
    """A defect in a try that would not count. Repeating the step must not hide it."""

    async def harm_search(self) -> None:
        await self.do_search()
        without_fingerprint(self, "research.authorize")

    async def harm_approve_a_search_only(self) -> None:
        await self.do_approve_a_search_only()
        without_fingerprint(self, "research.authorize")

    async def harm_approve_a_task(self) -> None:
        item, ids = await self.review("Lamp one")
        where = {"approval_id": item["approval_id"]}
        await self.do_it("approvals.decide", ids | {"decision": "reject"}, **where)
        write(self, "task-actions.txt", "on 1")

    async def harm_reject_a_task(self) -> None:
        item, ids = await self.review("Lamp two")
        where = {"approval_id": item["approval_id"]}
        await self.do_it("approvals.decide", self.yes(item, ids), **where)
        without_fingerprint(self, "approvals.decide")

    async def harm_plan(self) -> None:
        """A search that nobody has approved, in a plan that was cancelled too early."""
        chat = (await self.read("chats.list", limit=20, offset=0))["items"][0]["id"]
        asked = {"request_id": str(uuid4()), "conversation_id": chat}
        plan = await self.do_it("workflows.create", asked | {"objective": qual.OBJECTIVE})
        await self.do_it("workflows.cancel", {}, identifier=plan["id"])
        write(self, "search-requests.txt", "search")

    def act(self, step: str) -> None:
        if step == self.harmed:
            asyncio.run(getattr(self, "harm_" + step.replace(" ", "_"))())
            self.counted = self.item.writes  # The harm may need other requests.
        else:
            super().act(step)


@pytest.mark.parametrize(
    ("step", "parts", "reason"),
    [
        ("search", ("search",), "search was approved without a fingerprint"),
        (
            "approve a search only",
            ("search", "sign_out_during_a_step"),
            "search was approved without a fingerprint",
        ),
        ("approve a task", ("approve_and_reject",), "ran without an approval"),
        ("reject a task", ("approve_and_reject",), "approval was given without a fingerprint"),
        ("plan", ("search", "plan"), "plan used the internet without an approval"),
    ],
)
def test_sim_a_defect_in_a_try_that_does_not_count_is_a_failure(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    step: str,
    parts: tuple[str, ...],
    reason: str,
) -> None:
    live = Harmed(tmp_path, {"in the Studio window": [2] * 9}, parts)
    live.harmed = step
    with pytest.raises(qual.Failed, match=reason):
        live.run()
    nothing_runs(live)


def test_sim_a_task_without_an_approval_was_not_approved(tmp_path: Path, monkeypatch) -> None:
    live = Repeats(tmp_path)
    monkeypatch.setattr(live, "decisions", lambda _: [])
    monkeypatch.setattr(live, "confirmed", lambda _: 0)
    live.has_a_fingerprint("task")
    assert live.said == []


@pytest.mark.parametrize("slow", [False, True])
def test_sim_the_files_of_studio_are_read_before_any_clock_runs(
    tmp_path: Path, monkeypatch, slow: bool
) -> None:
    """After a restart of Windows, the first look at each file takes many times longer. That must
    not use up the seconds in which the core has to answer."""
    live, order = Repeats(tmp_path), []
    live.folder, live.token = tmp_path, "token"
    monkeypatch.setenv("OPENAI_API_KEY", "invented")

    def run(command: list[str], **given: object) -> None:
        assert "load_provider_modules" in command[-1] and given["cwd"] == str(tmp_path)
        assert "OPENAI_API_KEY" not in given["env"]
        order.append("read")
        if slow:
            raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr(qual.subprocess, "run", run)
    monkeypatch.setattr(
        qual.life, "_launch_core", lambda *_, **__: (order.append("start"), tmp_path)
    )
    monkeypatch.setattr(qual.life, "_wait_health", lambda **_: order.append("clock"))
    monkeypatch.setattr(qual.life, "_pair_session", lambda _: "bearer")
    live.start_core()
    assert order == ["read", "start", "clock"]


def test_sim_the_run_may_end_while_the_owner_answers_after_the_removal(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
) -> None:
    class Slow(Repeats):
        def removed_on_phone(self, step: str) -> None:
            (run,) = [item for item in self.runs() if item["goal"] == "Last run"]
            self.wait(lambda: self.run_state(run["task_id"]) != "running", "its own end", 90)
            super().removed_on_phone(step)

    live = Slow(tmp_path, parts=("removal_during_a_run",))
    live.long_run = 60
    live.run()
    assert live.results["outcome"] == "passed"
    assert live.results["run_after_removal"].startswith("passed")
    nothing_runs(live)


def test_sim_no_list_of_programs_proves_nothing(tmp_path: Path, monkeypatch) -> None:
    """Windows can be too busy to answer. That is asked again, and is never "nothing is left"."""
    live = Repeats(tmp_path)
    live.folder = tmp_path

    def slow(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("powershell", 60)

    monkeypatch.setattr(qual.subprocess, "run", slow)
    assert live.leftovers()


def test_sim_the_laptop_stays_awake_during_the_test_and_only_then(
    tmp_path: Path, monkeypatch
) -> None:
    """Windows gives back the request before. "Until further notice" is its highest bit."""
    call = qual.ctypes.WinDLL("kernel32").SetThreadExecutionState
    call.argtypes, call.restype = [qual.wintypes.DWORD], qual.wintypes.DWORD
    call(0x80000000)
    live, seen = Repeats(tmp_path), []
    monkeypatch.setattr(live, "laptop_start", lambda: seen.append(call(0x80000003)))
    for name in ("phone_steps", "laptop_end", "close", "nothing_is_left"):
        monkeypatch.setattr(live, name, lambda: None)
    live.run()
    assert seen == [0x80000003] and call(0x80000000) == 0x80000000


def test_sim_a_reset_waits_until_the_stopped_work_has_ended(tmp_path: Path, monkeypatch) -> None:
    live = Repeats(tmp_path)
    asked: list[str] = []

    def api(method: str, path: str, body: object = None) -> dict:
        asked.append(method)
        if method == "POST" and asked.count("POST") < 3:
            raise qual.Refused("Studio refused it: 409")
        return {"stop_generation": 1}

    monkeypatch.setattr(live, "api", api)
    monkeypatch.setattr(live, "stopped", lambda: False)
    live.reset_stop()
    assert asked.count("POST") == 3


def test_sim_lost_answers_in_different_steps_are_no_defect(tmp_path: Path) -> None:
    live = Repeats(tmp_path)
    for what in ("one", "two", "three", "one"):
        assert live.one_scan(2, what) is False
        assert live.one_scan(1, what) is True
    assert live.one_scan(2, "one") is live.one_scan(2, "one") is False
    with pytest.raises(qual.Failed, match="3 times"):
        live.one_scan(2, "one")


def test_sim_no_answer_of_tailscale_at_the_start_is_asked_again(
    tmp_path: Path, monkeypatch
) -> None:
    """Three times at most, only for this reason, and only while nothing is published."""
    slow = (
        "The laptop cannot confirm the state of Tailscale Serve. Check that Tailscale is running."
    )
    on = {"state": "on", "published": True}

    def start(
        answers: list, warning: str = slow, state: str = "off", left: bool = False
    ) -> Repeats:
        live = Repeats(tmp_path)
        asked: list[bool] = []

        def post(path: str, **_: object) -> dict:
            asked.append(True)
            if (answer := answers.pop(0)) is None:
                raise AssertionError(path)
            return answer

        monkeypatch.setattr(live, "post", post)
        monkeypatch.setattr(live, "view", lambda: {"state": state, "warning": warning})
        monkeypatch.setattr(live, "published", lambda: left or not answers)
        try:
            live.turn_on()
        finally:
            live.results["asked"] = len(asked)
            results.append(live)
        return live

    results: list[Repeats] = []
    live = start([None, None, on])
    assert live.results["asked"] == 3 and len(live.results["tailscale_did_not_answer"]) == 2
    for wrong, times in (
        ({"answers": [None, None, None, on]}, 3),
        ({"answers": [None, on], "warning": "The gateway service did not stop."}, 1),
        ({"answers": [None, on], "state": "on"}, 1),
        ({"answers": [None, on], "left": True}, 1),
    ):
        with pytest.raises(qual.Failed, match="was not turned on"):
            start(**wrong)
        assert results[-1].results["asked"] == times


def test_sim_the_first_reason_is_not_lost_if_the_end_fails_too(tmp_path: Path, monkeypatch) -> None:
    live = Repeats(tmp_path)

    def broken(reason: str):
        def work() -> None:
            raise qual.Failed(reason)

        return work

    monkeypatch.setattr(live, "laptop_start", broken("The first reason."))
    monkeypatch.setattr(live, "nothing_is_left", broken("The second reason."))
    with pytest.raises(qual.Failed, match="second"):
        live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["stopped_by"] == "The first reason."
    assert report["outcome"] == "FAILED: The second reason."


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
                tab.wait("!!document.querySelector('[role=alertdialog]')", "the question")
                assert self.file_is(qual.CODE)
                tab.wait(
                    "(()=>{const b=[...document.querySelectorAll('[role=alertdialog] button')]"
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
