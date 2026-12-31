"""Real Chromium CHAT-03 and composer E2E acceptance using an isolated profile."""

import json
import os
import subprocess
import sys
from base64 import urlsafe_b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import httpx
import pytest
from fixture_process import FixtureProcess, run_fixture
from websockets.sync.client import ClientConnection, connect

from ai_assistant.coding import tokenizer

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
sys.argv = ["api", "serve", "--shutdown-on-stdin", "--ui-frontend", "legacy"]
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
_CONTROLLED_SERVE = """
import os
import runpy
import sys
import time
from pathlib import Path

from ai_assistant.api import app as api_app
from ai_assistant.api import listener
from ai_assistant.api.errors import PublicError
from ai_assistant.api.services import Services
from ai_assistant.runtime.worker import Worker

bind = listener._bind_listener
def isolated(host, _port):
    sock = bind(host, 0)
    Path("fixture-port").write_text(str(sock.getsockname()[1]), encoding="ascii")
    return sock
listener._bind_listener = isolated

orig_submit = Services.submit_message
def controlled_submit(self, owner, chat_id, key, body, *, session):
    if Path("delay-post").exists():
        time.sleep(0.45)
    if Path("fail-once").exists():
        Path("fail-once").unlink()
        raise PublicError(503, "STORAGE_UNAVAILABLE", "Temporary fixture outage.")
    return orig_submit(self, owner, chat_id, key, body, session=session)
Services.submit_message = controlled_submit

orig_mock = Services.mock
Services.mock = property(lambda self: not Path("pause-mock").exists() and orig_mock.fget(self))

ready = Worker._ready
def controlled_ready(self, task, steps):
    if Path("pause-task").exists() and task.status == "READY":
        return None
    return ready(self, task, steps)
Worker._ready = controlled_ready

orig_create_app = api_app.create_app
def controlled_app(settings, database, **kwargs):
    kwargs["auth_clock"] = lambda: time.time() + (901.0 if Path("expire-session").exists() else 0.0)
    if os.getenv("P204_SYNTHETIC_TEST") == "1":
        from ai_assistant.voice.synthetic import SyntheticVoice
        kwargs["voice_fixture"] = SyntheticVoice()
    return orig_create_app(settings, database, **kwargs)
api_app.create_app = controlled_app

sys.argv = ["api", "serve", "--shutdown-on-stdin", "--ui-frontend", "legacy"]
runpy.run_module("ai_assistant.api", run_name="__main__")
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

    def insert_text(self, text: str) -> None:
        self.command("Input.insertText", text=text)

    def press_enter(self, *, shift: bool = False) -> None:
        modifiers = 8 if shift else 0
        self.command(
            "Input.dispatchKeyEvent",
            type="keyDown",
            windowsVirtualKeyCode=13,
            nativeVirtualKeyCode=13,
            key="Enter",
            code="Enter",
            text="\r",
            modifiers=modifiers,
        )
        self.command(
            "Input.dispatchKeyEvent",
            type="keyUp",
            windowsVirtualKeyCode=13,
            nativeVirtualKeyCode=13,
            key="Enter",
            code="Enter",
            modifiers=modifiers,
        )


@contextmanager
def _browser_fixture(
    tmp_path: Path, *, controlled: bool = False, synthetic_voice: bool = False
) -> Iterator[tuple[Browser, str, bool]]:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Real browser fixture requires the local listener and an isolated profile.")
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    if not chrome.is_file():
        pytest.skip("Installed Chromium browser is unavailable.")
    # Bind port zero in the child and keep that socket owned through shutdown.
    use_alternate_port = True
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
        # The new temporary folder has no vocabulary files, and the app never downloads them.
        "TIKTOKEN_CACHE_DIR": str(tokenizer._folder() or ""),
    }
    if synthetic_voice:
        fixture["P204_SYNTHETIC_TEST"] = "1"
    if controlled or synthetic_voice:
        listener_cmd = [sys.executable, "-I", "-B", "-c", _CONTROLLED_SERVE]
    elif use_alternate_port:
        listener_cmd = [sys.executable, "-I", "-B", "-c", _ISOLATED_SERVE]
    else:
        listener_cmd = [*_CLI, "serve", "--shutdown-on-stdin"]
    server = FixtureProcess(
        listener_cmd,
        cwd=tmp_path,
        env=fixture,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=tmp_path / "listener-stderr.log",
    )
    browser = None

    def listening() -> None:
        # Report a crashed listener as a crash, not as a startup timeout.
        code = server.poll()
        if code is not None:
            log = tmp_path / "listener-stderr.log"
            tail = log.read_text(encoding="utf-8", errors="replace")[-2048:]
            pytest.fail(f"Isolated listener exited before startup (code={code}): {tail}")

    def bound_port() -> str | None:
        listening()
        return (tmp_path / "fixture-port").read_text(encoding="ascii") or None

    try:
        port = "8000"
        if use_alternate_port:
            port = _wait(
                bound_port,
                "isolated listener port",
                timeout=30,
            )
        local_url = "http://127.0.0.1:" + port
        with httpx.Client(trust_env=False, timeout=2) as http:

            def healthy() -> bool | None:
                listening()
                reply = http.get(local_url + "/health", headers={"Host": "127.0.0.1:8000"})
                return True if reply.json() == {"status": "ok"} else None

            _wait(healthy, "fixture listener", timeout=30)
            pair_cmd = (
                [sys.executable, "-I", "-B", "-c", _ISOLATED_PAIR, port]
                if use_alternate_port
                else [*_CLI, "pair"]
            )
            native = run_fixture(
                pair_cmd,
                cwd=tmp_path,
                env={**environment, "LOCAL_API_TOKEN": NATIVE, "DATABASE_URL": ":memory:"},
                timeout=15,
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
            browser = FixtureProcess(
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
                stderr=tmp_path / "chromium-stderr.log",
            )
            port_file = profile / "DevToolsActivePort"

            def debug_port() -> str | None:
                assert browser is not None
                exit_code = browser.poll()
                if exit_code is not None:
                    log_path = tmp_path / "chromium-stderr.log"
                    tail = ""
                    if log_path.is_file():
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1024:]
                    pytest.fail(
                        f"Chromium exited early (code={exit_code}, hex={hex(exit_code)}): {tail}"
                    )
                # Chromium can still be writing the port file when it first appears.
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                except PermissionError:
                    return None
                if len(lines) < 2 or not lines[0].isascii() or not lines[0].isdigit():
                    return None
                return lines[0]

            devtools_port = _wait(debug_port, "Chromium debugging")

            def page_target() -> str | None:
                targets = http.get(f"http://127.0.0.1:{devtools_port}/json/list").json()
                return next(
                    (
                        entry["webSocketDebuggerUrl"]
                        for entry in targets
                        if entry["type"] == "page" and entry["url"] == "about:blank"
                    ),
                    None,
                )

            target = _wait(page_target, "Chromium fixture page")
            assert target.startswith(f"ws://127.0.0.1:{devtools_port}/")
            with connect(target, proxy=None, open_timeout=5) as connection:
                fixture_browser = Browser(connection)
                _wait(
                    lambda: fixture_browser.evaluate("document.readyState === 'complete'") or None,
                    "Chromium renderer startup",
                )
                yield fixture_browser, code, use_alternate_port
                # Wait for Chromium to acknowledge Browser.close or drop the debugger
                # socket; closing immediately after send() can race with delivery.
                connection.send(json.dumps({"id": 1000000, "method": "Browser.close"}))
                try:
                    while True:
                        raw = connection.recv(timeout=2)
                        if isinstance(raw, str) and json.loads(raw).get("id") == 1000000:
                            break
                except Exception:
                    pass
            assert browser.wait(timeout=10) == 0
            assert server.stdin is not None
            server.stdin.close()
            assert server.wait(timeout=15) == 0
    finally:
        for process in (browser, server):
            if process is not None:
                process.close()


def _pair_browser(browser: Browser, code: str) -> None:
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
            "({chatVisible: !document.querySelector('#chat').hidden,"
            "newChatEnabled: !document.querySelector('#new-chat').disabled,"
            "inputEnabled: !document.querySelector('#message').disabled,"
            "chatCount: document.querySelectorAll('#conversations button').length,"
            "sendDisabled: document.querySelector('#send').disabled,"
            "notice: document.querySelector('#notice').textContent})"
        )
        ready = (
            state["chatVisible"]
            and state["newChatEnabled"]
            and state["inputEnabled"]
            and state["chatCount"] >= 1
            and state["notice"] == ""
        )
        return True if ready else None

    _wait(paired, "owner session and initial conversation")


def _set_draft(browser: Browser, text: str) -> None:
    browser.evaluate(
        "(() => { const el = document.querySelector('#message'); el.value = ''; el.focus(); })()"
    )
    if text:
        browser.insert_text(text)
    else:
        browser.evaluate(
            "document.querySelector('#message').dispatchEvent(new Event('input', {bubbles: true}))"
        )


def test_p107_real_browser_linked_task_progress_and_cancellation(tmp_path: Path) -> None:
    with _browser_fixture(tmp_path, controlled=True) as (browser, code, _alternate):
        _pair_browser(browser, code)
        (tmp_path / "pause-task").touch()
        _set_draft(browser, "/task system_health")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#updates').textContent.includes('Task ready') && "
                    "document.querySelector('#updates button')?.textContent === 'Cancel task' && "
                    "document.querySelector('#stop').hidden"
                )
                or None
            ),
            "linked task with independent cancellation",
        )
        browser.evaluate("document.querySelector('#updates button').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#updates').textContent.includes('Task cancelled') && "
                    "!document.querySelector('#updates button')"
                )
                or None
            ),
            "observed linked task cancellation",
        )
        (tmp_path / "pause-task").unlink()
        _set_draft(browser, "/task project_metadata")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#updates').textContent.includes('Task succeeded') && "
                    "document.querySelector('#notice').textContent.includes('Task verified')"
                )
                or None
            ),
            "linked task verification from SSE",
        )


def test_chat03_real_browser_pairing_plaintext_csp_and_cross_origin(tmp_path: Path) -> None:
    with _browser_fixture(tmp_path) as (browser, code, use_alternate_port):
        _pair_browser(browser, code)
        if use_alternate_port:
            assert browser.evaluate(
                "fetch('/health').then(r => r.headers.get('x-pairing-fixture') === 'isolated')"
            ), "Chromium did not reach the disposable listener."

        # Composer is usable immediately after pairing, while empty/whitespace keeps Send disabled.
        assert browser.evaluate(
            "!document.querySelector('#message').disabled && "
            "document.querySelector('#send').disabled"
        )
        _set_draft(browser, "   \n\t  ")
        assert browser.evaluate("document.querySelector('#send').disabled === true")

        # Typing enables Send; clearing disables it again.
        _set_draft(browser, "hello")
        assert browser.evaluate("document.querySelector('#send').disabled === false")
        _set_draft(browser, "")
        assert browser.evaluate("document.querySelector('#send').disabled === true")

        # Click Send with XSS payload -> plaintext safe + reply + composer reset.
        payload = "<img src=/health onerror=window.p104Injected=true> literal"
        _set_draft(browser, payload)
        assert browser.evaluate("document.querySelector('#send').disabled === false")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Offline fixture reply.') && "
                    "!document.querySelector('#message').disabled"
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
            "document.querySelector('#message').value === '' && "
            "document.querySelector('#send').disabled === true && "
            "document.querySelector('#message').disabled === false"
        )

        # Shift+Enter inserts a newline without sending; Enter submits the multiline draft.
        _set_draft(browser, "Line 1")
        browser.press_enter(shift=True)
        browser.insert_text("Line 2")
        assert browser.evaluate(
            "document.querySelector('#message').value === 'Line 1\\nLine 2' && "
            "document.querySelectorAll('#transcript article').length === 2"
        )
        browser.press_enter(shift=False)
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelectorAll('#transcript article').length === 4 && "
                    "document.querySelector('#transcript').textContent.includes('Line 1\\nLine 2')"
                )
                or None
            ),
            "Enter-submitted multiline reply",
        )

        # Creating a new conversation and switching back preserves composer state and history.
        browser.evaluate("document.querySelector('#new-chat').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelectorAll('#conversations button').length === 2 && "
                    "document.querySelector('#message').value === '' && "
                    "document.querySelector('#send').disabled === true && "
                    "!document.querySelector('#message').disabled"
                )
                or None
            ),
            "second conversation",
        )
        _set_draft(browser, "Second chat message")
        assert browser.evaluate("document.querySelector('#send').disabled === false")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Second chat message') && "
                    "document.querySelector('#transcript').textContent"
                    ".includes('Offline fixture reply.')"
                )
                or None
            ),
            "second conversation reply",
        )

        # Switch back to the older conversation in the sidebar.
        browser.evaluate("document.querySelectorAll('#conversations button')[1].click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Line 1\\nLine 2') && "
                    "!document.querySelector('#message').disabled && "
                    "document.querySelector('#send').disabled === true"
                )
                or None
            ),
            "switched back to first conversation",
        )
        _set_draft(browser, "Back in first")
        assert browser.evaluate("document.querySelector('#send').disabled === false")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Back in first') && "
                    "document.querySelectorAll('#transcript article').length === 6"
                )
                or None
            ),
            "follow-up in first conversation",
        )

        # Security invariants remain intact.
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


def test_chat04_composer_duplicate_guard_failure_recovery_stop_and_expiry(
    tmp_path: Path,
) -> None:
    with _browser_fixture(tmp_path, controlled=True) as (browser, code, _alt):
        _pair_browser(browser, code)

        # 1. Duplicate submission prevention while POST is in flight.
        (tmp_path / "delay-post").touch()
        _set_draft(browser, "Single send")
        pending_state = browser.evaluate(
            "(() => { document.querySelector('#send').click(); "
            "document.querySelector('#send').click(); "
            "document.querySelector('#composer').requestSubmit(); "
            "return {sendDisabled: document.querySelector('#send').disabled, "
            "inputDisabled: document.querySelector('#message').disabled}; })()"
        )
        assert pending_state == {"sendDisabled": True, "inputDisabled": True}
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Offline fixture reply.') && "
                    "!document.querySelector('#message').disabled"
                )
                or None
            ),
            "delayed single send completion",
        )
        assert browser.evaluate("document.querySelectorAll('#transcript article').length === 2")
        (tmp_path / "delay-post").unlink()

        # 2. API failure displays error, preserves draft, and allows clean retry recovery.
        (tmp_path / "fail-once").touch()
        _set_draft(browser, "Recover draft")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#notice').textContent.length > 0 && "
                    "!document.querySelector('#message').disabled"
                )
                or None
            ),
            "API failure notice",
        )
        assert browser.evaluate(
            "document.querySelector('#message').value === 'Recover draft' && "
            "document.querySelector('#send').disabled === false"
        )
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Recover draft') && "
                    "document.querySelectorAll('#transcript article').length === 4"
                )
                or None
            ),
            "recovered submission",
        )

        # 3. Stop generation does not corrupt subsequent message submission.
        (tmp_path / "pause-mock").touch()
        _set_draft(browser, "Queued turn")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "!document.querySelector('#stop').hidden && "
                    "document.querySelector('#send').disabled === true"
                )
                or None
            ),
            "active turn with Stop button",
        )
        browser.evaluate("document.querySelector('#stop').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#stop').hidden && "
                    "document.querySelector('#notice').textContent === 'Generation stopped.' && "
                    "!document.querySelector('#message').disabled"
                )
                or None
            ),
            "stopped turn",
        )
        (tmp_path / "pause-mock").unlink()
        _set_draft(browser, "After stop")
        assert browser.evaluate("document.querySelector('#send').disabled === false")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('After stop') && "
                    "document.querySelector('#transcript').textContent"
                    ".includes('Offline fixture reply.')"
                )
                or None
            ),
            "follow-up after stop",
        )

        # 4. Session expiration unpairs cleanly and disables composer until re-paired.
        (tmp_path / "expire-session").touch()
        _set_draft(browser, "Expired attempt")
        browser.evaluate("document.querySelector('#send').click(); true")
        _wait(
            lambda: (
                browser.evaluate(
                    "!document.querySelector('#pairing').hidden && "
                    "document.querySelector('#chat').hidden && "
                    "document.querySelector('#connection').textContent === 'Not paired'"
                )
                or None
            ),
            "session expiration unpair",
        )
        assert browser.evaluate(
            "document.querySelector('#send').disabled === true && "
            "document.querySelector('#new-chat').disabled === true && "
            "document.querySelector('#notice').textContent"
            ".toLowerCase().includes('session expired')"
        )


def test_voice_synthetic_headless_browser_preview_confirm_and_spoken_reply(tmp_path: Path) -> None:
    with _browser_fixture(tmp_path, synthetic_voice=True) as (browser, code, _):
        _pair_browser(browser, code)
        _wait(
            lambda: browser.evaluate("!document.querySelector('#voice-mic').disabled") or None,
            "synthetic voice controls",
        )
        browser.evaluate(
            "window.voiceDeviceCalls=0;"
            "Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia(){"
            "window.voiceDeviceCalls++; throw Error('Unexpected device request');}}});"
            "document.querySelector('#voice-mic').click(); true"
        )
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#voice-status').textContent === "
                    "'Recording synthetic audio'"
                )
                or None
            ),
            "adapter-confirmed synthetic recording",
        )
        browser.evaluate("document.querySelector('#voice-finish').click(); true")
        _wait(
            lambda: browser.evaluate("!document.querySelector('#voice-review').hidden") or None,
            "editable voice preview",
        )
        assert browser.evaluate("document.querySelector('#voice-preview').value") == (
            "Synthetic voice transcript."
        )
        browser.evaluate(
            "document.querySelector('#voice-preview').value = 'Edited in the browser';"
            "document.querySelector('#voice-spoken').checked = true;"
            "document.querySelector('#voice-confirm').click(); true"
        )
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#transcript').textContent"
                    ".includes('Edited in the browser')"
                )
                or None
            ),
            "ordinary conversation submission",
        )
        _wait(
            lambda: (
                browser.evaluate(
                    "document.querySelector('#voice-status').textContent === "
                    "'Synthetic playback complete.'"
                )
                or None
            ),
            "synthetic spoken reply",
        )
        assert browser.evaluate("window.voiceDeviceCalls") == 0
