"""Publishing with foreground Serve (T13, T15). Tailscale itself is SIMULATED by a program that
keeps its state in a folder. REAL WINDOWS: processes, the job that ends the command, pipe and port.
"""

import asyncio
import copy
import json
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from remote_fixture import LOGIN, free_port, rig

from ai_assistant.remote import controller, host, serve
from ai_assistant.remote.authenticode import signed_by
from ai_assistant.remote.constants import GATEWAY_PORT, PHONE_HOST
from ai_assistant.remote.controller import RemoteUnavailable
from ai_assistant.remote.serve import PROGRAM, ServeError, TailscaleServe, expected

FAKE = Path(__file__).with_name("fake_tailscale.py")
STATUS = {
    "BackendState": "Running",
    "TUN": True,
    "Self": {"DNSName": PHONE_HOST + ".", "UserID": 7, "CapMap": {"https": None}},
    "CertDomains": [PHONE_HOST],
    "User": {"7": {"LoginName": LOGIN}},
}
PREFS = {
    "ExitNodeID": "",
    "ExitNodeIP": "",
    "AdvertiseRoutes": None,
    "AdvertiseServices": None,
    "RouteAll": False,
    "CorpDNS": False,
    "RunSSH": False,
    "RunWebClient": False,
    "ShieldsUp": False,
    "AppConnector": {"Advertise": False},
}


class Installed:
    def installed(self) -> bool:
        return True


class Log:
    """One list of what happened, in order: the service's steps and Tailscale's commands."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, line: str) -> None:
        with self.path.open("a") as log:
            log.write(line + "\n")

    def lines(self) -> list[str]:
        reads = ("status --json", "debug prefs", "serve status --json")
        return [line for line in self.path.read_text().splitlines() if line not in reads]


class Tailscale:
    """The simulated state, and the production class that uses it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.port = free_port()
        self.log = Log(folder / "log.txt")
        self.log.path.touch()
        self.set("status", STATUS)
        self.set("prefs", PREFS)
        self.set("config", {})
        self.set("behaviour", {})
        self.serve = self.make()
        self.begin = f"serve --https=443 http://127.0.0.1:{self.port}"

    def make(self) -> TailscaleServe:
        return TailscaleServe(
            self.port,
            program=Path(sys._base_executable),
            prefix=("-I", str(FAKE), str(self.folder)),
            trust=lambda path: nullcontext(),
            service=Installed(),
        )

    def set(self, name: str, content: object) -> None:
        (self.folder / f"{name}.json").write_text(json.dumps(content))

    def config(self) -> dict[str, object]:
        return self.make()._config()

    def rig(self, **options):
        return rig(serve=self.serve, port=self.port, **options)


@pytest.fixture
def tailscale(tmp_path: Path) -> Tailscale:
    return Tailscale(tmp_path)


async def test_sim_order_of_on_and_off(tailscale: Tailscale) -> None:
    async with tailscale.rig() as item:
        item.service.log = tailscale.log
        await item.controller.start()
        assert tailscale.log.lines() == ["stop"]
        await item.controller.turn_on()
        assert tailscale.log.lines() == ["stop", "stop", "start", tailscale.begin]
        config = tailscale.config()
        assert list(config) == ["Foreground"]
        assert list(config["Foreground"].values()) == [expected(tailscale.port)]
        assert (await item.controller.status()).published
        assert (await item.http("GET", "/v1/status"))[0] == 200
        await item.controller.turn_off()
        assert tailscale.log.lines()[4:] == ["stop"]  # Ended with its command, so no reset.
        assert tailscale.config() == {}
        assert not (await item.controller.status()).published


@pytest.mark.parametrize("ending", ["expiry", "shutdown", "gateway crash", "command killed"])
async def test_sim_serve_is_gone_within_two_seconds(tailscale: Tailscale, ending: str) -> None:
    async with tailscale.rig() as item:
        await item.on()
        job = tailscale.serve._job
        started = time.perf_counter()
        if ending == "expiry":
            item.clock.now += 12 * 3600
        elif ending == "shutdown":
            await item.controller.shutdown()
        elif ending == "gateway crash":
            item.service.process.kill()
        else:
            job.terminate_sync()
        async with asyncio.timeout(5):
            while tailscale.serve._job is not None:
                await asyncio.sleep(0.01)
        assert time.perf_counter() - started < 2
        assert tailscale.config() == {}
        await item.until("off")
        assert host.listeners(item.port) == []
        await asyncio.sleep(0.5)
        assert item.service.starts == 1  # Nothing restarts by itself.
        assert tailscale.log.lines().count(tailscale.begin) == 1
        warning = {
            "expiry": "12-hour limit",
            "gateway crash": "gateway stopped unexpectedly",
            "command killed": "Serve stopped unexpectedly",
        }.get(ending)
        if warning:
            assert warning in (await item.controller.status()).warning


async def test_real_core_crash_ends_the_serve_command(tailscale: Tailscale) -> None:
    """Windows ends the command together with the process that started it."""
    code = f"""
import sys, time
sys.path[:0] = [r"{FAKE.parent}", r"{FAKE.parents[2] / "src"}"]
from pathlib import Path
from test_remote_serve import Tailscale
item = Tailscale.__new__(Tailscale)
item.folder, item.port = Path(r"{tailscale.folder}"), {tailscale.port}
serve = item.make()
serve.enable(item.port)
print("on", flush=True)
time.sleep(60)
"""
    core = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    try:
        assert core.stdout.readline().strip() == b"on"
        assert tailscale.config()["Foreground"]
        # The virtual environment's python.exe is only a parent of the process that matters.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(core.pid)], check=True, capture_output=True
        )
        started = time.perf_counter()
        while tailscale.config():
            assert time.perf_counter() - started < 2
        assert not list(tailscale.folder.glob("fg-*.json"))
    finally:
        core.kill()
        core.stdout.close()
        core.wait()


async def test_sim_leftover_background_setting_is_removed_at_start(tailscale: Tailscale) -> None:
    tailscale.set("config", expected(tailscale.port))
    async with tailscale.rig() as item:
        await item.controller.start()
        assert tailscale.config() == {}
        status = await item.controller.status()
        assert (status.state, status.warning) == ("off", None)
        assert item.events == [("remote_serve_removed", 0)]


@pytest.mark.parametrize(
    ("setting", "text"),
    [
        (expected(8000), "not ours"),
        ({"TCP": {"22": {"TCPForward": "127.0.0.1:22"}}}, "not ours"),
        ({**expected(8444), "Services": {"svc:x": {}}}, "not ours"),
        ({**expected(8444), "AllowFunnel": {PHONE_HOST + ":443": True}}, "Funnel"),
        ({"Foreground": {"x": {"AllowFunnel": {PHONE_HOST + ":443": True}}}}, "Funnel"),
    ],
)
async def test_sim_a_foreign_setting_is_removed_and_the_start_refused(
    tailscale: Tailscale, setting: dict[str, object], text: str
) -> None:
    async with tailscale.rig() as item:
        await item.controller.start()
        tailscale.set("config", setting)
        with pytest.raises(RemoteUnavailable):
            await item.controller.turn_on()
        status = await item.controller.status()
        assert status.state == "off" and text in status.warning
        assert tailscale.config() == {}
        assert tailscale.begin not in tailscale.log.lines() and item.service.starts == 0
        await item.controller.turn_on()  # The owner has seen the warning and tries again.
        assert (await item.controller.status()).state == "on"


@pytest.mark.parametrize(
    ("file", "path", "value", "code"),
    [
        ("status", "BackendState", "Stopped", "TAILSCALE_NOT_CONNECTED"),
        ("status", "TUN", False, "USERSPACE_NETWORKING"),
        ("status", "Self.DNSName", "laptop.tail7a1eab.ts.net.", "WRONG_LAPTOP_NAME"),
        ("status", "CertDomains", None, "NO_CERTIFICATE"),
        ("status", "Self.CapMap", {"https://tailscale.com/cap/funnel": None}, "FUNNEL_FOUND"),
        ("status", "Self.CapMap", {"funnel": None}, "FUNNEL_FOUND"),
        ("status", "ExitNodeStatus", {"ID": "x"}, "EXIT_NODE_FOUND"),
        ("status", "User", {}, "SERVE_NOT_CONFIRMED"),
        ("prefs", "ExitNodeID", "x", "EXIT_NODE_FOUND"),
        ("prefs", "ExitNodeIP", "100.1.1.1", "EXIT_NODE_FOUND"),
        ("prefs", "AdvertiseRoutes", ["192.168.1.0/24"], "SUBNET_ROUTES_FOUND"),
        ("prefs", "AdvertiseRoutes", ["0.0.0.0/0"], "SUBNET_ROUTES_FOUND"),
        ("prefs", "RouteAll", True, "SUBNET_ROUTES_FOUND"),
        ("prefs", "AppConnector.Advertise", True, "SUBNET_ROUTES_FOUND"),
        ("prefs", "CorpDNS", True, "TAILSCALE_SETTING_FOUND"),
        ("prefs", "RunSSH", True, "TAILSCALE_SETTING_FOUND"),
        ("prefs", "RunWebClient", True, "TAILSCALE_SETTING_FOUND"),
        ("prefs", "AdvertiseServices", ["svc:x"], "TAILSCALE_SETTING_FOUND"),
        ("prefs", "ShieldsUp", True, "SHIELDS_UP"),
        ("prefs", "ShieldsUp", None, "SHIELDS_UP"),
        ("prefs", "AppConnector", None, "SERVE_NOT_CONFIRMED"),
    ],
)
def test_sim_every_unsafe_tailscale_setting_is_refused(
    tailscale: Tailscale, file: str, path: str, value: object, code: str
) -> None:
    content = copy.deepcopy(STATUS if file == "status" else PREFS)
    target, names = content, path.split(".")
    for name in names[:-1]:
        target = target[name]
    target[names[-1]] = value
    tailscale.set(file, content)
    with pytest.raises(ServeError) as caught:
        tailscale.serve.enable(tailscale.port)
    assert caught.value.code == code
    assert tailscale.log.lines() == []  # Nothing was changed.


def test_sim_only_the_gateway_port_can_be_published(tailscale: Tailscale) -> None:
    for port in (8000, 443, tailscale.port + 1):
        with pytest.raises(ServeError):
            tailscale.serve.enable(port)
    assert GATEWAY_PORT == 8444
    assert tailscale.log.lines() == []


async def test_sim_unsafe_change_while_on_turns_remote_off(
    tailscale: Tailscale, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(controller, "INSPECT_SECONDS", 0.3)
    async with tailscale.rig() as item:
        for change, content, text in (
            ("prefs", {**PREFS, "ExitNodeID": "x"}, "exit node"),
            ("config", {"TCP": {"8000": {"TCPForward": "127.0.0.1:8000"}}}, "not ours"),
            ("status", {**STATUS, "User": {"7": {"LoginName": "other@example.com"}}}, "changed"),
        ):
            await item.on()
            await asyncio.sleep(0.8)
            assert (await item.controller.status()).state == "on"  # Checks alone do no harm.
            tailscale.set(change, content)
            await item.until("off")
            assert text in (await item.controller.status()).warning, change
            assert tailscale.config() == {}
            tailscale.set("prefs", PREFS)
            tailscale.set("status", STATUS)


async def test_sim_unconfirmed_state_keeps_remote_unavailable(tailscale: Tailscale) -> None:
    async with tailscale.rig() as item:
        await item.on()
        process = item.service.process
        tailscale.set("behaviour", {"broken": True})
        await item.controller.turn_off()
        status = await item.controller.status()
        assert status.state == "unavailable" and "cannot confirm" in status.warning
        # A watcher that also saw the Serve command end changes nothing any more.
        await item.controller._turn_off("publishing_ended", item.controller._link)
        assert await item.controller.status() == status
        assert host.listeners(item.port) == [("127.0.0.1", process.pid)]  # The port is kept.
        assert (await item.http("GET", "/v1/status"))[0] == 503
        with pytest.raises(RemoteUnavailable):
            await item.controller.turn_on()
        tailscale.set("behaviour", {})
        await item.controller.turn_off()
        assert (await item.controller.status()).state == "off"
        assert host.listeners(item.port) == []


async def test_sim_a_hanging_tailscale_never_leaves_remote_on(
    tailscale: Tailscale, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(serve, "COMMAND_SECONDS", 1.0)
    async with tailscale.rig() as item:
        tailscale.set("behaviour", {"slow": 30})
        await item.controller.start()
        assert (await item.controller.status()).state == "unavailable"
        with pytest.raises(RemoteUnavailable):
            await item.controller.turn_on()
        assert item.service.starts == 0


async def test_real_program_that_takes_the_port_after_a_crash_is_reported(
    tailscale: Tailscale,
) -> None:
    code = (
        "import socket,sys,time\n"
        "while True:\n"
        "    s=socket.socket()\n"
        "    try:\n"
        f"        s.bind(('127.0.0.1',{tailscale.port})); s.listen(); print('taken',flush=True)\n"
        "        time.sleep(60)\n"
        "    except OSError: s.close()\n"
    )
    async with tailscale.rig() as item:
        await item.on()
        thief = subprocess.Popen([sys._base_executable, "-I", "-c", code], stdout=subprocess.PIPE)
        try:
            await asyncio.sleep(0.5)  # It cannot take the port while remote is on.
            assert host.listeners(item.port) == [("127.0.0.1", item.service.process.pid)]
            item.service.process.kill()
            await item.until("off")
            assert thief.stdout.readline().strip() == b"taken"
            status = await item.controller.status()
            assert f"python.exe (process {thief.pid})" in status.warning
            assert item.devices.revoked == 1
            assert ("remote_port_taken", 0) in item.events
            assert tailscale.config() == {}
        finally:
            thief.kill()
            thief.stdout.close()
            thief.wait()


def test_real_only_the_real_tailscale_program_is_started(tailscale: Tailscale) -> None:
    """Windows checks the signature. This starts no program."""
    real = TailscaleServe(tailscale.port, program=Path(sys._base_executable), service=Installed())
    with pytest.raises(ServeError, match="SERVE_NOT_CONFIRMED"):
        real.clear()
    if not PROGRAM.exists():
        pytest.skip("Tailscale is not installed.")
    with signed_by(PROGRAM, "Tailscale Inc."):
        with pytest.raises(PermissionError):
            PROGRAM.open("r+b")  # It cannot be replaced while it is in use.
    with pytest.raises(OSError):
        signed_by(PROGRAM, "Google LLC").__enter__()
