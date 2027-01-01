"""Real-Windows Phase 4 Stage 1B owner lifecycle qualification (disposable DB only).

Never reads or modifies .env, real data/assistant.db, or data/assistant.db.owner.db.
Runs mock mode with zero paid provider calls against the REAL installed AIAssistantRemoteGateway
Windows service. Nothing is published: Tailscale is replaced by ``NotPublished`` in this script.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_assistant.remote import host, winpipe  # noqa: E402
from ai_assistant.remote.constants import (  # noqa: E402
    ENABLED_STAGE,
    GATEWAY_PORT,
    HOLD_PORT_SECONDS,
    PHONE_HOST,
    PHONE_ORIGIN,
)

CORE_PORT = 8000
OWNER_PASSWORD = "QualTestPass-2026!"  # Invented, for the disposable owner.
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
# The test core never receives the owner's own keys.
_REAL_KEYS = {"OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY", "TAVILY_API_KEY"}
_SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


class NotPublished:
    """Takes the place of Tailscale Serve, so that this check never changes Tailscale."""

    publishes = False
    login = None

    def __init__(self, port: int) -> None:
        pass

    def clear(self) -> None:
        return None

    def running(self) -> bool:
        return False

    def disable(self) -> bool:
        return True


NOT_PUBLISHED = (
    f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); "
    "import remote_lifecycle_qual as _q, ai_assistant.remote.controller as _c; "
    "_c.TailscaleServe = _q.NotPublished; "
)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _http_raw(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = {"Host": PHONE_HOST if port == GATEWAY_PORT else f"127.0.0.1:{port}"}
        if body is not None:
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def _wait_health(timeout: float = 20.0, *, log_path: Path | None = None) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status, _ = _http_raw(CORE_PORT, "GET", "/health", timeout=1.0)
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.2)
    tail = ""
    if log_path is not None and log_path.is_file():
        tail = "\n" + log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
    raise RuntimeError(f"Studio core did not become healthy on port 8000.{tail}")


def _wait_gateway_status(expected: int, timeout: float = 5.0) -> tuple[int, str]:
    deadline = time.monotonic() + timeout
    last = (0, "")
    while time.monotonic() < deadline:
        try:
            last = _http_raw(GATEWAY_PORT, "GET", "/v1/status", timeout=1.0)
            if last[0] == expected:
                return last
        except OSError as error:
            last = (0, str(error))
        time.sleep(0.15)
    raise AssertionError(f"Expected gateway HTTP {expected}, got {last}")


def _wait_no_listener(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if host.listeners(port) == []:
            return
        time.sleep(0.2)
    raise AssertionError(f"Listener still present on port {port}: {host.listeners(port)}")


def _prepare_temp_project(temp_root: Path) -> None:
    owner_sid = winpipe.current_user_sid()
    subprocess.run(
        [
            str(_SYSTEM32 / "icacls.exe"),
            str(temp_root),
            "/inheritance:r",
            "/grant:r",
            f"*{owner_sid}:(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    src_browser = ROOT / "frontend" / "dist" / "ai-assistant" / "browser"
    dst_browser = temp_root / "frontend" / "dist" / "ai-assistant" / "browser"
    if not dst_browser.exists():
        shutil.copytree(src_browser, dst_browser)
    (temp_root / "data").mkdir(parents=True, exist_ok=True)


def _launch_core(
    temp_root: Path,
    token: str,
    *,
    period_seconds: float | None = None,
    patch: str = NOT_PUBLISHED,
    mock: bool = False,
    cloud_key: str = "",
    search_key: str = "",
) -> tuple[subprocess.Popen[str], Path]:
    """Both keys are invented. Their patch must bring a simulated provider and search."""
    (temp_root / "data").mkdir(parents=True, exist_ok=True)
    log_path = temp_root / f"core-{time.time_ns()}.log"
    options = "database_url='sqlite:///./data/qual.db', ui_frontend='angular'"
    if cloud_key:
        env_file = temp_root / "simulated.env"
        lines = ["ENABLE_LIVE_CHAT=true", f"OPENAI_API_KEY={cloud_key}"]
        lines += [f"TAVILY_API_KEY={search_key}"] if search_key else []
        env_file.write_text("\n".join(lines) + "\n", "ascii")
        options += f", live_chat=True, env_file=Path({str(env_file)!r})"
    env = {
        **{name: value for name, value in os.environ.items() if name.upper() not in _REAL_KEYS},
        "PYTHONPATH": str(ROOT / "src"),
        "APP_HOST": "127.0.0.1",
        "APP_PORT": str(CORE_PORT),
        "APP_ENV": "local",
        "UI_FRONTEND": "angular",
        "ENABLE_LIVE_CHAT": "true" if cloud_key else "false",
        "ENABLE_LIVE_PROVIDERS": "false",
        "LOCAL_API_TOKEN": token,
        "DEFAULT_MODEL_PROVIDER": "mock" if mock else "",
    }
    period_patch = (
        f"import ai_assistant.remote.controller as _rc; _rc.PERIOD_SECONDS = {period_seconds!r}; "
        if period_seconds is not None
        else ""
    )
    cmd = [
        sys.executable,
        "-c",
        (
            "from pathlib import Path; "
            f"{period_patch}{patch}"
            "from ai_assistant.api.listener import serve; "
            "raise SystemExit(serve(shutdown_on_stdin=True, "
            f"project_root=Path({str(temp_root)!r}), {options}))"
        ),
    ]
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            cmd,
            cwd=str(temp_root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
    return proc, log_path


def _pair_session(token: str) -> str:
    code = _pairing_code(token)
    conn = http.client.HTTPConnection("127.0.0.1", CORE_PORT, timeout=5.0)
    try:
        conn.request(
            "POST",
            "/api/v1/auth/session",
            body=json.dumps({"code": code}).encode("ascii"),
            headers={
                "Host": f"127.0.0.1:{CORE_PORT}",
                "Origin": f"http://127.0.0.1:{CORE_PORT}",
                "Sec-Fetch-Site": "same-origin",
                "X-Assistant-Client": "local-chat",
                "Content-Type": "application/json",
            },
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            raise RuntimeError(f"Session pairing failed: {resp.status} {raw}")
        return str(json.loads(raw)["token"])
    finally:
        conn.close()


def _api(
    method: str, path: str, bearer_token: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Origin": f"http://127.0.0.1:{CORE_PORT}",
        "Sec-Fetch-Site": "same-origin",
        "X-Assistant-Client": "local-chat",
    }
    raw_body = json.dumps(body).encode("ascii") if body is not None else None
    status, text = _http_raw(CORE_PORT, method, path, body=raw_body, headers=headers, timeout=25.0)
    if status != 200:
        raise AssertionError(f"{method} {path} returned {status}: {text}")
    return dict(json.loads(text))


def _stop_core_graceful(proc: subprocess.Popen[str]) -> int:
    if proc.poll() is not None:
        return int(proc.returncode)
    assert proc.stdin is not None
    try:
        proc.stdin.write("\n")
        proc.stdin.flush()
        proc.stdin.close()
    except OSError:
        pass
    try:
        return int(proc.wait(timeout=20))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError("Core did not shut down gracefully within 20s.") from None


def _run_remote_denied_checks(stage: int = ENABLED_STAGE) -> dict[str, Any]:
    """Nobody without a paired phone gets in. Before Stage 3, these two do not even exist."""
    out: dict[str, Any] = {}
    early = (403, "NOT_ENABLED") if stage < 3 else (401, "UNAUTHORIZED")
    gw_headers = {"Origin": PHONE_ORIGIN}
    out["status"] = _http_raw(GATEWAY_PORT, "GET", "/v1/status")
    assert out["status"] == (200, '{"connected":true}'), out["status"]
    out["chats_list"] = _http_raw(
        GATEWAY_PORT,
        "POST",
        "/v1/op/chats.list",
        body=b'{"params":{},"body":null}',
        headers=gw_headers,
    )
    assert out["chats_list"][0] == early[0] and early[1] in out["chats_list"][1], out["chats_list"]
    out["emergency_stop"] = _http_raw(
        GATEWAY_PORT, "POST", "/v1/emergency-stop", body=b"{}", headers=gw_headers
    )
    assert out["emergency_stop"][0] == early[0], out["emergency_stop"]
    out["laptop_only"] = _http_raw(
        GATEWAY_PORT,
        "POST",
        "/v1/op/account.login",
        body=b'{"params":{},"body":null}',
        headers=gw_headers,
    )
    assert out["laptop_only"][0] == 403 and "LAPTOP_ONLY" in out["laptop_only"][1], out[
        "laptop_only"
    ]
    out["forged_tailscale"] = _http_raw(
        GATEWAY_PORT,
        "POST",
        "/v1/op/chats.list",
        body=b'{"params":{},"body":null}',
        headers={
            **gw_headers,
            "Tailscale-User-Login": "owner@example.com",
            "X-Forwarded-For": "100.64.0.1",
        },
    )
    assert out["forged_tailscale"][0] in (401, 403), out["forged_tailscale"]
    return out


class Tab:
    """One Chrome tab through its debugging connection."""

    def __init__(self, ws: Any) -> None:
        self._ws, self._seq = ws, 0
        self.csp_violations: list[str] = []
        self.console_errors: list[str] = []
        self.command("Log.enable")
        self.command("Runtime.enable")

    def command(self, method: str, **params: Any) -> dict[str, Any]:
        self._seq += 1
        self._ws.send(json.dumps({"id": self._seq, "method": method, "params": params}))
        while True:
            msg = json.loads(self._ws.recv(timeout=15))
            if msg.get("method") == "Runtime.consoleAPICalled":
                if msg["params"].get("type") == "error":
                    self.console_errors.append(str(msg["params"].get("args", [])))
            if msg.get("method") == "Log.entryAdded":
                entry = msg["params"].get("entry", {})
                if "Content Security Policy" in entry.get("text", ""):
                    self.csp_violations.append(entry["text"])
            if msg.get("id") == self._seq:
                return dict(msg.get("result", {}))

    def evaluate(self, expression: str) -> Any:
        result = self.command(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
        )
        return result.get("result", {}).get("value")

    def wait(self, expression: str, label: str, timeout_s: float = 15.0) -> None:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            if self.evaluate(expression):
                return
            time.sleep(0.2)
        raise AssertionError(f"Timed out waiting for: {label}")

    def click(self, text: str) -> None:
        self.wait(
            "(()=>{const b=[...document.querySelectorAll('button')]"
            f".find(x=>x.textContent.includes({json.dumps(text)})&&!x.disabled);"
            "if(b){b.click();return true;}return false;})()",
            f"button '{text}'",
            timeout_s=20.0,
        )

    def fill(self, selector: str, value: str) -> None:
        self.wait(
            f"(()=>{{const e=document.querySelector({json.dumps(selector)});if(!e)return false;"
            f"e.value={json.dumps(value)};e.dispatchEvent(new Event('input',{{bubbles:true}}));"
            "e.dispatchEvent(new Event('change',{bubbles:true}));return true;})()",
            f"input '{selector}'",
        )


def _enroll(tab: Tab, pair_code: str) -> None:
    """Create the disposable owner of the disposable database."""
    tab.wait("!!document.querySelector('#owner-password')", "owner password field")
    tab.click("Create owner")
    tab.fill("#ai-pairing-code", pair_code)
    tab.fill("#owner-password", OWNER_PASSWORD)
    tab.wait(
        "(()=>{const e=document.querySelector('#ai-pair-submit');"
        "if(e&&!e.disabled){e.click();return true;}return false;})()",
        "pair submit",
    )


def _pairing_code(token: str) -> str:
    status, body = _http_raw(
        CORE_PORT,
        "POST",
        "/api/v1/auth/pairings",
        body=b"{}",
        headers={"Authorization": f"Bearer {token}"},
    )
    if status != 201:
        raise RuntimeError(f"Pairing code creation failed: {status} {body}")
    return str(json.loads(body)["code"])


def _check_chromium_settings(token: str) -> dict[str, Any]:
    if not CHROME.is_file():
        return {"skipped": "Chrome not found"}
    try:
        import websockets.sync.client as ws_client
    except ImportError:
        return {"skipped": "websockets not installed"}

    pair_code = _pairing_code(token)

    with tempfile.TemporaryDirectory(prefix="p4-chrome-", ignore_cleanup_errors=True) as prof:
        dbg_sock = socket.socket()
        dbg_sock.bind(("127.0.0.1", 0))
        dbg_port = dbg_sock.getsockname()[1]
        dbg_sock.close()
        chrome = subprocess.Popen(
            [
                str(CHROME),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--remote-debugging-address=127.0.0.1",
                f"--remote-debugging-port={dbg_port}",
                f"--user-data-dir={prof}",
                f"http://127.0.0.1:{CORE_PORT}/chat",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 15
            targets = None
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{dbg_port}/json/list", timeout=1
                    ) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        pages = [item for item in data if item.get("type") == "page"]
                        if pages:
                            targets = pages[0]
                            break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.2)
            assert targets is not None, "Chromium CDP target unavailable"
            with ws_client.connect(targets["webSocketDebuggerUrl"], open_timeout=5) as ws:
                tab = Tab(ws)
                _enroll(tab, pair_code)
                tab.wait("!!document.querySelector('#ai-composer-input')", "chat composer")
                tab.wait(
                    "(()=>{const a=document.querySelector('a[href=\"/settings\"]');"
                    "if(a){a.click();return true;}return false;})()",
                    "settings nav link",
                )
                tab.wait(
                    "!!(document.body&&document.body.innerText.includes('Turn on for 12 hours'))",
                    "Turn on button",
                )
                tab.click("Turn on for 12 hours")
                tab.wait(
                    "!!(document.body&&document.body.innerText.includes('Turn off'))",
                    "Turn off button",
                    timeout_s=20.0,
                )
                status_on = _wait_gateway_status(200, timeout=5.0)
                tab.click("Turn off")
                tab.wait(
                    "!!(document.body&&document.body.innerText.includes('Turn on for 12 hours'))",
                    "Turn on button after off",
                    timeout_s=15.0,
                )
                _wait_no_listener(GATEWAY_PORT, timeout=10.0)
                assert not tab.csp_violations, tab.csp_violations
                assert not tab.console_errors, tab.console_errors
                return {
                    "passed": True,
                    "gateway_on_status": status_on,
                    "csp_violations": tab.csp_violations,
                    "console_errors": tab.console_errors,
                }
        finally:
            chrome.kill()
            chrome.wait(timeout=5)


def run_qualification(report_path: Path) -> dict[str, Any]:
    if not _port_free(CORE_PORT):
        raise RuntimeError(f"Port {CORE_PORT} is already in use. Stop Studio first.")
    if not _port_free(GATEWAY_PORT):
        raise RuntimeError(f"Port {GATEWAY_PORT} is already in use.")
    service = host.WindowsService()
    if not service.installed():
        raise RuntimeError("AIAssistantRemoteGateway service is not installed.")
    if service.pid() is not None:
        raise RuntimeError("AIAssistantRemoteGateway service is already running.")

    token = secrets.token_urlsafe(32)
    known_secrets: list[str] = [token]
    results: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "passed": False,
        "checks": {},
    }
    proc: subprocess.Popen[str] | None = None
    with tempfile.TemporaryDirectory(prefix="p4-stage1b-life-") as temp:
        try:
            temp_root = Path(temp).resolve()
            _prepare_temp_project(temp_root)
            proc, core_log = _launch_core(temp_root, token)
            _wait_health(log_path=core_log)
            bearer = _pair_session(token)
            known_secrets.append(bearer)

            initial = _api("GET", "/api/v1/remote", bearer)
            assert initial["state"] == "off" and initial["published"] is False, initial
            assert service.pid() is None and host.listeners(GATEWAY_PORT) == []
            results["checks"]["initial_off"] = initial

            turned_on = _api("POST", "/api/v1/remote/power", bearer, {"on": True})
            assert turned_on["state"] == "on" and turned_on["published"] is False, turned_on
            assert turned_on["seconds_left"] > 0 and turned_on["ends_at"] is not None, turned_on
            gw_pid = service.pid()
            assert gw_pid is not None
            assert host.listeners(GATEWAY_PORT) == [("127.0.0.1", gw_pid)]
            denied = _run_remote_denied_checks()
            results["checks"]["api_enable"] = {
                "state": turned_on,
                "gateway_pid": gw_pid,
                "denied_checks": denied,
            }

            turned_off = _api("POST", "/api/v1/remote/power", bearer, {"on": False})
            assert turned_off["state"] == "off", turned_off
            _wait_no_listener(GATEWAY_PORT)
            assert service.pid() is None
            results["checks"]["api_disable"] = turned_off

            results["checks"]["studio_ui"] = _check_chromium_settings(token)
            # Enrolling the owner account calls auth.invalidate() on prior pairing sessions.
            bearer = _pair_session(token)
            known_secrets.append(bearer)

            # Gateway unexpected stop / crash handling.
            _api("POST", "/api/v1/remote/power", bearer, {"on": True})
            gw_pid_crash = service.pid()
            assert gw_pid_crash is not None
            subprocess.run(
                [str(_SYSTEM32 / "sc.exe"), "stop", "AIAssistantRemoteGateway"],
                check=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
            deadline = time.monotonic() + 8
            after_crash = {}
            while time.monotonic() < deadline:
                after_crash = _api("GET", "/api/v1/remote", bearer)
                if after_crash["state"] == "off":
                    break
                time.sleep(0.2)
            assert after_crash["state"] == "off", after_crash
            assert "stopped unexpectedly" in str(after_crash.get("warning") or ""), after_crash
            _wait_no_listener(GATEWAY_PORT)
            assert service.pid() is None
            results["checks"]["gateway_crash"] = {
                "crashed_pid": gw_pid_crash,
                "after": after_crash,
            }

            # Core graceful shutdown while remote ON + restart off by default.
            _api("POST", "/api/v1/remote/power", bearer, {"on": True})
            assert service.pid() is not None
            rc = _stop_core_graceful(proc)
            proc = None
            assert rc == 0, f"Graceful core shutdown exited {rc}"
            _wait_no_listener(GATEWAY_PORT)
            assert service.pid() is None

            proc, core_log = _launch_core(temp_root, token)
            _wait_health(log_path=core_log)
            bearer = _pair_session(token)
            known_secrets.append(bearer)
            after_restart = _api("GET", "/api/v1/remote", bearer)
            assert after_restart["state"] == "off" and after_restart["published"] is False
            assert service.pid() is None and host.listeners(GATEWAY_PORT) == []
            results["checks"]["graceful_shutdown_and_restart_off"] = {
                "shutdown_rc": rc,
                "after_restart": after_restart,
            }

            # Core abrupt crash handling.
            _api("POST", "/api/v1/remote/power", bearer, {"on": True})
            gw_hold_pid = service.pid()
            assert gw_hold_pid is not None
            proc.kill()
            proc.wait(timeout=5)
            proc = None
            refused = _wait_gateway_status(503, timeout=5.0)
            assert host.listeners(GATEWAY_PORT) == [("127.0.0.1", gw_hold_pid)]
            _wait_no_listener(GATEWAY_PORT, timeout=HOLD_PORT_SECONDS + 15)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and service.pid() is not None:
                time.sleep(0.2)
            assert service.pid() is None
            results["checks"]["core_abrupt_crash"] = {
                "gateway_pid": gw_hold_pid,
                "refused_during_hold": refused,
                "exited_cleanly": True,
            }

            # Real expiry check with a shortened period.
            proc, core_log = _launch_core(temp_root, token, period_seconds=3.0)
            _wait_health(log_path=core_log)
            bearer = _pair_session(token)
            known_secrets.append(bearer)
            on_short = _api("POST", "/api/v1/remote/power", bearer, {"on": True})
            assert on_short["state"] == "on", on_short
            assert service.pid() is not None
            deadline = time.monotonic() + 12
            expired: dict[str, Any] = {}
            while time.monotonic() < deadline:
                expired = _api("GET", "/api/v1/remote", bearer)
                if expired["state"] == "off":
                    break
                time.sleep(0.2)
            assert expired["state"] == "off", expired
            assert "12-hour limit was reached" in str(expired.get("warning") or ""), expired
            _wait_no_listener(GATEWAY_PORT)
            assert service.pid() is None
            _stop_core_graceful(proc)
            proc = None
            results["checks"]["real_expiry"] = {
                "started": on_short,
                "expired": expired,
            }

            pipes = [p for p in os.listdir("\\\\.\\pipe\\") if "ai-assistant-remote" in p]
            assert pipes == [], pipes
            results["checks"]["no_lingering_pipes_or_listeners"] = {
                "port_8444_listeners": host.listeners(GATEWAY_PORT),
                "pipes": pipes,
            }
            results["passed"] = True
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    _stop_core_graceful(proc)
                except BaseException:
                    proc.kill()
                    proc.wait(timeout=5)
            try:
                service.stop()
            except OSError:
                pass
            report_path.parent.mkdir(parents=True, exist_ok=True)
            # Ensure we never leak disposable tokens into the report.
            serialized = json.dumps(results, indent=2)
            for secret in known_secrets:
                if secret:
                    serialized = serialized.replace(secret, "<REDACTED>")
            serialized = re.sub(r"p4-stage1b-disposable-token-[a-z0-9]+", "<REDACTED>", serialized)
            report_path.write_text(serialized + "\n", encoding="ascii")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = run_qualification(args.report)
    print(json.dumps({"passed": result["passed"], "report": str(args.report)}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
