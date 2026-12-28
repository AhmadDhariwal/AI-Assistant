"""Tracks A, B and C joined: the wiring in app.py, the real Services, session end, the newest
messages, Emergency Stop under load and the first cloud message.

REAL here: create_app with its lifespan, Services, Coordinator, EventHub, SQLite, the pipe, the
gateway process, phone keys, passkey checks and confirmations. SIMULATED here: the phone
(software), Tailscale, the service account and every provider. No request leaves the computer.
"""

import asyncio
import functools
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from remote_fixture import ALL_FIXES, rig
from soft_phone import SoftPhone
from test_live_browser_chat import _live_settings, _prepare_live_root
from test_remote_stage3_4 import (
    attach_real_confirmations,
    code,
    make_settings,
    open_phone_stream,
)

from ai_assistant.api import app as app_module
from ai_assistant.api.app import create_app
from ai_assistant.api.auth import RateWindow
from ai_assistant.api.errors import PublicError
from ai_assistant.api.events import EventHub
from ai_assistant.api.schemas import MessageRequest, TaskRequest
from ai_assistant.api.services import Services
from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.remote.constants import DONE_FIXES, ENABLED_STAGE
from ai_assistant.remote.controller import RemoteController
from ai_assistant.remote.permissions import TABLE
from ai_assistant.storage.database import Database

SRC = Path(__file__).resolve().parents[2] / "src"
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


class Joined:
    """The running app with a signed-in software phone."""

    def __init__(self, item, app, services: Services, phone: SoftPhone) -> None:
        self.item, self.app, self.services, self.phone = item, app, services, phone

    def fresh_minute(self) -> None:
        self.item.controller._authority._windows.clear()

    async def quiet(self, chat: str) -> None:
        async with asyncio.timeout(10):
            while self.services.conversation("owner", UUID(chat), 0, 1).active_turn is not None:
                await asyncio.sleep(0.02)


@asynccontextmanager
async def joined(
    monkeypatch, database, settings, *, stage=4, fixes=ALL_FIXES, sign_in=True, web=None, **app
):
    built: list[Services] = []

    def services(*args, **kwargs) -> Services:
        built.append(Services(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(app_module, "Services", services)
    page = {} if web is None else {"web": str(web)}
    async with rig(stage=stage, fixes=fixes, phones=True, many=True, **page) as item:
        attach_real_confirmations(item)
        made = create_app(settings, database, remote=item.controller, **app)
        async with made.router.lifespan_context(made):
            await item.controller.turn_on()
            phone = SoftPhone(item)
            if sign_in:
                await phone.pair()
                assert (await phone.sign_in())[0] == 200
            yield Joined(item, made, built[0], phone)


# The wiring.


async def test_real_app_connects_the_phone_to_the_laptops_own_parts(monkeypatch) -> None:
    hub, order = EventHub(), []
    attach, start = RemoteController.attach, RemoteController.start

    def attached(self, handlers) -> None:
        order.append(sorted(handlers))
        attach(self, handlers)

    async def started(self) -> None:
        order.append("start")
        await start(self)

    with Database.open() as database:
        async with rig(stage=4, fixes=ALL_FIXES, phones=True, many=True) as item:
            attach_real_confirmations(item)
            monkeypatch.setattr(RemoteController, "attach", attached)
            monkeypatch.setattr(RemoteController, "start", started)
            app = create_app(make_settings(), database, remote=item.controller, events=hub)
            async with app.router.lifespan_context(app):
                # Once, with every handler of Stage 3 and Stage 4, and before the start.
                assert order[1:] == ["start"]
                assert order[0] == sorted(
                    [op.name for op in TABLE if op.stage in (3, 4)] + ["remote.models"]
                )
                await item.controller.turn_on()
                phone = SoftPhone(item)
                await phone.pair()
                await phone.sign_in()
                _, chat = await phone.act("chats.create", {"title": "One"}, idempotency_key="k-1")
                where = {"conversation_id": chat["id"]}
                status, turn = await phone.act(
                    "chats.send",
                    {"text": "Hello", "expected_revision": 1},
                    params=where,
                    idempotency_key="k-2",
                )
                assert status == 200
                # The laptop's page follows the same hub.
                assert UUID(turn["turn_id"]) in hub._turns


async def test_real_stage_2_refuses_everything_with_the_wiring(monkeypatch) -> None:
    from remote_fixture import sample

    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), stage=2, fixes=DONE_FIXES) as run:
            for operation in TABLE:
                params, body = sample(operation)
                key = None if operation.read else "k"
                status, reply = await run.phone.act(
                    operation.name, body, params=params, idempotency_key=key
                )
                assert status == 403, operation.name
                assert reply["error"]["code"] in ("NOT_ENABLED", "LAPTOP_ONLY")
                run.fresh_minute()
            assert (await run.phone.emergency_stop())[0] == 403
            assert run.services.status().stop_active is False


async def test_real_stage_3_only_reads_and_stops_with_the_wiring(monkeypatch) -> None:
    """The finished fixes of the program, through the gateway and the laptop's own handlers."""
    from remote_fixture import sample

    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings(), stage=3, fixes=DONE_FIXES) as run:
            chat = run.services.create_chat("owner", "Invented")
            passed: dict[str, int] = {}
            for operation in TABLE:
                if operation.name == "system.stop":
                    continue
                params, body = sample(operation)
                if operation.name == "chats.read":
                    params = {"conversation_id": str(chat.id)}
                key = None if operation.read else "k"
                status, reply = await run.phone.act(
                    operation.name, body, params=params, idempotency_key=key
                )
                if status == 403:
                    assert reply["error"]["code"] in ("NOT_ENABLED", "LAPTOP_ONLY")
                else:
                    assert operation.read, operation.name
                    passed[operation.name] = status
                run.fresh_minute()
            # Lists answer. A single item that does not exist is "not found", never "not enabled".
            assert passed == {
                "chats.list": 200,
                "chats.read": 200,
                "coding.list": 200,
                "coding.read": 404,
                "system.status": 200,
                "tasks.audit": 404,
                "tasks.list": 200,
                "tasks.read": 404,
                "workflows.list": 200,
                "workflows.read": 404,
            }
            # The helpers of Stage 4 stay closed too, and nothing was written.
            for name in ("remote.models", "remote.confirm_start", "remote.confirm"):
                status, reply = await run.phone.act(name, None if name == "remote.models" else {})
                assert (status, reply["error"]["code"]) == (403, "NOT_ENABLED"), name
                run.fresh_minute()
            page = run.services.conversation("owner", chat.id, 0, 10)
            assert (page.title, page.messages) == ("Invented", [])
            assert len((await run.phone.act("chats.list"))[1]["items"]) == 1
            # Emergency Stop works. Its reset stays on the laptop.
            assert (await run.phone.emergency_stop())[1]["stop_active"] is True
            status, reply = await run.phone.act(
                "system.stop", {"action": "reset", "expected_generation": 1}
            )
            assert (status, reply["error"]["code"]) == (403, "LAPTOP_ONLY")
            assert run.services.status().stop_active is True


async def test_real_stage_4_opens_exact_18_operations_with_the_wiring(monkeypatch) -> None:
    """With production Stage 4 constants, exactly 18 of 66 laptop operations open and 48 refuse."""
    from remote_fixture import sample

    assert (ENABLED_STAGE, DONE_FIXES) == (4, frozenset({"C1", "C2", "C3", "C4"}))
    with Database.open() as database:
        async with joined(
            monkeypatch, database, make_settings(), stage=ENABLED_STAGE, fixes=DONE_FIXES
        ) as run:
            chat = run.services.create_chat("owner", "Stage 4 Probe")
            opened: set[str] = set()
            refused: dict[str, str] = {}
            for operation in TABLE:
                if operation.name == "system.stop":
                    continue
                params, body = sample(operation)
                if "conversation_id" in params:
                    params = {**params, "conversation_id": str(chat.id)}
                if operation.name == "chats.send":
                    body = {"text": "Stage 4 probe", "expected_revision": 1}
                key = None if operation.read else str(uuid4())
                if operation.name == "chats.events":
                    status, reply = await run.phone.act(operation.name, None, params=params)
                else:
                    status, reply = await run.phone.act(
                        operation.name, body, params=params, idempotency_key=key
                    )
                err_code = (
                    reply.get("error", {}).get("code")
                    if isinstance(reply, dict) and isinstance(reply.get("error"), dict)
                    else None
                )
                if status == 403 and err_code in ("NOT_ENABLED", "LAPTOP_ONLY"):
                    refused[operation.name] = err_code
                else:
                    # Either succeeded or reached the handler/confirmation gate (never NOT_ENABLED).
                    opened.add(operation.name)
                if operation.name == "chats.send" and status == 200:
                    await run.quiet(str(chat.id))
                run.fresh_minute()

            # Emergency Stop activates (18th open operation); reset stays laptop-only.
            stop_status, stop_reply = await run.phone.emergency_stop()
            assert stop_status == 200 and stop_reply["stop_active"] is True
            opened.add("system.stop")
            reset_status, reset_reply = await run.phone.act(
                "system.stop", {"action": "reset", "expected_generation": 1}
            )
            assert (reset_status, reset_reply["error"]["code"]) == (403, "LAPTOP_ONLY")

            expected_18 = {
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
            }
            assert len(opened) == 18
            assert len(refused) == 48
            assert opened == expected_18
            assert len(opened) + len(refused) == 66


async def test_real_stopped_cloud_and_failed_replies_report_disposition(
    monkeypatch, tmp_path: Path
) -> None:
    """Stopped partial cloud replies and failed replies carry disposition across reopen."""
    from ai_assistant.domain.conversations import ConversationManager, TurnSubmission

    partial_sent = asyncio.Event()
    release = asyncio.Event()

    class SlowCloudStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for part in ("Partial cloud words. ", "Waiting before stop..."):
                chunk = (
                    'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1,'
                    '"model":"gpt-5.4-mini","choices":[{"index":0,"delta":'
                    f'{{"role":"assistant","content":"{part}"}},"finish_reason":null}}]}}\n\n'
                )
                yield chunk.encode("utf-8")
            partial_sent.set()
            await release.wait()

        async def aclose(self) -> None:
            release.set()

    async def cloud(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "stop-disp-1"},
            stream=SlowCloudStream(),
        )

    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: NOW,
            live_transports={"openai": httpx.MockTransport(cloud)},
        ) as run:
            chat = run.services.create_chat("owner", "Dispositions")
            where = {"conversation_id": str(chat.id)}
            profile = run.services.live_chat_profiles()[0].profile_key
            wanted = {
                "profile_key": profile,
                "text": "Stream then stop",
                "expected_revision": 1,
                "include_history": True,
            }
            _, review = await run.phone.act("chats.consent_review", wanted, params=where)
            asked = {**wanted, "confirmed": True, "review_digest": review["context_digest"]}
            _, tok = await run.phone.confirm("chats.consent", where, asked)
            confirmation = str(tok["confirmation"])
            _, consent = await run.phone.act(
                "chats.consent", asked, params=where, confirmation=confirmation
            )
            status, sent_turn = await run.phone.act(
                "chats.send",
                {
                    "text": "Stream then stop",
                    "expected_revision": 1,
                    "provider_profile": profile,
                    "consent_id": consent["consent_id"],
                    "consent_digest": consent["context_digest"],
                    "include_history": True,
                },
                params=where,
                idempotency_key="disp-stop-1",
                confirmation=confirmation,
            )
            assert status == 200
            await asyncio.wait_for(partial_sent.wait(), timeout=5)
            # Wait until the service has emitted at least one text_delta before stopping.
            reader, writer = await open_phone_stream(
                run.phone,
                run.item.port,
                "chats.events",
                {"conversation_id": str(chat.id), "turn_id": sent_turn["turn_id"], "cursor": 0},
            )
            try:
                seen = b""
                async with asyncio.timeout(5):
                    while b"text_delta" not in seen:
                        part = await reader.read(4096)
                        if not part:
                            break
                        seen += part
                assert b"text_delta" in seen
            finally:
                writer.close()
            stop_status, _ = await run.phone.act(
                "chats.stop", {"turn_id": sent_turn["turn_id"]}, params=where
            )
            assert stop_status == 200
            await run.quiet(str(chat.id))

            # Also record a failed reply with stored message content on the laptop.
            mgr = ConversationManager(database)
            rev = run.services.conversation("owner", chat.id, 0, 10).revision
            failed_turn, _ = mgr.submit(
                "owner",
                TurnSubmission(
                    conversation_id=chat.id,
                    request_key="disp-fail-1",
                    expected_revision=rev,
                    text="Trigger failure",
                    mode="conversation",
                ),
                NOW + timedelta(seconds=1),
            )
            mgr.claim_generation(
                "owner", chat.id, failed_turn.id, rev + 1, NOW + timedelta(seconds=2)
            )
            mgr.finish_generation(
                "owner",
                chat.id,
                failed_turn.id,
                rev + 2,
                "FAILED",
                NOW + timedelta(seconds=3),
                text="Partial failure note",
            )

            # Reading twice (as after closing and reopening the chat) reports both dispositions.
            for _ in range(2):
                st, detail = await run.phone.read("chats.read", **where, limit=50)
                assert st == 200
                interrupted = [
                    m
                    for m in detail["messages"]
                    if m["role"] == "assistant" and m["disposition"] == "interrupted"
                ]
                failed = [
                    m
                    for m in detail["messages"]
                    if m["role"] == "assistant" and m["disposition"] == "failed"
                ]
                assert len(interrupted) == 1
                assert "Partial cloud words." in interrupted[0]["content"]
                assert len(failed) == 1
                assert failed[0]["content"] == "Partial failure note"


async def test_real_stop_from_the_phone_also_ends_voice(monkeypatch) -> None:
    from ai_assistant.voice.service import SyntheticVoice, Voice

    callers: list[str] = []
    real = Voice.reap

    def reap(self) -> None:
        callers.append(threading.current_thread().name)
        real(self)

    monkeypatch.setattr(Voice, "reap", reap)
    with Database.open() as database:
        async with joined(
            monkeypatch, database, make_settings(), stage=3, voice_fixture=SyntheticVoice()
        ) as run:
            # The monitor looks on the event loop. Only the stop itself uses this thread.
            assert not [name for name in callers if name.startswith("remote-stop-now")]
            assert (await run.phone.emergency_stop())[1]["stop_active"] is True
            assert [name for name in callers if name.startswith("remote-stop-now")]


# The end of a session, with nothing replaced.


@pytest.mark.parametrize("end", ["sign_out", "new_sign_in", "revoke", "remote_off"])
async def test_real_unused_consent_and_confirmation_end_with_the_session(
    monkeypatch, tmp_path: Path, end: str
) -> None:
    calls: list[httpx.Request] = []

    async def cloud(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: NOW,
            live_transports={"openai": httpx.MockTransport(cloud)},
        ) as run:
            phone = run.phone
            chat = run.services.create_chat("owner", "Cloud")
            where = {"conversation_id": str(chat.id)}
            profile = run.services.live_chat_profiles()[0].profile_key

            async def prepare(text: str) -> tuple[dict[str, object], dict[str, object], str]:
                """The consent request, the unused consent and its confirmation token."""
                wanted = {
                    "profile_key": profile,
                    "text": text,
                    "expected_revision": 1,
                    "include_history": True,
                }
                _, review = await phone.act("chats.consent_review", wanted, params=where)
                asked = {**wanted, "confirmed": True, "review_digest": review["context_digest"]}
                status, token = await phone.confirm("chats.consent", where, asked)
                assert status == 200, token
                return asked, review, str(token["confirmation"])

            asked, _, used = await prepare("First text")
            status, consent = await phone.act(
                "chats.consent", asked, params=where, confirmation=used
            )
            assert status == 200, consent
            run.fresh_minute()
            other, _, unused = await prepare("Second text")
            run.fresh_minute()
            send = {
                "text": "First text",
                "expected_revision": 1,
                "provider_profile": profile,
                "consent_id": consent["consent_id"],
                "consent_digest": consent["context_digest"],
                "include_history": True,
            }

            if end == "sign_out":
                assert (await phone.act("remote.sign_out", {}))[0] == 200
            elif end == "revoke":
                await run.item.controller.revoke_phone()
            elif end == "remote_off":
                await run.item.controller.turn_off()
                await run.item.controller.turn_on()
            if end == "revoke":
                old = phone
                phone = SoftPhone(run.item)
                await phone.pair()
                assert (await old.act("chats.send", send, params=where, idempotency_key="x"))[
                    0
                ] == 401
            assert (await phone.sign_in())[0] == 200

            # The confirmation of the consent and the one that was never used.
            for token in (used, unused):
                assert code(
                    await phone.act(
                        "chats.send",
                        send,
                        params=where,
                        idempotency_key=str(uuid4()),
                        confirmation=token,
                    )
                ) == (403, "CONFIRMATION_REQUIRED")
            run.fresh_minute()
            assert code(
                await phone.act("chats.consent", other, params=where, confirmation=unused)
            ) == (403, "CONFIRMATION_REQUIRED")
            # The laptop's own chat service refuses the old consent too, whoever asks.
            device = run.item.phones.view()
            assert device is not None
            # "phone:1:1", the consent's own ended session, is tested in
            # test_real_old_session_name_is_worth_nothing_without_the_session.
            for session in ("phone:1:2", "phone:2:1", "laptop:1", "native"):
                with pytest.raises(PublicError) as refused:
                    run.services.submit_message(
                        "owner", chat.id, str(uuid4()), MessageRequest(**send), session=session
                    )
                assert refused.value.code == "CONSENT_REQUIRED", session
            assert run.services.conversation("owner", chat.id, 0, 10).messages == []
            assert calls == []


async def test_real_old_consent_is_answered_with_410(monkeypatch, tmp_path: Path) -> None:
    clock = [NOW]
    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: clock[0],
            live_transports={"openai": httpx.MockTransport(lambda request: httpx.Response(500))},
        ) as run:
            chat = run.services.create_chat("owner", "Cloud")
            where = {"conversation_id": str(chat.id)}
            wanted = {
                "profile_key": run.services.live_chat_profiles()[0].profile_key,
                "text": "Hello",
                "expected_revision": 1,
                "include_history": True,
            }
            _, review = await run.phone.act("chats.consent_review", wanted, params=where)
            asked = {**wanted, "confirmed": True, "review_digest": review["context_digest"]}
            _, token = await run.phone.confirm("chats.consent", where, asked)
            _, consent = await run.phone.act(
                "chats.consent", asked, params=where, confirmation=str(token["confirmation"])
            )
            from datetime import timedelta

            clock[0] += timedelta(minutes=10)
            assert code(
                await run.phone.act(
                    "chats.send",
                    {
                        "text": "Hello",
                        "expected_revision": 1,
                        "provider_profile": wanted["profile_key"],
                        "consent_id": consent["consent_id"],
                        "consent_digest": consent["context_digest"],
                        "include_history": True,
                    },
                    params=where,
                    idempotency_key="late",
                    confirmation=str(token["confirmation"]),
                )
            ) == (410, "CONSENT_EXPIRED")


# Long chats.


async def test_real_newest_messages_come_first_and_older_ones_page_by_page(monkeypatch) -> None:
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            run.services._intakes = RateWindow(1000)  # The laptop accepts 30 in one minute.
            chat = run.services.create_chat("owner", "Long")
            body = {"text": "", "expected_revision": 1}
            for number in range(65):  # 65 messages and 65 answers.
                body["text"] = f"Message {number}"
                status, _ = await run.phone.act(
                    "chats.send",
                    body,
                    params={"conversation_id": str(chat.id)},
                    idempotency_key=f"m-{number}",
                )
                assert status == 200
                await run.quiet(str(chat.id))
                body["expected_revision"] = run.services.conversation(
                    "owner", chat.id, 0, 1
                ).revision
                run.fresh_minute()
            where = {"conversation_id": str(chat.id)}
            _, newest = await run.phone.read("chats.read", **where, limit=50)
            seen = [m["sequence"] for m in newest["messages"]]
            assert seen == list(range(81, 131))
            assert newest["messages"][-2]["content"] == "Message 64"
            while seen[0] > 1:
                after = max(0, seen[0] - 1 - 50)
                _, older = await run.phone.read(
                    "chats.read", **where, after=after, limit=min(50, seen[0] - 1)
                )
                seen = [m["sequence"] for m in older["messages"]] + seen
            assert seen == list(range(1, 131))
            # The laptop's own page is unchanged: without `after` it starts at the first message.
            transport = httpx.ASGITransport(app=run.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8000"
            ) as laptop:
                from test_http_chat import NATIVE

                reply = await laptop.get(f"/api/v1/conversations/{chat.id}", headers=NATIVE)
            assert reply.status_code == 200, reply.text
            assert reply.json()["messages"][0]["sequence"] == 1


async def test_real_mock_reply_is_live_and_can_be_stopped(monkeypatch) -> None:
    from ai_assistant.llm import adapters

    async def slow(messages, info):
        for number in range(100):
            yield f"part {number} "
            await asyncio.sleep(0.05)

    monkeypatch.setattr(adapters, "_mock_stream", slow)
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            _, models = await run.phone.read("remote.models")
            assert (models["mock"], models["models"]) == (True, [])
            chat = run.services.create_chat("owner", "Live")
            where = {"conversation_id": str(chat.id)}
            started = time.monotonic()
            status, turn = await run.phone.act(
                "chats.send",
                {"text": "Hi", "expected_revision": 1},
                params=where,
                idempotency_key="live",
            )
            # The answer must not wait for the whole reply, or the phone could never stop it.
            assert status == 200 and time.monotonic() - started < 2
            assert turn["state"] in ("QUEUED", "GENERATING")
            await asyncio.sleep(0.3)
            stopped, _ = await run.phone.act(
                "chats.stop", {"turn_id": turn["turn_id"]}, params=where
            )
            assert stopped == 200
            await run.quiet(str(chat.id))
            assert run.services.turn("owner", chat.id, UUID(turn["turn_id"])).state == "INTERRUPTED"


def test_sim_the_mock_and_other_models_are_never_on_together() -> None:
    """So the phone needs no mock entry in its list of models (Track C, L5)."""
    cloud = _live_settings(enable_live_chat=True)
    assert cloud.default_model_provider == ""
    both = cloud.model_dump() | {
        "local_api_token": cloud.local_api_token,
        "openai_api_key": cloud.openai_api_key,
        "default_model_provider": "mock",
    }
    with pytest.raises(ConfigurationError, match="Requested capability is unavailable"):
        Settings.model_validate(both)
    assert Settings.model_validate(both | {"default_model_provider": ""}).enable_live_chat


# Emergency Stop under load.


async def test_real_stop_works_with_a_full_pool_and_a_message_being_saved(monkeypatch) -> None:
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            chat = run.services.create_chat("owner", "Busy")
            run.services.submit_task(
                "owner", TaskRequest(instruction="check health", routing_profile="offline"), "t"
            )
            loop = asyncio.get_running_loop()
            pool = ThreadPoolExecutor(2, "full-pool")
            loop.set_default_executor(pool)
            release = threading.Event()
            blocked = [loop.run_in_executor(None, release.wait) for _ in range(8)]
            real = run.services.submit_message

            @functools.wraps(real)
            def slow(*args, **kwargs):  # The save holds ``hub.gate`` all this time.
                release.wait(20)
                return real(*args, **kwargs)

            monkeypatch.setattr(run.services, "submit_message", slow)
            saving = asyncio.create_task(
                run.phone.act(
                    "chats.send",
                    {"text": "Saved at the same moment", "expected_revision": 1},
                    params={"conversation_id": str(chat.id)},
                    idempotency_key="same-moment",
                )
            )
            await asyncio.sleep(0.5)
            assert not saving.done() and run.item.controller._link._work
            try:
                started = time.monotonic()
                async with asyncio.timeout(3):
                    status, stop = await run.phone.emergency_stop()
                assert time.monotonic() - started < 3
                assert status == 200 and stop["stop_active"] is True
                assert run.services.status().stop_active is True
            finally:
                release.set()
                await asyncio.gather(*blocked)
            # The message that was waiting is refused. Nothing starts after the stop.
            assert code(await saving) == (503, "STOP_ACTIVE")
            assert run.services.conversation("owner", chat.id, 0, 10).messages == []


async def test_real_stop_right_after_a_save_ends_that_message(monkeypatch) -> None:
    """The other order: the message is stored, and the stop comes before its reply starts."""
    with Database.open() as database:
        async with joined(monkeypatch, database, make_settings()) as run:
            chat = run.services.create_chat("owner", "Busy")
            real, stored, go = run.services.submit_message, threading.Event(), threading.Event()

            @functools.wraps(real)
            def submit(*args, **kwargs):
                result = real(*args, **kwargs)
                stored.set()
                go.wait(10)
                return result

            monkeypatch.setattr(run.services, "submit_message", submit)
            saving = asyncio.create_task(
                run.phone.act(
                    "chats.send",
                    {"text": "Stored first", "expected_revision": 1},
                    params={"conversation_id": str(chat.id)},
                    idempotency_key="stored",
                )
            )
            async with asyncio.timeout(5):
                while not stored.is_set():
                    await asyncio.sleep(0.01)
            try:
                async with asyncio.timeout(3):
                    assert (await run.phone.emergency_stop())[1]["stop_active"] is True
            finally:
                go.set()
            assert (await saving)[0] == 200
            await run.quiet(str(chat.id))
            messages = run.services.conversation("owner", chat.id, 0, 10).messages
            assert not [m for m in messages if m.role == "assistant" and m.provider]


# Emergency Stop while a reply runs, as in Step E and Step G of the phone test.


@asynccontextmanager
async def working(monkeypatch, *, stage=3, fixes=DONE_FIXES, stream=None):
    """The laptop's own page has asked for a mock reply, and the reply is being written."""
    from test_http_chat import NATIVE

    from ai_assistant.llm import adapters

    seen: list[str] = []

    async def endless(messages, info):
        try:
            for number in range(1000):
                yield f"word {number} "
                seen.append("word")
                await asyncio.sleep(0.05)
        finally:
            seen.append("ended")

    monkeypatch.setattr(adapters, "_mock_stream", stream or endless)
    with Database.open() as database:
        async with (
            joined(monkeypatch, database, make_settings(), stage=stage, fixes=fixes) as run,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=run.app, raise_app_exceptions=False),
                base_url="http://127.0.0.1:8000",
                headers=NATIVE,
            ) as laptop,
        ):
            chat = str(run.services.create_chat("owner", "Invented chat").id)

            def write(text: str) -> asyncio.Task[httpx.Response]:
                revision = run.services.conversation("owner", UUID(chat), 0, 1).revision
                return asyncio.create_task(
                    laptop.post(
                        f"/api/v1/conversations/{chat}/messages",
                        headers={"Idempotency-Key": uuid4().hex},
                        json={"text": text, "expected_revision": revision, "mode": "conversation"},
                    )
                )

            yield run, laptop, chat, write, seen


@pytest.mark.parametrize("signed_in", [True, False], ids=["signed-in", "signed-out"])
async def test_real_stop_from_the_phone_ends_running_work(monkeypatch, signed_in: bool) -> None:
    async with working(monkeypatch) as (run, laptop, chat, write, seen):
        phone, where = run.phone, {"conversation_id": chat}
        if not signed_in:
            assert (await phone.act("remote.sign_out", {}))[0] == 200
            assert (await phone.read("chats.read", **where))[0] == 401
        reply = write("Invented long work")
        async with asyncio.timeout(5):
            while seen.count("word") < 3:
                await asyncio.sleep(0.01)
        turn = run.services.conversation("owner", UUID(chat), 0, 1).active_turn
        assert turn is not None and turn.state == "GENERATING" and not reply.done()

        started = time.monotonic()
        status, stop = await phone.emergency_stop()
        assert (status, stop["stop_active"], stop["stop_generation"]) == (200, True, 1)
        assert stop["cancellation_requested_count"] == stop["active_local_executions"] == 1
        answer = await asyncio.wait_for(reply, 3)
        assert time.monotonic() - started < 3  # The limit of the phone test.

        # The work itself has ended, not only its record.
        assert (answer.status_code, answer.json()["state"]) == (202, "INTERRUPTED")
        assert seen[-1] == "ended" and not run.services._turn_tasks
        assert run.services.gate.count() == 0
        written = len(seen)
        await asyncio.sleep(0.2)
        assert len(seen) == written

        # A second press changes nothing, and nothing starts again.
        assert (await phone.emergency_stop())[1]["stop_generation"] == 1
        refused = await write("Again")
        assert (refused.status_code, refused.json()["error"]["code"]) == (503, "STOP_ACTIVE")
        assert len(seen) == written

        # Only the laptop can reset it: neither way from the phone works, signed in or not.
        if not signed_in:
            assert (await phone.act("system.stop", {"action": "reset"}))[0] in (401, 403)
            assert (await phone.sign_in())[0] == 200
        assert code(
            await phone.act("system.stop", {"action": "reset", "expected_generation": 1})
        ) == (403, "LAPTOP_ONLY")
        await phone.emergency_stop({"action": "reset", "expected_generation": 1})
        assert run.services.status().stop_active is True

        # What the phone is told about it.
        _, shown = await phone.read("chats.read", **where)
        assert shown["active_turn"] is None
        assert [m["role"] for m in shown["messages"]] == ["user"]
        assert (await phone.read("system.status"))[1]["stop_active"] is True

        reset = await laptop.post(
            "/api/v1/system/emergency-stop", json={"action": "reset", "expected_generation": 1}
        )
        assert reset.status_code == 200 and reset.json()["stop_active"] is False


async def test_real_a_reply_that_runs_out_of_time_leaves_nothing_to_stop(monkeypatch) -> None:
    """2026-12-28: the owner pressed after 5 seconds. The reply had already ended by its own time
    limit, its turn stayed open, and Emergency Stop could never end it."""
    from ai_assistant.llm import gateway

    assert gateway.OFFLINE_SECONDS == 5
    monkeypatch.setattr(gateway, "OFFLINE_SECONDS", 0.3)
    async with working(monkeypatch) as (run, _, chat, write, seen):
        answer = await asyncio.wait_for(write("Invented long work"), 5)
        assert (answer.status_code, answer.json()["state"]) == (202, "FAILED")
        assert seen[-1] == "ended"
        where = {"conversation_id": chat}
        assert (await run.phone.read("chats.read", **where))[1]["active_turn"] is None
        # The chat is not blocked, and a stop has nothing left to end.
        assert (await asyncio.wait_for(write("Next"), 5)).json()["state"] == "FAILED"
        stop = (await run.phone.emergency_stop())[1]
        assert stop["stop_active"] is True and stop["cancellation_requested_count"] == 0
        assert (await run.phone.read("chats.read", **where))[1]["active_turn"] is None


async def test_real_an_unexpected_error_does_not_leave_a_turn_open(monkeypatch) -> None:
    async def broken(messages, info):
        yield "word "
        raise RuntimeError("Invented defect")

    async with working(monkeypatch, stream=broken) as (run, _, chat, write, _seen):
        answer = await asyncio.wait_for(write("Invented work"), 5)
        assert answer.status_code == 500 and "Invented defect" not in answer.text
        assert run.services.conversation("owner", UUID(chat), 0, 1).active_turn is None
        assert not run.services._turn_tasks
        # It is recorded as an error. Nobody has pressed a stop.
        states = run.services._database.read(
            lambda c: c.execute("SELECT state FROM conversation_turns").fetchall()
        )
        assert [row[0] for row in states] == ["FAILED"]


async def test_real_stop_works_after_the_clock_was_set_back(monkeypatch) -> None:
    """Windows corrects its clock by itself. Then "now" can be before the last change."""
    async with working(monkeypatch) as (run, laptop, chat, write, seen):
        services = run.services
        tick = services.worker.tick

        async def later() -> float:
            return 0.05

        monkeypatch.setattr(services.worker, "tick", later)  # The task still waits at the stop.
        task, _ = services.submit_task("owner", TaskRequest(instruction="Invented"), "t")
        reply = write("Invented long work")
        async with asyncio.timeout(5):
            while seen.count("word") < 3:
                await asyncio.sleep(0.01)
        clock = services._clock
        monkeypatch.setattr(services, "_clock", lambda: clock() - timedelta(minutes=5))
        monkeypatch.setattr(services.execution, "clock", services._clock)
        monkeypatch.setattr(services.worker, "clock", services._clock)
        status, stop = await run.phone.emergency_stop()
        assert (status, stop.get("stop_active")) == (200, True), stop
        answer = await asyncio.wait_for(reply, 3)
        assert answer.json()["state"] == "INTERRUPTED" and seen[-1] == "ended"
        assert services.conversation("owner", UUID(chat), 0, 1).active_turn is None
        # The task is cleaned up too, so the laptop can reset the stop at once.
        assert services.task("owner", task.task_id).status == "CANCEL_REQUESTED"
        monkeypatch.setattr(services.worker, "tick", tick)
        services.gate.wake()
        async with asyncio.timeout(5):
            while services.task("owner", task.task_id).status != "CANCELLED":
                await asyncio.sleep(0.02)
        reset = await laptop.post(
            "/api/v1/system/emergency-stop", json={"action": "reset", "expected_generation": 1}
        )
        assert reset.status_code == 200, reset.text


async def test_real_a_reply_can_end_after_the_clock_was_set_back(monkeypatch) -> None:
    go = asyncio.Event()

    async def short(messages, info):
        yield "word "
        await go.wait()

    async with working(monkeypatch, stream=short) as (run, _, chat, write, _seen):
        services, clock = run.services, run.services._clock
        reply = write("Invented question")
        async with asyncio.timeout(5):
            while (
                turn := services.conversation("owner", UUID(chat), 0, 1).active_turn
            ) is None or (turn.state != "GENERATING"):
                await asyncio.sleep(0.01)
        monkeypatch.setattr(services, "_clock", lambda: clock() - timedelta(minutes=5))
        go.set()
        assert (await asyncio.wait_for(reply, 3)).json()["state"] == "COMPLETED"


async def test_real_stop_ends_a_reply_that_the_phone_started(monkeypatch) -> None:
    """Stage 4: such a reply runs on its own, and the phone follows it as a stream."""
    async with working(monkeypatch, stage=4, fixes=ALL_FIXES) as (run, _, chat, _write, seen):
        where = {"conversation_id": chat}

        async def send(key: str, revision: int):
            return await run.phone.act(
                "chats.send",
                {"text": f"Invented {key}", "expected_revision": revision},
                params=where,
                idempotency_key=key,
            )

        status, turn = await send("first", 1)
        assert status == 200
        async with asyncio.timeout(5):
            while seen.count("word") < 3:
                await asyncio.sleep(0.01)
        reader, writer = await open_phone_stream(
            run.phone, run.item.port, "chats.events", {**where, "turn_id": turn["turn_id"]}
        )
        started = time.monotonic()
        assert (await run.phone.emergency_stop())[1]["stop_active"] is True
        await run.quiet(chat)
        assert time.monotonic() - started < 3 and seen[-1] == "ended"
        state = run.services.turn("owner", UUID(chat), UUID(turn["turn_id"])).state
        assert state == "INTERRUPTED"
        followed = await asyncio.wait_for(reader.read(), 3)  # The stream ends by itself.
        writer.close()
        assert b'"interrupted"' in followed
        # Neither a new message nor the same one again starts anything.
        written = len(seen)
        revision = run.services.conversation("owner", UUID(chat), 0, 1).revision
        assert code(await send("second", revision)) == (503, "STOP_ACTIVE")
        again = (await send("first", 1))[1]
        assert again["turn_id"] == turn["turn_id"] and again["state"] == "INTERRUPTED"
        await asyncio.sleep(0.2)
        assert len(seen) == written


async def test_real_the_same_message_after_a_restart_is_not_sent_again(
    monkeypatch, tmp_path: Path
) -> None:
    from ai_assistant.llm import adapters

    seen: list[int] = []

    async def slow(messages, info):
        for number in range(400):
            yield f"word {number} "
            seen.append(number)
            await asyncio.sleep(0.02)

    monkeypatch.setattr(adapters, "_mock_stream", slow)
    root, path = _prepare_live_root(tmp_path)
    body = {"text": "Invented question", "expected_revision": 1}
    turns, where = [], {}
    for start in range(2):
        with Database.open(path, trusted_root=root) as database:
            async with joined(monkeypatch, database, make_settings()) as run:
                if not start:
                    where = {"conversation_id": str(run.services.create_chat("owner", "One").id)}
                status, turn = await run.phone.act(
                    "chats.send", body, params=where, idempotency_key="same"
                )
                assert status == 200
                turns.append(turn)
                if not start:  # Studio ends while the reply runs.
                    async with asyncio.timeout(5):
                        while len(seen) < 3:
                            await asyncio.sleep(0.01)
                    continue
                written = len(seen)
                await asyncio.sleep(0.2)
                assert len(seen) == written
                other = {**body, "text": "Another text"}
                status, _ = await run.phone.act(
                    "chats.send", other, params=where, idempotency_key="same"
                )
                assert status == 409
                chat = UUID(where["conversation_id"])
                found = run.services.conversation("owner", chat, 0, 10).messages
                assert [message.role for message in found] == ["user"]
    assert turns[0]["turn_id"] == turns[1]["turn_id"] and turns[1]["state"] == "INTERRUPTED"


async def test_real_an_empty_budget_refuses_the_phone_like_the_laptop(
    monkeypatch, tmp_path: Path
) -> None:
    from ai_assistant.api.schemas import ChatReviewRequest
    from ai_assistant.domain.lifecycle import BudgetUnavailable
    from ai_assistant.storage.ledger import LedgerRecords, MonthBalance

    calls: list[httpx.Request] = []

    async def cloud(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True),
            clock=lambda: NOW,
            live_transports={"openai": httpx.MockTransport(cloud)},
        ) as run:
            chat = run.services.create_chat("owner", "Cloud")
            wanted = {
                "profile_key": run.services.live_chat_profiles()[0].profile_key,
                "text": "Invented question",
                "expected_revision": 1,
            }
            where = {"conversation_id": str(chat.id)}
            assert (await run.phone.act("chats.consent_review", wanted, params=where))[0] == 200
            spent = MonthBalance(settled=10**12, held=0)  # More than any monthly limit.
            monkeypatch.setattr(LedgerRecords, "balance", lambda self, month: spent)
            with pytest.raises(BudgetUnavailable):  # Studio answers it with the same code.
                run.services.review_live_consent("owner", chat.id, ChatReviewRequest(**wanted))
            assert code(await run.phone.act("chats.consent_review", wanted, params=where)) == (
                503,
                "BUDGET_EXHAUSTED",
            )
            assert calls == []


# The first cloud message.


FIRST = Path(__file__).with_name("first_cloud_message.py")


@pytest.mark.parametrize("provider", ["openai", "openai_responses", "gemini", "deepseek", "ollama"])
def test_real_first_message_keeps_the_heartbeat(provider: str, tmp_path: Path) -> None:
    """A fresh process, as after a start of Studio. The provider answers from memory."""
    done = subprocess.run(
        [sys.executable, "-I", str(FIRST), str(SRC), provider, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=110,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert done.returncode == 0, done.stderr[-3000:]
    found = json.loads(done.stdout.splitlines()[-1])
    assert found["source"].startswith(str(SRC)) and found["reply"] == "Hello"
    assert found["loaded_before"] is False and found["loaded_after_on"] is True
    assert found["gap"] < 1.0, found
    assert found["late"] == []  # Nothing of the libraries is left for the event loop.


@pytest.mark.parametrize("provider", ["openai", "gemini", "deepseek"])
def test_real_laptop_message_works_while_remote_is_being_turned_on(
    provider: str, tmp_path: Path
) -> None:
    """Both load the same libraries for the first time. Two threads that do it at the same moment
    leave them broken until Studio starts again. Three fresh processes, each at another moment."""
    running = []
    for seconds in ("0", "0.1", "0.2"):
        folder = tmp_path / seconds
        folder.mkdir()
        running.append(
            subprocess.Popen(
                [sys.executable, "-I", str(FIRST), str(SRC), provider, str(folder), seconds],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        )
    try:
        for process in running:
            out, errors = process.communicate(timeout=110)
            assert process.returncode == 0, errors[-3000:]
            assert json.loads(out.splitlines()[-1])["reply"] == "Hello"
    finally:
        for process in running:
            process.kill()
            process.wait()


async def test_real_provider_modules_are_loaded_before_remote_is_on() -> None:
    order: list[str] = []
    thread: list[str] = []
    async with rig(stage=2, phones=True) as item:

        def load() -> None:
            thread.append(threading.current_thread().name)
            order.append(item.controller._state)

        item.controller._load = load
        await item.on()
        assert order == ["starting"] and thread[0].startswith("remote-control")
        assert item.controller._state == "on"
