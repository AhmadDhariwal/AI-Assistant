"""Real headless Chromium E2E verification for the P3-04C Angular /coding workflow.

Runs an isolated ephemeral-port FastAPI server (never touching port 8000!) serving the
production Angular bundle, real ``codex.exe`` inside enrolled ``AI.Assistant.Codex`` LPAC
with active WFP ``0xFFFC``, a disposable demo workspace, and a simulated provider
``httpx.MockTransport`` ($0.00 spend).
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn
import websockets

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database

REPO_ROOT = Path(__file__).resolve().parents[1]
ANGULAR_DIST = REPO_ROOT / "frontend" / "dist" / "ai-assistant" / "browser"
CHROME_EXE = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")

_BUGGY_MODULE = '''"""Synthetic pricing utility."""


def apply_discount_cents(price_cents: int, discount_pct: int) -> int:
    if price_cents < 0:
        raise ValueError("price_cents must be non-negative")
    if not 0 <= discount_pct <= 100:
        raise ValueError("discount_pct must be between 0 and 100")
    discount = (price_cents * discount_pct) // 10
    return max(0, price_cents - discount)
'''

_TEST_MODULE = """import unittest

from pricing_calc import apply_discount_cents


class TestPricingCalc(unittest.TestCase):
    def test_fifteen_percent_discount(self) -> None:
        self.assertEqual(apply_discount_cents(1000, 15), 850)

    def test_zero_and_full_discount(self) -> None:
        self.assertEqual(apply_discount_cents(500, 0), 500)
        self.assertEqual(apply_discount_cents(500, 100), 0)

    def test_negative_rejected(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount_cents(-1, 10)


if __name__ == "__main__":
    unittest.main()
"""


def _make_sse(events: list[dict[str, Any]], req_id: str) -> httpx.Response:
    chunks = [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events]
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream", "x-request-id": req_id},
        content="".join(chunks).encode("utf-8"),
    )


def _simulated_codex_transport() -> httpx.MockTransport:
    turn = [0]

    def _handler(_req: httpx.Request) -> httpx.Response:
        turn[0] += 1
        if turn[0] == 1:
            patch = (
                "*** Begin Patch\n"
                "*** Update File: pricing_calc.py\n"
                "@@\n"
                "-    discount = (price_cents * discount_pct) // 10\n"
                "+    discount = (price_cents * discount_pct) // 100\n"
                "*** End Patch\n"
            )
            call_item = {
                "type": "custom_tool_call",
                "id": "ct_e2e_1",
                "call_id": "call_e2e_1",
                "name": "apply_patch",
                "input": patch,
                "status": "completed",
            }
            return _make_sse(
                [
                    {"type": "response.output_item.done", "item": call_item},
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_e2e_1",
                            "status": "completed",
                            "output": [call_item],
                            "usage": {
                                "input_tokens": 1100,
                                "output_tokens": 55,
                                "total_tokens": 1155,
                            },
                        },
                    },
                ],
                "req_e2e_1",
            )
        msg_item = {
            "type": "message",
            "id": "msg_e2e_done",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Fixed pricing_calc.py divisor to 100."}],
        }
        return _make_sse(
            [
                {"type": "response.output_item.done", "item": msg_item},
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_e2e_2",
                        "status": "completed",
                        "output": [msg_item],
                        "usage": {
                            "input_tokens": 1200,
                            "input_tokens_details": {"cached_tokens": 1000},
                            "output_tokens": 20,
                            "total_tokens": 1220,
                        },
                    },
                },
            ],
            "req_e2e_2",
        )

    return httpx.MockTransport(_handler)


class _CdpSession:
    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._seq = 0
        self.console_errors: list[str] = []
        self.exceptions: list[str] = []

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._seq += 1
        cid = self._seq
        await self._ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=20.0)
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                result = msg.get("result", {})
                return dict(result) if isinstance(result, dict) else {}
            evt_method = msg.get("method")
            if evt_method == "Runtime.consoleAPICalled":
                p = msg.get("params", {})
                if p.get("type") == "error":
                    text = " ".join(
                        str(a.get("value") or a.get("description") or "") for a in p.get("args", [])
                    )
                    self.console_errors.append(text[:300])
            elif evt_method == "Runtime.exceptionThrown":
                desc = str(
                    msg.get("params", {}).get("exceptionDetails", {}).get("text", "exception")
                )
                self.exceptions.append(desc[:300])

    async def eval(self, expression: str) -> Any:
        res = await self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS error: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    async def wait_for(self, expression: str, label: str, timeout_s: float = 35.0) -> Any:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            val = await self.eval(expression)
            if val:
                return val
            await asyncio.sleep(0.2)
        diag = await self.eval(
            "JSON.stringify({ url: location.href, csp: window.__cspViolations || [], "
            "text: (document.body?.innerText || '').slice(0, 600) })"
        )
        raise TimeoutError(
            f"Timed out waiting for {label}; diag={diag}; "
            f"console={self.console_errors}; exc={self.exceptions}"
        )


async def _run_e2e() -> dict[str, Any]:
    if not ANGULAR_DIST.is_dir():
        raise RuntimeError(f"Angular dist missing: {ANGULAR_DIST}")
    if not CHROME_EXE.is_file():
        raise RuntimeError(f"Chrome not found: {CHROME_EXE}")

    owner_token = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory(prefix="p304c-e2e-") as td:
        tmp = Path(td)
        ws_root = tmp / "workspace"
        demo = ws_root / "demo-pricing"
        demo.mkdir(parents=True)
        orig_file = demo / "pricing_calc.py"
        orig_file.write_text(_BUGGY_MODULE, encoding="utf-8")
        (demo / "test_pricing_calc.py").write_text(_TEST_MODULE, encoding="utf-8")
        git_dir = demo / ".git"
        git_dir.mkdir()
        (git_dir / "config").write_text("[core]\nbare = false\n", encoding="utf-8")

        settings = Settings(
            app_env="test",
            local_api_token=owner_token,
            database_url="sqlite:///:memory:",
            default_model_provider="mock",
            ui_frontend="angular",
            enable_live_chat=False,
            enable_live_providers=False,
            enable_local_inference=False,
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        sock.set_inheritable(False)

        with Database.open() as db:
            app = create_app(
                settings,
                db,
                workspace_root=ws_root,
                angular_dist_dir=ANGULAR_DIST,
                codex_upstream_transport=_simulated_codex_transport(),
            )
            config = uvicorn.Config(app, log_level="warning", lifespan="on")
            server = uvicorn.Server(config)

            srv_thr = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
            srv_thr.start()

            chrome_proc: subprocess.Popen[bytes] | None = None
            try:
                # Wait for /health and obtain single-use pairing code.
                with httpx.Client(trust_env=False, timeout=2.0) as http:
                    deadline = time.monotonic() + 15.0
                    while time.monotonic() < deadline:
                        try:
                            r = http.get(
                                f"http://127.0.0.1:{port}/health",
                                headers={"Host": "127.0.0.1:8000"},
                            )
                            if r.status_code == 200:
                                break
                        except httpx.HTTPError:
                            pass
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("Ephemeral FastAPI server failed health check.")

                    pair_res = http.post(
                        f"http://127.0.0.1:{port}/api/v1/auth/pairings",
                        headers={
                            "Host": "127.0.0.1:8000",
                            "Authorization": f"Bearer {owner_token}",
                            "Content-Type": "application/json",
                        },
                        content=b"{}",
                    )
                    assert pair_res.status_code == 201, pair_res.text
                    pair_code = pair_res.json()["code"]

                profile = tmp / "chrome-profile"
                resolver = (
                    f"MAP 127.0.0.1:8000 127.0.0.1:{port}, "
                    f"MAP localhost:8000 127.0.0.1:{port}, MAP * ~NOTFOUND"
                )
                chrome_proc = subprocess.Popen(
                    [
                        str(CHROME_EXE),
                        "--headless=new",
                        "--disable-gpu",
                        "--no-first-run",
                        "--no-default-browser-check",
                        "--disable-background-networking",
                        "--disable-sync",
                        "--no-proxy-server",
                        "--disable-extensions",
                        f"--host-resolver-rules={resolver}",
                        "--remote-debugging-address=127.0.0.1",
                        "--remote-debugging-port=0",
                        f"--user-data-dir={profile}",
                        "about:blank",
                    ],
                    cwd=tmp,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env={"SystemRoot": os.environ["SystemRoot"], "TEMP": str(tmp), "TMP": str(tmp)},
                )
                port_file = profile / "DevToolsActivePort"
                deadline = time.monotonic() + 15.0
                dt_port = ""
                while time.monotonic() < deadline:
                    if port_file.is_file():
                        lines = port_file.read_text(encoding="utf-8").splitlines()
                        if lines and lines[0].isdigit():
                            dt_port = lines[0]
                            break
                    time.sleep(0.1)
                if not dt_port:
                    raise RuntimeError("Chrome DevToolsActivePort unavailable.")

                with httpx.Client(trust_env=False, timeout=2.0) as http:
                    targets = http.get(f"http://127.0.0.1:{dt_port}/json/list").json()
                ws_url = next(t["webSocketDebuggerUrl"] for t in targets if t.get("type") == "page")

                async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
                    cdp = _CdpSession(ws)
                    await cdp.call("Page.enable")
                    await cdp.call("Runtime.enable")
                    await cdp.call(
                        "Page.addScriptToEvaluateOnNewDocument",
                        {
                            "source": (
                                "window.__cspViolations = [];"
                                "document.addEventListener('securitypolicyviolation', (e) => {"
                                "  window.__cspViolations.push("
                                "    e.violatedDirective + ':' + (e.blockedURI || 'inline')"
                                "  );"
                                "});"
                            )
                        },
                    )
                    await cdp.call("Page.navigate", {"url": "http://127.0.0.1:8000/coding"})
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-pairing-code')",
                        "pairing input",
                    )

                    # Pair browser session (split input -> button enable -> click for zoneless UI).
                    await cdp.eval(
                        f"(() => {{"
                        f"  const inp = document.querySelector('#ai-pairing-code');"
                        f"  inp.value = {json.dumps(pair_code)};"
                        f"  inp.dispatchEvent(new Event('input', {{ bubbles: true }}));"
                        f"}})()"
                    )
                    await cdp.wait_for(
                        "(() => {"
                        "  const b = document.querySelector('#ai-pair-submit');"
                        "  return !!b && !b.disabled;"
                        "})()",
                        "pair button enabled",
                        timeout_s=10.0,
                    )
                    await cdp.eval("document.querySelector('#ai-pair-submit').click()")
                    await cdp.wait_for(
                        "!document.querySelector('#ai-pairing-code')",
                        "pairing gate dismissed",
                        timeout_s=15.0,
                    )
                    # Navigate to /coding via SPA nav link if redirected away from /coding.
                    await cdp.eval(
                        "(() => {"
                        "  const link = document.querySelector('a[href=\"/coding\"]');"
                        "  if (link) link.click();"
                        "})()"
                    )
                    await cdp.wait_for(
                        "document.body.innerText.includes('AVAILABLE · ATTESTED')",
                        "eligible Codex discovery",
                        timeout_s=20.0,
                    )
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-workspace-select option[value]')",
                        "authorized workspace option",
                    )
                    # Fill goal, wait for create button enable, then create R3 proposal.
                    await cdp.eval(
                        "(() => {"
                        "  const goal = document.querySelector('#ai-coding-goal-input');"
                        "  goal.value = 'Fix discount divisor bug in pricing_calc.py.';"
                        "  goal.dispatchEvent(new Event('input', { bubbles: true }));"
                        "})()"
                    )
                    await cdp.wait_for(
                        "(() => {"
                        "  const b = document.querySelector('#ai-coding-create-btn');"
                        "  return !!b && !b.disabled;"
                        "})()",
                        "create button enabled",
                        timeout_s=10.0,
                    )
                    await cdp.eval("document.querySelector('#ai-coding-create-btn').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-approve-exec-btn')",
                        "Stage 3 R3 execution approval card",
                    )
                    assert "// 10" in orig_file.read_text(encoding="utf-8")

                    # Approve R3 execution -> real codex.exe runs inside LPAC + WFP 0xFFFC!
                    await cdp.eval("document.querySelector('#ai-coding-approve-exec-btn').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-apply-btn')",
                        "Stage 7 apply approval after verification",
                        timeout_s=45.0,
                    )
                    body_text = await cdp.eval("document.body.innerText")
                    assert "Untrusted Diff" in body_text
                    assert "PASSED" in body_text
                    assert "// 10" in orig_file.read_text(encoding="utf-8")

                    # Apply verified patch explicitly.
                    await cdp.eval("document.querySelector('#ai-coding-apply-btn').click()")
                    confirm = "[role=alertdialog] footer .ai-btn--primary"
                    await cdp.wait_for(
                        f"!!document.querySelector('{confirm}')", "apply confirmation (UI-01)"
                    )
                    await cdp.eval(f"document.querySelector('{confirm}').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-rollback-btn')",
                        "rollback control after patch apply",
                    )
                    assert "// 100" in orig_file.read_text(encoding="utf-8")

                    # Roll back patch explicitly (wait for acting() to clear).
                    await cdp.wait_for(
                        "(() => {"
                        "  const b = document.querySelector('#ai-coding-rollback-btn');"
                        "  return !!b && !b.disabled;"
                        "})()",
                        "rollback button enabled",
                        timeout_s=10.0,
                    )
                    await cdp.eval("document.querySelector('#ai-coding-rollback-btn').click()")
                    await cdp.wait_for(
                        "document.body.innerText.includes('ROLLED_BACK') || "
                        "document.body.innerText.includes('Patch rolled back')",
                        "ROLLED_BACK status",
                        timeout_s=15.0,
                    )
                    assert "// 10" in orig_file.read_text(encoding="utf-8")

                    csp_violations = await cdp.eval("window.__cspViolations || []")
                    result = {
                        "passed": (
                            len(csp_violations) == 0
                            and len(cdp.console_errors) == 0
                            and len(cdp.exceptions) == 0
                        ),
                        "csp_violations": csp_violations,
                        "console_errors": cdp.console_errors,
                        "exceptions": cdp.exceptions,
                        "verified_stages": [
                            "pair_in_angular",
                            "discover_codex_available_attested",
                            "create_r3_proposal",
                            "approve_r3_execution_real_codex_lpac_wfp",
                            "stream_and_verify_diff_and_unittest",
                            "explicit_apply_patch",
                            "explicit_rollback_patch",
                        ],
                        "simulated_provider": True,
                        "live_spend_usd": 0.0,
                    }
                    await cdp.call("Browser.close")
                    return result
            finally:
                if chrome_proc is not None and chrome_proc.poll() is None:
                    chrome_proc.terminate()
                    try:
                        chrome_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        chrome_proc.kill()
                server.should_exit = True
                srv_thr.join(timeout=5)
                sock.close()


def main() -> int:
    result = asyncio.run(_run_e2e())
    print(json.dumps(result, indent=2))
    return 0 if result.get("passed") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
