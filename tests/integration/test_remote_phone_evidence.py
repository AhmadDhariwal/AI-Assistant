"""The measured evidence of the phone test, its numbered questions, and the short run. Everything is
SIMULATED unless a name says ``real``. No port of Studio is used here."""

import copy
import itertools
import json
import re
import shutil
import socket
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_remote_phone_qual import PHONE, Slow, names_missing_on_the_pages, netmap, qual

PHONE6 = "fd7a:115c:a1e0::1"


def quiet() -> dict[int, list[dict[str, str]]]:
    """What this laptop shows when everything is as it should be."""
    windows = [{"address": "0.0.0.0", "program": qual.WINDOWS}]
    return {
        8000: [{"address": "127.0.0.1", "program": "python.exe"}],
        8444: [{"address": "127.0.0.1", "program": "python.exe"}],
        445: windows,
        139: [{"address": qual.LAPTOP, "program": qual.WINDOWS}],
        11434: [{"address": "::1", "program": "ollama.exe"}],
        49871: [],
    }


# Listeners, port forwarding and the policy.


@pytest.mark.parametrize("address", ["0.0.0.0", "::", qual.LAPTOP, "192.168.1.5"])
@pytest.mark.parametrize("port", [8000, 8444, 11434, 49871])
def test_sim_every_wrong_listener_is_named(port: int, address: str) -> None:
    assert qual.listener_problems(quiet()) == []
    found = quiet()
    found[port] = [*found[port], {"address": address, "program": "wrong.exe"}]
    (problem,) = qual.listener_problems(found)
    assert str(port) in problem and address in problem and "wrong.exe" in problem


def test_real_listeners_are_found_with_their_program() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert qual.listening((port,))[port][0]["address"] == "127.0.0.1"
        assert qual.listening((port,))[port][0]["program"].startswith("python")
    assert qual.program_name(4) == qual.WINDOWS


class Evidence(Slow):
    """Step F and the step after a removal, without anything real."""

    def __init__(self, folder: Path, answers: list[int]) -> None:
        super().__init__(folder, [], [])
        self.stage = 2
        self.phone_ip = PHONE
        self.answers = answers
        self.asked: list[str] = []
        self.paused = 0
        self.told = "the Studio page"
        self.maps = [netmap()]
        self.found, self.forwarding = quiet(), ""
        self.rows: list[object] = []
        self.counts = [154, 163]
        self.sign_in = (409, "NOT_PAIRED")
        self.others = (403, "NOT_ENABLED")
        self.paired: object = None
        self.sent: list[str] = []

    def choose(self, question: str, options: list[str]) -> int:
        self.asked.append(question)
        self.said.append("\n".join(options))
        assert self.answers, question
        return self.answers.pop(0)

    def tell(self, question: str) -> str:
        return self.told

    def pause(self, text: str) -> None:
        self.paused += 1

    def netmap(self) -> dict[str, object]:
        return self.maps.pop(0) if len(self.maps) > 1 else self.maps[0]

    def dropped(self) -> int | None:
        return self.counts.pop(0)

    def view(self) -> dict[str, object]:
        return {"state": "on", "phone": self.paired, "pairing": None}

    def connections(self) -> set[str]:
        return set()

    def operation(self, name: str, params: object, body: object) -> tuple[int, str]:
        self.sent.append(name)
        return self.sign_in if name == "remote.sign_in_start" else self.others


@pytest.fixture
def evidence(tmp_path: Path, monkeypatch):
    def make(*answers: int) -> Evidence:
        live = Evidence(tmp_path, list(answers))
        monkeypatch.setattr(qual, "listening", lambda: live.found)
        monkeypatch.setattr(qual, "port_forwarding", lambda: live.forwarding)
        monkeypatch.setattr(qual, "tcp_rows", lambda: live.rows)
        return live

    return make


def test_sim_step_f_records_what_was_measured(evidence) -> None:
    live = evidence(1, 1, 1)
    live.closed_ports()
    before, after = live.results["ports_before_step_f"], live.results["ports_after_step_f"]
    for found in (before, after):
        assert found["listeners"]["445"][0]["program"] == qual.WINDOWS
        assert found["port_forwarding"] == "none"
        assert found["policy"] == "one phone, TCP, port 443 only"
    assert (before["dropped_by_policy"], after["dropped_by_policy"]) == (154, 163)
    watched = live.results["phone_connections"]
    assert watched["found"] == [] and watched["looks"] > 0
    for port in qual.PAGE_PORTS:
        assert live.results[f"port_{port}_closed"].startswith("passed")
        assert any(f"http://{qual.PHONE_HOST}:{port}" in text for text in live.said)
    text = "\n".join(live.said)
    assert "Wait up to 60 seconds. A blank page, endless loading or an error is GOOD." in text, text
    assert live.asked[0] == "Did you see Studio or any other real page at this address?"
    # The phone's address is private.
    assert PHONE not in json.dumps(live.results) and PHONE6 not in json.dumps(live.results)


def test_sim_a_wrong_listener_ends_step_f_before_the_owner_is_asked(evidence) -> None:
    live = evidence()
    live.found[8000] = [{"address": "0.0.0.0", "program": "wrong.exe"}]
    with pytest.raises(qual.Failed, match="wrong.exe"):
        live.closed_ports()
    assert live.asked == [] and "ports_before_step_f" in live.results


def test_sim_port_forwarding_fails(evidence) -> None:
    live = evidence()
    live.forwarding = "0.0.0.0 8000 127.0.0.1 8000"
    with pytest.raises(qual.Failed, match="forwards ports"):
        live.closed_ports()
    assert live.results["ports_before_step_f"]["port_forwarding"] == live.forwarding


def test_real_port_forwarding_can_be_read() -> None:
    assert isinstance(qual.port_forwarding(), str)


@pytest.mark.parametrize("when", ["before", "after"])
def test_sim_an_open_policy_fails_before_and_after_step_f(evidence, when: str) -> None:
    live = evidence(*([] if when == "before" else [1, 1, 1]))
    wide = copy.deepcopy(netmap())
    wide["PacketFilterRules"][0]["DstPorts"][0]["Ports"] = {"First": 0, "Last": 65535}
    live.maps = [wide] if when == "before" else [netmap(), wide]
    with pytest.raises(qual.Failed, match="more than port 443"):
        live.closed_ports()
    assert f"ports_{when}_step_f" in live.results


@pytest.mark.parametrize("remote", [PHONE, PHONE6])
@pytest.mark.parametrize("port", [8000, 8444, 445, 139, 11434, 49871])
def test_sim_a_connection_from_the_phone_fails(evidence, port: int, remote: str) -> None:
    live = evidence(1, 1, 1)
    live.rows = [
        qual.Row("100.116.244.29", port, remote, "ESTABLISHED"),
        qual.Row("100.116.244.29", 443, PHONE, "ESTABLISHED"),
        qual.Row("127.0.0.1", port, "127.0.0.1", "ESTABLISHED"),
    ]
    with pytest.raises(qual.Failed, match=f"port {port}"):
        live.closed_ports()
    assert live.results["phone_connections"]["found"] == [{"port": port, "state": "ESTABLISHED"}]


def test_sim_a_watch_that_breaks_is_a_failure(evidence, monkeypatch) -> None:
    live = evidence(1, 1, 1)

    def broken() -> list[object]:
        raise OSError("no table")

    monkeypatch.setattr(qual, "tcp_rows", broken)
    with pytest.raises(qual.Failed, match="could not be watched"):
        live.closed_ports()


def test_sim_a_short_connection_is_still_seen() -> None:
    row = qual.Row(qual.LAPTOP, 445, PHONE, "ESTABLISHED")
    answers = iter([[], [row]])
    watch = qual.PhoneWatch({PHONE}, lambda: next(answers, []))
    watch.start()
    time.sleep(0.6)
    watch.end()
    assert watch.report()["found"] == [{"port": 445, "state": "ESTABLISHED"}]


def test_real_connections_are_in_the_table() -> None:
    for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.create_server((address, 0), family=family) as server:
            port = server.getsockname()[1]
            with socket.create_connection((address, port)):
                assert qual.Row(address, port, address, "ESTABLISHED") in qual.tcp_rows()


def test_sim_the_dropped_packets_are_read_from_the_metrics() -> None:
    name = "tailscaled_inbound_dropped_packets_total"
    text = f'# TYPE {name} counter\n{name}{{reason="error"}} 3\n{name}{{reason="acl"}} 154\n'
    assert qual.dropped_packets(text) == 154
    assert qual.dropped_packets("other 1\n") is None


# The numbered answers.


def test_sim_not_sure_shows_the_address_again_and_goes_on(evidence) -> None:
    live = evidence(3, 3, 1, 1, 1)
    live.closed_ports()
    assert sum(f"{qual.PHONE_HOST}:8000" in text for text in live.said) == 3


def test_sim_a_page_that_opened_fails_with_what_was_visible(evidence) -> None:
    live = evidence(2, 1)
    with pytest.raises(qual.Failed, match="8000"):
        live.closed_ports()
    assert "the Studio page" in live.results["port_8000_closed"]
    assert live.results["port_8000_closed"].startswith("FAILED")
    # The measurement after it is still there, because it explains what the owner saw.
    assert "ports_after_step_f" in live.results and "phone_connections" in live.results


def test_sim_one_wrong_key_can_be_corrected(evidence) -> None:
    live = evidence(2, 3, 1, 1, 1)
    live.closed_ports()
    assert live.results["port_8000_closed"].startswith("passed")
    assert "wrong key" in "\n".join(live.said)
    # Only once for each question.
    again = evidence(2, 3, 2, 1)
    with pytest.raises(qual.Failed):
        again.closed_ports()
    assert again.answers == [] and "wrong key" not in again.said[-1]
    # The same for a question without an address.
    live = evidence(1, 3, 2, 1)
    live.removed_on_phone("STEP H")
    assert live.results["removed_phone_stays_out"].startswith("passed")
    again = evidence(1, 3, 2, 3)
    with pytest.raises(qual.Failed):
        again.removed_on_phone("STEP H")
    assert again.answers == []


def test_sim_a_page_at_another_address_shows_the_step_again(evidence) -> None:
    """Chrome opened the normal Studio page, because the number was missing. That proves nothing."""
    live = evidence(2, 2, 2, 2, 1, 1, 1)
    live.closed_ports()
    assert live.results["port_8000_closed"].startswith("passed")
    assert any("address bar" in question for question in live.asked)
    # Chrome can hide http:// or show https://, so only the end of the address counts.
    assert "ends with :8000" in "\n".join(live.said)


def test_sim_a_stream_that_ended_by_itself_is_no_bad_answer(evidence, monkeypatch) -> None:
    monkeypatch.setattr(qual.time, "sleep", lambda _: None)

    def full(late: bool, *numbers: int) -> Evidence:
        live = evidence(*numbers)
        live.stream_seconds = 0
        open_streams = iter([1, 0, 0, 1])
        monkeypatch.setattr(live, "streams", lambda: next(open_streams, 1))
        monkeypatch.setattr(qual, "SELF_ENDING_SECONDS", -1 if late else 900)
        return live

    live = full(True, 2, 1, 1)
    live.long_steps()
    assert live.results["stream_counted"].startswith("passed")
    text = "\n".join(live.said)
    assert "ends by itself" in text and "once more" in text and "Sign in with passkey" in text
    with pytest.raises(qual.Failed, match="stream_counted"):
        full(False, 2, 1).long_steps()
    # A new stream has its own 15 minutes. One that is cut early is a bad sight again.
    live = full(True, 2, 2, 1)
    streams = iter([1, 0, 0, 1])
    monkeypatch.setattr(live, "streams", lambda: next(streams, 0))
    real = live.act

    def act(step: str) -> None:
        real(step)
        if step == "stream again":
            monkeypatch.setattr(qual, "SELF_ENDING_SECONDS", 900)

    monkeypatch.setattr(live, "act", act)
    ticks = itertools.count(0, 800)
    monkeypatch.setattr(qual.time, "monotonic", lambda: next(ticks))
    with pytest.raises(qual.Failed, match="stream_counted"):
        live.long_steps()


def test_sim_only_a_missing_answer_of_tailscale_is_asked_again(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(qual.time, "sleep", lambda _: None)
    live = qual.Live(tmp_path / "report.json")
    left = [1, 1]

    def answer(*_: str) -> dict[str, object]:
        if left:
            left.pop()
            raise qual.ServeError("SERVE_NOT_CONFIRMED")
        return netmap()

    monkeypatch.setattr(live.serve, "_json", answer)
    assert live.netmap() == netmap()
    left[:] = [1] * 20
    with pytest.raises(qual.Failed, match="packet rules"):
        live.netmap()


def test_sim_a_missing_serve_answer_is_asked_again_but_never_counts_as_gone(
    evidence, monkeypatch
) -> None:
    live = evidence()
    answers: list[object] = [qual.ServeError("SERVE_NOT_CONFIRMED"), {}]

    def config() -> dict[str, object]:
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(live, "serve", SimpleNamespace(_config=config))
    live.gone("time_limit", time.perf_counter())
    assert str(live.results["time_limit"]).startswith("passed, Serve gone after")
    # An answer that comes too late is still a failure.
    with pytest.raises(qual.Failed, match="gone only after"):
        live.gone("too_late", time.perf_counter() - 3)
    # Without any answer, nothing is confirmed.
    answers[:] = [qual.ServeError("SERVE_NOT_CONFIRMED")]
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(qual.time, "monotonic", lambda: float(next(clock)))
    with pytest.raises(qual.Failed, match="Serve still exists"):
        live.gone("never", 0.0)
    assert "too_late" not in live.results and "never" not in live.results


# The clock of a removal: it starts at the end of the Serve command, not at the start of PowerShell.


@pytest.fixture
def serve_command(tmp_path: Path, monkeypatch):
    """The real PowerShell command of the test ends a real program. The program is a copy of
    cmd.exe with its own name, so nothing of Tailscale can be found or ended."""
    name = f"studio-{uuid4().hex[:12]}.exe"
    shutil.copy(qual.life._SYSTEM32 / "cmd.exe", tmp_path / name)
    program = subprocess.Popen(
        [str(tmp_path / name), "/k", "rem serve --https=443"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    real = subprocess.run

    def make(powershell: float = 0, removal: float = 0) -> Evidence:
        live = Evidence(tmp_path, [])
        ended: list[float] = []

        def run(command: list[str], **given: object):
            assert "tailscale.exe" in command[-1]
            time.sleep(powershell)
            return real([*command[:-1], command[-1].replace("tailscale.exe", name)], **given)

        def config() -> dict[str, object]:
            if program.poll() is not None:
                ended[:] = ended or [time.perf_counter()]
                if time.perf_counter() - ended[0] >= removal:
                    return {}
            return {"Foreground": {"x": qual.expected(qual.GATEWAY_PORT)}}

        def gone(step: str, *given: float) -> None:
            if step == "serve_command_ended":
                qual.Live.gone(live, step, *given)

        def off(text: str) -> None:
            if "Serve stopped" in text:
                raise InterruptedError  # The rest of the end is not part of this test.

        monkeypatch.setattr(qual.subprocess, "run", run)
        monkeypatch.setattr(live, "serve", SimpleNamespace(_config=config))
        for step, work in (
            ("turn_on", lambda: None),
            ("stop_gateway", time.perf_counter),
            ("gone", gone),
            ("off", off),
        ):
            monkeypatch.setattr(live, step, work)
        return live

    yield make
    program.kill()
    program.wait(10)


def test_sim_a_slow_start_of_powershell_does_not_count(serve_command) -> None:
    live = serve_command(powershell=2.5)
    with pytest.raises(InterruptedError):
        live.laptop_end()
    assert live.results["serve_command_ended"].startswith("passed")
    times = live.results["seconds_measured"]
    assert times["powershell_before_stop_process"] >= 2.5 > 2 > times["serve_command_ended"] >= 0


def test_sim_a_slow_removal_of_serve_still_fails(serve_command) -> None:
    live = serve_command(removal=2.5)
    with pytest.raises(qual.Failed, match="serve_command_ended: Serve was gone only after"):
        live.laptop_end()
    assert "serve_command_ended" not in live.results
    times = live.results["seconds_measured"]
    assert times["serve_command_ended"] > 2 and times["powershell_before_stop_process"] > 0


@pytest.mark.parametrize("answer", ["", "x y", "1 2 3", "0 10000000", "9e18 1", "5 0", "nan 1"])
def test_sim_an_unknown_moment_of_the_end_fails(evidence, monkeypatch, answer: str) -> None:
    live = evidence()
    done = SimpleNamespace(returncode=0, stdout=answer)
    monkeypatch.setattr(qual.subprocess, "run", lambda *_, **__: done)
    with pytest.raises(qual.Failed, match="is not known"):
        live.end_serve_command()


def test_sim_a_serve_command_that_was_not_ended_fails(evidence, monkeypatch) -> None:
    live = evidence()

    def slow(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("powershell", 30)

    monkeypatch.setattr(qual.subprocess, "run", slow)
    with pytest.raises(qual.Failed, match="is not known"):
        live.end_serve_command()
    done = SimpleNamespace(returncode=3, stdout="")
    monkeypatch.setattr(qual.subprocess, "run", lambda *_, **__: done)
    with pytest.raises(qual.Failed, match="not exactly one"):
        live.end_serve_command()


def test_sim_the_gateway_is_stopped_without_another_program(evidence, monkeypatch) -> None:
    """The start of sc.exe was counted as well."""
    live, answers = evidence(), [True, False]
    monkeypatch.setattr(qual.subprocess, "run", None)
    service = SimpleNamespace(stop=lambda: answers.pop(0))
    monkeypatch.setattr(qual.host, "WindowsService", lambda: service)
    before = time.perf_counter()
    assert before <= live.stop_gateway() <= time.perf_counter()
    with pytest.raises(qual.Failed, match="did not stop"):
        live.stop_gateway()


def test_sim_an_unreadable_table_keeps_the_other_problems(evidence, monkeypatch) -> None:
    live = evidence(1, 1, 1)
    live.rows = [qual.Row(qual.LAPTOP, 445, PHONE, "ESTABLISHED")]
    answers = iter([live.found])

    def once() -> object:
        if (found := next(answers, None)) is None:
            raise qual.host.HostError("no table")
        return found

    monkeypatch.setattr(qual, "listening", once)
    with pytest.raises(qual.Failed, match="port 445.*could not be measured"):
        live.closed_ports()


def test_sim_wrong_listeners_are_found_before_anything_is_changed(monkeypatch) -> None:
    found = quiet()
    monkeypatch.setattr(qual, "listening", lambda: found)
    monkeypatch.setattr(qual, "port_forwarding", lambda: "")
    assert qual.port_problem() == ""
    monkeypatch.setattr(qual, "port_forwarding", lambda: "x")
    assert "forwards" in qual.port_problem()
    found[49871] = [{"address": "0.0.0.0", "program": "wrong.exe"}]
    assert "wrong.exe" in qual.port_problem()
    source = Path(qual.__file__).read_text(encoding="utf-8")
    assert "port_problem()," in source.partition("def preflight")[2].partition("def ")[0]


def test_sim_a_connection_that_stays_open_after_the_removal_fails(evidence, monkeypatch) -> None:
    live = evidence()
    monkeypatch.setattr(live, "connections", lambda: {"127.0.0.1:5"})
    monkeypatch.setattr(live, "wait", lambda test, label, seconds: qual.Live.wait(test, label, 0.1))
    with pytest.raises(qual.Failed, match="connections"):
        live.removed()


def test_sim_only_the_offered_numbers_are_accepted(tmp_path: Path, monkeypatch, capsys) -> None:
    live = qual.Live(tmp_path / "report.json")
    typed = iter(["", "y", "0", "4", "11", " 2 "])
    monkeypatch.setattr("builtins.input", lambda prompt: next(typed))
    assert live.choose("Which one?", ["a", "b", "c"]) == 2
    text = capsys.readouterr().out
    assert "1 = a" in text and "3 = c" in text and "Which one?" in text


# A removed phone.


def test_sim_a_removed_phone_is_measured(evidence) -> None:
    live = evidence()
    live.removed()
    results = live.results
    assert results["sign_in_start_after_removal"] == "passed, refused with NOT_PAIRED"
    assert results["laptop_after_removal"].startswith("passed")
    assert results["operations_after_removal"] == {"refused": 66, "NOT_ENABLED": 66}
    assert "software phone" in results["old_keys_after_removal"]
    assert not results["old_keys_after_removal"].startswith("passed")
    assert len(set(live.sent)) == 67


def test_sim_a_phone_that_can_still_sign_in_fails(evidence) -> None:
    live = evidence()
    live.sign_in = (200, "")
    with pytest.raises(qual.Failed, match="sign-in"):
        live.removed()
    live = evidence()
    live.paired = {"signed_in": True, "streams": 0}
    with pytest.raises(qual.Failed, match="still has a paired phone"):
        live.removed()
    for answer in ((200, ""), (500, "INTERNAL_ERROR"), (401, "UNAUTHORIZED")):
        live = evidence()  # In Stage 2 none of them is even turned on.
        live.others = answer
        with pytest.raises(qual.Failed, match="was not refused"):
            live.removed()


def test_sim_a_limited_request_is_sent_again(evidence, monkeypatch) -> None:
    live = evidence()
    monkeypatch.setattr(qual.time, "sleep", lambda _: None)
    answers = iter([(429, "RATE_LIMITED"), (503, "BUSY")])
    real = live.operation
    monkeypatch.setattr(live, "operation", lambda *a: next(answers, None) or real(*a))
    live.sign_in = (409, "NOT_PAIRED")
    live.removed()
    assert live.results["operations_after_removal"]["refused"] == 66


def test_sim_a_lost_connection_is_tried_again_and_then_fails(evidence, monkeypatch) -> None:
    live = evidence()
    monkeypatch.setattr(qual.time, "sleep", lambda _: None)
    real, left = live.operation, [OSError(), qual.http.client.HTTPException()]

    def sometimes(*arguments: object) -> tuple[int, str]:
        if left:
            raise left.pop()
        return real(*arguments)

    monkeypatch.setattr(live, "operation", sometimes)
    live.removed()
    assert live.results["operations_after_removal"]["refused"] == 66

    def never(*_: object) -> tuple[int, str]:
        raise OSError

    monkeypatch.setattr(live, "operation", never)
    monkeypatch.setattr(qual, "RETRY_SECONDS", 0)
    with pytest.raises(qual.Failed, match="did not answer"):
        live.removed()


def test_sim_a_button_that_was_pressed_too_early_is_no_dead_end(evidence) -> None:
    """The phone then never shows the first text again."""
    live = evidence(2, 1)
    live.removed_on_phone("STEP H")
    assert live.results["revoked_on_phone"].startswith("passed")


def test_sim_many_repeats_say_how_to_stop(evidence) -> None:
    live = evidence(3, 3, 3, 1, 1, 1)
    live.closed_ports()
    assert "Ctrl+C" in "\n".join(live.said)


def test_sim_the_digests_do_not_need_an_installed_gateway(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(qual, "INSTALLED", tmp_path)
    assert qual.tested()["gateway_manifest"] == ""
    assert "manifest" in qual.gateway_problem()


def test_sim_the_first_text_repeats_the_step(evidence) -> None:
    """The phone shows it until the owner presses the button."""
    live = evidence(1, 2, 2, 1)
    live.removed_on_phone("STEP H")
    assert live.results["removed_phone_stays_out"].startswith("passed")
    assert live.paused == 3
    assert "Sign in with passkey" in "\n".join(live.said)


def test_sim_a_phone_that_signs_in_after_removal_fails(evidence) -> None:
    live = evidence(1, 3, 1)
    with pytest.raises(qual.Failed, match="removed_phone_stays_out"):
        live.removed_on_phone("STEP H")
    live = evidence(1, 1)
    live.paired = {"signed_in": True, "streams": 0}  # Whatever the owner sees.
    with pytest.raises(qual.Failed, match="still has a paired phone"):
        live.removed_on_phone("STEP H")


# All questions, read from the source.


def test_sim_no_question_is_a_double_negative_or_a_bare_yes_or_no() -> None:
    text = Path(qual.__file__).read_text(encoding="utf-8")
    assert "[Y/N]" not in text and "def confirm(" not in text and "self.ask(" not in text
    asked = re.findall(r'ask="([^"]+)"', text)
    assert len(asked) > 15
    for question in asked:
        assert question.endswith("?"), question
        assert not re.search(r"\b(NO|not|fail|FAIL|without|never)\b", question), question


# The short run.


def good_report(**changes: object) -> dict[str, object]:
    now = datetime.now(UTC)
    report = {
        "dry_run": False,
        "outcome": "FAILED",
        "test": {
            "steps": dict.fromkeys(("check", "gateway", "lifecycle", "policy", "shields"), "passed")
        },
        "live": {
            "stage": 2,
            "started": (now - timedelta(days=1)).isoformat(),
            "stream": "passed, open for 600 s",
            "stream_counted": "passed, seen by the owner",
            "screen_lock": "passed, seen by the owner",
            "tested": dict.fromkeys(qual.PARTS, "a" * 64),
        },
        "gateway": {
            "host": "LAPTOP",
            "manifest_sha256": "a" * 64,
            "git_head": "b" * 40,
            "git_status": "",
        },
        "account": {"host": "LAPTOP", "owner_sid": "S-1"},
    }
    for path, value in changes.items():
        target = report
        *parents, last = path.split("__")
        for name in parents:
            target = target[name]
        if value is KeyError:
            del target[last]
        else:
            target[last] = value
    return report


@pytest.fixture
def here(monkeypatch):
    # The short run exists only while the program is at Stage 2.
    monkeypatch.setattr(qual, "ENABLED_STAGE", 2)
    now = dict.fromkeys(qual.PARTS, "a" * 64)
    monkeypatch.setattr(qual, "tested", lambda: now)
    monkeypatch.setattr(qual, "this_laptop", lambda: ("LAPTOP", "S-1"))
    monkeypatch.setattr(qual, "gateway_problem", lambda: "")
    return now


def save(folder: Path, report: object, name: str = "phone-test-20260101-000000.json") -> None:
    text = report if isinstance(report, str) else json.dumps(report)
    (folder / name).write_text(text, encoding="utf-8")


def test_sim_a_good_earlier_run_is_named_with_its_hash(tmp_path: Path, here) -> None:
    save(tmp_path, good_report())
    found = qual.earlier_run(tmp_path)
    assert found["problems"] == [] and found["file"] == "phone-test-20260101-000000.json"
    content = (tmp_path / found["file"]).read_bytes()
    assert found["sha256"] == qual.hashlib.sha256(content).hexdigest()
    assert found["stream_seconds"] == 600 and len(found["compared"]) == len(qual.PARTS)


@pytest.mark.parametrize("stage", [3, 4])
def test_sim_a_good_stage_2_run_allows_no_short_run_later(
    tmp_path: Path, monkeypatch, here, stage: int
) -> None:
    save(tmp_path, good_report())
    assert qual.earlier_run(tmp_path)["file"]
    monkeypatch.setattr(qual, "ENABLED_STAGE", stage)
    found = qual.earlier_run(tmp_path)
    assert (found["file"], found["sha256"]) == ("", "")
    assert "Only a test of Stage 2" in found["problems"][0]


def day(**ago: float) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).isoformat()


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"live__stream": "passed, open for 599 s"}, "600 seconds"),
        ({"live__stream": KeyError}, "stream"),
        ({"live__stream": "TAKEN FROM phone-test-20260101-000000.json"}, "stream"),
        ({"live__stream_counted": "FAILED, the owner answered: x"}, "stream"),
        ({"live__screen_lock": KeyError}, "screen lock"),
        ({"live__screen_lock": "TAKEN FROM x"}, "screen lock"),
        ({"dry_run": True}, "dry run"),
        ({"dry_run": KeyError}, "dry run"),
        ({"live__stage": 3}, "Stage"),
        ({"gateway__host": "OTHER"}, "another laptop"),
        ({"account__host": "OTHER"}, "another laptop"),
        ({"account__owner_sid": "S-2"}, "another laptop"),
        ({"live__started": day(days=7, minutes=1)}, "7 days"),
        ({"live__started": day(hours=-1)}, "7 days"),
        ({"live__started": "2026-01-01T00:00:00"}, "enough"),
        ({"live__started": KeyError}, "enough"),
        ({"test__steps": {"check": "passed"}}, "steps before"),
        ({"gateway__manifest_sha256": "c" * 64}, "gateway"),
        ({"gateway": KeyError}, "enough"),
        ({"live__tested": {}}, "enough"),
        ({"live": []}, "enough"),
        ({"live__tested": KeyError, "gateway__git_status": "M src/x.py"}, "commit"),
        ({"live__tested": KeyError, "gateway__git_status": "unavailable"}, "commit"),
        ({"live__tested": KeyError, "gateway__git_head": "HEAD"}, "commit"),
    ],
)
def test_sim_every_reason_to_refuse_the_short_run(
    tmp_path: Path, here, changes: dict[str, object], reason: str
) -> None:
    save(tmp_path, good_report(**changes))
    found = qual.earlier_run(tmp_path)
    assert found["file"] == "" and reason in " ".join(found["problems"]), found


def parts() -> list[str]:
    return ["gateway_manifest", "phone_page", "remote", "gateway", "policy_form"]


def test_sim_every_changed_part_refuses_the_short_run(tmp_path: Path, here) -> None:
    assert sorted(qual.PARTS) == sorted(parts())
    save(tmp_path, good_report())
    for part in parts():
        here[part] = "d" * 64
        found = qual.earlier_run(tmp_path)
        assert found["file"] == "" and qual.PARTS[part] in found["problems"][0], part
        here[part] = "a" * 64
    assert qual.earlier_run(tmp_path)["file"]


def test_sim_an_installed_gateway_that_differs_refuses_the_short_run(
    tmp_path: Path, here, monkeypatch
) -> None:
    save(tmp_path, good_report())
    monkeypatch.setattr(qual, "gateway_problem", lambda: "The installed gateway is another one.")
    assert "another one" in qual.earlier_run(tmp_path)["problems"][0]


# The short run of Stage 5: one result, named by the owner.


@pytest.fixture
def stage_5(tmp_path: Path, monkeypatch, here):
    """Saves a good result as the allowed one, with these changes. Returns what the proof says."""
    monkeypatch.setattr(qual, "ENABLED_STAGE", 5)
    monkeypatch.setattr(qual, "source_files", lambda part: {"part": part.encode()})
    monkeypatch.setattr(qual, "why_not_left_out", lambda part, folder: "")
    steps = {name: "passed, x" for names in qual.USED_AGAIN.values() for name in names}
    whole = qual.digest(qual.source_files("."))

    def find(allowed: bool = True, **changes: object) -> dict[str, object]:
        report = good_report(live__stage=5, live__outcome="FAILED: x", live__tested_program=whole)
        report["live"] |= steps
        for path, value in changes.items():
            part, _, name = path.partition("__")
            report[part][name] = value
        save(tmp_path, report, qual.ALLOWED)
        if allowed:
            content = (tmp_path / qual.ALLOWED).read_bytes()
            monkeypatch.setattr(qual, "ALLOWED_SHA256", qual.hashlib.sha256(content).hexdigest())
        return qual.earlier_run(tmp_path)

    return find


def test_sim_the_allowed_result_is_used_and_never_changed(stage_5, tmp_path: Path) -> None:
    found = stage_5()
    before = (tmp_path / qual.ALLOWED).read_bytes()
    assert found["problems"] == [] and found["file"] == qual.ALLOWED
    assert found["sha256"] == qual.ALLOWED_SHA256 and found["its_outcome"] == "FAILED: x"
    assert "emergency_stop" in found["used_again"] and "not sure" in found["not_known"]
    assert len(found["compared"]) == len(qual.PARTS) + 1
    assert qual.still_the_same(tmp_path, found["sha256"]) == found
    assert qual.still_the_same(tmp_path, "f" * 64) is None
    assert (tmp_path / qual.ALLOWED).read_bytes() == before


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"allowed": False}, "not the result that the owner has allowed"),
        ({"live__started": day(days=7, minutes=1)}, "7 days"),
        ({"live__started": day(hours=-1)}, "7 days"),
        ({"live__stage": 4}, "no test of Stage 5"),
        ({"live__tested_program": "0" * 64}, "src/ai_assistant has changed"),
        ({"live__plan": "FAILED, x"}, "The step plan did not pass"),
        ({"live__search": "TAKEN FROM x"}, "The step search did not pass"),
        ({"test__steps": {}}, "steps before"),
        ({"gateway__host": "OTHER"}, "another laptop"),
        ({"gateway__manifest_sha256": "c" * 64}, "gateway is not the one"),
        ({"live__tested": {}}, "enough"),
    ],
)
def test_sim_every_reason_to_refuse_the_short_run_of_stage_5(
    stage_5, changes: dict[str, object], reason: str
) -> None:
    found = stage_5(**changes)
    assert found["file"] == "" and reason in " ".join(found["problems"]), found


def test_sim_a_changed_part_refuses_the_short_run_of_stage_5(
    stage_5, tmp_path: Path, here, monkeypatch
) -> None:
    for part in qual.PARTS:
        here[part] = "d" * 64
        assert qual.PARTS[part] in " ".join(stage_5()["problems"]), part
        here[part] = "a" * 64
    assert stage_5()["problems"] == []
    monkeypatch.setattr(qual, "gateway_problem", lambda: "The installed gateway is another one.")
    assert "another one" in stage_5()["problems"][0]
    monkeypatch.setattr(qual, "gateway_problem", lambda: "")
    monkeypatch.setattr(qual, "why_not_left_out", lambda part, folder: "a file changed")
    assert "Applying and rolling back" in stage_5()["problems"][0]


def test_sim_no_other_result_is_ever_read_in_stage_5(stage_5, tmp_path: Path) -> None:
    stage_5()
    (tmp_path / qual.ALLOWED).rename(tmp_path / "phone-test-20270102-000000.json")
    assert qual.earlier_run(tmp_path)["problems"] == ["There is no earlier run."]


def test_real_the_allowed_result_has_every_step_that_is_used_again() -> None:
    file = qual.Live.results_folder / qual.ALLOWED
    if not file.exists():
        pytest.skip("The result is only on the laptop of the owner.")
    assert qual.hashlib.sha256(file.read_bytes()).hexdigest() == qual.ALLOWED_SHA256
    live = json.loads(file.read_bytes())["live"]
    for name in (name for names in qual.USED_AGAIN.values() for name in names):
        assert live[name].startswith("passed"), name
    # Only the laptop part had failed, and the owner could not judge the icon.
    assert live["outcome"].startswith("FAILED: serve_command_ended")
    repeated = {"installed_app", "icon", "off_on_phone", "app_removed", *qual.LOOKS}
    assert not repeated & {name for names in qual.USED_AGAIN.values() for name in names}


def test_sim_only_real_first_result_files_are_read(tmp_path: Path, here) -> None:
    assert "no earlier run" in qual.earlier_run(tmp_path)["problems"][0]
    save(tmp_path, good_report(), "phone-test-dry-run-20260101-000000.json")
    save(tmp_path, good_report(), "phone-test-20260101-000000-end.json")
    save(tmp_path, "{broken", "phone-test-20260103-000000.json")
    found = qual.earlier_run(tmp_path)
    assert found["file"] == "" and len(found["problems"]) == 1
    # The newest good one counts, also behind a newer one that does not.
    save(tmp_path, good_report(), "phone-test-20260101-000000.json")
    save(tmp_path, good_report(), "phone-test-20260102-000000.json")
    assert qual.earlier_run(tmp_path)["file"] == "phone-test-20260102-000000.json"


def test_real_a_report_without_digests_is_compared_with_its_commit(monkeypatch) -> None:
    head = "62bf131017a0de7ef4edec9970b8e8b604583025"
    try:
        compared, problems = qual.commit_comparison(head)
    except qual.Failed:
        pytest.skip("Git or this commit is not here.")
    assert isinstance(problems, list) and all(head[:7] in text for text in compared)
    # A changed, a missing and an additional file are each found.
    real = qual.source_files
    for change in (
        lambda files: files | {"constants.py": b"x"},
        lambda files: {k: v for k, v in files.items() if k != "constants.py"},
        lambda files: files | {"new.py": b""},
    ):
        monkeypatch.setattr(
            qual,
            "source_files",
            lambda part, change=change: change(real(part)) if part == "remote" else real(part),
        )
        assert any("remote" in text for text in qual.commit_comparison(head)[1])
    monkeypatch.setattr(qual, "source_files", real)
    form = qual.policy_form
    monkeypatch.setattr(
        qual, "policy_form", lambda text=None: form(text) + ("x" if text is None else "")
    )
    assert any("policy" in text for text in qual.commit_comparison(head)[1])


def test_sim_a_short_run_skips_only_the_stream_and_the_screen_lock(evidence, monkeypatch) -> None:
    live = evidence(1, 1, 1, 1, 1)
    live.earlier = {"file": "phone-test-20260101-000000.json", "sha256": "e" * 64, "compared": []}
    monkeypatch.setattr(live, "streaming", lambda: True)
    streams = iter([{"1"}])
    monkeypatch.setattr(live, "connections", lambda: next(streams, set()))
    monkeypatch.setattr(live, "post", lambda *_: {"phone": None})
    live.stage2_steps()
    for name in ("stream", "stream_counted", "screen_lock"):
        assert live.results[name] == "TAKEN FROM phone-test-20260101-000000.json"
    assert live.results["earlier_run"]["sha256"] == "e" * 64
    for name in ("port_8000_closed", "phone_connections", "revoked", "removed_phone_stays_out"):
        assert name in live.results
    assert live.answers == []


def test_sim_all_words_of_the_removal_are_on_the_page(evidence) -> None:
    live = evidence(1, 1)
    live.removed_on_phone("STEP H")
    # The page has only this button while it cannot reach the laptop.
    assert sum("'Laptop offline', press 'Try again'" in text for text in live.said) == 2
    assert names_missing_on_the_pages(live.said + live.asked) == []
