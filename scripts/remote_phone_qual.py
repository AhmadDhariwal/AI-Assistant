"""The checks and the live phone test behind Start-RemotePhoneTest.ps1 (Phase 4 Stage 2).

``preflight``, ``policy``, ``delivered`` and ``empty`` only read. ``run`` turns remote access on
with a disposable database and guides the owner through the test on the real phone. No secret is
printed or saved. The network policy and Shields Up are never changed here.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.client
import ipaddress
import json
import secrets
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
import winreg
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import remote_lifecycle_qual as life  # noqa: E402

from ai_assistant.remote import SHARED, host  # noqa: E402
from ai_assistant.remote.constants import (  # noqa: E402
    GATEWAY_PORT,
    HOLD_PORT_SECONDS,
    PHONE_HOST,
)
from ai_assistant.remote.serve import ServeError, TailscaleServe, expected  # noqa: E402

LAPTOP = "100.116.244.29"
CODEX_DIGEST = "6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377"
INSTALLED = Path(r"C:\Program Files\AI-Assistant Remote Gateway")
SERVICE_KEY = r"SYSTEM\CurrentControlSet\Services\AIAssistantRemoteGateway"
STREAM_SECONDS = 600
OWNER_SECONDS = 900  # How long each step waits for the owner.
# 49871 is the Codex broker. All of these stay closed for the phone.
CLOSED_PORTS = (8000, 8444, 445, 139, 11434, 49871)
# Opened on the phone. 445 and 139 are not: Chrome refuses 139 itself, and Windows resets a web
# request on 445, so their page fails even when the port is open. Their evidence is `delivered`.
PAGE_PORTS = (8000, 8444, 11434)


class Failed(Exception):
    """The test stops here. The script then turns everything off."""


# Read-only checks.


def codex_digest() -> str:
    from ai_assistant.coding.codex_sandbox import verify_codex_runtime_attestation

    result = verify_codex_runtime_attestation(
        repo_root=ROOT,
        codex_exe=ROOT / "vendor/codex/rust-v0.179.0/codex.exe",
        enforcer_exe=ROOT / "vendor/codex-policy-enforcer/CodexPolicyEnforcer.exe",
    )
    return str(result.wfp_policy_digest) if result.eligible else "not eligible"


def databases() -> dict[str, str]:
    """Hash and integrity of the real files. Opened as unchangeable, so nothing is written."""
    found = {}
    for name in ("assistant.db", "assistant.db.owner.db"):
        path = ROOT / "data" / name
        if not path.exists():
            found[name] = "missing"
            continue
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            state = connection.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            connection.close()
        found[name] = f"{state} {hashlib.sha256(path.read_bytes()).hexdigest()}"
    return found


def service_problem() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SERVICE_KEY) as key:
            values = {
                name: winreg.QueryValueEx(key, name)[0]
                for name in ("ObjectName", "ServiceSidType", "Start", "ImagePath")
            }
    except OSError:
        return "The gateway service is not installed."
    wanted = {
        "ObjectName": r"NT AUTHORITY\LocalService",
        "ServiceSidType": 3,
        "Start": 3,
        "ImagePath": f'"{INSTALLED}\\runtime\\python.exe" -I -m ai_assistant.gateway',
    }
    return "" if values == wanted else "The gateway service was changed since Stage 1."


def gateway_is_current() -> bool:
    """Whether the installed gateway holds exactly this working tree's code and phone page."""
    source, page = ROOT / "src/ai_assistant", ROOT / "frontend/dist/phone/browser"
    wanted = {
        "__init__.py": source / "__init__.py",
        "remote/__init__.py": source / "remote/__init__.py",
        **{f"remote/{name}.py": source / f"remote/{name}.py" for name in SHARED},
        **{f"gateway/{path.name}": path for path in (source / "gateway").glob("*.py")},
        **{f"gateway/web/{path.name}": path for path in page.iterdir()},
    }
    folder = INSTALLED / "app/ai_assistant"
    if not folder.is_dir():
        return False
    present = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file() and path.suffix != ".pyc"
    }
    return present == set(wanted) and all(
        (folder / name).read_bytes() == path.read_bytes() for name, path in wanted.items()
    )


def policy_open(serve: TailscaleServe) -> str:
    """Whether any rule lets another device in. Only a clear answer counts as closed."""
    try:
        netmap = serve._json("debug", "netmap")
    except ServeError:
        return "Tailscale did not answer."
    if not isinstance(netmap, dict) or "PacketFilterRules" not in netmap:
        return "Tailscale's answer has an unknown form."
    return "still open" if netmap["PacketFilterRules"] else ""


def tailscale_problem(serve: TailscaleServe) -> str:
    """Every setting that Studio itself checks, with Shields Up still on."""
    try:
        if serve._config():
            return "A Tailscale Serve setting exists."
        status = serve._json("status", "--json")
        if LAPTOP not in (status["Self"].get("TailscaleIPs") or []):
            return "This laptop's Tailscale address has changed."
        serve._examine()
    except ServeError as error:
        return "" if error.code == "SHIELDS_UP" else f"Tailscale: {error.code}"
    return "Shields Up is off. It must be on before the test."


def preflight(serve: TailscaleServe) -> dict[str, Any]:
    digest = codex_digest()
    files = databases()
    problems = [
        "" if digest == CODEX_DIGEST else "The Codex attestation is not the expected one.",
        service_problem(),
        tailscale_problem(serve),
        ""
        if not policy_open(serve)
        else 'The network policy is not closed. Paste {"acls": []} and save it first.',
        "" if host.listeners(life.CORE_PORT) == [] else "Studio is running. Close it first.",
        "" if host.listeners(GATEWAY_PORT) == [] else "Port 8444 is in use.",
        "" if host.WindowsService().pid() is None else "The gateway service is running.",
        "" if life.CHROME.is_file() else "Google Chrome is not installed.",
        ""
        if all(state.startswith("ok ") for state in files.values())
        else "A database check failed.",
        ""
        if (ROOT / "frontend/dist/phone/browser/index.html").is_file()
        else "The phone page is not built. Run npm run build in frontend.",
    ]
    return {
        "problems": [text for text in problems if text],
        "codex_digest": digest,
        "databases": files,
        "gateway_is_current": gateway_is_current(),
    }


# The network policy.


def phone_address(text: str) -> str:
    """One Tailscale address that is not this laptop's."""
    address = ipaddress.IPv4Address(text)
    if address not in ipaddress.IPv4Network("100.64.0.0/10") or text == LAPTOP:
        raise ValueError("Not a phone address.")
    return str(address)


def policy(phone: str) -> str:
    content = {
        "hosts": {"phone": phone, "studio-laptop": LAPTOP},
        "acls": [
            {"action": "accept", "src": ["phone"], "proto": "tcp", "dst": ["studio-laptop:443"]}
        ],
        "tests": [
            {
                "src": "phone",
                "proto": "tcp",
                "accept": ["studio-laptop:443"],
                "deny": [f"studio-laptop:{port}" for port in CLOSED_PORTS],
            }
        ],
    }
    return json.dumps(content, indent=2)


def _single(address: object) -> str:
    """One address, with or without its full-length mask."""
    text = str(address)
    return text.partition("/")[0] if text.endswith(("/32", "/128")) else text


def delivered(netmap: dict[str, Any], phone: str) -> str:
    """Why the rules that reached this laptop are not exactly the wanted ones, or nothing."""
    peers, rules = netmap.get("Peers") or [], netmap.get("PacketFilterRules") or []
    if not rules:
        return "The new policy has not arrived yet."
    if len(peers) != 1:
        return f"{len(peers)} other devices are visible. Exactly one phone is allowed."
    addresses = {_single(item) for item in peers[0].get("Addresses") or []}
    if phone not in addresses:
        return "The visible device does not have the phone's address."
    if (peers[0].get("Hostinfo") or {}).get("OS") != "android":
        return "The visible device is not an Android phone."
    me = {_single(item) for item in netmap["SelfNode"]["Addresses"]}
    for rule in rules:
        if rule.keys() - {"SrcIPs", "DstPorts", "IPProto"} or not rule.get("DstPorts"):
            return "The policy gives more than the one permission."
        if not {_single(item) for item in rule["SrcIPs"]} <= addresses:
            return "The policy lets another device in."
        if rule.get("IPProto") != [6]:
            return "The policy allows more than TCP."
        for target in rule["DstPorts"]:
            if _single(target["IP"]) not in me or target["Ports"] != {"First": 443, "Last": 443}:
                return "The policy opens more than port 443 of this laptop."
    return ""


# The live test.


def peer_route(status: dict[str, Any]) -> str:
    """How the phone is connected now, without its address."""
    for peer in (status.get("Peer") or {}).values():
        address = str(peer.get("CurAddr") or "")
        if not address:
            return "through a Tailscale relay" if peer.get("Relay") else "unknown"
        ip = ipaddress.ip_address(address.rpartition(":")[0].strip("[]"))
        return "directly in the same network" if ip.is_private else "directly over the internet"
    return "no device"


class Live:
    """One complete run. A rehearsal with a software phone replaces the marked parts."""

    stream_seconds = STREAM_SECONDS
    patch = ""

    def __init__(self, report: Path) -> None:
        self.report = report
        self.results: dict[str, Any] = {}
        self.serve = self.make_serve()
        self.core: subprocess.Popen[str] | None = None
        self.chrome: subprocess.Popen[bytes] | None = None
        self.bearer = ""

    # Replaced in a rehearsal.

    def make_serve(self) -> TailscaleServe:
        return TailscaleServe(GATEWAY_PORT)

    def say(self, text: str) -> None:
        print("\n" + text, flush=True)

    def ask(self, question: str) -> bool:
        while True:
            answer = input(f"{question} [Y/N] ").strip().lower()
            if answer in ("y", "n"):
                return answer == "y"

    def act(self, step: str) -> None:
        """The owner does it on the phone."""

    def https(self, path: str, **headers: str) -> int:
        """Through the published address from this laptop, with the real certificate."""
        connection = http.client.HTTPSConnection(PHONE_HOST, timeout=20)
        raw = socket.create_connection((LAPTOP, 443), 20)
        connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=PHONE_HOST)
        try:
            connection.request("GET", path, headers=headers)
            return connection.getresponse().status
        finally:
            connection.close()

    def end_serve_command(self) -> None:
        """End the publishing command by force, as Task Manager would."""
        script = (
            "Get-CimInstance Win32_Process -Filter \"Name='tailscale.exe'\" | Where-Object "
            "{ $_.CommandLine -like '*serve --https=443*' } | ForEach-Object "
            "{ Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }"
        )
        shell = life._SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"
        done = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if len(done.stdout.split()) != 1:
            raise Failed("The Serve command was not found.")

    def stop_gateway(self) -> None:
        subprocess.run(
            [str(life._SYSTEM32 / "sc.exe"), "stop", "AIAssistantRemoteGateway"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=15,
        )

    def studio(self, folder: Path, token: str) -> None:
        """A visible Studio window that is already signed in to the disposable database."""
        import websockets.sync.client as ws_client

        profile = folder / "chrome"
        self.chrome = subprocess.Popen(
            [
                str(life.CHROME),
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--window-size=1100,900",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                f"--app=http://127.0.0.1:{life.CORE_PORT}/settings",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        port_file = profile / "DevToolsActivePort"
        self.wait(lambda: port_file.is_file() and port_file.read_text().count("\n"), "Chrome", 30)
        port = port_file.read_text().split()[0]

        def page() -> str:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as reply:
                pages = [item for item in json.load(reply) if item["type"] == "page"]
            return str(pages[0]["webSocketDebuggerUrl"]) if pages else ""

        with ws_client.connect(str(self.wait(page, "Chrome", 30)), open_timeout=5) as socket_:
            tab = life.Tab(socket_)
            life._enroll(tab, life._pairing_code(token))
            tab.wait("!!document.querySelector('a[href=\"/settings\"]')", "Studio")
            tab.evaluate("document.querySelector('a[href=\"/settings\"]').click()")
            tab.wait("!!document.querySelector('ai-remote-access')", "the settings page")

    # Building blocks.

    def note(self, name: str, result: object = "passed") -> None:
        self.results[name] = result
        print(f"  [{name}] {result}", flush=True)

    @staticmethod
    def wait(condition: Callable[[], Any], label: str, seconds: float, every: float = 0.2) -> Any:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if found := condition():
                return found
            time.sleep(every)
        raise Failed(f"Timed out: {label}")

    def view(self) -> dict[str, Any]:
        return life._api("GET", "/api/v1/remote", self.bearer)

    def post(self, path: str, **body: object) -> dict[str, Any]:
        return life._api("POST", "/api/v1/remote" + path, self.bearer, body)

    def confirm(self, name: str, question: str) -> None:
        if not self.ask(question):
            raise Failed(f"The owner answered no: {question}")
        self.note(name, "passed, seen by the owner")

    def published(self) -> bool:
        config = self.serve._config()
        if not config:
            return False
        inner = config.get("Foreground") or {}
        if config.keys() != {"Foreground"} or list(inner.values()) != [expected(GATEWAY_PORT)]:
            raise Failed("Tailscale Serve has an unexpected setting.")
        return True

    def gone(self, name: str, started: float, limit: float = 2.0) -> None:
        self.wait(lambda: not self.published(), f"{name}: Serve still exists", 15, 0.02)
        seconds = round(time.monotonic() - started, 2)
        if seconds > limit:
            raise Failed(f"{name}: Serve was gone only after {seconds} seconds.")
        self.note(name, f"passed, Serve gone after {seconds} s")

    def off(self, text: str) -> None:
        state = self.wait(lambda: (v := self.view())["state"] == "off" and v, "remote off", 20)
        if text not in str(state["warning"] or ""):
            raise Failed(f"Unexpected reason: {state['warning']}")
        life._wait_no_listener(GATEWAY_PORT)

    def start_core(self, folder: Path, token: str, **options: Any) -> None:
        self.core, log = life._launch_core(folder, token, patch=self.patch, **options)
        life._wait_health(log_path=log)
        self.bearer = life._pair_session(token)

    def turn_on(self) -> None:
        try:
            state = self.post("/power", on=True)
        except AssertionError:
            raise Failed(f"Remote was not turned on. {self.view()['warning']}") from None
        if state["state"] != "on" or not state["published"] or not self.published():
            raise Failed("Remote is not published correctly.")

    # The test.

    def run(self) -> None:
        token = secrets.token_urlsafe(32)
        try:
            with tempfile.TemporaryDirectory(
                prefix="studio-phone-test-", ignore_cleanup_errors=True
            ) as temp:
                folder = Path(temp).resolve()
                life._prepare_temp_project(folder)
                try:
                    self.laptop_start(folder, token)
                    self.phone_steps()
                    self.laptop_end(folder, token)
                    self.results["outcome"] = "passed"
                finally:
                    self.close()
        except Failed as error:
            self.results["outcome"] = f"FAILED: {error}"
            raise
        except BaseException as error:
            # The text of an unexpected error could hold private values. Its kind is enough here.
            self.results["outcome"] = f"FAILED: {type(error).__name__}"
            raise
        finally:
            for name, reason in {
                "second_device": "needs a second device in the private network",
                "power_cut": "needs the power button",
                "battery_day": "needs two days of normal use",
            }.items():
                self.results[name] = f"NOT RUN: {reason}"
            self.report.parent.mkdir(parents=True, exist_ok=True)
            self.report.write_text(json.dumps(self.results, indent=2) + "\n", encoding="utf-8")

    def close(self) -> None:
        """Each part ends even if another one fails."""
        core, self.core = self.core, None
        if core is not None and core.poll() is None:
            try:
                life._stop_core_graceful(core)
            except BaseException:
                core.kill()
                core.wait(5)
        if self.chrome is not None:
            self.chrome.kill()
            self.chrome.wait(5)
            self.chrome = None

    def laptop_start(self, folder: Path, token: str) -> None:
        self.results["started"] = datetime.now(UTC).isoformat()
        self.start_core(folder, token)
        if self.view()["state"] != "off" or self.published():
            raise Failed("Remote was not off at the start.")
        self.note("off_at_start")
        self.studio(folder, token)
        self.bearer = life._pair_session(token)
        self.turn_on()
        self.note("on_and_published")
        self.say("Checking the HTTPS address. The first time, this can take one minute.")
        self.wait(self.certificate, "the HTTPS address", 150, 2)
        self.note("https_with_a_valid_certificate")
        # Tailscale removes this header itself, so it is sent straight to the gateway.
        status, text = life._http_raw(
            GATEWAY_PORT, "GET", "/v1/status", headers={"Tailscale-Funnel-Request": "?1"}
        )
        if status != 400 or "INVALID_HEADERS" not in text:
            raise Failed(f"The gateway did not refuse the Funnel header itself: {status}")
        refused = {
            "forged_funnel_header": status,
            "other_host_name": self.https("/v1/status", Host=LAPTOP),
            "other_website": self.https("/v1/status", Origin="https://example.com"),
        }
        if any(status < 400 for status in refused.values()):
            raise Failed(f"A forged request was accepted: {refused}")
        self.note("forged_requests_refused", refused)

    def certificate(self) -> bool:
        try:
            return self.https("/v1/status") == 200
        except (OSError, http.client.HTTPException):
            return False

    def phone_steps(self) -> None:
        self.say(
            "STEP A. On the phone: turn Wi-Fi OFF, so that it uses mobile data. Turn Tailscale ON."
        )
        self.say(
            "STEP B. In the Studio window on this laptop, press 'Pair a phone'.\n"
            "Scan the code with the phone's camera and open it in Chrome. Press 'Create passkey'.\n"
            "Compare the two numbers, then press 'Yes, pair this phone' on the laptop.\n"
            "The code works for 60 seconds. If it runs out, press 'Pair a phone' again."
        )
        self.act("pair")
        self.wait(lambda: self.view()["phone"], "pairing", OWNER_SECONDS)
        self.note("paired")
        self.note("connection", peer_route(self.serve._json("status", "--json")))
        self.say("STEP C. On the phone: press 'Sign in with passkey'.")
        self.act("sign in")
        self.wait(lambda: self.view()["phone"]["signed_in"], "sign-in", OWNER_SECONDS)
        self.note("signed_in")
        minutes = self.stream_seconds // 60
        self.say(
            f"STEP D. On the phone: press 'Start test stream'. Keep the page open and the screen\n"
            f"on for {minutes} minutes. Wait here."
        )
        self.act("stream")
        self.wait(self.streaming, "the test stream", OWNER_SECONDS)
        end = time.monotonic() + self.stream_seconds
        while (left := end - time.monotonic()) > 0:
            if not self.streaming():
                raise Failed(f"The stream ended {int(left)} seconds too early.")
            time.sleep(min(1.0, left))
        self.note("stream", f"passed, open for {self.stream_seconds} s")
        self.confirm("stream_counted", "Does the phone still show 'Running' with a rising number?")
        self.say("STEP E. Lock the phone's screen, wait one minute, and unlock it.")
        self.confirm(
            "screen_lock", "Does the phone show 'Connected', or 'Sign in' that works again?"
        )
        self.say(
            "STEP F. On the phone, open a new tab. Three addresses follow, one after the other."
        )
        for port in PAGE_PORTS:
            self.say(f"Open http://{PHONE_HOST}:{port}")
            self.confirm(f"port_{port}_closed", f"Does the page with :{port} FAIL to open?")
        self.say(
            "STEP G. On the phone, go back to the Studio tab. Press 'Start test stream' if it is\n"
            "stopped, and keep looking at the phone. The laptop now removes the phone."
        )
        self.act("stream again")
        self.wait(self.streaming, "the test stream", OWNER_SECONDS)
        time.sleep(1)
        before = self.connections()
        started = time.monotonic()
        if self.post("/phone/revoke")["phone"] is not None:
            raise Failed("The phone was not removed.")
        self.wait(lambda: not before & self.connections(), "the stream to close", 10, 0.02)
        seconds = round(time.monotonic() - started, 2)
        if seconds > 2:
            raise Failed(f"The stream closed only after {seconds} seconds.")
        self.note("revoked", f"passed, stream closed after {seconds} s")
        self.confirm("revoked_on_phone", "Does the phone say that the session has ended?")
        self.say("STEP H. On the phone: press 'Sign in with passkey'.")
        self.act("sign in after removal")
        self.confirm("removed_phone_stays_out", "Does it say that the laptop removed this phone?")
        started = time.monotonic()
        self.post("/power", on=False)
        self.gone("turned_off", started, 10)
        self.off("")
        self.say("STEP I. On the phone: load the page again.")
        self.confirm("off_on_phone", "Does the page fail to load, or say 'Not connected'?")
        self.say("The phone is no longer needed. The rest runs by itself, for about two minutes.")

    def streaming(self) -> bool:
        phone = self.view()["phone"]
        return bool(phone and phone["streams"] == 1)

    @staticmethod
    def connections() -> set[str]:
        """Open connections to the gateway. While remote is quiet, only the stream has one."""
        done = subprocess.run(
            [str(life._SYSTEM32 / "netstat.exe"), "-ano", "-p", "TCP"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
        rows = [line.split() for line in done.stdout.splitlines()]
        return {
            row[2]
            for row in rows
            if len(row) == 5 and row[1] == f"127.0.0.1:{GATEWAY_PORT}" and row[3] == "ESTABLISHED"
        }

    def laptop_end(self, folder: Path, token: str) -> None:
        self.turn_on()
        started = time.monotonic()
        self.stop_gateway()
        self.gone("gateway_stopped", started)
        self.off("gateway stopped unexpectedly")
        self.turn_on()
        started = time.monotonic()
        self.end_serve_command()
        self.gone("serve_command_ended", started)
        self.off("Serve stopped unexpectedly")
        self.turn_on()
        assert self.core is not None
        started = time.monotonic()
        self.core.kill()
        self.core.wait(5)
        self.gone("core_ended", started)
        if life._wait_gateway_status(503)[0] != 503:
            raise Failed("The gateway still answers without the core.")
        life._wait_no_listener(GATEWAY_PORT, HOLD_PORT_SECONDS + 15)
        self.start_core(folder, token, period_seconds=8.0)
        if self.view()["state"] != "off" or self.published():
            raise Failed("Remote was not off after a restart.")
        self.note("off_after_restart")
        self.turn_on()
        started = time.monotonic() + self.view()["seconds_left"] + 1
        self.gone("time_limit", started)
        self.off("12-hour limit")


def tie_children() -> None:
    """If this program is ended by force, Windows also ends Studio and Chrome that it started."""
    from ai_assistant.tools.windows_lpac import ExtendedLimit

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    limit = ExtendedLimit()
    limit.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE. The handle closes when this program ends.
    if not (
        kernel.SetInformationJobObject(job, 9, ctypes.byref(limit), ctypes.sizeof(limit))
        and kernel.AssignProcessToJobObject(job, ctypes.c_void_p(kernel.GetCurrentProcess()))
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "policy", "delivered", "empty", "run"))
    parser.add_argument("--phone", default="")
    parser.add_argument("--report", type=Path)
    given = parser.parse_args()
    serve = TailscaleServe(GATEWAY_PORT)
    if given.action == "preflight":
        found = preflight(serve)
        print(json.dumps(found))
        return 1 if found["problems"] else 0
    if given.action in ("policy", "delivered"):
        try:
            phone = phone_address(given.phone)
        except ValueError:
            print("This is not a phone address. It must start with 100.")
            return 2
        if given.action == "policy":
            print(policy(phone))
            return 0
        try:
            reason = delivered(serve._json("debug", "netmap"), phone)
        except ServeError:
            reason = "Tailscale did not answer."
        print(reason or "ok")
        return 1 if reason else 0
    if given.action == "empty":
        reason = policy_open(serve)
        print(reason or "ok")
        return 1 if reason else 0
    if given.report is None:
        parser.error("run needs --report")
    tie_children()
    try:
        Live(given.report).run()
    except Failed as error:
        print(f"\nSTOPPED: {error}", flush=True)
        return 1
    except KeyboardInterrupt:
        print("\nSTOPPED by the owner.", flush=True)
        return 1
    print("\nAll live tests passed.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
