"""The checks and the live phone test behind Start-RemotePhoneTest.ps1 (Phase 4, Stages 2 to 4).

``preflight``, ``policy``, ``delivered`` and ``empty`` only read. ``run`` turns remote access on
with a disposable database and guides the owner through the test on the real phone. The steps are
those of ENABLED_STAGE. No secret is printed or saved. The network policy and Shields Up are never
changed here.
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
import uuid
import winreg
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Lock, Thread
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import remote_lifecycle_qual as life  # noqa: E402
from remote_phone_core import CLOUD_TEXT, CODING_GOAL  # noqa: E402

from ai_assistant.remote import SHARED, host  # noqa: E402
from ai_assistant.remote.constants import (  # noqa: E402
    ENABLED_STAGE,
    GATEWAY_PORT,
    HOLD_PORT_SECONDS,
    PHONE_HOST,
)
from ai_assistant.remote.serve import ServeError, TailscaleServe, expected  # noqa: E402

LAPTOP = "100.116.244.29"
CODEX_DIGEST = "6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377"
INSTALLED = Path(r"C:\Program Files\AI-Assistant Remote Gateway")
SERVICE_KEY = r"SYSTEM\CurrentControlSet\Services\AIAssistantRemoteGateway"
STAGES = (2, 3, 4)  # The stages that this script has steps for.
STREAM_SECONDS = 600
OWNER_SECONDS = 900  # How long each step waits for the owner.
TRIES = 3  # For the two steps in which the owner has to be quick.
# 49871 is the Codex broker. All of these stay closed for the phone.
CLOSED_PORTS = (8000, 8444, 445, 139, 11434, 49871)
# Opened on the phone. 445 and 139 are not: Chrome refuses 139 itself, and Windows resets a web
# request on 445, so their page fails even when the port is open. Their evidence is `delivered`.
PAGE_PORTS = (8000, 8444, 11434)


HOLD_SECONDS = 20  # The laptop's answer waits this long, so that the owner can cut the connection.
WARNING_SECONDS = 360  # The phone warns below 30 minutes and below 5 minutes.
LONG_REPLY = 100


class Failed(Exception):
    """The test stops here. The script then turns everything off."""


class Ended(Failed):
    """The short test period ended before the owner was ready. It can start again."""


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


def page_problem(root: Path = ROOT) -> str:
    """The test must not run with a page that is missing or older than its source."""
    built = root / "frontend/dist/phone/browser/index.html"
    if not built.is_file():
        return "The phone page is not built. Run npm run build in frontend."
    source = [root / "frontend/angular.json", root / "frontend/src/styles.scss"]
    source += [
        path for path in (root / "frontend/src/phone").rglob("*") if ".spec." not in path.name
    ]
    newest = max(path.stat().st_mtime for path in source if path.is_file())
    if built.stat().st_mtime < newest:
        return "The phone page is older than its source. Run npm run build in frontend."
    return ""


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
        page_problem(),
        "" if ENABLED_STAGE in STAGES else f"There are no steps for Stage {ENABLED_STAGE}.",
    ]
    return {
        "stage": ENABLED_STAGE,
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

    stage = ENABLED_STAGE
    stream_seconds = STREAM_SECONDS
    warning_seconds = WARNING_SECONDS
    long_reply = LONG_REPLY
    hold_seconds: float = HOLD_SECONDS
    patch = ""

    def __init__(self, report: Path) -> None:
        self.report = report
        self.results: dict[str, Any] = {"stage": self.stage}
        self.folder, self.token = Path(), ""
        self.serve = self.make_serve()
        self.core: subprocess.Popen[str] | None = None
        self.chrome: subprocess.Popen[bytes] | None = None
        self.bearer = ""
        self.door = Lock()
        self.lost_text = ""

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

    def signed[T](self, call: Callable[[str], T]) -> T:
        """Studio signs this script out too: after 15 quiet minutes, for example while a question
        waits for its answer, and after one hour. A refused request did nothing."""
        used = self.bearer
        try:
            return call(used)
        except AssertionError as error:
            if " returned 401:" not in str(error):
                raise
        with self.door:
            if self.bearer == used:
                self.bearer = life._pair_session(self.token)
        return call(self.bearer)

    def view(self) -> dict[str, Any]:
        return self.signed(lambda bearer: life._api("GET", "/api/v1/remote", bearer))

    def post(self, path: str, **body: object) -> dict[str, Any]:
        return self.signed(lambda bearer: life._api("POST", "/api/v1/remote" + path, bearer, body))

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

    def start_core(self, *, cloud: bool = False, **options: Any) -> None:
        patch = self.patch
        if self.stage > 2:
            patch += (
                f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import "
                f"remote_phone_core as _s; _s.install({str(self.folder)!r}, cloud={cloud}); "
            )
            options |= (
                {"cloud_key": "sk-simulated-" + secrets.token_hex(16)} if cloud else {"mock": True}
            )
        self.core, log = life._launch_core(self.folder, self.token, patch=patch, **options)
        life._wait_health(log_path=log)
        self.bearer = life._pair_session(self.token)

    def end_core(self) -> None:
        core, self.core = self.core, None
        if core is not None and core.poll() is None:
            try:
                life._stop_core_graceful(core)
            except BaseException:
                core.kill()
                core.wait(5)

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
                self.folder, self.token = Path(temp).resolve(), token
                life._prepare_temp_project(self.folder)
                try:
                    self.laptop_start()
                    self.phone_steps()
                    self.laptop_end()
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
        self.end_core()
        if self.chrome is not None:
            self.chrome.kill()
            self.chrome.wait(5)
            self.chrome = None

    def laptop_start(self) -> None:
        self.results["started"] = datetime.now(UTC).isoformat()
        self.start_core(cloud=self.stage == 4)
        if self.view()["state"] != "off" or self.published():
            raise Failed("Remote was not off at the start.")
        self.note("off_at_start")
        self.studio(self.folder, self.token)
        self.bearer = life._pair_session(self.token)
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
        if self.stage == 3:
            self.invent()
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
        self.wait_sign_in("signed_in")
        {2: self.stage2_steps, 3: self.stage3_steps, 4: self.stage4_steps}[self.stage]()
        started = time.monotonic()
        self.post("/power", on=False)
        self.gone("turned_off", started, 10)
        self.off("")
        self.say(
            "LAST STEP. On the phone: close Chrome completely (remove it from the recent apps).\n"
            f"Open Chrome again and open https://{PHONE_HOST}\n"
            "Wait up to 30 seconds. The phone first has to notice that nothing answers."
        )
        self.confirm("off_on_phone", "Does the page say 'Laptop offline'?")
        self.say("The phone is no longer needed. The rest runs by itself, for about two minutes.")

    def wait_sign_in(self, name: str) -> None:
        def signed_in() -> bool:
            view = self.view()
            if view["state"] != "on":
                raise Ended("Remote access ended before the sign-in.")
            return bool(view["phone"]["signed_in"])

        self.wait(signed_in, "sign-in", OWNER_SECONDS)
        self.note(name)

    def stage2_steps(self) -> None:
        minutes = self.stream_seconds // 60
        self.say(
            f"STEP D. On the phone: press 'Start test stream'. Keep the page open and the screen\n"
            f"on for {minutes} minutes. Wait here."
        )
        self.act("stream")
        # Exactly one from here on. A second one would mean that the first was cut off.
        self.wait(lambda: self.streams() == 1, "the test stream", OWNER_SECONDS)
        end = time.monotonic() + self.stream_seconds
        while (left := end - time.monotonic()) > 0:
            if self.streams() != 1:
                raise Failed(f"The stream was interrupted {int(left)} seconds too early.")
            time.sleep(min(1.0, left))
        self.note("stream", f"passed, open for {self.stream_seconds} s")
        self.confirm("stream_counted", "Does the phone still show 'Running' with a rising number?")
        self.say("STEP E. Lock the phone's screen, wait one minute, and unlock it.")
        self.confirm(
            "screen_lock",
            "Does the phone show 'Connected', or 'Sign in with passkey' that works again?",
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
        self.revoke("STEP H")

    def revoke(self, step: str) -> None:
        """While a stream is open on the phone."""
        time.sleep(1)
        before = self.connections()
        if not before:
            raise Failed("No stream was open when the laptop removed the phone.")
        started = time.monotonic()
        if self.post("/phone/revoke")["phone"] is not None:
            raise Failed("The phone was not removed.")
        self.wait(lambda: not before & self.connections(), "the stream to close", 10, 0.02)
        seconds = round(time.monotonic() - started, 2)
        if seconds > 2:
            raise Failed(f"The stream closed only after {seconds} seconds.")
        self.note("revoked", f"passed, stream closed after {seconds} s")
        self.confirm("revoked_on_phone", "Does the phone say 'The session has ended'?")
        self.say(f"{step}. On the phone: press 'Sign in with passkey'.")
        self.act("sign in after removal")
        self.confirm("removed_phone_stays_out", "Does it say 'The laptop has removed this phone'?")

    # Stage 3.

    def api(self, method: str, path: str, body: dict[str, Any] | None = None, **more: str) -> Any:
        """Studio on the laptop, for example another window. It waits for no reply to end."""
        headers = {
            "Origin": f"http://127.0.0.1:{life.CORE_PORT}",
            "Sec-Fetch-Site": "same-origin",
            "X-Assistant-Client": "local-chat",
            **{name.replace("_", "-"): value for name, value in more.items()},
        }
        content = None if body is None else json.dumps(body).encode()

        def ask(bearer: str) -> str:
            status, text = life._http_raw(
                life.CORE_PORT,
                method,
                "/api/v1" + path,
                body=content,
                headers=headers | {"Authorization": f"Bearer {bearer}"},
                timeout=150,
            )
            if status == 401:
                raise AssertionError(f"{method} {path} returned 401:")
            if not 200 <= status < 300:
                raise Failed(f"Studio refused {method} {path}: {status}")
            return text

        return json.loads(self.signed(ask))

    def set(self, name: str, seconds: float) -> None:
        (self.folder / name).write_text(str(seconds), encoding="ascii")

    def chat(self, identifier: str) -> dict[str, Any]:
        return dict(self.api("GET", f"/conversations/{identifier}?after=0&limit=100"))

    def chats(self) -> list[dict[str, Any]]:
        return list(self.api("GET", "/conversations?limit=100")["items"])

    def write(self, identifier: str, text: str) -> None:
        body = {
            "text": text,
            "expected_revision": self.chat(identifier)["revision"],
            "mode": "conversation",
        }
        path = f"/conversations/{identifier}/messages"
        self.api("POST", path, body, Idempotency_Key=uuid.uuid4().hex)

    def invent(self) -> None:
        """Invented content only, in the disposable database."""
        self.set("reply", 1)
        self.invented = str(self.api("POST", "/conversations", {"title": "Invented chat"})["id"])
        self.write(self.invented, "Invented question")
        self.api("POST", "/tasks", {"instruction": "Invented task"})

    def reply_running(self) -> bool:
        return self.chat(self.invented)["active_turn"] is not None

    def stopped(self) -> bool:
        return bool(self.api("GET", "/system/status")["stop_active"])

    def reset_stop(self) -> None:
        generation = self.api("GET", "/system/status")["stop_generation"]
        self.api(
            "POST",
            "/system/emergency-stop",
            {"action": "reset", "expected_generation": generation},
        )
        if self.stopped():
            raise Failed("Emergency Stop was not reset on the laptop.")

    def emergency_stop(self, name: str, act: str, instruction: str) -> None:
        """A mock reply runs on the laptop until the phone stops it."""
        self.set("reply", self.long_reply)
        write = partial(self.write, self.invented, "Invented long work")

        def begin() -> None:
            # The laptop's own page waits for the whole reply, so this runs beside the test.
            Thread(target=self.quietly, args=(write,), daemon=True).start()
            self.wait(self.reply_running, "the running mock reply", 10)

        begin()
        self.say(instruction)
        self.act(act)
        end = time.monotonic() + OWNER_SECONDS
        while not self.stopped():
            if time.monotonic() > end:
                raise Failed("Timed out: Emergency Stop from the phone")
            if not self.reply_running() and not self.stopped():
                begin()  # The owner took longer than one reply.
            time.sleep(0.05)
        started = time.monotonic()
        self.wait(lambda: not self.reply_running(), "the running work to end", 10, 0.02)
        seconds = round(time.monotonic() - started, 2)
        if seconds > 3:
            raise Failed(f"The running work ended only {seconds} seconds after the stop.")
        last = self.chat(self.invented)["messages"][-1]
        if last["role"] == "assistant" and last["disposition"] == "complete":
            raise Failed("The running work was finished, not stopped.")
        self.note(name, f"passed, the running work ended {seconds} s after the stop")
        self.confirm(
            f"{name}_confirmed",
            "Does the phone say 'Emergency Stop confirmed by the laptop', in less than 3 seconds?",
        )

    @staticmethod
    def quietly(work: Callable[[], None]) -> None:
        """A reply that is stopped, or a core that is ended, is no error here."""
        try:
            work()
        except (Failed, OSError, http.client.HTTPException):
            pass

    def restart(self, name: str, **options: Any) -> None:
        """Another disposable core on the same database. The phone stays paired."""
        self.post("/power", on=False)
        self.off("")
        self.end_core()
        self.start_core(**options)
        self.turn_on()
        self.wait(self.certificate, "the HTTPS address", 150, 2)
        self.say(
            "The laptop has started again. On the phone: load the page again. "
            "Press 'Sign in with passkey'."
        )
        self.act("sign in")
        self.wait_sign_in(name)

    def stage3_steps(self) -> None:
        self.say(
            "STEP D. On the phone: open 'Chats' and there 'Invented chat'. Then open 'Tasks' and "
            "its entry,\n"
            f"'Coding' and there '{CODING_GOAL}', 'Flows' (it is empty) and 'Status'."
        )
        self.act("read")
        self.confirm(
            "readable",
            "Did every one of them open, and did the chat show 'Invented question' and an answer?",
        )
        self.confirm(
            "read_only", "Is there NO 'New chat' button and NO field to write a message in a chat?"
        )
        self.confirm("mobile_data", "Is Wi-Fi still off, so that the phone uses mobile data?")
        press = "press 'Emergency Stop', read the question, then press 'Confirm stop'."
        self.emergency_stop(
            "emergency_stop",
            "stop",
            f"STEP E. A mock reply is running on the laptop. On the phone: {press}",
        )
        self.confirm(
            "reset_not_offered", "Is there NO button on the phone that resets Emergency Stop?"
        )
        self.reset_stop()
        self.emergency_stop(
            "emergency_stop_again",
            "stop",
            f"STEP F. Emergency Stop was reset on the laptop, and a new reply runs. Again: {press}",
        )
        self.reset_stop()
        self.say("STEP G. On the phone: press 'Sign out'.")
        self.act("sign out")
        self.wait(lambda: not self.view()["phone"]["signed_in"], "sign-out", OWNER_SECONDS)
        self.emergency_stop(
            "emergency_stop_without_session",
            "stop",
            f"A new reply runs. Do NOT sign in. On the phone: {press}",
        )
        self.reset_stop()
        self.time_warning()
        self.confirm(
            "warning",
            "Does the phone show a warning 'Remote access and remote Emergency Stop end'?",
        )
        self.say("Keep the page open. In about one minute, the warning turns red.")
        self.wait(lambda: self.view()["seconds_left"] <= 298, "five minutes left", 120)
        self.act("warning")
        self.confirm("urgent_warning", "Is the same warning red now?")

    def time_warning(self) -> None:
        self.say("STEP H. The time warning. The laptop now allows only six minutes.")
        for _ in range(TRIES):
            while not self.ask(
                "Is the phone in your hand and unlocked, so that you can sign in within two "
                "minutes?"
            ):
                self.say("Take your time. Answer Y when you are ready.")
            try:
                self.restart(
                    "signed_in_for_the_warning", period_seconds=float(self.warning_seconds)
                )
                return
            except Ended:
                self.say("The six minutes are over. They start again.")
        raise Failed("The six minutes ended before the sign-in, three times.")

    # Stage 4.

    def newest_chat(self) -> dict[str, Any] | None:
        found = max(self.chats(), key=lambda item: item["created_at"], default=None)
        return None if found is None else self.chat(found["id"])

    def user_messages(self) -> int:
        """All messages from the phone. Nothing else writes in this database."""
        return sum(
            item["role"] == "user"
            for chat in self.chats()
            for item in self.chat(chat["id"])["messages"]
        )

    def cloud_requests(self) -> int:
        file = self.folder / "cloud-requests.txt"
        return file.read_text(encoding="ascii").count("1") if file.exists() else 0

    def reply_ended(self) -> bool:
        chat = self.newest_chat()
        return bool(chat and chat["messages"] and chat["active_turn"] is None)

    def stage4_steps(self) -> None:
        self.say(
            "STEP D. A cloud message. The provider is SIMULATED: nothing leaves this laptop and "
            "nothing is paid.\n"
            "On the phone: press 'New chat'. Write: Cloud question. Press 'Review & send'.\n"
            "Read the review, then press 'Confirm with fingerprint' and use your fingerprint."
        )
        self.act("cloud")
        self.wait(self.cloud_requests, "the approved message", OWNER_SECONDS)
        self.wait(self.reply_ended, "the simulated reply", 60)
        if (self.cloud_requests(), self.user_messages()) != (1, 1):
            raise Failed("One message did not lead to exactly one simulated request.")
        self.note("cloud_message", "passed, one message, one simulated request, nothing paid")
        self.confirm(
            "cloud_review",
            "Did 'Review cloud message' show the provider, the model, the price limit and your "
            "text BEFORE the fingerprint?",
        )
        self.confirm("cloud_reply", f"Does the chat show '{CLOUD_TEXT}'?")
        self.set("reply", 15)
        self.restart("signed_in_with_the_mock_model")
        before = len(self.chats())
        self.say(
            "STEP E. On the phone: press 'Back to chats' if a chat is open, then 'New chat'.\n"
            "Press 'Rename', write: Phone test. Press 'Save name'."
        )
        self.act("new chat")
        self.wait(
            lambda: (
                len(self.chats()) > before
                and any(item["title"].strip().lower() == "phone test" for item in self.chats())
            ),
            "the new chat with the name Phone test",
            OWNER_SECONDS,
        )
        self.note("new_chat_and_rename")
        sent = self.user_messages()
        self.say(
            "STEP F. On the phone: write: Invented question. Press 'Send' and keep looking. The "
            "mock reply takes 15 seconds."
        )
        self.act("send")
        self.wait(lambda: self.user_messages() == sent + 1, "the message", OWNER_SECONDS)
        self.wait(self.reply_ended, "the mock reply", 60)
        self.confirm("live_reply", "Did the reply grow word by word, up to 'word 30'?")
        self.set("reply", self.long_reply)
        self.say(
            "STEP G. On the phone: write: Second question. Press 'Send'. After some words, press "
            "'Stop reply'."
        )
        self.act("send and stop")
        self.wait(lambda: self.user_messages() == sent + 2, "the message", OWNER_SECONDS)
        self.wait(self.reply_ended, "the stopped reply", self.long_reply + 30)
        last = (self.newest_chat() or {})["messages"][-1]
        if last["role"] == "assistant" and last["disposition"] == "complete":
            raise Failed("The reply was finished, not stopped.")
        self.confirm("stop_reply", "Has the reply stopped growing, and is 'Send' back?")
        self.lost_connection()
        self.set("reply", self.long_reply)
        self.say(
            "STEP I. On the phone: write: Last question. Press 'Send' and keep looking at the "
            "phone.\nWhile the reply grows, the laptop removes the phone."
        )
        self.act("send and follow")
        self.wait(self.streaming, "the live reply", OWNER_SECONDS)
        self.revoke("STEP J")

    def lost_connection(self) -> None:
        self.say("STEP H. A lost connection.")
        for number in range(1, TRIES + 1):
            before = self.user_messages()
            self.lost_text = "Third question" if number == 1 else f"Third question, try {number}"
            self.set("reply", 5)
            self.set("hold", self.hold_seconds)
            self.say(
                "Read this first, then do it quickly:\n"
                f"  1. On the phone, write: {self.lost_text}.\n"
                "  2. Press 'Send', wait one second, and then turn flight mode ON.\n"
                f"The laptop keeps its answer back for {self.hold_seconds} seconds, so there is "
                "time."
            )
            self.act("send in flight mode")
            quick = self.ask("Is flight mode ON, less than 20 seconds after 'Send'?")
            time.sleep(self.hold_seconds)
            arrived = self.user_messages() - before
            if arrived > 1:
                raise Failed("One tap on the phone stored more than one message.")
            if arrived:
                # The laptop refuses the next message while this reply is still running.
                self.wait(self.reply_ended, "the mock reply", 60)
            again = (
                "Turn flight mode OFF. Wait until mobile data and Tailscale are connected.\n"
                "If the page says 'Laptop offline', press 'Try again'."
            )
            if quick and arrived:
                break
            self.set("hold", 0)
            self.say(
                "This try does not count: "
                + (
                    "flight mode came too late. "
                    if arrived
                    else "the message had not left the phone yet. "
                )
                + again
                + "\nIf 'Check status' is there, press it. Then delete the text in the field."
            )
            self.act("get ready again")
        else:
            raise Failed("Flight mode was not on at the right moment, three times.")
        self.note("flight_mode", "passed, seen by the owner")
        self.say(again + " Do NOT send the message again.")
        self.act("look again")
        self.confirm("message_once", f"Does the chat show '{self.lost_text}' exactly ONCE?")
        if self.user_messages() != before + 1:
            raise Failed("The message is not there exactly once.")
        self.note("lost_connection", "passed, the laptop has the message exactly once")

    def streams(self) -> int:
        phone = self.view()["phone"]
        return int(phone["streams"]) if phone else 0

    def streaming(self) -> bool:
        # After a reload or a lost connection, the old one can still be open for some seconds.
        return self.streams() > 0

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

    def laptop_end(self) -> None:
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
        self.start_core(period_seconds=8.0)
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
