"""The Stage 5 screens in real Chrome, 360 pixels wide, against the real app and gateway.

REAL here: Chrome, its passkey and storage, create_app, Services, SQLite, the pipe and the gateway
process. SIMULATED here: the phone (Chrome with a virtual fingerprint), Tailscale (a local HTTPS
proxy), the service account, every provider and the coding agent. Never a real-phone result.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from orchestration_fixture import COMBINED, Runtime
from stage5_fixture import indicator, studio
from test_remote_browser import CHROME, Page
from test_remote_integration_browser import page_on, web
from test_remote_stage3_4_browser import _check_layouts
from test_remote_stage6 import only_page_files, press_back, worker_ready
from test_research_synthesis import (  # noqa: F401
    DEEPSEEK_PROFILE,
    QUERY_PEP,
    block_real_network,
)

from ai_assistant.api.auth import RateWindow
from ai_assistant.tools.desktop_fixture import SET_ON

pytestmark = pytest.mark.skipif(
    os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file(),
    reason="Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.",
)
BODY = "document.body.innerText"
SCREENS = (
    "document.querySelectorAll('ph-task-work,ph-coding-work,ph-research-work,ph-workflow-work')"
)


async def choose(phone: Page, selector: str, value: str) -> None:
    field = f"document.querySelector({json.dumps(selector)})"
    await phone.until(f"!!{field}?.querySelector('option[value={json.dumps(value)}]')")
    await phone.evaluate(
        f"(() => {{ const f = {field}; f.value = {json.dumps(value)};"
        "f.dispatchEvent(new Event('change')); })()"
    )


async def agree(phone: Page, component: str) -> None:
    """Read to the end, as the owner has to, and tick the box."""
    box = f"document.querySelector('{component} input[type=checkbox]:enabled')"
    await phone.until(
        f"(() => {{ const p = document.querySelector('{component} pre');"
        f"if (p) p.scrollTop = p.scrollHeight; return !!{box}; }})()"
    )
    await phone.evaluate(f"{box}.click()")


async def scan(desk, phone: Page, button: str, component: str = "") -> None:
    desk.run.fresh_minute()
    await phone.command("Page.bringToFront")
    if component:
        # A reply to an earlier "Refresh" shows the review anew, and the box is empty again.
        box = f"document.querySelector('{component} input[type=checkbox]:enabled')"
        await phone.until(
            f"(() => {{ const p = document.querySelector('{component} pre');"
            f"if (p) p.scrollTop = p.scrollHeight; const b = {box};"
            f"if (b && !b.checked) b.click(); return !!b?.checked; }})()"
        )
    await phone.click(button)


async def back_from(phone: Page, wanted: str, kept: str) -> None:
    """One press of Back: ``wanted`` is closed, and ``kept`` is still there."""
    assert await phone.evaluate(f"{BODY}.includes({json.dumps(wanted)})"), wanted
    await press_back(phone)
    await phone.until(f"!{BODY}.includes({json.dumps(wanted)})", 5)
    await phone.text(kept, 5)


async def nothing_kept(phone: Page, folder: Path, words: tuple[str, ...]) -> None:
    """T06 on the joined page, during the session and after the sign-out."""
    for session in (["studio-binding"], []):
        if not session:
            await phone.click("Sign out")
            await phone.text("Sign in with passkey")
            page = await phone.evaluate("document.documentElement.outerHTML")
            assert not [word for word in words if word in page]
        rest = await only_page_files(phone, folder / "web", session)
        assert not [word for word in words if word in rest]


async def test_real_chrome_research_coding_and_workflow(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "page"
    folder.mkdir()
    runtime = Runtime(tmp_path, monkeypatch)
    # Chrome has the real time. A page never allows an approval that has expired by its own clock.
    runtime.now = datetime.now(UTC)
    async with studio(
        tmp_path, monkeypatch, runtime=runtime, sign_in=False, web=web(folder)
    ) as desk:
        desk.services._intakes = RateWindow(1000)
        desk.services.create_chat("owner", "Phone work")
        async with page_on(folder, desk.item) as (phone, _):
            # A web search with one fingerprint, and a summary with another one.
            await phone.click("Phone work")
            await phone.until("!!document.querySelector('summary')")
            await phone.evaluate("document.querySelector('summary').click()")
            await scan(desk, phone, "Check the search account")
            await phone.text("Free search account confirmed.")
            await phone.fill("#ph-query", QUERY_PEP)
            await _check_layouts(phone, "research")
            await worker_ready(phone)
            await phone.click("Review search")
            await agree(phone, "ph-research-approval")
            await _check_layouts(phone, "search-review")
            # Back closes the review and sends nothing. Then the owner asks for it again.
            await back_from(phone, "Review public research", "Back to chats")
            assert not desk.services._database.read(
                lambda c: c.execute(
                    "SELECT 1 FROM audit_events WHERE event_code LIKE 'live_research%'"
                ).fetchall()
            )
            await phone.click("Review search")
            await agree(phone, "ph-research-approval")
            await scan(desk, phone, "Approve research", "ph-research-approval")
            await phone.text("Authorized search")
            await agree(phone, "ph-research-approval")
            await phone.click("Run reviewed search")
            await phone.text("Summarise 2 sources")
            await choose(phone, "#ph-summary-model", DEEPSEEK_PROFILE)
            await phone.click("Review summary")
            await phone.text("Review the summary request")
            await phone.text("micro-USD")
            await _check_layouts(phone, "summary-review")
            await scan(desk, phone, "Confirm with fingerprint")
            await phone.until(f"!{BODY}.includes('Review the summary request')")
            await phone.until("document.querySelectorAll('.ph-msg').length === 4")

            # A coding run. The phone sees the whole approval and then the whole diff.
            await phone.click("Coding")
            await phone.fill("#ph-files", "pricing_calc.py")
            await phone.fill("ph-coding-proposal textarea", "Fix the discount")
            await _check_layouts(phone, "coding-proposal")
            await phone.click("Create proposal")
            await agree(phone, "ph-approval")
            await _check_layouts(phone, "coding-review")
            # Back closes the open approval. It decides nothing.
            await back_from(phone, "Review the action", "Coding tasks")
            await phone.click("Refresh")
            task = desk.services.list_coding_tasks("owner")[0]
            assert task.status == "awaiting_execution_approval"
            await phone.click("Fix the discount")
            await agree(phone, "ph-approval")
            await scan(desk, phone, "Approve", "ph-approval")
            await phone.text("Review only. Apply or roll back on the laptop.")
            task = desk.services.list_coding_tasks("owner")[0]
            seen = desk.services.get_coding_task("owner", UUID(task.task_id))
            assert seen.status == "ready_for_review"
            diff = await phone.evaluate("document.querySelector('ph-approval pre').textContent")
            assert diff == seen.proposed_changes[0].unified_diff
            await phone.click("Keep original lines")
            await _check_layouts(phone, "coding-diff")
            buttons = "[...document.querySelectorAll('ph-coding-work button')]"
            assert await phone.evaluate(f"{buttons}.map((b) => b.textContent.trim())") == [
                "Wrap long lines"
            ]

            # A plan, up to the review of its first step with an effect.
            desk.run.fresh_minute()
            await phone.click("Flows")
            await choose(
                phone, "#ph-plan-chat", str(desk.services.chats("owner", 1, 0).items[0].id)
            )
            await phone.fill("#ph-goal", COMBINED)
            await phone.click("Prepare plan")
            await phone.click("Change the plan")
            await _check_layouts(phone, "plan")
            await back_from(phone, "Keep the plan", "Start reviewed plan")
            await back_from(phone, "Back to flows", "Workflows")
            await phone.click("Refresh")
            await phone.click(COMBINED)
            await phone.click("Start reviewed plan")
            await phone.click("Review next step")
            await phone.until("!!document.querySelector('#ph-query')?.value")
            await _check_layouts(phone, "plan-step")
            assert phone.problems == []
            stored = await only_page_files(phone, folder / "web", ["studio-binding"])
            private = (
                QUERY_PEP,
                "PEP 695",
                "Phone work",
                "Fix the discount",
                "pricing_calc",
                COMBINED,
            )
            assert not [word for word in private if word in stored]

            # The end of the remote period leaves nothing of it on the screen.
            await desk.item.controller.turn_off()
            await phone.command("Page.bringToFront")
            await phone.click("Refresh")
            await phone.text("Laptop offline", 20)
            assert await phone.evaluate(f"{SCREENS}.length") == 0
            assert await phone.evaluate(f"{BODY}.includes('PEP 695')") is False
            stored = await only_page_files(phone, folder / "web", ["studio-binding"])
            assert not [word for word in private if word in stored]


async def test_real_chrome_starts_and_approves_a_task(tmp_path: Path, monkeypatch) -> None:
    async with indicator(monkeypatch, sign_in=False, web=web(tmp_path)) as desk:
        async with page_on(tmp_path, desk.item) as (phone, _):
            await phone.click("Tasks")
            await phone.fill("#task-instruction", f"/task {SET_ON}")
            await _check_layouts(phone, "task-start")
            await phone.click("Start task")
            for _ in range(20):  # The laptop prepares the approval in the background.
                desk.run.fresh_minute()
                await phone.click("Refresh")
                if await phone.evaluate("!!document.querySelector('ph-approval')"):
                    break
            await agree(phone, "ph-approval")
            await _check_layouts(phone, "task-review")
            # The Emergency Stop question first, then the task with its approval. Nothing is sent.
            await phone.click("Emergency Stop")
            await back_from(phone, "Activate Emergency Stop on the laptop?", "Review the action")
            await back_from(phone, "Review the action", "Start task")
            await phone.click("Refresh")
            task = desk.services.tasks("owner", None, 1, 0).items[0]
            assert task.status == "AWAITING_APPROVAL"
            assert desk.services.status().stop_active is False
            await phone.click("AWAITING_APPROVAL")
            await agree(phone, "ph-approval")
            await scan(desk, phone, "Approve", "ph-approval")
            await phone.until("!document.querySelector('ph-approval')")
            task = desk.services.tasks("owner", None, 1, 0).items[0]
            for _ in range(20):
                await phone.click("Refresh")
                if await phone.evaluate(f"{BODY}.includes('Task SUCCEEDED')"):
                    break
            await phone.text("Task SUCCEEDED")
            assert desk.services.task("owner", task.task_id).status == "SUCCEEDED"
            assert phone.problems == []
            await worker_ready(phone)
            await nothing_kept(phone, tmp_path, (SET_ON, str(task.task_id), "indicator"))


async def test_real_chrome_shows_none_of_it_at_stage_4(tmp_path: Path, monkeypatch) -> None:
    async with indicator(monkeypatch, stage=4, sign_in=False, web=web(tmp_path)) as desk:
        desk.services.create_chat("owner", "Only a chat")
        async with page_on(tmp_path, desk.item) as (phone, _):
            await phone.click("Only a chat")
            await phone.text("No messages yet.")
            for tab in ("Tasks", "Coding", "Flows", "Status"):
                assert await phone.evaluate(f"{SCREENS}.length") == 0
                await phone.click(tab)
                await phone.until(
                    "[...document.querySelectorAll('.ph-tab--active')]"
                    f".some((b) => b.textContent === '{tab}')"
                )
            assert phone.problems == []
