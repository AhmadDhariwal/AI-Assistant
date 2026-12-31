"""Bounded live qualification runner for P3-05E Items A & B on Studio v3.1.

Drives the real Angular Studio v3.1 production bundle through the real Studio cloud
launcher (``ap-clp``) in headless Chromium against ``data/assistant.db`` (upgraded
from v3 to v5 with a verified backup) and executes:

- Authorization A: 1 real DeepSeek Flash structured planning request (max $0.001229,
  max 2,048 in / 512 out tokens, zero retries, zero auto-execution).
- Authorization B: 1 connected research-to-synthesis workflow (max 1 Tavily free-tier
  search credit, max 2 guarded HTTPS fetch attempts on official Python docs origins,
  max 1 DeepSeek Flash grounded synthesis request, max $0.001229, zero retries).
- Live application performance & 30s steady-state idle resource sampling.
- Graceful ``ap-stop`` shutdown, ``ap-clp`` restart persistence check (remembered
  device cookie + stored workflows without replaying requests/approvals), and final
  ``ap-stop``.

Item C (real Codex coding task) is strictly excluded from this runner.

Defaults to ``--dry-run`` (read-only preflight, zero network/API spend).
Requires explicit ``--execute-authorized-ab`` to execute live calls once.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import time
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import websockets

from ai_assistant.api import plan_contract
from ai_assistant.api.planning import Workflow, build_steps, classify
from ai_assistant.api.services import live_wire_limit
from ai_assistant.config import load_live_chat_settings
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.profiles import get_live_chat_profile

REPO_ROOT = Path(__file__).resolve().parents[1]
ANGULAR_DIST = REPO_ROOT / "frontend" / "dist" / "ai-assistant" / "browser"
CHROME_EXE = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
DB_PATH = REPO_ROOT / "data" / "assistant.db"
OWNER_DB_PATH = REPO_ROOT / "data" / "assistant.db.owner.db"
SCREENSHOT_DIR = REPO_ROOT / "docs" / "frontend" / "assets" / "screenshots" / "p3-05e-live"
REPORT_PATH = REPO_ROOT / "artifacts" / "p305e-live-report.json"

PROFILE_KEY = "deepseek-flash-nonthinking-2026-12"
EXPECTED_MAX_PER_REQ_MICRO_USD = 1_229
COMBINED_CAP_MICRO_USD = 2_458
EXPECTED_MAX_REQUESTS = 2

ITEM_A_OBJECTIVE = (
    "Inspect the demonstration project's documentation, identify its authentication "
    "approach, research an improvement and propose a verified implementation plan."
)
ITEM_B_OBJECTIVE = (
    "Research Python PEP 695 type parameter syntax in official Python documentation "
    "and synthesize a concise cited explanation."
)


# ---------------------------------------------------------------------------
# Windows process memory & CPU sampling (no extra dependencies)
# ---------------------------------------------------------------------------

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def _filetime_to_seconds(ft: _FILETIME) -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 10_000_000.0


def _sample_process(pid: int) -> dict[str, float] | None:
    if os.name != "nt" or pid <= 0:
        return None
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, pid)
    if not handle:
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        mem = _PROCESS_MEMORY_COUNTERS_EX()
        mem.cb = ctypes.sizeof(mem)
        ok_mem = bool(psapi.GetProcessMemoryInfo(handle, ctypes.byref(mem), mem.cb))
        creation = _FILETIME()
        exit_t = _FILETIME()
        kernel_t = _FILETIME()
        user_t = _FILETIME()
        ok_cpu = bool(
            kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_t),
                ctypes.byref(kernel_t),
                ctypes.byref(user_t),
            )
        )
        if not ok_mem and not ok_cpu:
            return None
        mib = 1024.0 * 1024.0
        return {
            "working_set_mib": round(mem.WorkingSetSize / mib, 2) if ok_mem else 0.0,
            "peak_working_set_mib": round(mem.PeakWorkingSetSize / mib, 2) if ok_mem else 0.0,
            "private_mib": round(mem.PrivateUsage / mib, 2) if ok_mem else 0.0,
            "cpu_seconds": round(_filetime_to_seconds(kernel_t) + _filetime_to_seconds(user_t), 4)
            if ok_cpu
            else 0.0,
        }
    finally:
        kernel32.CloseHandle(handle)


def powershell_environment() -> dict[str, str]:
    """Without the module folders of PowerShell 7, which Windows PowerShell 5.1 cannot load."""
    return {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}


def _port_8000_pid() -> int | None:
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "(Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue "
            "| Select-Object -First 1 -ExpandProperty OwningProcess)",
        ],
        env=powershell_environment(),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    val = res.stdout.strip()
    return int(val) if val.isdigit() else None


def _is_port_8000_free() -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 8000))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _db_ro_snapshot() -> dict[str, Any]:
    with sqlite3.connect(f"file:///{DB_PATH.as_posix()}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        integrity = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        holds = int(conn.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0])
        unsettled = int(
            conn.execute(
                "SELECT COUNT(*) FROM budget_reservations WHERE status != 'SETTLED' "
                "AND status != 'RELEASED'"
            ).fetchone()[0]
        )
        res_total = int(conn.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
        settled_2026_12 = int(
            conn.execute(
                "SELECT COALESCE(SUM(u.charge), 0) FROM model_usage u "
                "JOIN budget_reservations r ON r.id = u.reservation_id "
                "WHERE substr(r.created_at, 1, 7) = '2026-12'"
            ).fetchone()[0]
        )
        active_tasks = int(
            conn.execute(
                "SELECT COUNT(*) FROM tasks "
                "WHERE status NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'BLOCKED')"
            ).fetchone()[0]
        )
        pending_approvals = int(
            conn.execute("SELECT COUNT(*) FROM approvals WHERE status = 'PENDING'").fetchone()[0]
        )
        stop_latched = int(conn.execute("SELECT stop_latched FROM system_control").fetchone()[0])
        workflows = (
            int(conn.execute("SELECT COUNT(*) FROM workflows").fetchone()[0])
            if "workflows" in tables
            else 0
        )
        recent_res = [
            dict(r)
            for r in conn.execute(
                "SELECT id, status, maximum, provider_request_id, turn_id, created_at "
                "FROM budget_reservations ORDER BY created_at DESC LIMIT 6"
            ).fetchall()
        ]
        recent_usage = [
            dict(r)
            for r in conn.execute(
                "SELECT u.reservation_id, u.input_tokens, u.cached_input_tokens, "
                "u.output_tokens, u.reasoning_output_tokens, u.charge, u.settled_at "
                "FROM model_usage u ORDER BY u.settled_at DESC LIMIT 6"
            ).fetchall()
        ]
        workflow_rows = (
            [
                {
                    "id": str(r["id"]),
                    "conversation_id": str(r["conversation_id"]),
                    "status": str(r["status"]),
                    "revision": int(r["revision"]),
                    "updated_at": str(r["updated_at"]),
                    "snapshot": json.loads(str(r["snapshot"])),
                }
                for r in conn.execute(
                    "SELECT id, conversation_id, status, revision, updated_at, snapshot "
                    "FROM workflows ORDER BY updated_at DESC LIMIT 6"
                ).fetchall()
            ]
            if "workflows" in tables
            else []
        )
        recent_messages = [
            dict(r)
            for r in conn.execute(
                "SELECT conversation_id, role, content, provider, model, disposition, "
                "created_at FROM conversation_messages "
                "WHERE role = 'assistant' ORDER BY sequence DESC LIMIT 4"
            ).fetchall()
        ]
        recent_audits = [
            dict(r)
            for r in conn.execute(
                "SELECT event_code, actor, task_id, evidence_refs, occurred_at "
                "FROM audit_events ORDER BY rowid DESC LIMIT 20"
            ).fetchall()
        ]
        return {
            "integrity": integrity,
            "schema_version": version,
            "open_holds": holds,
            "unsettled_reservations": unsettled,
            "reservations_total": res_total,
            "settled_2026_12_micro_usd": settled_2026_12,
            "active_tasks": active_tasks,
            "pending_approvals": pending_approvals,
            "stop_latched": stop_latched,
            "workflows_count": workflows,
            "recent_reservations": recent_res,
            "recent_usage": recent_usage,
            "workflow_rows": workflow_rows,
            "recent_messages": recent_messages,
            "recent_audits": recent_audits,
        }


def _studio_status() -> str:
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "Import-Module '.\\scripts\\Studio.psm1' -DisableNameChecking; ap-status",
        ],
        env=powershell_environment(),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return res.stdout.strip()


def _studio_stop() -> tuple[int, str, float]:
    t0 = time.perf_counter()
    res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "Import-Module '.\\scripts\\Studio.psm1' -DisableNameChecking; ap-stop",
        ],
        env=powershell_environment(),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if _is_port_8000_free():
            break
        time.sleep(0.15)
    elapsed = round(time.perf_counter() - t0, 3)
    return res.returncode, (res.stdout + res.stderr).strip(), elapsed


def _wait_health(timeout_s: float = 35.0) -> float:
    t0 = time.perf_counter()
    deadline = time.monotonic() + timeout_s
    with httpx.Client(trust_env=False, timeout=1.5) as client:
        while time.monotonic() < deadline:
            try:
                r = client.get("http://127.0.0.1:8000/health")
                if r.status_code == 200 and r.text.strip() == '{"status":"ok"}':
                    return round(time.perf_counter() - t0, 3)
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    raise TimeoutError("Studio ap-clp failed to pass /health within deadline.")


def _launch_ap_clp() -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "Import-Module '.\\scripts\\Studio.psm1' -DisableNameChecking; ap-clp -NoBrowser",
        ],
        env=powershell_environment(),
        cwd=REPO_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def _request_pair_code_via_stdin(launcher: subprocess.Popen[str], timeout_s: float = 20.0) -> str:
    import re
    import threading
    from queue import Empty, Queue

    assert launcher.stdin is not None and launcher.stdout is not None
    lines: Queue[str] = Queue()

    def _pump() -> None:
        assert launcher.stdout is not None
        for line in launcher.stdout:
            lines.put(line)

    # Read synchronously in a thread until pairing code line appears.
    thr = threading.Thread(target=_pump, daemon=True)
    thr.start()
    launcher.stdin.write("pair\n")
    launcher.stdin.flush()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=0.25)
        except Empty:
            if launcher.poll() is not None:
                raise RuntimeError("ap-clp exited while waiting for pairing code.") from None
            continue
        match = re.search(r"One-use pairing code \(60 seconds\):\s*([A-Za-z0-9_-]{22})", line)
        if match:
            return match.group(1)
    raise TimeoutError("Timed out reading one-use pairing code from ap-clp.")


def _cleanup_owner_vault() -> list[str]:
    removed: list[str] = []
    for suffix in ("", "-wal", "-shm", ".lock"):
        candidate = Path(str(OWNER_DB_PATH) + suffix)
        if candidate.exists():
            candidate.unlink()
            removed.append(candidate.name)
    return removed


def _preflight(now: datetime) -> dict[str, Any]:
    if not ANGULAR_DIST.is_dir() or not (ANGULAR_DIST / "index.html").is_file():
        raise RuntimeError(f"Angular production dist missing: {ANGULAR_DIST}")
    has_p305e = any(
        "ai-planner-review" in js.read_text(encoding="utf-8", errors="ignore")
        for js in ANGULAR_DIST.glob("*.js")
    )
    if not has_p305e:
        raise RuntimeError("Angular dist is stale: missing 'ai-planner-review'.")
    if not CHROME_EXE.is_file():
        raise RuntimeError(f"Chrome executable not found: {CHROME_EXE}")
    if not _is_port_8000_free():
        raise RuntimeError("Port 8000 is occupied; stop existing instance before qualification.")
    if OWNER_DB_PATH.exists():
        raise RuntimeError(
            f"Owner vault already exists ({OWNER_DB_PATH}); refusing to overwrite it."
        )

    settings = load_live_chat_settings(
        REPO_ROOT / ".env",
        local_api_token=secrets.token_urlsafe(32),
    )
    if not settings.enable_live_chat:
        raise RuntimeError("ENABLE_LIVE_CHAT is false in .env; owner must set true first.")
    if not settings.has_live_chat_provider("deepseek"):
        raise RuntimeError("DeepSeek live chat provider is not configured/valid in .env.")
    if settings.tavily_api_key is None:
        raise RuntimeError("TAVILY_API_KEY is missing in .env.")

    profile = get_live_chat_profile(PROFILE_KEY, now)
    profile.pricing.effective(profile.destination, now)
    bound_one = profile.pricing.tariff.bound(
        profile.qualification_profile.input_tokens,
        profile.qualification_profile.output_tokens,
    )
    if bound_one != EXPECTED_MAX_PER_REQ_MICRO_USD:
        raise RuntimeError(
            f"Unexpected DeepSeek tariff bound: {bound_one} != {EXPECTED_MAX_PER_REQ_MICRO_USD}"
        )
    if bound_one * EXPECTED_MAX_REQUESTS > COMBINED_CAP_MICRO_USD:
        raise RuntimeError("Combined DeepSeek bound exceeds $0.002458 ceiling.")

    intent_a, actions_a = classify(ITEM_A_OBJECTIVE)
    wf_a = Workflow(
        id=uuid4(),
        conversation_id=uuid4(),
        objective=ITEM_A_OBJECTIVE,
        intent=intent_a,
        steps=build_steps(actions_a),
        allowed=["retrieve", "research", "synthesize", "code"],
        provider=None,
        model=None,
        workspace_id=None,
        created_at=now,
        updated_at=now,
        deadline=now,
        generation=0,
    )
    prompt_a = plan_contract.prompt(wf_a)
    wire_a = len(json.dumps(prompt_a, ensure_ascii=False).encode("utf-8"))
    wire_limit = live_wire_limit(profile)
    if wire_a + 200 > wire_limit:
        raise RuntimeError(
            f"Item A planning prompt exceeds wire limit: {wire_a + 200}>{wire_limit}"
        )

    db = _db_ro_snapshot()
    if db["integrity"] != ["ok"]:
        raise RuntimeError(f"DB integrity check failed: {db['integrity']}")
    if db["open_holds"] != 0 or db["unsettled_reservations"] != 0:
        raise RuntimeError(f"Open/unsettled reservations present: {db}")
    if db["active_tasks"] != 0 or db["pending_approvals"] != 0:
        raise RuntimeError(f"Active tasks or pending approvals present: {db}")
    if db["stop_latched"] != 0:
        raise RuntimeError("Durable Emergency Stop is latched.")

    return {
        "angular_dist_p305e": has_p305e,
        "chrome_ready": True,
        "port_8000_free": True,
        "owner_vault_absent": True,
        "enable_live_chat": True,
        "deepseek_ready": True,
        "tavily_present": True,
        "profile_key": PROFILE_KEY,
        "rate_id": str(profile.pricing.revision.id),
        "rate_effective_until": profile.pricing.revision.effective_until.isoformat(),
        "bound_per_req_micro_usd": bound_one,
        "combined_cap_micro_usd": COMBINED_CAP_MICRO_USD,
        "item_a_intent": intent_a,
        "item_a_actions": actions_a,
        "item_a_prompt_wire_bytes": wire_a,
        "item_a_prompt_with_margin_bytes": wire_a + 200,
        "deepseek_wire_limit_bytes": wire_limit,
        "db_before": {
            "schema_version": db["schema_version"],
            "integrity": db["integrity"],
            "settled_2026_12_micro_usd": db["settled_2026_12_micro_usd"],
            "reservations_total": db["reservations_total"],
            "open_holds": db["open_holds"],
            "unsettled_reservations": db["unsettled_reservations"],
            "workflows_count": db["workflows_count"],
        },
        "studio_status": _studio_status(),
    }


class _CdpSession:
    def __init__(self, ws: Any) -> None:
        self._ws = ws
        self._seq = 0
        self.console_errors: list[str] = []
        self.exceptions: list[str] = []
        self.log_errors: list[str] = []

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._seq += 1
        cid = self._seq
        await self._ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=25.0)
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                result = msg.get("result", {})
                return dict(result) if isinstance(result, dict) else {}
            evt_method = msg.get("method")
            p = msg.get("params", {})
            if evt_method == "Runtime.consoleAPICalled" and p.get("type") == "error":
                text = " ".join(
                    str(a.get("value") or a.get("description") or "") for a in p.get("args", [])
                )
                self.console_errors.append(text[:300])
            elif evt_method == "Runtime.exceptionThrown":
                desc = str(p.get("exceptionDetails", {}).get("text", "exception"))
                self.exceptions.append(desc[:300])
            elif evt_method == "Log.entryAdded" and p.get("entry", {}).get("level") == "error":
                entry = p.get("entry", {})
                self.log_errors.append(
                    f"{entry.get('source', '')}: {str(entry.get('text', ''))[:240]}"
                )

    async def eval(self, expression: str) -> Any:
        res = await self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS error: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    async def wait_for(self, expression: str, label: str, timeout_s: float = 40.0) -> Any:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            val = await self.eval(expression)
            if val:
                return val
            await asyncio.sleep(0.15)
        diag = await self.eval(
            "JSON.stringify({ url: location.href, csp: window.__cspViolations || [], "
            "text: (document.body?.innerText || '').slice(0, 900) })"
        )
        raise TimeoutError(
            f"Timed out waiting for {label}; diag={diag}; "
            f"console={self.console_errors}; exc={self.exceptions}"
        )

    async def screenshot(self, path: Path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        res = await self.call("Page.captureScreenshot", {"format": "png"})
        path.write_bytes(base64.b64decode(res["data"]))
        return str(path.relative_to(REPO_ROOT)).replace("\\", "/")

    async def click_button_text(self, text: str, scope_js: str = "document") -> None:
        await self.wait_for(
            f"(() => {{"
            f"  const b = [...{scope_js}.querySelectorAll('button')]"
            f"    .find(x => x.textContent.includes({json.dumps(text)}) && !x.disabled);"
            f"  return !!b;"
            f"}})()",
            f"button '{text}' enabled",
            timeout_s=20.0,
        )
        await self.eval(
            f"(() => {{"
            f"  const b = [...{scope_js}.querySelectorAll('button')]"
            f"    .find(x => x.textContent.includes({json.dumps(text)}) && !x.disabled);"
            f"  b.click();"
            f"}})()"
        )

    async def set_input(self, selector: str, value: str) -> None:
        await self.wait_for(f"!!document.querySelector({json.dumps(selector)})", selector)
        await self.eval(
            f"(() => {{"
            f"  const el = document.querySelector({json.dumps(selector)});"
            f"  el.value = {json.dumps(value)};"
            f"  el.dispatchEvent(new Event('input', {{ bubbles: true }}));"
            f"}})()"
        )

    async def set_select(self, selector: str, value: str) -> None:
        await self.wait_for(
            f"(() => {{"
            f"  const s = document.querySelector({json.dumps(selector)} + ':not(:disabled)');"
            f"  return !!s && [...s.options].some("
            f"    o => o.value === {json.dumps(value)} && !o.disabled"
            f"  );"
            f"}})()",
            f"{selector}={value}",
            timeout_s=20.0,
        )
        await self.eval(
            f"(() => {{"
            f"  const s = document.querySelector({json.dumps(selector)});"
            f"  s.value = {json.dumps(value)};"
            f"  s.dispatchEvent(new Event('change', {{ bubbles: true }}));"
            f"}})()"
        )


def _launch_chrome(profile: Path) -> subprocess.Popen[bytes]:
    port_file = profile / "DevToolsActivePort"
    port_file.unlink(missing_ok=True)
    proc = subprocess.Popen(
        [
            str(CHROME_EXE),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-extensions",
            "--window-size=1440,900",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        if port_file.is_file():
            lines = port_file.read_text(encoding="utf-8").splitlines()
            if lines and lines[0].isdigit():
                return proc
        time.sleep(0.1)
    proc.terminate()
    raise RuntimeError("Chrome DevToolsActivePort unavailable.")


def _chrome_ws_url(profile: Path) -> str:
    dt_port = (profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0]
    with httpx.Client(trust_env=False, timeout=5.0) as http:
        targets = http.get(f"http://127.0.0.1:{dt_port}/json/list").json()
    return str(next(t["webSocketDebuggerUrl"] for t in targets if t.get("type") == "page"))


async def _init_cdp(cdp: _CdpSession) -> None:
    await cdp.call("Page.enable")
    await cdp.call("Runtime.enable")
    await cdp.call("Log.enable")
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


async def _run_live(preflight_info: dict[str, Any], *, run_item_a: bool = True) -> dict[str, Any]:
    temp_password = "TempQual-" + secrets.token_urlsafe(16)
    db_before = _db_ro_snapshot()
    launcher: subprocess.Popen[str] | None = None
    chrome: subprocess.Popen[bytes] | None = None
    screenshots: list[str] = []
    timings: dict[str, float] = {}
    samples: list[dict[str, Any]] = []
    idle_samples: list[dict[str, float]] = []
    active_summary: dict[str, float] = {}
    item_a: dict[str, Any] = {}
    item_b: dict[str, Any] = {}
    restart_info: dict[str, Any] = {}
    csp_all: list[str] = []
    console_all: list[str] = []
    exc_all: list[str] = []
    log_all: list[str] = []
    removed_vault: list[str] = []

    with tempfile.TemporaryDirectory(prefix="p305e-live-chrome-") as chrome_td:
        profile_dir = Path(chrome_td) / "chrome-profile"
        profile_dir.mkdir(parents=True)
        try:
            # --- Boot #1 via real ap-clp ---
            t_boot = time.perf_counter()
            launcher = _launch_ap_clp()
            timings["startup_health_s"] = _wait_health(timeout_s=40.0)
            timings["boot_total_s"] = round(time.perf_counter() - t_boot, 3)
            server_pid = _port_8000_pid()
            if server_pid is None:
                raise RuntimeError("Could not locate listening PID on port 8000.")
            if s := _sample_process(server_pid):
                samples.append({"phase": 0.0, **s})

            pair_code = _request_pair_code_via_stdin(launcher)
            chrome = _launch_chrome(profile_dir)
            ws_url = _chrome_ws_url(profile_dir)

            async with websockets.connect(ws_url, max_size=8 * 1024 * 1024) as ws:
                cdp = _CdpSession(ws)
                await _init_cdp(cdp)
                await cdp.call("Page.navigate", {"url": "http://127.0.0.1:8000/chat"})
                await cdp.wait_for("!!document.querySelector('#owner-password')", "sign-in screen")

                # Owner enrollment & remembered-device sign-in.
                t_signin = time.perf_counter()
                await cdp.click_button_text("Create owner account")
                await cdp.set_input("#ai-pairing-code", pair_code)
                await cdp.set_input("#owner-password", temp_password)
                await cdp.eval("document.querySelector('[name=remember]')?.click()")
                await cdp.wait_for(
                    "!!document.querySelector('#ai-pair-submit:not(:disabled)')",
                    "enroll submit enabled",
                )
                await cdp.eval("document.querySelector('#ai-pair-submit').click()")
                await cdp.wait_for(
                    "!!document.querySelector('#ai-composer-input')", "authenticated chat shell"
                )
                timings["owner_signin_s"] = round(time.perf_counter() - t_signin, 3)
                del pair_code

                # Check provider discovery (DeepSeek present; no fabricated local execution).
                model_options = await cdp.eval(
                    "[...document.querySelectorAll('#ai-model-select option')]"
                    ".map(o => ({ value: o.value, text: o.textContent.trim(), "
                    "disabled: o.disabled }))"
                )
                if s := _sample_process(server_pid):
                    samples.append({"phase": 1.0, **s})

                # ===========================================================
                # AUTHORIZATION A — Real Intelligent Planning (1 DeepSeek req)
                # ===========================================================
                active_start_t = time.perf_counter()
                active_start_sample = _sample_process(server_pid)
                db_after_a = db_before
                if run_item_a:
                    if active_start_sample:
                        samples.append({"phase": "pre_a", **active_start_sample})
                    await cdp.set_select("#ai-mode-select", "auto")
                    await cdp.set_input("#ai-composer-input", ITEM_A_OBJECTIVE)
                    await cdp.wait_for(
                        "!!document.querySelector('#ai-send-btn:not(:disabled)')",
                        "send btn enabled",
                    )
                    await cdp.eval("document.querySelector('#ai-send-btn').click()")
                    await cdp.wait_for(
                        "document.querySelector('#ai-plan-state')?.textContent === 'preview'",
                        "Item A preview plan",
                        timeout_s=25.0,
                    )
                    initial_steps = await cdp.eval(
                        "[...document.querySelectorAll('.ai-plan-list > li')]"
                        ".map(li => li.innerText.trim())"
                    )
                    advice_text = await cdp.eval(
                        "document.querySelector('#ai-plan-advice')?.innerText || ''"
                    )

                    # Select DeepSeek planner and open consent review modal.
                    await cdp.set_select("#ai-planner-select", PROFILE_KEY)
                    await cdp.eval("document.querySelector('#ai-planner-review').click()")
                    await cdp.wait_for(
                        "!!document.querySelector('[role=alertdialog]')", "consent modal"
                    )
                    modal_text = await cdp.eval(
                        "document.querySelector('[role=alertdialog]').innerText"
                    )
                    if "Maximum reservation $0.001229" not in modal_text:
                        raise RuntimeError(
                            f"Unexpected Item A consent modal text: {modal_text[:500]}"
                        )
                    db_pre_a = _db_ro_snapshot()
                    if db_pre_a["reservations_total"] != db_before["reservations_total"]:
                        raise RuntimeError("Reservation created before Item A confirm!")

                    screenshots.append(
                        await cdp.screenshot(SCREENSHOT_DIR / "01-item-a-planning-consent.png")
                    )

                    # Confirm ONE planning request (zero retries!).
                    t_plan = time.perf_counter()
                    await cdp.click_button_text(
                        "Confirm", "document.querySelector('[role=alertdialog]')"
                    )
                    await cdp.wait_for(
                        "(() => {"
                        "  const el = document.querySelector('#ai-planning-state');"
                        "  const txt = el?.innerText || '';"
                        "  return txt.includes('applied') || txt.includes('rejected') || "
                        "    txt.includes('failed');"
                        "})()",
                        "Item A planning outcome",
                        timeout_s=95.0,
                    )
                    timings["item_a_planning_s"] = round(time.perf_counter() - t_plan, 3)
                    await cdp.wait_for(
                        "!document.querySelector('[role=alertdialog]')", "consent modal closed"
                    )
                    planning_state_text = await cdp.eval(
                        "document.querySelector('#ai-planning-state')?.innerText || ''"
                    )
                    plan_state_after_a = await cdp.eval(
                        "document.querySelector('#ai-plan-state')?.textContent || ''"
                    )
                    proposed_steps_a = await cdp.eval(
                        "[...document.querySelectorAll('.ai-plan-list > li')]"
                        ".map(li => li.innerText.trim())"
                    )
                    if plan_state_after_a != "preview":
                        raise RuntimeError(
                            "Item A plan did not stay in preview (auto-exec?): "
                            f"{plan_state_after_a}"
                        )

                    # Verify editable plan preview (non-executing edit/save).
                    await cdp.eval("document.querySelector('#ai-plan-edit')?.click()")
                    await cdp.wait_for("!!document.querySelector('#ai-plan-editor')", "plan editor")
                    edit_saved = False
                    has_step_0 = await cdp.eval("!!document.querySelector('#ai-plan-step-0')")
                    if has_step_0:
                        cur = str(
                            await cdp.eval("document.querySelector('#ai-plan-step-0').value || ''")
                        )
                        await cdp.set_input("#ai-plan-step-0", (cur or "authentication").strip())
                        await cdp.eval("document.querySelector('#ai-plan-save').click()")
                        await cdp.wait_for(
                            "(document.querySelector('#ai-plan-reason')?.innerText || '')"
                            ".includes('Edited by owner')",
                            "plan edited by owner",
                            timeout_s=15.0,
                        )
                        edit_saved = True

                    await cdp.eval(
                        "document.querySelector('#ai-plan')?.scrollIntoView({ block: 'start' })"
                    )
                    screenshots.append(
                        await cdp.screenshot(SCREENSHOT_DIR / "02-item-a-validated-plan.png")
                    )

                    db_after_a = _db_ro_snapshot()
                    delta_res_a = db_after_a["reservations_total"] - db_before["reservations_total"]
                    delta_spend_a = (
                        db_after_a["settled_2026_12_micro_usd"]
                        - db_before["settled_2026_12_micro_usd"]
                    )
                    item_a = {
                        "planning_state_text": planning_state_text,
                        "plan_state_after": plan_state_after_a,
                        "initial_steps_count": len(initial_steps),
                        "proposed_steps_count": len(proposed_steps_a),
                        "proposed_steps": proposed_steps_a,
                        "advice_excerpt": advice_text[:1200],
                        "modal_excerpt": modal_text[:1200],
                        "editable_plan_saved": edit_saved,
                        "latency_s": timings["item_a_planning_s"],
                        "reservations_delta": delta_res_a,
                        "settled_delta_micro_usd": delta_spend_a,
                        "open_holds": db_after_a["open_holds"],
                        "latest_reservation": db_after_a["recent_reservations"][0]
                        if delta_res_a > 0
                        else None,
                        "latest_usage": db_after_a["recent_usage"][0] if delta_res_a > 0 else None,
                    }
                    if delta_res_a > 1 or delta_spend_a > EXPECTED_MAX_PER_REQ_MICRO_USD:
                        raise RuntimeError(f"Item A exceeded authorized bounds: {item_a}")
                    if db_after_a["open_holds"] != 0:
                        raise RuntimeError(f"Item A left open holds: {db_after_a}")
                    if s := _sample_process(server_pid):
                        samples.append({"phase": "post_a", **s})
                else:
                    if active_start_sample:
                        samples.append({"phase": "pre_b", **active_start_sample})
                    item_a = {"skipped": True, "reason": "Already executed in prior single run."}

                # ===========================================================
                # AUTHORIZATION B — Connected Research & Synthesis
                # ===========================================================
                await cdp.click_button_text("New conversation")
                await cdp.wait_for(
                    "!!document.querySelector('[role=dialog] #ai-new-chat-name')",
                    "new conversation dialog",
                )
                await cdp.set_input(
                    "[role=dialog] #ai-new-chat-name", "P3-05E Live Research & Synthesis"
                )
                await cdp.eval(
                    "document.querySelector('[role=dialog] button[type=submit]')?.click()"
                )
                await cdp.wait_for(
                    "!document.querySelector('[role=dialog]') && "
                    "!document.querySelector('#ai-plan') && "
                    "!!document.querySelector('#ai-composer-input')",
                    "fresh conversation for Item B",
                )
                await cdp.set_select("#ai-model-select", PROFILE_KEY)
                await cdp.set_select("#ai-mode-select", "auto")
                await cdp.set_input("#ai-composer-input", ITEM_B_OBJECTIVE)
                await cdp.wait_for(
                    "!!document.querySelector('#ai-send-btn:not(:disabled)')", "send btn B"
                )
                await cdp.eval("document.querySelector('#ai-send-btn').click()")
                await cdp.wait_for(
                    "document.querySelector('#ai-plan-state')?.textContent === 'preview'",
                    "Item B preview plan",
                    timeout_s=25.0,
                )
                item_b_steps_initial = await cdp.eval(
                    "[...document.querySelectorAll('.ai-plan-list > li')]"
                    ".map(li => li.innerText.trim())"
                )
                await cdp.eval("document.querySelector('#ai-plan-start').click()")
                await cdp.wait_for(
                    "!!document.querySelector('#ai-step-query') && "
                    "!!document.querySelector('#ai-step-approve')",
                    "Item B research review step",
                    timeout_s=25.0,
                )
                research_review_text = await cdp.eval(
                    "document.querySelector('#ai-step-review')?.innerText || ''"
                )
                research_origins = await cdp.eval(
                    "document.querySelector('#ai-step-origins')?.value || ''"
                )
                research_query = await cdp.eval(
                    "document.querySelector('#ai-step-query')?.value || ''"
                )

                # Execute Research step (1 Tavily free credit + max 2 guarded HTTPS attempts).
                t_res = time.perf_counter()
                await cdp.eval("document.querySelector('#ai-step-approve').click()")
                await cdp.wait_for(
                    "(() => {"
                    "  if (document.querySelector('#ai-step-question')) return 'synth_ready';"
                    "  const st = document.querySelector('#ai-plan-state')?.textContent || '';"
                    "  if (st === 'failed' || st === 'blocked' || st === 'cancelled') return st;"
                    "  return '';"
                    "})()",
                    "Item B research completion and synthesis handoff",
                    timeout_s=80.0,
                )
                timings["item_b_research_s"] = round(time.perf_counter() - t_res, 3)
                if s := _sample_process(server_pid):
                    samples.append({"phase": "post_b_research", **s})

                has_synth_q = bool(await cdp.eval("!!document.querySelector('#ai-step-question')"))
                if not has_synth_q:
                    plan_dump = await cdp.eval(
                        "document.querySelector('#ai-plan')?.innerText || ''"
                    )
                    raise RuntimeError(
                        f"Item B did not reach synthesis handoff (no retry): {plan_dump[:1200]}"
                    )

                # Select DeepSeek Flash explicitly if selector present.
                has_model_sel = bool(await cdp.eval("!!document.querySelector('#ai-step-model')"))
                if has_model_sel:
                    await cdp.set_select("#ai-step-model", PROFILE_KEY)
                synth_review_text = await cdp.eval(
                    "document.querySelector('#ai-step-review')?.innerText || ''"
                )
                transferred_citations = await cdp.eval(
                    "[...document.querySelectorAll('#ai-step-review details')].map(d => ({"
                    "  summary: (d.querySelector('summary')?.innerText || '').trim(),"
                    "  excerpt: (d.querySelector('p')?.innerText || '').trim().slice(0, 600),"
                    "  href: d.querySelector('a')?.href || ''"
                    "}))"
                )
                if "$0.001229" not in synth_review_text:
                    raise RuntimeError(
                        f"Item B synthesis consent missing expected $0.001229 bound: "
                        f"{synth_review_text[:600]}"
                    )
                await cdp.eval(
                    "document.querySelector('#ai-step-review')?.scrollIntoView({ block: 'start' })"
                )
                screenshots.append(
                    await cdp.screenshot(
                        SCREENSHOT_DIR / "03-item-b-research-and-synthesis-consent.png"
                    )
                )

                # Execute Synthesis step (1 DeepSeek request, zero retries!).
                await cdp.eval(
                    "window.__synthStart = performance.now(); window.__synthFirstMs = null;"
                    "window.__synthDoneMs = null;"
                    "const obs = new MutationObserver(() => {"
                    "  const msg = document.querySelector('.ai-chat__msg--assistant');"
                    "  if (window.__synthFirstMs === null && msg && msg.innerText.trim()) {"
                    "    window.__synthFirstMs ="
                    "      Math.round(performance.now() - window.__synthStart);"
                    "  }"
                    "  if (window.__synthDoneMs === null && "
                    "      document.querySelector('#ai-plan-state')?.textContent === 'completed') {"
                    "    window.__synthDoneMs ="
                    "      Math.round(performance.now() - window.__synthStart);"
                    "    obs.disconnect();"
                    "  }"
                    "});"
                    "obs.observe(document.body, {"
                    "  childList: true, subtree: true, characterData: true"
                    "});"
                )
                t_synth = time.perf_counter()
                await cdp.eval("document.querySelector('#ai-step-approve').click()")
                synth_outcome = await cdp.wait_for(
                    "(() => {"
                    "  const st = document.querySelector('#ai-plan-state')?.textContent || '';"
                    "  if (['completed','failed','blocked','cancelled'].includes(st)) return st;"
                    "  return '';"
                    "})()",
                    "Item B synthesis outcome",
                    timeout_s=95.0,
                )
                timings["item_b_synthesis_s"] = round(time.perf_counter() - t_synth, 3)
                synth_first_ms = await cdp.eval("window.__synthFirstMs")
                synth_done_ms = await cdp.eval("window.__synthDoneMs")
                if synth_first_ms is not None:
                    timings["item_b_synthesis_first_content_ms"] = float(synth_first_ms)
                if synth_done_ms is not None:
                    timings["item_b_synthesis_dom_done_ms"] = float(synth_done_ms)
                final_plan_b = await cdp.eval("document.querySelector('#ai-plan')?.innerText || ''")
                answer_msgs = await cdp.eval(
                    "[...document.querySelectorAll('.ai-chat__msg--assistant')]"
                    ".map(el => el.innerText.trim())"
                )
                await cdp.eval(
                    "document.querySelector('#ai-plan')?.scrollIntoView({ block: 'start' })"
                )
                screenshots.append(
                    await cdp.screenshot(SCREENSHOT_DIR / "04-item-b-grounded-synthesis.png")
                )

                db_after_b = _db_ro_snapshot()
                delta_res_b = db_after_b["reservations_total"] - db_after_a["reservations_total"]
                delta_spend_b = (
                    db_after_b["settled_2026_12_micro_usd"]
                    - db_after_a["settled_2026_12_micro_usd"]
                )
                item_b = {
                    "plan_state_after": synth_outcome,
                    "initial_steps": item_b_steps_initial,
                    "research_query": research_query,
                    "research_origins": research_origins,
                    "research_review_text": research_review_text[:800],
                    "research_latency_s": timings["item_b_research_s"],
                    "transferred_citations_count": len(transferred_citations),
                    "transferred_citations": transferred_citations,
                    "synthesis_review_excerpt": synth_review_text[:800],
                    "synthesis_latency_s": timings["item_b_synthesis_s"],
                    "final_plan_excerpt": final_plan_b[:2000],
                    "assistant_messages": [m[:2000] for m in answer_msgs],
                    "reservations_delta": delta_res_b,
                    "settled_delta_micro_usd": delta_spend_b,
                    "open_holds": db_after_b["open_holds"],
                    "latest_reservation": db_after_b["recent_reservations"][0]
                    if delta_res_b > 0
                    else None,
                    "latest_usage": db_after_b["recent_usage"][0] if delta_res_b > 0 else None,
                }
                if delta_res_b > 1 or delta_spend_b > EXPECTED_MAX_PER_REQ_MICRO_USD:
                    raise RuntimeError(f"Item B exceeded authorized bounds: {item_b}")
                if db_after_b["open_holds"] != 0:
                    raise RuntimeError(f"Item B left open holds: {db_after_b}")
                active_end_t = time.perf_counter()
                active_end_sample = _sample_process(server_pid)
                if active_end_sample:
                    samples.append({"phase": "post_b_synth", **active_end_sample})
                active_summary: dict[str, float] = {}
                if active_start_sample and active_end_sample:
                    adt = round(active_end_t - active_start_t, 3)
                    adcpu = round(
                        active_end_sample["cpu_seconds"] - active_start_sample["cpu_seconds"], 4
                    )
                    active_summary = {
                        "duration_s": adt,
                        "cpu_seconds_used": adcpu,
                        "avg_cpu_percent_one_core": round((adcpu / adt) * 100.0, 2)
                        if adt > 0
                        else 0.0,
                        "peak_working_set_mib": active_end_sample["peak_working_set_mib"],
                        "peak_private_mib": max(float(x.get("private_mib", 0.0)) for x in samples),
                    }

                # ===========================================================
                # Steady-state idle observation (30s, every 2s)
                # ===========================================================
                t_idle_start = time.perf_counter()
                first_idle = _sample_process(server_pid)
                if first_idle:
                    idle_samples.append({"t_s": 0.0, **first_idle})
                for _ in range(15):
                    await asyncio.sleep(2.0)
                    s = _sample_process(server_pid)
                    if s:
                        idle_samples.append(
                            {"t_s": round(time.perf_counter() - t_idle_start, 2), **s}
                        )

                csp_all.extend(await cdp.eval("window.__cspViolations || []"))
                console_all.extend(cdp.console_errors)
                exc_all.extend(cdp.exceptions)
                log_all.extend(cdp.log_errors)
                await cdp.call("Browser.close")

            chrome.wait(timeout=5)
            chrome = None

            # Graceful shutdown via ap-stop.
            stop_rc, stop_out, stop_elapsed = _studio_stop()
            launcher.wait(timeout=15)
            launcher_rc = launcher.returncode
            launcher = None
            timings["shutdown_s"] = stop_elapsed
            restart_info["first_stop_rc"] = stop_rc
            restart_info["first_launcher_rc"] = launcher_rc
            restart_info["first_stop_out"] = stop_out

            # Restart via ap-clp and verify remembered-device + workflow persistence.
            db_pre_restart = _db_ro_snapshot()
            launcher = _launch_ap_clp()
            timings["restart_health_s"] = _wait_health(timeout_s=40.0)
            chrome = _launch_chrome(profile_dir)
            ws_url = _chrome_ws_url(profile_dir)
            async with websockets.connect(ws_url, max_size=8 * 1024 * 1024) as ws:
                cdp = _CdpSession(ws)
                await _init_cdp(cdp)
                await cdp.call("Page.navigate", {"url": "http://127.0.0.1:8000/chat"})
                await cdp.wait_for(
                    "!!document.querySelector('#ai-composer-input')",
                    "remembered-device automatic sign-in after restart",
                    timeout_s=20.0,
                )
                await cdp.eval(
                    "(() => {"
                    "  const link = document.querySelector('a[href=\"/tasks\"]');"
                    "  if (link) link.click();"
                    "})()"
                )
                await cdp.wait_for(
                    "(() => {"
                    "  const s = document.querySelector('#ai-plan-history');"
                    "  return !!s && s.options.length >= 2;"
                    "})()",
                    "persisted workflow history (>=2) after restart",
                    timeout_s=20.0,
                )
                history_opts = await cdp.eval(
                    "[...document.querySelectorAll('#ai-plan-history option')]"
                    ".map(o => o.textContent.trim())"
                )
                screenshots.append(
                    await cdp.screenshot(SCREENSHOT_DIR / "05-post-restart-persistence.png")
                )
                await cdp.eval(
                    "(() => {"
                    "  const link = document.querySelector('a[href=\"/chat\"]');"
                    "  if (link) link.click();"
                    "})()"
                )
                await cdp.wait_for("!!document.querySelector('#ai-composer-input')", "back to chat")
                csp_all.extend(await cdp.eval("window.__cspViolations || []"))
                console_all.extend(cdp.console_errors)
                exc_all.extend(cdp.exceptions)
                log_all.extend(cdp.log_errors)
                await cdp.call("Browser.close")

            chrome.wait(timeout=5)
            chrome = None

            db_post_restart = _db_ro_snapshot()
            restart_info["remembered_signin_ok"] = True
            restart_info["history_options_count"] = len(history_opts)
            restart_info["history_options"] = history_opts
            restart_info["reservations_replayed"] = (
                db_post_restart["reservations_total"] - db_pre_restart["reservations_total"]
            )
            stop2_rc, stop2_out, stop2_elapsed = _studio_stop()
            launcher.wait(timeout=15)
            launcher_rc2 = launcher.returncode
            launcher = None
            restart_info["second_stop_rc"] = stop2_rc
            restart_info["second_launcher_rc"] = launcher_rc2
            restart_info["second_stop_s"] = stop2_elapsed
            restart_info["second_stop_out"] = stop2_out

        finally:
            if chrome is not None and chrome.poll() is None:
                chrome.terminate()
                try:
                    chrome.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome.kill()
            if launcher is not None and launcher.poll() is None:
                try:
                    _studio_stop()
                    launcher.wait(timeout=10)
                except Exception:
                    launcher.terminate()
            removed_vault = _cleanup_owner_vault()

    db_final = _db_ro_snapshot()
    combined_res_delta = db_final["reservations_total"] - db_before["reservations_total"]
    combined_spend_delta = (
        db_final["settled_2026_12_micro_usd"] - db_before["settled_2026_12_micro_usd"]
    )
    idle_summary: dict[str, float] = {}
    if len(idle_samples) >= 2:
        dt = idle_samples[-1]["t_s"] - idle_samples[0]["t_s"]
        dcpu = idle_samples[-1]["cpu_seconds"] - idle_samples[0]["cpu_seconds"]
        idle_summary = {
            "duration_s": round(dt, 2),
            "avg_cpu_percent_one_core": round((dcpu / dt) * 100.0, 2) if dt > 0 else 0.0,
            "avg_working_set_mib": round(
                sum(x["working_set_mib"] for x in idle_samples) / len(idle_samples), 2
            ),
            "avg_private_mib": round(
                sum(x["private_mib"] for x in idle_samples) / len(idle_samples), 2
            ),
            "peak_working_set_mib": max(x["peak_working_set_mib"] for x in idle_samples),
            "peak_private_mib": max(x["private_mib"] for x in idle_samples),
        }

    passed_a = (not run_item_a) or item_a.get("plan_state_after") == "preview"
    max_res_here = EXPECTED_MAX_REQUESTS if run_item_a else 1
    max_spend_here = COMBINED_CAP_MICRO_USD if run_item_a else EXPECTED_MAX_PER_REQ_MICRO_USD
    report: dict[str, Any] = {
        "passed": (
            passed_a
            and item_b.get("plan_state_after") == "completed"
            and combined_res_delta <= max_res_here
            and combined_spend_delta <= max_spend_here
            and db_final["open_holds"] == 0
            and db_final["unsettled_reservations"] == 0
            and db_final["integrity"] == ["ok"]
            and restart_info.get("reservations_replayed") == 0
            and len(csp_all) == 0
            and _is_port_8000_free()
        ),
        "preflight": preflight_info,
        "model_options": model_options,
        "item_a": item_a,
        "item_b": item_b,
        "timings": timings,
        "process_samples": samples,
        "active_summary": active_summary,
        "idle_summary": idle_summary,
        "restart": restart_info,
        "screenshots": screenshots,
        "csp_violations": csp_all,
        "console_errors": console_all,
        "exceptions": exc_all,
        "log_errors": log_all,
        "owner_vault_removed": removed_vault,
        "port_8000_free_after": _is_port_8000_free(),
        "ledger": {
            "settled_before_micro_usd": db_before["settled_2026_12_micro_usd"],
            "settled_after_micro_usd": db_final["settled_2026_12_micro_usd"],
            "settled_delta_micro_usd": combined_spend_delta,
            "reservations_before": db_before["reservations_total"],
            "reservations_after": db_final["reservations_total"],
            "reservations_delta": combined_res_delta,
            "schema_version_after": db_final["schema_version"],
            "integrity_after": db_final["integrity"],
            "open_holds_after": db_final["open_holds"],
            "unsettled_after": db_final["unsettled_reservations"],
            "workflows_count_after": db_final["workflows_count"],
            "workflow_rows": db_final["workflow_rows"],
            "recent_messages": db_final["recent_messages"],
            "recent_audits": db_final["recent_audits"],
            "recent_reservations": db_final["recent_reservations"],
            "recent_usage": db_final["recent_usage"],
        },
    }
    report_json = json.dumps(report, indent=2)
    if contains_credential(report_json) or temp_password in report_json:
        raise RuntimeError("Credential or temporary password detected in report output!")
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(report_json, encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Read-only preflight checks only.")
    group.add_argument(
        "--execute-authorized-ab",
        action="store_true",
        help="Execute authorized live Items A & B once.",
    )
    group.add_argument(
        "--execute-authorized-b-only",
        action="store_true",
        help="Execute authorized live Item B only (when Item A already ran).",
    )
    args = parser.parse_args()

    now = datetime.now(UTC)
    preflight_info = _preflight(now)
    if not args.execute_authorized_ab and not args.execute_authorized_b_only:
        out = {"mode": "dry-run", "dry_run_passed": True, **preflight_info}
        text = json.dumps(out, indent=2)
        if contains_credential(text):
            raise RuntimeError("Credential pattern detected in dry-run output!")
        print(text)
        return 0

    report = asyncio.run(_run_live(preflight_info, run_item_a=not args.execute_authorized_b_only))
    print(json.dumps(report, indent=2))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
