"""Test-only identity, devices, publishing and handlers for the remote gateway tests.

REAL here: Windows pipes, processes, ports and clocks. SIMULATED here: the service account (the
owner's own SID is used instead), the network block and publishing.
"""

import asyncio
import http.client
import json
import socket
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from threading import Lock

import h11

from ai_assistant.remote import host
from ai_assistant.remote.clock import Period
from ai_assistant.remote.constants import DONE_FIXES, PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.controller import RemoteController
from ai_assistant.remote.identity import Call, Claim, Device
from ai_assistant.remote.permissions import TABLE
from ai_assistant.remote.phones import Phones
from ai_assistant.remote.serve import ServeError
from ai_assistant.remote.winpipe import current_user_sid

PHONE = ThreadPoolExecutor(32, "test-phone")
ALL_FIXES = frozenset({"C1", "C2", "C3", "C4"})
SESSION = "s" * 43
LOGIN = "owner@example.com"
ID = "00000000-0000-4000-8000-000000000001"
SCRIPT = Path(__file__).with_name("remote_gateway_process.py")
PAGE = Path(tempfile.mkdtemp(prefix="studio-test-page-"))
(PAGE / "index.html").write_text("<!doctype html><title>Test page</title>", encoding="ascii")
(PAGE / "main-TEST.js").write_text("// test", encoding="ascii")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class TestDevices:
    """One device: the session cookie signs in, the signature alone allows Emergency Stop."""

    __test__ = False

    def __init__(self) -> None:
        self.enabled = True
        self.ended = self.revoked = self.flushed = 0

    def authenticate(self, call: Call, *, stop_only: bool, signed: bool) -> Device | None:
        known = call.credentials.get("signature") == "device-key"
        if not self.enabled or not known:
            return None
        return Device(1) if stop_only or call.credentials.get("session") == SESSION else None

    def active(self, device: Device) -> bool:
        return self.enabled

    def end_sessions(self) -> None:
        self.ended += 1

    def flush(self) -> None:
        self.flushed += 1

    def revoke_all(self) -> None:
        self.enabled = False
        self.revoked += 1


class TestConfirmations:
    """Each token is given for one exact claim, works once and can expire."""

    __test__ = False

    def __init__(self) -> None:
        self._given: dict[str, Claim] = {}
        self._lock = Lock()

    def give(self, token: str, claim: Claim) -> None:
        self._given[token] = claim

    def expire(self, token: str) -> None:
        self._given.pop(token)

    def redeem(self, token: str, claim: Claim) -> bool:
        with self._lock:
            if self._given.get(token) != claim:
                return False
            del self._given[token]
            return True

    def settle(self, token: str, claim: Claim, result: object) -> None:
        return None


class TestService:
    """Starts a real process in place of the Windows service."""

    __test__ = False

    def __init__(self, port: int, **options: object) -> None:
        self.options = {
            "port": port,
            "owner_sid": current_user_sid(),
            "stage": 1,
            "fixes": sorted(DONE_FIXES),
            "real_probe": False,
            "hold": 30.0,
            "web": str(PAGE),
            "many": False,
            "follow": True,  # Stop when the test closes the input.
            "packages": str(Path(h11.__file__).parents[1]),
            **options,
        }
        self.process: subprocess.Popen[bytes] | None = None
        self.present = True
        self.fake_pid: int | None = None
        self.starts = 0
        self.log: list[str] = []

    def installed(self) -> bool:
        return self.present

    def pid(self) -> int | None:
        if self.fake_pid is not None:
            return self.fake_pid
        running = self.process is not None and self.process.poll() is None
        return self.process.pid if self.process is not None and running else None

    def start(self, pipe: str) -> None:
        self.log.append("start")
        self.starts += 1
        # The virtual environment's python.exe starts a second process, so use the base one.
        self.process = subprocess.Popen(
            [sys._base_executable, "-I", str(SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps({**self.options, "pipe": pipe}).encode() + b"\n")
        self.process.stdin.flush()

    def stop(self) -> bool:
        self.log.append("stop")
        if self.process is not None:
            assert self.process.stdin is not None
            try:
                self.process.stdin.close()
            except OSError:
                pass
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        return True


class TestServe:
    __test__ = False
    publishes = True
    login = LOGIN

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.works = True
        self.on = False
        self.found: str | None = None
        self.trouble: str | None = None

    def clear(self) -> str | None:
        self.log.append("clear")
        if not self.works:
            raise ServeError("SERVE_NOT_CONFIRMED")
        found, self.found = self.found, None
        return found

    def running(self) -> bool:
        return self.on

    def problem(self) -> str | None:
        return self.trouble

    def enable(self, port: int) -> None:
        self.log.append("enable")
        self.on = True

    def disable(self) -> bool:
        self.log.append("disable")
        if self.works:
            self.on = False
        return self.works


class Clock:
    """Moves both the sleep-counting clock and the wall clock."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class Rig:
    """``phones=True`` uses the production phone store in memory; a path uses a file next to it."""

    def __init__(
        self,
        *,
        stage: int = 1,
        fixes: frozenset[str] = DONE_FIXES,
        phones: Path | bool = False,
        serve=None,
        port: int = 0,
        **options,
    ) -> None:
        self.port = port or free_port()
        self.service = TestService(self.port, stage=stage, fixes=sorted(fixes), **options)
        self.log = self.service.log
        self.serve = serve or TestServe(self.log)
        self.devices = TestDevices()
        self.confirmations = TestConfirmations()
        self.clock = Clock()
        self.events: list[tuple[str, int]] = []
        self.calls: list[tuple[str, object]] = []
        self.principals: list[object] = []
        self.handlers = {item.name: self._stub for item in TABLE}
        self.phones = (
            Phones(None if phones is True else phones, self._record, clock=self.clock)
            if phones
            else None
        )
        self.controller = RemoteController(
            audit=self._record,
            service=self.service,
            serve=self.serve,
            devices=None if self.phones else self.devices,
            phones=self.phones,
            confirmations=self.confirmations,
            handlers=self.handlers | _production_handlers(),
            stage=stage,
            fixes=fixes,
            port=self.port,
            client_sid=current_user_sid(),
            period=lambda: Period(12 * 3600, elapsed=self.clock, wall=self.clock),
            listeners=self._listeners,
        )
        self.set_cookie: str | None = None
        self.foreign: list[tuple[str, int]] = []

    def _record(self, event: str, count: int) -> None:
        self.events.append((event, count))

    def _listeners(self, port: int) -> list[tuple[str, int]]:
        return self.foreign or host.listeners(port)

    async def _stub(self, principal, admitted):
        self.principals.append(principal)
        self.calls.append((admitted.operation.name, admitted.body))
        return b'{"stub":true}'

    async def on(self) -> None:
        await self.controller.start()
        await self.controller.turn_on()

    def request(self, method: str, path: str, body: object = None, **headers: str):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            values = {
                "Host": PHONE_HOST,
                "Origin": PHONE_ORIGIN,
                "Tailscale-User-Login": LOGIN,
                **headers,
            }
            values = {name: value for name, value in values.items() if value}
            content = None
            if body is not None:
                content = body if isinstance(body, bytes) else json.dumps(body).encode()
                values.setdefault("Content-Type", "application/json")
            connection.request(method, path, content, values)
            response = connection.getresponse()
            self.set_cookie = response.getheader("Set-Cookie")
            return response.status, json.loads(response.read() or b"null")
        finally:
            connection.close()

    async def http(self, method: str, path: str, body: object = None, **headers: str):
        return await asyncio.get_running_loop().run_in_executor(
            PHONE, partial(self.request, method, path, body, **headers)
        )

    async def op(self, name: str, *, params=None, body=None, **headers: str):
        return await self.http(
            "POST", f"/v1/op/{name}", {"params": params or {}, "body": body}, **SIGNED | headers
        )

    async def until(self, state: str, seconds: float = 10) -> None:
        async with asyncio.timeout(seconds):
            while self.controller._state != state:
                await asyncio.sleep(0.02)
            if state != "starting":
                async with self.controller._lock:
                    pass  # The change is complete, including its audit entry.


SIGNED = {
    "Cookie": f"__Host-studio-remote={SESSION}",
    "X-Studio-Signature": "device-key",
    "Idempotency-Key": "k",
}


def _production_handlers():
    from ai_assistant.remote.link import HANDLERS

    return dict(HANDLERS)


def sample(operation) -> tuple[dict[str, object], dict[str, object] | None]:
    """Valid parameters and body for a row, including its special conditions."""
    params = {name: ID for name, kind in operation.params.items() if "{" + name in operation.path}
    if operation.read:
        return params, None
    body: dict[str, object] = {}
    if operation.name == "system.stop":
        body = {"action": "activate"}
    if operation.name == "tasks.resume":
        body = {"action": "retry", "expected_version": 1}
    if operation.name == "chats.send":
        body = {"text": "hello", "expected_revision": 1, "consent_id": ID}
    return params, body


@asynccontextmanager
async def rig(**options) -> AsyncIterator[Rig]:
    item = Rig(**options)
    try:
        yield item
    finally:
        await item.controller.shutdown()
        item.service.stop()
