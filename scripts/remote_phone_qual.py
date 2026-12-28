"""The checks and the live phone test behind Start-RemotePhoneTest.ps1 (Phase 4, Stages 2 to 4).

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
import re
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
from collections import Counter
from collections.abc import Callable
from ctypes import wintypes
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import remote_lifecycle_qual as life  # noqa: E402
from remote_phone_core import CLOUD_TEXT, CODING_GOAL  # noqa: E402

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
STAGES = (2, 3, 4)  # The stages that this script has steps for.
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


Names = set[str]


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
        port_problem(),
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


# The short run: the stream and the screen lock of an earlier real run.

PARTS = {
    "gateway_manifest": "The manifest of the installed gateway",
    "phone_page": "The phone page",
    "remote": "src/ai_assistant/remote",
    "gateway": "src/ai_assistant/gateway",
    "policy_form": "The form of the network policy",
}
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


def _earlier(content: dict[str, Any]) -> tuple[list[str], list[str]]:
    """What was compared, and every reason why this result cannot be used."""
    problems = []
    if content.get("dry_run") is not False:
        return [], ["It is a dry run."]
    live, gateway = content["live"], content["gateway"]
    if live.get("stage") != 2 or ENABLED_STAGE != 2:
        problems.append("Only a test of Stage 2 has the stream and the screen lock.")
    stream = re.fullmatch(r"passed, open for (\d+) s", str(live.get("stream")))
    if stream is None or live.get("stream_counted") != SEEN:
        problems.append("It has no passed stream of its own.")
    elif int(stream[1]) < STREAM_SECONDS:
        problems.append(f"Its stream was shorter than {STREAM_SECONDS} seconds.")
    if live.get("screen_lock") != SEEN:
        problems.append("It has no passed screen lock of its own.")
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
        return [
            manifest,
            *(f"{text}: the same digest" for part, text in PARTS.items() if "manifest" not in part),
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
    """The newest result whose stream and screen lock still count, or why there is none."""
    reasons = []
    for file in sorted(folder.glob("phone-test-*.json"), reverse=True):
        if not re.fullmatch(r"phone-test-\d{8}-\d{6}\.json", file.name):
            continue  # A dry run, or a later end part.
        try:
            raw = file.read_bytes()
            content = json.loads(raw)
            compared, problems = _earlier(content)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            compared, problems = [], ["It does not hold enough to prove anything."]
        if not problems:
            return {
                "file": file.name,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "stream_seconds": int(content["live"]["stream"].split()[3]),
                "compared": compared,
                "problems": [],
            }
        reasons.append(f"{file.name}: {' '.join(problems)}")
    return {
        "file": "",
        "sha256": "",
        "compared": [],
        "problems": reasons or ["There is no earlier run."],
    }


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
    ) -> None:
        """One step and one question. Only a clear bad answer ends the test, and a wrong key can be
        corrected once. ``redo`` prepares the step again, if looking again is not enough. A page at
        another ``address`` and a bad sight with an ``excuse`` prove nothing: the step repeats."""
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
                    kind = self.sure(text, address, corrected)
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
            raise Failed(f"The owner's answer to {name} was: {text}")

    def sure(self, text: str, address: str, corrected: bool) -> str:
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
            question = f"Your answer was: {text}. It ends the test as FAILED. Is it right?"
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

    def gone(self, name: str, started: float, limit: float = 2.0) -> None:
        def empty() -> bool:
            try:
                return not self.published()
            except ServeError:
                return False  # No answer proves nothing. It is asked again, within the same limit.

        self.wait(empty, f"{name}: Serve still exists", 15, 0.02)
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
        self.check(
            "off_on_phone",
            do="LAST STEP. On the phone: close Chrome completely (remove it from the recent apps)."
            f"\nOpen Chrome again and open https://{PHONE_HOST}",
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
        if self.earlier is None:
            self.long_steps()
        else:
            self.results["earlier_run"] = self.earlier
            for name in ("stream", "stream_counted", "screen_lock"):
                self.note(name, f"TAKEN FROM {self.earlier['file']}")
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
        self.removed()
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
                raise Failed(f"Studio refused {method} {path}: {status}")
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
        generation = self.api("GET", "/system/status")["stop_generation"]
        self.api(
            "POST",
            "/system/emergency-stop",
            {"action": "reset", "expected_generation": generation},
        )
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
        # The exact end. ``seconds_left`` is rounded down to whole seconds.
        end = datetime.fromisoformat(self.view()["ends_at"])
        started = time.monotonic() + (end - datetime.now(UTC)).total_seconds()
        self.gone("time_limit", started)
        self.off("12-hour limit")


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
