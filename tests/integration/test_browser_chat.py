"""Real Chromium CHAT-03 acceptance using an isolated profile and loopback listener."""

import json
import os
import socket
import subprocess
import sys
from base64 import urlsafe_b64encode
from collections.abc import Callable
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import httpx
import pytest
from websockets.sync.client import ClientConnection, connect

BASE = "http://127.0.0.1:8000"
NATIVE = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
_CLI = [sys.executable, "-I", "-B", "-m", "ai_assistant.api"]
_ISOLATED_SERVE = """
import runpy
import sys
from pathlib import Path

from ai_assistant.api import listener

bind = listener._bind_listener
def isolated(host, _port):
    sock = bind(host, 0)
    Path("fixture-port").write_text(str(sock.getsockname()[1]), encoding="ascii")
    return sock
listener._bind_listener = isolated
run = listener._Server.run
def start(server, sockets=None):
    server.config.headers.append(("X-Pairing-Fixture", "isolated"))
    return run(server, sockets=sockets)
listener._Server.run = start
sys.argv = ["api", "serve"]
runpy.run_module("ai_assistant.api", run_name="__main__")
"""
_ISOLATED_PAIR = """
import http.client
import socket
import sys

from ai_assistant.api import __main__ as entry

port = int(sys.argv[1])
def connection(host, *, timeout):
    client = http.client.HTTPConnection(host, timeout=timeout)
    def connect(_, *args):
        return socket.create_connection(("127.0.0.1", port), *args)
    client._create_connection = connect
    return client

entry.HTTPConnection = connection
sys.argv[1:] = ["pair"]
raise SystemExit(entry.main())
"""


def _wait[T](operation: Callable[[], T | None], label: str, *, timeout: int = 15) -> T:
    expires = monotonic() + timeout
    while monotonic() < expires:
        try:
            result = operation()
        except (httpx.TransportError, FileNotFoundError):
            result = None
        if result is not None:
            return result
        sleep(0.1)
    pytest.fail(f"Offline browser fixture timed out waiting for {label}.")


class Browser:
    def __init__(self, connection: ClientConnection) -> None:
        self.connection = connection
        self.sequence = 0

    def command(self, method: str, **params: object) -> dict[str, Any]:
        self.sequence += 1
        self.connection.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        while True:
            message = json.loads(self.connection.recv(timeout=10))
            if message.get("id") == self.sequence:
                assert "error" not in message, method
                return dict(message["result"])

    def evaluate(self, expression: str) -> Any:
        result = self.command(
            "Runtime.evaluate",
            expression=expression,
            awaitPromise=True,
            returnByValue=True,
        )
        assert "exceptionDetails" not in result, result["result"].get("description")
        return result["result"].get("value")


def test_chat03_real_browser_pairing_plaintext_csp_and_cross_origin(tmp_path: Path) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Real browser fixture requires the local listener and an isolated profile.")
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    if not chrome.is_file():
        pytest.skip("Installed Chromium browser is unavailable.")
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 8000))
        except OSError:
            use_alternate_port = True
        else:
            use_alternate_port = False
    environment = {
        "SystemRoot": os.environ["SystemRoot"],
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }
    profile = tmp_path / "chromium"
    fixture = {
        **environment,
        "APP_ENV": "test",
        "DATABASE_URL": ":memory:",
        "LOCAL_API_TOKEN": NATIVE,
        "DEFAULT_MODEL_PROVIDER": "mock",
    }
    listener = (
        [sys.executable, "-I", "-B", "-c", _ISOLATED_SERVE]
        if use_alternate_port
        else [*_CLI, "serve"]
    )
    server = subprocess.Popen(
        listener,
        cwd=tmp_path,
        env=fixture,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    browser = None
    try:
        port = "8000"
        if use_alternate_port:
            port = _wait(
                lambda: (tmp_path / "fixture-port").read_text(encoding="ascii") or None,
                "isolated listener port",
                timeout=30,
            )
        local_url = "http://127.0.0.1:" + port
        with httpx.Client(trust_env=False, timeout=2) as http:

            def healthy() -> bool | None:
                assert server.poll() is None, "Isolated listener exited before startup."
                reply = http.get(local_url + "/health", headers={"Host": "127.0.0.1:8000"})
                return True if reply.json() == {"status": "ok"} else None

            _wait(healthy, "fixture listener", timeout=30)
            pair = (
                [sys.executable, "-I", "-B", "-c", _ISOLATED_PAIR, port]
                if use_alternate_port
                else [*_CLI, "pair"]
            )
            native = subprocess.run(
                pair,
                cwd=tmp_path,
                env={**environment, "LOCAL_API_TOKEN": NATIVE, "DATABASE_URL": ":memory:"},
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            assert native.returncode == 0, native.stderr
            code = native.stdout.strip()
            assert len(code) == 22
            resolver = "MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1"
            if use_alternate_port:
                # Preserve the browser origin and Host header while connecting only to the fixture.
                resolver = (
                    f"MAP 127.0.0.1:8000 127.0.0.1:{port}, "
                    f"MAP localhost:8000 127.0.0.1:{port}, MAP * ~NOTFOUND"
                )
            browser = subprocess.Popen(
                [
                    str(chrome),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-sync",
                    "--no-proxy-server",
                    "--disable-default-apps",
                    "--disable-extensions",
                    "--host-resolver-rules=" + resolver,
                    "--remote-debugging-address=127.0.0.1",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                cwd=tmp_path,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            port_file = profile / "DevToolsActivePort"

            def debug_port() -> str | None:
                assert browser is not None and browser.poll() is None, "Chromium exited."
                return port_file.read_text(encoding="utf-8").splitlines()[0]

            port = _wait(debug_port, "Chromium debugging")
            targets = http.get(f"http://127.0.0.1:{port}/json/list").json()
            target = next(
                entry["webSocketDebuggerUrl"] for entry in targets if entry["type"] == "page"
            )
            assert target.startswith(f"ws://127.0.0.1:{port}/")
            with connect(target, proxy=None, open_timeout=5) as connection:
                _exercise(Browser(connection), code, use_alternate_port=use_alternate_port)
                # Chromium closes the debugger before acknowledging Browser.close.
                connection.send(json.dumps({"id": 1000000, "method": "Browser.close"}))
            browser.wait(timeout=10)
    finally:
        for process in (browser, server):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def _exercise(browser: Browser, code: str, *, use_alternate_port: bool) -> None:
    navigation = browser.command("Page.navigate", url=BASE)
    assert not navigation.get("errorText"), navigation
    _wait(
        lambda: (
            browser.evaluate(
                "document.readyState === 'complete' && document.querySelector('#code') !== null"
            )
            or None
        ),
        "pairing form",
    )
    if use_alternate_port:
        assert browser.evaluate(
            "fetch('/health').then(r => r.headers.get('x-pairing-fixture') === 'isolated')"
        ), "Chromium did not reach the disposable listener."
    browser.evaluate(
        f"document.querySelector('#code').value={json.dumps(code)};"
        "document.querySelector('#pair-form').requestSubmit(); true"
    )

    def paired() -> bool | None:
        state = browser.evaluate(
            "({enabled: !document.querySelector('#new-chat').disabled,"
            "notice: document.querySelector('#notice').textContent})"
        )
        assert state["enabled"] or state["notice"] in {"", "Pairing…"}, state["notice"]
        return True if state["enabled"] else None

    _wait(paired, "owner session")
    browser.evaluate("document.querySelector('#new-chat').click(); true")
    _wait(
        lambda: browser.evaluate("!document.querySelector('#send')?.disabled") or None,
        "conversation",
    )
    payload = "<img src=/health onerror=window.p104Injected=true> literal"
    browser.evaluate(
        f"document.querySelector('#message').value={json.dumps(payload)};"
        "document.querySelector('#composer').requestSubmit(); true"
    )
    _wait(
        lambda: (
            browser.evaluate(
                "document.querySelector('#transcript').textContent"
                ".includes('Offline fixture reply.')"
            )
            or None
        ),
        "streamed reply",
    )
    assert browser.evaluate(
        "document.querySelector('#transcript').textContent.includes("
        + json.dumps(payload)
        + ") && !document.querySelector('#transcript img') && !window.p104Injected"
    )
    assert browser.evaluate(
        "localStorage.length === 0 && sessionStorage.length === 0 && document.cookie === ''"
    )
    assert browser.evaluate(
        "new Promise(resolve => { const iframe = document.createElement('iframe');"
        "iframe.src='/'; document.body.append(iframe);"
        "setTimeout(() => resolve(iframe.contentDocument === null), 500); })"
    )
    browser.command("Page.navigate", url="http://localhost:8000/")
    _wait(
        lambda: (
            browser.evaluate(
                "location.hostname === 'localhost' && document.readyState === 'complete'"
            )
            or None
        ),
        "alternate origin",
    )
    assert browser.evaluate(
        "document.querySelector('#pair-form').hidden && "
        "!document.querySelector('#canonical-origin').hidden && "
        "document.querySelector('#canonical-origin a').href === " + json.dumps(BASE + "/")
    )
    assert browser.evaluate(
        f"fetch('{BASE}/api/v1/auth/session',"
        "{method:'POST',headers:{'Content-Type':'application/json',"
        "'X-Assistant-Client':'local-chat'},body:'{}'}).then(() => false, () => true)"
    )
