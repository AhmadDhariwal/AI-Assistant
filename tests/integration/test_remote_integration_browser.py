"""The phone page in real Chrome against the real app: messages that get lost on the way, replies
that are longer than one stream, long chats and an approval that is too old.

REAL here: Chrome, its passkey and storage, create_app, Services, SQLite, the pipe and the gateway
process. SIMULATED here: the phone (Chrome with a virtual fingerprint), Tailscale (a local HTTPS
proxy), the service account and the cloud provider. Never a real-phone result.
"""

import asyncio
import functools
import os
import shutil
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from test_live_browser_chat import (
    _ChunkStream,
    _live_settings,
    _openai_sse_chunks,
    _prepare_live_root,
)
from test_remote_browser import CHROME, PHONE, SIZES, Page, chrome, imitate_serve
from test_remote_integration import joined
from test_remote_stage3_4 import make_settings
from test_remote_stage3_4_browser import _check_layouts, _pair_and_sign_in

from ai_assistant.api.auth import RateWindow
from ai_assistant.api.schemas import ConversationRenameRequest, MessageRequest
from ai_assistant.llm import adapters
from ai_assistant.remote import chatting
from ai_assistant.remote.constants import PHONE_HOST
from ai_assistant.storage.database import Database

pytestmark = pytest.mark.skipif(
    os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file(),
    reason="Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.",
)


@asynccontextmanager
async def page_on(folder: Path, item):
    wires: set[asyncio.StreamWriter] = set()
    tunnel, port, pin = await imitate_serve(folder, item.port, wires)
    rules = f"MAP {PHONE_HOST}:443 127.0.0.1:{port}, MAP * ~NOTFOUND"
    try:
        async with chrome(folder, rules, pin) as tab:
            phone = await tab()
            await _pair_and_sign_in(item, phone)
            yield phone, wires
    finally:
        tunnel.close()


def web(folder: Path) -> Path:
    assert PHONE.is_dir(), "Run npm run build first."
    shutil.copytree(PHONE, folder / "web")
    return folder / "web"


async def network(phone: Page, wires: set[asyncio.StreamWriter], *, on: bool) -> None:
    """Flight mode. Chrome alone would still finish the requests that are on their way."""
    await phone.command(
        "Network.emulateNetworkConditions",
        offline=not on,
        latency=0,
        downloadThroughput=-1,
        uploadThroughput=-1,
    )
    for wire in wires if not on else ():
        wire.transport.abort()
    wires.clear()


def users(services, chat) -> list[str]:
    detail = services.conversation("owner", chat.id, None, 100)
    return [item.content for item in detail.messages if item.role == "user"]


async def test_real_chrome_lost_messages_long_replies_and_long_chats(
    monkeypatch, tmp_path: Path
) -> None:
    async def slow(messages, info):
        for number in range(40):
            yield f"word{number} "
            await asyncio.sleep(0.1)

    monkeypatch.setattr(chatting, "_STREAM_DEADLINE_SECONDS", 1.0)
    with Database.open() as database:
        async with joined(
            monkeypatch, database, make_settings(), sign_in=False, web=web(tmp_path)
        ) as run:
            services = run.services
            services._intakes = RateWindow(1000)
            chat = services.create_chat("owner", "Long one")

            async def laptop(text: str) -> None:
                """A message from Studio on the laptop."""
                revision = services.conversation("owner", chat.id, 0, 1).revision
                body = MessageRequest(text=text, expected_revision=revision, mode="conversation")
                turn, _ = services.submit_message(
                    "owner", chat.id, f"laptop-{revision}", body, session="laptop:1"
                )

                async def delta(fragment: str) -> None:
                    pass

                await services.schedule_turn("owner", chat.id, turn, body, delta)

            for number in range(40):
                await laptop(f"Laptop message {number}.")

            async with page_on(tmp_path, run.item) as (phone, wires):
                # The newest messages, and older ones on demand.
                await phone.click("Long one")
                await phone.text("Laptop message 39.")
                body = "document.body.innerText"
                assert await phone.evaluate(f"{body}.includes('Laptop message 0.')") is False
                await phone.click("Load older messages")
                await phone.text("Laptop message 0.")
                assert await phone.evaluate(f"{body}.includes('Load older messages')") is False
                await phone.size(*SIZES[1])

                # A reply that is longer than one stream (here: one second).
                monkeypatch.setattr(adapters, "_mock_stream", slow)
                run.fresh_minute()
                await phone.fill("#ph-draft", "A long answer, please")
                started = time.monotonic()
                await phone.click("Send")
                await phone.text("A long answer, please")
                await phone.text("word5")
                assert time.monotonic() - started < 4
                await phone.text("ASSISTANT (LIVE)")
                await phone.text("word25", 10)
                # Nothing was lost between two streams.
                text = await phone.evaluate(body)
                live = text[text.index("ASSISTANT (LIVE)") :]
                assert all(f"word{number} " in live for number in range(25)), live
                await phone.until(f"!{body}.includes('(LIVE)')", 15)
                await phone.text("word39")
                assert users(services, chat).count("A long answer, please") == 1

                # Stop during a live reply.
                run.fresh_minute()
                await phone.fill("#ph-draft", "Another long answer")
                await phone.click("Send")
                await phone.text("word3")
                await phone.click("Stop reply")
                await run.quiet(str(chat.id))
                await phone.until("!document.body.innerText.includes('Stop reply')")

                # Flight mode while the message is on its way. The laptop has stored it.
                run.fresh_minute()
                real, arrived = services.submit_message, asyncio.Event()
                loop = asyncio.get_running_loop()

                @functools.wraps(real)
                def late(*args, **kwargs):
                    result = real(*args, **kwargs)
                    loop.call_soon_threadsafe(arrived.set)
                    time.sleep(1)
                    return result

                monkeypatch.setattr(services, "submit_message", late)
                await phone.fill("#ph-draft", "Sent in a tunnel")
                await phone.click("Send")
                async with asyncio.timeout(10):
                    await arrived.wait()
                await network(phone, wires, on=False)
                await phone.text("Laptop offline", 10)
                await network(phone, wires, on=True)
                await phone.click("Try again")
                # It is found by itself, and nothing asks to send it again.
                await phone.text("Sent in a tunnel")
                await phone.until("document.querySelector('#ph-draft')?.value === ''")
                assert await phone.evaluate(f"{body}.includes('Check status')") is False
                await run.quiet(str(chat.id))
                await phone.until(f"!{body}.includes('Stop reply')")
                assert users(services, chat).count("Sent in a tunnel") == 1

                # The laptop never got this one, but the chat was renamed there.
                run.fresh_minute()
                monkeypatch.setattr(services, "submit_message", real)
                await network(phone, wires, on=False)
                await phone.fill("#ph-draft", "Never arrived")
                await phone.click("Send")
                await phone.text("Laptop offline")
                revision = services.conversation("owner", chat.id, 0, 1).revision
                services.rename_chat(
                    "owner",
                    chat.id,
                    ConversationRenameRequest(title="New name", expected_revision=revision),
                )
                await network(phone, wires, on=True)
                await phone.click("Try again")
                await phone.click("Check status")
                await phone.text("The message was not sent.")
                draft = await phone.evaluate("document.querySelector('#ph-draft').value")
                assert draft == "Never arrived"
                await phone.click("Send")
                await run.quiet(str(chat.id))
                await phone.until("document.querySelector('#ph-draft')?.value === ''")
                assert users(services, chat).count("Never arrived") == 1
                await _check_layouts(phone, "long-chat")


async def test_real_chrome_old_approval_shows_the_review_and_asks_again(
    monkeypatch, tmp_path: Path
) -> None:
    clock = [datetime(2026, 12, 12, 12, 0, tzinfo=UTC)]
    sent: list[bytes] = []

    async def cloud(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_ChunkStream(_openai_sse_chunks(["Cloud reply OK"])),
        )

    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root) as database:
        async with joined(
            monkeypatch,
            database,
            _live_settings(enable_live_chat=True, gemini_key=None),
            sign_in=False,
            web=web(tmp_path),
            clock=lambda: clock[0],
            live_transports={"openai": httpx.MockTransport(cloud)},
        ) as run:
            services = run.services
            chat = services.create_chat("owner", "Cloud chat")
            real = services.submit_message

            @functools.wraps(real)
            def too_late(*args, **kwargs):
                clock[0] += timedelta(minutes=10)
                monkeypatch.setattr(services, "submit_message", real)
                return real(*args, **kwargs)

            monkeypatch.setattr(services, "submit_message", too_late)
            async with page_on(tmp_path, run.item) as (phone, wires):
                await phone.click("Cloud chat")
                await phone.fill("#ph-draft", "Hello cloud")
                await phone.click("Review & send")
                await phone.text("Review cloud message")
                await phone.command("Page.bringToFront")
                await phone.click("Confirm with fingerprint")
                await phone.text("The approval expired.")
                await phone.text("Review cloud message")
                assert sent == [] and users(services, chat) == []
                await phone.click("Confirm with fingerprint")
                await phone.text("Cloud reply OK")
                assert len(sent) == 1 and users(services, chat) == ["Hello cloud"]
