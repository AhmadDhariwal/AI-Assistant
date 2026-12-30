"""Stage 3 and Stage 4 offline integration tests: permissions, allowlists, Emergency Stop,
Service Worker stamping, fresh passkey confirmations, C3 and C4 of the real Services, core rules,
streaming, and 20 forced disconnects.

REAL here: Windows pipes, gateway subprocess, HTTP server, SQLite database, Services,
Coordinator, EventHub, WebAuthn verification, and PhoneConfirmations.
SIMULATED here: the phone (SoftPhone), Tailscale, service account and 12-hour clock.
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from base64 import urlsafe_b64encode
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from remote_fixture import ID, LOGIN, rig, sample
from soft_phone import SoftPhone

from ai_assistant.api.auth import OwnerAuth
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.events import EventHub
from ai_assistant.api.planning import RequestPlan
from ai_assistant.api.schemas import (
    ChatConsentRequest,
    ChatConsentResponse,
    ConversationSummary,
    MessageRequest,
    TaskRequest,
    TurnView,
)
from ai_assistant.api.services import Services
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.config import Settings
from ai_assistant.gateway.server import load_page
from ai_assistant.llm.profiles import (
    LIVE_CHAT_MAX_INPUT_TOKENS,
    LIVE_CHAT_MAX_OUTPUT_TOKENS,
)
from ai_assistant.remote.chatting import chatting_handlers
from ai_assistant.remote.confirmations import PhoneConfirmations
from ai_assistant.remote.constants import DONE_FIXES, PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.permissions import TABLE, Decision
from ai_assistant.remote.reading import reading_handlers
from ai_assistant.remote.webauthn import signed_text
from ai_assistant.storage.database import Database

TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
FAKE_KEY = "sk-proj-" + "a" * 40


def code(reply: tuple[int, Any]) -> tuple[int, str]:
    status, content = reply
    return status, content["error"]["code"] if isinstance(
        content, dict
    ) and "error" in content else ""


def make_settings(*, live_chat: bool = False) -> Settings:
    if live_chat:
        return Settings(
            app_env="local",
            default_model_provider="mock",
            local_api_token=TOKEN,
            enable_live_chat=True,
            openai_api_key=FAKE_KEY,
        )
    return Settings(app_env="test", default_model_provider="mock", local_api_token=TOKEN)


class ServicesBeforeC3AndC4(Services):
    """The chat service as it was before C3 and C4. The phone must refuse to use it."""

    def create_chat(self, owner: str, title: str) -> ConversationSummary:  # type: ignore[override]
        return super().create_chat(owner, title)

    def request_live_consent(  # type: ignore[override]
        self, owner: str, chat_id: UUID, body: ChatConsentRequest
    ) -> ChatConsentResponse:
        raise AssertionError("Not reached: it knows no session.")

    def submit_message(  # type: ignore[override]
        self, owner: str, chat_id: UUID, key: str, body: MessageRequest, *, planning: bool = False
    ) -> tuple[TurnView, bool]:
        raise AssertionError("Not reached: it knows no session.")


async def open_phone_stream(
    phone: SoftPhone, port: int, operation: str, params: dict[str, object]
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    body = json.dumps({"params": params, "body": None}).encode("utf-8")
    headers = phone.signed_in() | phone.signed(operation, None, params=params)
    head = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        f"POST /v1/op/{operation} HTTP/1.1\r\nHost: {PHONE_HOST}\r\nOrigin: {PHONE_ORIGIN}\r\n"
        f"Tailscale-User-Login: {LOGIN}\r\nContent-Type: application/json\r\n{head}"
        f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        + body
    )
    await writer.drain()
    return reader, writer


async def send_and_drop(
    phone: SoftPhone, port: int, body: dict[str, object], params: dict[str, object], key: str
) -> None:
    """The whole ``chats.send`` request goes out. The phone is gone before the answer."""
    content = json.dumps({"params": params, "body": body}).encode("utf-8")
    headers = phone.signed_in() | phone.signed(
        "chats.send", body, params=params, idempotency_key=key
    )
    head = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(
        f"POST /v1/op/chats.send HTTP/1.1\r\nHost: {PHONE_HOST}\r\nOrigin: {PHONE_ORIGIN}\r\n"
        f"Tailscale-User-Login: {LOGIN}\r\nContent-Type: application/json\r\n{head}"
        f"Content-Length: {len(content)}\r\n\r\n".encode("ascii")
        + content
    )
    await writer.drain()
    writer.close()


def attach_real_confirmations(item: Any) -> PhoneConfirmations:
    assert item.phones is not None
    conf = PhoneConfirmations(
        item.phones,
        item._record,
        stage=item.controller._stage,
        fixes=item.controller._fixes,
        clock=item.clock,
    )
    item.controller._confirmations = conf
    item.controller.attach(conf.handlers())
    return conf


# 1. Exact permission counts for Stage 2 (prod), Stage 3, and Stage 4.


@pytest.mark.parametrize(
    ("stage", "fixes", "expected_allowed"),
    [
        (2, DONE_FIXES, set()),
        (
            3,
            DONE_FIXES,
            {
                "chats.list",
                "chats.read",
                "tasks.list",
                "tasks.read",
                "tasks.audit",
                "coding.list",
                "coding.read",
                "workflows.list",
                "workflows.read",
                "system.status",
                "system.stop",
            },
        ),
        (
            4,
            frozenset({"C1", "C3", "C4"}),
            {
                "chats.list",
                "chats.read",
                "tasks.list",
                "tasks.read",
                "tasks.audit",
                "coding.list",
                "coding.read",
                "workflows.list",
                "workflows.read",
                "system.status",
                "system.stop",
                "chats.create",
                "chats.rename",
                "chats.consent_review",
                "chats.consent",
                "chats.send",
                "chats.stop",
                "chats.events",
            },
        ),
    ],
)
async def test_sim_permission_counts_at_stages_2_3_and_4(
    stage: int, fixes: frozenset[str], expected_allowed: set[str]
) -> None:
    assert len(expected_allowed) in (0, 11, 18)
    async with rig(stage=stage, fixes=fixes, phones=True, many=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        allowed: set[str] = set()
        for operation in TABLE:
            params, body = sample(operation)
            key = "k" if not operation.read else None
            headers = phone.signed_in() | phone.signed(
                operation.name,
                body,
                params=params,
                idempotency_key=key,
                binding="" if operation.name == "system.stop" else None,
            )
            status, reply = await phone.send(operation.name, body, params=params, **headers)
            if status == 200 or reply.get("error", {}).get("code") == "CONFIRMATION_REQUIRED":
                allowed.add(operation.name)
            else:
                expected = "LAPTOP_ONLY" if operation.decision is Decision.LAPTOP else "NOT_ENABLED"
                assert (status, reply["error"]["code"]) == (403, expected), operation.name
        assert allowed == expected_allowed


# 2. Signed text parity with params and idempotency key.


def test_sim_signed_text_with_params_and_idempotency_key_matches_ts() -> None:
    text = signed_text(
        "chats.send",
        {"conversation_id": ID, "limit": 20},
        {"expected_revision": 3, "text": "hello"},
        "idem-key-123",
        "bind-val",
        "nonce-val",
        9,
    ).decode("utf-8")
    assert text == (
        f'["studio-remote-v1","{PHONE_ORIGIN}","chats.send",'
        f'{{"conversation_id":"{ID}","limit":20}},'
        '{"expected_revision":3,"text":"hello"},"idem-key-123","bind-val","nonce-val",9]'
    )


# 3. Service Worker stamping in gateway load_page.


def test_sim_gateway_load_page_stamps_sw_version_and_shell_only(tmp_path: Path) -> None:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>T</title>", encoding="utf-8")
    (web / "main-AAA11111.js").write_text("console.log(1);", encoding="utf-8")
    (web / "styles-BBB22222.css").write_text("body{}", encoding="utf-8")
    (web / "sw.js").write_text(
        "const VERSION='__STUDIO_SHELL_VERSION__';const FILES=/*__STUDIO_SHELL_FILES__*/[];",
        encoding="utf-8",
    )
    first = load_page(web)["/sw.js"][1].decode("utf-8")
    assert "__STUDIO_SHELL_VERSION__" not in first
    assert "__STUDIO_SHELL_FILES__" not in first
    assert '["/", "/main-AAA11111.js", "/styles-BBB22222.css"]' in first
    assert "/v1/" not in first

    (web / "main-AAA11111.js").write_text("console.log(2);", encoding="utf-8")
    second = load_page(web)["/sw.js"][1].decode("utf-8")
    assert first != second


# 4. Stage 3 end-to-end: all 11 operations, strict field allowlists, paging, Emergency Stop.


async def test_real_stage3_all_reads_allowlisted_and_emergency_stop() -> None:
    with Database.open() as database:
        settings = make_settings()
        services = Services(database, settings)
        hub = EventHub()
        auth = OwnerAuth(settings)
        coordinator = Coordinator(
            WorkflowStore(database, lambda: datetime.now(UTC)), services, auth
        )
        chat = services.create_chat("owner", "<b>Alpha</b>")
        for i in range(25):
            services.create_chat("owner", f"Chat {i}")
        task, _ = services.submit_task(
            "owner", TaskRequest(instruction="check health", routing_profile="offline"), "t-key-1"
        )
        flow = coordinator.preview(
            "owner",
            RequestPlan(
                request_id=uuid4(),
                conversation_id=chat.id,
                objective="check system status",
                mode="auto",
            ),
        )
        # Seed a coding task with fake diff/approval fields to verify coding.read strips them.
        coding_id = str(uuid4())
        from ai_assistant.api.schemas import (
            CodingApprovalView,
            CodingFileChangeView,
            CodingTaskDetail,
            CodingVerificationView,
        )

        detail = CodingTaskDetail(
            task_id=coding_id,
            agent_id="codex",
            display_name="Codex",
            workspace_id="ws123456",
            workspace_name="demo",
            goal="<script>bad</script> goal",
            target_paths=["secret/path.py"],
            status="ready_for_review",
            created_at=datetime.now(UTC).isoformat(),
            updated_at=datetime.now(UTC).isoformat(),
            execution_approval=CodingApprovalView(
                approval_id=str(uuid4()),
                stage="isolated_execution",
                status="APPROVED",
                fingerprint="a" * 64,
                expires_at=datetime.now(UTC).isoformat(),
                summary={"secret": "should-not-leak"},
            ),
            apply_approval=CodingApprovalView(
                approval_id=str(uuid4()),
                stage="explicit_application",
                status="PENDING",
                fingerprint="b" * 64,
                expires_at=datetime.now(UTC).isoformat(),
                summary={"diff_digest": "hidden"},
            ),
            patch_digest="c" * 64,
            proposed_changes=[
                CodingFileChangeView(
                    path="secret/path.py",
                    kind="modify",
                    unified_diff="@@ -1 +1 @@\n-old\n+new\n",
                    added_lines=1,
                    removed_lines=1,
                )
            ],
            verification=CodingVerificationView(passed=True, test_output_excerpt="secret output"),
            summary="Changed the_agents_words.py.",
            error_message="C:\\secret\\path.txt",
        )
        services.get_coding_task = lambda owner, tid: detail  # type: ignore[method-assign]
        services.list_coding_tasks = lambda owner: []  # type: ignore[method-assign]

        async with rig(stage=3, fixes=DONE_FIXES, phones=True, many=True) as item:
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()

            # Session includes stage metadata at stage >= 3.
            _, sess = await phone.read("remote.session")
            assert sess["stage"] == 3 and sess["chat_write"] is False

            # Paged chats.list.
            status, page1 = await phone.read("chats.list", limit=20, offset=0)
            assert status == 200 and len(page1["items"]) == 20 and page1["total"] == 26
            _, page2 = await phone.read("chats.list", limit=20, offset=20)
            assert len(page2["items"]) == 6

            # chats.read omits events_path.
            _, cdetail = await phone.read("chats.read", conversation_id=str(chat.id))
            assert cdetail["id"] == str(chat.id) and "events_path" not in json.dumps(cdetail)

            # tasks.list / tasks.read / tasks.audit.
            _, tpage = await phone.read("tasks.list", limit=20, offset=0)
            assert tpage["total"] == 1
            _, tdetail = await phone.read("tasks.read", task_id=str(task.task_id))
            assert tdetail["task_id"] == str(task.task_id)
            _, apage = await phone.read("tasks.audit", task_id=str(task.task_id))
            assert "items" in apage
            for entry in apage["items"]:
                assert set(entry) == {
                    "sequence",
                    "timestamp",
                    "event_code",
                    "step_id",
                    "outcome_code",
                }

            # coding.list / coding.read: strict summary only (no diff, no approval, no paths).
            assert (await phone.read("coding.list"))[0] == 200
            _, cread = await phone.read("coding.read", task_id=coding_id)
            assert cread["changed_file_count"] == 1 and cread["verification_passed"] is True
            dumped = json.dumps(cread)
            for forbidden in (
                "proposed_changes",
                "unified_diff",
                "execution_approval",
                "apply_approval",
                "patch_digest",
                "target_paths",
                "context_files",
                "should-not-leak",
                "secret/path.py",
                "secret output",
                "C:\\secret",
                "the_agents_words",
            ):
                assert forbidden not in dumped, forbidden

            # workflows.list / workflows.read.
            _, wlist = await phone.read("workflows.list")
            assert len(wlist["items"]) >= 1
            _, wread = await phone.read("workflows.read", identifier=str(flow.id))
            assert wread["id"] == str(flow.id) and "provider" not in wread

            # system.status: stop state, queue, and budget ONLY.
            _, st = await phone.read("system.status")
            assert set(st) == {
                "stop_active",
                "stop_generation",
                "active_local_executions",
                "unresolved_local_executions",
                "queued_tasks",
                "month_utc",
                "ceiling_micro_usd",
                "monthly_budget_micro_usd",
                "safety_reserve_micro_usd",
                "settled_micro_usd",
                "held_micro_usd",
                "available_micro_usd",
                "budget_status",
            }

            # Start a mock task, verify reset is refused while signed in, sign out, and prove
            # Emergency Stop stops it twice.
            worker_task = asyncio.create_task(services.worker.run())
            try:
                await asyncio.sleep(0.05)
                assert code(await phone.act("system.stop", {"action": "reset"})) == (
                    403,
                    "LAPTOP_ONLY",
                )
                assert (await phone.act("remote.sign_out", {}))[0] == 200
                phone.session = phone.binding = ""
                status1, stop1 = await phone.emergency_stop()
                assert status1 == 200 and stop1["stop_active"] is True
                status2, stop2 = await phone.emergency_stop()
                assert status2 == 200 and stop2["stop_active"] is True
                assert stop2["stop_generation"] == stop1["stop_generation"]
                # The record says that it came from the phone, once.
                assert database.read(
                    lambda c: [
                        tuple(row)
                        for row in c.execute(
                            "SELECT actor, evidence_refs FROM audit_events "
                            "WHERE event_code = 'emergency_stop_activated'"
                        )
                    ]
                ) == [("owner", '["source:phone"]')]
                stopped_task = services.task("owner", task.task_id)
                assert stopped_task.status in {"CANCEL_REQUESTED", "CANCELLED", "QUEUED", "BLOCKED"}
                assert services.status().stop_active is True
                # Reset refused when signed out too (cannot reset remotely).
                reset_status, _ = await phone.act("system.stop", {"action": "reset"})
                assert reset_status in (401, 403)
            finally:
                database.execution_gate.closing = True
                database.execution_gate.signal()
                await asyncio.wait_for(worker_task, timeout=5)


async def test_real_emergency_stop_with_full_rate_limits() -> None:
    with Database.open() as database:
        settings = make_settings()
        services = Services(database, settings)
        hub = EventHub()
        auth = OwnerAuth(settings)
        coordinator = Coordinator(
            WorkflowStore(database, lambda: datetime.now(UTC)), services, auth
        )
        async with rig(stage=3, fixes=DONE_FIXES, phones=True, many=False) as item:
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()
            for _ in range(60):
                assert (await phone.read("system.status"))[0] == 200
            assert code(await phone.read("system.status")) == (429, "RATE_LIMITED")
            status, stop = await phone.emergency_stop()
            assert status == 200 and stop["stop_active"] is True


# 5. Services without the C3/C4 methods fail closed (503 NOT_AVAILABLE).


async def test_real_services_without_c3_c4_are_refused() -> None:
    with Database.open() as database:
        settings = make_settings()
        services = ServicesBeforeC3AndC4(database, settings)
        hub = EventHub()
        auth = OwnerAuth(settings)
        coordinator = Coordinator(
            WorkflowStore(database, lambda: datetime.now(UTC)), services, auth
        )
        chat = services.create_chat("owner", "Existing")
        async with rig(
            stage=4, fixes=frozenset({"C1", "C3", "C4"}), phones=True, many=True
        ) as item:
            attach_real_confirmations(item)
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()
            assert code(
                await phone.act("chats.create", {"title": "New"}, idempotency_key="c-1")
            ) == (503, "NOT_AVAILABLE")
            consent_body = {
                "profile_key": "openai-mini",
                "text": "hello",
                "expected_revision": 1,
                "include_history": True,
                "confirmed": True,
                "review_digest": "a" * 64,
            }
            _, tok = await phone.confirm(
                "chats.consent", {"conversation_id": str(chat.id)}, consent_body
            )
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params={"conversation_id": str(chat.id)},
                    confirmation=tok["confirmation"],
                )
            ) == (503, "NOT_AVAILABLE")
            assert code(
                await phone.act(
                    "chats.send",
                    {"text": "hi", "expected_revision": 1},
                    params={"conversation_id": str(chat.id)},
                    idempotency_key="s-1",
                )
            ) == (503, "NOT_AVAILABLE")


# 6. Fresh confirmation security tests (single-use, expired, wrong scope, revoked, UV, covered_by).


async def test_real_confirmations_security_and_covered_by(tmp_path: Path) -> None:
    # Warm lazy cloud imports before opening the pipe (cold import stalls > 2.5s heartbeat).
    import openai  # noqa: F401
    import pydantic_ai.models.openai  # noqa: F401
    from test_live_browser_chat import (
        _ChunkStream,
        _live_settings,
        _openai_sse_chunks,
        _prepare_live_root,
    )

    root, db_path = _prepare_live_root(tmp_path)
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    async def fake_cloud(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "remote-cloud-1"},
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
        chat1 = services.create_chat("owner", "Chat 1")
        chat2 = services.create_chat("owner", "Chat 2")
        profile_key = services.live_chat_profiles()[0].profile_key
        assert LIVE_CHAT_MAX_INPUT_TOKENS > 0 and LIVE_CHAT_MAX_OUTPUT_TOKENS > 0

        async with rig(
            stage=4, fixes=frozenset({"C1", "C3", "C4"}), phones=True, many=True
        ) as item:
            attach_real_confirmations(item)
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()

            params1 = {"conversation_id": str(chat1.id)}
            params2 = {"conversation_id": str(chat2.id)}
            review_req = {
                "profile_key": profile_key,
                "text": "Hello cloud",
                "expected_revision": 1,
                "include_history": True,
            }
            st, review = await phone.act("chats.consent_review", review_req, params=params1)
            assert st == 200
            consent_body = {
                **review_req,
                "confirmed": True,
                "review_digest": review["context_digest"],
            }

            # Missing UV flag refused.
            assert code(
                await phone.confirm("chats.consent", params1, consent_body, flags=0x01)
            ) == (
                403,
                "CONFIRMATION_FAILED",
            )

            # Valid confirmation: wrong scope refused; exact consent & covered send work once.
            st, tok_reply = await phone.confirm("chats.consent", params1, consent_body)
            assert st == 200
            tok = str(tok_reply["confirmation"])
            # Skipping consent -> refused.
            assert code(
                await phone.act(
                    "chats.send",
                    {
                        "text": "Hello cloud",
                        "expected_revision": 1,
                        "provider_profile": profile_key,
                        "consent_id": str(uuid4()),
                        "consent_digest": review["context_digest"],
                    },
                    params=params1,
                    idempotency_key="skip-1",
                    confirmation=tok,
                )
            ) == (403, "CONFIRMATION_REQUIRED")
            # Wrong chat -> refused.
            assert code(
                await phone.act("chats.consent", consent_body, params=params2, confirmation=tok)
            ) == (403, "CONFIRMATION_REQUIRED")
            # Changed text -> refused.
            assert code(
                await phone.act(
                    "chats.consent",
                    {**consent_body, "text": "Evil"},
                    params=params1,
                    confirmation=tok,
                )
            ) == (403, "CONFIRMATION_REQUIRED")
            # Exact consent succeeds ONCE.
            st, consent = await phone.act(
                "chats.consent", consent_body, params=params1, confirmation=tok
            )
            assert st == 200
            # Reusing token for consent -> refused.
            assert code(
                await phone.act("chats.consent", consent_body, params=params1, confirmation=tok)
            ) == (403, "CONFIRMATION_REQUIRED")
            # Clear rate-limit window so remaining confirmation checks test auth, not throttling.
            item.controller._authority._windows.clear()
            # Covered send with changed text -> refused.
            assert code(
                await phone.act(
                    "chats.send",
                    {
                        "text": "Changed",
                        "expected_revision": 1,
                        "provider_profile": profile_key,
                        "consent_id": consent["consent_id"],
                        "consent_digest": consent["context_digest"],
                    },
                    params=params1,
                    idempotency_key="chg-1",
                    confirmation=tok,
                )
            ) == (403, "CONFIRMATION_REQUIRED")
            # Exact covered send succeeds ONCE.
            send_body = {
                "text": "Hello cloud",
                "expected_revision": 1,
                "provider_profile": profile_key,
                "consent_id": consent["consent_id"],
                "consent_digest": consent["context_digest"],
                "include_history": True,
            }
            st, turn = await phone.act(
                "chats.send",
                send_body,
                params=params1,
                idempotency_key="cloud-1",
                confirmation=tok,
            )
            assert st == 200 and turn["turn_id"], (st, turn)
            # Second send with same token -> refused.
            assert code(
                await phone.act(
                    "chats.send",
                    send_body,
                    params=params1,
                    idempotency_key="cloud-2",
                    confirmation=tok,
                )
            ) == (403, "CONFIRMATION_REQUIRED")

            # Wait for background cloud turn to finish cleanly before closing the DB.
            async with asyncio.timeout(5):
                while services.conversation("owner", chat1.id, 0, 50).active_turn is not None:
                    await asyncio.sleep(0.05)

            # C4 open-consent reuse and C3 cross-session consent denial.
            item.controller._authority._windows.clear()
            _, rev2 = await phone.act("chats.consent_review", review_req, params=params2)
            c_body2 = {
                **review_req,
                "confirmed": True,
                "review_digest": rev2["context_digest"],
            }
            st_ta, t_a = await phone.confirm("chats.consent", params2, c_body2)
            assert st_ta == 200, (st_ta, t_a)
            st_a, ca = await phone.act(
                "chats.consent", c_body2, params=params2, confirmation=str(t_a["confirmation"])
            )
            st_tb, t_b = await phone.confirm("chats.consent", params2, c_body2)
            assert st_tb == 200, (st_tb, t_b)
            st_b, cb = await phone.act(
                "chats.consent", c_body2, params=params2, confirmation=str(t_b["confirmation"])
            )
            assert st_a == st_b == 200 and ca["consent_id"] == cb["consent_id"]
            with pytest.raises(Exception, match="CONSENT_REQUIRED"):
                services.submit_message(
                    "owner",
                    chat2.id,
                    "cross-sess",
                    MessageRequest(
                        text="Hello cloud",
                        expected_revision=1,
                        mode="conversation",
                        provider_profile=profile_key,
                        consent_id=UUID(ca["consent_id"]),
                        consent_digest=ca["context_digest"],
                    ),
                    session="phone:1:999",
                )

            # Expired token (> 60s) -> refused.
            item.controller._authority._windows.clear()
            st_exp, exp_reply = await phone.confirm("chats.consent", params1, consent_body)
            assert st_exp == 200, (st_exp, exp_reply)
            item.clock.now += 61
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params=params1,
                    confirmation=str(exp_reply["confirmation"]),
                )
            ) == (403, "CONFIRMATION_REQUIRED")

            # Another sign-in invalidates earlier token.
            st_sess, sess_tok = await phone.confirm("chats.consent", params1, consent_body)
            assert st_sess == 200, (st_sess, sess_tok)
            assert (await phone.sign_in())[0] == 200
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params=params1,
                    confirmation=str(sess_tok["confirmation"]),
                )
            ) == (403, "CONFIRMATION_REQUIRED")

            # Sign-out invalidates token.
            item.controller._authority._windows.clear()
            st_out, out_tok = await phone.confirm("chats.consent", params1, consent_body)
            assert st_out == 200, (st_out, out_tok)
            assert (await phone.act("remote.sign_out", {}))[0] == 200
            assert (await phone.sign_in())[0] == 200
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params=params1,
                    confirmation=str(out_tok["confirmation"]),
                )
            ) == (403, "CONFIRMATION_REQUIRED")

            # Remote off/on invalidates token.
            item.controller._authority._windows.clear()
            st_off, off_tok = await phone.confirm("chats.consent", params1, consent_body)
            assert st_off == 200, (st_off, off_tok)
            await item.controller.turn_off()
            await item.controller.turn_on()
            assert (await phone.sign_in())[0] == 200
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params=params1,
                    confirmation=str(off_tok["confirmation"]),
                )
            ) == (403, "CONFIRMATION_REQUIRED")

            # Revocation invalidates token.
            item.controller._authority._windows.clear()
            st_rev, rev_tok = await phone.confirm("chats.consent", params1, consent_body)
            assert st_rev == 200, (st_rev, rev_tok)
            await item.controller.revoke_phone()
            assert code(
                await phone.act(
                    "chats.consent",
                    consent_body,
                    params=params1,
                    confirmation=str(rev_tok["confirmation"]),
                )
            ) == (401, "UNAUTHORIZED")


# 7. Stage 4 core rules, C4 chat idempotency, streaming, stop, and 20 forced disconnects.


async def test_real_stage4_chat_rules_streaming_and_20_forced_disconnects() -> None:
    with Database.open() as database:
        settings = make_settings()
        services = Services(database, settings)
        hub = EventHub()
        auth = OwnerAuth(settings)
        coordinator = Coordinator(
            WorkflowStore(database, lambda: datetime.now(UTC)), services, auth
        )
        async with rig(
            stage=4, fixes=frozenset({"C1", "C3", "C4"}), phones=True, many=True
        ) as item:
            attach_real_confirmations(item)
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()

            # C4 idempotent chats.create.
            st1, c1 = await phone.act("chats.create", {"title": "Mobile"}, idempotency_key="mk-1")
            st2, c2 = await phone.act("chats.create", {"title": "Mobile"}, idempotency_key="mk-1")
            assert st1 == st2 == 200 and c1["id"] == c2["id"]
            chat_id = c1["id"]
            params = {"conversation_id": chat_id}

            # Rename.
            st, renamed = await phone.act(
                "chats.rename", {"title": "Renamed", "expected_revision": 1}, params=params
            )
            assert st == 200 and renamed["title"] == "Renamed" and renamed["revision"] == 2

            # Core rules: /task, non-conversation mode, voice lease all refused.
            for bad in (
                {"text": "/task status", "expected_revision": 2},
                {"text": "\u200b/task status", "expected_revision": 2},
                {"text": "hi", "expected_revision": 2, "mode": "auto"},
                {"text": "hi", "expected_revision": 2, "voice_lease": ID},
            ):
                assert code(
                    await phone.act("chats.send", bad, params=params, idempotency_key=str(uuid4()))
                ) == (403, "LAPTOP_ONLY")

            # 20 forced disconnects across before, during, and after sending.
            rev = 2
            for index in range(20):
                # Reset per-minute core rate-limit window between bursts so all 20 run rapidly.
                item.controller._authority._windows.clear()
                key = f"disc-{index}"
                text = f"Message number {index}"
                body = {"text": text, "expected_revision": rev}
                phase = index % 3
                if phase == 0:
                    # Forced TCP disconnect BEFORE sending: check state first, then send.
                    socket.create_connection(("127.0.0.1", item.port), 5).close()
                    _, state = await phone.read(
                        "chats.read", conversation_id=chat_id, after=0, limit=100
                    )
                    assert state["revision"] == rev
                    st, turn = await phone.act(
                        "chats.send", body, params=params, idempotency_key=key
                    )
                    assert st == 200
                elif phase == 1:
                    # Forced TCP disconnect DURING sending (connect, send partial, close).
                    with socket.create_connection(("127.0.0.1", item.port), 5) as sock:
                        sock.sendall(
                            f"POST /v1/op/chats.send HTTP/1.1\r\nHost: {PHONE_HOST}\r\n"
                            f"Origin: {PHONE_ORIGIN}\r\nContent-Type: application/json\r\n"
                            "Content-Length: 500\r\n\r\n{".encode("ascii")
                        )
                    # Check state first -> absent -> send with SAME key.
                    _, state = await phone.read(
                        "chats.read", conversation_id=chat_id, after=0, limit=100
                    )
                    assert state["revision"] == rev
                    st, turn = await phone.act(
                        "chats.send", body, params=params, idempotency_key=key
                    )
                    assert st == 200
                else:
                    # Forced TCP disconnect AFTER sending: the answer never reaches the phone.
                    await send_and_drop(phone, item.port, body, params, key)
                    async with asyncio.timeout(5):
                        while True:
                            _, state = await phone.read(
                                "chats.read", conversation_id=chat_id, after=0, limit=100
                            )
                            if any(m["content"] == text for m in state["messages"]):
                                break
                            item.controller._authority._windows.clear()
                            await asyncio.sleep(0.05)
                    # The message is there. The same key gives the same turn, not a second one.
                    st, turn = await phone.act(
                        "chats.send", body, params=params, idempotency_key=key
                    )
                    assert st == 200
                    assert turn["user_message_id"] == next(
                        m["id"] for m in state["messages"] if m["content"] == text
                    )

                # Stream events for completed turn.
                reader, writer = await open_phone_stream(
                    phone,
                    item.port,
                    "chats.events",
                    {"conversation_id": chat_id, "turn_id": turn["turn_id"], "cursor": 0},
                )
                raw = await asyncio.wait_for(reader.read(8192), timeout=5)
                writer.close()
                assert b"text/event-stream" in raw

                # The answer to a message comes before its reply is finished.
                async with asyncio.timeout(5):
                    while services.conversation("owner", UUID(chat_id), 0, 1).active_turn:
                        await asyncio.sleep(0.02)
                _, after = await phone.read(
                    "chats.read", conversation_id=chat_id, after=0, limit=100
                )
                rev = after["revision"]

            _, final_chat = await phone.read(
                "chats.read", conversation_id=chat_id, after=0, limit=100
            )
            user_msgs = [m["content"] for m in final_chat["messages"] if m["role"] == "user"]
            assert user_msgs == [f"Message number {i}" for i in range(20)]

            # Revoking closes an open chats.events stream within 2 seconds.
            st, active_turn = await phone.act(
                "chats.send",
                {"text": "stream test", "expected_revision": rev},
                params=params,
                idempotency_key="rev-stream",
            )
            assert st == 200
            started = time.perf_counter()
            reader, writer = await open_phone_stream(
                phone,
                item.port,
                "chats.events",
                {"conversation_id": chat_id, "turn_id": active_turn["turn_id"], "cursor": 0},
            )
            await asyncio.wait_for(reader.read(4096), timeout=5)
            await item.controller.revoke_phone()
            while await asyncio.wait_for(reader.read(4096), timeout=3):
                pass
            writer.close()
            assert time.perf_counter() - started < 2.5


# 8. Reviewer regression tests: H1 lock ordering, M1 EventHub counter release, M2 review_digest.


def test_sim_confirmations_no_lock_inversion_and_requires_digest() -> None:
    import threading

    from ai_assistant.remote.authority import Admitted
    from ai_assistant.remote.identity import Claim, Device
    from ai_assistant.remote.permissions import find
    from ai_assistant.remote.phones import Phones

    events: list[tuple[str, int]] = []
    phones = Phones(None, lambda e, c: events.append((e, c)))
    conf = PhoneConfirmations(
        phones, lambda e, c: events.append((e, c)), stage=4, fixes=frozenset({"C1", "C3", "C4"})
    )
    op = find("chats.consent", stage=4, fixes=frozenset({"C1", "C3", "C4"}))

    # M2: missing review_digest refused for chats.consent.
    with pytest.raises(Exception) as exc:
        conf._start(
            Admitted(
                op,
                Device(1, 1),
                {"conversation_id": ID},
                {
                    "operation": "chats.consent",
                    "params": {"conversation_id": ID},
                    "body": {
                        "profile_key": "openai-mini",
                        "text": "hi",
                        "expected_revision": 1,
                        "include_history": True,
                        "confirmed": True,
                    },
                },
            )
        )
    assert getattr(exc.value, "status", None) == 422

    # H1: concurrent end_sessions()/revoke_all() and redeem() must never deadlock.
    stop = threading.Event()
    errors: list[Exception] = []

    def churn_phones() -> None:
        try:
            for _ in range(200):
                phones.end_sessions()
                phones.revoke_all()
        except Exception as err:  # pragma: no cover
            errors.append(err)
        finally:
            stop.set()

    def churn_redeem() -> None:
        claim = Claim(Device(1, 1), "chats.consent", {"conversation_id": ID}, None, None)
        try:
            while not stop.is_set():
                conf.redeem("bad-token", claim)
        except Exception as err:  # pragma: no cover
            errors.append(err)

    t1 = threading.Thread(target=churn_phones)
    t2 = threading.Thread(target=churn_redeem)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert not t1.is_alive() and not t2.is_alive(), "Deadlock between Phones and Confirmations"
    assert errors == []
    phones.close()


async def test_sim_chats_events_releases_counters_without_iteration() -> None:
    from ai_assistant.api.auth import Principal
    from ai_assistant.remote.authority import Admitted
    from ai_assistant.remote.permissions import find

    with Database.open() as database:
        settings = make_settings()
        services = Services(database, settings)
        hub = EventHub()
        chat = services.create_chat("owner", "Stream Cleanup")
        turn, _ = services.submit_message(
            "owner",
            chat.id,
            "k-1",
            MessageRequest(text="hi", expected_revision=1),
            session="phone:1:1",
        )
        handlers = chatting_handlers(services, hub)
        op = find("chats.events", stage=4, fixes=frozenset({"C1", "C3", "C4"}))
        stream = await handlers["chats.events"](
            Principal("remote", 1),
            Admitted(
                op, None, {"conversation_id": str(chat.id), "turn_id": str(turn.turn_id)}, None
            ),
        )
        assert hub._active == 1
        assert hasattr(stream, "aclose")
        await stream.aclose()  # type: ignore[union-attr]
        assert hub._active == 0
