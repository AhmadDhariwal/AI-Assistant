"""Real Chrome browser tests for Stage 3 and Stage 4 phone screens with a virtual passkey.

REAL here: Chrome, Service Worker, Cache Storage, WebAuthn, WebCrypto, IndexedDB, core, pipe,
gateway subprocess, Services, Coordinator, EventHub, and SQLite.
SIMULATED: the phone (Chrome viewport + virtual authenticator), Tailscale (local HTTPS proxy),
and the service account. Never a real-phone result.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from remote_fixture import rig
from test_remote_browser import (
    CHECKS,
    CHROME,
    CONTRAST,
    PHONE,
    SIZES,
    Page,
    chrome,
    imitate_serve,
)
from test_remote_stage3_4 import attach_real_confirmations, make_settings

from ai_assistant.api.auth import OwnerAuth
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.events import EventHub
from ai_assistant.api.planning import RequestPlan
from ai_assistant.api.schemas import (
    CodingApprovalView,
    CodingFileChangeView,
    CodingTaskDetail,
    CodingVerificationView,
    TaskRequest,
)
from ai_assistant.api.services import Services
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.remote.chatting import chatting_handlers
from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.reading import reading_handlers
from ai_assistant.storage.database import Database


async def _check_layouts(phone: Page, name: str) -> None:
    for width, height in SIZES:
        await phone.size(width, height)
        for scheme in ("light", "dark"):
            await phone.command(
                "Emulation.setEmulatedMedia",
                features=[{"name": "prefers-color-scheme", "value": scheme}],
            )
            await asyncio.sleep(0.25)
            assert await phone.evaluate(CONTRAST) == [], (name, width, scheme)
        assert await phone.evaluate(CHECKS) == {
            "wide": False,
            "small": [],
            "unnamed": 0,
            "headings": 1,
            "main": 1,
            "lang": "en",
            "title": "Studio phone",
            "inline": 0,
        }, (name, width)


async def _pair_and_sign_in(item, phone: Page) -> None:
    await phone.command("WebAuthn.enable")
    await phone.command(
        "WebAuthn.addVirtualAuthenticator",
        options={
            "protocol": "ctap2",
            "transport": "internal",
            "hasUserVerification": True,
            "isUserVerified": True,
            "hasResidentKey": True,
        },
    )
    await phone.size(*SIZES[1])
    url, _ = await item.controller.start_pairing()
    await phone.command("Page.navigate", url=url)
    await phone.until("Boolean(document.body)")
    await phone.text("Pair this phone")
    await phone.command("Page.bringToFront")
    await phone.click("Create passkey")
    await phone.text("Compare the number")
    number = await phone.evaluate("document.querySelector('.ph-number').textContent.trim()")
    await item.controller.decide_pairing(number, True)
    await phone.text("Use your passkey to sign in.")
    await phone.command("Page.bringToFront")
    await phone.click("Sign in with passkey")
    await phone.text("Studio phone")


async def test_real_chrome_stage3_and_stage4_offline_xss_and_a11y(tmp_path: Path) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file():
        pytest.skip("Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.")
    assert PHONE.is_dir(), "Run npm run build first."
    # Warm lazy cloud imports before opening the pipe (cold import stalls > 2.5s heartbeat).
    import openai  # noqa: F401
    import pydantic_ai.models.openai  # noqa: F401

    page_folder = tmp_path / "web"
    shutil.copytree(PHONE, page_folder)

    with Database.open() as database:
        settings = make_settings()
        services = Services(database, settings)
        hub = EventHub()
        auth = OwnerAuth(settings)
        now = datetime.now(UTC)
        coordinator = Coordinator(WorkflowStore(database, lambda: now), services, auth)

        # Seed XSS payloads (T06) in chat title, messages, task, coding goal, and workflow.
        xss_chat = services.create_chat("owner", "<script>window.__xss=1</script> Safe Title")
        # Also seed a chat with stopped (interrupted) and failed assistant replies.
        from datetime import timedelta

        from ai_assistant.domain.conversations import ConversationManager, TurnSubmission

        state_chat = services.create_chat("owner", "Reply States")
        # Never before the chat itself: the clock may have moved on since the first line.
        now = state_chat.updated_at
        mgr = ConversationManager(database)
        t_stop, _ = mgr.submit(
            "owner",
            TurnSubmission(
                conversation_id=state_chat.id,
                request_key="chrome-stop-1",
                expected_revision=1,
                text="Stop me",
                mode="conversation",
            ),
            now,
        )
        mgr.claim_generation("owner", state_chat.id, t_stop.id, 2, now + timedelta(seconds=1))
        mgr.stop_generation("owner", state_chat.id, t_stop.id, 3, now + timedelta(seconds=2))
        mgr.finish_stop(
            "owner",
            state_chat.id,
            t_stop.id,
            4,
            "live_generation_stopped",
            now + timedelta(seconds=3),
            partial_text="Partial <script>window.__xss=8</script> reply",
        )
        t_fail, _ = mgr.submit(
            "owner",
            TurnSubmission(
                conversation_id=state_chat.id,
                request_key="chrome-fail-1",
                expected_revision=5,
                text="Fail me",
                mode="conversation",
            ),
            now + timedelta(seconds=4),
        )
        mgr.claim_generation("owner", state_chat.id, t_fail.id, 6, now + timedelta(seconds=5))
        mgr.finish_generation(
            "owner",
            state_chat.id,
            t_fail.id,
            7,
            "FAILED",
            now + timedelta(seconds=6),
            text='Failed <img src=x onerror="window.__xss=9"> reply',
        )
        services.submit_task(
            "owner", TaskRequest(instruction="check health", routing_profile="offline"), "tk-1"
        )
        coordinator.preview(
            "owner",
            RequestPlan(
                request_id="00000000-0000-4000-8000-000000000077",
                conversation_id=xss_chat.id,
                objective='check system status <img src=x onerror="window.__xss=2">',
                mode="auto",
            ),
        )
        coding_id = "00000000-0000-4000-8000-000000000088"
        xss_filename = '<img src=x onerror="window.__xss=6">.py'
        detail = CodingTaskDetail(
            task_id=coding_id,
            agent_id="codex",
            display_name="Codex",
            workspace_id="ws123456",
            workspace_name="demo",
            goal="<script>window.__xss=3</script> Fix bug",
            target_paths=[xss_filename],
            status="ready_for_review",
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
            execution_approval=CodingApprovalView(
                approval_id="00000000-0000-4000-8000-000000000099",
                stage="isolated_execution",
                status="APPROVED",
                fingerprint="a" * 64,
                expires_at=now.isoformat(),
            ),
            proposed_changes=[
                CodingFileChangeView(
                    path=xss_filename,
                    kind="modify",
                    unified_diff="@@ -1 +1 @@\n-a\n+b\n",
                    added_lines=1,
                    removed_lines=1,
                )
            ],
            verification=CodingVerificationView(passed=True),
            summary="Summary ok.",
            error_message="<script>window.__xss=7</script> C:\\secret\\path.txt",
        )
        from ai_assistant.api.schemas import CodingTaskSummary

        services.list_coding_tasks = lambda owner: [  # type: ignore[method-assign]
            CodingTaskSummary(
                task_id=coding_id,
                agent_id="codex",
                workspace_id="ws123456",
                workspace_name="demo",
                goal=detail.goal,
                status=detail.status,
                changed_file_count=1,
                verification_passed=True,
                settled_micro_usd=0,
                created_at=now.isoformat(),
                updated_at=now.isoformat(),
            )
        ]
        services.get_coding_task = lambda owner, tid: detail  # type: ignore[method-assign]

        fixes = frozenset({"C1", "C3", "C4"})
        async with rig(stage=4, fixes=fixes, phones=True, many=True, web=str(page_folder)) as item:
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            wires, silent = set(), asyncio.Event()
            tunnel, tunnel_port, pin = await imitate_serve(tmp_path, item.port, wires, silent)
            rules = f"MAP {PHONE_HOST}:443 127.0.0.1:{tunnel_port}, MAP * ~NOTFOUND"
            try:
                async with chrome(tmp_path, rules, pin) as tab:
                    phone = await tab()
                    await _pair_and_sign_in(item, phone)

                    # Verify SW registered and cached ONLY shell files (no /v1/, no pairing code).
                    await phone.until(
                        "(async () => {"
                        " const regs = await navigator.serviceWorker.getRegistrations();"
                        " const keys = await caches.keys();"
                        " return regs.length > 0 && keys.length > 0;"
                        " })()"
                    )
                    cache_keys = await phone.evaluate("caches.keys()")
                    assert len(cache_keys) == 1 and cache_keys[0].startswith("studio-phone-shell-")
                    cached_urls = await phone.evaluate(
                        "(async () => {"
                        " const out = [];"
                        " for (const k of await caches.keys()) {"
                        " const c = await caches.open(k);"
                        " for (const r of await c.keys()) out.push(r.url);"
                        " }"
                        " return out;"
                        " })()"
                    )
                    assert cached_urls and all(
                        "/v1/" not in u and "#pair=" not in u for u in cached_urls
                    )
                    # Verify a new SW activation deletes stale caches.
                    await phone.evaluate(
                        "(async () => {"
                        " await caches.open('studio-phone-old-v0');"
                        " const regs = await navigator.serviceWorker.getRegistrations();"
                        " await Promise.all(regs.map((r) => r.unregister()));"
                        " })()"
                    )
                    await phone.command("Page.reload")
                    await phone.until("Boolean(document.body)")
                    await phone.text("Studio phone")
                    await phone.until(
                        "(async () => {"
                        " const keys = await caches.keys();"
                        " return keys.length === 1 && keys[0].startsWith('studio-phone-shell-');"
                        " })()"
                    )
                    assert await phone.evaluate("localStorage.length") == 0
                    assert json.loads(
                        await phone.evaluate("JSON.stringify(Object.keys(sessionStorage))")
                    ) == ["studio-binding"]

                    # Stage 3 tabs & T06 XSS checks + layouts/contrast at 360, 412, 915.
                    await _check_layouts(phone, "chats-list")
                    # Stopped and failed replies stay marked after reopening, with AA contrast.
                    read_states = (
                        "[...document.querySelectorAll('.ph-msg__state')]"
                        ".map((e) => e.textContent.trim())"
                    )
                    await phone.click("Reply States")
                    await phone.text("Partial <script>window.__xss=8</script> reply")
                    assert await phone.evaluate(read_states) == ["Stopped", "Failed"]
                    await _check_layouts(phone, "stopped-and-failed-replies")
                    await phone.click("Back to chats")
                    await phone.click("Reply States")
                    await phone.text("Partial <script>window.__xss=8</script> reply")
                    assert await phone.evaluate(read_states) == ["Stopped", "Failed"]
                    await phone.click("Back to chats")
                    await phone.click("Safe Title")
                    await phone.text("Revision 1")
                    await _check_layouts(phone, "chat-open")

                    # Stage 4: send message containing XSS payload in text & file name (mock model).
                    await phone.fill(
                        "#ph-draft",
                        "<script>window.__xss=4</script> [evil](javascript:window.__xss=5)"
                        ' <img src=x onerror="window.__xss=6">.txt Hello',
                    )
                    await phone.click("Send")
                    await phone.text("evil (javascript:window.__xss=5")
                    assert await phone.evaluate("window.__xss") is None

                    # Rename chat.
                    await phone.click("Rename")
                    await phone.evaluate(
                        "document.querySelector('#ph-rename').value = '';"
                        "document.querySelector('#ph-rename').dispatchEvent(new Event('input'));"
                    )
                    await phone.fill("#ph-rename", "Renamed mobile")
                    await phone.click("Save name")
                    await phone.text("Renamed mobile")

                    # Verify IndexedDB holds only device keys (no chat text/titles/API replies).
                    idb_audit = await phone.evaluate(
                        "(async () => {"
                        " const dbs = await indexedDB.databases();"
                        " const names = dbs.map((d) => d.name);"
                        " const values = [];"
                        " if (names.includes('studio-phone')) {"
                        "  const db = await new Promise((res, rej) => {"
                        "   const req = indexedDB.open('studio-phone');"
                        "   req.onsuccess = () => res(req.result);"
                        "   req.onerror = () => rej(req.error);"
                        "  });"
                        "  const storeNames = Array.from(db.objectStoreNames);"
                        "  for (const sn of storeNames) {"
                        "   const tx = db.transaction(sn, 'readonly');"
                        "   const st = tx.objectStore(sn);"
                        "   const all = await new Promise((res, rej) => {"
                        "    const r = st.getAll();"
                        "    r.onsuccess = () => res(r.result);"
                        "    r.onerror = () => rej(r.error);"
                        "   });"
                        "   values.push({"
                        "    store: sn,"
                        "    count: all.length,"
                        "    keys: all.map((v) => Object.keys(v || {}))"
                        "   });"
                        "  }"
                        "  db.close();"
                        " }"
                        " return { names, values };"
                        " })()"
                    )
                    assert idb_audit["names"] == ["studio-phone"]
                    assert [v["store"] for v in idb_audit["values"]] == ["device"]
                    for secret in ("Safe Title", "Renamed mobile", "Hello", "#pair=", "secret"):
                        assert secret not in json.dumps(idb_audit)

                    # Tasks, Coding (summary only), Flows, Status.
                    await phone.click("Tasks")
                    await phone.text("QUEUED")
                    await _check_layouts(phone, "tasks")
                    await phone.click("Coding")
                    await phone.click("Fix bug")
                    await phone.text("Summary only. The agent's own text, diffs")
                    coding_text = await phone.evaluate("document.body.textContent")
                    assert "secret" not in coding_text
                    assert "target_paths" not in coding_text
                    await _check_layouts(phone, "coding-summary")
                    await phone.click("Flows")
                    await phone.text("check system status")
                    await _check_layouts(phone, "flows")
                    await phone.click("Status")
                    await phone.text("Emergency Stop")
                    await _check_layouts(phone, "status")

                    # 30-minute and 5-minute warnings (T17), keeping the idle session valid.
                    assert item.phones is not None and item.phones._session is not None
                    jump_30m = 12 * 3600 - 1500
                    item.clock.now += jump_30m
                    item.phones._session.idle_end += jump_30m
                    await phone.click("Refresh")
                    await phone.text("Remote access and remote Emergency Stop end at")
                    await phone.text("Running work will continue on the laptop.")
                    jump_5m = 1260
                    item.clock.now += jump_5m
                    item.phones._session.idle_end += jump_5m
                    await phone.click("Refresh")
                    await phone.until(
                        "document.querySelector('.ai-alert--danger')?.textContent"
                        ".includes('Running work will continue on the laptop.')"
                    )

                    # Emergency Stop while signed out.
                    await phone.click("Sign out")
                    await phone.text("Sign in with passkey")
                    await phone.click("Emergency Stop")
                    await phone.click("Confirm stop")
                    await phone.text("Emergency Stop confirmed by the laptop")
                    await _check_layouts(phone, "signed-out-stop")

                    # A laptop that stays silent: nothing answers, and nothing fails either.
                    silent.set()
                    for wire in list(wires):
                        wire.transport.abort()
                    asleep = await tab()
                    async with asyncio.timeout(30):
                        await asleep.command("Page.navigate", url=PHONE_ORIGIN + "/")
                        await asleep.text("Laptop offline", 25)
                    await asleep.click("Emergency Stop")
                    await asleep.click("Confirm stop")
                    await asleep.text("Emergency Stop was NOT confirmed by the laptop", 15)

                    # Cold offline start shows "Laptop offline" from Service Worker shell cache.
                    await item.controller.turn_off()
                    tunnel.close()
                    # Do not block indefinitely on idle keep-alive sockets in Python 3.12+.
                    try:
                        await asyncio.wait_for(tunnel.wait_closed(), timeout=0.5)
                    except TimeoutError:
                        pass
                    cold = await tab()
                    await cold.command("Page.navigate", url=PHONE_ORIGIN + "/")
                    await cold.until("Boolean(document.body)")
                    await cold.text("Laptop offline")

                    assert await phone.evaluate("window.__xss") is None
                    # Filter expected offline error on the cold tab only.
                    assert phone.problems == []
            finally:
                tunnel.close()


async def test_real_chrome_stage4_cloud_send_with_passkey(tmp_path: Path) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file():
        pytest.skip("Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.")
    assert PHONE.is_dir(), "Run npm run build first."
    # Warm lazy cloud imports before opening the pipe (cold import stalls > 2.5s heartbeat).
    import openai  # noqa: F401
    import pydantic_ai.models.openai  # noqa: F401
    from test_live_browser_chat import (
        _ChunkStream,
        _live_settings,
        _openai_sse_chunks,
        _prepare_live_root,
    )

    page_folder = tmp_path / "web"
    shutil.copytree(PHONE, page_folder)
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    root, db_path = _prepare_live_root(live_dir)
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    async def fake_cloud(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "chrome-cloud-1"},
            stream=_ChunkStream(_openai_sse_chunks(["Cloud reply OK"])),
        )

    with Database.open(db_path, trusted_root=root) as database:
        settings = _live_settings(enable_live_chat=True)
        services = Services(
            database,
            settings,
            clock=lambda: now,
            live_transports={"openai": httpx.MockTransport(fake_cloud)},
        )
        services.reconcile_startup()
        hub = EventHub()
        auth = OwnerAuth(settings)
        coordinator = Coordinator(WorkflowStore(database, lambda: now), services, auth)
        cloud_chat = services.create_chat("owner", "Cloud Check")
        profile = services.live_chat_profiles()[0]

        fixes = frozenset({"C1", "C3", "C4"})
        async with rig(stage=4, fixes=fixes, phones=True, many=True, web=str(page_folder)) as item:
            attach_real_confirmations(item)
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            tunnel, tunnel_port, pin = await imitate_serve(tmp_path, item.port)
            rules = f"MAP {PHONE_HOST}:443 127.0.0.1:{tunnel_port}, MAP * ~NOTFOUND"
            try:
                async with chrome(tmp_path, rules, pin) as tab:
                    phone = await tab()
                    await _pair_and_sign_in(item, phone)
                    await phone.click("Cloud Check")
                    await phone.text("Revision 1")
                    # Ensure cloud profile is selected.
                    await phone.evaluate(
                        f"(() => {{"
                        f" const s = document.querySelector('#ph-model');"
                        f" if (s && s.value !== {json.dumps(profile.profile_key)}) {{"
                        f"  s.value = {json.dumps(profile.profile_key)};"
                        f"  s.dispatchEvent(new Event('change'));"
                        f" }}"
                        f"}})()"
                    )
                    await phone.fill("#ph-draft", "Hello real Chrome cloud")
                    await phone.click("Review & send")
                    await phone.text("Review cloud message")
                    await phone.text(profile.provider)
                    await phone.text(profile.model)
                    await phone.text("$")
                    await phone.text("Hello real Chrome cloud")
                    await _check_layouts(phone, "cloud-review")

                    # Confirm with real Chrome WebAuthn virtual passkey (UV).
                    await phone.click("Confirm with fingerprint")
                    await phone.text("Cloud reply OK")
                    async with asyncio.timeout(5):
                        while (
                            services.conversation("owner", cloud_chat.id, 0, 50).active_turn
                            is not None
                        ):
                            await asyncio.sleep(0.05)
                    assert phone.problems == []
            finally:
                tunnel.close()
