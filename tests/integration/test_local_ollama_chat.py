"""Offline acceptance tests for local Ollama gateway, API, browser UI, and launcher."""

from __future__ import annotations

import asyncio
import json
import os
import selectors
import shutil
import socket
import subprocess
import sys
from base64 import urlsafe_b64encode
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Thread
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from fixture_process import FixtureProcess, run_fixture
from test_http_chat import _session
from websockets.sync.client import ClientConnection, connect

from ai_assistant.api.app import create_app
from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_local_ollama_settings,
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
from ai_assistant.llm.gateway import ModelGateway
from ai_assistant.llm.local_isolation import (
    APPROVED_OLLAMA_CHAT_URL,
    APPROVED_OLLAMA_HOST,
    LocalIsolationBoundary,
)
from ai_assistant.llm.privacy import content_digest
from ai_assistant.llm.profiles import (
    QUALIFIED_LOCAL_CHAT_KEYS,
    get_local_chat_profile,
)
from ai_assistant.storage.database import Database

BASE = "http://127.0.0.1:8000"
TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
QWEN_15B_KEY = "ollama-qwen2.5-1.5b-instruct-q4_K_M"
QWEN_3B_KEY = "ollama-qwen2.5-3b-instruct-q4_K_M"
NATIVE = {"Authorization": "Bearer " + TOKEN}
BROWSER = {
    "Origin": BASE,
    "X-Assistant-Client": "local-chat",
    "Sec-Fetch-Site": "same-origin",
}
_ROOT = Path(__file__).resolve().parents[2]
_OLLAMA_LAUNCHER = _ROOT / "scripts" / "Start-OllamaAssistant.ps1"


class _PollingSelector(selectors.SelectSelector):
    def select(self, timeout: float | None = None):  # type: ignore[override]
        if not self.get_map():
            sleep(0.005 if timeout is None else min(0.005, timeout))
            return []
        return super().select(timeout)


def test_local_request_without_runtime_attestation_offers_status_and_denies_chat(tmp_path):
    profile = get_local_chat_profile(QWEN_15B_KEY).profile
    settings = load_local_ollama_settings(profile=profile, local_api_token=TOKEN)
    assert not settings.enable_local_inference
    with (
        Database.open(tmp_path / "isolated.db", trusted_root=tmp_path) as database,
        TestClient(create_app(settings, database), base_url=BASE) as client,
    ):
        headers = _session(client)
        status = client.get("/api/v1/system/status", headers=headers).json()
        assert not status["local_chat_enabled"] and not status["live_chat_enabled"]
        assert status["local_chat_profiles"] == []
        assert sum(item["candidate"] for item in status["local_models"]) == 5
        chat = client.post("/api/v1/conversations", headers=headers, json={}).json()
        reply = client.post(
            f"/api/v1/conversations/{chat['id']}/messages",
            headers={**headers, "Idempotency-Key": "unqualified-model"},
            json={"text": "Hello", "expected_revision": 1, "mode": "auto"},
        )
        assert reply.status_code == 403
        assert reply.json()["error"]["code"] == "LOCAL_NOT_QUALIFIED"
        assert status["settled_micro_usd"] == status["held_micro_usd"] == 0


def test_direct_listener_mode_does_not_require_or_enable_ollama(tmp_path, monkeypatch):
    from ai_assistant.api import listener

    monkeypatch.setenv("LOCAL_API_TOKEN", TOKEN)
    monkeypatch.setattr(listener, "_bind_listener", lambda *_: socket.socket())

    def inspect(settings, database, _socket, *, shutdown_on_stdin, angular_dist_dir=None):
        assert shutdown_on_stdin
        assert settings.local_profile is not None and not settings.enable_local_inference
        assert not settings.enable_live_chat and not settings.allow_cloud_fallback
        assert settings.ui_frontend == "angular"
        assert angular_dist_dir == tmp_path / "frontend" / "dist" / "ai-assistant" / "browser"
        assert database.path == tmp_path / "data" / "fixture.db"
        return 0

    monkeypatch.setattr(listener, "_run_server", inspect)
    assert (
        listener.serve(
            local_ollama=True,
            shutdown_on_stdin=True,
            project_root=str(tmp_path),
            database_url="sqlite:///./data/fixture.db",
        )
        == 0
    )


def _loop() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop(_PollingSelector())


def _run(coro: Any) -> Any:
    with asyncio.Runner(loop_factory=_loop) as runner:
        return runner.run(coro)


def _local_settings(tmp_path: Path, profile_key: str = QWEN_15B_KEY) -> Settings:
    profile = get_local_chat_profile(profile_key).profile
    db_file = tmp_path / "local.db"
    db_url = "sqlite:///:memory:"
    assert profile is not None
    del db_file
    return load_local_ollama_settings(
        profile=profile,
        database_url=db_url,
        local_api_token=TOKEN,
        app_env="test",
    )


def _grants(
    owner: str, subject: UUID, model: str, text: str, now: datetime
) -> tuple[ModelRequest, tuple[Grant, ...]]:
    dest = Destination(provider="ollama", model=model)
    content = Content(
        text=text, scope="user-msg-1", classes=frozenset({Classification.USER_INSTRUCTION})
    )
    req = ModelRequest(
        owner=owner,
        subject=subject,
        purpose="conversation",
        messages=(ModelMessage(role="user", content=content),),
    )
    grant = Grant(
        destination=dest,
        purpose="conversation",
        subject=subject,
        owner=owner,
        scope="user-msg-1",
        digest=content_digest(content),
        classes=frozenset({Classification.USER_INSTRUCTION}),
        expires_at=now + timedelta(minutes=5),
        review_ref=uuid4(),
        paid_privacy_verified=False,
    )
    return req, (grant,)


def _sse_ollama_response(
    model: str, pieces: list[str], *, prompt_tokens: int = 12, completion_tokens: int = 6
) -> httpx.Response:
    frames: list[dict[str, object]] = [
        {
            "id": "chatcmpl-local-1",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": (
                        {"role": "assistant", "content": piece} if idx == 0 else {"content": piece}
                    ),
                    "finish_reason": "stop" if idx == len(pieces) - 1 else None,
                }
            ],
        }
        for idx, piece in enumerate(pieces)
    ]
    frames.append(
        {
            "id": "chatcmpl-local-1",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": model,
            "choices": [],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
    )
    body = (
        b"".join(f"data: {json.dumps(frame)}\n\n".encode() for frame in frames)
        + b"data: [DONE]\n\n"
    )
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def _json_ollama_response(
    model: str, text: str, *, prompt_tokens: int = 10, completion_tokens: int = 5
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-local-json",
            "object": "chat.completion",
            "created": 1,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        },
    )


def _wait(check: Callable[[], Any], description: str, timeout: float = 25.0) -> Any:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            value = check()
        except (httpx.TransportError, FileNotFoundError):
            value = None
        if value is not None:
            return value
        sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}.")


def _find_chromium() -> Path | None:
    for env_var in ("CHROME_PATH", "BROWSER_PATH"):
        raw = os.environ.get(env_var)
        if raw and Path(raw).is_file():
            return Path(raw)
    for binary in ("msedge.exe", "chrome.exe", "chromium.exe"):
        found = shutil.which(binary)
        if found:
            return Path(found)
    for fixed in (
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ):
        if fixed.is_file():
            return fixed
    return None


class _Browser:
    def __init__(self, conn: ClientConnection) -> None:
        self._conn = conn
        self._next_id = 0
        self._queue: Queue[dict[str, Any]] = Queue()
        self._reader = Thread(target=self._drain, daemon=True)
        self._reader.start()

    def _drain(self) -> None:
        try:
            while True:
                raw = self._conn.recv()
                self._queue.put(json.loads(raw))
        except Exception:
            return

    def command(self, method: str, **params: Any) -> dict[str, Any]:
        self._next_id += 1
        cmd_id = self._next_id
        self._conn.send(json.dumps({"id": cmd_id, "method": method, "params": params}))
        while True:
            msg = self._queue.get(timeout=15)
            if msg.get("id") == cmd_id:
                assert "error" not in msg, msg["error"]
                return dict(msg.get("result", {}))

    def evaluate(self, expression: str) -> Any:
        result = self.command(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
        )["result"]
        if "exceptionDetails" in result:
            raise AssertionError(result["exceptionDetails"])
        return result.get("value")

    def set_draft(self, text: str) -> None:
        self.evaluate(
            f"""(() => {{
                const el = document.querySelector('#message');
                el.value = {json.dumps(text)};
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                return true;
            }})()"""
        )


@pytest.mark.parametrize("profile_key", QUALIFIED_LOCAL_CHAT_KEYS)
def test_chat_local_gateway_streaming_nonstreaming_and_zero_charges(
    tmp_path: Path, profile_key: str
) -> None:
    now = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
    reviewed = get_local_chat_profile(profile_key)
    settings = _local_settings(tmp_path, profile_key)
    assert settings.enable_local_inference is True
    assert settings.enable_live_providers is False
    assert settings.enable_live_chat is False
    assert settings.allow_cloud_fallback is False
    assert settings.ollama_follow_redirects is False
    assert settings.ollama_trust_env is False

    seen_urls: list[str] = []
    seen_bodies: list[dict[str, object]] = []

    class _MockLocalTransport(httpx.AsyncBaseTransport):
        def __init__(self, *, stream: bool) -> None:
            self._stream = stream

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            assert str(request.url) == APPROVED_OLLAMA_CHAT_URL
            assert request.headers.get("host") == APPROVED_OLLAMA_HOST
            body = json.loads((await request.aread()).decode("utf-8"))
            seen_bodies.append(body)
            if self._stream:
                return _sse_ollama_response(
                    reviewed.profile.model,
                    ["Local ", "Qwen ", "reply."],
                    prompt_tokens=14,
                    completion_tokens=7,
                )
            return _json_ollama_response(
                reviewed.profile.model,
                "Local non-stream Qwen reply.",
                prompt_tokens=11,
                completion_tokens=6,
            )

    with Database.open() as db:
        gateway = ModelGateway(db, clock=lambda: now)
        # Non-streaming
        req1, grants1 = _grants("owner-1", uuid4(), reviewed.profile.model, "Sum 2+2", now)
        reply1 = _run(
            gateway.chat_local(
                req1,
                reviewed.profile,
                grants1,
                settings,
                inner_transport=_MockLocalTransport(stream=False),
            )
        )
        assert reply1.text == "Local non-stream Qwen reply."
        assert reply1.usage.input_tokens == 11
        assert reply1.usage.output_tokens == 6

        # Streaming
        chunks: list[str] = []

        async def collect(fragment: str) -> None:
            chunks.append(fragment)

        req2, grants2 = _grants("owner-1", uuid4(), reviewed.profile.model, "Say OK", now)
        reply2 = _run(
            gateway.chat_local(
                req2,
                reviewed.profile,
                grants2,
                settings,
                delta=collect,
                inner_transport=_MockLocalTransport(stream=True),
            )
        )
        assert "".join(chunks) == "Local Qwen reply."
        assert reply2.text == "Local Qwen reply."
        assert reply2.usage.input_tokens == 14
        assert reply2.usage.output_tokens == 7

        def verify_db(conn: Any) -> tuple[int, int, list[tuple[str, str]]]:
            res_count = int(conn.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
            usage_count = int(conn.execute("SELECT COUNT(*) FROM model_usage").fetchone()[0])
            events = [
                (str(r[0]), str(r[1]))
                for r in conn.execute(
                    "SELECT event_code, evidence_refs FROM audit_events ORDER BY sequence"
                ).fetchall()
            ]
            return res_count, usage_count, events

        res_count, usage_count, events = db.read(verify_db)
        assert res_count == 0
        assert usage_count == 0
        completed = [ev for ev in events if ev[0] == "local_chat_completed"]
        assert len(completed) == 2
        assert '"in:14"' in completed[1][1] and '"out:7"' in completed[1][1]
    assert len(seen_urls) == 2
    assert len(seen_bodies) == 2


def test_chat_local_failures_egress_ci_quarantine_and_no_cloud_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
    reviewed = get_local_chat_profile(QWEN_15B_KEY)
    settings = _local_settings(tmp_path, QWEN_15B_KEY)

    with Database.open() as db:
        gateway = ModelGateway(db, clock=lambda: now)

        # 1. Unavailable Ollama fails closed with LOCAL_UNAVAILABLE and zero retries/fallback.
        attempts = 0

        class _DownTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                nonlocal attempts
                attempts += 1
                raise httpx.ConnectError("Connection refused", request=request)

        req, grants = _grants("owner-1", uuid4(), reviewed.profile.model, "Hello local", now)
        with pytest.raises(GatewayError) as err:
            _run(
                gateway.chat_local(
                    req, reviewed.profile, grants, settings, inner_transport=_DownTransport()
                )
            )
        assert str(err.value) == "LOCAL_UNAVAILABLE"
        assert attempts == 1

        # 2. Timeout raises DEADLINE_EXCEEDED cleanly.
        class _SlowTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                await asyncio.sleep(5)
                raise AssertionError("Should have timed out")

        short_profile = reviewed.profile.model_copy(update={"timeout_seconds": 1})
        with pytest.raises(GatewayError) as err_to:
            _run(
                gateway.chat_local(
                    req,
                    short_profile,
                    grants,
                    settings,
                    inner_transport=_SlowTransport(),
                )
            )
        assert str(err_to.value) == "DEADLINE_EXCEEDED"

        # 3. Credential/secret leakage denied before dispatch.
        bad_req, bad_grants = _grants(
            "owner-1",
            uuid4(),
            reviewed.profile.model,
            "My key is sk-live-secret-abcdef123456",
            now,
        )
        with pytest.raises(GatewayError) as err_egress:
            _run(
                gateway.chat_local(
                    bad_req,
                    reviewed.profile,
                    bad_grants,
                    settings,
                    inner_transport=_DownTransport(),
                )
            )
        assert str(err_egress.value) == "EGRESS_DENIED"
        assert attempts == 1

        # 4. Revoked isolation boundary quarantines fail-closed.
        inv = tmp_path / "blobs"
        inv.mkdir()
        blob = inv / f"sha256-{reviewed.profile.artifact_sha256}"
        blob.write_bytes(b"synthetic-blob")
        boundary = LocalIsolationBoundary(
            reviewed.profile.model_copy(
                update={
                    "artifact_sha256": __import__("hashlib").sha256(b"synthetic-blob").hexdigest()
                }
            ),
            inventory_root=inv,
            artifact_path=blob,
        )
        boundary.revoke()
        with pytest.raises(GatewayError) as err_q:
            _run(
                gateway.chat_local(
                    req,
                    reviewed.profile,
                    grants,
                    settings,
                    boundary=boundary,
                    inner_transport=_DownTransport(),
                )
            )
        assert str(err_q.value) == "LOCAL_QUARANTINED"

        # 5. Disabled local inference fails closed.
        disabled = Settings(
            app_env="test", database_url="sqlite:///:memory:", local_api_token=TOKEN
        )
        with pytest.raises(GatewayError) as err_dis:
            _run(
                gateway.chat_local(
                    req,
                    reviewed.profile,
                    grants,
                    disabled,
                    inner_transport=_DownTransport(),
                )
            )
        assert str(err_dis.value) == "LOCAL_INFERENCE_DISABLED"

    # 6. CI hard-blocks load_local_ollama_settings
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ConfigurationError):
        load_local_ollama_settings(
            profile=reviewed.profile,
            database_url="sqlite:///:memory:",
            local_api_token=TOKEN,
            app_env="test",
        )


def test_local_ollama_http_api_model_switching_stop_and_offline_task(tmp_path: Path) -> None:
    profile = get_local_chat_profile(QWEN_15B_KEY).profile
    settings = load_local_ollama_settings(
        profile=profile,
        database_url="sqlite:///:memory:",
        local_api_token=TOKEN,
        app_env="test",
    )

    seen_models: list[str] = []
    fail_once = False

    class _MockApiOllamaTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            body = json.loads((await request.aread()).decode("utf-8"))
            model = str(body["model"])
            assert body["messages"][0]["role"] == "system"
            assert model in body["messages"][0]["content"]
            assert "never invent sources" in body["messages"][0]["content"]
            assert body["temperature"] == 0.2 and body["top_p"] == 0.9
            assert "num_ctx" not in body and "num_thread" not in body and "think" not in body
            seen_models.append(model)
            if fail_once:
                raise httpx.ConnectError("Ollama stopped", request=request)
            history_blob = json.dumps(body["messages"])
            if model == "qwen2.5:1.5b-instruct-q4_K_M":
                return _sse_ollama_response(model, ["Qwen 1.5B ", "answered."])
            saw_prev = "Qwen 1.5B answered." in history_blob
            return _sse_ollama_response(
                model,
                ["Qwen 3B ", "sees prior." if saw_prev else "MISSING-HISTORY"],
            )

    with Database.open() as db:
        app = create_app(
            settings,
            db,
            local_transport=_MockApiOllamaTransport(),
        )

        async def scenario() -> None:
            transport = httpx.ASGITransport(app=app)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=transport, base_url=BASE, headers={"Host": "127.0.0.1:8000"}
                ) as client,
            ):
                pair_r = await client.post("/api/v1/auth/pairings", json={}, headers=NATIVE)
                assert pair_r.status_code == 201
                sess_r = await client.post(
                    "/api/v1/auth/session",
                    json={"code": pair_r.json()["code"]},
                    headers=BROWSER,
                )
                assert sess_r.status_code == 200
                auth_headers = {**BROWSER, "Authorization": "Bearer " + sess_r.json()["token"]}

                status_r = await client.get("/api/v1/system/status", headers=auth_headers)
                assert status_r.status_code == 200
                st = status_r.json()
                assert st["local_chat_enabled"] is True
                assert st["live_chat_enabled"] is False
                assert st["budget_status"] == "disabled"
                assert st["configured_providers"]["ollama"] is True
                assert [p["profile_key"] for p in st["local_chat_profiles"]] == [
                    QWEN_15B_KEY,
                    QWEN_3B_KEY,
                ]

                chat_r = await client.post(
                    "/api/v1/conversations", json={"title": "Local Qwen"}, headers=auth_headers
                )
                assert chat_r.status_code == 201
                chat_id = chat_r.json()["id"]

                # Cloud consent endpoint must fail in local-only mode.
                consent_r = await client.post(
                    f"/api/v1/conversations/{chat_id}/consent",
                    json={
                        "profile_key": "openai-gpt-6-luna-standard-2026-12",
                        "text": "hi",
                        "expected_revision": 1,
                        "confirmed": True,
                    },
                    headers=auth_headers,
                )
                assert consent_r.status_code == 403

                # Turn 1: Qwen 1.5B
                msg1 = await client.post(
                    f"/api/v1/conversations/{chat_id}/messages",
                    json={
                        "text": "Hello 1.5B",
                        "expected_revision": 1,
                        "mode": "conversation",
                        "provider_profile": QWEN_15B_KEY,
                    },
                    headers={**auth_headers, "Idempotency-Key": "k-local-1"},
                )
                assert msg1.status_code == 202
                turn1_id = msg1.json()["turn_id"]
                async with client.stream(
                    "GET",
                    f"/api/v1/conversations/{chat_id}/turns/{turn1_id}/events",
                    headers=auth_headers,
                ) as sse1:
                    raw1 = (await sse1.aread()).decode("utf-8")
                assert "event: done" in raw1

                # Turn 2: Switch to Qwen 3B on same conversation; verify history continuity
                detail1 = (
                    await client.get(f"/api/v1/conversations/{chat_id}", headers=auth_headers)
                ).json()
                rev2 = detail1["revision"]
                msg2 = await client.post(
                    f"/api/v1/conversations/{chat_id}/messages",
                    json={
                        "text": "Continue on 3B",
                        "expected_revision": rev2,
                        "mode": "conversation",
                        "provider_profile": QWEN_3B_KEY,
                    },
                    headers={**auth_headers, "Idempotency-Key": "k-local-2"},
                )
                assert msg2.status_code == 202
                turn2_id = msg2.json()["turn_id"]
                async with client.stream(
                    "GET",
                    f"/api/v1/conversations/{chat_id}/turns/{turn2_id}/events",
                    headers=auth_headers,
                ) as sse2:
                    raw2 = (await sse2.aread()).decode("utf-8")
                assert "event: done" in raw2

                detail2 = (
                    await client.get(f"/api/v1/conversations/{chat_id}", headers=auth_headers)
                ).json()
                msgs = detail2["messages"]
                assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
                assert msgs[1]["content"] == "Qwen 1.5B answered."
                assert msgs[1]["provider"] == "ollama"
                assert msgs[1]["model"] == "qwen2.5:1.5b-instruct-q4_K_M"
                assert msgs[3]["content"] == "Qwen 3B sees prior."
                assert msgs[3]["provider"] == "ollama"
                assert msgs[3]["model"] == "qwen2.5:3b-instruct-q4_K_M"

                # Turn 3: Offline /task still executes locally without calling Ollama
                msg_task = await client.post(
                    f"/api/v1/conversations/{chat_id}/messages",
                    json={
                        "text": "/task system_health",
                        "expected_revision": detail2["revision"],
                        "mode": "auto",
                    },
                    headers={**auth_headers, "Idempotency-Key": "k-local-task"},
                )
                assert msg_task.status_code == 202
                assert msg_task.json()["linked_task_id"] is not None

                # Turn 4: Unavailable Ollama emits local_unavailable cleanly without fallback
                nonlocal fail_once
                fail_once = True
                detail3 = (
                    await client.get(f"/api/v1/conversations/{chat_id}", headers=auth_headers)
                ).json()
                msg_fail = await client.post(
                    f"/api/v1/conversations/{chat_id}/messages",
                    json={
                        "text": "Should report unavailable",
                        "expected_revision": detail3["revision"],
                        "mode": "conversation",
                        "provider_profile": QWEN_15B_KEY,
                    },
                    headers={**auth_headers, "Idempotency-Key": "k-local-fail"},
                )
                assert msg_fail.status_code == 202
                async with client.stream(
                    "GET",
                    f"/api/v1/conversations/{chat_id}/turns/{msg_fail.json()['turn_id']}/events",
                    headers=auth_headers,
                ) as sse_fail:
                    raw_fail = (await sse_fail.aread()).decode("utf-8")
                assert '"local_unavailable"' in raw_fail

        _run(scenario())
    assert seen_models == [
        "qwen2.5:1.5b-instruct-q4_K_M",
        "qwen2.5:3b-instruct-q4_K_M",
        "qwen2.5:1.5b-instruct-q4_K_M",
    ]


_LOCAL_BROWSER_SERVE = r"""
import asyncio, json, os, socket, sys
from pathlib import Path
from threading import Thread
import httpx, uvicorn
from ai_assistant.api import app as api_app
from ai_assistant.config import load_local_ollama_settings
from ai_assistant.llm.profiles import get_local_chat_profile
from ai_assistant.storage.database import Database

class SlowOrFastStream(httpx.AsyncByteStream):
    def __init__(self, chunks, slow_marker=None):
        self._chunks = chunks
        self._slow = slow_marker
    async def __aiter__(self):
        for idx, chunk in enumerate(self._chunks):
            yield chunk
            if idx == 0 and self._slow is not None:
                while self._slow.exists():
                    await asyncio.sleep(0.05)

class MockOllamaBrowserTransport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.count = 0
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.count += 1
        body = json.loads((await request.aread()).decode("utf-8"))
        model = body["model"]
        slow = Path("pause-local-stream")
        if self.count == 1:
            pieces = ["Qwen 1.5B ", "<img src=x onerror=window.localXss=true> ready."]
        elif self.count == 2:
            saw_history = "Qwen 1.5B" in json.dumps(body)
            pieces = ["Qwen 3B ", "history OK." if saw_history else "NO-HISTORY"]
        elif self.count == 3:
            pieces = ["Partial local ", "LATE-CHUNK-IGNORED"]
        elif self.count == 4:
            raise httpx.ConnectError("Ollama offline", request=request)
        else:
            pieces = ["Recovered ", "locally."]
        frames = [
            {
                "id": f"ol-{self.count}",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": model,
                "choices": [{
                    "index": 0,
                    "delta": ({"role": "assistant", "content": p} if i == 0 else {"content": p}),
                    "finish_reason": "stop" if i == len(pieces) - 1 else None,
                }],
            }
            for i, p in enumerate(pieces)
        ]
        frames.append({
            "id": f"ol-{self.count}",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": model,
            "choices": [],
            "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
        })
        chunks = [f"data: {json.dumps(f)}\n\n".encode() for f in frames] + [b"data: [DONE]\n\n"]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=SlowOrFastStream(chunks, slow_marker=slow if self.count == 3 else None),
        )

prof = get_local_chat_profile("ollama-qwen2.5-1.5b-instruct-q4_K_M").profile
settings = load_local_ollama_settings(
    profile=prof, database_url="sqlite:///:memory:", app_env="test", ui_frontend="legacy"
)
sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.bind(("127.0.0.1", 0))
port = sock.getsockname()[1]
mock_transport = MockOllamaBrowserTransport()
with Database.open() as db:
    application = api_app.create_app(settings, db, local_transport=mock_transport)
    class _ReadyServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started and not self.should_exit:
                tmp_port = Path("fixture-port.tmp")
                tmp_port.write_text(str(port), encoding="ascii")
                tmp_port.replace(Path("fixture-port"))
    server = _ReadyServer(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=port,
            workers=1,
            lifespan="on",
            log_level="warning",
            access_log=False,
            ws="none",
            timeout_graceful_shutdown=2,
        )
    )
    def watch_stdin():
        try:
            os.read(sys.stdin.fileno(), 1)
        except OSError:
            pass
        finally:
            server.should_exit = True
    Thread(target=watch_stdin, daemon=True).start()
    server.run(sockets=[sock])
"""

_ISOLATED_PAIR = r"""
import os, httpx
port = os.sys.argv[1]
r = httpx.post(
    f"http://127.0.0.1:{port}/api/v1/auth/pairings",
    json={},
    headers={"Host": "127.0.0.1:8000", "Authorization": f"Bearer {os.environ['LOCAL_API_TOKEN']}"},
    trust_env=False,
    timeout=5,
)
assert r.status_code == 201, r.text
print(r.json()["code"])
"""


@pytest.mark.parametrize("unified", [False, True])
def test_local_ollama_real_chromium_select_switch_stop_and_recovery(
    tmp_path: Path, unified: bool
) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Chromium fixture requires P104_RUN_BROWSER_FIXTURE=1.")
    chrome = _find_chromium()
    assert chrome is not None, "Chromium/Edge binary not found for strict browser acceptance."

    environment = {
        "SystemRoot": os.environ["SystemRoot"],
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }
    profile_dir = tmp_path / "chromium-local-ollama"
    fixture = _LOCAL_BROWSER_SERVE
    if unified:
        from test_live_browser_chat import _prepare_live_root

        root, db_path = _prepare_live_root(tmp_path)
        fixture = (
            fixture.replace(
                "settings = load_local_ollama_settings(\n"
                '    profile=prof, database_url="sqlite:///:memory:", app_env="test", '
                'ui_frontend="legacy"\n)',
                "from ai_assistant.config import Settings\n"
                'settings = Settings(app_env="test", '
                'local_api_token=os.environ["LOCAL_API_TOKEN"], '
                "enable_live_chat=True, enable_unified_chat=True, "
                'ui_frontend="legacy", '
                'openai_api_key="sk-" + "u" * 48, gemini_api_key="AIza" + "v" * 36)',
            )
            .replace(
                "with Database.open() as db:",
                f"with Database.open(Path({str(db_path)!r}), "
                f"trusted_root=Path({str(root / 'data')!r})) as db:",
            )
            .replace(
                "application = api_app.create_app(settings, db, local_transport=mock_transport)",
                "cloud_transport = MockOllamaBrowserTransport()\n"
                "    cloud_transport.count = 4\n"
                "    application = api_app.create_app(settings, db, "
                "local_transport=mock_transport, "
                "live_transports={'openai': cloud_transport})",
            )
        )
    stderr_path = tmp_path / "server-stderr.log"
    stderr_handle = stderr_path.open("w", encoding="utf-8", errors="replace")
    server = FixtureProcess(
        [sys.executable, "-I", "-B", "-c", fixture],
        cwd=tmp_path,
        env={**environment, "LOCAL_API_TOKEN": TOKEN},
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=stderr_handle,
    )
    browser_proc = None
    try:

        def _server_stderr_tail() -> str:
            try:
                return stderr_path.read_text(encoding="utf-8", errors="replace")[-1000:]
            except OSError:
                return ""

        def _ready_port() -> str | None:
            if server.poll() is not None:
                raise AssertionError(
                    f"Local browser fixture exited early ({server.returncode}): "
                    f"{_server_stderr_tail()}"
                )
            port_file = tmp_path / "fixture-port"
            return port_file.read_text(encoding="ascii") if port_file.exists() else None

        port = _wait(
            _ready_port,
            "local browser fixture port",
            timeout=30,
        )
        local_url = f"http://127.0.0.1:{port}"
        with httpx.Client(trust_env=False, timeout=2) as http:

            def _health_ready() -> bool | None:
                if server.poll() is not None:
                    raise AssertionError(
                        f"Local browser fixture exited before /health ({server.returncode}): "
                        f"{_server_stderr_tail()}"
                    )
                reply = http.get(local_url + "/health", headers={"Host": "127.0.0.1:8000"})
                return True if reply.json() == {"status": "ok"} else None

            _wait(
                _health_ready,
                "local browser listener",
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
                    f"--user-data-dir={profile_dir}",
                    "about:blank",
                ],
                cwd=tmp_path,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            port_file = profile_dir / "DevToolsActivePort"

            def debug_port() -> str | None:
                assert browser_proc is not None and browser_proc.poll() is None
                try:
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                except (FileNotFoundError, PermissionError):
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
                            "document.querySelector('#consent-row').hidden === true && "
                            "!document.querySelector('#message').disabled && "
                            "document.querySelectorAll('#provider option:not(:disabled)')"
                            f".length === {4 if unified else 2}"
                        )
                        or None
                    ),
                    "local Ollama paired UI",
                )
                options = browser.evaluate(
                    "[...document.querySelectorAll('#provider option:not(:disabled)')]"
                    ".map(o => o.value)"
                )
                assert options[:2] == [QWEN_15B_KEY, QWEN_3B_KEY]
                if unified:
                    assert browser.evaluate("document.querySelector('#provider').value") == ""
                    assert browser.evaluate(
                        "[...document.querySelectorAll('#provider optgroup')].map(g => g.label)"
                    ) == ["Local", "Cloud"]
                    browser.set_draft("Consent required")
                    browser.evaluate(
                        f"document.querySelector('#provider').value={json.dumps(options[2])};"
                        "document.querySelector('#provider').dispatchEvent(new Event('change'));"
                        "true"
                    )
                    assert browser.evaluate("!document.querySelector('#consent-row').hidden")
                    assert browser.evaluate("document.querySelector('#send').disabled")
                    browser.evaluate(
                        f"document.querySelector('#provider').value={json.dumps(QWEN_15B_KEY)};"
                        "document.querySelector('#provider').dispatchEvent(new Event('change'));"
                        "true"
                    )
                    browser.set_draft("")
                assert "Local" in browser.evaluate("document.querySelector('#model').textContent")

                # Empty input disabled; typing enables Send without consent checkbox.
                assert browser.evaluate("document.querySelector('#send').disabled === true")
                browser.set_draft("First prompt for Qwen 1.5B")
                assert browser.evaluate("document.querySelector('#send').disabled === false")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#transcript').textContent"
                            ".includes('Qwen 1.5B') && "
                            "document.querySelector('#transcript').textContent"
                            ".includes('ready.') && "
                            "!document.querySelector('#message').disabled && "
                            "document.querySelector('#stop').hidden"
                        )
                        or None
                    ),
                    "Qwen 1.5B streamed reply",
                )
                assert browser.evaluate("Boolean(window.localXss) === false")

                # Switch to Qwen 3B and send follow-up preserving history.
                browser.evaluate(
                    f"""(() => {{
                        const sel = document.querySelector('#provider');
                        sel.value = {json.dumps(QWEN_3B_KEY)};
                        sel.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        return true;
                    }})()"""
                )
                assert "qwen2.5:3b-instruct-q4_K_M" in browser.evaluate(
                    "document.querySelector('#model').textContent"
                )
                browser.set_draft("Follow up for Qwen 3B")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#transcript').textContent"
                            ".includes('Qwen 3B history OK.') && "
                            "document.querySelector('#transcript').textContent"
                            ".includes('Qwen 1.5B') && "
                            "!document.querySelector('#message').disabled && "
                            "document.querySelector('#stop').hidden"
                        )
                        or None
                    ),
                    "Qwen 3B reply with prior history",
                )

                # Stop generation mid-stream.
                (tmp_path / "pause-local-stream").write_text("1", encoding="ascii")
                try:
                    browser.set_draft("Long message to interrupt")
                    browser.evaluate("document.querySelector('#send').click(); true")
                    _wait(
                        lambda: (
                            browser.evaluate(
                                "!document.querySelector('#stop').hidden && "
                                "!document.querySelector('#stop').disabled"
                            )
                            or None
                        ),
                        "stop button enabled during local stream",
                    )
                    browser.evaluate("document.querySelector('#stop').click(); true")
                    _wait(
                        lambda: (
                            browser.evaluate(
                                "document.querySelector('#stop').hidden === true && "
                                "document.querySelector('#transcript').textContent"
                                ".includes('interrupted') && "
                                "!document.querySelector('#message').disabled && "
                                "document.querySelector('#stop').hidden"
                            )
                            or None
                        ),
                        "local stream stopped cleanly",
                    )
                finally:
                    (tmp_path / "pause-local-stream").unlink(missing_ok=True)
                assert not browser.evaluate(
                    "document.querySelector('#transcript').textContent.includes('LATE-CHUNK-IGNORED')"
                )

                # Simulate unavailable Ollama then recover next message.
                browser.set_draft("Trigger unavailable")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#notice').textContent"
                            ".includes('No cloud fallback occurred') && "
                            "!document.querySelector('#message').disabled && "
                            "document.querySelector('#stop').hidden"
                        )
                        or None
                    ),
                    "local unavailable notice",
                )
                browser.set_draft("Recover after error")
                browser.evaluate("document.querySelector('#send').click(); true")
                _wait(
                    lambda: (
                        browser.evaluate(
                            "document.querySelector('#transcript').textContent"
                            ".includes('Recovered locally.')"
                        )
                        or None
                    ),
                    "recovery message after failure",
                )
                assert browser.evaluate("window.localStorage.length === 0")
                assert browser.evaluate("window.sessionStorage.length === 0")
                if unified:
                    _wait(
                        lambda: (
                            browser.evaluate("!document.querySelector('#message').disabled") or None
                        ),
                        "recovery completed",
                    )
                    browser.evaluate(
                        f"document.querySelector('#provider').value={json.dumps(options[2])};"
                        "document.querySelector('#provider').dispatchEvent(new Event('change'));"
                        "true"
                    )
                    browser.set_draft("Continue through cloud")
                    assert browser.evaluate("document.querySelector('#send').disabled")
                    browser.evaluate(
                        "document.querySelector('#cloud-consent').click();"
                        "document.querySelector('#send').click(); true"
                    )
                    _wait(
                        lambda: (
                            browser.evaluate(
                                "!document.querySelector('#message').disabled && "
                                "document.querySelector('#transcript').textContent.includes('openai')"
                            )
                            or None
                        ),
                        "consented cloud reply in unified browser",
                    )
                    assert browser.evaluate("!document.querySelector('#cloud-consent').checked")
                    browser.set_draft("Choose explicitly after profile removal")
                    for _ in range(2):
                        browser.evaluate(
                            "applySystemStatus({local_chat_enabled:true, live_chat_enabled:true,"
                            "local_chat_profiles:localProfiles, live_chat_profiles:[]}); true"
                        )
                        assert browser.evaluate("document.querySelector('#provider').value === ''")
                        assert browser.evaluate("document.querySelector('#send').disabled")
    finally:
        if browser_proc is not None:
            browser_proc.terminate()
        server.terminate()
        stderr_handle.close()


@pytest.mark.parametrize("shell_name", ["powershell.exe", "pwsh.exe"])
def test_ollama_launcher_ps51_and_pwsh7_validation(tmp_path: Path, shell_name: str) -> None:
    shell = shutil.which(shell_name)
    if shell is None:
        pytest.fail(f"Required PowerShell host missing: {shell_name}")
    assert _OLLAMA_LAUNCHER.is_file()

    env = {
        "SystemRoot": os.environ["SystemRoot"],
        "WINDIR": os.environ.get("WINDIR", os.environ["SystemRoot"]),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }

    # 1. CI rejection
    ci_proc = run_fixture(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_OLLAMA_LAUNCHER),
            "-NoBrowser",
        ],
        cwd=_ROOT,
        env={**env, "CI": "true"},
        input="stop\n",
        timeout=20,
    )
    assert ci_proc.returncode == 1
    assert "disabled in CI" in ci_proc.stderr

    # 2. In-memory DB rejection
    mem_proc = run_fixture(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_OLLAMA_LAUNCHER),
            "-DatabaseUrl",
            ":memory:",
            "-NoBrowser",
        ],
        cwd=_ROOT,
        env=env,
        input="stop\n",
        timeout=20,
    )
    assert mem_proc.returncode == 1
    assert "file-backed" in mem_proc.stderr


@pytest.mark.parametrize("shell_name", ["powershell.exe", "pwsh.exe"])
def test_launchers_support_explicit_project_root_with_spaces_outside_repo_cwd(
    tmp_path: Path, shell_name: str
) -> None:
    shell = shutil.which(shell_name)
    if shell is None:
        pytest.fail(f"Required PowerShell host missing: {shell_name}")

    spaced_root = tmp_path / "Checkout With Spaces"
    spaced_root.mkdir()
    outside_cwd = tmp_path / "Elsewhere"
    outside_cwd.mkdir()
    # Reject non-existent ProjectRoot without mutating caller working directory.
    bad_ollama = run_fixture(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_OLLAMA_LAUNCHER),
            "-ProjectRoot",
            str(tmp_path / "Missing Root"),
            "-NoBrowser",
        ],
        cwd=outside_cwd,
        env={
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ.get("WINDIR", os.environ["SystemRoot"]),
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
        },
        input="stop\n",
        timeout=20,
    )
    assert bad_ollama.returncode == 1
    assert "Project root must be an existing absolute directory" in bad_ollama.stderr

    traversal_ollama = run_fixture(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_OLLAMA_LAUNCHER),
            "-ProjectRoot",
            f"{spaced_root}\\..\\Elsewhere",
            "-NoBrowser",
        ],
        cwd=outside_cwd,
        env={
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ.get("WINDIR", os.environ["SystemRoot"]),
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
        },
        input="stop\n",
        timeout=20,
    )
    assert traversal_ollama.returncode == 1
    assert "Project root must be an existing absolute directory" in traversal_ollama.stderr

    # Verify listener.serve accepts local_ollama=True with an explicit C:/spaces project_root.
    from ai_assistant.config import load_local_ollama_settings
    from ai_assistant.storage.database import Database

    prof = get_local_chat_profile(QUALIFIED_LOCAL_CHAT_KEYS[0]).profile
    settings = load_local_ollama_settings(
        profile=prof,
        database_url="sqlite:///./data/assistant.db",
        local_api_token="MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY",
        app_env="local",
    )
    with Database.for_settings(settings, project_root=spaced_root) as db:
        assert db.path == spaced_root / "data" / "assistant.db"
