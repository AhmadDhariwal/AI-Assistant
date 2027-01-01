"""Rehearsal of the owner's live test and of its script. The phone, Tailscale, the owner's answers
and the service account are SIMULATED. Nothing here is a real-phone result."""

import asyncio
import copy
import html
import http.client
import importlib.util
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import pytest
import test_remote_serve as simulated
from rehearsal_core import FIXES, fake_serve
from remote_fixture import LOGIN, TestServe, rig
from soft_phone import SoftPhone

from ai_assistant.remote import host
from ai_assistant.remote.constants import GATEWAY_PORT, PHONE_HOST, PHONE_ORIGIN

ROOT = Path(__file__).resolve().parents[2]
PHONE = "100.99.1.2"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


qual = load("remote_phone_qual")


# The rules that reached the laptop.


def netmap(**changes: object) -> dict[str, object]:
    content = {
        "SelfNode": {"Addresses": ["100.116.244.29/32", "fd7a:115c:a1e0::e228:f41e/128"]},
        "Peers": [
            {"Addresses": [PHONE + "/32", "fd7a:115c:a1e0::1/128"], "Hostinfo": {"OS": "android"}}
        ],
        "PacketFilterRules": [
            {
                "SrcIPs": [PHONE],
                "DstPorts": [{"IP": "100.116.244.29", "Ports": {"First": 443, "Last": 443}}],
                "IPProto": [6],
            }
        ],
    }
    return {**content, **changes}


def test_sim_only_the_exact_policy_is_accepted() -> None:
    assert qual.delivered(netmap(), PHONE) == ""
    masks = netmap()
    masks["PacketFilterRules"][0]["SrcIPs"] = [PHONE + "/32"]
    masks["PacketFilterRules"][0]["DstPorts"][0]["IP"] = "100.116.244.29/32"
    assert qual.delivered(masks, PHONE) == ""
    for changes in (
        {"PacketFilterRules": None},
        {"PacketFilterRules": []},
        {"Peers": []},
        {"Peers": netmap()["Peers"] * 2},
        {"Peers": [{"Addresses": ["100.99.1.3/32"], "Hostinfo": {"OS": "android"}}]},
        {"Peers": [{"Addresses": [PHONE + "/32"], "Hostinfo": {"OS": "windows"}}]},
    ):
        assert qual.delivered(netmap(**changes), PHONE), changes
    for path, value in (
        (("SrcIPs",), ["*"]),
        (("SrcIPs",), [PHONE, "100.99.1.3"]),
        (("SrcIPs",), ["100.99.1.0/24"]),
        (("IPProto",), None),
        (("IPProto",), [6, 17]),
        (("DstPorts",), []),
        (("DstPorts", 0, "IP"), "*"),
        (("DstPorts", 0, "IP"), "100.99.1.9"),
        (("DstPorts", 0, "Ports"), {"First": 0, "Last": 65535}),
        (("DstPorts", 0, "Ports"), {"First": 443, "Last": 8444}),
        (("CapGrant",), [{"Dsts": ["*"]}]),
    ):
        changed = copy.deepcopy(netmap())
        target = changed["PacketFilterRules"][0]
        for name in path[:-1]:
            target = target[name]
        target[path[-1]] = value
        assert qual.delivered(changed, PHONE), path
    extra = netmap()
    extra["PacketFilterRules"] = extra["PacketFilterRules"] * 2
    extra["PacketFilterRules"][1] = {"SrcIPs": ["*"], "DstPorts": [{"IP": "*", "Ports": {}}]}
    assert qual.delivered(extra, PHONE)


def test_sim_policy_text_is_one_exact_permission() -> None:
    text = qual.policy(PHONE)
    content = json.loads(text)
    assert content["acls"] == [
        {"action": "accept", "src": ["phone"], "proto": "tcp", "dst": ["studio-laptop:443"]}
    ]
    assert content["hosts"] == {"phone": PHONE, "studio-laptop": "100.116.244.29"}
    assert [item.rpartition(":")[2] for item in content["tests"][0]["deny"]] == [
        "8000",
        "8444",
        "445",
        "139",
        "11434",
        "49871",
    ]
    assert "*" not in text and "autogroup" not in text and "@" not in text
    for address in ("192.168.1.2", "100.116.244.29", "100.128.0.1", "100.99.1", "x", "::1", ""):
        with pytest.raises(ValueError):
            qual.phone_address(address)


def test_sim_only_a_clear_answer_counts_as_a_closed_policy() -> None:
    class Serve:
        answer: object = None

        def _json(self, *arguments: str) -> object:
            if self.answer is None:
                raise qual.ServeError("SERVE_NOT_CONFIRMED")
            return self.answer

    serve = Serve()
    for answer, closed in (
        ({"PacketFilterRules": None}, True),
        ({"PacketFilterRules": []}, True),
        (netmap(), False),
        ({}, False),
        ({"PacketFilter": None}, False),
        ([], False),
        (None, False),
    ):
        serve.answer = answer
        assert (qual.policy_open(serve) == "") is closed, answer


# The words in the instructions.

PAGES = [
    ROOT / "frontend/src/phone/phone.component.html",
    ROOT / "frontend/src/phone/phone.component.ts",
    ROOT / "frontend/src/app/features/settings/remote-access/remote-access.component.html",
]
# What the owner writes, or what the test core itself invents.
INVENTED = {
    "Invented chat",
    "Invented question",
    "Third question",
    "Third question, try 2",
    "word 30",
    qual.CODING_GOAL,
    qual.CLOUD_TEXT,
}


def names_missing_on_the_pages(
    texts: list[str], pages: list[Path] = PAGES, invented: set[str] = INVENTED
) -> list[str]:
    """Every name in quotes must be on the real page, and what is pressed must be a button."""
    page = html.unescape("\n".join(path.read_text(encoding="utf-8") for path in pages))
    buttons = "\n".join(
        re.findall(r"<(?:button|summary)\b.*?</(?:button|summary)>", page, re.DOTALL)
    )
    text = "\n".join(texts)
    named = set(re.findall(r"(?<![A-Za-z])'([^'\n]+)'(?![A-Za-z])", text)) - invented
    pressed = set(re.findall(r"[Pp]ress (?:the )?'([^'\n]+)'", text)) - invented
    assert named and pressed
    return sorted({n for n in named if n not in page} | {n for n in pressed if n not in buttons})


def test_sim_the_old_question_for_a_phone_that_is_off_is_found_by_this_check() -> None:
    """The page says "Laptop offline". The script once asked for a text that no page had."""
    wrong = ["Press 'Try again'.", "Does the page fail to load, or say 'Not connected'?"]
    assert names_missing_on_the_pages(wrong) == ["Not connected"]
    assert names_missing_on_the_pages(["Press 'Chats now'."]) == ["Chats now"]


def test_sim_an_old_phone_page_is_refused(tmp_path: Path) -> None:
    source, built = tmp_path / "frontend/src/phone", tmp_path / "frontend/dist/phone/browser"
    source.mkdir(parents=True)
    page = source / "phone.component.ts"
    page.write_text("x")
    assert "not built" in qual.page_problem(tmp_path)
    built.mkdir(parents=True)
    (built / "index.html").write_text("x")
    os.utime(page, (1000, 1000))
    assert qual.page_problem(tmp_path) == ""
    os.utime(page, (time.time() + 60,) * 2)
    assert "older than its source" in qual.page_problem(tmp_path)
    os.utime(page, (1000, 1000))
    (source / "phone.component.spec.ts").write_text("x")
    os.utime(source / "phone.component.spec.ts", (time.time() + 60,) * 2)
    assert qual.page_problem(tmp_path) == ""
    assert qual.page_problem() == ""


# The complete live test.


class Item:
    """What the software phone needs, over HTTP only."""

    def __init__(self, live: "Rehearsal") -> None:
        self.live, self.controller = live, self
        self.set_cookie: str | None = None
        self.accepted: list[tuple[str, str, object, dict[str, str]]] = []

    async def start_pairing(self) -> tuple[str, int]:
        reply = self.live.post("/pairing")
        return reply["url"], reply["seconds_left"]

    async def http(self, method: str, path: str, body: object = None, **headers: str):
        connection = http.client.HTTPConnection("127.0.0.1", GATEWAY_PORT, timeout=20)
        try:
            values = {
                "Host": PHONE_HOST,
                "Origin": PHONE_ORIGIN,
                "Tailscale-User-Login": LOGIN,
                "Content-Type": "application/json",
            }
            connection.request(method, path, json.dumps(body), values | headers)
            reply = connection.getresponse()
            self.set_cookie = reply.getheader("Set-Cookie")
            if reply.status == 200:
                self.accepted.append((method, path, body, headers))
            return reply.status, json.loads(reply.read())
        finally:
            connection.close()


class Rehearsal(qual.Live):
    stream_seconds = 3
    long_reply = 12
    slow_presses = 1  # The owner reads the question first. Studio's own mock reply ends after 5 s.
    hold_seconds = 2.0
    warning_seconds = 301
    press_twice = True

    def __init__(
        self, place: Path, answers: dict[str, list[int]] | None = None, stage: int = 2
    ) -> None:
        self.place, self.answers, self.stage = place, answers or {}, stage
        self.questions: list[str] = []
        self.said: list[str] = []
        self.patch = (
            f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); "
            f"import rehearsal_core; rehearsal_core.install({str(place)!r}, {stage}); "
        )
        for name, content in (
            ("status", simulated.STATUS),
            ("prefs", simulated.PREFS),
            ("config", {}),
            ("behaviour", {}),
            ("netmap", netmap()),
        ):
            (place / f"{name}.json").write_text(json.dumps(content))
        (place / "metrics.txt").write_text(
            'tailscaled_inbound_dropped_packets_total{reason="acl"} 7\n'
        )
        super().__init__(place / "report.json")
        self.phone_ip = PHONE
        self.phone = SoftPhone(Item(self))
        self.open_chat = ""

    def make_serve(self):
        return fake_serve(str(self.place))

    def say(self, text: str) -> None:
        self.said.append(text)

    def choose(self, question: str, options: list[str]) -> int:
        """The first answer is the good one, if the test does not say something else."""
        self.questions.append(question)
        self.said.append("\n".join(options))
        # As if the owner had taken more than 15 minutes. Studio limits the sign-ins a minute.
        if len(self.questions) in (1, 6, 11):
            self.bearer = "x" * 43
        if "turn flight mode ON" in question and self.lost_text == "Third question":
            return 2  # Too slow the first time.
        for part, numbers in self.answers.items():
            if part in question and numbers:
                return numbers.pop(0)
        return 1

    def tell(self, question: str) -> str:
        return "Invented words of the owner"

    def pause(self, text: str) -> None:
        self.said.append(text)

    def studio(self, folder: Path, token: str) -> None:
        pass  # The real window is tested in test_remote_browser.py.

    def request(self, method: str, path: str, body: bytes | None, headers: dict[str, str]):
        connection = http.client.HTTPConnection("127.0.0.1", GATEWAY_PORT, timeout=5)
        try:
            values = {"Host": PHONE_HOST, "Tailscale-User-Login": LOGIN, **headers}
            connection.request(method, path, body, values)
            reply = connection.getresponse()
            return reply.status, reply.read().decode()
        finally:
            connection.close()

    def revoke(self, step: str, *after: Callable[[], None]) -> None:
        # A sign-in that was started before the removal and is finished after it.
        self.open_challenge = asyncio.run(self.phone.challenge())
        super().revoke(step, *after)

    def old_keys(self) -> str:
        """SIMULATED: only the software phone can use its keys once more."""
        asyncio.run(self.use_old_keys())
        return "passed, SIMULATED with the software phone: session, device key, repeated request"

    async def use_old_keys(self) -> None:
        phone, item = self.phone, self.phone.item
        assert phone.session and phone.binding
        repeated = next(entry for entry in item.accepted if entry[1].endswith("/remote.sign_in"))
        proof = phone.sign_in_body(self.open_challenge)
        signature = phone.signed("remote.sign_in", proof, binding="")
        for call, answer in (
            (phone.read("remote.session"), (401, "UNAUTHORIZED")),
            (phone.act("remote.sign_out", {}), (401, "UNAUTHORIZED")),
            (phone.send("remote.sign_in", proof, **signature), (401, "SIGN_IN_FAILED")),
            (item.http(*repeated[:3], **repeated[3]), (401, "SIGN_IN_FAILED")),
            (
                phone.emergency_stop(),
                (403, "NOT_ENABLED") if self.stage == 2 else (401, "UNAUTHORIZED"),
            ),
        ):
            status, reply = await call
            assert (status, reply["error"]["code"]) == answer

    def end_serve_command(self) -> float:
        moment = time.perf_counter()
        for file in self.place.glob("fg-*.json"):
            os.kill(int(file.stem[3:]), 9)
        return moment

    def stop_gateway(self) -> float:
        moment = time.perf_counter()
        os.kill(host.listeners(GATEWAY_PORT)[0][1], 9)
        return moment

    # What the owner does on the phone.

    def act(self, step: str) -> None:
        asyncio.run(getattr(self, "do_" + step.replace(" ", "_"))())

    async def good(self, call) -> dict[str, object]:
        status, reply = await call
        assert status == 200, reply
        return reply

    async def do_pair(self) -> None:
        number = await self.phone.present()
        assert self.view()["pairing"]["number"] == number
        self.post("/pairing/decision", number=number, accept=True)

    async def do_sign_in(self) -> None:
        await self.good(self.phone.sign_in())

    async def do_sign_out(self) -> None:
        await self.good(self.phone.act("remote.sign_out", {}))
        self.phone.session = self.phone.binding = ""

    async def do_stream(self) -> None:
        threading.Thread(target=self.read_stream, daemon=True).start()

    do_stream_again = do_stream

    async def do_sign_in_after_removal(self) -> None:
        status, reply = await self.phone.send("remote.sign_in_start", {})
        assert (status, reply["error"]["code"]) == (409, "NOT_PAIRED")

    def read_stream(self) -> None:
        from test_remote_phones import open_stream, until_closed

        until_closed(open_stream(self.phone, GATEWAY_PORT))

    async def do_read(self) -> None:
        phone = self.phone
        (chat,) = (await self.good(phone.read("chats.list", limit=20, offset=0)))["items"]
        detail = await self.good(phone.read("chats.read", conversation_id=chat["id"], limit=50))
        assert [item["role"] for item in detail["messages"]] == ["user", "assistant"]
        (task,) = (await self.good(phone.read("tasks.list", limit=20, offset=0)))["items"]
        await self.good(phone.read("tasks.read", task_id=task["task_id"]))
        (coding,) = (await self.good(phone.read("coding.list")))["items"]
        assert coding["goal"] == qual.CODING_GOAL
        shown = await self.good(phone.read("coding.read", task_id=coding["task_id"]))
        assert shown["changed_file_count"] == 0 and "Invented result." not in json.dumps(shown)
        await self.good(phone.read("workflows.list"))
        assert (await self.good(phone.read("system.status")))["stop_active"] is False
        status, reply = await phone.act("chats.create", {"title": "No"}, idempotency_key="k")
        assert (status, reply["error"]["code"]) == (403, "NOT_ENABLED")

    async def do_stop(self) -> None:
        await asyncio.sleep(6 if self.slow_presses else 0.5)
        self.slow_presses = 0
        started = time.monotonic()
        assert (await self.good(self.phone.emergency_stop()))["stop_active"] is True
        assert time.monotonic() - started < 3
        if self.press_twice:
            await self.good(self.phone.emergency_stop())

    async def do_warning(self) -> None:
        assert 0 < (await self.good(self.phone.read()))["seconds_left"] <= 300

    async def create(self) -> int:
        made = await self.good(
            self.phone.act("chats.create", {"title": "New chat"}, idempotency_key=uuid4().hex)
        )
        self.open_chat = made["id"]
        return made["revision"]

    async def message(self, text: str, **more: object) -> tuple[dict[str, object], dict[str, str]]:
        params = {"conversation_id": self.open_chat}
        detail = await self.good(self.phone.read("chats.read", **params))
        body = {"text": text, "expected_revision": detail["revision"], "mode": "conversation"}
        return body | {"include_history": True} | more, params

    async def write_text(self, text: str) -> str:
        body, params = await self.message(text)
        key = uuid4().hex
        sent = await self.good(
            self.phone.act("chats.send", body, params=params, idempotency_key=key)
        )
        return sent["turn_id"]

    async def do_cloud(self) -> str:
        asked = self.cloud_requests()
        await self.create()
        phone = self.phone
        (model,) = (await self.good(phone.read("remote.models")))["models"]
        assert model["kind"] == "cloud"
        body, params = await self.message("Cloud question")
        draft = {name: value for name, value in body.items() if name != "mode"}
        draft["profile_key"] = model["profile_key"]
        review = await self.good(phone.act("chats.consent_review", draft, params=params))
        consent = draft | {"confirmed": True, "review_digest": review["context_digest"]}
        assert self.cloud_requests() == asked
        token = (await self.good(phone.confirm("chats.consent", params, consent)))["confirmation"]
        given = await self.good(
            phone.act("chats.consent", consent, params=params, confirmation=token)
        )
        body |= {
            "provider_profile": model["profile_key"],
            "consent_id": given["consent_id"],
            "consent_digest": given["context_digest"],
        }
        sent = await self.good(
            phone.act(
                "chats.send",
                body,
                params=params,
                idempotency_key=uuid4().hex,
                confirmation=token,
            )
        )
        return sent["turn_id"]

    async def do_new_chat(self) -> None:
        revision = await self.create()
        await self.good(
            self.phone.act(
                "chats.rename",
                {"title": "Phone test", "expected_revision": revision},
                params={"conversation_id": self.open_chat},
            )
        )

    def follow(self, turn: str, until: bytes = b"") -> bytes:
        """The live reply, up to some text or to its end."""
        return self.stream_of(
            "chats.events", {"conversation_id": self.open_chat, "turn_id": turn}, until
        )

    def stream_of(self, operation: str, params: dict[str, str], until: bytes = b"") -> bytes:
        headers = self.phone.signed_in() | self.phone.signed(operation, None, params=params)
        values = {
            "Host": PHONE_HOST,
            "Origin": PHONE_ORIGIN,
            "Tailscale-User-Login": LOGIN,
            "Content-Type": "application/json",
        }
        connection = http.client.HTTPConnection("127.0.0.1", GATEWAY_PORT, timeout=30)
        content = b""
        try:
            path, body = f"/v1/op/{operation}", json.dumps({"params": params, "body": None})
            connection.request("POST", path, body, values | headers)
            reply = connection.getresponse()
            assert reply.status == 200
            while (part := reply.read1(4096)) and (not until or until not in content):
                content += part
        except (OSError, http.client.HTTPException):
            assert not until, content  # Cut off by the laptop.
        finally:
            connection.close()
        return content

    async def do_send(self) -> None:
        self.set("reply", 3)
        text = self.follow(await self.write_text("Invented question"))
        assert text.count(b"word ") == 6 and b"event: done" in text

    async def do_send_and_stop(self) -> None:
        turn = await self.write_text("Second question")
        self.follow(turn, b"word 2 ")
        params = {"conversation_id": self.open_chat}
        await self.good(self.phone.act("chats.stop", {"turn_id": turn}, params=params))

    async def do_send_in_flight_mode(self) -> None:
        """The connection is cut before the answer has arrived."""
        # The reply to one try is still running when the next one could start.
        self.set("reply", 3)
        body, params = await self.message(self.lost_text)
        self.cut_off("chats.send", body, uuid4().hex, params)

    def cut_off(self, operation: str, body: dict, key: str, params: dict | None = None) -> None:
        params = params or {}
        headers = self.phone.signed_in() | self.phone.signed(
            operation, body, params=params, idempotency_key=key
        )
        values = {
            "Host": PHONE_HOST,
            "Origin": PHONE_ORIGIN,
            "Tailscale-User-Login": LOGIN,
            "Content-Type": "application/json",
        }
        connection = http.client.HTTPConnection("127.0.0.1", GATEWAY_PORT, timeout=1)
        content = json.dumps({"params": params, "body": body})
        connection.request("POST", f"/v1/op/{operation}", content, values | headers)
        try:
            answer = connection.getresponse()
        except TimeoutError:
            pass
        else:
            pytest.fail(f"The laptop answered at once: {answer.status} {answer.read()!r}")
        finally:
            connection.close()

    async def do_get_ready_again(self) -> None:
        pass

    async def do_look_again(self) -> None:
        detail = await self.good(self.phone.read("chats.read", conversation_id=self.open_chat))
        texts = [item["content"] for item in detail["messages"]]
        assert texts.count("Third question") == texts.count("Third question, try 2") == 1

    async def do_send_and_follow(self) -> None:
        turn = await self.write_text("Last question")
        threading.Thread(target=self.follow, args=(turn,), daemon=True).start()


@pytest.fixture
def free_ports() -> None:
    if host.listeners(8000) or host.listeners(GATEWAY_PORT):
        pytest.skip("Studio is running. The rehearsal needs ports 8000 and 8444.")
    if not (ROOT / "frontend/dist/ai-assistant/browser").is_dir():
        pytest.skip("Run npm run build first.")


@pytest.mark.parametrize("stage", [2, 3, 4])
async def test_real_gateway_refuses_strangers_at_every_stage(free_ports: None, stage: int) -> None:
    """The denied requests of the Stage 1 checks, which run again after each new gateway."""
    log: list[str] = []
    serve = TestServe(log)
    serve.login, serve.publishes = None, False  # As in the Stage 1 checks: nothing is published.
    fixes = FIXES[stage]
    async with rig(
        stage=stage, fixes=fixes, phones=True, serve=serve, port=GATEWAY_PORT, many=True
    ) as item:
        await item.on()
        found = await asyncio.to_thread(qual.life._run_remote_denied_checks, stage)
        assert found["emergency_stop"][0] == (403 if stage == 2 else 401)
        assert item.calls == []


LAPTOP_PART = ("gateway_stopped", "serve_command_ended", "core_ended", "time_limit")
STEPS = {
    2: ("stream", "revoked"),
    3: ("emergency_stop", "emergency_stop_again", "emergency_stop_without_session"),
    4: ("cloud_message", "lost_connection", "revoked"),
}
QUESTIONS = {2: 8, 3: 11, 4: 10}


@pytest.mark.parametrize("stage", STEPS)
def test_sim_rehearsal_of_the_whole_live_test(tmp_path: Path, free_ports: None, stage: int) -> None:
    live = Rehearsal(tmp_path, stage=stage)
    live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert (report["outcome"], report["stage"]) == ("passed", stage)
    assert [name for name, value in report.items() if str(value).startswith("NOT RUN")] == [
        "second_device",
        "power_cut",
        "battery_day",
    ]
    for name in ("paired", "signed_in", *STEPS[stage], "turned_off", *LAPTOP_PART):
        assert str(report[name]).startswith("passed"), name
    assert len(live.questions) == QUESTIONS[stage]
    # One question for each port, in this order. Pages on 445 and 139 would prove nothing.
    assert [name for name in report if name.startswith("port_")] == (
        ["port_8000_closed", "port_8444_closed", "port_11434_closed"] if stage == 2 else []
    )
    if stage == 2:
        for moment in ("before", "after"):
            found = report[f"ports_{moment}_step_f"]
            assert found["listeners"]["8000"][0]["address"] == "127.0.0.1"
            assert found["listeners"]["8444"][0]["address"] == "127.0.0.1"
            assert found["dropped_by_policy"] == 7
        assert report["phone_connections"]["found"] == []
    if stage != 3:
        assert report["sign_in_start_after_removal"] == "passed, refused with NOT_PAIRED"
        assert report["operations_after_removal"]["refused"] == 66
        assert report["old_keys_after_removal"].startswith("passed, SIMULATED")
    assert report["tested"].keys() == qual.PARTS.keys()
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
    content = (tmp_path / "report.json").read_text() + (tmp_path / "audit.txt").read_text()
    for secret in (live.phone.binding, live.phone.number, live.bearer, LOGIN, PHONE):
        assert secret and secret not in content
    events = [json.loads(line)[0] for line in (tmp_path / "audit.txt").read_text().splitlines()]
    assert events.count("remote_pairing_completed") == 1
    assert events.count("remote_sign_in") == (1 if stage == 2 else 2)
    assert events.count("remote_phone_revoked") == (stage != 3)
    for event in ("remote_lost", "remote_publishing_ended", "remote_expired", "remote_off"):
        assert event in events
    texts = live.said + live.questions
    letters = re.findall(r"STEP ([A-Z])(?:\.|, address 1 )", "\n".join(texts))
    assert letters == [chr(65 + number) for number in range(len(letters))]
    assert names_missing_on_the_pages(texts) == []


class Slow(qual.Live):
    """Only the steps in which the owner has to be quick. Nothing is started."""

    hold_seconds = 0

    def __init__(self, folder: Path, arrive: list[int], quick: list[int], ended: int = 0) -> None:
        super().__init__(folder / "report.json")
        self.folder = folder
        self.arrive, self.quick, self.ended = arrive, quick, ended
        self.stored, self.said = 5, []
        self.restarts = 0

    def make_serve(self):
        return None

    def say(self, text: str) -> None:
        self.said.append(text)

    def choose(self, question: str, options: list[str]) -> int:
        return self.quick.pop(0) if "turn flight mode ON" in question else 1

    def act(self, step: str) -> None:
        if step == "send in flight mode":
            self.stored += self.arrive.pop(0)

    def user_messages(self) -> int:
        return self.stored

    def reply_ended(self) -> bool:
        return True

    def restart(self, name: str, **options: object) -> None:
        self.restarts += 1
        if self.restarts <= self.ended:
            raise qual.Ended("Remote access ended before the sign-in.")


@pytest.mark.parametrize(
    "ended", ["INTERRUPTED", "COMPLETED", "FAILED", None], ids=lambda value: value or "no answer"
)
def test_sim_only_a_reply_that_was_cut_off_proves_a_stop(
    tmp_path: Path, monkeypatch, ended
) -> None:
    """A reply that ended by itself at the same moment is no proof that the stop works."""
    live = Slow(tmp_path, [], [])
    pressed = threading.Event()
    live.invented = "chat"
    monkeypatch.setattr(live, "act", lambda step: pressed.set())
    monkeypatch.setattr(live, "stopped", pressed.is_set)
    monkeypatch.setattr(live, "reply_running", lambda: not pressed.is_set())

    def write(chat: str, text: str) -> str:
        pressed.wait(5)
        if ended is None:
            raise qual.Failed("Studio refused it")
        return ended

    monkeypatch.setattr(live, "write", write)
    if ended == "INTERRUPTED":
        live.stop_from_phone("emergency_stop", "stop", "Press it")
        assert live.results["emergency_stop"].startswith("passed")
    else:
        with pytest.raises(qual.Failed, match=ended or "no answer"):
            live.stop_from_phone("emergency_stop", "stop", "Press it")
        assert "emergency_stop" not in live.results


def test_sim_the_mock_reply_of_the_test_runs_longer_than_the_owner_needs(
    tmp_path: Path, monkeypatch
) -> None:
    from ai_assistant.llm import adapters, gateway

    monkeypatch.setattr(adapters, "_mock_stream", adapters._mock_stream)
    monkeypatch.setattr(gateway, "OFFLINE_SECONDS", gateway.OFFLINE_SECONDS)
    sys.modules["remote_phone_core"]._slow_replies(tmp_path)
    assert gateway.OFFLINE_SECONDS > qual.LONG_REPLY == qual.Live.long_reply


def test_sim_only_a_stopped_reply_counts_as_stopped(tmp_path: Path, monkeypatch) -> None:
    """Stage 4, Step G. A reply that ended by itself is tried again, and a failed one is no pass."""
    for ends, passed in (
        (["INTERRUPTED"], True),
        (["COMPLETED", "INTERRUPTED"], True),
        (["COMPLETED"] * 3, False),
        (["FAILED"], False),
    ):
        live = Slow(tmp_path, [], [])
        left = iter(ends)

        def send(step: str, live=live) -> None:
            live.stored += 1

        monkeypatch.setattr(live, "act", send)
        monkeypatch.setattr(live, "last_turn", lambda left=left: next(left))
        # One wrong press, on Emergency Stop: the laptop resets it, and the try is repeated.
        wrong = [True] if ends == ["COMPLETED", "INTERRUPTED"] else []
        monkeypatch.setattr(live, "stopped", lambda wrong=wrong: bool(wrong))
        monkeypatch.setattr(live, "reset_stop", wrong.clear)
        if passed:
            live.stopped_message()
            assert live.results["reply_stopped"].startswith("passed") and next(left, None) is None
        else:
            with pytest.raises(qual.Failed, match="not stopped"):
                live.stopped_message()


def test_sim_a_lost_connection_can_be_tried_again(tmp_path: Path) -> None:
    # Flight mode first came too early, then too late, and then at the right moment.
    live = Slow(tmp_path, [0, 1, 1], [1, 2, 1])
    live.lost_connection()
    assert live.results["lost_connection"].startswith("passed")
    text = "\n".join(live.said)
    assert "had not left the phone" in text and "came too late" in text
    assert live.lost_text == "Third question, try 3"
    with pytest.raises(qual.Failed, match="three times"):
        Slow(tmp_path, [0, 0, 0], [1, 1, 1]).lost_connection()
    # Not being sure repeats the step as often as needed, and never ends the test.
    unsure = Slow(tmp_path, [1, 1, 1, 1, 1], [3, 3, 3, 3, 1])
    unsure.lost_connection()
    assert unsure.lost_text == "Third question, try 5"
    with pytest.raises(qual.Failed, match="more than one"):
        Slow(tmp_path, [2], [1]).lost_connection()


def test_sim_the_short_period_can_start_again(tmp_path: Path) -> None:
    live = Slow(tmp_path, [], [], ended=2)
    live.time_warning()
    assert live.restarts == 3 and "They start again" in "\n".join(live.said)
    with pytest.raises(qual.Failed, match="three times"):
        Slow(tmp_path, [], [], ended=3).time_warning()


def test_sim_a_removal_without_an_open_stream_is_no_proof(tmp_path: Path, monkeypatch) -> None:
    live = Slow(tmp_path, [], [])
    monkeypatch.setattr(live, "connections", set)
    monkeypatch.setattr(live, "post", lambda *_: {"phone": None})
    with pytest.raises(qual.Failed, match="No stream was open"):
        live.revoke("STEP H")


def test_sim_an_old_stream_does_not_hide_the_new_one(tmp_path: Path, monkeypatch) -> None:
    live = Slow(tmp_path, [], [])
    for phone, wanted in ((None, False), ({"streams": 0}, False), ({"streams": 2}, True)):
        monkeypatch.setattr(live, "view", lambda phone=phone: {"phone": phone})
        assert live.streaming() is wanted


def test_sim_a_stream_that_was_cut_off_is_not_ten_minutes(tmp_path: Path, monkeypatch) -> None:
    live = Slow(tmp_path, [], [])
    monkeypatch.setattr(qual.time, "sleep", lambda _: None)
    live.stream_seconds = 60
    # The old stream of a reload may still end first. A second one later means a cut.
    for counts, message in (([2, 1, 1, 2], "interrupted"), ([1, 1, 0], "interrupted")):
        left = iter(counts)
        monkeypatch.setattr(live, "streams", lambda left=left: next(left))
        with pytest.raises(qual.Failed, match=message):
            live.stage2_steps()
        assert "stream" not in live.results


def test_sim_only_a_refused_sign_in_is_repeated(tmp_path: Path, monkeypatch) -> None:
    live = Slow(tmp_path, [], [])
    live.bearer = "old"
    monkeypatch.setattr(qual.life, "_pair_session", lambda token: "new")
    used: list[str] = []

    def call(bearer: str) -> str:
        used.append(bearer)
        if bearer == "old":
            raise AssertionError("GET /x returned 401: {}")
        return bearer

    assert live.signed(call) == "new" and used == ["old", "new"]

    def broken(bearer: str) -> str:
        used.append(bearer)
        raise AssertionError("POST /x returned 409: {}")

    with pytest.raises(AssertionError, match="409"):
        live.signed(broken)
    assert used == ["old", "new", "new"]


# The question, the answers, and the name of the result that then fails.
BAD_ANSWERS = [
    ("Test stream", [2, 1], "stream_counted"),
    ("at this address", [1, 2, 1], "port_8444_closed"),
    ("after you pressed the button", [2, 3, 1], "removed_phone_stays_out"),
]


@pytest.mark.parametrize(("part", "numbers", "name"), BAD_ANSWERS)
def test_sim_a_bad_answer_stops_and_turns_everything_off(
    tmp_path: Path, free_ports: None, part: str, numbers: list[int], name: str
) -> None:
    # The second number of a bad answer confirms it. It belongs to another question.
    live = Rehearsal(tmp_path, {part: numbers[:-1], "Is it right?": numbers[-1:]})
    with pytest.raises(qual.Failed, match=name):
        live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert "FAILED" in report["outcome"] and "Invented words" in report[name]
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []


@pytest.mark.parametrize("stage", [2, 3, 4])
def test_sim_not_sure_at_every_question_only_repeats_the_step(
    tmp_path: Path, free_ports: None, stage: int
) -> None:
    """Each question is first answered with the answer that repeats the step."""

    class Unsure(Rehearsal):
        press_twice = False  # Ten a minute are allowed, and here every step runs twice.

        def act(self, step: str) -> None:
            if step == "send and follow" or step == "cloud" and self.cloud_requests():
                time.sleep(61)  # The real limit: ten writes in a minute.
            super().act(step)

        def check(self, name: str, **step: object) -> None:
            self.repeat = next(
                number for number, (_, kind) in enumerate(step["answers"], 1) if kind == qual.AGAIN
            )
            self.answers = {step["ask"]: [self.repeat]}
            super().check(name, **step)
            assert self.answers[step["ask"]] == [], name

    live = Unsure(tmp_path, stage=stage)
    live.run()
    assert live.results["outcome"] == "passed"
    assert sum("Here is the step again" in text for text in live.said) > 5


def test_sim_a_short_run_does_everything_else(tmp_path: Path, free_ports: None) -> None:
    live = Rehearsal(tmp_path)
    live.earlier = {"file": "phone-test-20260101-000000.json", "sha256": "e" * 64, "compared": []}
    live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["outcome"] == "passed" and report["earlier_run"]["sha256"] == "e" * 64
    text = "\n".join(live.said)
    assert "STEP C." in text and "STEP F," in text and "STEP D." not in text
    for name in (*STEPS[2][1:], "port_8000_closed", "phone_connections", *LAPTOP_PART):
        assert "TAKEN FROM" not in str(report[name])
    taken = [name for name, value in report.items() if str(value).startswith("TAKEN FROM")]
    assert taken == ["stream", "stream_counted", "screen_lock"]
