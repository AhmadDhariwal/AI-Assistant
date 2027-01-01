"""Bounded fresh single-use R3 live browser qualification runner for P3-04C.

Drives the real Angular Studio v2 production bundle in headless Chromium against an
isolated ephemeral-port FastAPI server (preserving any active owner session on port 8000),
using the commissioned Codex CLI ``rust-v0.179.0`` inside enrolled ``AI.Assistant.Codex``
LPAC with active WFP sublayer ``65532``, ``CodexApiBroker``, disposable
``workspace/demo-pricing``, and the durable SQLite ledger (``data/assistant.db``).

Defaults to ``--dry-run`` (read-only preflight, zero network/API spend).
Requires explicit ``--execute-authorized-fresh-r3`` to run the single owner-authorized
live browser qualification (max 4 requests, max 24,576 in / 1,024 out tokens per request,
60s deadline, absolute $0.05 ceiling, zero retries, zero fallback, zero auto-apply).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn
import websockets
from pydantic import SecretStr

from ai_assistant.api.app import create_app
from ai_assistant.coding.broker import CODEX_COMMISSIONED_BROKER_PORT
from ai_assistant.coding.codex_sandbox import (
    CODEX_PINNED_EXE_SHA256,
    verify_codex_runtime_attestation,
)
from ai_assistant.config import Settings, read_trusted_dotenv, valid_live_api_key
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.profiles import get_reviewed_profile
from ai_assistant.storage.database import open_durable_live_ledger
from ai_assistant.storage.ledger import LedgerRecords
from ai_assistant.storage.repositories import TaskRecords

REPO_ROOT = Path(__file__).resolve().parents[1]
ANGULAR_DIST = REPO_ROOT / "frontend" / "dist" / "ai-assistant" / "browser"
CHROME_EXE = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
DEMO_DIR = REPO_ROOT / "workspace" / "demo-pricing"

PROFILE_KEY = "openai-gpt-6-luna-standard-2026-12"
EXPECTED_ENFORCER_SHA256 = "dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21"
EXPECTED_SUBLAYER_WEIGHT = 65532
MAX_REQUESTS = 4
MAX_INPUT_TOKENS = 24_576
MAX_OUTPUT_TOKENS = 1_024
DEADLINE_SECONDS = 60
SPEND_CAP_MICRO_USD = 50_000  # $0.05
EXPECTED_BOUND_PER_REQ = 6_912

GOAL_TEXT = (
    "Fix the discount percentage calculation bug in pricing_calc.py so "
    "apply_discount_cents(1000, 15) returns 850. Modify only pricing_calc.py."
)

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

_GIT_CONFIG = "[core]\nbare = false\n"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preflight(now: datetime) -> tuple[dict[str, Any], Settings, dict[str, Any]]:
    if not ANGULAR_DIST.is_dir():
        raise RuntimeError(f"Angular production dist missing: {ANGULAR_DIST}")
    if not (ANGULAR_DIST / "index.html").is_file():
        raise RuntimeError(f"Angular index.html missing: {ANGULAR_DIST / 'index.html'}")
    if not CHROME_EXE.is_file():
        raise RuntimeError(f"Chrome executable not found: {CHROME_EXE}")
    if DEMO_DIR.exists():
        raise RuntimeError(
            f"Disposable demo directory already exists; refusing overwrite: {DEMO_DIR}"
        )

    codex_exe = REPO_ROOT / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"
    enforcer_exe = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    att = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=codex_exe,
        enforcer_exe=enforcer_exe,
        broker_port=CODEX_COMMISSIONED_BROKER_PORT,
        expected_codex_sha256=CODEX_PINNED_EXE_SHA256,
        expected_sublayer_weight=EXPECTED_SUBLAYER_WEIGHT,
    )
    if not att.eligible:
        raise RuntimeError(f"Runtime attestation ineligible: {att.blockers}")
    if not att.wfp_verified:
        raise RuntimeError("WFP policy is not verified.")
    if att.wfp_sublayer_weight != EXPECTED_SUBLAYER_WEIGHT:
        raise RuntimeError(
            "Unexpected WFP sublayer weight: "
            f"{att.wfp_sublayer_weight} != {EXPECTED_SUBLAYER_WEIGHT}"
        )
    if (att.executable_sha256 or "").lower() != CODEX_PINNED_EXE_SHA256.lower():
        raise RuntimeError("Pinned codex.exe SHA-256 mismatch.")
    if (att.wfp_enforcer_sha256 or "").lower() != EXPECTED_ENFORCER_SHA256.lower():
        raise RuntimeError("Pinned CodexPolicyEnforcer.exe SHA-256 mismatch.")
    if (
        att.wfp_policy_digest is None
        or att.wfp_policy_digest_expected is None
        or att.wfp_policy_digest.lower() != att.wfp_policy_digest_expected.lower()
    ):
        raise RuntimeError("WFP policy digest mismatch.")
    if att.appcontainer_sid is None:
        raise RuntimeError("AppContainer SID missing from attestation.")

    luna = get_reviewed_profile(PROFILE_KEY, now)
    luna.pricing.effective(luna.destination, now)
    bound_one = luna.pricing.tariff.bound(MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS)
    if bound_one != EXPECTED_BOUND_PER_REQ or bound_one * MAX_REQUESTS > SPEND_CAP_MICRO_USD:
        raise RuntimeError(
            f"Tariff bound check failed: one={bound_one}, four={bound_one * MAX_REQUESTS}"
        )

    raw_env = read_trusted_dotenv(REPO_ROOT / ".env")
    raw_openai = raw_env.get("openai_api_key")
    del raw_env
    openai_secret = SecretStr(raw_openai) if raw_openai else None
    del raw_openai
    if not valid_live_api_key(openai_secret) or openai_secret is None:
        raise RuntimeError("OPENAI_API_KEY missing or invalid in trusted .env.")

    settings = Settings(
        app_env="local",
        local_api_token=secrets.token_urlsafe(32),
        openai_api_key=openai_secret,
        database_url="sqlite:///./data/assistant.db",
        default_model_provider="",
        ui_frontend="angular",
        enable_live_chat=True,
        enable_live_providers=False,
        enable_local_inference=False,
    )

    month = now.astimezone(UTC).strftime("%Y-%m")
    with open_durable_live_ledger(settings, project_root=REPO_ROOT) as db:
        controls = db.read(lambda c: TaskRecords(c).controls())
        if controls.stop_latched or controls.restore_pending or controls.billing_review_pending:
            raise RuntimeError(f"System controls block execution: {controls.model_dump()}")

        balance = db.read(lambda c: LedgerRecords(c).balance(month))
        open_holds = db.read(
            lambda c: int(c.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0])
        )
        if open_holds != 0 or balance.held != 0:
            raise RuntimeError(
                f"Open budget holds present: count={open_holds}, held={balance.held}"
            )

        stored_rate = db.read(lambda c: LedgerRecords(c).rate(luna.pricing.revision.id))
        if stored_rate is None or stored_rate.tariff != luna.pricing.revision.tariff:
            raise RuntimeError("Stored DB provider_rates row missing or drifted for gpt-6-luna.")

        reservations_before = db.read(
            lambda c: int(c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
        )
        quick_check = db.read(lambda c: str(c.execute("PRAGMA quick_check").fetchone()[0]))
        if quick_check != "ok":
            raise RuntimeError(f"SQLite quick_check failed: {quick_check}")

    baseline = {
        "month": month,
        "settled_before_micro_usd": balance.settled,
        "held_before_micro_usd": balance.held,
        "available_before_micro_usd": balance.available,
        "open_holds_before": open_holds,
        "reservations_before": reservations_before,
        "rate_id": str(luna.pricing.revision.id),
    }
    preflight_info = {
        "attestation_eligible": att.eligible,
        "executable_sha256": att.executable_sha256,
        "enforcer_sha256": att.wfp_enforcer_sha256,
        "appcontainer_profile": att.appcontainer_profile,
        "appcontainer_sid": att.appcontainer_sid,
        "broker_endpoint": att.broker_endpoint,
        "wfp_verified": att.wfp_verified,
        "wfp_sublayer_weight": att.wfp_sublayer_weight,
        "wfp_filter_count": att.wfp_filter_count,
        "wfp_policy_digest": att.wfp_policy_digest,
        "profile_key": PROFILE_KEY,
        "model": luna.destination.model,
        "rate_id": str(luna.pricing.revision.id),
        "bound_per_req_micro_usd": bound_one,
        "bound_four_reqs_micro_usd": bound_one * MAX_REQUESTS,
        "spend_cap_micro_usd": SPEND_CAP_MICRO_USD,
        "max_requests": MAX_REQUESTS,
        "max_input_tokens": MAX_INPUT_TOKENS,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "deadline_seconds": DEADLINE_SECONDS,
        "openai_key_valid": True,
        "angular_dist_ready": True,
        "chrome_ready": True,
        "demo_pricing_clear": True,
        "quick_check": quick_check,
        **baseline,
    }
    return preflight_info, settings, baseline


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
            "text: (document.body?.innerText || '').slice(0, 800) })"
        )
        raise TimeoutError(
            f"Timed out waiting for {label}; diag={diag}; "
            f"console={self.console_errors}; exc={self.exceptions}"
        )


def _fetch_task_detail(
    http: httpx.Client, port: int, owner_token: str, task_id: str | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    headers = {
        "Host": "127.0.0.1:8000",
        "Authorization": f"Bearer {owner_token}",
    }
    list_res = http.get(f"http://127.0.0.1:{port}/api/v1/coding/tasks", headers=headers)
    list_res.raise_for_status()
    payload = list_res.json()
    tasks: list[dict[str, Any]] = payload if isinstance(payload, list) else payload.get("tasks", [])
    target_id = task_id or (tasks[0]["task_id"] if tasks else None)
    detail: dict[str, Any] | None = None
    if target_id:
        det_res = http.get(
            f"http://127.0.0.1:{port}/api/v1/coding/tasks/{target_id}", headers=headers
        )
        det_res.raise_for_status()
        detail = det_res.json()
    return tasks, detail


async def _run_live(
    preflight_info: dict[str, Any], settings: Settings, baseline: dict[str, Any]
) -> dict[str, Any]:
    owner_token = settings.local_api_token.get_secret_value()
    month = str(baseline["month"])

    # Create disposable demo repository under workspace/demo-pricing.
    DEMO_DIR.mkdir(parents=True, exist_ok=False)
    orig_file = DEMO_DIR / "pricing_calc.py"
    test_file = DEMO_DIR / "test_pricing_calc.py"
    git_dir = DEMO_DIR / ".git"
    git_config = git_dir / "config"

    chrome_proc: subprocess.Popen[bytes] | None = None
    sock: socket.socket | None = None
    server: uvicorn.Server | None = None
    srv_thr: threading.Thread | None = None
    task_detail: dict[str, Any] | None = None
    task_list: list[dict[str, Any]] = []
    csp_violations: list[str] = []
    console_errors: list[str] = []
    exceptions: list[str] = []
    host_unittest_rc: int | None = None
    host_unittest_out = ""
    unchanged_after_proposal = False
    unchanged_after_execution = False
    patched_after_apply = False
    restored_after_rollback = False
    git_config_unchanged_after_exec = False
    git_config_unchanged_after_apply = False
    demo_removed = False

    try:
        orig_file.write_text(_BUGGY_MODULE, encoding="utf-8")
        test_file.write_text(_TEST_MODULE, encoding="utf-8")
        git_dir.mkdir()
        git_config.write_text(_GIT_CONFIG, encoding="utf-8")
        git_config_before_sha = _sha256_file(git_config)

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        sock.set_inheritable(False)

        with (
            tempfile.TemporaryDirectory(prefix="p304c-live-chrome-") as chrome_td,
            open_durable_live_ledger(settings, project_root=REPO_ROOT) as db,
        ):
            tmp = Path(chrome_td)
            # NO mock transport, NO mock attestation: real production code path.
            app = create_app(
                settings,
                db,
                workspace_root=REPO_ROOT / "workspace",
                angular_dist_dir=ANGULAR_DIST,
            )
            config = uvicorn.Config(app, log_level="warning", lifespan="on")
            server = uvicorn.Server(config)

            srv_thr = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
            srv_thr.start()

            try:
                with httpx.Client(trust_env=False, timeout=5.0) as http:
                    deadline = time.monotonic() + 20.0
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
                        raise RuntimeError("Ephemeral live FastAPI server failed health check.")

                    pair_res = http.post(
                        f"http://127.0.0.1:{port}/api/v1/auth/pairings",
                        headers={
                            "Host": "127.0.0.1:8000",
                            "Authorization": f"Bearer {owner_token}",
                            "Content-Type": "application/json",
                        },
                        content=b"{}",
                    )
                    if pair_res.status_code != 201:
                        raise RuntimeError(
                            f"Pairing mint failed ({pair_res.status_code}): {pair_res.text}"
                        )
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

                with httpx.Client(trust_env=False, timeout=5.0) as http:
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

                    # Stage 1: Pair browser session & open /coding.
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
                    await cdp.eval(
                        "(() => {"
                        "  const link = document.querySelector('a[href=\"/coding\"]');"
                        "  if (link) link.click();"
                        "})()"
                    )
                    await cdp.wait_for(
                        "document.body.innerText.includes('AVAILABLE · ATTESTED') && "
                        "document.body.innerText.includes('65532')",
                        "live attested Codex discovery (sublayer 65532)",
                        timeout_s=25.0,
                    )
                    initial_text = await cdp.eval("document.body.innerText")
                    if "SIMULATED PROVIDER" in initial_text:
                        raise RuntimeError("Unexpected SIMULATED PROVIDER badge in live mode!")

                    # Stage 2: Select demo-pricing, dry-run preview, and create R3 proposal.
                    await cdp.wait_for(
                        "(() => {"
                        "  const sel = document.querySelector('#ai-coding-workspace-select');"
                        "  if (!sel) return false;"
                        "  return Array.from(sel.options).some("
                        "    o => o.textContent.trim().startsWith('demo-pricing')"
                        "  );"
                        "})()",
                        "demo-pricing option in workspace selector",
                        timeout_s=15.0,
                    )
                    selected_ws = await cdp.eval(
                        "(() => {"
                        "  const sel = document.querySelector('#ai-coding-workspace-select');"
                        "  const opt = Array.from(sel.options).find("
                        "    o => o.textContent.trim().startsWith('demo-pricing')"
                        "  );"
                        "  if (!opt) return '';"
                        "  sel.value = opt.value;"
                        "  sel.dispatchEvent(new Event('change', { bubbles: true }));"
                        "  return opt.textContent.trim();"
                        "})()"
                    )
                    if not str(selected_ws).startswith("demo-pricing"):
                        raise RuntimeError(
                            f"Failed to select demo-pricing workspace: {selected_ws!r}"
                        )

                    await cdp.eval(
                        f"(() => {{"
                        f"  const paths = document.querySelector('#ai-coding-paths-input');"
                        f"  paths.value = 'pricing_calc.py';"
                        f"  paths.dispatchEvent(new Event('input', {{ bubbles: true }}));"
                        f"  const ver = document.querySelector('#ai-coding-verification-select');"
                        f"  ver.value = 'unittest';"
                        f"  ver.dispatchEvent(new Event('change', {{ bubbles: true }}));"
                        f"  const cap = document.querySelector('#ai-coding-cap-input');"
                        f"  cap.value = '50000';"
                        f"  cap.dispatchEvent(new Event('input', {{ bubbles: true }}));"
                        f"  const goal = document.querySelector('#ai-coding-goal-input');"
                        f"  goal.value = {json.dumps(GOAL_TEXT)};"
                        f"  goal.dispatchEvent(new Event('input', {{ bubbles: true }}));"
                        f"}})()"
                    )
                    await cdp.wait_for(
                        "(() => {"
                        "  const b = document.querySelector('#ai-coding-prepare-btn');"
                        "  return !!b && !b.disabled;"
                        "})()",
                        "prepare button enabled",
                        timeout_s=10.0,
                    )
                    await cdp.eval("document.querySelector('#ai-coding-prepare-btn').click()")
                    await cdp.wait_for(
                        "document.body.innerText.includes('ELIGIBLE · Ready for R3 proposal.')",
                        "dry-run policy preview ELIGIBLE",
                        timeout_s=20.0,
                    )
                    await cdp.wait_for(
                        "(() => {"
                        "  const b = document.querySelector('#ai-coding-create-btn');"
                        "  return !!b && !b.disabled;"
                        "})()",
                        "create proposal button enabled",
                        timeout_s=10.0,
                    )
                    await cdp.eval("document.querySelector('#ai-coding-create-btn').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-approve-exec-btn')",
                        "Stage 3 R3 execution approval card",
                        timeout_s=20.0,
                    )
                    unchanged_after_proposal = "// 10" in orig_file.read_text(encoding="utf-8")
                    if not unchanged_after_proposal:
                        raise RuntimeError("Original file modified during proposal stage!")
                    if _sha256_file(git_config) != git_config_before_sha:
                        raise RuntimeError(".git/config modified during proposal stage!")

                    # Stage 3-6: Approve single-use R3 execution -> real Codex + real gpt-6-luna!
                    await cdp.eval("document.querySelector('#ai-coding-approve-exec-btn').click()")
                    outcome_kind = await cdp.wait_for(
                        "(() => {"
                        "  if (document.querySelector('#ai-coding-apply-btn')) return 'ready';"
                        "  const card = document.querySelector('#ai-coding-active-task');"
                        "  const txt = card ? card.innerText : '';"
                        "  if (txt.includes('\\nFAILED\\n') || txt.includes(' FAILED '))"
                        "    return 'failed';"
                        "  if (txt.includes('TIMED_OUT')) return 'timed_out';"
                        "  if (txt.includes('CANCELLED')) return 'cancelled';"
                        "  return '';"
                        "})()",
                        "Stage 7 apply approval OR terminal outcome",
                        timeout_s=85.0,
                    )

                    # Fetch task detail immediately for diagnostics regardless of outcome.
                    with httpx.Client(trust_env=False, timeout=5.0) as http:
                        task_list, task_detail = _fetch_task_detail(http, port, owner_token)

                    if outcome_kind != "ready":
                        raise RuntimeError(
                            f"Live coding task ended in non-ready state '{outcome_kind}' "
                            "(NO retry performed): "
                            f"detail={json.dumps(task_detail)}"
                        )

                    review_text = await cdp.eval("document.body.innerText")
                    if "SIMULATED PROVIDER" in review_text:
                        raise RuntimeError(
                            "Unexpected SIMULATED PROVIDER badge after live execution!"
                        )
                    if "Untrusted Diff" not in review_text:
                        raise RuntimeError("Missing 'Untrusted Diff' heading in review UI!")
                    if "PASSED" not in review_text:
                        raise RuntimeError("Missing 'PASSED' verification badge in review UI!")
                    if "Ran 3 tests" not in review_text:
                        raise RuntimeError("Missing 'Ran 3 tests' output excerpt in review UI!")

                    unchanged_after_execution = (
                        orig_file.read_text(encoding="utf-8") == _BUGGY_MODULE
                    )
                    git_config_unchanged_after_exec = (
                        _sha256_file(git_config) == git_config_before_sha
                    )
                    if not unchanged_after_execution:
                        raise RuntimeError(
                            "Auto-apply detected! pricing_calc.py changed before Stage 7 approval."
                        )
                    if not git_config_unchanged_after_exec:
                        raise RuntimeError(".git/config changed during execution!")

                    # Stage 7: Explicit single-use R3 apply approval (demo-pricing only).
                    await cdp.eval("document.querySelector('#ai-coding-apply-btn').click()")
                    confirm = "[role=alertdialog] footer .ai-btn--primary"
                    await cdp.wait_for(
                        f"!!document.querySelector('{confirm}')", "apply confirmation (UI-01)"
                    )
                    await cdp.eval(f"document.querySelector('{confirm}').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-coding-rollback-btn')",
                        "rollback button after explicit patch apply",
                        timeout_s=15.0,
                    )
                    after_apply_text = orig_file.read_text(encoding="utf-8")
                    patched_after_apply = (
                        "// 100" in after_apply_text and "// 10" not in after_apply_text
                    )
                    git_config_unchanged_after_apply = (
                        _sha256_file(git_config) == git_config_before_sha
                    )
                    if not patched_after_apply:
                        raise RuntimeError(
                            "pricing_calc.py did not contain '// 100' after explicit apply!"
                        )
                    if not git_config_unchanged_after_apply:
                        raise RuntimeError(".git/config changed during patch apply!")

                    # Independent host unittest verification on patched disposable demo-pricing.
                    test_proc = subprocess.run(
                        [sys.executable, "-m", "unittest", "test_pricing_calc.py"],
                        cwd=DEMO_DIR,
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                    host_unittest_rc = test_proc.returncode
                    host_unittest_out = (test_proc.stderr or test_proc.stdout)[-500:]
                    if (
                        host_unittest_rc != 0
                        or "Ran 3 tests" not in host_unittest_out
                        or "OK" not in host_unittest_out
                    ):
                        raise RuntimeError(
                            f"Host unittest failed after apply: rc={host_unittest_rc}, "
                            f"out={host_unittest_out}"
                        )

                    # Explicit rollback on disposable demo-pricing to verify clean restore.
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
                    restored_after_rollback = orig_file.read_text(encoding="utf-8") == _BUGGY_MODULE
                    if not restored_after_rollback:
                        raise RuntimeError(
                            "pricing_calc.py was not restored to exact original bytes on rollback!"
                        )

                    # Re-fetch final task detail after apply + rollback.
                    with httpx.Client(trust_env=False, timeout=5.0) as http:
                        tid = str(task_detail["task_id"]) if task_detail else None
                        task_list, task_detail = _fetch_task_detail(http, port, owner_token, tid)

                    csp_violations = list(await cdp.eval("window.__cspViolations || []"))
                    console_errors = list(cdp.console_errors)
                    exceptions = list(cdp.exceptions)
                    await cdp.call("Browser.close")
            finally:
                if chrome_proc is not None and chrome_proc.poll() is None:
                    chrome_proc.terminate()
                    try:
                        chrome_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        chrome_proc.kill()
                if server is not None:
                    server.should_exit = True
                if srv_thr is not None:
                    srv_thr.join(timeout=5)

            # Inspect durable SQLite ledger after server stops cleanly.
            tid_str = str(task_detail["task_id"]) if task_detail else ""
            task_reservations = db.read(
                lambda c: [
                    dict(row)
                    for row in c.execute(
                        "SELECT id, status, maximum, provider_request_id "
                        "FROM budget_reservations WHERE task_id = ? ORDER BY created_at",
                        (tid_str,),
                    ).fetchall()
                ]
            )
            task_usage = db.read(
                lambda c: [
                    dict(row)
                    for row in c.execute(
                        "SELECT u.reservation_id, u.input_tokens, u.cached_input_tokens, "
                        "u.output_tokens, u.reasoning_output_tokens, u.charge "
                        "FROM model_usage u JOIN budget_reservations r ON r.id = u.reservation_id "
                        "WHERE r.task_id = ? ORDER BY u.settled_at",
                        (tid_str,),
                    ).fetchall()
                ]
            )
            task_audits = db.read(
                lambda c: [
                    dict(row)
                    for row in c.execute(
                        "SELECT event_code, actor, evidence_refs, occurred_at "
                        "FROM audit_events WHERE task_id = ? ORDER BY occurred_at",
                        (tid_str,),
                    ).fetchall()
                ]
            )
            open_holds_after = db.read(
                lambda c: int(c.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0])
            )
            reservations_after = db.read(
                lambda c: int(c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
            )
            post_balance = db.read(lambda c: LedgerRecords(c).balance(month))
            quick_check_after = db.read(
                lambda c: str(c.execute("PRAGMA quick_check").fetchone()[0])
            )
    finally:
        if sock is not None:
            sock.close()
        if DEMO_DIR.exists():
            shutil.rmtree(DEMO_DIR)
        demo_removed = not DEMO_DIR.exists()

    assert task_detail is not None
    tel = task_detail.get("telemetry") or {}
    ver = task_detail.get("verification") or {}
    settled_delta = post_balance.settled - int(baseline["settled_before_micro_usd"])
    tel_settled = int(tel.get("settled_micro_usd", -1))

    checks = {
        "csp_zero": len(csp_violations) == 0,
        "console_errors_zero": len(console_errors) == 0,
        "exceptions_zero": len(exceptions) == 0,
        "not_simulated": task_detail.get("simulated_provider") is False,
        "status_rolled_back": task_detail.get("status") == "rolled_back",
        "verification_passed": ver.get("passed") is True,
        "requests_within_cap": 1 <= int(tel.get("requests_forwarded", 0)) <= MAX_REQUESTS,
        "spend_within_cap": 0 < tel_settled <= SPEND_CAP_MICRO_USD,
        "ledger_delta_matches_telemetry": settled_delta == tel_settled,
        "zero_uncertain_holds": int(tel.get("uncertain_holds", -1)) == 0,
        "zero_incomplete_responses": int(tel.get("incomplete_responses", -1)) == 0,
        "open_holds_zero": open_holds_after == 0 and post_balance.held == 0,
        "unchanged_after_proposal": unchanged_after_proposal,
        "unchanged_after_execution": unchanged_after_execution,
        "patched_after_apply": patched_after_apply,
        "host_unittest_passed": host_unittest_rc == 0,
        "restored_after_rollback": restored_after_rollback,
        "git_config_unchanged": git_config_unchanged_after_exec
        and git_config_unchanged_after_apply,
        "demo_cleaned_up": demo_removed,
        "quick_check_ok": quick_check_after == "ok",
    }
    report: dict[str, Any] = {
        "passed": all(checks.values()),
        "checks": checks,
        "preflight": preflight_info,
        "task_id": task_detail.get("task_id"),
        "task_status": task_detail.get("status"),
        "task_count": len(task_list),
        "simulated_provider": task_detail.get("simulated_provider"),
        "execution_approval": task_detail.get("execution_approval"),
        "apply_approval": task_detail.get("apply_approval"),
        "patch_digest": task_detail.get("patch_digest"),
        "proposed_changes": [
            {
                "path": ch.get("path"),
                "kind": ch.get("kind"),
                "before_sha256": ch.get("before_sha256"),
                "after_sha256": ch.get("after_sha256"),
                "added_lines": ch.get("added_lines"),
                "removed_lines": ch.get("removed_lines"),
                "unified_diff": ch.get("unified_diff"),
            }
            for ch in (task_detail.get("proposed_changes") or [])
        ],
        "verification": ver,
        "telemetry": tel,
        "agent_summary": str(task_detail.get("summary") or "")[:512],
        "host_unittest_rc": host_unittest_rc,
        "host_unittest_output": host_unittest_out,
        "csp_violations": csp_violations,
        "console_errors": console_errors,
        "exceptions": exceptions,
        "ledger": {
            "month": month,
            "settled_before_micro_usd": baseline["settled_before_micro_usd"],
            "settled_after_micro_usd": post_balance.settled,
            "settled_delta_micro_usd": settled_delta,
            "held_after_micro_usd": post_balance.held,
            "available_after_micro_usd": post_balance.available,
            "open_holds_after": open_holds_after,
            "reservations_before": baseline["reservations_before"],
            "reservations_after": reservations_after,
            "quick_check_after": quick_check_after,
            "task_reservations": task_reservations,
            "task_usage": task_usage,
            "task_audits": task_audits,
        },
    }
    if contains_credential(json.dumps(report)):
        raise RuntimeError("Credential pattern detected in sanitized report output!")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run", action="store_true", help="Run read-only preflight checks only."
    )
    group.add_argument(
        "--execute-authorized-fresh-r3",
        action="store_true",
        help="Execute the single owner-authorized fresh R3 live browser qualification.",
    )
    args = parser.parse_args()

    now = datetime.now(UTC)
    preflight_info, settings, baseline = _preflight(now)
    if not args.execute_authorized_fresh_r3:
        out = {"mode": "dry-run", "dry_run_passed": True, **preflight_info}
        if contains_credential(json.dumps(out)):
            raise RuntimeError("Credential pattern detected in dry-run output!")
        print(json.dumps(out, indent=2))
        return 0

    report = asyncio.run(_run_live(preflight_info, settings, baseline))
    print(json.dumps(report, indent=2))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
