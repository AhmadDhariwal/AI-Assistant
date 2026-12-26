"""Rehearsal of the owner's live test and of its script. The phone, Tailscale, the owner's answers
and the service account are SIMULATED. Nothing here is a real-phone result."""

import asyncio
import copy
import http.client
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path

import pytest
import test_remote_serve as simulated
from rehearsal_core import fake_serve
from remote_fixture import LOGIN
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


# The complete live test.


class Item:
    """What the software phone needs, over HTTP only."""

    def __init__(self, live: "Rehearsal") -> None:
        self.live, self.controller = live, self
        self.set_cookie: str | None = None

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
            return reply.status, json.loads(reply.read())
        finally:
            connection.close()


class Rehearsal(qual.Live):
    stream_seconds = 3

    def __init__(self, folder: Path, no: str = "") -> None:
        self.folder, self.no = folder, no
        self.questions: list[str] = []
        self.patch = (
            f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); "
            f"import rehearsal_core; rehearsal_core.install({str(folder)!r}); "
        )
        for name, content in (
            ("status", simulated.STATUS),
            ("prefs", simulated.PREFS),
            ("config", {}),
            ("behaviour", {}),
        ):
            (folder / f"{name}.json").write_text(json.dumps(content))
        super().__init__(folder / "report.json")
        self.phone = SoftPhone(Item(self))

    def make_serve(self):
        return fake_serve(str(self.folder))

    def say(self, text: str) -> None:
        pass

    def ask(self, question: str) -> bool:
        self.questions.append(question)
        return not self.no or self.no not in question

    def studio(self, folder: Path, token: str) -> None:
        pass  # The real window is tested in test_remote_browser.py.

    def https(self, path: str, **headers: str) -> int:
        connection = http.client.HTTPConnection("127.0.0.1", GATEWAY_PORT, timeout=5)
        try:
            values = {"Host": PHONE_HOST, "Tailscale-User-Login": LOGIN, **headers}
            connection.request("GET", path, headers=values)
            return connection.getresponse().status
        finally:
            connection.close()

    def end_serve_command(self) -> None:
        for file in self.folder.glob("fg-*.json"):
            os.kill(int(file.stem[3:]), 9)

    def stop_gateway(self) -> None:
        os.kill(host.listeners(GATEWAY_PORT)[0][1], 9)

    def act(self, step: str) -> None:
        if step == "pair":
            number = asyncio.run(self.phone.present())
            assert self.view()["pairing"]["number"] == number
            self.post("/pairing/decision", number=number, accept=True)
        elif step == "sign in":
            assert asyncio.run(self.phone.sign_in())[0] == 200
        elif step == "stream":
            threading.Thread(target=self.read_stream, daemon=True).start()
        elif step == "sign in after removal":
            status, reply = asyncio.run(self.phone.send("remote.sign_in_start", {}))
            assert (status, reply["error"]["code"]) == (409, "NOT_PAIRED")

    def read_stream(self) -> None:
        from test_remote_phones import open_stream, until_closed

        until_closed(open_stream(self.phone, GATEWAY_PORT))


@pytest.fixture
def free_ports() -> None:
    if host.listeners(8000) or host.listeners(GATEWAY_PORT):
        pytest.skip("Studio is running. The rehearsal needs ports 8000 and 8444.")
    if not (ROOT / "frontend/dist/ai-assistant/browser").is_dir():
        pytest.skip("Run npm run build first.")


def test_sim_rehearsal_of_the_whole_live_test(tmp_path: Path, free_ports: None) -> None:
    live = Rehearsal(tmp_path)
    live.run()
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["outcome"] == "passed"
    assert [name for name, value in report.items() if str(value).startswith("NOT RUN")] == [
        "second_device",
        "power_cut",
        "battery_day",
    ]
    for name in (
        "paired",
        "signed_in",
        "stream",
        "revoked",
        "turned_off",
        "gateway_stopped",
        "serve_command_ended",
        "core_ended",
        "time_limit",
    ):
        assert str(report[name]).startswith("passed"), name
    assert len(live.questions) == 8
    # One question for each port, in this order. Pages on 445 and 139 would prove nothing.
    assert [name for name in report if name.startswith("port_")] == [
        "port_8000_closed",
        "port_8444_closed",
        "port_11434_closed",
    ]
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
    content = (tmp_path / "report.json").read_text() + (tmp_path / "audit.txt").read_text()
    for secret in (live.phone.session, live.phone.binding, live.phone.number, live.bearer, LOGIN):
        assert secret and secret not in content
    events = [json.loads(line)[0] for line in (tmp_path / "audit.txt").read_text().splitlines()]
    for event in ("remote_pairing_completed", "remote_sign_in", "remote_phone_revoked"):
        assert events.count(event) == 1
    for event in ("remote_lost", "remote_publishing_ended", "remote_expired", "remote_off"):
        assert event in events


@pytest.mark.parametrize("no", ["rising number", ":8444", ":11434"])
def test_sim_a_no_from_the_owner_stops_and_turns_everything_off(
    tmp_path: Path, free_ports: None, no: str
) -> None:
    live = Rehearsal(tmp_path, no=no)
    with pytest.raises(qual.Failed):
        live.run()
    assert no in live.questions[-1]
    assert "FAILED" in json.loads((tmp_path / "report.json").read_text())["outcome"]
    assert live.serve._config() == {}
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
