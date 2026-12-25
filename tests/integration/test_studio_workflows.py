"""Isolated Chromium + durable FastAPI. Simulated adapters exist only in this fixture."""

from __future__ import annotations

import asyncio
import atexit
import ctypes
import difflib
import json
import os
import time
from hashlib import sha256
from pathlib import Path

import pytest
import test_browser_chat as chromium
import test_coding_workflow_p304c as pricing
import test_research_synthesis as research
from pydantic import SecretStr
from test_sqlite_storage import protected  # noqa: F401
from test_studio_account import PASSWORD

from ai_assistant.api import app
from ai_assistant.api.schemas import CodingFileChangeView, CodingVerificationView
from ai_assistant.coding.workflow import CodexEligibility, CodingWorkflowManager

FIXED = pricing._BUGGY_MODULE.replace("// 10\n", "// 100\n")
PRICING = "pricing_calc.py"


def _exit_metrics() -> None:
    # PROCESS_MEMORY_COUNTERS has two DWORD fields followed by eight SIZE_T fields.
    class Memory(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_ulong),
            ("faults", ctypes.c_ulong),
            ("peak", ctypes.c_size_t),
            ("rest", ctypes.c_size_t * 7),
        ]

    mem = Memory()
    mem.size = ctypes.sizeof(mem)
    assert ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(mem), mem.size
    )
    Path("metrics.json").write_text(
        json.dumps(dict(cpu_s=time.process_time(), peak_mib=mem.peak / 2**20)), encoding="ascii"
    )


async def _simulated_run(manager, state, attestation):
    assert state.simulated_provider and state.exec_approval_status == "CONSUMED"
    assert state.workspace_path.resolve() == Path("workspace/demo-pricing").resolve()
    try:
        Path("started").write_text(str(state.task_id), encoding="ascii")
        if "cancel fixture" in state.goal:
            await asyncio.wait_for(state.cancel_event.wait(), timeout=15)
            manager._finish_cancelled(state, "Fixture stopped.")
            return
        before = (state.workspace_path / PRICING).read_text(encoding="utf-8")
        assert before == pricing._BUGGY_MODULE and before != FIXED
        candidate = FIXED.encode()
        diff = "".join(
            difflib.unified_diff(
                before.splitlines(True), FIXED.splitlines(True), "a/" + PRICING, "b/" + PRICING
            )
        )
        state.staged_changes = (
            CodingFileChangeView(
                path=PRICING,
                kind="modify",
                before_sha256=state.expected_original_digests[PRICING],
                after_sha256=sha256(candidate).hexdigest(),
                unified_diff=diff,
                added_lines=1,
                removed_lines=1,
            ),
        )
        state.staged_after_bytes = {PRICING: candidate}
        state.verification = CodingVerificationView(
            passed=True,
            test_profile="none",
            test_output_excerpt="Synthetic candidate. No real agent or test subprocess.",
        )
        manager._prepare_review(state)
    finally:
        manager._active_exec_task_id = None
        Path("finished").write_text(str(state.task_id), encoding="ascii")


def _install_fixture(dist: Path) -> None:
    # Only invoked by the isolated server process with a dedicated temp project.
    assert os.environ["APP_ENV"] == "test" and Path("workspace/demo-pricing").is_dir()
    atexit.register(_exit_metrics)
    original = app.create_app

    def studio(settings, database, **kwargs):
        Path("stage").write_text("create")
        assert database.path == Path("data/studio.db").resolve()
        kwargs.update(
            angular_dist_dir=dist,
            workspace_root=Path("workspace").resolve(),
            public_resolver=research._resolver,
            tavily_transport_factory=research._make_tavily_factory(),
            public_http_transport_factory=research._make_html_factory(),
        )
        settings = settings.model_copy(update={"tavily_api_key": SecretStr(research.TAVILY_KEY)})
        try:
            result = original(settings, database, **kwargs)
        except Exception as error:
            import traceback

            Path("stage").write_text(
                type(error).__name__
                + str(
                    [
                        (frame.name, frame.lineno)
                        for frame in traceback.extract_tb(error.__traceback__)
                    ]
                )
            )
            raise
        Path("stage").write_text("created")
        return result

    app.create_app = studio

    def simulated_eligibility(self, now=None):
        return CodexEligibility(
            execution_permitted=True,
            os_isolation_verified=True,
            simulated_provider=True,
            attestation=pricing._mock_attestation()(),
            available_micro_usd=27_000_000,
        )

    CodingWorkflowManager._run_isolated_execution = _simulated_run
    CodingWorkflowManager.evaluate_codex_eligibility = simulated_eligibility


def _server_script() -> str:
    dist = Path("frontend/dist/ai-assistant/browser").resolve()
    assert (dist / "index.html").is_file()
    return chromium._ISOLATED_SERVE.replace(
        '"legacy"',
        '"angular", "--project-root", str(Path.cwd()), "--database-url", "sqlite:///./data/studio.db"',
    ).replace(
        "bind = listener._bind_listener",
        f"""
sys.path.insert(0,{str(Path(__file__).resolve().parent)!r})
from test_studio_workflows import _install_fixture
_install_fixture(Path({str(dist)!r}))
bind = listener._bind_listener""",
    )


class Page:
    def __init__(self, browser):
        self.browser = browser

    def wait(self, expr: str, label: str) -> None:
        try:
            chromium._wait(lambda: self.browser.evaluate(expr) or None, label, timeout=12)
        except BaseException:
            print(
                self.browser.evaluate("document.body.innerText").encode("ascii", "replace").decode()
            )
            raise

    def selector(self, selector: str) -> None:
        self.wait(f"!!document.querySelector('{selector}')", selector)

    def click(self, selector: str) -> None:
        # Check and click in one browser call. A button may be disabled between two calls.
        self.wait(
            f"(()=>{{const e=document.querySelector('{selector}:not(:disabled)');"
            "e?.click();return !!e})()",
            selector + ":not(:disabled)",
        )

    def fill(self, selector: str, value: str) -> None:
        self.selector(selector + ":not(:disabled)")
        self.browser.evaluate(f"document.querySelector('{selector}').select();true")
        self.browser.insert_text(value)

    def text(self, selector: str, value: str) -> None:
        self.wait(
            f"document.querySelector('{selector}')?.textContent.includes({json.dumps(value)})",
            value,
        )

    def navigate(self, path: str) -> None:
        self.browser.command("Page.navigate", url="about:blank")
        self.wait("location.href==='about:blank'", "new tab")
        self.browser.command("Page.navigate", url=chromium.BASE + path)

    def plan(self, objective: str) -> None:
        self.fill("#ai-composer-input", objective)
        self.click("#ai-send-btn")
        self.text("#ai-plan", objective)

    def proposal(self, goal: str) -> None:
        self.navigate("/coding")
        self.fill("#ai-coding-goal-input", goal)
        self.click("#ai-coding-prepare-btn")
        self.click("#ai-coding-create-btn")
        self.selector("#ai-coding-exec-approval-card")

    def apply(self) -> None:
        """UI-01: applying opens a confirmation that names the files. Cancel has the focus."""
        self.click("#ai-coding-apply-btn")
        self.text("[role=alertdialog]", PRICING)
        self.click("[role=alertdialog] footer .ai-btn--primary")


def _research(page: Page) -> None:
    page.navigate("/research")
    page.click("#ai-verify-tavily-btn")
    page.fill("#ai-research-query", research.QUERY_PEP)
    page.click("#ai-research-consent")
    page.click("#ai-run-research-btn")
    page.text(".ai-source-card", "PEP 695")
    page.selector(".ai-source-card input[type=checkbox]")
    if not page.browser.evaluate("document.querySelector('.ai-source-card input').checked"):
        page.click(".ai-source-card input")
    page.fill("#ai-synthesis-question", "Summarize Python type parameter syntax with citations.")
    page.click("#ai-run-synthesis-btn")
    page.text("body", "Grounded Answer")


def _coding(page: Page, root: Path) -> None:
    target = root / "workspace/demo-pricing" / PRICING
    original = target.read_bytes()
    goal = "Fix the pricing calculation error and show me the diff."
    page.proposal(goal)
    page.click("#ai-coding-reject-exec-btn")
    page.text("#ai-coding-active-task", "REJECTED")
    assert not (root / "started").exists()
    page.proposal(goal + " cancel fixture")
    page.click("#ai-coding-approve-exec-btn")
    page.text("#ai-coding-active-task", "RUNNING")
    page.click("#ai-coding-cancel-btn")
    page.text("#ai-coding-active-task", "CANCELLED")
    assert (root / "finished").read_text() == (root / "started").read_text()
    for action in ("reject", "apply"):
        page.proposal(goal)
        page.click("#ai-coding-approve-exec-btn")
        page.text(".ai-diff", "100")
        assert target.read_bytes() == original
        if action == "reject":
            page.click("#ai-coding-reject-patch-btn")
            page.text("#ai-coding-active-task", "REJECTED")
        else:
            page.apply()
            page.selector("#ai-coding-rollback-btn")
            assert target.read_bytes() == FIXED.encode()
            page.click("#ai-coding-rollback-btn")
            page.text("#ai-coding-active-task", "ROLLED_BACK")
        assert target.read_bytes() == original


def test_studio_workflows(protected: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Requires installed Chrome and isolated Windows fixture")
    root = protected / "fixture"
    root.mkdir()

    def diagnose():
        if (root / "stage").exists():
            print((root / "stage").read_text())

    import contextlib

    original = chromium._browser_fixture

    @contextlib.contextmanager
    def guarded(*args, **kwargs):
        try:
            with original(*args, **kwargs) as instance:
                yield instance
        finally:
            diagnose()

    monkeypatch.setattr(chromium, "_browser_fixture", guarded)
    workspace = pricing._make_demo_workspace(root)
    (workspace / "authentication.md").write_text(
        "Authentication implementation uses owner sessions."
    )
    monkeypatch.setattr(chromium, "_ISOLATED_SERVE", _server_script())
    out = '[aria-label="Sign out"]'
    for boot in range(2):
        started = time.monotonic()
        with chromium._browser_fixture(root) as (browser, code, _):
            page = Page(browser)
            page.navigate("/chat")
            if not boot:
                page.selector("#owner-password")
                browser.evaluate(
                    "[...document.querySelectorAll('button')]"
                    ".find(b=>b.textContent.includes('Create owner')).click();true"
                )
                page.fill("#ai-pairing-code", code)
                page.fill("#owner-password", PASSWORD)
                page.click("[name=remember]")
                page.click("#ai-pair-submit")
            page.selector(out)
            print("boot", boot, "shell seconds", time.monotonic() - started)
            if not boot:
                _research(page)
                _coding(page, root)
                page.navigate("/chat")
                before = time.monotonic()
                page.plan("Check system health.")
                page.click("#ai-plan-start")
                page.text("#ai-plan-state", "completed")
                print("health seconds", time.monotonic() - before)
                page.plan("Find the authentication implementation in my workspace.")
                page.click("#ai-plan-start")
                page.text("#ai-plan-state", "completed")
                page.click('[aria-label="Emergency Stop"]')
                page.selector("#ai-stop-banner")
            else:
                page.selector("#ai-stop-banner")
                page.navigate("/tasks")
                page.selector("#ai-plan-history")
                page.click(out)
                page.selector("#owner-password")
                page.navigate("/settings")
                page.selector("#owner-password")
            closing = time.monotonic()
        print("shutdown seconds", time.monotonic() - closing, (root / "metrics.json").read_text())
        if not boot:
            (root / "fixture-port").unlink()
            (root / "chromium/DevToolsActivePort").unlink(missing_ok=True)
