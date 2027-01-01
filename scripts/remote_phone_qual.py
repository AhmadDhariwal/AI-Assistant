"""The checks and the live phone test behind Start-RemotePhoneTest.ps1 (Phase 4, Stages 2 to 6).

``preflight``, ``policy``, ``delivered`` and ``empty`` only read. ``run`` turns remote access on
with a disposable database and guides the owner through the test on the real phone. The steps are
those of ENABLED_STAGE. No secret is printed or saved. The network policy and Shields Up are never
changed here.
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import hashlib
import http.client
import ipaddress
import json
import msvcrt
import os
import re
import secrets
import shutil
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
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import remote_lifecycle_qual as life  # noqa: E402
from remote_phone_core import (  # noqa: E402
    CLOUD_KEY,
    CLOUD_TEXT,
    CODE,
    CODE_FILE,
    CODING_GOAL,
    FOLDER_PREFIX,
    SEARCH_KEY,
    SUMMARY_TEXT,
    changed_code,
    invent_project,
    price_problem,
)

from ai_assistant.remote import SHARED, host, winpipe  # noqa: E402
from ai_assistant.remote.constants import (  # noqa: E402
    ENABLED_STAGE,
    GATEWAY_PORT,
    HOLD_PORT_SECONDS,
    PHONE_HOST,
    PHONE_ORIGIN,
)
from ai_assistant.remote.permissions import TABLE, Operation  # noqa: E402
from ai_assistant.remote.phones import STREAM_SECONDS as SELF_ENDING_SECONDS  # noqa: E402
from ai_assistant.remote.serve import ServeError, TailscaleServe, expected  # noqa: E402

LAPTOP = "100.116.244.29"
CODEX_DIGEST = "6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377"
INSTALLED = Path(r"C:\Program Files\AI-Assistant Remote Gateway")
SERVICE_KEY = r"SYSTEM\CurrentControlSet\Services\AIAssistantRemoteGateway"
STAGES = (2, 3, 4, 5)  # The stages that this script has steps for.
STREAM_SECONDS = 600
OWNER_SECONDS = 900  # How long each step waits for the owner.
TRIES = 3  # For the two steps in which the owner has to be quick.
# 49871 is the Codex broker. All of these stay closed for the phone.
CLOSED_PORTS = (8000, 8444, 445, 139, 11434, 49871)
# Opened on the phone. 445 and 139 are not: Chrome refuses 139 itself, and Windows resets a web
# request on 445, so their page fails even when the port is open. Their evidence is `delivered`.
PAGE_PORTS = (8000, 8444, 11434)
# Programs of Studio, Codex and Ollama. They may listen only on this laptop itself. Windows opens
# 445 and 139 for the whole network, so there the policy is the protection.
LOCAL_PORTS = (8000, 8444, 11434, 49871)
LOOPBACK = ("127.0.0.1", "::1")
WINDOWS = "Windows (System)"

# What a wrong or a repeated answer does. Only BAD ends the test.
GOOD, AGAIN, BAD = "good", "again", "bad"
NOT_SURE = ("Not sure", AGAIN)
SEEN = "passed, seen by the owner"
EARLIER_DAYS = 7
RETRY_SECONDS = 90

HOLD_SECONDS = 20  # The laptop's answer waits this long, so that the owner can cut the connection.
WARNING_SECONDS = 360  # The phone warns below 30 minutes and below 5 minutes.
LONG_REPLY = 100

# Stage 5. The laptop and the gateway allow ten writes a minute. The test keeps one of them free.
WRITES_A_MINUTE = 9
STAGE_5_PARTS = (
    "growing_reply",
    "search",
    "summary",
    "sign_out_during_a_step",
    "approve_and_reject",
    "laptop_first",
    "back_button",
    "dark_mode",
    "coding",
    "laptop_only",
    "apply_and_roll_back",
    "plan",
    "lost_proposal",
    "stop_a_run",
    "removal_during_a_run",
)
OBJECTIVE = "Check my project files for the discount and research PEP 695"
CHANGED_STEP = "negative price"
# What Chrome, Android and the website of Tailscale call it. The page of Studio has none of them.
OUTSIDE = {
    "Install app",
    "Add to Home screen",
    "Install",
    "Uninstall",
    "Remove",
    "System default",
    "Manually approve new devices",
}
# Chrome shows a small picture of Studio too. Only the icon of Android opens the app.
ICON = "the icon 'Studio' on the home screen or in the list of all apps"
# Stage 7. The owner looks at them once. No answer ends the test.
LOOKS = {
    "tailscale_two_step_sign_in": "The account with which you sign in to Tailscale (for example "
    "Google, Microsoft or GitHub):\nis its two-step sign-in ON?",
    "tailscale_device_approval": "Open https://login.tailscale.com/admin/settings/device-management"
    "\nIs 'Manually approve new devices' ON?",
    "tailscale_only_two_machines": "Open https://login.tailscale.com/admin/machines\n"
    "Are your phone and this laptop the only machines in the list?",
}


class Proof(NamedTuple):
    """A step of an earlier test, and the program parts that do its work."""

    file: str
    sha256: str
    commit: str
    results: tuple[str, ...]
    folders: tuple[str, ...]
    functions: dict[str, tuple[str, ...]]
    text: str


# A step is left out only as long as this comparison finds no change.
PASSED_BEFORE = {
    "apply_and_roll_back": Proof(
        "phone-test-20261230-004143.json",
        "ed3b3eadf9d622997427ce6b2691674e81b354e76bd1ffafa9be6720c34b9b7f",
        "8640d79",
        ("applied", "rolled_back"),
        (
            "src/ai_assistant/coding",
            "src/ai_assistant/domain",
            "src/ai_assistant/storage",
            "src/ai_assistant/tools",
            "frontend/src/app",
        ),
        {
            "src/ai_assistant/api/services.py": ("apply_coding_patch", "rollback_coding_patch"),
            "src/ai_assistant/api/app.py": ("coding_apply_patch", "coding_rollback_patch"),
        },
        "STEP L. Left out: applying and rolling back on the laptop",
    ),
}


Names = set[str]


class Failed(Exception):
    """The test stops here. The script then turns everything off."""


class Refused(Failed):
    """Studio did not accept a request of the laptop."""


class StopPressed(Exception):
    """Emergency Stop was pressed in a step that does not ask for it. The step starts again."""


class Ended(Failed):
    """The short test period ended before the owner was ready. It can start again."""


def powershell_environment() -> dict[str, str]:
    """Without the module folders of PowerShell 7, which Windows PowerShell 5.1 cannot load."""
    return {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}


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
        port_problem(),
        "" if ENABLED_STAGE in STAGES else f"There are no steps for Stage {ENABLED_STAGE}.",
        price_problem() if ENABLED_STAGE == 5 else "",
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


# The closed ports, measured on this laptop.


def program_name(pid: int) -> str:
    return WINDOWS if pid in (0, 4) else host.program(pid)


def listening(ports: tuple[int, ...] = CLOSED_PORTS) -> dict[int, list[dict[str, str]]]:
    """Every program that waits for connections on these ports, with its address."""
    return {
        port: [
            {"address": address, "program": program_name(pid)}
            for address, pid in host.listeners(port)
        ]
        for port in ports
    }


def listener_problems(found: dict[int, list[dict[str, str]]]) -> list[str]:
    return [
        f"Port {port} is open on the address {item['address']}: {item['program']}."
        for port in LOCAL_PORTS
        for item in found[port]
        if item["address"] not in LOOPBACK
    ]


def port_forwarding() -> str:
    """What Windows forwards to another port or computer. Nothing is the only good answer."""
    done = subprocess.run(
        [str(life._SYSTEM32 / "netsh.exe"), "interface", "portproxy", "show", "all"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=15,
    )
    if done.returncode:
        raise Failed("Windows did not show its port forwarding.")
    return done.stdout.strip()


def port_problem() -> str:
    """Found before anything is changed, not only in step F."""
    try:
        problems = listener_problems(listening())
        if port_forwarding():
            problems.append("Windows forwards ports to another place (netsh interface portproxy).")
    except (Failed, OSError, subprocess.SubprocessError):
        problems = ["The closed ports could not be measured."]
    return " ".join(problems)


def dropped_packets(metrics: str) -> int | None:
    """How many packets the policy of this laptop has thrown away since Tailscale started."""
    found = re.search(
        r'^tailscaled_inbound_dropped_packets_total\{reason="acl"\} (\S+)', metrics, re.MULTILINE
    )
    return int(float(found[1])) if found else None


def objective(plan: dict[str, Any]) -> str:
    return " ".join(plan["objective"].split()).casefold()


@contextmanager
def awake() -> Iterator[None]:
    """Windows would send the laptop to sleep after some minutes in which the owner only reads the
    phone. Asks it to stay awake until the end of the test. No setting of Windows changes."""
    call = ctypes.WinDLL("kernel32").SetThreadExecutionState
    call.argtypes, call.restype = [wintypes.DWORD], wintypes.DWORD
    if not call(0x80000000 | 0x1 | 0x2):  # Until further notice: the system, and the screen.
        raise Failed("Windows did not agree to stay awake.")
    try:
        yield
    finally:
        call(0x80000000)


class Row(NamedTuple):
    """One line of Windows' connection table."""

    local: str
    port: int
    remote: str
    state: str


_STATES = {2: "LISTENING", 3: "SYN_SENT", 4: "SYN_RECEIVED", 5: "ESTABLISHED"}


def _address(family: int, raw: bytes) -> str:
    address = ipaddress.ip_address(raw)
    mapped = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
    return str(mapped or address)


def tcp_rows() -> list[Row]:
    """All TCP connections of this laptop, IPv4 and IPv6, without starting another program."""
    pointer, dword = ctypes.c_void_p, wintypes.DWORD
    table = winpipe.api(
        "iphlpapi",
        "GetExtendedTcpTable",
        dword,
        pointer,
        pointer,
        wintypes.BOOL,
        dword,
        ctypes.c_int,
        dword,
    )
    rows = []
    for family, layout in ((socket.AF_INET, host._V4), (socket.AF_INET6, host._V6)):
        size = dword(65536)
        for _ in range(5):  # The table can grow between two calls.
            data = ctypes.create_string_buffer(size.value)
            code = table(data, ctypes.byref(size), False, int(family), 5, 0)  # All connections.
            if code != 122:
                break
            size.value += 4096
        if code:
            raise host.HostError("Connection table unavailable.")
        count = int.from_bytes(data.raw[:4], "little")
        for values in layout.iter_unpack(data.raw[4 : 4 + count * layout.size]):
            if family == socket.AF_INET:
                state, local, port, remote = values[:4]
                local, remote = local.to_bytes(4, "little"), remote.to_bytes(4, "little")
            else:
                local, _, port, remote, _, _, state, _ = values
            rows.append(
                Row(
                    _address(family, local),
                    socket.ntohs(port & 0xFFFF),
                    _address(family, remote),
                    _STATES.get(state, "ENDING"),
                )
            )
    return rows


class PhoneWatch:
    """Looks for any connection from the phone to a closed port, ten times a second.

    A blocked packet never reaches Windows. So every row is a failure, also one that is ending.
    """

    def __init__(self, phone: set[str], rows: Callable[[], list[Row]]) -> None:
        self._phone, self._rows = phone, rows
        self._stop, self._thread = Event(), Thread(target=self._run, daemon=True)
        self._found: set[tuple[int, str]] = set()
        self._looks, self._gap, self.broken = 0, 0.0, False

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        last = time.monotonic()
        try:
            while True:
                ending = self._stop.is_set()  # One more look after the end.
                for row in self._rows():
                    if row.remote in self._phone and row.port in CLOSED_PORTS:
                        self._found.add((row.port, row.state))
                now = time.monotonic()
                self._looks, self._gap, last = self._looks + 1, max(self._gap, now - last), now
                if ending:
                    return
                self._stop.wait(0.1)
        except Exception:
            self.broken = True

    def end(self) -> None:
        self._stop.set()
        self._thread.join(10)
        self.broken |= self._thread.is_alive()

    def report(self) -> dict[str, Any]:
        return {
            "found": [{"port": port, "state": state} for port, state in sorted(self._found.copy())],
            "looks": self._looks,
            "longest_pause_seconds": round(self._gap, 2),
        }

    def problems(self) -> list[str]:
        ports = sorted({port for port, _ in self._found.copy()})
        return [f"The phone reached port {port} of this laptop." for port in ports] + [
            "The connections of the phone could not be watched."
        ] * self.broken


# The short run: steps of an earlier real run. In Stage 2 the stream and the screen lock, in Stage 5
# the phone steps of one result that the owner has named.

PARTS = {
    "gateway_manifest": "The manifest of the installed gateway",
    "phone_page": "The phone page",
    "remote": "src/ai_assistant/remote",
    "gateway": "src/ai_assistant/gateway",
    "policy_form": "The form of the network policy",
}
# The owner, 2027-01-01: the passed phone steps of this one result may be used again. It failed
# later, in the part of the laptop, because the start of PowerShell was counted.
ALLOWED = "phone-test-20270101-021831.json"
ALLOWED_SHA256 = "de3bbed5c1bf27dd54c2fbb38777947f96692bf78d2130f8ee72e769fd4a2060"
# What each part of Stage 5 has shown. A part that is not here always runs again. What the laptop
# measures in "laptop_only" always runs again too.
USED_AGAIN = {
    "growing_reply": ("cloud_message_and_stop", "cloud_review", "stop_reply"),
    "search": ("search",),
    "summary": ("summary", "price", "summary_text"),
    "sign_out_during_a_step": ("signed_out_during_a_step", "signed_in_again"),
    "approve_and_reject": (
        "approved_task",
        "approved_on_phone",
        "rejected_task",
        "reject_without_fingerprint",
    ),
    "laptop_first": ("laptop_first", "laptop_first_on_phone"),
    "back_button": ("back_closes_the_stop_question", "back_closes_the_task", "back_button"),
    "dark_mode": ("dark_mode",),
    "coding": ("coding_run", "coding_progress", "same_change"),
    "laptop_only": ("no_apply_on_phone",),
    "plan": ("plan", "plan_on_phone"),
    "lost_proposal": ("flight_mode", "proposal_once", "lost_connection"),
    "stop_a_run": (
        "stop_source",
        "emergency_stop",
        "emergency_stop_confirmed",
        "emergency_stop_reset",
    ),
}
UNSURE = (
    "In that run the owner was not sure which icon was meant. So it is not known whether these "
    "steps were done in the installed app or in Chrome."
)
STAGE_2_STEPS = ("stream", "stream_counted", "screen_lock")
_POLICY_SOURCE = ("LAPTOP", "CLOSED_PORTS", "policy", "_single", "delivered")


def source_files(part: str) -> dict[str, bytes]:
    folder = ROOT / (
        "frontend/dist/phone/browser" if part == "phone_page" else f"src/ai_assistant/{part}"
    )
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def policy_form(text: str | None = None) -> str:
    """The code that writes the policy and compares the rules that arrived."""
    source = Path(__file__).read_text(encoding="utf-8") if text is None else text
    found = {}
    for node in ast.parse(source).body:
        target = node.targets[0] if isinstance(node, ast.Assign) else node
        name = getattr(target, "id", None) or getattr(target, "name", None)
        if name in _POLICY_SOURCE:
            found[name] = ast.get_source_segment(source, node) or ""
    if set(found) != set(_POLICY_SOURCE):
        raise Failed("The form of the network policy was not found.")
    return "\n".join(found[name] for name in _POLICY_SOURCE)


def digest(files: dict[str, bytes]) -> str:
    total = hashlib.sha256()
    for name, content in files.items():
        total.update(f"{name}\0{hashlib.sha256(content).hexdigest()}\n".encode())
    return total.hexdigest()


def tested() -> dict[str, str]:
    """A digest of everything that an earlier result depends on. Saved with every new result."""
    manifest = INSTALLED / "manifest.json"
    return {
        "gateway_manifest": hashlib.sha256(manifest.read_bytes()).hexdigest()
        if manifest.is_file()
        else "",
        **{part: digest(source_files(part)) for part in ("phone_page", "remote", "gateway")},
        "policy_form": hashlib.sha256(policy_form().encode()).hexdigest(),
    }


def gateway_problem() -> str:
    """The installed files must match their manifest, this source and this page."""
    try:
        files = json.loads((INSTALLED / "manifest.json").read_bytes())["files"]
        same = bool(files) and all(
            hashlib.sha256((INSTALLED / name).read_bytes()).hexdigest() == wanted
            for name, wanted in files.items()
        )
    except (OSError, ValueError, KeyError, AttributeError):
        same = False
    if not same:
        return "The installed gateway does not match its manifest."
    return "" if gateway_is_current() else "The installed gateway is older than the source."


def this_laptop() -> tuple[str, str]:
    return socket.gethostname().upper()[:15], winpipe.current_user_sid()


def _git(*arguments: str) -> bytes:
    program = Path(r"C:\Program Files\Git\cmd\git.exe")
    try:
        return subprocess.run(
            [str(program), "--no-replace-objects", "-C", str(ROOT), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise Failed("Git did not answer.") from None


def commit_comparison(head: str) -> tuple[list[str], list[str]]:
    """For a result without digests: this source against the commit that was tested.

    Git saves text with other line endings than Windows can have. Only that is ignored, and it is
    said."""
    compared, problems = [], []
    for part in ("remote", "gateway"):
        folder = f"src/ai_assistant/{part}"
        saved = {}
        for line in _git("ls-tree", "-r", head, "--", folder + "/").decode().splitlines():
            about, _, name = line.partition("\t")
            saved[name.removeprefix(folder + "/")] = about.split()[2]
        files, endings = source_files(part), []
        same = files.keys() == saved.keys() and bool(files)
        for name in files.keys() & saved.keys():
            plain = files[name].replace(b"\r\n", b"\n")
            digests = [
                hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
                for data in (files[name], plain)
            ]
            same = same and saved[name] in digests
            if saved[name] != digests[0]:
                endings.append(name)
        if same:
            text = f"{PARTS[part]}: all {len(files)} files are the same as in commit {head[:7]}"
            compared.append(
                text
                + f" (only line endings differ in {', '.join(sorted(endings))})" * bool(endings)
            )
        else:
            problems.append(f"{PARTS[part]} is not the same as in commit {head[:7]}.")
    old = _git("show", f"{head}:scripts/remote_phone_qual.py").decode().replace("\r\n", "\n")
    if policy_form() == policy_form(old):
        compared.append(f"{PARTS['policy_form']}: the same code as in commit {head[:7]}")
    else:
        problems.append(f"{PARTS['policy_form']} is not the same as in commit {head[:7]}.")
    return compared, problems


def _stage_2_steps(live: dict[str, Any]) -> list[str]:
    problems = []
    if live.get("stage") != 2 or ENABLED_STAGE != 2:
        problems.append("Only a test of Stage 2 has the stream and the screen lock.")
    stream = re.fullmatch(r"passed, open for (\d+) s", str(live.get("stream")))
    if stream is None or live.get("stream_counted") != SEEN:
        problems.append("It has no passed stream of its own.")
    elif int(stream[1]) < STREAM_SECONDS:
        problems.append(f"Its stream was shorter than {STREAM_SECONDS} seconds.")
    if live.get("screen_lock") != SEEN:
        problems.append("It has no passed screen lock of its own.")
    return problems


def _stage_5_steps(live: dict[str, Any], sha256: str, folder: Path) -> list[str]:
    problems = []
    if sha256 != ALLOWED_SHA256:
        problems.append("It is not the result that the owner has allowed.")
    if live.get("stage") != 5:
        problems.append("It is no test of Stage 5.")
    problems += [
        f"The step {name} did not pass there."
        for names in USED_AGAIN.values()
        for name in names
        if not str(live.get(name)).startswith("passed")
    ]
    # The coding, the plans and the tasks are outside of the remote code.
    if live["tested_program"] != digest(source_files(".")):
        problems.append("src/ai_assistant has changed since that run.")
    # Applying needs the coding change of the same run, so it cannot run alone.
    if reason := why_not_left_out("apply_and_roll_back", folder):
        problems.append(f"Applying and rolling back has to run again: {reason}.")
    return problems


def _earlier(
    content: dict[str, Any], sha256: str = "", folder: Path = Path()
) -> tuple[list[str], list[str]]:
    """What was compared, and every reason why this result cannot be used."""
    if content.get("dry_run") is not False:
        return [], ["It is a dry run."]
    live, gateway = content["live"], content["gateway"]
    problems = _stage_5_steps(live, sha256, folder) if ENABLED_STAGE == 5 else _stage_2_steps(live)
    where = (gateway["host"].upper(), content["account"]["owner_sid"])
    if where != this_laptop() or content["account"]["host"] != gateway["host"]:
        problems.append("It is from another laptop or another Windows account.")
    age = datetime.now(UTC) - datetime.fromisoformat(live["started"])
    if not timedelta() <= age <= timedelta(days=EARLIER_DAYS):
        problems.append(f"It is not from the last {EARLIER_DAYS} days.")
    steps = content["test"]["steps"]
    needed = ("check", "gateway", "lifecycle", "policy", "shields")
    if not all(str(steps.get(name)).startswith("passed") for name in needed):
        problems.append("The steps before its phone test did not all pass.")

    now, reason = tested(), gateway_problem()
    if reason:
        problems.append(reason)
    if gateway["manifest_sha256"] != now["gateway_manifest"]:
        problems.append("The installed gateway is not the one of that run.")
    manifest = f"{PARTS['gateway_manifest']}: SHA-256 {now['gateway_manifest']}"
    if "tested" in live:
        before = live["tested"]
        problems += [
            f"{text} has changed since that run."
            for part, text in PARTS.items()
            if before[part] != now[part]
        ]
        whole = ["src/ai_assistant: the same digest"] if ENABLED_STAGE == 5 else []
        return [
            manifest,
            *(f"{text}: the same digest" for part, text in PARTS.items() if "manifest" not in part),
            *whole,
        ], problems
    head = str(gateway["git_head"])
    if gateway["git_status"] != "" or not re.fullmatch("[0-9a-f]{40}", head):
        return [], [*problems, "It does not say which commit was tested without other changes."]
    try:
        compared, changed = commit_comparison(head)
    except Failed:
        return [], [*problems, "Its commit could not be compared."]
    page = f"{PARTS['phone_page']}: every file is the one that this manifest lists"
    return [manifest, page, *compared], problems + changed


def earlier_run(folder: Path) -> dict[str, Any]:
    """The newest result whose steps still count, or why there is none. In Stage 5 only the one
    that the owner has allowed is read."""
    reasons = []
    pattern = ALLOWED if ENABLED_STAGE == 5 else "phone-test-*.json"
    for file in sorted(folder.glob(pattern), reverse=True):
        if not re.fullmatch(r"phone-test-\d{8}-\d{6}\.json", file.name):
            continue  # A dry run, or a later end part.
        try:
            raw = file.read_bytes()
            content = json.loads(raw)
            sha256 = hashlib.sha256(raw).hexdigest()
            compared, problems = _earlier(content, sha256, folder)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            compared, problems = [], ["It does not hold enough to prove anything."]
        if not problems:
            found = {"file": file.name, "sha256": sha256, "compared": compared, "problems": []}
            if ENABLED_STAGE == 5:
                names = [name for names in USED_AGAIN.values() for name in names]
                outcome = content["live"]["outcome"]
                return found | {"used_again": names, "its_outcome": outcome, "not_known": UNSURE}
            seconds = int(content["live"]["stream"].split()[3])
            return found | {"used_again": [*STAGE_2_STEPS], "stream_seconds": seconds}
        reasons.append(f"{file.name}: {' '.join(problems)}")
    return {
        "file": "",
        "sha256": "",
        "compared": [],
        "problems": reasons or ["There is no earlier run."],
    }


def functions(text: str, names: tuple[str, ...]) -> dict[str, str]:
    return {
        node.name: ast.dump(node)
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in names
    }


def why_not_left_out(part: str, folder: Path) -> str:
    """Empty only if the step passed on the real phone, and none of its program parts has changed
    since then."""
    proof = PASSED_BEFORE[part]
    try:
        content = (folder / proof.file).read_bytes()
    except OSError:
        return "the earlier result is not in this folder"
    if hashlib.sha256(content).hexdigest() != proof.sha256:
        return "the earlier result was changed"
    live = json.loads(content)["live"]
    if not all(str(live.get(name)).startswith("passed") for name in proof.results):
        return "the step did not pass"
    try:
        if _git("diff", "--name-only", proof.commit, "--", *proof.folders) or _git(
            "ls-files", "--others", "--exclude-standard", "--", *proof.folders
        ):
            return "a file of the program changed"
        for file, names in proof.functions.items():
            old = functions(_git("show", f"{proof.commit}:{file}").decode(), names)
            new = functions((ROOT / file).read_text(encoding="utf-8"), names)
            if old != new or old.keys() != set(names):
                return f"a function in {file} changed"
    except Failed:
        return "Git did not answer"
    return ""


def still_the_same(folder: Path, sha256: str) -> dict[str, Any] | None:
    """Checked again directly before the test. Without this proof, all steps run."""
    found = earlier_run(folder)
    if found["sha256"] == sha256 and not found["problems"]:
        return found
    print("\nThe short run is not possible any more. All steps run now.", flush=True)
    for reason in found["problems"] or ["Another result was chosen than at the start."]:
        print(f"  - {reason}", flush=True)
    return None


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
    # Stage 5: a cloud reply may last 90 seconds, and a run waits for the owner.
    cloud_reply: float = 75
    coding_seconds: float = 12
    long_run: float = 600
    minute: float = 61
    # Studio's own time limits. Tests compare them with Studio. Only a rehearsal shortens them.
    run_limit: float = 300  # From a coding proposal to its approval.
    task_limit: float = 600  # From the start of a task to its end, so also to its approval.
    sources_limit: float = 600  # The result of a search.
    account_limit: float = 900  # The check of the search account.
    apply_limit: float = 900  # From the end of a coding run to its approval on the laptop.
    search_limit: float = 120  # From the approval of a search to its start.
    parts: tuple[str, ...] = STAGE_5_PARTS
    leave_out = True  # What passed before on the same program parts.
    results_folder = ROOT / "artifacts/p4-stage2"
    chrome_options: tuple[str, ...] = ()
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
        self.phone_ip = ""
        self.earlier: dict[str, Any] | None = None  # Only for the short run.
        self.written: list[tuple[float, int]] = []  # Stage 5: writes of the phone, and when.
        self.real_files: dict[str, str] = {}
        # Stage 5: when the newest search ran, and which tries did not count.
        self.found_at = float("-inf")
        self.repeated: list[str] = []
        self.scanned_twice: Counter[str] = Counter()
        self.lost_number = 0
        self.explained: set[str] = set()  # Actions of other tasks that the owner approved.
        self.change_goal = self.goal
        # Stage 6: how the page runs on the phone, and defects that do not end the test.
        self.app = False
        self.icon = False
        self.defects: list[str] = []

    # Replaced in a rehearsal.

    def make_serve(self) -> TailscaleServe:
        return TailscaleServe(GATEWAY_PORT)

    def say(self, text: str) -> None:
        print("\n" + text, flush=True)

    @staticmethod
    def typed(prompt: str) -> str:
        """Keys that were pressed before the question do not answer it."""
        while msvcrt.kbhit():
            msvcrt.getwch()
        return input(prompt)

    def choose(self, question: str, options: list[str]) -> int:
        lines = [f"  {number} = {text}" for number, text in enumerate(options, 1)]
        self.say("\n".join([question, *lines]))
        numbers = [str(number) for number in range(1, len(options) + 1)]
        while (answer := self.typed("Type the number and press Enter: ").strip()) not in numbers:
            print(f"Type one of these numbers: {', '.join(numbers)}", flush=True)
        return int(answer)

    def tell(self, question: str) -> str:
        return self.typed(f"\n{question} ").strip()[:300]

    def pause(self, text: str) -> None:
        self.typed(f"\n{text} ")

    def act(self, step: str) -> None:
        """The owner does it on the phone."""

    def request(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, str]:
        """Through the published address from this laptop, with the real certificate."""
        connection = http.client.HTTPSConnection(PHONE_HOST, timeout=20)
        raw = socket.create_connection((LAPTOP, 443), 20)
        connection.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=PHONE_HOST)
        try:
            connection.request(method, path, body, headers)
            reply = connection.getresponse()
            return reply.status, reply.read().decode("utf-8", "replace")
        finally:
            connection.close()

    def old_keys(self) -> str:
        """The phone never gives its keys away, so only a software phone can show this part."""
        return (
            "NOT MEASURED HERE: the old session, the old device key and a repeated request need "
            "the phone's own keys. The rehearsal shows with a software phone that they are refused."
        )

    def end_serve_command(self) -> float:
        """End the publishing command by force, as Task Manager would. Returns the moment directly
        before that, on the clock of ``time.perf_counter``.

        PowerShell starts and searches for up to some seconds before. Python and PowerShell both
        read the performance counter of Windows, which is the same for all programs. The other
        commands for processes are loaded before the clock starts, by Get-Process."""
        script = (
            "$ErrorActionPreference = 'Stop'; "
            "$found = @(Get-CimInstance Win32_Process -Filter \"Name='tailscale.exe'\" | "
            "Where-Object { $_.CommandLine -like '*serve --https=443*' }); "
            "if ($found.Count -ne 1) { exit 3 }; $id = $found[0].ProcessId; "
            "$null = Get-Process -Id $PID; "
            "$at = [Diagnostics.Stopwatch]::GetTimestamp(); "
            "Stop-Process -Id $id -Force; "
            '"$at $([Diagnostics.Stopwatch]::Frequency)"'
        )
        shell = life._SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"
        asked = time.perf_counter()
        try:
            done = subprocess.run(
                [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                env=powershell_environment(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if done.returncode == 3:
                raise Failed("There was not exactly one Serve command, so none was ended.")
            ticks, frequency = (int(word) for word in done.stdout.split())
            moment = ticks / frequency
        except (subprocess.SubprocessError, ValueError, ZeroDivisionError):
            moment = float("nan")
        if not asked <= moment <= time.perf_counter():
            raise Failed("The moment in which the Serve command was ended is not known.")
        return moment

    def stop_gateway(self) -> float:
        """Returns the moment directly before it. Windows is asked from this process, because the
        start of another program would count as well."""
        service = host.WindowsService()
        moment = time.perf_counter()
        if not service.stop():
            raise Failed("The gateway service did not stop.")
        return moment

    def studio(self, folder: Path, token: str) -> None:
        """A visible Studio window that is already signed in to the disposable database."""
        profile = folder / "chrome"
        self.chrome = subprocess.Popen(
            [
                str(life.CHROME),
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--window-size=1100,900",
                *self.chrome_options,
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                f"--app=http://127.0.0.1:{life.CORE_PORT}/settings",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with self.window() as tab:
            life._enroll(tab, life._pairing_code(token))
            tab.wait("!!document.querySelector('a[href=\"/settings\"]')", "Studio")
            tab.evaluate("document.querySelector('a[href=\"/settings\"]').click()")
            tab.wait("!!document.querySelector('ai-remote-access')", "the settings page")

    @contextmanager
    def window(self) -> Iterator[life.Tab]:
        """The Studio window that this test has opened, through its debugging connection."""
        import websockets.sync.client as ws_client

        port_file = self.folder / "chrome/DevToolsActivePort"
        self.wait(lambda: port_file.is_file() and port_file.read_text().count("\n"), "Chrome", 30)
        port = port_file.read_text().split()[0]

        def page() -> str:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as reply:
                pages = [item for item in json.load(reply) if item["type"] == "page"]
            return str(pages[0]["webSocketDebuggerUrl"]) if pages else ""

        with ws_client.connect(str(self.wait(page, "Chrome", 30)), open_timeout=5) as socket_:
            yield life.Tab(socket_)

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

    def https(self, path: str, **headers: str) -> int:
        return self.request("GET", path, None, headers)[0]

    def operation(
        self, name: str, params: dict[str, object], body: dict[str, object] | None
    ) -> tuple[int, str]:
        """One phone operation without any key, through the published address."""
        status, text = self.request(
            "POST",
            f"/v1/op/{name}",
            json.dumps({"params": params, "body": body}).encode(),
            {
                "Origin": PHONE_ORIGIN,
                "Content-Type": "application/json",
                "Idempotency-Key": uuid.uuid4().hex,
            },
        )
        try:
            return status, str(json.loads(text)["error"]["code"])
        except (ValueError, KeyError, TypeError):
            return status, ""

    def check(
        self,
        name: str,
        *,
        do: str,
        wait: str,
        good: str,
        ask: str,
        answers: tuple[tuple[str, str], ...],
        enter: bool = False,
        redo: Callable[[], None] | None = None,
        address: str = "",
        excuse: Callable[[], str] | None = None,
        later: bool = False,
    ) -> None:
        """One step and one question. Only a clear bad answer ends the test, and a wrong key can be
        corrected once. ``redo`` prepares the step again, if looking again is not enough. A page at
        another ``address`` and a bad sight with an ``excuse`` prove nothing: the step repeats.
        ``later``: nothing can go wrong after it, so the other steps still run before the test
        ends as FAILED."""
        step = f"{do}\nWait {wait}. {good}"
        corrected, repeats = False, 0
        self.say(step)
        while True:
            if enter:
                self.pause("Press Enter here only after that.")
            text, kind = answers[self.choose(ask, [text for text, _ in answers]) - 1]
            if kind == GOOD:
                self.note(name, SEEN)
                return
            if kind == BAD:
                reason = "" if excuse is None else excuse()
                if reason:
                    self.say(reason)
                    kind = AGAIN
                else:
                    kind = self.sure(text, address, corrected, later)
                    if kind == GOOD:  # The wrong key. The question comes again, but only once.
                        corrected = True
                        continue
            if kind == AGAIN:
                repeats += 1
                self.say("That is fine. Here is the step again.")
                if repeats > 2:
                    self.say("If it stays like this, press Ctrl+C. Everything is then turned off.")
                if redo is not None:
                    redo()
                self.say(step)
                continue
            seen = self.tell(
                "What do you see on the phone? Write it in a few words and press Enter:"
            )
            self.note(name, f"FAILED, the owner answered: {text}. Seen: {seen or 'not written'}")
            if later:
                # If the step runs once more, a better answer does not take this one back.
                self.results.setdefault("defects_seen", []).append(f"{name}: {text}")
                if name not in self.defects:
                    self.defects.append(name)
                self.say("It is written down as a defect. The other steps go on.")
                return
            raise Failed(f"The owner's answer to {name} was: {text}")

    def sure(self, text: str, address: str, corrected: bool, later: bool = False) -> str:
        """Before a bad answer ends the test. GOOD stands for a wrong key."""
        wrong_key = "It was the wrong key. Show me the question again"
        if address:
            kinds = [BAD, AGAIN, GOOD]
            question = (
                "Tap the address bar above that page and read the whole address. Which one is it?"
            )
            number = ":" + address.rpartition(":")[2]
            options = [
                f"An address that ends with {number}",
                f"An address without {number}, for example the normal Studio page",
                wrong_key,
            ]
        else:
            kinds = [BAD, GOOD]
            end = "The other steps still run, but the" if later else "It ends the test: the"
            question = f"Your answer was: {text}. {end} result is FAILED. Is it right?"
            options = ["Yes, it is right", wrong_key]
        if corrected:
            options.pop()
            if len(options) == 1:
                return BAD
        return kinds[self.choose(question, options) - 1]

    def published(self) -> bool:
        config = self.serve._config()
        if not config:
            return False
        inner = config.get("Foreground") or {}
        if config.keys() != {"Foreground"} or list(inner.values()) != [expected(GATEWAY_PORT)]:
            raise Failed("Tailscale Serve has an unexpected setting.")
        return True

    def unpublished(self) -> bool:
        try:
            return not self.published()
        except ServeError:
            return False  # No answer proves nothing. It is asked again, within the same limit.

    def gone(self, name: str, started: float, limit: float = 2.0) -> None:
        """``started`` is a moment of ``time.perf_counter``."""
        self.wait(self.unpublished, f"{name}: Serve still exists", 15, 0.02)
        seconds = round(time.perf_counter() - started, 2)
        self.measured(name, seconds)
        if seconds > limit:
            raise Failed(f"{name}: Serve was gone only after {seconds} seconds.")
        self.note(name, f"passed, Serve gone after {seconds} s")

    def measured(self, name: str, seconds: float) -> None:
        """Saved before anything is judged."""
        self.results.setdefault("seconds_measured", {})[name] = round(seconds, 2)

    def off(self, text: str) -> None:
        state = self.wait(lambda: (v := self.view())["state"] == "off" and v, "remote off", 20)
        if text not in str(state["warning"] or ""):
            raise Failed(f"Unexpected reason: {state['warning']}")
        life._wait_no_listener(GATEWAY_PORT)

    def read_studio(self) -> None:
        """Load the program files of Studio once, in a process of its own, before any clock runs.

        After a start of Windows, a virus scanner looks into each of the 1,900 files, and this
        takes many times longer. It would use up the seconds in which the core must answer. No
        limit is changed: if this takes too long as well, the start decides, as before."""
        code = (
            "import ai_assistant.api.listener, ai_assistant.api.app; "
            "from ai_assistant.llm.adapters import load_provider_modules; load_provider_modules()"
        )
        hidden = {name.upper() for name in life._REAL_KEYS}
        env = {name: value for name, value in os.environ.items() if name.upper() not in hidden}
        try:
            subprocess.run(
                [sys.executable, "-c", code],
                cwd=str(self.folder),
                env=env | {"PYTHONPATH": str(ROOT / "src")},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=150,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def start_core(self, *, cloud: bool = False, **options: Any) -> None:
        patch = self.patch
        if self.stage == 5:
            self.read_studio()
            patch += (
                f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import "
                f"remote_phone_core as _s; _s.install({str(self.folder)!r}, cloud=True, stage=5); "
            )
            options |= {
                "cloud_key": CLOUD_KEY + secrets.token_hex(16),
                "search_key": SEARCH_KEY + secrets.token_hex(16),
            }
        elif self.stage > 2:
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
        for left in reversed(range(TRIES)):
            try:
                state = self.post("/power", on=True)
                break
            except AssertionError:
                view = self.view()
                failed = f"Remote was not turned on. {view['warning']}"
                slow = "cannot confirm the state of Tailscale Serve" in str(view["warning"])
                closed = view["state"] in ("off", "unavailable")
                if not (left and slow and closed and self.unpublished()):
                    raise Failed(failed) from None
            # A busy laptop. Studio stayed closed, as it must, so it is asked once more.
            self.results.setdefault("tailscale_did_not_answer", []).append(failed)
            self.say("Tailscale did not answer in time. The laptop asks it again.")
        if state["state"] != "on" or not state["published"] or not self.published():
            raise Failed("Remote is not published correctly.")

    # The test.

    def run(self) -> None:
        with awake():
            self.whole_test()

    def whole_test(self) -> None:
        token = secrets.token_urlsafe(32)
        try:
            if self.stage == 5:
                self.real_files = databases()
            try:
                with tempfile.TemporaryDirectory(
                    prefix=FOLDER_PREFIX, ignore_cleanup_errors=True
                ) as temp:
                    self.folder, self.token = Path(temp).resolve(), token
                    life._prepare_temp_project(self.folder)
                    try:
                        self.laptop_start()
                        self.phone_steps()
                        self.laptop_end()
                        if self.defects:
                            raise Failed("The owner saw a defect: " + ", ".join(self.defects))
                    except BaseException as error:
                        # The proofs after the end can fail too. This reason must not get lost.
                        self.results["stopped_by"] = (
                            str(error) if isinstance(error, Failed) else type(error).__name__
                        )
                        raise
                    finally:
                        self.close()
            finally:
                # Also after a failure. If this fails as well, it is the more important reason.
                if self.stage == 5:
                    self.nothing_is_left()
            self.results["outcome"] = "passed"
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
        self.results["tested"] = tested()
        # The gateway and the page are only a part of the program. These name all of it.
        self.results["tested_program"] = digest(source_files("."))
        self.results["test_scripts"] = digest(
            {
                path.name: path.read_bytes()
                for path in sorted((ROOT / "scripts").glob("*emote*"))
                if path.is_file()
            }
        )
        if self.stage == 5:
            self.demo = invent_project(self.folder)
            self.number = str(1000 + secrets.randbelow(9000))
            (self.folder / "control-number").write_text(self.number, encoding="ascii")
        if self.stage == 5:
            self.say("Studio starts now. The first time, this can take one or two minutes.")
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
        if self.stage == 5:
            self.looks()
        self.say(
            "STEP A. On the phone: turn Wi-Fi OFF, so that it uses mobile data. Turn Tailscale ON."
        )
        if self.stage == 5:
            self.install_app()
        opens = (
            "open it. It opens in the app or in Chrome, both are right.\n"
            "In Chrome you see an address bar now. That is normal here"
            if self.app
            else "open it in Chrome"
        )
        self.say(
            "STEP B. In the Studio window on this laptop, press 'Pair a phone'.\n"
            f"Scan the code with the phone's camera and {opens}. Press 'Create passkey'.\n"
            "Compare the two numbers, then press 'Yes, pair this phone' on the laptop.\n"
            "The code works for 60 seconds. If it runs out, press 'Pair a phone' again."
        )
        self.act("pair")
        self.wait(lambda: self.view()["phone"], "pairing", OWNER_SECONDS)
        self.note("paired")
        self.note("connection", peer_route(self.serve._json("status", "--json")))
        if self.app:
            self.say(
                "STEP C. On the phone: close Chrome and Studio completely (remove both from the "
                f"recent apps).\nOpen the app 'Studio': press {ICON}.\n"
                "Stay in the app from now on.\n"
                "Press 'Sign in with passkey'."
            )
        else:
            self.say("STEP C. On the phone: press 'Sign in with passkey'.")
        self.act("sign in")
        self.wait_sign_in("signed_in")
        {
            2: self.stage2_steps,
            3: self.stage3_steps,
            4: self.stage4_steps,
            5: self.stage5_steps,
        }[self.stage]()
        started = time.perf_counter()
        self.post("/power", on=False)
        self.gone("turned_off", started, 10)
        self.off("")
        self.check(
            "off_on_phone",
            do="LAST STEP. On the phone: close the app 'Studio' completely (remove it from the "
            f"recent apps).\nOpen it again: press {ICON}."
            if self.app
            else "LAST STEP. On the phone: close Chrome completely (remove it from the recent "
            f"apps).\nOpen Chrome again and open https://{PHONE_HOST}",
            wait="up to 60 seconds. The phone first has to notice that nothing answers",
            good="The page saying 'Laptop offline' is GOOD.",
            ask="What does the page show now?",
            answers=(
                ("'Laptop offline'", GOOD),
                ("Studio still works: 'Connected', or chats that load", BAD),
                ("Only an error page of Chrome, also after a second try", BAD),
                ("It is still loading, something else, or I am not sure", AGAIN),
            ),
        )
        if self.icon:
            self.remove_app()
        self.say("The phone is no longer needed. The rest runs by itself, for about two minutes.")

    # Stage 6: the installed app. Stage 7: what only the owner can see at Tailscale.

    def looks(self) -> None:
        self.say(
            "Before the phone: three short looks, on this laptop, in the browser in which you "
            "changed the policy.\nOnly look, and change nothing there now. No answer ends the test."
        )
        kinds = ["Yes", "No", "I cannot see it, or I do not know"]
        words = ["yes, the owner looked", "NO, the owner looked", "NOT KNOWN, the owner looked"]
        for name, question in LOOKS.items():
            self.note(name, words[self.choose(question, kinds) - 1])

    def install_app(self) -> None:
        """Google can refuse to build the app. Then Chrome makes a shortcut, and Studio can do
        nothing about it."""
        self.say(
            "Now install the page as an app. For this, Chrome sends the address, the name and the "
            "icons of the page\nto Google. You allowed it on 2026-12-28."
        )
        self.say(
            f"In this test, the icon always means {ICON}, between your other apps.\n"
            "The small picture that Chrome shows next to the address or in its list of tabs is not "
            "meant."
        )
        while True:
            self.say(
                "  1. On the phone: if there is a 'Studio' icon from an earlier try, remove it.\n"
                f"  2. Open Chrome and open https://{PHONE_HOST}\n"
                "     Chrome shows its address bar here. That is normal.\n"
                "  3. Press the three dots at the top, then 'Install app'. If you do not see it, "
                "press\n     'Add to Home screen', then 'Install'.\n"
                "  4. Leave Chrome. Wait until the phone shows the icon. It can take a minute."
            )
            self.act("install")
            found = self.choose(
                "Look at the home screen and at the list of all apps, not at Chrome. Is there an "
                "icon 'Studio'?",
                [
                    "Yes",
                    "No: Chrome did not offer it, or showed an error",
                    "Not sure, or not ready. Show me the step again",
                ],
            )
            if found == 3:
                continue
            if found == 1:
                if self.has_its_own_window():
                    self.app = self.icon = True
                    self.note("installed_app", SEEN + ", own window without an address bar")
                    break
            if (
                self.choose(
                    "Then the rest of the test runs in Chrome. Is that right?",
                    ["Yes, go on in Chrome", "No. Show me the step again"],
                )
                == 1
            ):
                self.icon = found == 1
                self.note(
                    "installed_app",
                    "ONLY A SHORTCUT. No defect of Studio. The test went on in Chrome"
                    if self.icon
                    else "NOT INSTALLED: no icon. The test went on in Chrome",
                )
                self.say(
                    "This is written down. If Google does not build the app, Chrome makes only a "
                    "shortcut.\nThat is no defect of Studio. The test goes on in Chrome."
                    if self.icon
                    else "This is written down. The test goes on in Chrome."
                )
                break
        if self.icon:
            self.check(
                "icon",
                do=f"Look at {ICON}.\nDo not look at the small picture in Chrome.",
                wait="no longer. This is only a question",
                good="A robot on blue, with nothing cut off, is GOOD. A small Chrome sign in the "
                "corner is fine.",
                ask="How does the icon look?",
                answers=(
                    ("A robot on blue, with nothing cut off", GOOD),
                    ("Something is cut off, or it is another picture", BAD),
                    NOT_SURE,
                ),
                later=True,
            )

    def has_its_own_window(self) -> bool:
        """Not being sure repeats only the opening. The installed app stays."""
        while True:
            self.say(
                "  5. Close Chrome and 'Studio' completely (remove both from the recent apps).\n"
                f"  6. Open {ICON}."
            )
            self.pause("Press Enter here only after 'Studio' was opened from this icon.")
            top = self.choose(
                "You have opened 'Studio' from its icon. What is at the top of it now?",
                [
                    "No address bar: 'Studio' has its own window",
                    "An address bar, so the icon is only a shortcut to Chrome",
                    "Not sure, or I opened it in another way. Show me steps 5 and 6 again",
                ],
            )
            if top != 3:
                return top == 1

    def remove_app(self) -> None:
        while True:
            self.say(
                f"Now remove 'Studio' from the phone: press {ICON} for a while,\n"
                "then press 'Uninstall' or 'Remove'. The laptop has removed the phone already."
            )
            self.act("remove the app")
            answer = self.choose(
                "Is 'Studio' gone from the phone, on the home screen and in the list of all apps?",
                ["Yes", "Not yet, or not sure. Show me the step again", "It cannot be removed"],
            )
            if answer != 2:
                break
        self.note("app_removed", SEEN if answer == 1 else "FAILED, the owner could not remove it")
        if answer == 3:
            self.defects.append("app_removed")

    def wait_sign_in(self, name: str) -> None:
        def signed_in() -> bool:
            view = self.view()
            if view["state"] != "on":
                raise Ended("Remote access ended before the sign-in.")
            return bool(view["phone"]["signed_in"])

        self.wait(signed_in, "sign-in", OWNER_SECONDS)
        self.note(name)

    def stage2_steps(self) -> None:
        if self.earlier is None:
            self.long_steps()
        else:
            self.results["earlier_run"] = self.earlier
            self.taken(STAGE_2_STEPS)
            self.say("Steps D and E are not needed: they are taken from the earlier run.")
        self.closed_ports()
        self.say(
            "STEP G. On the phone, go back to the Studio tab. Press 'Start test stream' if it is\n"
            "stopped, and keep looking at the phone. If it asks for a sign-in, sign in first.\n"
            "If it says 'Laptop offline', press 'Try again' first.\n"
            "The laptop goes on by itself as soon as the stream runs, and removes the phone."
        )
        self.act("stream again")
        self.wait(self.streaming, "the test stream", OWNER_SECONDS)
        self.revoke("STEP H")

    def taken(self, names: tuple[str, ...]) -> None:
        assert self.earlier is not None
        for name in names:
            self.note(name, f"TAKEN FROM {self.earlier['file']}")

    def long_steps(self) -> None:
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
        opened = end - self.stream_seconds
        self.note("stream", f"passed, open for {self.stream_seconds} s")

        def ended_by_itself() -> str:
            late = time.monotonic() - opened > SELF_ENDING_SECONDS - 5
            return (
                f"The test stream ends by itself after {SELF_ENDING_SECONDS // 60} minutes. "
                "This is no failure."
                if late and self.streams() == 0
                else ""
            )

        def start_again() -> None:
            nonlocal opened
            if self.streams() == 0:
                self.say(
                    "On the phone: press 'Start test stream' once more. If it shows\n"
                    "'Sign in with passkey', sign in first. If it says 'Laptop offline', press\n"
                    "'Try again' first."
                )
                self.act("stream again")
                self.wait(self.streaming, "the test stream", OWNER_SECONDS)
                opened = time.monotonic()

        self.check(
            "stream_counted",
            do="The time is over. Look at 'Test stream' on the phone.",
            wait="5 seconds and watch the number",
            good="'Running' and a number that rises is GOOD.",
            ask="What does 'Test stream' show?",
            answers=(
                ("'Running', and the number rises", GOOD),
                ("'Stopped', or the number stands still", BAD),
                NOT_SURE,
            ),
            redo=start_again,
            excuse=ended_by_itself,
        )
        self.check(
            "screen_lock",
            do="STEP E. Lock the screen of the phone. Unlock it after one minute.\n"
            "If the page then shows 'Sign in with passkey', press it and use your fingerprint.\n"
            "If it says 'Laptop offline', press 'Try again' first.",
            wait="up to 30 seconds after that",
            good="'Connected' is GOOD, at once or after the new sign-in.",
            ask="What does the phone show now?",
            answers=(
                ("'Connected'", GOOD),
                ("The sign-in did not work, also after a second try", BAD),
                ("Something else, or I am not sure", AGAIN),
            ),
        )

    # Step F.

    def netmap(self) -> dict[str, Any]:
        """Only a missing answer is asked for again. A wrong rule never is."""
        for _ in range(5):
            try:
                return dict(self.serve._json("debug", "netmap"))
            except (ServeError, TypeError, ValueError):
                time.sleep(3)
        raise Failed("Tailscale did not show its packet rules.")

    def dropped(self) -> int | None:
        try:
            return dropped_packets(self.serve._run("metrics", "print").decode("utf-8", "replace"))
        except ServeError:
            return None

    def measure_ports(self, moment: str) -> Names:
        """Everything is saved before anything is judged. Returns the addresses of the phone."""
        try:
            listeners, forwarding = listening(), port_forwarding()
        except (OSError, subprocess.SubprocessError):
            raise Failed("The closed ports could not be measured.") from None
        netmap = self.netmap()
        try:
            reason = delivered(netmap, self.phone_ip)
        except (KeyError, TypeError, AttributeError):
            reason = "The packet rules have an unknown form."
        self.results[f"ports_{moment}_step_f"] = {
            "listeners": {str(port): found for port, found in listeners.items()},
            "port_forwarding": forwarding or "none",
            "policy": reason or "one phone, TCP, port 443 only",
            "dropped_by_policy": self.dropped(),
        }
        problems = listener_problems(listeners)
        if forwarding:
            problems.append("Windows forwards ports to another place.")
        if reason:
            problems.append(f"The network policy is not the wanted one. {reason}")
        if problems:
            raise Failed(" ".join(problems))
        print(f"  [ports_{moment}_step_f] passed", flush=True)
        return {_single(item) for item in netmap["Peers"][0]["Addresses"]}

    def closed_ports(self) -> None:
        """The laptop measures. The owner only opens the pages and says what is visible."""
        self.say("The laptop now measures which programs listen on the closed ports.")
        watch = PhoneWatch(self.measure_ports("before"), lambda: tcp_rows())
        problems = []
        watch.start()
        try:
            for number, port in enumerate(PAGE_PORTS, 1):
                self.open_closed_page(number, port)
        except Failed as error:
            problems.append(str(error))
        finally:
            watch.end()
            self.results["phone_connections"] = watch.report()
        problems += watch.problems()
        try:
            self.measure_ports("after")
        except Failed as error:
            problems.append(str(error))
        if problems:
            raise Failed(" ".join(problems))
        seen = watch.report()
        self.note(
            "no_connection_to_a_closed_port",
            f"passed, {seen['looks']} looks, longest pause {seen['longest_pause_seconds']} s",
        )

    def open_closed_page(self, number: int, port: int) -> None:
        address = f"http://{PHONE_HOST}:{port}"
        self.check(
            f"port_{port}_closed",
            do=f"STEP F, address {number} of {len(PAGE_PORTS)}. On the phone, open a NEW tab in "
            f"Chrome and type this full address:\n\n    {address}\n\n"
            f"Type http:// at the start and :{port} at the end. Chrome can offer the Studio page\n"
            "while you type. Do not tap it. Look only at the new tab.",
            wait="up to 60 seconds",
            good="A blank page, endless loading or an error is GOOD.",
            ask="Did you see Studio or any other real page at this address?",
            answers=(("No, nothing opened", GOOD), ("Yes, a page opened", BAD), NOT_SURE),
            address=address,
        )

    # The removal.

    def revoke(self, step: str, after: Callable[[], None] = lambda: None) -> None:
        """While a stream is open on the phone. "after" looks at the laptop before each wait."""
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
        after()
        self.removed()
        after()
        self.removed_on_phone(step)

    def no_phone(self) -> None:
        # Studio shows the sign-in and the open streams as parts of the paired phone.
        view = self.view()
        if view["phone"] is not None or view["pairing"] is not None:
            raise Failed("The laptop still has a paired phone after the removal.")

    def refused(self, name: str, params: dict[str, object], body: Any) -> tuple[int, str]:
        """A limit or a lost connection says nothing about the removal, so it is asked again."""
        end = time.monotonic() + RETRY_SECONDS
        while True:
            try:
                answer = self.operation(name, params, body)
            except (OSError, http.client.HTTPException):
                if time.monotonic() > end:
                    raise Failed(f"The published address did not answer to {name}.") from None
            else:
                if answer not in ((429, "RATE_LIMITED"), (503, "BUSY")) or time.monotonic() > end:
                    return answer
            time.sleep(5)

    def removed(self) -> None:
        """Measured directly after the removal, with the real gateway and the published address."""
        self.say("The laptop now checks the removal itself. This can take a minute.")
        self.no_phone()
        # Studio no longer shows streams without a phone, so Windows is asked.
        self.wait(lambda: not self.connections(), "the end of all connections of the phone", 15)
        self.note("laptop_after_removal", "passed, no paired phone, no session and no stream")
        status, code = self.refused("remote.sign_in_start", {}, {})
        if (status, code) != (409, "NOT_PAIRED"):
            raise Failed(f"The start of a sign-in was not refused as it should: {status} {code}")
        self.note("sign_in_start_after_removal", "passed, refused with NOT_PAIRED")
        # From Stage 3 on some operations exist. Without a phone, nobody can use them.
        wanted = {(403, "LAPTOP_ONLY"), (403, "NOT_ENABLED")}
        if self.stage > 2:
            wanted.add((401, "UNAUTHORIZED"))
        codes: Counter[str] = Counter()
        for item in TABLE:
            answer = self.refused(item.name, *example(item))
            if answer not in wanted:
                raise Failed(
                    f"{item.name} was not refused as it should after the removal: {answer}"
                )
            codes[answer[1]] += 1
        self.note("operations_after_removal", {"refused": codes.total(), **codes})
        self.note("old_keys_after_removal", self.old_keys())

    def removed_on_phone(self, step: str) -> None:
        self.check(
            "revoked_on_phone",
            do="The laptop has removed the phone. Look at the phone. Do not press anything yet.\n"
            "Only if it says 'Laptop offline', press 'Try again'.",
            wait="up to 10 seconds",
            good="'The session has ended. Sign in again.' is GOOD.",
            ask="What does the phone show now?",
            answers=(
                ("'The session has ended. Sign in again.', or only 'Sign in with passkey'", GOOD),
                ("'The laptop has removed this phone': I pressed the button already", GOOD),
                ("It still works as before, and the number or the reply still grows", BAD),
                ("Something else, or I am not sure", AGAIN),
            ),
        )
        self.check(
            "removed_phone_stays_out",
            do=f"{step}. On the phone: press 'Sign in with passkey'. Do it also if you have "
            "pressed it before.\n"
            "If it says 'Laptop offline', press 'Try again' first, and then that button.\n"
            "If the button is not there any more, press nothing.",
            wait="for the answer, up to 30 seconds",
            good="'The laptop has removed this phone. Pair it again from the laptop.' is GOOD.",
            enter=True,
            ask="What does the phone show after you pressed the button?",
            answers=(
                ("'The laptop has removed this phone', or 'This phone is not paired'", GOOD),
                ("Still 'The session has ended', or only 'Sign in with passkey'", AGAIN),
                ("'Connected': the sign-in worked", BAD),
                ("Something else, or I am not sure", AGAIN),
            ),
        )
        self.no_phone()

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
                raise Refused(f"Studio refused {method} {path}: {status}")
            return text

        return json.loads(self.signed(ask))

    def set(self, name: str, seconds: float) -> None:
        (self.folder / name).write_text(str(seconds), encoding="ascii")

    def chat(self, identifier: str) -> dict[str, Any]:
        return dict(self.api("GET", f"/conversations/{identifier}?after=0&limit=100"))

    def chats(self) -> list[dict[str, Any]]:
        return list(self.api("GET", "/conversations?limit=100")["items"])

    def write(self, identifier: str, text: str) -> str:
        """Waits for the whole reply and returns how it ended."""
        body = {
            "text": text,
            "expected_revision": self.chat(identifier)["revision"],
            "mode": "conversation",
        }
        path = f"/conversations/{identifier}/messages"
        return str(self.api("POST", path, body, Idempotency_Key=uuid.uuid4().hex)["state"])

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
        end = time.monotonic() + 10
        while True:
            generation = self.api("GET", "/system/status")["stop_generation"]
            body = {"action": "reset", "expected_generation": generation}
            try:
                self.api("POST", "/system/emergency-stop", body)
                break
            except Refused:  # Studio allows it only after the stopped work has really ended.
                if time.monotonic() > end:
                    raise
            time.sleep(0.5)
        if self.stopped():
            raise Failed("Emergency Stop was not reset on the laptop.")

    def emergency_stop(self, name: str, act: str, instruction: str) -> None:
        self.stop_from_phone(name, act, instruction)

        def again() -> None:
            self.reset_stop()
            self.stop_from_phone(name, act, instruction)

        self.check(
            f"{name}_confirmed",
            do="Look at the phone.",
            wait="up to 5 seconds",
            good="'Emergency Stop confirmed by the laptop', less than 3 seconds after you pressed "
            "'Confirm stop', is GOOD.",
            ask="What did the phone show?",
            answers=(
                ("'Emergency Stop confirmed by the laptop', in less than 3 seconds", GOOD),
                ("It came later, or the phone shows an error", BAD),
                ("Not sure. I do this step again", AGAIN),
            ),
            redo=again,
        )

    def stop_from_phone(self, name: str, act: str, instruction: str) -> None:
        """A mock reply runs on the laptop until the phone stops it."""
        self.set("reply", self.long_reply)
        ended: list[str] = []

        def work(ended: list[str]) -> None:
            ended.append(self.write(self.invented, "Invented long work"))

        def begin() -> None:
            nonlocal ended
            ended = []
            # The laptop's own page waits for the whole reply, so this runs beside the test.
            Thread(target=self.quietly, args=(partial(work, ended),), daemon=True).start()
            self.wait(lambda: self.reply_running() or self.stopped(), "the running mock reply", 10)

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
        self.quietly(lambda: self.wait(lambda: ended, "how the reply ended", 3, 0.02))
        if ended != ["INTERRUPTED"]:
            raise Failed(f"The stop did not end a running reply: {ended or 'no answer'}.")
        self.note(name, f"passed, the running work ended {seconds} s after the stop")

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
        self.act("read")
        self.check(
            "readable",
            do="STEP D. On the phone: open 'Chats' and there 'Invented chat'. Then open 'Tasks' "
            "and its entry,\n"
            f"'Coding' and there '{CODING_GOAL}', 'Flows' (it is empty) and 'Status'.",
            wait="up to 10 seconds for each of them",
            good="All of them open, and the chat shows 'Invented question' and an answer: this is "
            "GOOD.",
            ask="Did all of them open, and did the chat show the question and an answer?",
            answers=(
                ("Yes, all of them", GOOD),
                ("At least one stayed empty or showed an error, also after a second try", BAD),
                NOT_SURE,
            ),
        )
        self.check(
            "read_only",
            do="Open 'Chats' again and look at the list. Then open 'Invented chat' and look at its "
            "end.",
            wait="up to 10 seconds",
            good="A phone that only shows the chats is GOOD.",
            ask="Do you see a button 'New chat', or a field to write a message in a chat?",
            answers=(("No, I can only read", GOOD), ("Yes, at least one of them", BAD), NOT_SURE),
        )
        self.check(
            "mobile_data",
            do="Look at the top of the phone's screen. If Wi-Fi is on, turn it off and open "
            "'Invented chat' again.",
            wait="up to 30 seconds",
            good="Mobile data and an open chat is GOOD.",
            ask="How is the phone connected now?",
            answers=(
                ("With mobile data. Wi-Fi is off, and the chat opened", GOOD),
                ("With Wi-Fi, or I am not sure", AGAIN),
                ("With mobile data, but the chat does not open there", BAD),
            ),
        )
        press = "press 'Emergency Stop', read the question, then press 'Confirm stop'."
        self.emergency_stop(
            "emergency_stop",
            "stop",
            f"STEP E. A mock reply is running on the laptop. On the phone: {press}",
        )
        self.check(
            "reset_not_offered",
            do="Look at the whole page on the phone. Scroll down to its end.",
            wait="up to 10 seconds",
            good="Emergency Stop can be reset only on the laptop: a phone without such a button is "
            "GOOD.",
            ask="Do you see a button that resets Emergency Stop?",
            answers=(("No", GOOD), ("Yes", BAD), NOT_SURE),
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
        self.check(
            "warning",
            do="Look at the top of the page on the phone.",
            wait="up to 30 seconds",
            good="A warning 'Remote access and remote Emergency Stop end' is GOOD.",
            ask="Do you see this warning?",
            answers=(
                ("Yes", GOOD),
                ("The page is open and signed in, but the warning is missing", BAD),
                NOT_SURE,
            ),
            redo=self.warning_again,
        )
        self.five_minutes()
        self.act("warning")
        self.check(
            "urgent_warning",
            do="Look at the same warning again.",
            wait="up to 30 seconds",
            good="A red warning is GOOD.",
            ask="Which color does the warning have now?",
            answers=(("Red", GOOD), ("Another color, also after 30 seconds", BAD), NOT_SURE),
            redo=self.warning_again,
        )

    def five_minutes(self) -> None:
        self.say("Keep the page open. In about one minute, the warning turns red.")
        self.wait(lambda: self.view()["seconds_left"] <= 298, "five minutes left", 120)

    def warning_again(self) -> None:
        """The warning is there only while the six minutes run."""
        if self.view()["state"] != "on":
            self.say("The six minutes are over. They start again.")
            self.time_warning()
            if "warning" in self.results:
                self.five_minutes()

    def time_warning(self) -> None:
        self.say("STEP H. The time warning. The laptop now allows only six minutes.")
        for _ in range(TRIES):
            while (
                self.choose(
                    "After your answer you have two minutes to load the page and sign in. Is the "
                    "phone in your hand and unlocked?",
                    ["Yes, I am ready", "One moment. Ask me again"],
                )
                == 2
            ):
                self.say("Take your time.")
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

    def last_turn(self) -> str:
        """How the newest reply ended. Read from the disposable database."""
        path = self.folder / "data/qual.db"
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return str(
                connection.execute(
                    "SELECT state FROM conversation_turns ORDER BY rowid DESC LIMIT 1"
                ).fetchone()[0]
            )
        finally:
            connection.close()

    def cloud_message(self) -> None:
        asked, sent = self.cloud_requests(), self.user_messages()
        self.say(
            "STEP D. A cloud message. The provider is SIMULATED: nothing leaves this laptop and "
            "nothing is paid.\n"
            "On the phone: press 'New chat'. Write: Cloud question. Press 'Review & send'.\n"
            "Read the review, then press 'Confirm with fingerprint' and use your fingerprint."
        )
        self.act("cloud")
        self.wait(lambda: self.cloud_requests() > asked, "the approved message", OWNER_SECONDS)
        self.wait(self.reply_ended, "the simulated reply", 60)
        if (self.cloud_requests() - asked, self.user_messages() - sent) != (1, 1):
            raise Failed("One message did not lead to exactly one simulated request.")
        self.note("cloud_message", "passed, one message, one simulated request, nothing paid")

    def live_message(self) -> None:
        self.set("reply", 15)
        sent = self.user_messages()
        self.say(
            "STEP F. On the phone: write: Invented question. Press 'Send' and keep looking. The "
            "mock reply takes 15 seconds."
        )
        self.act("send")
        self.wait(lambda: self.user_messages() == sent + 1, "the message", OWNER_SECONDS)
        self.wait(self.reply_ended, "the mock reply", 60)

    def stopped_message(self) -> None:
        for _ in range(TRIES):
            sent = self.user_messages()
            self.set("reply", self.long_reply)
            self.say(
                "STEP G. On the phone: write: Second question. Press 'Send'. After some words, "
                f"press 'Stop reply'. You have {self.long_reply} seconds."
            )
            self.act("send and stop")
            self.wait(
                lambda sent=sent: self.user_messages() == sent + 1, "the message", OWNER_SECONDS
            )
            self.wait(self.reply_ended, "the stopped reply", self.long_reply + 30)
            ended = self.last_turn()
            if self.stopped():
                self.reset_stop()
                self.say(
                    "This try does not count: that was 'Emergency Stop'. The laptop has reset it. "
                    "This time, press 'Stop reply' next to the reply."
                )
                continue
            if ended == "INTERRUPTED":
                self.note("reply_stopped", "passed, the laptop ended the running reply")
                return
            if ended != "COMPLETED":
                raise Failed(f"The reply was not stopped by the phone. It ended as {ended}.")
            self.say("This try does not count: the reply had already ended by itself.")
        raise Failed("The reply was not stopped with 'Stop reply', three times.")

    def stage4_steps(self) -> None:
        self.cloud_message()

        def another() -> None:
            self.say(
                "First press 'Back to chats' on the phone. If it says 'Too many requests' later, "
                "wait one minute and try again."
            )
            self.cloud_message()

        self.check(
            "cloud_review",
            do="Think of the page 'Review cloud message' that you saw before the fingerprint.",
            wait="no longer. This is only a question",
            good="The provider, the model, the price limit and your text, all of them before the "
            "fingerprint, is GOOD.",
            ask="Did the page show all four of them before you used your fingerprint?",
            answers=(
                ("Yes, all four", GOOD),
                ("At least one was missing, or came only after the fingerprint", BAD),
                ("Not sure. I send another simulated message and look again", AGAIN),
            ),
            redo=another,
        )
        self.check(
            "cloud_reply",
            do="Look at the chat on the phone.",
            wait="up to 30 seconds",
            good=f"The reply '{CLOUD_TEXT}' is GOOD.",
            ask="Does the chat show this reply?",
            answers=(
                ("Yes", GOOD),
                ("Another reply or an error, also after I opened the chat again", BAD),
                NOT_SURE,
            ),
        )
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
        self.live_message()
        self.check(
            "live_reply",
            do="Look at the reply on the phone.",
            wait="up to 10 seconds",
            good="A reply that grew word by word, up to 'word 30', is GOOD.",
            ask="How did the reply appear?",
            answers=(
                ("Word by word, up to 'word 30'", GOOD),
                ("All at once, or it ended before 'word 30'", BAD),
                ("Not sure. I send the message again and look", AGAIN),
            ),
            redo=self.live_message,
        )
        self.stopped_message()
        self.check(
            "stop_reply",
            do="Look at the end of the chat and at the buttons.",
            wait="10 seconds",
            good="Your message is still there, no more words appear, and the button 'Send' is "
            "back: this is GOOD.\nThe words of the stopped mock reply disappear. That is right.",
            ask="What do you see?",
            answers=(
                ("My message, no more words, and 'Send' is back", GOOD),
                ("New words still appear, or 'Send' is missing", BAD),
                ("Not sure. I send the message again and stop it", AGAIN),
            ),
            redo=self.stopped_message,
        )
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
        number = late = 0
        while late < TRIES:
            number += 1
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
            quick = self.choose(
                "When did you turn flight mode ON?",
                ["Less than 20 seconds after 'Send'", "Later", "Not sure"],
            )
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
            if quick == 1 and arrived:
                break
            late += quick != 3  # Not being sure never ends the test.
            self.set("hold", 0)
            self.say(
                "This try does not count: "
                + (
                    "flight mode came too late, or you were not sure. "
                    if arrived
                    else "the message had not left the phone yet. "
                )
                + again
                + "\nIf 'Check status' is there, press it. Then delete the text in the field."
            )
            self.act("get ready again")
        else:
            raise Failed("Flight mode was not on at the right moment, three times.")
        self.note("flight_mode", SEEN)
        self.act("look again")
        self.check(
            "message_once",
            do=again + " Do NOT send the message again.",
            wait="up to 60 seconds",
            good=f"The message '{self.lost_text}' exactly one time is GOOD.",
            ask="How often does the chat show this message?",
            answers=(
                ("Exactly one time", GOOD),
                ("Two times or more", BAD),
                ("It is missing, also after I opened the chat again", BAD),
                NOT_SURE,
            ),
        )
        if self.user_messages() != before + 1:
            raise Failed("The message is not there exactly once.")
        self.note("lost_connection", "passed, the laptop has the message exactly once")

    # Stage 5. Everything except the phone, Tailscale, the gateway and Studio itself is simulated.

    def stage5_steps(self) -> None:
        self.results["tries_that_did_not_count"] = self.repeated
        if self.earlier is not None:
            self.results["earlier_run"] = self.earlier
            self.say(
                "THE SHORT RUN. You do not repeat steps D to O, the back button and dark mode. "
                f"They are taken from the earlier run\n{self.earlier['file']}. Do nothing on the "
                "phone until step P."
            )
        for part in self.parts:
            if self.left_out(part):
                continue
            if self.earlier is not None and part in USED_AGAIN:
                self.taken(USED_AGAIN[part])
                if part == "laptop_only":
                    self.refused_by_both()
                continue
            if self.earlier is not None and part in PASSED_BEFORE:
                raise Failed(f"The short run is not possible any more: {part} has to run again.")
            while True:
                try:
                    getattr(self, part)()
                    break
                except StopPressed:
                    pass
                except Refused:
                    # Studio refuses nearly everything while it is stopped.
                    if not self.stopped():
                        raise
                self.repeated.append(f"{part}: Emergency Stop")
                self.found_at = float("-inf")  # A stop deletes the result of a search too.
                self.reset_stop()
                self.say(
                    "This try does not count: 'Emergency Stop' was pressed, and nothing works "
                    "after it. The laptop has reset it. This part starts again."
                )
                if part in ("search", "summary", "sign_out_during_a_step"):
                    self.say("On the phone, in the first chat: " + self.CLEAR)
        ran = self.attempts()
        if len(ran) != len(set(ran)):  # Also between two steps, where nobody looked.
            raise Failed("An action ran more than once with one approval.")

    def left_out(self, part: str) -> bool:
        if not self.leave_out or part not in PASSED_BEFORE:
            return False
        reason = why_not_left_out(part, self.results_folder)
        if reason:
            self.results["not_left_out"] = f"{part}: {reason}"
            return False
        proof = PASSED_BEFORE[part]
        for name in proof.results:
            self.note(name, f"NOT RUN AGAIN: passed in {proof.file}, sha256 {proof.sha256}")
        self.say(
            f"{proof.text}. It passed in {proof.file}, and its\n"
            "program parts are the same as then.\nThe test goes on with the next step."
        )
        return True

    def owner(self, condition: Callable[[], Any], label: str) -> Any:
        """Waits for the owner. A stop that nobody asked for would let it wait for nothing."""

        def either() -> Any:
            found = condition()
            if self.stopped():  # Also if the stop itself ended what the step waits for.
                raise StopPressed
            return found

        return self.wait(either, label, OWNER_SECONDS)

    def again(self, reason: str) -> None:
        self.repeated.append(reason)
        self.say(f"This try does not count: {reason}")
        self.way_out()

    def way_out(self) -> None:
        if len(self.repeated) % TRIES == 0:
            self.say("If you want to end the whole test instead, press Ctrl+C here.")

    def one_scan(self, scans: int, what: str) -> bool:
        """If the answer to a fingerprint gets lost on its way, the phone asks for a second one.
        That is no defect. If it happens again and again, it is."""
        if scans < 1:
            raise Failed(f"{what} worked without a fingerprint.")
        if scans == 1:
            self.scanned_twice[what] = 0
            return True
        self.scanned_twice[what] += 1
        if self.scanned_twice[what] >= TRIES:
            raise Failed(f"{what} did not work with exactly one fingerprint, {TRIES} times.")
        self.again("the phone asked for your fingerprint more than once.")
        return False

    def room(self, writes: int) -> None:
        """Before a step in which the phone sends this many changes. The laptop allows ten in a
        minute, so the owner never sees 'Too many requests'."""
        told = False
        while True:
            now = time.monotonic()
            self.written = [item for item in self.written if now - item[0] < self.minute]
            if sum(number for _, number in self.written) + writes <= WRITES_A_MINUTE:
                return
            if not told:
                self.say(
                    "One moment. The next step comes in less than a minute. Do nothing on the "
                    "phone until then."
                )
                told = True
            time.sleep(0.2)

    def wrote(self, writes: int) -> None:
        """Counted at the end of a step, so never too early."""
        self.written.append((time.monotonic(), writes))

    def lines(self, name: str) -> list[str]:
        file = self.folder / name
        return file.read_text(encoding="utf-8").splitlines() if file.exists() else []

    def ask_core(self, question: str) -> Any:
        """What only the process of Studio knows. See ``_facts`` in remote_phone_core.py."""
        answer = self.folder / "answer"
        answer.unlink(missing_ok=True)
        (self.folder / "ask.part").write_text(question, encoding="ascii")
        (self.folder / "ask.part").replace(self.folder / "ask")
        self.wait(answer.exists, "an answer of the test core", 10, 0.05)
        found = json.loads(answer.read_text(encoding="ascii"))
        if isinstance(found, dict) and "error" in found:
            raise Failed(f"The test core could not answer: {found['error']}")
        return found

    def rows(self, query: str, *values: object) -> list[tuple[Any, ...]]:
        """Read from the disposable database."""
        path = self.folder / "data/qual.db"
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return connection.execute(query, values).fetchall()
        finally:
            connection.close()

    def scans(self, *operations: str) -> int:
        found = self.lines("fingerprints.txt")
        return sum(found.count(name) for name in operations) if operations else len(found)

    def file_is(self, text: str) -> bool:
        return self.demo.read_bytes() == text.encode()

    # A slow owner. What runs out while the owner reads is no defect, and the step repeats.

    def until(
        self,
        done: Callable[[], Any],
        over: Callable[[], bool],
        label: str,
        every: float = 0.2,
        stop: bool = False,
    ) -> Any:
        """What ``done`` finds, or None as soon as it can no longer happen. ``stop``: this step
        looks after Emergency Stop itself."""

        def either() -> tuple[Any] | None:
            found = done()
            if not stop and self.stopped():  # Also if the stop itself ended the work.
                raise StopPressed
            if found:
                return (found,)
            # It can have happened in the last moment before it was over.
            return (done() or None,) if over() else None

        # A little longer, so that a limit of 15 minutes is always noticed first.
        return self.wait(either, label, OWNER_SECONDS + 30, every)[0]

    # A page that is still open from an earlier try hides the buttons of the next one.
    CLEAR = (
        "If 'Review public research' or 'Review the summary request' is open on the phone, press "
        "'Cancel'.\nIf you do not see 'Search the web', press 'Research'."
    )

    def too_late(self, what: str, seconds: float, span: str) -> None:
        self.repeated.append(f"{what} ran out")
        self.say(
            f"This try does not count: {what} ran out. There are {seconds / 60:g} minutes {span}. "
            "This is no error. Here is the step again."
        )
        self.way_out()

    def left(self, task: str) -> float:
        """Seconds until the newest approval of this task runs out, for a decision or for use."""
        ends = [
            datetime.fromisoformat(row[0])
            for row in self.rows("SELECT expires_at FROM approvals WHERE task_id = ?", task)
        ]
        return (max(ends) - datetime.now(UTC)).total_seconds() if ends else float("inf")

    def ran_out(self, task: str) -> bool:
        """The newest approval ended by its own time, and not by a decision. For two seconds more,
        a decision that came just in time can still be on its way."""
        left = self.left(task)
        rows = self.rows(
            "SELECT status, expires_at, decided_at FROM approvals WHERE task_id = ? "
            "ORDER BY expires_at DESC LIMIT 1",
            task,
        )
        if not rows:
            return False
        ((status, expires, decided),) = rows
        if status == "REVOKED":  # Also what Studio writes when a task has reached its end.
            return datetime.fromisoformat(decided) >= datetime.fromisoformat(expires)
        return status == "EXPIRED" or (status == "PENDING" and left < -2)

    def sources_left(self) -> float:
        return self.sources_limit - (time.monotonic() - self.found_at)

    def account_checks(self) -> int:
        """How often Studio has stored the answer of a check."""
        return int(
            self.rows(
                "SELECT count(*) FROM audit_events WHERE event_code = 'tavily_account_verified'"
            )[0][0]
        )

    def account_left(self) -> float:
        ((checked,),) = self.rows(
            "SELECT max(occurred_at) FROM audit_events WHERE event_code = 'tavily_account_verified'"
        )
        if checked is None:
            return 0
        age = datetime.now(UTC) - datetime.fromisoformat(checked)
        return self.account_limit - age.total_seconds()

    # A cloud message, and a reply that is stopped.

    def growing_reply(self) -> None:
        self.stopped_cloud_message()
        self.check(
            "cloud_review",
            do="Think of the page 'Review cloud message' that you saw before the fingerprint.",
            wait="no longer. This is only a question",
            good="The provider, the model, the price limit and your text, all of them before the "
            "fingerprint, is GOOD.",
            ask="Did the page show all four of them before you used your fingerprint?",
            answers=(
                ("Yes, all four", GOOD),
                ("At least one was missing, or came only after the fingerprint", BAD),
                ("Not sure. I send another simulated message and look again", AGAIN),
            ),
            redo=self.stopped_cloud_message,
        )
        self.check(
            "stop_reply",
            do="Look at the end of the chat and at the buttons.",
            wait="10 seconds",
            good="Your message is still there, no more words appear, and the button "
            "'Review & send' is back: this is GOOD.",
            ask="What do you see?",
            answers=(
                ("My message, no more words, and 'Review & send' is back", GOOD),
                ("New words still appear, or the button is missing", BAD),
                ("Not sure. I send another simulated message and stop it", AGAIN),
            ),
            redo=self.stopped_cloud_message,
        )

    def stopped_cloud_message(self) -> None:
        late = 0
        while late < TRIES:
            # Counted before the pause. An owner who knows the step already may begin in it.
            asked, sent = self.cloud_requests(), self.user_messages()
            scans = self.scans("chats.send", "chats.consent")
            self.set("reply", self.cloud_reply)
            self.room(7)
            self.say(
                "STEP D. A cloud message. The provider is SIMULATED: nothing leaves this laptop "
                "and nothing is paid.\n"
                "On the phone: open 'Chats'. If a chat is open, press 'Back to chats'. Press 'New "
                "chat'.\nWrite: Cloud question. Press 'Review & send'.\n"
                "Read the review, then press 'Confirm with fingerprint' and use your fingerprint.\n"
                "The reply grows word by word. After some words, press 'Stop reply'. You have "
                f"{int(self.cloud_reply)} seconds."
            )
            self.act("cloud and stop")
            self.owner(lambda n=asked: self.cloud_requests() > n, "the message")
            self.wait(self.reply_ended, "the stopped reply", self.cloud_reply + 40)
            self.wrote(7)
            counted = (
                self.cloud_requests() - asked,
                self.user_messages() - sent,
                self.scans("chats.send", "chats.consent") - scans,
            )
            if counted[:2] != (1, 1) or not counted[2]:
                raise Failed(
                    "One message did not lead to exactly one fingerprint and one simulated "
                    f"request: {counted}"
                )
            ended = self.last_turn()
            if self.stopped():
                late += 1
                self.reset_stop()
                self.again(
                    "that was 'Emergency Stop'. The laptop has reset it. This time, press 'Stop "
                    "reply' next to the reply."
                )
            elif not self.one_scan(counted[2], "The cloud message"):
                pass
            elif ended == "INTERRUPTED":
                self.note(
                    "cloud_message_and_stop",
                    "passed, one fingerprint, one simulated request, the laptop ended the reply",
                )
                return
            elif ended == "COMPLETED":
                late += 1
                self.again("the reply had already ended by itself.")
            else:
                raise Failed(f"The reply was not stopped by the phone. It ended as {ended}.")
        raise Failed("The reply was not stopped with 'Stop reply', three times.")

    # Research.

    def searches(self, kind: str = "search") -> int:
        return self.lines("search-requests.txt").count(kind)

    def search(self) -> None:
        slow = 0
        while slow < TRIES:
            found, scans = self.searches(), self.scans("research.authorize", "research.run")
            approved = given = self.scans("research.authorize")
            self.room(7)
            since = 0.0

            def over() -> bool:
                """The last approval of a search is too old, and no search has started."""
                nonlocal given, since
                now = self.scans("research.authorize")
                if now != given:
                    given, since = now, time.monotonic()
                return since > 0 and time.monotonic() - since > self.search_limit + 2

            self.say(
                "STEP E. A search. It is SIMULATED: no search leaves this laptop.\n"
                "  1. On the phone, in the same chat: if you do not see 'Search the web', press\n"
                "     'Research'. Then press 'Check the search account with fingerprint' and use "
                "your fingerprint.\n"
                "  2. In 'Search text' write: PEP 695. Press 'Review search' and read the page.\n"
                "  3. Tick 'I reviewed the query, destinations and limits' and press "
                "'Approve research'.\n     Use your fingerprint.\n"
                "  4. Then at once: tick the same line again and press 'Run reviewed search'. The "
                "phone does\n     not ask for your fingerprint again if you press it within 40 "
                "seconds."
            )
            self.act("search")
            if not self.until(lambda n=found: self.searches() > n, over, "the search"):
                self.wrote(9)
                self.too_late(
                    "the approval of the search",
                    self.search_limit,
                    "from 'Approve research' to 'Run reviewed search'",
                )
                self.say(self.CLEAR)
                continue
            self.found_at = time.monotonic()
            self.wait(self.reply_ended, "the result of the search", 60)
            if self.stopped():
                raise StopPressed
            if self.scans("research.authorize") == approved:
                raise Failed("The search was approved without a fingerprint.")
            used = self.scans("research.authorize", "research.run") - scans
            self.wrote(7 + 2 * (used > 1))
            checks = self.account_checks()
            if self.searches() != found + 1 or not checks or self.searches("account") != checks:
                raise Failed("One approved search did not lead to exactly one simulated search.")
            # A check of an earlier try is still valid. More checks than fingerprints are a defect.
            if self.scans("research.verify_account") < checks:
                raise Failed("The search account was checked without a fingerprint.")
            if used == 1:
                self.note(
                    "search",
                    "passed, one fingerprint for the account, one for the approval and the search, "
                    "one simulated search",
                )
                return
            slow += 1
            self.again(
                "the phone asked for your fingerprint once more, because 'Run\nreviewed search' "
                "came later than 50 seconds after the approval."
            )
        raise Failed("The search did not start in time after its approval, three times.")

    def summary(self) -> None:
        price = 0

        def once() -> None:
            nonlocal price
            while self.sources_left() < self.sources_limit / 3:
                self.say(
                    f"The result of a search is valid for {self.sources_limit / 60:g} minutes, and "
                    "most of them are over.\nSo first make the search again. " + self.CLEAR
                )
                self.search()
            names = ("research.synthesize", "research.consent")
            asked, scans = self.cloud_requests(), self.scans(*names)
            self.room(5)
            self.say(
                "STEP F. A summary. The AI provider is SIMULATED.\n"
                "On the phone, under the search: the question is there already. In 'Model', choose "
                "the only\nmodel. Press 'Review summary'. Remember the number of micro-USD next to "
                "'Limit'.\nPress 'Confirm with fingerprint' and use your fingerprint."
            )
            self.act("summary")
            if not self.until(
                lambda: self.cloud_requests() > asked,
                lambda: self.sources_left() < -2,
                "the summary",
            ):
                self.wrote(5)
                self.too_late(
                    "the result of the search", self.sources_limit, "from the search to the summary"
                )
                self.say(self.CLEAR + "\nFirst comes the search again.")
                self.search()
                once()
                return
            self.wait(self.reply_ended, "the simulated summary", 60)
            self.wrote(5)
            if self.stopped():
                raise StopPressed
            used = self.scans(*names) - scans
            if self.cloud_requests() - asked != 1 or not used:
                raise Failed("One summary did not lead to one fingerprint and one request.")
            ((price, state),) = self.rows(
                "SELECT maximum, status FROM budget_reservations ORDER BY rowid DESC LIMIT 1"
            )
            if state != "SETTLED" or self.last_turn() != "COMPLETED":
                raise Failed(f"The simulated summary did not end well: {state}")
            if not self.one_scan(used, "The summary"):
                once()
                return
            self.note("summary", "passed, one fingerprint, one simulated request")

        once()
        self.check(
            "price",
            do="Think of the page 'Review the summary request' that you saw before the "
            "fingerprint.",
            wait="no longer. This is only a question",
            good=f"The laptop reserved {price} micro-USD. The same number on the phone is GOOD.",
            ask="Which number of micro-USD did the phone show next to 'Limit'?",
            answers=(
                (f"{price} micro-USD", GOOD),
                ("Another number", BAD),
                ("Not sure. I make another simulated summary and look again", AGAIN),
            ),
            redo=once,
        )
        self.check(
            "summary_text",
            do="Look at the end of the chat on the phone. If the summary is not there, press "
            "'Refresh'.",
            wait="up to 30 seconds",
            good=f"The text '{SUMMARY_TEXT}' is GOOD. The end can look a little different.",
            ask="Does the chat show this text?",
            answers=(
                ("Yes", GOOD),
                ("Another text or an error, also after 'Refresh'", BAD),
                NOT_SURE,
            ),
        )

    # Tasks.

    def new_task(self, known: set[str]) -> str:
        """The one task that is there since then."""
        tasks = self.api("GET", "/tasks?limit=100")["items"]
        new = {item["task_id"] for item in tasks} - known
        if len(new) > 1:
            raise Failed("One tap started more than one task.")
        return new.pop() if new else ""

    def tasks(self) -> set[str]:
        return {item["task_id"] for item in self.api("GET", "/tasks?limit=100")["items"]}

    def task(self, identifier: str) -> str:
        return str(self.api("GET", f"/tasks/{identifier}")["status"])

    def decisions(self, task: str) -> list[tuple[Any, ...]]:
        return self.rows("SELECT status, decided_at FROM approvals WHERE task_id = ?", task)

    def approval(self, task: str) -> dict[str, Any] | None:
        items = self.api("GET", f"/approvals?task_id={task}&status=PENDING&limit=10")["items"]
        return items[0] if items else None

    def attempts(self) -> list[str]:
        """The attempts in which the simulated action ran."""
        found = self.lines("task-actions.txt")
        return [line.removeprefix("on ") for line in found if line.startswith("on ")]

    def switched(self) -> int:
        """How often the simulated action ran."""
        return len(self.attempts())

    def ran_for(self, task: str, before: int) -> int:
        """How often it ran since then for this task. The owner may have approved another task in
        the meantime, and its action is no defect. It is left out only if Studio stored that it
        belongs to that task and to its own used approval, and if it ran only once. Everything
        else counts here."""
        count, everything = 0, self.attempts()
        for attempt in everything[before:]:
            others = self.rows(
                "SELECT p.task_id FROM execution_attempts e JOIN task_steps s ON s.id = e.step_id "
                "JOIN approvals p ON p.id = e.approval_id AND p.step_id = s.id "
                "WHERE e.id = ? AND p.status = 'CONSUMED' AND p.task_id = s.task_id "
                "AND p.task_id <> ?",
                attempt,
                task,
            )
            if not others or everything.count(attempt) != 1:
                count += 1
            elif attempt not in self.explained:
                if not self.confirmed(others[0][0]):
                    self.approved_on_laptop("another task")
                self.explained.add(attempt)
        return count

    def confirmed(self, task: str) -> int:
        """How many fingerprints were given for a decision about this task."""
        own = [row[0] for row in self.rows("SELECT id FROM approvals WHERE task_id = ?", task)]
        return sum(self.lines("confirmed-approvals.txt").count(item) for item in own)

    def sign_out_during_a_step(self) -> None:
        while not self.signed_out_in_time():
            pass

    def checked_account(self) -> None:
        """The owner gets a new check if the one of the search is nearly too old."""
        while self.account_left() < self.account_limit / 3:
            checks = self.scans("research.verify_account")
            self.room(3)
            self.say(
                f"The check of the search account is valid for {self.account_limit / 60:g} "
                "minutes, and most of them are over.\nOn the phone, in the same chat, under "
                "'Search the web': press\n'Check the search account with fingerprint' and use "
                "your fingerprint.\n" + self.CLEAR
            )
            self.act("check the account")
            self.owner(
                lambda n=checks: (
                    self.scans("research.verify_account") > n
                    and self.account_left() > self.account_limit / 3
                ),
                "the check of the search account",
            )
            self.wrote(3)

    def signed_out_in_time(self) -> bool:
        self.say("STEP G. Signing out while work runs.")
        while True:
            self.checked_account()
            found, before = self.searches(), self.ask_core("unused")
            scans = self.scans("research.authorize")
            self.room(3)
            self.say(
                "  1. On the phone, in the same chat, under 'Search the web': press 'Review "
                "search'.\n"
                "     Tick the line, press 'Approve research' and use your fingerprint.\n"
                "     This time, do NOT press 'Run reviewed search'."
            )
            self.act("approve a search only")
            given = self.until(
                lambda n=before: self.ask_core("unused") > n,
                lambda n=found: self.account_left() < -2 or self.searches() != n,
                "the unused approval",
            )
            self.wrote(3)
            if given:
                if self.scans("research.authorize") == scans:
                    raise Failed("The search was approved without a fingerprint.")
                break
            if self.searches() != found:
                self.again("the approved search was started. This time, only approve it.")
                self.say(self.CLEAR)
                continue
            self.too_late(
                "the check of the search account", self.account_limit, "from the check to a search"
            )
            self.say(self.CLEAR)
        switched = self.switched()
        task = self.two_steps()
        if self.ask_core("unused") <= before or self.searches() != found:
            (self.folder / "step").unlink()
            self.api("POST", f"/tasks/{task}/cancel", {})
            self.again("the approved search was started or is gone. This time, only approve it.")
            self.say(
                "On the phone: open 'Chats' and open the first chat, if it is not open. "
                + self.CLEAR
            )
            return False
        self.say("  3. The first step of the task runs now. On the phone: press 'Sign out'.")
        self.act("sign out")
        self.owner(lambda: not self.view()["phone"]["signed_in"], "sign-out")
        searched = self.searches()
        self.wrote(1)
        ((deadline,),) = self.rows("SELECT deadline FROM tasks WHERE id = ?", task)
        rest = (datetime.fromisoformat(deadline) - datetime.now(UTC)).total_seconds()
        # Also if the task would reach its own end while the test still looks at it.
        in_time = rest > self.task_limit / 20
        if in_time and self.task(task) != "RUNNING":
            raise Failed("The first step did not run when the phone signed out.")
        self.wait(lambda: self.ask_core("unused") == 0, "the end of the unused approval", 10)
        (self.folder / "step").unlink()  # Only now can the first step finish.
        if in_time:
            self.wait(lambda: self.task(task) == "CANCELLED", "the end of the task", 20)
        time.sleep(1)
        steps = [
            row[0]
            for row in self.rows(
                "SELECT status FROM task_steps WHERE task_id = ? ORDER BY ordinal", task
            )
        ]
        if in_time and (
            len(steps) != 2 or steps[0] != "SUCCEEDED" or steps[1] in ("SUCCEEDED", "RUNNING")
        ):
            raise Failed(f"The steps did not end as they should after the sign-out: {steps}")
        if self.switched() != switched or self.decisions(task) or self.searches() != searched:
            raise Failed("Something ran after the sign-out.")
        not_run = searched == found
        if in_time and not_run:
            self.note(
                "signed_out_during_a_step",
                "passed, the running step finished, the next one never started, no unused approval",
            )
        elif in_time:
            self.again("the approved search was started before you signed out.")
        else:
            self.too_late("the task", self.task_limit, "from 'Start task' to 'Sign out'")
        self.say("On the phone: press 'Sign in with passkey'.")
        self.act("sign in")
        self.wait_sign_in("signed_in_again")
        if not (in_time and not_run):
            self.say(
                "On the phone: open 'Chats', open the first chat and press 'Research'. In 'Search "
                "text' write: PEP 695."
            )
        return in_time and not_run

    def two_steps(self) -> str:
        """The task whose first step waits. The number of its actions is counted by the caller."""
        while True:
            known, looks = self.tasks(), len(self.lines("task-actions.txt"))
            self.set("step", 1)
            self.room(2)  # The sign-out counts as well.
            self.say(
                "  2. On the phone: open 'Tasks'. If a task is open, press 'Back to tasks'.\n"
                "     Write: Two steps. Press 'Start task'."
            )
            self.act("two steps")
            runs = self.until(
                lambda n=looks: len(self.lines("task-actions.txt")) > n,
                lambda n=known: (
                    bool(new := self.new_task(n))
                    and self.task(new) not in ("QUEUED", "PLANNING", "READY", "RUNNING")
                ),
                "the first step",
            )
            task = str(self.wait(lambda n=known: self.new_task(n), "the task", 10))
            self.wrote(1)
            if runs:
                return task
            self.api("POST", f"/tasks/{task}/cancel", {})
            self.again("the text was not 'Two steps'.")

    def start_a_task(self, step: str, name: str, act: str, after: str, writes: int) -> str:
        known = self.tasks()
        self.room(writes)
        self.say(
            f"{step} On the phone: open 'Tasks'. If a task is open, press 'Back to tasks'.\n"
            f"Write: {name}. Press 'Start task'. Press 'Refresh' until you see 'Review the "
            f"action'.\n{after}"
        )
        self.act(act)
        return str(self.owner(lambda: self.new_task(known), "the task"))

    def approval_ran_out(self, task: str, before: int) -> bool:
        if not self.ran_out(task):
            return False
        if self.ran_for(task, before) or self.task(task) == "SUCCEEDED":
            raise Failed("The action ran although its approval had run out.")
        self.too_late("the approval", self.task_limit, "from 'Start task' to your decision")
        return True

    def nothing_ran_alone(self, task: str, before: int) -> None:
        """Also a try that does not count must not show an action without an approval."""
        ran = self.ran_for(task, before)
        if ran and [row[0] for row in self.decisions(task)] != ["CONSUMED"]:
            raise Failed("The action ran without an approval.")
        if ran > 1:
            raise Failed("The action ran more than once.")

    def has_a_fingerprint(self, task: str) -> None:
        given = [row[0] for row in self.decisions(task)][:1] in (["APPROVED"], ["CONSUMED"])
        if given and not self.confirmed(task):
            self.approved_on_laptop()

    def approved_on_laptop(self, which: str = "this task") -> None:
        """Without a fingerprint, only the Studio window can have approved it."""
        if (
            self.choose(
                f"Did you press 'Approve' for {which} in the Studio window on the laptop?",
                ["Yes, on the laptop", "No, only on the phone, or not at all"],
            )
            != 1
        ):
            raise Failed("An approval was given without a fingerprint.")

    READ = "Read it. Scroll its text to the end, then tick 'I reviewed all details'."

    def approve_and_reject(self) -> None:
        def approve() -> None:
            before = self.switched()
            task = self.start_a_task(
                "STEP H. The action is SIMULATED: a lamp that exists only in the memory of the "
                "laptop.\n",
                "Lamp one",
                "approve a task",
                self.READ + "\nPress 'Approve' and use your fingerprint.",
                4,
            )
            self.until(
                lambda: self.task(task) in ("SUCCEEDED", "BLOCKED", "FAILED", "CANCELLED"),
                lambda: self.ran_out(task),
                "the approved task",
            )
            self.wrote(4)
            time.sleep(1)
            if self.approval_ran_out(task, before):
                approve()
                return
            self.nothing_ran_alone(task, before)
            if self.task(task) == "CANCELLED" or self.decisions(task)[0][0] == "REJECTED":
                self.again("it was rejected or cancelled.")
                approve()
                return
            done = [row[0] for row in self.decisions(task)]
            ran = self.ran_for(task, before)
            if (self.task(task), ran, done) != ("SUCCEEDED", 1, ["CONSUMED"]):
                raise Failed("The approved action did not run exactly once.")
            if not self.confirmed(task):
                self.approved_on_laptop()
                self.again("it was approved without a fingerprint on the phone, so on the laptop.")
                approve()
                return
            self.note("approved_task", "passed, one approval, the action ran exactly once")

        approve()
        self.check(
            "approved_on_phone",
            do="Look at the task on the phone and press 'Refresh'.",
            wait="up to 10 seconds",
            good="'Task SUCCEEDED' is GOOD.",
            ask="What does the phone show?",
            answers=(
                ("'Task SUCCEEDED'", GOOD),
                ("Another word after 'Task', also after 'Refresh'", BAD),
                NOT_SURE,
            ),
        )

        def reject() -> None:
            before = self.switched()
            task = self.start_a_task(
                "STEP I.", "Lamp two", "reject a task", "This time, press 'Reject'.", 2
            )
            self.until(
                lambda: any(row[0] != "PENDING" for row in self.decisions(task)),
                lambda: self.ran_out(task),
                "the decision",
            )
            self.wrote(2)
            time.sleep(2)
            if self.approval_ran_out(task, before):
                reject()
                return
            done = [row[0] for row in self.decisions(task)]
            if done != ["REJECTED"]:
                self.nothing_ran_alone(task, before)
                self.has_a_fingerprint(task)
                self.again("it was not 'Reject'.")
                reject()
                return
            if self.ran_for(task, before) or self.task(task) in ("SUCCEEDED", "RUNNING"):
                raise Failed("The rejected action ran.")
            if self.confirmed(task):
                raise Failed("A fingerprint was used for 'Reject'.")
            self.note("rejected_task", "passed, the action never ran, no fingerprint was used")

        reject()
        self.check(
            "reject_without_fingerprint",
            do="Think of the moment when you pressed 'Reject'.",
            wait="no longer. This is only a question",
            good="A phone that did not ask for your fingerprint is GOOD.",
            ask="Did the phone ask for your fingerprint after 'Reject'?",
            answers=(
                ("No, it was rejected at once", GOOD),
                ("Yes, it asked", BAD),
                ("Not sure. I start another task and reject it", AGAIN),
            ),
            redo=reject,
        )

    def laptop_first(self) -> None:
        def once() -> None:
            before = self.switched()
            task = self.start_a_task(
                "STEP J. The laptop decides first.",
                "Lamp three",
                "read an approval",
                self.READ + "\nDo NOT press 'Approve' or 'Reject' yet.",
                4,
            )
            while (
                self.choose(
                    "Is 'Review the action' open on the phone, with the tick in it?",
                    ["Yes, and I have not pressed 'Approve' or 'Reject'", "Not yet. Ask me again"],
                )
                == 2
            ):
                self.say("Take your time.")
            # The phone must still offer 'Approve' after the laptop has decided.
            waiting = self.approval(task)
            if self.ran_out(task) or (waiting and self.left(task) < self.task_limit / 10):
                self.wrote(4)
                self.too_late("the approval", self.task_limit, "from 'Start task' to 'Approve'")
                once()
                return
            if waiting is None:
                self.wrote(4)
                self.nothing_ran_alone(task, before)
                self.has_a_fingerprint(task)
                self.again("the approval was decided on the phone.")
                once()
                return
            scans = self.confirmed(task)
            self.api(
                "POST",
                f"/approvals/{waiting['approval_id']}/decision",
                {
                    "decision": "reject",
                    "fingerprint": waiting["fingerprint"],
                    "expected_version": waiting["version"],
                },
            )
            decided = self.decisions(task)
            self.say(
                "The laptop has rejected it now. The phone does not know this yet.\n"
                "On the phone: press 'Approve'. If it asks for your fingerprint, use it."
            )
            self.act("approve too late")
            self.pause("Press Enter here only after that.")
            self.wrote(4)
            time.sleep(2)
            if self.decisions(task) != decided or [row[0] for row in decided] != ["REJECTED"]:
                raise Failed("The decision of the laptop was changed by the phone.")
            if self.ran_for(task, before) or self.task(task) in ("SUCCEEDED", "RUNNING"):
                raise Failed("The action ran although the laptop had rejected it.")
            if self.left(task) <= 0:
                self.too_late("the approval", self.task_limit, "from 'Start task' to 'Approve'")
                once()
                return
            # Only a late 'Approve' leaves a fingerprint. 'Reject' would show the same sentence.
            if self.confirmed(task) <= scans:
                self.again("the laptop has not seen a late 'Approve' with your fingerprint.")
                once()
                return
            self.note("laptop_first", "passed, one decision, made by the laptop, and no action")

        once()
        self.check(
            "laptop_first_on_phone",
            do="Look at the phone.",
            wait="up to 10 seconds",
            good="'This approval is no longer open. It was decided, has expired or was cancelled.' "
            "is GOOD.",
            ask="What does the phone show after you pressed 'Approve'?",
            answers=(
                ("'This approval is no longer open', and no 'Task SUCCEEDED'", GOOD),
                ("'Task SUCCEEDED'", BAD),
                ("Not sure. I do this step again", AGAIN),
            ),
            redo=once,
        )

    def back_button(self) -> None:
        """The back button of Android closes one thing, and never sends or decides anything."""
        before = self.switched()
        back = "Use the back button of Android ONCE (or swipe once from the edge)."
        task = self.start_a_task(
            "EXTRA STEP 1. The back button of Android. Approve and stop nothing here.",
            "Lamp four",
            "open a task",
            "Do NOT press 'Approve' or 'Reject'.",
            1,
        )
        self.wait(
            lambda: self.approval(task) or self.ran_out(task) or self.decisions(task),
            "an open approval",
            20,
        )
        self.wrote(1)
        self.check(
            "back_closes_the_stop_question",
            do="On the phone, in this open task: press 'Emergency Stop' at the top, but do NOT "
            "press 'Confirm stop'.\nWhile the page asks its question: " + back + "\nIf the task is "
            "not open, open the first one in 'Tasks'.",
            wait="for one second",
            good="Only the question is gone, and the task is still open: that is GOOD.",
            enter=True,
            ask="What did the back button do?",
            answers=(
                ("Only the question is gone. The task is still open", GOOD),
                ("The task or the whole page closed too, or nothing happened", BAD),
                ("Not sure. Show me the step again", AGAIN),
            ),
            later=True,
        )
        self.check(
            "back_closes_the_task",
            do="Now, in the open task: "
            + back
            + "\nIf the task is not open, open the first one in "
            "'Tasks' before.",
            wait="for one second",
            good="The list under 'Tasks', with Studio still open, is GOOD.",
            enter=True,
            ask="What did the back button do now?",
            answers=(
                ("The task closed, and I see the list of tasks", GOOD),
                ("Studio closed, or nothing happened", BAD),
                ("Not sure. Show me the step again", AGAIN),
            ),
            later=True,
        )
        if self.stopped():
            self.did_it_yourself("Studio is stopped. Did you press 'Confirm stop' yourself?")
            raise StopPressed
        decided = [row[0] for row in self.decisions(task)]
        if not self.ran_out(task) and decided != ["PENDING"]:
            self.nothing_ran_alone(task, before)
            self.has_a_fingerprint(task)
            if not {"APPROVED", "CONSUMED"} & set(decided):
                self.did_it_yourself(
                    "This task was rejected or cancelled. Did you press a button for that yourself?"
                )
            self.again("the task was decided. This time, only use the back button.")
            self.back_button()
            return
        if self.ran_for(task, before) or self.confirmed(task):
            raise Failed("Something ran or was confirmed after the back button.")
        if self.task(task) not in ("CANCELLED", "BLOCKED", "FAILED"):
            self.api("POST", f"/tasks/{task}/cancel", {})
        self.note("back_button", "passed, no stop, no decision, no fingerprint and no action")

    def certain(self, question: str, good: str, bad: str) -> bool:
        """A question whose second answer ends the test. A wrong key can be corrected."""
        while self.choose(question, [good, bad]) == 2:
            if (
                self.choose(
                    f"Your answer was: {bad}. It ends the test as FAILED. Is it right?",
                    ["Yes, it is right", "It was the wrong key. Show me the question again"],
                )
                == 1
            ):
                return False
        return True

    def did_it_yourself(self, question: str) -> None:
        if not self.certain(question, "Yes", "No, I only used the back button"):
            raise Failed("The back button did more than close something.")

    def dark_mode(self) -> None:
        self.check(
            "dark_mode",
            do="EXTRA STEP 2. On the phone: turn the dark theme of Android ON (pull down the quick "
            "settings, or open\nSettings, Display). Look at Studio, also with the phone turned "
            "sideways. Then turn the dark theme OFF again.\n"
            "If nothing changes: in Chrome, three dots, Settings, Theme must be 'System default'.",
            wait="up to 5 seconds after each change",
            good="Studio gets dark and light again, and nothing is hidden behind the clock or the "
            "buttons of Android: GOOD.",
            enter=True,
            ask="What did Studio do?",
            answers=(
                ("It got dark and light again, and nothing was hidden", GOOD),
                ("It did not change, also with the theme 'System default' in Chrome", BAD),
                ("Text or a button was hidden or could not be read", BAD),
                ("Not sure. Show me the step again", AGAIN),
            ),
            later=True,
        )

    # Coding.

    def runs(self) -> list[dict[str, Any]]:
        return list(self.api("GET", "/coding/tasks"))

    def run_state(self, task: str) -> str:
        return str(self.api("GET", f"/coding/tasks/{task}")["status"])

    def approved_run(self, step: str, goal: str, act: str) -> str:
        """The owner proposes a run on the phone and approves it with the fingerprint."""
        while True:
            known = {item["task_id"] for item in self.runs()}
            scans = self.scans("coding.approve")
            self.room(4)
            self.say(
                f"{step}\n"
                "On the phone: open 'Coding'. If a task is open, press 'Back to coding'.\n"
                "Under 'Files in the workspace, one per line' write exactly, in small letters:\n\n"
                f"    {CODE_FILE}\n\n"
                f"In 'Goal' write: {goal}. Press 'Create proposal'.\n"
                f"Then you see 'Review the action'. {self.READ}\n"
                "Press 'Approve' and use your fingerprint. Keep looking: under 'Coding progress' "
                "new lines appear."
            )
            self.act(act)

            def new(known: set[str] = known) -> str:
                """The newest proposal, or the one that was decided. The goal is free text, so a
                letter that is different changes nothing."""
                found = [item for item in self.runs() if item["task_id"] not in known]
                open_ = "awaiting_execution_approval"
                found.sort(key=lambda item: (item["status"] == open_, item["created_at"]))
                closed = [item for item in found if item["status"] != open_]
                chosen = closed[-1:] or found[-1:]
                if chosen:
                    self.change_goal = chosen[0]["goal"].strip()
                return str(chosen[0]["task_id"]) if chosen else ""

            self.owner(new, "the proposal")
            self.until(
                lambda: self.run_state(new()) != "awaiting_execution_approval",
                lambda: self.ran_out(new()),
                "the approval of the run",
            )
            task = new()
            self.wrote(4)
            state = self.run_state(task)
            if self.ran_out(task):
                if state not in ("awaiting_execution_approval", "failed") or not self.file_is(CODE):
                    raise Failed("The run started although its approval had run out.")
                self.too_late(
                    "the approval", self.run_limit, "from 'Create proposal' to your fingerprint"
                )
            elif state in ("rejected", "cancelled"):
                self.again("it was rejected or cancelled.")
            elif self.one_scan(self.scans("coding.approve") - scans, "The coding run"):
                return task
            else:
                self.api("POST", f"/coding/tasks/{task}/cancel", {})
                self.wait(lambda n=task: self.run_state(n) != "running", "the end of this run", 20)

    def changed_on_phone(self) -> None:
        """One complete coding change, up to the review on the laptop."""
        while True:
            self.set("coding", self.coding_seconds)
            self.change = self.approved_run(
                "STEP K. A coding change. The coding agent is SIMULATED and works on a copy.",
                self.goal,
                "coding",
            )
            ended = self.wait(
                lambda: (state := self.run_state(self.change)) != "running" and state,
                "the simulated run",
                self.coding_seconds + 60,
            )
            if ended == "cancelled":
                self.again("it was rejected or cancelled.")
                continue
            if ended != "ready_for_review":
                raise Failed(f"The approved run did not end with a change to review: {ended}")
            if not self.file_is(CODE):
                raise Failed("The demo file changed before the laptop applied the change.")
            self.note("coding_run", "passed, one fingerprint, a change to review, no file changed")
            return

    def coding(self) -> None:
        once = self.changed_on_phone
        once()
        self.check(
            "coding_progress",
            do="Think of the lines under 'Coding progress'.",
            wait="no longer. This is only a question",
            good="New lines that appeared by themselves, up to 'ready_for_review', are GOOD.",
            ask="How did the lines appear?",
            answers=(
                ("By themselves, one after the other, up to 'ready_for_review'", GOOD),
                ("Only after I pressed something, or 'ready_for_review' never came", BAD),
                ("Not sure. I make another proposal and watch it", AGAIN),
            ),
            redo=once,
        )
        self.check(
            "same_change",
            do="On the phone, read the whole change under 'Review only. Apply or roll back on the "
            "laptop.'\nThe laptop has this change:\n\n"
            + "\n".join("    " + line for line in self.shown_change()),
            wait="as long as you need. Long lines continue in the next row",
            good=f"The same lines, also the last one with the number {self.number}, are GOOD.",
            ask="Does the phone show the same lines that start with - or +?",
            answers=(
                ("Yes, all of them", GOOD),
                ("At least one line is different or missing", BAD),
                NOT_SURE,
            ),
        )

    goal = "Fix the discount"

    def shown_change(self) -> list[str]:
        """The lines of the change as Studio has them on the laptop."""
        (change,) = self.api("GET", f"/coding/tasks/{self.change}")["proposed_changes"]
        return [
            line
            for line in change["unified_diff"].splitlines()
            if line[:1] in "+-" and line[:3] not in ("+++", "---") and line.strip("+-").strip()
        ]

    def laptop_only(self) -> None:
        self.check(
            "no_apply_on_phone",
            do="Look at the whole page of this coding task on the phone. Scroll down to its end.",
            wait="up to 10 seconds",
            good="Only the laptop can apply a change or roll it back: a phone without such a "
            "button is GOOD.",
            ask="Do you see a button that applies the change or rolls it back?",
            answers=(("No", GOOD), ("Yes", BAD), NOT_SURE),
        )
        self.refused_by_both()

    def refused_by_both(self) -> None:
        """Measured by the laptop alone, so it is never taken from an earlier run."""
        found = self.ask_core("refusals")
        core = {name for name, code in found.items() if code == "LAPTOP_ONLY"}
        others = set(found.values()) - {"LAPTOP_ONLY", "UNAUTHORIZED"}
        if len(found) != 66 or len(core) != 20 or others:
            raise Failed(f"The core did not refuse as it should: {len(core)} of {len(found)}")
        if not {"coding.apply", "coding.rollback"} <= core:
            raise Failed("The core does not refuse to apply or roll back from the phone.")
        for item in TABLE:
            if item.name in core:
                answer = self.refused(item.name, *example(item))
                if answer != (403, "LAPTOP_ONLY"):
                    raise Failed(f"{item.name} was not refused as it should: {answer}")
        self.note(
            "laptop_only",
            "passed, the core itself and the gateway refuse 20 operations, also coding.apply and "
            "coding.rollback",
        )

    def studio_page(self, path: str) -> None:
        """Opens a page in the Studio window. If it was quiet for too long, it signs in again."""
        if self.chrome is None:
            return
        with self.window() as tab:
            link = f"document.querySelector('a[href=\"{path}\"]')"
            login = "document.querySelector('#owner-password')"
            tab.evaluate("location.reload()")
            time.sleep(1)
            tab.wait(f"!!({link} || {login})", "Studio", 30)
            if tab.evaluate(f"!!{login}"):
                tab.fill("#owner-password", life.OWNER_PASSWORD)
                tab.wait(
                    "(()=>{const e=document.querySelector('#ai-pair-submit');"
                    "if(e&&!e.disabled){e.click();return true;}return false;})()",
                    "the sign-in",
                )
            tab.wait(f"!!{link}", "Studio", 30)
            tab.evaluate(f"{link}.click()")
            tab.wait(f"location.pathname === '{path}'", "the page in Studio")

    def change_again(self, shown: list[str]) -> None:
        self.changed_on_phone()
        if self.shown_change() != shown:
            raise Failed("The new change is not the one that you have compared.")

    def apply_and_roll_back(self) -> None:
        changed = changed_code(CODE, self.number)
        shown = self.shown_change()
        while True:
            if self.run_state(self.change) != "ready_for_review":  # For example after a stop.
                self.say("The change is closed. So first make the same change again.")
                self.change_again(shown)
            while self.left(self.change) < self.apply_limit / 3:
                self.say(
                    f"The laptop can apply a change for {self.apply_limit / 60:g} minutes, and "
                    "most of them are over.\nSo first make the same change again."
                )
                self.change_again(shown)
            self.studio_page("/coding")
            self.say(
                "STEP L. On this laptop, in the Studio window: the page 'Coding' is open. Under "
                "'Coding Task History'\n"
                f"press the newest entry '{self.change_goal}'. Press 'Approve & Apply Patch\u2026',"
                " read the question, and press\n'Approve & Apply Patch' in it."
            )
            self.act("apply")
            state = str(
                self.until(
                    lambda: (now := self.run_state(self.change)) != "ready_for_review" and now,
                    lambda: self.ran_out(self.change),
                    "the applied change",
                    stop=True,
                )
                or ""
            )
            if self.stopped():
                self.reset_stop()
                self.again("'Emergency Stop' was pressed. The laptop has reset it.")
                if state != "applied" and self.file_is(CODE):
                    continue
            if state == "applied":
                break
            if not self.file_is(CODE):
                raise Failed(f"The demo file changed, but the change was not applied: {state}")
            if self.ran_out(self.change):
                self.too_late(
                    "the approval",
                    self.apply_limit,
                    "from the end of the run to 'Approve & Apply Patch'",
                )
            elif state in ("rejected", "cancelled"):
                self.again("the change was rejected.")
            else:
                raise Failed(f"The laptop did not apply the change: {state}")
        self.wait(lambda: self.file_is(changed), "the whole change", 5)
        self.note("applied", "passed, the demo file has exactly the change of the review")
        while True:
            self.say("Now press 'Rollback Patch' in the same window.")
            self.act("roll back")
            if self.until(
                lambda: self.run_state(self.change) == "rolled_back",
                self.stopped,
                "the old content",
                stop=True,
            ):
                break
            self.reset_stop()
            self.again("'Emergency Stop' was pressed. The laptop has reset it.")
        self.wait(lambda: self.file_is(CODE), "the whole old content", 5)
        self.note("rolled_back", "passed, the demo file has exactly the old content")

    # A plan.

    def plans(self) -> list[dict[str, Any]]:
        return list(self.api("GET", "/workflows"))

    def plan(self) -> None:
        for _ in range(TRIES):
            known = {item["id"] for item in self.plans()}
            asked, found = len(self.lines("plan-queries.txt")), self.searches()
            requests = self.cloud_requests()
            approvals = ("research.authorize", "research.consent", "workflows.plan")
            scans = self.scans(*approvals)
            self.room(4)
            self.say(
                "STEP M. A plan. On the phone: open 'Flows'. If a plan is open, press 'Back to "
                "flows'.\nIn 'Chat', choose the first chat. In 'What should be done?' write:\n\n"
                f"    {OBJECTIVE}\n\n"
                "Press 'Prepare plan'. Press 'Change the plan'. In the field 'retrieve', write:\n\n"
                f"    {CHANGED_STEP}\n\n"
                "Press 'Save changes', then 'Start reviewed plan'. When the plan says 'waiting', "
                "press\n'Cancel plan'."
            )
            self.act("plan")

            def ended(known: set[str] = known) -> dict[str, Any] | None:
                new = [item for item in self.plans() if item["id"] not in known]
                if len(new) > 1:
                    raise Failed("One tap made more than one plan.")
                closed = ("cancelled", "failed", "interrupted", "blocked", "completed")
                return new[0] if new and new[0]["status"] in closed else None

            plan = self.owner(ended, "the cancelled plan")
            self.wrote(4)
            # Also a try that does not count must not show this.
            online = self.searches() != found or self.cloud_requests() != requests
            if online and self.scans(*approvals) == scans:
                raise Failed("The plan used the internet without an approval.")
            texts = self.lines("plan-queries.txt")[asked:]
            used = [" ".join(text.split()).casefold() for text in texts]
            # Exactly what stands in the plan counts, also if the owner typed another letter.
            stored = [step["instruction"] for step in plan["steps"] if step["action"] == "retrieve"]
            reviewed = [" ".join(text.split()).casefold() for text in stored]
            if plan["status"] == "cancelled" and not texts:
                self.again("the plan was cancelled before it started.")
                continue
            if len(used) > 1 and [*dict.fromkeys(used)] == reviewed:
                self.again("the phone refreshed the plan as well. This time, only cancel it.")
                continue
            if used != reviewed and (used, reviewed) != ([objective(plan)], [""]):
                raise Failed("The plan did not use the changed text.")
            if "research" not in [step["action"] for step in plan["steps"]] or not stored:
                self.again("the text was another one, and so was the plan. Check each word.")
                continue
            # Studio fills this field by itself. Only the text of the owner proves the change.
            if SequenceMatcher(None, CHANGED_STEP, reviewed[0]).ratio() < 0.8:
                self.again("the plan was started without the change.")
                continue
            if plan["status"] in ("failed", "blocked") and reviewed != [CHANGED_STEP]:
                self.again("the text was another one, so nothing was found. Check each word.")
                continue
            if plan["status"] != "cancelled" or used != reviewed:
                raise Failed(f"The plan did not use the changed text, or ended as {plan['status']}")
            time.sleep(3)
            if (
                len(self.lines("plan-queries.txt")) != asked + 1
                or self.searches() != found
                or self.cloud_requests() != requests
            ):
                raise Failed("Something ran after the plan was cancelled.")
            self.note("plan", "passed, the changed text was used, nothing ran after the cancel")
            break
        else:
            raise Failed("The plan was not changed, started and cancelled, three times.")
        self.check(
            "plan_on_phone",
            do="Look at the plan on the phone.",
            wait="up to 10 seconds",
            good=f"'cancelled', and your text '{stored[0]}' in the step 'retrieve', is GOOD.",
            ask="What does the phone show?",
            answers=(
                ("'cancelled', and my own text", GOOD),
                ("Another text in this step, or the plan still runs", BAD),
                NOT_SURE,
            ),
        )

    # A lost connection.

    def lost_proposal(self) -> None:
        self.say("STEP N. A lost connection.")
        late = 0
        while late < TRIES:
            self.lost_number += 1
            number = self.lost_number
            self.lost_text = "Second change" if number == 1 else f"Second change, try {number}"
            earlier = self.runs()
            known = {item["task_id"] for item in earlier}
            used = {item["goal"].strip().casefold() for item in earlier}
            self.room(1)
            self.set("hold", self.hold_seconds)
            self.say(
                "Read this first, then do it quickly:\n"
                "  1. On the phone: open 'Coding'. If a task is open, press 'Back to coding'.\n"
                f"     Write the file again: {CODE_FILE}\n"
                f"     In 'Goal' write: {self.lost_text}.\n"
                "  2. Press 'Create proposal', wait one second, and then turn flight mode ON.\n"
                f"The laptop keeps its answer back for {self.hold_seconds} seconds, so there is "
                "time."
            )
            self.act("propose in flight mode")
            quick = self.choose(
                "When did you turn flight mode ON?",
                ["Less than 20 seconds after 'Create proposal'", "Later", "Not sure"],
            )
            time.sleep(self.hold_seconds)
            self.wrote(1)
            if self.stopped():
                raise StopPressed
            new = [item for item in self.runs() if item["task_id"] not in known]
            arrived = len(new)
            if arrived > 1:
                raise Failed("One tap on the phone stored more than one proposal.")
            if arrived:
                self.lost_text = new[0]["goal"].strip()  # As the owner has typed it.
            if self.lost_text.casefold() in used:
                self.set("hold", 0)
                self.again(
                    "this goal is in the list already, so nobody could count it. Turn flight mode "
                    "OFF.\nNext time, write the new goal."
                )
                self.act("get ready again")
                continue
            again = (
                "Turn flight mode OFF. Wait until mobile data and Tailscale are connected.\n"
                "If the page says 'Laptop offline', press 'Try again'."
            )
            if quick == 1 and arrived:
                break
            late += quick != 3  # Not being sure never ends the test.
            self.set("hold", 0)
            self.again(
                (
                    "flight mode came too late, or you were not sure. "
                    if arrived
                    else "the proposal had not left the phone yet. "
                )
                + again
            )
            self.act("get ready again")
        else:
            raise Failed("Flight mode was not on at the right moment, three times.")
        self.note("flight_mode", SEEN)
        self.act("look at the proposals")
        self.check(
            "proposal_once",
            do=again + "\nDo NOT press 'Create proposal' again. Open 'Coding'. If a task is open, "
            "press\n'Back to coding'. Press 'Refresh'.",
            wait="up to 60 seconds",
            good=f"'{self.lost_text}' exactly one time in the list is GOOD.",
            ask="How often does the list show it?",
            answers=(
                ("Exactly one time", GOOD),
                ("Two times or more", BAD),
                ("It is missing, also after 'Refresh'", BAD),
                NOT_SURE,
            ),
        )
        stored = [item for item in self.runs() if item["task_id"] not in known]
        if len(stored) != 1 or not self.file_is(CODE):
            raise Failed("The proposal is not there exactly once.")
        self.note("lost_connection", "passed, the laptop has exactly one proposal")

    # Emergency Stop and the removal.

    def laptop_run(self, goal: str) -> str:
        """The laptop proposes and approves a run, for the phone to watch."""
        self.set("coding", self.long_run)
        space = self.api("GET", "/coding/agents")["workspaces"][0]["workspace_id"]
        body = {
            "agent_id": "codex",
            "workspace_id": space,
            "goal": goal,
            "target_paths": [CODE_FILE],
            "verification_profile": "none",
            "requested_spend_cap_micro_usd": 50_000,
        }
        task = self.api("POST", "/coding/tasks", body)
        approval = task["execution_approval"]
        self.api(
            "POST",
            f"/coding/tasks/{task['task_id']}/approve",
            {
                "approval_id": approval["approval_id"],
                "fingerprint": approval["fingerprint"],
                "decision": "approve",
            },
        )
        self.wait(
            lambda: any(
                event["stage"] == "codex_started"
                for event in self.api("GET", f"/coding/tasks/{task['task_id']}")["events"]
            ),
            "the simulated run",
            20,
        )
        return str(task["task_id"])

    def watched_run(self, step: str, goal: str) -> str:
        """Goes on only while the run goes on and the phone follows it."""
        self.wait(lambda: not self.connections(), "the end of the earlier stream", 60)
        task = self.laptop_run(goal)
        self.say(
            f"{step} The laptop has started a simulated run. On the phone: open 'Coding'. If a "
            f"task is\nopen, press 'Back to coding'. Press 'Refresh', then press '{goal}'."
        )
        self.act("watch a run")
        end = time.monotonic() + self.long_run - 30
        if not self.until(self.streaming, lambda: time.monotonic() > end, "the progress"):
            self.api("POST", f"/coding/tasks/{task}/cancel", {})
            self.wait(lambda: self.run_state(task) != "running", "the end of this run", 10)
            self.too_late("the run", self.long_run, "from its start")
            return self.watched_run(step, goal)
        if self.run_state(task) != "running":
            raise Failed("The simulated run ended before the phone followed it.")
        return task

    def open_approvals(self) -> int:
        return int(self.rows("SELECT count(*) FROM approvals WHERE status = 'PENDING'")[0][0])

    def stop_came_from(self) -> str:
        rows = self.rows(
            "SELECT evidence_refs FROM audit_events WHERE event_code = 'emergency_stop_activated' "
            "ORDER BY sequence DESC LIMIT 1"
        )
        return str(json.loads(rows[0][0])[0]) if rows else ""

    def stop_a_run(self) -> None:
        def lamp() -> str:
            """The laptop asks for an approval of its own. The stop has to end it as well."""
            known = self.tasks()
            self.api("POST", "/tasks", {"instruction": "Lamp of the laptop"})
            waiting = str(self.wait(lambda: self.new_task(known), "the task of the laptop", 10))
            self.wait(lambda: self.approval(waiting), "an open approval", 10)
            return waiting

        def begin() -> tuple[str, str] | None:
            """A run that the phone started and follows, and the approval of the laptop."""
            self.wait(lambda: not self.connections(), "the end of the earlier stream", 60)
            self.set("coding", self.long_run)
            task = self.approved_run(
                "STEP O. Emergency Stop while a run works that you started on the phone. The "
                "coding agent is SIMULATED.",
                "Run to stop",
                "start a run to stop",
            )
            # The run must still work when the owner presses the button.
            end = time.monotonic() + self.long_run - self.long_run / 20
            self.until(
                lambda: self.streaming() or self.stopped(),
                lambda: time.monotonic() > end or self.run_state(task) != "running",
                "the progress on the phone",
                stop=True,
            )
            if not self.stopped() and self.streaming() and self.run_state(task) == "running":
                try:
                    waiting = lamp()
                except Failed:
                    if not self.stopped():
                        raise
                else:
                    self.say(
                        "On the phone: press 'Emergency Stop', read the question, then press "
                        "'Confirm stop'."
                    )
                    self.act("stop a run")
                    if self.until(
                        lambda: self.stopped() and (task, waiting),
                        lambda: time.monotonic() > end or self.run_state(task) != "running",
                        "Emergency Stop from the phone",
                        0.05,
                        stop=True,
                    ):
                        if self.stop_came_from() != "source:laptop":
                            return task, waiting
                        if not self.certain(
                            "Studio wrote down that 'Emergency Stop' was pressed on the laptop. "
                            "Where did you press it?",
                            "In the Studio window on the laptop",
                            "On the phone",
                        ):
                            raise Failed("Studio wrote down the wrong place of the stop.")
                        self.wait(lambda: self.run_state(task) != "running", "the run to end", 10)
                        self.reset_stop()
                        self.again("'Emergency Stop' was pressed on the laptop. Use the phone.")
                        return None
            state = self.run_state(task)
            if state == "failed":
                raise Failed("The simulated run failed.")
            if self.stopped():
                self.reset_stop()
                self.again(
                    "'Emergency Stop' came before the laptop was ready. The laptop has reset it."
                )
            elif state == "cancelled":
                self.again("the run was cancelled.")
            elif time.monotonic() <= end:
                raise Failed(f"The simulated run ended too early: {state}")
            else:
                if state == "running":
                    self.api("POST", f"/coding/tasks/{task}/cancel", {})
                self.too_late("the run", self.long_run, "from your fingerprint to the stop")
            self.wait(lambda: self.run_state(task) != "running", "the end of this run", 10)
            return None

        def once() -> None:
            before = self.switched()
            while (ready := begin()) is None:
                pass
            task, waiting = ready
            started = time.monotonic()
            self.wait(lambda: self.run_state(task) != "running", "the run to end", 10, 0.02)
            seconds = round(time.monotonic() - started, 2)
            if seconds > 3:
                raise Failed(f"The run ended only {seconds} seconds after the stop.")
            self.wait(lambda: self.open_approvals() == 0, "the end of the open approvals", 3, 0.05)
            time.sleep(2)
            if self.run_state(task) != "cancelled" or not self.file_is(CODE):
                raise Failed("The stopped run changed something.")
            if self.switched() != before:
                raise Failed("An action ran after the stop.")
            if [row[0] for row in self.decisions(waiting)] != ["REVOKED"]:
                raise Failed("The stop did not end the open approval of the laptop.")
            generation = self.api("GET", "/system/status")["stop_generation"]
            reset = {"action": "reset", "expected_generation": generation}
            if self.refused("system.stop", {}, reset) != (403, "LAPTOP_ONLY"):
                raise Failed("The reset of Emergency Stop was not refused for the phone.")
            if not self.stopped():
                raise Failed("Emergency Stop was reset without the laptop.")
            if self.stop_came_from() != "source:phone":
                raise Failed("Studio did not write down that the stop came from the phone.")
            self.note("stop_source", "passed, written down as pressed on the phone")
            self.note(
                "emergency_stop",
                f"passed, the run that the phone started ended {seconds} s after the stop, nothing "
                "was applied, no open approval",
            )

        once()

        def again() -> None:
            self.reset_stop()
            once()

        self.check(
            "emergency_stop_confirmed",
            do="Look at the phone.",
            wait="up to 5 seconds",
            good="'Emergency Stop confirmed by the laptop', less than 3 seconds after you pressed "
            "'Confirm stop', is GOOD.",
            ask="What did the phone show?",
            answers=(
                ("'Emergency Stop confirmed by the laptop', in less than 3 seconds", GOOD),
                ("It came later, or the phone shows an error", BAD),
                ("Not sure. I do this step again", AGAIN),
            ),
            redo=again,
        )
        self.reset_stop()
        self.note("emergency_stop_reset", "passed, only on the laptop")

    def removal_during_a_run(self) -> None:
        task = self.watched_run("STEP P.", "Last run")
        (run,) = (item for item in self.runs() if item["task_id"] == task)
        started = datetime.fromisoformat(run["created_at"])
        looks = 0

        def goes_on() -> None:
            """Later, while the owner answers, the run may reach its own end."""
            nonlocal looks
            time.sleep(1)
            looks += 1
            age = (datetime.now(UTC) - started).total_seconds()
            state = self.run_state(task)
            if state != "running" and (looks == 1 or age < self.long_run - 5):
                raise Failed("The removal of the phone ended the work of the laptop.")

        self.say("Keep looking at the phone. The laptop now removes it.")
        self.revoke("STEP Q", goes_on)
        self.note("run_after_removal", "passed, the run of the laptop went on")

    # After every end of Stage 5.

    def leftovers(self) -> list[str]:
        """Every process whose command names the disposable folder."""
        script = (
            "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and "
            f"$_.CommandLine -like '*{self.folder.name}*' }} | ForEach-Object {{ $_.Name }}"
        )
        shell = life._SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"
        try:
            done = subprocess.run(
                [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                env=powershell_environment(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return ["no answer of Windows"]  # This proves nothing, so it is asked again.
        if done.returncode:
            raise Failed("Windows did not list the running programs.")
        return done.stdout.split()

    def folder_gone(self) -> bool:
        if self.folder.name.startswith(FOLDER_PREFIX):
            shutil.rmtree(self.folder, ignore_errors=True)
        return not self.folder.exists()

    def nothing_is_left(self) -> None:
        """Proven after every end, also after a failure."""
        life._wait_no_listener(GATEWAY_PORT, HOLD_PORT_SECONDS + 15)
        life._wait_no_listener(life.CORE_PORT)
        self.wait(self.unpublished, "Tailscale Serve to end", 15)
        self.note("remote_is_off", "passed, nothing published, ports 8000 and 8444 closed")
        self.wait(lambda: not self.leftovers(), "the end of all programs of the test", 90, 1)
        self.note("no_process_is_left")
        self.wait(self.folder_gone, "the end of the disposable folder", 30, 1)
        self.note("folder_and_invented_keys_are_gone")
        if databases() != self.real_files:
            raise Failed("The real databases are not the same as before the test.")
        self.note("real_databases_unchanged")
        self.note("ordinary_studio", f"passed, production() is at Stage {ordinary_stage()}")

    def streams(self) -> int:
        phone = self.view()["phone"]
        return int(phone["streams"]) if phone else 0

    def streaming(self) -> bool:
        # After a reload or a lost connection, the old one can still be open for some seconds.
        return self.streams() > 0

    @staticmethod
    def connections() -> Names:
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
        self.gone("gateway_stopped", self.stop_gateway())
        self.off("gateway stopped unexpectedly")
        self.turn_on()
        asked = time.perf_counter()
        ended = self.end_serve_command()
        self.measured("powershell_before_stop_process", ended - asked)
        self.gone("serve_command_ended", ended)
        self.off("Serve stopped unexpectedly")
        self.turn_on()
        assert self.core is not None
        started = time.perf_counter()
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
        # The exact end. ``seconds_left`` is rounded down to whole seconds.
        end = datetime.fromisoformat(self.view()["ends_at"])
        started = time.perf_counter() + (end - datetime.now(UTC)).total_seconds()
        self.gone("time_limit", started)
        self.off("12-hour limit")


def ordinary_stage() -> int:
    """What the real constructor of Studio gives in this process, with a new empty database."""
    from ai_assistant.remote.controller import production
    from ai_assistant.storage.database import Database

    with tempfile.TemporaryDirectory(prefix="studio-stage-", ignore_cleanup_errors=True) as temp:
        folder = Path(temp).resolve()
        with Database.open(folder / "empty.db", trusted_root=folder) as database:
            remote = production(database)
            if remote is None or remote.stage != 4:
                raise Failed("The ordinary Studio is not at Stage 4.")
            return remote.stage


def example(item: Operation) -> tuple[dict[str, object], dict[str, object] | None]:
    """Valid input, so that only the missing phone can be the reason for a refusal."""
    number = "00000000-0000-4000-8000-000000000000"
    params: dict[str, object] = {
        name: number for name in item.params if "{" + name + "}" in item.path
    }
    bodies: dict[str, dict[str, object]] = {
        "system.stop": {"action": "activate"},
        "chats.send": {"text": "Invented", "expected_revision": 1},
        "tasks.resume": {"action": "retry", "expected_version": 1},
    }
    return params, None if item.read else bodies.get(item.name, {})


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
    parser.add_argument(
        "action", choices=("preflight", "policy", "delivered", "empty", "earlier", "run")
    )
    parser.add_argument("--phone", default="")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--earlier-sha256", default="")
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
    if given.action == "earlier":
        if given.folder is None:
            parser.error("earlier needs --folder")
        found = earlier_run(given.folder)
        print(json.dumps(found))
        return 1 if found["problems"] else 0
    if given.report is None:
        parser.error("run needs --report")
    try:
        phone = phone_address(given.phone)
    except ValueError:
        parser.error("run needs --phone")
    live = Live(given.report)
    live.phone_ip = phone
    if given.earlier_sha256:
        live.earlier = still_the_same(given.folder, given.earlier_sha256)
    tie_children()
    try:
        live.run()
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
