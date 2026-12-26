"""Offline mocked-transport acceptance tests for P1-08.3 live browser chat."""

from __future__ import annotations

import asyncio
import csv
import json
import os
import re
import selectors
import shutil
import socket
import subprocess
import sys
import time
from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Thread
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fixture_process import FixtureProcess, run_fixture
from pydantic import SecretStr
from websockets.sync.client import ClientConnection, connect

from ai_assistant.api.app import create_app
from ai_assistant.api.events import EventHub
from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_live_chat_settings,
    load_settings,
)
from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Destination,
    GatewayError,
    Grant,
    ModelRequest,
)
from ai_assistant.llm.contracts import Message as ModelMessage
from ai_assistant.llm.gateway import ChatAuthorization, ModelGateway
from ai_assistant.llm.privacy import content_digest
from ai_assistant.llm.profiles import (
    LIVE_CHAT_MAX_INPUT_TOKENS,
    LIVE_CHAT_MAX_OUTPUT_TOKENS,
    LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
    get_live_chat_profile,
)
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    OPERATIONAL_CEILING,
    Ledger,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.records import Conversation, Message, Turn

BASE = "http://127.0.0.1:8000"
TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
OPENAI_KEY = "sk-synthetic-live-chat-openai-0123456789abcdef"
GEMINI_KEY = "AIzaSyntheticLiveChatGeminiKey0123456789abcd"
OPENAI_PROFILE = "openai-gpt-6-luna-standard-2026-12"
GEMINI_PROFILE = "gemini-3.5-flash-lite-standard-2026-12"
NATIVE = {"Authorization": "Bearer " + TOKEN}
BROWSER = {
    "Origin": BASE,
    "X-Assistant-Client": "local-chat",
    "Sec-Fetch-Site": "same-origin",
}
_ROOT = Path(__file__).resolve().parents[2]
_LIVE_LAUNCHER = _ROOT / "scripts" / "Start-LiveAssistant.ps1"


class _PollingSelector(selectors.SelectSelector):
    def select(self, timeout: float | None = None):  # type: ignore[override]
        if not self.get_map():
            sleep(0.005 if timeout is None else min(0.005, timeout))
            return []
        return super().select(timeout)


def _loop() -> asyncio.AbstractEventLoop:
    if os.name == "nt":
        return asyncio.SelectorEventLoop(_PollingSelector())
    return asyncio.new_event_loop()


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("Unexpected real network call in offline P1-08.3 test."),
    )


_CURRENT_USER_SID: str | None = None


def _current_user_sid() -> str:
    global _CURRENT_USER_SID
    if _CURRENT_USER_SID is None:
        system = Path(os.environ["SystemRoot"]) / "System32"
        owner = subprocess.run(
            [str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        _CURRENT_USER_SID = next(
            csv.reader(line for line in owner.stdout.splitlines() if line.strip())
        )[1]
    return _CURRENT_USER_SID


def _protect_windows_path(path: Path) -> None:
    if os.name != "nt":
        return
    system = Path(os.environ["SystemRoot"]) / "System32"
    sid = _current_user_sid()
    grant = f"*{sid}:(OI)(CI)F" if path.is_dir() else f"*{sid}:F"
    result = subprocess.run(
        [str(system / "icacls.exe"), str(path), "/inheritance:r", "/grant:r", grant],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0, result.stderr


def _prepare_live_root(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "live-root"
    root.mkdir()
    _protect_windows_path(root)
    data_dir = root / "data"
    data_dir.mkdir()
    _protect_windows_path(data_dir)
    return root, data_dir / "assistant.db"


def _live_settings(
    *,
    openai_key: str | None = OPENAI_KEY,
    gemini_key: str | None = GEMINI_KEY,
    database_url: str = "sqlite:///./data/assistant.db",
    enable_live_chat: bool = True,
    unified_chat: bool = False,
) -> Settings:
    return Settings(
        app_env="test",
        local_api_token=SecretStr(TOKEN),
        openai_api_key=SecretStr(openai_key) if openai_key is not None else None,
        gemini_api_key=SecretStr(gemini_key) if gemini_key is not None else None,
        database_url=database_url,
        enable_live_chat=enable_live_chat,
        enable_unified_chat=unified_chat,
    )


class _Clock:
    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> None:
        self.current += timedelta(seconds=seconds)


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(
        self,
        chunks: list[bytes],
        *,
        gate_after_first: asyncio.Event | None = None,
        on_first_chunk: asyncio.Event | None = None,
        fail_after_first: Exception | None = None,
    ) -> None:
        self._chunks = chunks
        self._gate = gate_after_first
        self._on_first = on_first_chunk
        self._fail = fail_after_first
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self._chunks):
            yield chunk
            if index == 0:
                if self._on_first is not None:
                    self._on_first.set()
                if self._gate is not None:
                    await self._gate.wait()
                if self._fail is not None:
                    raise self._fail

    async def aclose(self) -> None:
        self.closed = True


def _openai_sse_chunks(
    pieces: list[str],
    *,
    model: str = "gpt-6-luna",
    prompt_tokens: int = 18,
    completion_tokens: int = 9,
    include_usage: bool = True,
    finish_reason: str = "stop",
    tool_call: tuple[str, dict[str, Any]] | None = None,
) -> list[bytes]:
    frames: list[dict[str, Any]] = []
    if tool_call is not None:
        name, args = tool_call
        frames.append(
            {
                "id": "chatcmpl-live-test",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": name, "arguments": json.dumps(args)},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            }
        )
    else:
        for index, piece in enumerate(pieces):
            delta: dict[str, Any] = {"content": piece}
            if index == 0:
                delta["role"] = "assistant"
            frames.append(
                {
                    "id": "chatcmpl-live-test",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": delta,
                            "finish_reason": finish_reason if index == len(pieces) - 1 else None,
                        }
                    ],
                }
            )
    if include_usage:
        frames.append(
            {
                "id": "chatcmpl-live-test",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": model,
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            }
        )
    chunks = [f"data: {json.dumps(frame)}\n\n".encode() for frame in frames]
    chunks.append(b"data: [DONE]\n\n")
    return chunks


def _gemini_sse_chunks(
    pieces: list[str],
    *,
    prompt_tokens: int = 16,
    candidates_tokens: int = 8,
    thoughts_tokens: int = 1,
    include_usage: bool = True,
    finish_reason: str = "STOP",
    tool_call: tuple[str, dict[str, Any]] | None = None,
) -> list[bytes]:
    frames: list[dict[str, Any]] = []
    if tool_call is not None:
        name, args = tool_call
        frame: dict[str, Any] = {
            "responseId": "gem-resp-live-test",
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [{"functionCall": {"name": name, "args": args}}],
                    },
                    "finishReason": "STOP",
                }
            ],
        }
        if include_usage:
            frame["usageMetadata"] = {
                "promptTokenCount": prompt_tokens,
                "candidatesTokenCount": candidates_tokens,
                "thoughtsTokenCount": thoughts_tokens,
                "totalTokenCount": prompt_tokens + candidates_tokens + thoughts_tokens,
            }
        frames.append(frame)
    else:
        for index, piece in enumerate(pieces):
            last = index == len(pieces) - 1
            frame = {
                "responseId": "gem-resp-live-test",
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": piece}]},
                        **({"finishReason": finish_reason} if last else {}),
                    }
                ],
            }
            if last and include_usage:
                frame["usageMetadata"] = {
                    "promptTokenCount": prompt_tokens,
                    "candidatesTokenCount": candidates_tokens,
                    "thoughtsTokenCount": thoughts_tokens,
                    "totalTokenCount": prompt_tokens + candidates_tokens + thoughts_tokens,
                }
            frames.append(frame)
    return [f"data: {json.dumps(frame)}\n\n".encode() for frame in frames]


class _RecorderTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        responder: Callable[[httpx.Request, dict[str, Any], int], httpx.Response],
    ) -> None:
        self._responder = responder
        self.requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raw = await request.aread()
        body = json.loads(raw.decode("utf-8"))
        self.requests.append((str(request.url), dict(request.headers), body))
        return self._responder(request, body, len(self.requests))


def _browser_session(http: httpx.Client) -> dict[str, str]:
    pair = http.post("/api/v1/auth/pairings", headers=NATIVE, json={})
    assert pair.status_code == 201
    exchanged = http.post(
        "/api/v1/auth/session", headers=BROWSER, json={"code": pair.json()["code"]}
    )
    assert exchanged.status_code == 200
    return {**BROWSER, "Authorization": "Bearer " + exchanged.json()["token"]}


async def _browser_session_async(http: httpx.AsyncClient) -> dict[str, str]:
    pair = await http.post("/api/v1/auth/pairings", headers=NATIVE, json={})
    assert pair.status_code == 201
    exchanged = await http.post(
        "/api/v1/auth/session", headers=BROWSER, json={"code": pair.json()["code"]}
    )
    assert exchanged.status_code == 200
    return {**BROWSER, "Authorization": "Bearer " + exchanged.json()["token"]}


async def _send_consented(
    http: httpx.AsyncClient,
    headers: dict[str, str],
    chat_id: str,
    *,
    profile_key: str,
    text: str,
    expected_revision: int,
    idem_key: str,
) -> tuple[httpx.Response, dict[str, Any]]:
    consent = await http.post(
        f"/api/v1/conversations/{chat_id}/consent",
        headers=headers,
        json={
            "profile_key": profile_key,
            "text": text,
            "expected_revision": expected_revision,
            "confirmed": True,
        },
    )
    assert consent.status_code == 201, consent.text
    grant = consent.json()
    posted = await http.post(
        f"/api/v1/conversations/{chat_id}/messages",
        headers={**headers, "Idempotency-Key": idem_key},
        json={
            "text": text,
            "expected_revision": expected_revision,
            "mode": "auto",
            "provider_profile": profile_key,
            "consent_id": grant["consent_id"],
            "consent_digest": grant["context_digest"],
        },
    )
    return posted, grant


async def _wait_sse_done(http: httpx.AsyncClient, headers: dict[str, str], events_path: str) -> str:
    response = await http.get(events_path, headers=headers)
    assert response.status_code == 200
    return response.text


def _sse_text(raw: str) -> str:
    pieces: list[str] = []
    for frame in raw.split("\n\n"):
        event = ""
        data = ""
        for line in frame.splitlines():
            if line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = line.removeprefix("data: ")
        if event == "text_delta" and data:
            parsed = json.loads(data)
            if isinstance(parsed.get("text"), str):
                pieces.append(parsed["text"])
    return "".join(pieces)


# ---------------------------------------------------------------------------
# 1. Configuration, disabled flag, CI lockout, and credential loading
# ---------------------------------------------------------------------------


def test_live_chat_config_fails_closed_by_default_in_ci_and_in_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("LOCAL_API_TOKEN", TOKEN)
    default_settings = load_settings()
    assert not default_settings.enable_live_chat
    assert not default_settings.enable_live_providers

    # Enabling live chat without API keys fails closed.
    with pytest.raises(ConfigurationError):
        _live_settings(openai_key=None, gemini_key=None)
    # Enabling live chat with placeholder API key fails closed.
    with pytest.raises(ConfigurationError):
        _live_settings(openai_key="fixture-only", gemini_key=None)
    # Enabling live chat with :memory: fails closed.
    with pytest.raises(ConfigurationError):
        _live_settings(database_url=":memory:")
    # Combining enable_live_chat and enable_live_providers fails closed.
    with pytest.raises(ConfigurationError):
        Settings(
            app_env="test",
            local_api_token=SecretStr(TOKEN),
            openai_api_key=SecretStr(OPENAI_KEY),
            database_url="sqlite:///./data/assistant.db",
            enable_live_chat=True,
            enable_live_providers=True,
        )
    # CI blocks live chat configuration and dotenv loading.
    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    env_file.write_text(
        f"ENABLE_LIVE_CHAT=true\nOPENAI_API_KEY={OPENAI_KEY}\nGEMINI_API_KEY={GEMINI_KEY}\n",
        encoding="utf-8",
    )
    _protect_windows_path(env_file)
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ConfigurationError):
        load_live_chat_settings(env_file, local_api_token=TOKEN)
    monkeypatch.delenv("CI")

    loaded = load_live_chat_settings(env_file, local_api_token=TOKEN)
    assert loaded.enable_live_chat is True
    # Unified selection preserves explicit authorization, never grants it.
    unified = load_live_chat_settings(env_file, local_api_token=TOKEN, unified_chat=True)
    assert unified.enable_live_chat and unified.enable_unified_chat
    assert loaded.enable_live_providers is False
    assert loaded.default_model_provider == ""
    assert loaded.live_chat_credential("openai").get_secret_value() == OPENAI_KEY
    assert loaded.live_chat_credential("gemini").get_secret_value() == GEMINI_KEY
    assert OPENAI_KEY not in os.environ.values()
    assert GEMINI_KEY not in os.environ.values()
    for text in (repr(loaded), loaded.model_dump_json()):
        assert OPENAI_KEY not in text and GEMINI_KEY not in text and TOKEN not in text

    # create_app rejects :memory: Database when enable_live_chat=True.
    with Database.open() as mem_db:
        with pytest.raises(ConfigurationError):
            create_app(loaded, mem_db)


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize("live", [None, False, True])
def test_launcher_master_gate_controls_cloud_authorization(
    tmp_path: Path, unified: bool, live: bool | None
) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    flag = "" if live is None else f"ENABLE_LIVE_CHAT={str(live).lower()}\n"
    env_file.write_text(flag + f"OPENAI_API_KEY={OPENAI_KEY}\n", encoding="utf-8")
    _protect_windows_path(env_file)
    settings = load_live_chat_settings(
        env_file, local_api_token=TOKEN, app_env="test", unified_chat=unified
    )
    transport = _RecorderTransport(
        lambda req, body, n: httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": f"override-{n}"},
            stream=_ChunkStream(_openai_sse_chunks(["Approved fake reply."])),
        )
    )

    async def run() -> None:
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(settings, db, live_transports={"openai": transport})
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    chat = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()
                    assert transport.requests == []
                    status = (await http.get("/api/v1/system/status", headers=headers)).json()
                    assert status["live_chat_enabled"] is bool(live)
                    assert bool(status["live_chat_profiles"]) is bool(live)
                    assert status["explicit_model_selection"] is unified
                    if not live:
                        consent = await http.post(
                            f"/api/v1/conversations/{chat['id']}/consent",
                            headers=headers,
                            json={
                                "profile_key": OPENAI_PROFILE,
                                "text": "test",
                                "expected_revision": 1,
                                "confirmed": True,
                            },
                        )
                        assert consent.status_code == 403
                        assert consent.json()["error"]["code"] == "LIVE_CHAT_DISABLED"
                        sent = await http.post(
                            f"/api/v1/conversations/{chat['id']}/messages",
                            headers={**headers, "Idempotency-Key": "disabled"},
                            json={
                                "provider_profile": OPENAI_PROFILE,
                                "text": "test",
                                "expected_revision": 1,
                            },
                        )
                        assert sent.status_code == 403
                        assert not transport.requests
                        assert (
                            db.read(
                                lambda c: c.execute(
                                    "SELECT count(*) FROM budget_reservations"
                                ).fetchone()[0]
                            )
                            == 0
                        )
                        return
                    sent, _ = await _send_consented(
                        http,
                        headers,
                        chat["id"],
                        profile_key=OPENAI_PROFILE,
                        text="Approved synthetic input",
                        expected_revision=1,
                        idem_key="false-dotenv-explicit-launch",
                    )
                    assert sent.status_code == 202
                    await _wait_sse_done(http, headers, sent.json()["events_path"])
                    assert len(transport.requests) == 1
                    assert (
                        db.read(
                            lambda connection: connection.execute(
                                "SELECT count(*) FROM budget_reservations WHERE status='SETTLED'"
                            ).fetchone()[0]
                        )
                        == 1
                    )

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_cloud_authorization_source_conflicts_fail_closed(tmp_path, monkeypatch):
    from ai_assistant.config import load_dotenv_settings

    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    env_file.write_text("ENABLE_LIVE_CHAT=false\n", encoding="utf-8")
    _protect_windows_path(env_file)
    with pytest.raises(ConfigurationError, match="Conflicting cloud"):
        load_dotenv_settings(env_file, overrides={"enable_live_chat": True})
    monkeypatch.setenv("ENABLE_LIVE_CHAT", "true")
    with pytest.raises(ConfigurationError, match="Conflicting cloud"):
        load_live_chat_settings(env_file, local_api_token=TOKEN, unified_chat=True)
    monkeypatch.setenv("ENABLE_LIVE_CHAT", "false")
    with pytest.raises(ConfigurationError, match="Conflicting cloud"):
        _live_settings()


def test_disabled_live_chat_rejects_consent_and_live_provider_messages(tmp_path: Path) -> None:
    async def run() -> None:
        with Database.open() as db:
            app = create_app(
                Settings(
                    app_env="test",
                    local_api_token=SecretStr(TOKEN),
                    default_model_provider="mock",
                ),
                db,
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    status = (await http.get("/api/v1/system/status", headers=headers)).json()
                    assert status["live_chat_enabled"] is False
                    assert status["live_chat_profiles"] == []
                    assert status["budget_status"] == "disabled"

                    chat_id = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]
                    denied_consent = await http.post(
                        f"/api/v1/conversations/{chat_id}/consent",
                        headers=headers,
                        json={
                            "profile_key": OPENAI_PROFILE,
                            "text": "hello",
                            "expected_revision": 1,
                            "confirmed": True,
                        },
                    )
                    assert denied_consent.status_code == 403
                    assert denied_consent.json()["error"]["code"] == "LIVE_CHAT_DISABLED"

                    denied_msg = await http.post(
                        f"/api/v1/conversations/{chat_id}/messages",
                        headers={**headers, "Idempotency-Key": "disabled-1"},
                        json={
                            "text": "hello",
                            "expected_revision": 1,
                            "provider_profile": OPENAI_PROFILE,
                        },
                    )
                    assert denied_msg.status_code == 403
                    assert denied_msg.json()["error"]["code"] == "LIVE_CHAT_DISABLED"

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 2. Independent OpenAI & Gemini streaming, switching, attribution & persistence
# ---------------------------------------------------------------------------


def test_openai_and_gemini_streaming_switching_attribution_and_persistence(
    tmp_path: Path,
) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()
    openai_transport = _RecorderTransport(
        lambda req, body, n: httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
                "x-request-id": f"req-openai-{n}",
            },
            stream=_ChunkStream(_openai_sse_chunks(["Hello ", f"from OpenAI #{n}."])),
        )
    )
    gemini_transport = _RecorderTransport(
        lambda req, body, n: httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
                "x-goog-request-id": f"req-gemini-{n}",
            },
            stream=_ChunkStream(_gemini_sse_chunks(["Greetings ", f"from Gemini #{n}."])),
        )
    )

    async def run() -> str:
        settings = _live_settings()
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                settings,
                db,
                clock=clock.now,
                live_transports={"openai": openai_transport, "gemini": gemini_transport},
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    status = (await http.get("/api/v1/system/status", headers=headers)).json()
                    assert status["live_chat_enabled"] is True
                    assert status["budget_status"] == "ok"
                    assert [p["profile_key"] for p in status["live_chat_profiles"]] == [
                        OPENAI_PROFILE,
                        GEMINI_PROFILE,
                    ]
                    assert OPENAI_KEY not in json.dumps(status)
                    assert GEMINI_KEY not in json.dumps(status)

                    chat = (
                        await http.post(
                            "/api/v1/conversations",
                            headers=headers,
                            json={"title": "Multi-provider"},
                        )
                    ).json()
                    chat_id = chat["id"]

                    # Turn 1: OpenAI
                    r1, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Explain SQLite WAL briefly.",
                        expected_revision=1,
                        idem_key="turn-1",
                    )
                    assert r1.status_code == 202, r1.text
                    sse1 = await _wait_sse_done(http, headers, r1.json()["events_path"])
                    assert "event: text_delta" in sse1
                    assert _sse_text(sse1) == "Hello from OpenAI #1."
                    assert "event: done" in sse1

                    # Exact Idempotency-Key replay returns 200 without re-dispatching.
                    replay = await http.post(
                        f"/api/v1/conversations/{chat_id}/messages",
                        headers={**headers, "Idempotency-Key": "turn-1"},
                        json={
                            "text": "Explain SQLite WAL briefly.",
                            "expected_revision": 1,
                            "mode": "auto",
                            "provider_profile": OPENAI_PROFILE,
                        },
                    )
                    assert replay.status_code == 200
                    assert replay.json()["turn_id"] == r1.json()["turn_id"]
                    assert len(openai_transport.requests) == 1

                    # Reusing Idempotency-Key with different provider returns 409 conflict.
                    conflict = await http.post(
                        f"/api/v1/conversations/{chat_id}/messages",
                        headers={**headers, "Idempotency-Key": "turn-1"},
                        json={
                            "text": "Explain SQLite WAL briefly.",
                            "expected_revision": 1,
                            "mode": "auto",
                            "provider_profile": GEMINI_PROFILE,
                        },
                    )
                    assert conflict.status_code == 409
                    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
                    assert len(gemini_transport.requests) == 0

                    detail1 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    assert detail1["active_turn"] is None
                    assert len(detail1["messages"]) == 2
                    assert detail1["messages"][1]["content"] == "Hello from OpenAI #1."
                    assert detail1["messages"][1]["provider"] == "openai"
                    assert detail1["messages"][1]["model"] == "gpt-6-luna"

                    # Turn 2: Switch to Gemini in the SAME conversation!
                    r2, grant2 = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=GEMINI_PROFILE,
                        text="Now summarize that in one sentence.",
                        expected_revision=detail1["revision"],
                        idem_key="turn-2",
                    )
                    assert grant2["included_message_count"] == 2
                    assert r2.status_code == 202, r2.text
                    sse2 = await _wait_sse_done(http, headers, r2.json()["events_path"])
                    assert _sse_text(sse2) == "Greetings from Gemini #1."
                    assert "event: done" in sse2

                    # Verify wire requests & security headers
                    assert len(openai_transport.requests) == 1
                    oa_url, oa_headers, oa_body = openai_transport.requests[0]
                    assert oa_url == "https://api.openai.com/v1/chat/completions"
                    assert oa_body["model"] == "gpt-6-luna"
                    assert oa_body["service_tier"] == "default"
                    assert oa_body["store"] is False
                    assert oa_body["reasoning_effort"] == "none"
                    assert oa_body["max_completion_tokens"] == 512
                    assert oa_body["stream"] is True
                    assert oa_body["stream_options"] == {"include_usage": True}
                    assert "tools" not in oa_body
                    assert oa_headers.get("authorization") == f"Bearer {OPENAI_KEY}"

                    assert len(gemini_transport.requests) == 1
                    gem_url, gem_headers, gem_body = gemini_transport.requests[0]
                    assert (
                        gem_url == "https://generativelanguage.googleapis.com/v1beta/models/"
                        "gemini-3.5-flash-lite:streamGenerateContent?alt=sse"
                    )
                    assert gem_body["generationConfig"]["maxOutputTokens"] == 512
                    assert GEMINI_KEY not in gem_url
                    assert gem_headers.get("x-goog-api-key") == GEMINI_KEY
                    # Gemini received Turn 1 user + OpenAI assistant history!
                    gem_serialized = json.dumps(gem_body)
                    assert "Explain SQLite WAL briefly." in gem_serialized
                    assert "Hello from OpenAI #1." in gem_serialized
                    assert "Now summarize that in one sentence." in gem_serialized

                    # Check durable ledger settlement
                    balance = Ledger(db).read(lambda s: s.balance("2026-12"))
                    assert balance.settled > 0
                    assert balance.held == 0
                    rows = db.read(
                        lambda c: [
                            dict(r)
                            for r in c.execute(
                                "SELECT r.status, r.run_id, r.turn_id, r.provider_request_id, "
                                "u.provenance_ref, u.charge "
                                "FROM budget_reservations r "
                                "JOIN model_usage u ON u.reservation_id = r.id "
                                "ORDER BY r.created_at"
                            )
                        ]
                    )
                    assert len(rows) == 2
                    assert all(r["status"] == "SETTLED" for r in rows)
                    assert all(r["run_id"] is None and r["turn_id"] is not None for r in rows)
                    assert all(r["provenance_ref"] == "live-browser-chat" for r in rows)
                    assert {r["provider_request_id"] for r in rows} == {
                        "req-openai-1",
                        "req-gemini-1",
                    }
                    return str(chat_id)

    async def continue_after_restart(chat_id: str) -> None:
        settings = _live_settings()
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                settings,
                db,
                clock=clock.now,
                live_transports={"openai": openai_transport, "gemini": gemini_transport},
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    reloaded = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    assert len(reloaded["messages"]) == 4
                    assert reloaded["messages"][1]["provider"] == "openai"
                    assert reloaded["messages"][3]["provider"] == "gemini"

                    # Turn 3: Switch back to OpenAI after restart!
                    r3, grant3 = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Give one takeaway.",
                        expected_revision=reloaded["revision"],
                        idem_key="turn-3",
                    )
                    assert grant3["included_message_count"] == 4
                    assert r3.status_code == 202
                    sse3 = await _wait_sse_done(http, headers, r3.json()["events_path"])
                    assert _sse_text(sse3) == "Hello from OpenAI #2."
                    assert len(openai_transport.requests) == 2
                    oa2 = json.dumps(openai_transport.requests[1][2])
                    assert "Greetings from Gemini #1." in oa2
                    assert "Hello from OpenAI #1." in oa2

    with asyncio.Runner(loop_factory=_loop) as runner:
        chat_id = runner.run(run())
        runner.run(continue_after_restart(chat_id))


# ---------------------------------------------------------------------------
# 3. Consent enforcement, binding, expiry, single-use & no silent fallback
# ---------------------------------------------------------------------------


def test_consent_binding_expiry_single_use_and_no_provider_fallback(tmp_path: Path) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()
    openai_transport = _RecorderTransport(
        lambda req, body, n: httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": f"oa-{n}"},
            stream=_ChunkStream(_openai_sse_chunks(["Consented reply."])),
        )
    )

    async def run() -> None:
        # Configure ONLY OpenAI (no Gemini key!) to verify zero silent fallback.
        settings = _live_settings(openai_key=OPENAI_KEY, gemini_key=None)
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                settings,
                db,
                clock=clock.now,
                live_transports={"openai": openai_transport},
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    status = (await http.get("/api/v1/system/status", headers=headers)).json()
                    assert [p["profile_key"] for p in status["live_chat_profiles"]] == [
                        OPENAI_PROFILE
                    ]

                    chat1 = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]
                    chat2 = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]

                    # Missing consent rejected.
                    missing = await http.post(
                        f"/api/v1/conversations/{chat1}/messages",
                        headers={**headers, "Idempotency-Key": "no-consent"},
                        json={"text": "Hello", "expected_revision": 1},
                    )
                    assert missing.status_code == 403
                    assert missing.json()["error"]["code"] == "CONSENT_REQUIRED"

                    # confirmed: false rejected.
                    unconfirmed = await http.post(
                        f"/api/v1/conversations/{chat1}/consent",
                        headers=headers,
                        json={
                            "profile_key": OPENAI_PROFILE,
                            "text": "Hello",
                            "expected_revision": 1,
                            "confirmed": False,
                        },
                    )
                    assert unconfirmed.status_code == 422

                    # Unapproved profile rejected.
                    unapproved = await http.post(
                        f"/api/v1/conversations/{chat1}/consent",
                        headers=headers,
                        json={
                            "profile_key": "openai-gpt-6.1-terra-standard-2026-12",
                            "text": "Hello",
                            "expected_revision": 1,
                            "confirmed": True,
                        },
                    )
                    assert unapproved.status_code == 422

                    # Unconfigured Gemini fails closed (no fallback to OpenAI!).
                    no_gem = await http.post(
                        f"/api/v1/conversations/{chat1}/consent",
                        headers=headers,
                        json={
                            "profile_key": GEMINI_PROFILE,
                            "text": "Hello",
                            "expected_revision": 1,
                            "confirmed": True,
                        },
                    )
                    assert no_gem.status_code == 503
                    assert no_gem.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"

                    # Obtain valid consent for chat1, then try tampering with text/digest/chat.
                    consent = (
                        await http.post(
                            f"/api/v1/conversations/{chat1}/consent",
                            headers=headers,
                            json={
                                "profile_key": OPENAI_PROFILE,
                                "text": "Approved prompt",
                                "expected_revision": 1,
                                "confirmed": True,
                            },
                        )
                    ).json()

                    # Wrong text
                    bad_text = await http.post(
                        f"/api/v1/conversations/{chat1}/messages",
                        headers={**headers, "Idempotency-Key": "bad-text"},
                        json={
                            "text": "Tampered prompt",
                            "expected_revision": 1,
                            "provider_profile": OPENAI_PROFILE,
                            "consent_id": consent["consent_id"],
                            "consent_digest": consent["context_digest"],
                        },
                    )
                    assert bad_text.status_code == 409
                    assert bad_text.json()["error"]["code"] == "CONSENT_MISMATCH"

                    # Wrong conversation
                    bad_chat = await http.post(
                        f"/api/v1/conversations/{chat2}/messages",
                        headers={**headers, "Idempotency-Key": "bad-chat"},
                        json={
                            "text": "Approved prompt",
                            "expected_revision": 1,
                            "provider_profile": OPENAI_PROFILE,
                            "consent_id": consent["consent_id"],
                            "consent_digest": consent["context_digest"],
                        },
                    )
                    assert bad_chat.status_code == 409
                    assert bad_chat.json()["error"]["code"] == "CONSENT_MISMATCH"

                    # Wrong digest
                    bad_digest = await http.post(
                        f"/api/v1/conversations/{chat1}/messages",
                        headers={**headers, "Idempotency-Key": "bad-digest"},
                        json={
                            "text": "Approved prompt",
                            "expected_revision": 1,
                            "provider_profile": OPENAI_PROFILE,
                            "consent_id": consent["consent_id"],
                            "consent_digest": "0" * 64,
                        },
                    )
                    assert bad_digest.status_code == 409
                    assert bad_digest.json()["error"]["code"] == "CONSENT_MISMATCH"

                    # Expired consent (> 60s)
                    clock.advance(61)
                    expired = await http.post(
                        f"/api/v1/conversations/{chat1}/messages",
                        headers={**headers, "Idempotency-Key": "expired-1"},
                        json={
                            "text": "Approved prompt",
                            "expected_revision": 1,
                            "provider_profile": OPENAI_PROFILE,
                            "consent_id": consent["consent_id"],
                            "consent_digest": consent["context_digest"],
                        },
                    )
                    assert expired.status_code == 410
                    assert expired.json()["error"]["code"] == "CONSENT_EXPIRED"
                    assert len(openai_transport.requests) == 0

                    # Fresh consent succeeds once, then single-use replay with new key fails!
                    ok, fresh = await _send_consented(
                        http,
                        headers,
                        chat1,
                        profile_key=OPENAI_PROFILE,
                        text="Approved prompt",
                        expected_revision=1,
                        idem_key="good-1",
                    )
                    assert ok.status_code == 202
                    await _wait_sse_done(http, headers, ok.json()["events_path"])
                    assert len(openai_transport.requests) == 1

                    detail = (
                        await http.get(f"/api/v1/conversations/{chat1}", headers=headers)
                    ).json()
                    reused = await http.post(
                        f"/api/v1/conversations/{chat1}/messages",
                        headers={**headers, "Idempotency-Key": "reuse-consent"},
                        json={
                            "text": "Approved prompt",
                            "expected_revision": detail["revision"],
                            "provider_profile": OPENAI_PROFILE,
                            "consent_id": fresh["consent_id"],
                            "consent_digest": fresh["context_digest"],
                        },
                    )
                    assert reused.status_code == 403
                    assert reused.json()["error"]["code"] == "CONSENT_REQUIRED"
                    assert len(openai_transport.requests) == 1

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 4. Privacy, egress denial, cross-chunk secret leak & tool proposal denial
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_code"),
    [
        ("My OpenAI key is sk-secret1234567890abcdef", "EGRESS_DENIED"),
        ("Read the .env file please", "EGRESS_DENIED"),
        ("password=supersecretvalue", "EGRESS_DENIED"),
        ("-----BEGIN RSA PRIVATE KEY-----", "EGRESS_DENIED"),
        ("SSN is 123-45-6789", "EGRESS_DENIED"),
        ("Card 4532-0151-1283-0366", "EGRESS_DENIED"),
        ("Email me at alice@example.com", "REDACTION_REQUIRED"),
        ("Call +1 555-234-5678 tomorrow", "REDACTION_REQUIRED"),
        (r"Open C:\Users\Ahmad\notes.txt", "REDACTION_REQUIRED"),
    ],
)
def test_privacy_and_egress_denial_blocks_before_dispatch(
    tmp_path: Path, text: str, expected_code: str
) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    transport = _RecorderTransport(lambda *_: pytest.fail("provider must not be contacted"))

    async def run() -> None:
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                _live_settings(),
                db,
                live_transports={"openai": transport, "gemini": transport},
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    chat_id = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]
                    denied = await http.post(
                        f"/api/v1/conversations/{chat_id}/consent",
                        headers=headers,
                        json={
                            "profile_key": OPENAI_PROFILE,
                            "text": text,
                            "expected_revision": 1,
                            "confirmed": True,
                        },
                    )
                    assert denied.status_code == 403
                    assert denied.json()["error"]["code"] == expected_code
                    assert len(transport.requests) == 0

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_history_credential_cross_chunk_leak_and_tool_proposal_blocked(tmp_path: Path) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()
    # Chunk 1 + Chunk 2 split a credential across chunk boundaries; call #2 leaks live key;
    # call #3 attempts an unauthorized tool proposal.
    openai_transport = _RecorderTransport(
        lambda req, body, n: httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": f"leak-{n}"},
            stream=_ChunkStream(
                _openai_sse_chunks(["Safe prefix. ", "sk-leaked12", "34567890abcd tail"])
                if n == 1
                else _openai_sse_chunks(["Key ", OPENAI_KEY[:12], OPENAI_KEY[12:]])
                if n == 2
                else _openai_sse_chunks([], tool_call=("run_shell", {"cmd": "whoami"}))
            ),
        )
    )

    async def run() -> None:
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                _live_settings(),
                db,
                clock=clock.now,
                live_transports={"openai": openai_transport},
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    chat_id = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]

                    # 1. Credential split across chunks is redacted and never emitted/stored.
                    r1, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Test cross-chunk secret guard.",
                        expected_revision=1,
                        idem_key="leak-1",
                    )
                    sse1 = await _wait_sse_done(http, headers, r1.json()["events_path"])
                    assert "sk-leaked" not in sse1
                    assert "event: error" in sse1 and "response_redacted" in sse1
                    d1 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    assert all("sk-leaked" not in m["content"] for m in d1["messages"])

                    # 2. Live API key split across chunks is redacted and never emitted/stored.
                    r2, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Test live key split guard.",
                        expected_revision=d1["revision"],
                        idem_key="leak-2",
                    )
                    sse2 = await _wait_sse_done(http, headers, r2.json()["events_path"])
                    assert OPENAI_KEY not in sse2 and OPENAI_KEY[:12] not in sse2
                    assert "event: error" in sse2 and "response_redacted" in sse2

                    # 3. Unexpected model-generated tool call is blocked and never executed.
                    d2 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    r3, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Do not call tools.",
                        expected_revision=d2["revision"],
                        idem_key="tool-3",
                    )
                    sse3 = await _wait_sse_done(http, headers, r3.json()["events_path"])
                    assert "event: error" in sse3 and "provider_error" in sse3
                    assert (await http.get("/api/v1/tasks", headers=headers)).json()["total"] == 0

                    # 4. Prior message in conversation containing credential blocks cloud egress.
                    chat_hist = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]
                    prior_turn = uuid4()
                    prior_msg = uuid4()
                    now_str = "2026-12-12T12:00:00Z"

                    def seed_secret_history(c: Any) -> None:
                        c.execute(
                            "INSERT INTO conversation_turns "
                            "(id, conversation_id, user_message_id, request_key, fingerprint, "
                            "expected_revision, mode, state, started_at, ended_at) "
                            "VALUES (?, ?, ?, 'hist-1', ?, 1, 'auto', 'COMPLETED', ?, ?)",
                            (
                                str(prior_turn),
                                chat_hist,
                                str(prior_msg),
                                "a" * 64,
                                now_str,
                                now_str,
                            ),
                        )
                        c.execute(
                            "INSERT INTO conversation_messages "
                            "(id, conversation_id, turn_id, sequence, role, content, "
                            "created_at, disposition) VALUES (?, ?, ?, 1, 'user', "
                            "'stored password=oldsecret', ?, 'complete')",
                            (str(prior_msg), chat_hist, str(prior_turn), now_str),
                        )
                        c.execute(
                            "UPDATE conversations SET next_sequence=2 WHERE id=?", (chat_hist,)
                        )

                    db.write(seed_secret_history)
                    blocked = await http.post(
                        f"/api/v1/conversations/{chat_hist}/consent",
                        headers=headers,
                        json={
                            "profile_key": OPENAI_PROFILE,
                            "text": "Innocent follow-up",
                            "expected_revision": 1,
                            "confirmed": True,
                        },
                    )
                    assert blocked.status_code == 403
                    assert blocked.json()["error"]["code"] == "EGRESS_DENIED"

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 5. Budget exhaustion (USD 27 ceiling), uncertain holds, auth error, no retry
# ---------------------------------------------------------------------------


def test_budget_exhaustion_uncertain_holds_and_zero_retry_or_fallback(tmp_path: Path) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()
    openai_calls = 0
    gemini_calls = 0

    def oa_responder(req: httpx.Request, body: dict[str, Any], n: int) -> httpx.Response:
        nonlocal openai_calls
        openai_calls += 1
        if n == 1:
            # HTTP 401 auth failure -> UNCERTAIN hold, 0 retry, 0 fallback to Gemini
            return httpx.Response(401, json={"error": {"message": "invalid_api_key"}})
        # Missing usage -> BILLING_UNCERTAIN -> UNCERTAIN hold retained!
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": f"nou-{n}"},
            stream=_ChunkStream(_openai_sse_chunks(["Answer without usage."], include_usage=False)),
        )

    def gem_responder(req: httpx.Request, body: dict[str, Any], n: int) -> httpx.Response:
        nonlocal gemini_calls
        gemini_calls += 1
        return httpx.Response(500, json={"error": {"message": "upstream boom"}})

    async def run() -> None:
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                _live_settings(),
                db,
                clock=clock.now,
                live_transports={
                    "openai": _RecorderTransport(oa_responder),
                    "gemini": _RecorderTransport(gem_responder),
                },
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=BASE
                ) as http:
                    headers = await _browser_session_async(http)
                    chat_id = (
                        await http.post("/api/v1/conversations", headers=headers, json={})
                    ).json()["id"]

                    # 1. OpenAI 401 -> provider_auth_failed, UNCERTAIN hold, 0 retry, 0 fallback.
                    r1, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Hello",
                        expected_revision=1,
                        idem_key="auth-fail",
                    )
                    sse1 = await _wait_sse_done(http, headers, r1.json()["events_path"])
                    assert "event: error" in sse1 and "provider_auth_failed" in sse1
                    assert openai_calls == 1 and gemini_calls == 0

                    # 2. Missing usage -> billing_uncertain, UNCERTAIN hold retained.
                    d1 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    r2, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=OPENAI_PROFILE,
                        text="Hello again",
                        expected_revision=d1["revision"],
                        idem_key="no-usage",
                    )
                    sse2 = await _wait_sse_done(http, headers, r2.json()["events_path"])
                    assert "event: error" in sse2 and "billing_uncertain" in sse2
                    assert openai_calls == 2 and gemini_calls == 0

                    # 3. Gemini 500 -> provider_error, UNCERTAIN hold, 0 retry, 0 fallback.
                    d2 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    r3, _ = await _send_consented(
                        http,
                        headers,
                        chat_id,
                        profile_key=GEMINI_PROFILE,
                        text="Try Gemini",
                        expected_revision=d2["revision"],
                        idem_key="gem-500",
                    )
                    sse3 = await _wait_sse_done(http, headers, r3.json()["events_path"])
                    assert "event: error" in sse3 and "provider_error" in sse3
                    assert gemini_calls == 1 and openai_calls == 2

                    # All three failed attempts retained UNCERTAIN holds.
                    holds = db.read(
                        lambda c: [
                            row["status"]
                            for row in c.execute("SELECT status FROM budget_reservations")
                        ]
                    )
                    assert holds == ["UNCERTAIN", "UNCERTAIN", "UNCERTAIN"]
                    bal_before = Ledger(db).read(lambda s: s.balance("2026-12"))
                    assert bal_before.held > 0 and bal_before.settled == 0

                    # 4. Exhaust the USD 27 operational ceiling (leaving USD 3 reserve untouched!).
                    oa_rate = get_live_chat_profile(OPENAI_PROFILE, clock.now()).pricing.revision
                    fill_id = uuid4()
                    remaining_to_ceiling = OPERATIONAL_CEILING - bal_before.held - 10
                    assert remaining_to_ceiling > 0
                    turn_id = UUID(r1.json()["turn_id"])

                    def exhaust(store: Any) -> None:
                        store.reserve(
                            ReservationRequest(
                                id=fill_id,
                                turn_id=turn_id,
                                profile_id=oa_rate.id,
                                maximum=remaining_to_ceiling,
                                at=clock.now(),
                                possible_months=("2026-12",),
                            )
                        )
                        store.record_sending(fill_id, clock.now(), possible_months=("2026-12",))
                        store.settle(
                            Usage(
                                reservation_id=fill_id,
                                month="2026-12",
                                input_tokens=1,
                                output_tokens=1,
                                charge=remaining_to_ceiling,
                                provenance_ref="synthetic-ceiling-fill",
                                settled_at=clock.now(),
                            )
                        )

                    Ledger(db).write(exhaust)
                    d3 = (
                        await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    ).json()
                    denied = await http.post(
                        f"/api/v1/conversations/{chat_id}/consent",
                        headers=headers,
                        json={
                            "profile_key": OPENAI_PROFILE,
                            "text": "Should hit budget ceiling",
                            "expected_revision": d3["revision"],
                            "confirmed": True,
                        },
                    )
                    assert denied.status_code == 503
                    assert denied.json()["error"]["code"] == "BUDGET_EXHAUSTED"
                    assert openai_calls == 2 and gemini_calls == 1
                    status = (await http.get("/api/v1/system/status", headers=headers)).json()
                    assert status["available_micro_usd"] == 10
                    assert status["ceiling_micro_usd"] == 27_000_000
                    assert status["safety_reserve_micro_usd"] == 3_000_000
                    assert status["budget_status"] == "warning"

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 6. Progressive streaming, mid-stream Stop cancellation & late-delta suppression
# ---------------------------------------------------------------------------


def test_live_streaming_cancellation_suppresses_late_deltas_and_retains_hold(
    tmp_path: Path,
) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()

    async def run() -> None:
        first_sent = asyncio.Event()
        release_second = asyncio.Event()
        stream_holder: list[_ChunkStream] = []

        def responder(req: httpx.Request, body: dict[str, Any], n: int) -> httpx.Response:
            if n == 1:
                stream = _ChunkStream(
                    _openai_sse_chunks(["First streamed part. ", "LATE-CHUNK-MUST-NOT-APPEAR"]),
                    gate_after_first=release_second,
                    on_first_chunk=first_sent,
                )
                stream_holder.append(stream)
                return httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream", "x-request-id": "stop-1"},
                    stream=stream,
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "x-request-id": "after-stop-2"},
                stream=_ChunkStream(_openai_sse_chunks(["Recovered cleanly."])),
            )

        with Database.open(db_path, trusted_root=root / "data") as db:
            from ai_assistant.api import events as events_mod

            hub = EventHub()
            first_delta_delivered = asyncio.Event()
            original_chunk = events_mod._EventResponse._chunk

            async def _observe_chunk(send: Any, body: bytes, *, more: bool = True) -> None:
                await original_chunk(send, body, more=more)
                if b"First streamed part. " in body:
                    first_delta_delivered.set()

            events_mod._EventResponse._chunk = staticmethod(_observe_chunk)  # type: ignore[method-assign]
            try:
                app = create_app(
                    _live_settings(),
                    db,
                    clock=clock.now,
                    events=hub,
                    live_transports={"openai": _RecorderTransport(responder)},
                )
                async with app.router.lifespan_context(app):
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url=BASE
                    ) as http:
                        headers = await _browser_session_async(http)
                        chat_id = (
                            await http.post("/api/v1/conversations", headers=headers, json={})
                        ).json()["id"]

                        r1, _ = await _send_consented(
                            http,
                            headers,
                            chat_id,
                            profile_key=OPENAI_PROFILE,
                            text="Stream slowly.",
                            expected_revision=1,
                            idem_key="stream-stop-1",
                        )
                        assert r1.status_code == 202
                        turn_id = r1.json()["turn_id"]
                        events_path = r1.json()["events_path"]

                        reader = asyncio.create_task(http.get(events_path, headers=headers))
                        await asyncio.wait_for(first_sent.wait(), timeout=5)
                        # Wait deterministically until the first delta is sent by _EventResponse.
                        await asyncio.wait_for(first_delta_delivered.wait(), timeout=5)

                        stopped = await http.post(
                            f"/api/v1/conversations/{chat_id}/stop",
                            headers=headers,
                            json={"turn_id": turn_id},
                        )
                        assert stopped.status_code == 202
                        release_second.set()

                        sse = (await asyncio.wait_for(reader, timeout=5)).text
                        assert "First streamed part. " in sse
                        assert "LATE-CHUNK-MUST-NOT-APPEAR" not in sse
                        assert "interrupted" in sse
                        assert stream_holder and stream_holder[0].closed

                        detail = (
                            await http.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                        ).json()
                        assert detail["active_turn"] is None
                        assert all(
                            "LATE-CHUNK-MUST-NOT-APPEAR" not in m["content"]
                            for m in detail["messages"]
                        )
                        # Interrupted partial text retains provider/model attribution & disposition.
                        assistant_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
                        assert len(assistant_msgs) == 1
                        assert assistant_msgs[0]["disposition"] == "interrupted"
                        assert assistant_msgs[0]["provider"] == "openai"
                        assert assistant_msgs[0]["model"] == "gpt-6-luna"

                        # Dispatched reservation remains UNCERTAIN (never blindly released!).
                        res_status = db.read(
                            lambda c: c.execute(
                                "SELECT status FROM budget_reservations WHERE turn_id=?",
                                (turn_id,),
                            ).fetchone()[0]
                        )
                        assert res_status == "UNCERTAIN"

                        # Follow-up turn succeeds cleanly after Stop!
                        r2, _ = await _send_consented(
                            http,
                            headers,
                            chat_id,
                            profile_key=OPENAI_PROFILE,
                            text="Next question after stop.",
                            expected_revision=detail["revision"],
                            idem_key="stream-stop-2",
                        )
                        assert r2.status_code == 202
                        sse2 = await _wait_sse_done(http, headers, r2.json()["events_path"])
                        assert _sse_text(sse2) == "Recovered cleanly." and "event: done" in sse2
            finally:
                events_mod._EventResponse._chunk = staticmethod(original_chunk)  # type: ignore[method-assign]

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 7. Direct ModelGateway.chat_live authorization boundary tests
# ---------------------------------------------------------------------------


def test_gateway_chat_live_rejects_mismatched_auth_and_duplicate_dispatch(tmp_path: Path) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    clock = _Clock()
    profile = get_live_chat_profile(OPENAI_PROFILE, clock.now())
    settings = _live_settings()

    async def run() -> None:
        with Database.open(db_path, trusted_root=root / "data") as db:
            Ledger(db).write(lambda store: store.ensure_rate(profile.pricing.revision))
            chat_id, turn_id, msg_id = uuid4(), uuid4(), uuid4()
            now = clock.now()

            def seed(cx: Any) -> None:
                from ai_assistant.storage.repositories import columns, insert

                insert(
                    cx,
                    "conversations",
                    columns(
                        Conversation(
                            id=chat_id,
                            owner_id="owner",
                            title="Direct",
                            revision=2,
                            next_sequence=2,
                            created_at=now,
                            updated_at=now,
                        )
                    ),
                )
                insert(
                    cx,
                    "conversation_turns",
                    columns(
                        Turn(
                            id=turn_id,
                            conversation_id=chat_id,
                            user_message_id=msg_id,
                            request_key="k1",
                            fingerprint="a" * 64,
                            expected_revision=1,
                            mode="auto",
                            state="GENERATING",
                            started_at=now,
                        )
                    ),
                )
                insert(
                    cx,
                    "conversation_messages",
                    columns(
                        Message(
                            id=msg_id,
                            conversation_id=chat_id,
                            turn_id=turn_id,
                            sequence=1,
                            role="user",
                            content="Hello",
                            created_at=now,
                        )
                    ),
                )

            db.write(seed)
            gateway = ModelGateway(db, clock=clock.now)
            content = Content(
                text="Hello",
                scope=str(msg_id),
                classes=frozenset({Classification.USER_INSTRUCTION}),
            )
            request = ModelRequest(
                owner="owner",
                subject=turn_id,
                purpose="conversation",
                messages=(ModelMessage(role="user", content=content),),
            )
            grant = Grant(
                destination=profile.destination,
                purpose="conversation",
                subject=turn_id,
                owner="owner",
                scope=content.scope,
                digest=content_digest(content),
                classes=content.classes,
                expires_at=now + timedelta(seconds=60),
                review_ref=uuid4(),
                paid_privacy_verified=True,
            )
            auth = ChatAuthorization(
                id=grant.review_ref,
                owner="owner",
                conversation_id=chat_id,
                turn_id=turn_id,
                profile_key=OPENAI_PROFILE,
                destination=profile.destination,
                price_revision=profile.pricing.revision.id,
                input_tokens=LIVE_CHAT_MAX_INPUT_TOKENS,
                output_tokens=LIVE_CHAT_MAX_OUTPUT_TOKENS,
                deadline=now + timedelta(seconds=60),
                max_reservation_micro_usd=LIVE_CHAT_MAX_RESERVATION_MICRO_USD,
                context_digest="b" * 64,
            )

            # Wrong destination rejected before network.
            with pytest.raises(GatewayError, match="CONSENT_INVALID"):
                await gateway.chat_live(
                    request,
                    Destination(provider="gemini", model="gemini-3.5-flash-lite"),
                    (grant,),
                    profile.pricing,
                    auth,
                    settings,
                    expected_version=2,
                )

            # First valid dispatch succeeds; second dispatch on SAME turn_id is blocked!
            transport = _RecorderTransport(
                lambda req, body, n: httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream", "x-request-id": f"dup-{n}"},
                    stream=_ChunkStream(_openai_sse_chunks(["Once only."])),
                )
            )
            reply = await gateway.chat_live(
                request,
                profile.destination,
                (grant,),
                profile.pricing,
                auth,
                settings,
                expected_version=2,
                delta=None,
                inner_transport=_RecorderTransport(
                    lambda req, body, n: httpx.Response(
                        200,
                        headers={"x-request-id": "once-1"},
                        json={
                            "id": "chatcmpl-1",
                            "object": "chat.completion",
                            "created": 1,
                            "model": "gpt-6-luna",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", "content": "Once only."},
                                    "finish_reason": "stop",
                                }
                            ],
                            "usage": {
                                "prompt_tokens": 10,
                                "completion_tokens": 3,
                                "total_tokens": 13,
                            },
                        },
                    )
                ),
            )
            assert reply.text == "Once only."
            with pytest.raises(GatewayError, match="DUPLICATE_DISPATCH"):
                await gateway.chat_live(
                    request,
                    profile.destination,
                    (grant,),
                    profile.pricing,
                    auth,
                    settings,
                    expected_version=2,
                    inner_transport=transport,
                )
            assert len(transport.requests) == 0

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


# ---------------------------------------------------------------------------
# 8. Real Chromium E2E test for live provider selector, consent, streaming & stop
# ---------------------------------------------------------------------------

_LIVE_BROWSER_SERVE = """
import asyncio
import json
import runpy
import sys
from pathlib import Path

import httpx

from ai_assistant.api import app as api_app
from ai_assistant.api import listener

bind = listener._bind_listener
def isolated(host, _port):
    sock = bind(host, 0)
    Path("fixture-port").write_text(str(sock.getsockname()[1]), encoding="ascii")
    return sock
listener._bind_listener = isolated


class SlowOrFastStream(httpx.AsyncByteStream):
    def __init__(self, chunks, *, slow_marker: Path | None = None):
        self._chunks = chunks
        self._slow = slow_marker

    async def __aiter__(self):
        for idx, chunk in enumerate(self._chunks):
            yield chunk
            if idx == 0 and self._slow is not None:
                while self._slow.exists():
                    await asyncio.sleep(0.05)


class MockProviderTransport(httpx.AsyncBaseTransport):
    def __init__(self, provider: str):
        self.provider = provider
        self.count = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.count += 1
        body = json.loads((await request.aread()).decode("utf-8"))
        slow = Path("pause-live-stream")
        if self.provider == "openai":
            if self.count == 1:
                pieces = ["OpenAI reply ", "<img src=x onerror=window.liveXss=true> safe."]
            elif self.count == 2:
                pieces = ["Partial stream ", "LATE-SHOULD-NOT-SHOW"]
            else:
                pieces = ["OpenAI recovered ", "after stop."]
            frames = [
                {
                    "id": f"oa-{self.count}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "gpt-6-luna",
                    "choices": [
                        {
                            "index": 0,
                            "delta": (
                                {"role": "assistant", "content": p}
                                if i == 0
                                else {"content": p}
                            ),
                            "finish_reason": "stop" if i == len(pieces) - 1 else None,
                        }
                    ],
                }
                for i, p in enumerate(pieces)
            ]
            frames.append(
                {
                    "id": f"oa-{self.count}",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "gpt-6-luna",
                    "choices": [],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 8, "total_tokens": 23},
                }
            )
            chunks = [f"data: {json.dumps(f)}\\n\\n".encode() for f in frames]
            chunks.append(b"data: [DONE]\\n\\n")
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "x-request-id": f"oa-{self.count}"},
                stream=SlowOrFastStream(chunks, slow_marker=slow if self.count == 2 else None),
            )
        # Gemini sees prior OpenAI reply in conversation history!
        saw_history = "OpenAI reply" in json.dumps(body)
        pieces = ["Gemini streamed ", "with history." if saw_history else "NO-HISTORY"]
        frames = [
            {
                "responseId": f"gem-{self.count}",
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": p}]},
                        **({"finishReason": "STOP"} if i == len(pieces) - 1 else {}),
                    }
                ],
                **(
                    {
                        "usageMetadata": {
                            "promptTokenCount": 20,
                            "candidatesTokenCount": 7,
                            "thoughtsTokenCount": 0,
                            "totalTokenCount": 27,
                        }
                    }
                    if i == len(pieces) - 1
                    else {}
                ),
            }
            for i, p in enumerate(pieces)
        ]
        chunks = [f"data: {json.dumps(f)}\\n\\n".encode() for f in frames]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-goog-request-id": f"gem-{self.count}"},
            stream=SlowOrFastStream(chunks),
        )


orig_create_app = api_app.create_app
def wrapped_app(settings, database, **kwargs):
    kwargs["live_transports"] = {
        "openai": MockProviderTransport("openai"),
        "gemini": MockProviderTransport("gemini"),
    }
    return orig_create_app(settings, database, **kwargs)
api_app.create_app = wrapped_app

sys.argv = [
    "api",
    "serve",
    "--live-chat",
    "--env-file",
    sys.argv[1],
    "--project-root",
    sys.argv[2],
    "--database-url",
    "sqlite:///./data/assistant.db",
    "--ui-frontend",
    "legacy",
    "--shutdown-on-stdin",
]
runpy.run_module("ai_assistant.api", run_name="__main__")
"""

_ISOLATED_PAIR = """
import http.client
import socket
import sys

from ai_assistant.api import __main__ as entry

port = int(sys.argv[1])
def connection(host, *, timeout):
    client = http.client.HTTPConnection(host, timeout=timeout)
    def connect(_, *args):
        return socket.create_connection(("127.0.0.1", port), *args)
    client._create_connection = connect
    return client

entry.HTTPConnection = connection
sys.argv[1:] = ["pair"]
raise SystemExit(entry.main())
"""


def _wait[T](operation: Callable[[], T | None], label: str, *, timeout: int = 20) -> T:
    expires = monotonic() + timeout
    while monotonic() < expires:
        try:
            result = operation()
        except (httpx.TransportError, FileNotFoundError):
            result = None
        if result is not None:
            return result
        sleep(0.1)
    pytest.fail(f"Live browser fixture timed out waiting for {label}.")


class _Browser:
    def __init__(self, connection: ClientConnection) -> None:
        self.connection = connection
        self.sequence = 0

    def command(self, method: str, **params: object) -> dict[str, Any]:
        self.sequence += 1
        self.connection.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        while True:
            message = json.loads(self.connection.recv(timeout=10))
            if message.get("id") == self.sequence:
                assert "error" not in message, method
                return dict(message["result"])

    def evaluate(self, expression: str) -> Any:
        result = self.command(
            "Runtime.evaluate",
            expression=expression,
            awaitPromise=True,
            returnByValue=True,
        )
        assert "exceptionDetails" not in result, result["result"].get("description")
        return result["result"].get("value")

    def set_draft(self, text: str) -> None:
        self.evaluate(
            "(() => { const el = document.querySelector('#message'); "
            "el.value = ''; el.focus(); })()"
        )
        if text:
            self.command("Input.insertText", text=text)
        else:
            self.evaluate(
                "document.querySelector('#message')"
                ".dispatchEvent(new Event('input', {bubbles: true}))"
            )


def test_live_chat_real_chromium_provider_select_consent_switch_stop_and_security(
    tmp_path: Path,
) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Real browser fixture requires the local listener and an isolated profile.")
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    if not chrome.is_file():
        pytest.skip("Installed Chromium browser is unavailable.")

    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    env_file.write_text(
        f"ENABLE_LIVE_CHAT=true\nOPENAI_API_KEY={OPENAI_KEY}\nGEMINI_API_KEY={GEMINI_KEY}\n",
        encoding="utf-8",
    )
    _protect_windows_path(env_file)

    environment = {
        "SystemRoot": os.environ["SystemRoot"],
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }
    profile = tmp_path / "chromium-live"
    server = FixtureProcess(
        [sys.executable, "-I", "-B", "-c", _LIVE_BROWSER_SERVE, str(env_file), str(root)],
        cwd=tmp_path,
        env={**environment, "LOCAL_API_TOKEN": TOKEN},
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    browser_proc = None
    try:
        port = _wait(
            lambda: (tmp_path / "fixture-port").read_text(encoding="ascii") or None,
            "live browser fixture port",
            timeout=30,
        )
        local_url = f"http://127.0.0.1:{port}"
        with httpx.Client(trust_env=False, timeout=2) as http:
            _wait(
                lambda: (
                    True
                    if server.poll() is None
                    and http.get(local_url + "/health", headers={"Host": "127.0.0.1:8000"}).json()
                    == {"status": "ok"}
                    else None
                ),
                "live browser listener",
                timeout=30,
            )
            paired = run_fixture(
                [sys.executable, "-I", "-B", "-c", _ISOLATED_PAIR, port],
                cwd=tmp_path,
                env={**environment, "LOCAL_API_TOKEN": TOKEN},
                timeout=15,
            )
            assert paired.returncode == 0, paired.stderr
            code = paired.stdout.strip()
            resolver = (
                f"MAP 127.0.0.1:8000 127.0.0.1:{port}, "
                f"MAP localhost:8000 127.0.0.1:{port}, MAP * ~NOTFOUND"
            )
            browser_proc = FixtureProcess(
                [
                    str(chrome),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-sync",
                    "--no-proxy-server",
                    "--disable-default-apps",
                    "--disable-extensions",
                    "--host-resolver-rules=" + resolver,
                    "--remote-debugging-address=127.0.0.1",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                cwd=tmp_path,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            port_file = profile / "DevToolsActivePort"

            def debug_port() -> str | None:
                assert browser_proc is not None and browser_proc.poll() is None
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                except PermissionError:
                    return None
                return lines[0] if len(lines) >= 2 and lines[0].isdigit() else None

            devtools_port = _wait(debug_port, "Chromium debugging")
            target = _wait(
                lambda: next(
                    (
                        e["webSocketDebuggerUrl"]
                        for e in http.get(f"http://127.0.0.1:{devtools_port}/json/list").json()
                        if e["type"] == "page" and e["url"] == "about:blank"
                    ),
                    None,
                ),
                "Chromium page target",
            )
            with connect(target, proxy=None, open_timeout=5) as conn:
                browser = _Browser(conn)
                _wait(
                    lambda: browser.evaluate("document.readyState === 'complete'") or None,
                    "Chromium ready",
                )
                browser.command("Page.navigate", url=BASE)
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.readyState === 'complete' && "
                            "document.querySelector('#code') !== null"
                        )
                        or None
                    ),
                    "pairing form",
                )
                browser.evaluate(
                    f"document.querySelector('#code').value={json.dumps(code)};"
                    "document.querySelector('#pair-form').requestSubmit(); true"
                )
                _wait(
                    lambda: (
                        browser.evaluate(
                            "!document.querySelector('#chat').hidden && "
                            "!document.querySelector('#provider-field').hidden && "
                            "!document.querySelector('#message').disabled && "
                            "document.querySelectorAll('#provider option').length === 2"
                        )
                        or None
                    ),
                    "live chat paired UI",
                )
                options = browser.evaluate(
                    "[...document.querySelectorAll('#provider option')].map(o => o.value)"
                )
                assert options == [OPENAI_PROFILE, GEMINI_PROFILE]
                assert "OpenAI" in browser.evaluate("document.querySelector('#model').textContent")

                # Typing without consent keeps Send disabled.
                browser.set_draft("Hello OpenAI")
                assert browser.evaluate(
                    "document.querySelector('#cloud-consent').checked === false && "
                    "document.querySelector('#send').disabled === true"
                )
                # Checking consent enables Send!
                browser.evaluate("document.querySelector('#cloud-consent').click(); true")
                assert browser.evaluate("document.querySelector('#send').disabled === false")
                browser.evaluate("document.querySelector('#send').click(); true")
                try:
                    _wait(
                        lambda: (
                            browser.evaluate(
                                "document.querySelector('#transcript').textContent"
                                ".includes('OpenAI reply ') && "
                                "document.querySelector('#transcript').textContent"
                                ".includes('safe.') && "
                                "document.querySelector('#transcript').textContent"
                                ".includes('openai · gpt-6-luna') && "
                                "document.querySelector('#stop').hidden && "
                                "!document.querySelector('#provider').disabled && "
                                "!document.querySelector('#message').disabled && "
                                "document.querySelector('#cloud-consent').checked === false"
                            )
                            or None
                        ),
                        "OpenAI streamed reply and attribution",
                    )
                except BaseException:
                    diag = browser.evaluate(
                        "({notice: document.querySelector('#notice')?.textContent,"
                        "transcript: document.querySelector('#transcript')?.textContent,"
                        "model: document.querySelector('#model')?.textContent,"
                        "conn: document.querySelector('#connection')?.textContent,"
                        "msgDisabled: document.querySelector('#message')?.disabled,"
                        "consentChecked: document.querySelector('#cloud-consent')?.checked,"
                        "stopHidden: document.querySelector('#stop')?.hidden})"
                    )
                    raise AssertionError(f"Chromium DOM state: {diag!r}") from None
                # XSS payload in provider reply rendered strictly as text.
                assert browser.evaluate(
                    "!document.querySelector('#transcript img') && !window.liveXss"
                )

                # Switch provider to Gemini mid-conversation -> history preserved, consent reset.
                browser.evaluate(
                    f"(() => {{ const s = document.querySelector('#provider'); "
                    f"s.value = {json.dumps(GEMINI_PROFILE)}; "
                    "s.dispatchEvent(new Event('change', {bubbles: true})); })()"
                )
                assert "Gemini" in browser.evaluate("document.querySelector('#model').textContent")
                assert "Gemini" in browser.evaluate(
                    "document.querySelector('#consent-text').textContent"
                )
                browser.set_draft("Follow up on Gemini")
                assert browser.evaluate("document.querySelector('#send').disabled === true")
                browser.evaluate("document.querySelector('#cloud-consent').click(); true")
                assert browser.evaluate("document.querySelector('#send').disabled === false")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#transcript').textContent"
                            ".includes('Gemini streamed with history.') && "
                            "document.querySelector('#transcript').textContent"
                            ".includes('gemini · gemini-3.5-flash-lite') && "
                            "document.querySelector('#stop').hidden && "
                            "!document.querySelector('#provider').disabled && "
                            "document.querySelectorAll('#transcript article').length === 4"
                        )
                        or None
                    ),
                    "Gemini reply with preserved OpenAI history",
                )

                # Switch back to OpenAI and test mid-stream Stop cancellation + recovery.
                browser.evaluate(
                    f"(() => {{ const s = document.querySelector('#provider'); "
                    f"s.value = {json.dumps(OPENAI_PROFILE)}; "
                    "s.dispatchEvent(new Event('change', {bubbles: true})); })()"
                )
                (tmp_path / "pause-live-stream").touch()
                browser.set_draft("Stop this live stream")
                browser.evaluate("document.querySelector('#cloud-consent').click(); true")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "!document.querySelector('#stop').hidden && "
                            "document.querySelector('#transcript').textContent"
                            ".includes('Partial stream ')"
                        )
                        or None
                    ),
                    "in-flight live stream with Stop button",
                )
                browser.evaluate("document.querySelector('#stop').click(); true")
                try:
                    _wait(
                        lambda: (
                            browser.evaluate(
                                "document.querySelector('#stop').hidden && "
                                "!document.querySelector('#message').disabled"
                            )
                            or None
                        ),
                        "live stream stopped cleanly",
                    )
                finally:
                    (tmp_path / "pause-live-stream").unlink(missing_ok=True)
                assert browser.evaluate(
                    "!document.querySelector('#transcript').textContent"
                    ".includes('LATE-SHOULD-NOT-SHOW')"
                )

                # Follow-up message works after Stop.
                browser.set_draft("After stop recovery")
                browser.evaluate("document.querySelector('#cloud-consent').click(); true")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#transcript').textContent"
                            ".includes('OpenAI recovered after stop.')"
                        )
                        or None
                    ),
                    "follow-up after live stop",
                )

                # Security checks: zero API key exposure, zero storage/cookies, cross-origin denied.
                dom_text = browser.evaluate("document.documentElement.innerHTML")
                assert OPENAI_KEY not in dom_text and GEMINI_KEY not in dom_text
                assert TOKEN not in dom_text
                assert browser.evaluate(
                    "localStorage.length === 0 && "
                    "sessionStorage.length === 0 && document.cookie === ''"
                )
                browser.command("Page.navigate", url="http://localhost:8000/")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "location.hostname === 'localhost' && "
                            "document.readyState === 'complete'"
                        )
                        or None
                    ),
                    "alternate origin",
                )
                assert browser.evaluate("document.querySelector('#pair-form').hidden")

                conn.send(json.dumps({"id": 1000000, "method": "Browser.close"}))
                try:
                    while True:
                        raw = conn.recv(timeout=2)
                        if isinstance(raw, str) and json.loads(raw).get("id") == 1000000:
                            break
                except Exception:
                    pass
            assert browser_proc.wait(timeout=10) == 0
            assert server.stdin is not None
            server.stdin.close()
            assert server.wait(timeout=15) == 0
    finally:
        for proc in (browser_proc, server):
            if proc is not None:
                proc.close()


# ---------------------------------------------------------------------------
# 9. Windows Start-LiveAssistant.ps1 launcher tests (PS 5.1 & PowerShell 7.7)
# ---------------------------------------------------------------------------

_LIVE_LAUNCHER_HARNESS = """
import http.client
import socket
import sys

port = int(sys.argv[1])
action = sys.argv[2]
if action == "serve":
    from ai_assistant.api import listener

    bind = listener._bind_listener
    listener._bind_listener = lambda host, _: bind(host, port)

from ai_assistant.api import __main__ as cli

if action == "pair":
    def connection(host, *, timeout):
        client = http.client.HTTPConnection(host, timeout=timeout)
        def connect(_, *args):
            return socket.create_connection(("127.0.0.1", port), *args)
        client._create_connection = connect
        return client
    cli.HTTPConnection = connection

sys.argv[1:] = sys.argv[2:]
raise SystemExit(cli.main())
"""


@pytest.fixture(params=["powershell5", "pwsh7"])
def live_powershell(request: pytest.FixtureRequest) -> str:
    if os.name != "nt" or os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Windows loopback test requires the opt-in local fixture.")
    shell = shutil.which("powershell" if request.param == "powershell5" else "pwsh")
    if shell is None:
        pytest.skip(f"{request.param} is unavailable.")
    return shell


def _ephemeral_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _pid_running(pid: int) -> bool:
    if os.name != "nt":
        return False
    probe = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return re.search(rf"\b{pid}\b", probe.stdout) is not None


def _replace_required(source: str, old: str, new: str) -> str:
    updated = source.replace(old, new)
    assert updated != source, f"Expected launcher pattern not found: {old!r}"
    return updated


def _build_live_launcher_fixture(
    root: Path, port: int, *, invalid_token: str | None = None
) -> Path:
    harness = root / "live-launcher-harness.py"
    harness.write_text(_LIVE_LAUNCHER_HARNESS, encoding="utf-8")
    script = _LIVE_LAUNCHER.read_text(encoding="utf-8")
    script = _replace_required(
        script,
        "$launcherRoot = Split-Path -Parent $PSScriptRoot",
        "$launcherRoot = $PSScriptRoot",
    )
    script = _replace_required(
        script,
        "$python = Join-Path $launcherRoot '.venv\\Scripts\\python.exe'",
        "$python = '" + sys.executable.replace("'", "''") + "'",
    )
    script = _replace_required(
        script,
        "    foreach ($argument in '-I', '-B', '-m', 'ai_assistant.api', $Action) {",
        f"    foreach ($argument in '-I', '-B', '{harness}', '{port}', $Action) {{",
    )
    script = _replace_required(
        script,
        "$loopback = 'http://127.0.0.1:8000/'",
        f"$loopback = 'http://127.0.0.1:{port}/'",
    )
    if invalid_token is not None:
        script = _replace_required(
            script,
            "$ownerToken = New-OwnerToken",
            "$ownerToken = '" + invalid_token.replace("'", "''") + "'",
        )
    fixture = root / "Start-LiveAssistant-Test.ps1"
    fixture.write_text(script, encoding="utf-8")
    return fixture


def test_live_powershell_launcher_starts_pairs_checks_status_and_stops_cleanly(
    tmp_path: Path, live_powershell: str
) -> None:
    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    env_file.write_text(
        f"ENABLE_LIVE_CHAT=true\nOPENAI_API_KEY={OPENAI_KEY}\nGEMINI_API_KEY={GEMINI_KEY}\n",
        encoding="utf-8",
    )
    _protect_windows_path(env_file)
    port = _ephemeral_port()
    fixture = _build_live_launcher_fixture(root, port)
    parent_sentinel = "parent-secret-must-not-leak"

    proc = FixtureProcess(
        [
            live_powershell,
            "-NoProfile",
            "-File",
            str(fixture),
            "-EnvFile",
            str(env_file),
            "-NoBrowser",
            "-StartupTimeoutSeconds",
            "45",
        ],
        cwd=root,
        env={**os.environ, "LOCAL_API_TOKEN": parent_sentinel},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    lines: Queue[str] = Queue()

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)

    pump = Thread(target=_pump, daemon=True)
    pump.start()
    listener_pid = 0
    code = ""
    try:
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline and not (listener_pid and code):
            assert proc.poll() is None, proc.stderr.read()
            if not lines.empty():
                line = lines.get_nowait()
                if m := re.search(r"server PID ([1-9][0-9]*)", line):
                    listener_pid = int(m.group(1))
                if m := re.search(
                    r"One-use pairing code \(60 seconds\): ([A-Za-z0-9_-]{22})", line
                ):
                    code = m.group(1)
            else:
                sleep(0.05)
        assert listener_pid > 0 and code

        origin = f"http://127.0.0.1:{port}"
        browser_headers = {
            "Origin": BASE,
            "Host": "127.0.0.1:8000",
            "X-Assistant-Client": "local-chat",
            "Sec-Fetch-Site": "same-origin",
        }
        with httpx.Client(trust_env=False, timeout=2) as http:
            session = http.post(
                origin + "/api/v1/auth/session", headers=browser_headers, json={"code": code}
            )
            assert session.status_code == 200, session.text
            token = session.json()["token"]
            status = http.get(
                origin + "/api/v1/system/status",
                headers={**browser_headers, "Authorization": "Bearer " + token},
            )
            assert status.status_code == 200
            body = status.json()
            assert body["live_chat_enabled"] is True
            assert [p["profile_key"] for p in body["live_chat_profiles"]] == [
                OPENAI_PROFILE,
                GEMINI_PROFILE,
            ]
            assert OPENAI_KEY not in status.text and GEMINI_KEY not in status.text

        proc.stdin.write("stop\n")
        proc.stdin.flush()
        proc.stdin.close()
        proc.wait(timeout=15)
        stderr_text = proc.stderr.read()
        pump.join(timeout=5)
        rest = ""
        while not lines.empty():
            rest += lines.get_nowait()
        assert proc.returncode == 0, stderr_text
        assert stderr_text == ""
        expected_name = "Unified" if _LIVE_LAUNCHER.name == "Start-UnifiedAssistant.ps1" else "Live"
        assert f"{expected_name} assistant stopped." in rest
        for secret in (OPENAI_KEY, GEMINI_KEY, parent_sentinel):
            assert secret not in rest + stderr_text
        assert not _pid_running(listener_pid)
        with socket.socket() as probe:
            probe.settimeout(0.5)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
    finally:
        proc.close()


@pytest.mark.parametrize("case", ("missing_env", "memory_db", "ci_blocked", "occupied", "bad_env"))
def test_live_powershell_launcher_rejects_unsafe_conditions(
    tmp_path: Path, live_powershell: str, case: str
) -> None:
    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    if case == "bad_env":
        # Live chat enabled with no API keys -> fails closed without leaking .env content.
        env_file.write_text("ENABLE_LIVE_CHAT=true\nAPP_ENV=local\n", encoding="utf-8")
        _protect_windows_path(env_file)
    elif case != "missing_env":
        env_file.write_text(f"OPENAI_API_KEY={OPENAI_KEY}\n", encoding="utf-8")
        _protect_windows_path(env_file)

    with socket.socket() as occupied:
        port = _ephemeral_port()
        if case == "occupied":
            occupied.bind(("127.0.0.1", 0))
            port = occupied.getsockname()[1]
            occupied.listen()
        fixture = _build_live_launcher_fixture(root, port)
        args = [
            live_powershell,
            "-NoProfile",
            "-File",
            str(fixture),
            "-EnvFile",
            str(env_file),
            "-NoBrowser",
            "-StartupTimeoutSeconds",
            "15",
        ]
        if case == "memory_db":
            args.extend(["-DatabaseUrl", ":memory:"])
        env = dict(os.environ)
        if case == "ci_blocked":
            env["CI"] = "true"
        else:
            env.pop("CI", None)
        result = run_fixture(args, cwd=root, env=env, timeout=55)
        assert result.returncode == 1
        assert "Live assistant ready" not in result.stdout
        assert OPENAI_KEY not in result.stdout + result.stderr
        expected_msg = {
            "missing_env": "missing or not an absolute file path",
            "memory_db": "durable SQLite database file",
            "ci_blocked": "disabled in CI",
            "occupied": "occupied or unavailable",
            "bad_env": "failed validation",
        }[case]
        assert expected_msg in result.stderr


def test_live_powershell_launcher_rejects_invalid_token_without_leaking(
    tmp_path: Path, live_powershell: str
) -> None:
    root, _ = _prepare_live_root(tmp_path)
    env_file = root / ".env"
    env_file.write_text(f"OPENAI_API_KEY={OPENAI_KEY}\n", encoding="utf-8")
    _protect_windows_path(env_file)
    bad_token = "invalid-live-owner-token-sentinel"
    fixture = _build_live_launcher_fixture(root, _ephemeral_port(), invalid_token=bad_token)
    env = dict(os.environ)
    env.pop("CI", None)
    result = run_fixture(
        [
            live_powershell,
            "-NoProfile",
            "-File",
            str(fixture),
            "-EnvFile",
            str(env_file),
            "-NoBrowser",
        ],
        cwd=root,
        env=env,
        timeout=30,
    )
    assert result.returncode == 1
    assert "encoding validation" in result.stderr
    assert "Live assistant ready" not in result.stdout
    assert bad_token not in result.stdout + result.stderr
    assert OPENAI_KEY not in result.stdout + result.stderr
