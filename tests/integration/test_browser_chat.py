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


def _wait[T](operation: Callable[[], T | None], label: str) -> T:
    expires = monotonic() + 15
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
            pytest.fail("Port 8000 is unavailable for the isolated fixture.")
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
    server = subprocess.Popen(
        [sys.executable, "-I", "-B", "-m", "ai_assistant.api", "serve"],
        cwd=tmp_path,
        env=fixture,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    browser = None
    try:
        with httpx.Client(trust_env=False, timeout=2) as http:

            def healthy() -> bool | None:
                assert server.poll() is None, "Isolated listener exited before startup."
                return True if http.get(BASE + "/health").json() == {"status": "ok"} else None

            _wait(healthy, "fixture listener")
            native = http.post(
                BASE + "/api/v1/auth/pairings",
                json={},
                headers={"Authorization": "Bearer " + NATIVE},
            )
            assert native.status_code == 201
            code = native.json()["code"]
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
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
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
                _exercise(Browser(connection), code)
                # Chromium closes the debugger before acknowledging Browser.close.
                connection.send(json.dumps({"id": 1000000, "method": "Browser.close"}))
            browser.wait(timeout=10)
    finally:
        for process in (browser, server):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def _exercise(browser: Browser, code: str) -> None:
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
    _wait(lambda: browser.evaluate("location.hostname === 'localhost'") or None, "alternate origin")
    assert browser.evaluate(
        f"fetch('{BASE}/api/v1/auth/session',"
        "{method:'POST',headers:{'Content-Type':'application/json',"
        "'X-Assistant-Client':'local-chat'},body:'{}'}).then(() => false, () => true)"
    )
