"""Integration tests for DirectRuntimeBridge + ModelGateway.chat_direct + FastAPI UI flow."""

from __future__ import annotations

import json
from base64 import urlsafe_b64encode
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_live_browser_chat import _live_settings

from ai_assistant.api.app import create_app
from ai_assistant.config import load_local_direct_settings
from ai_assistant.llm.direct_eval import DirectRunMetrics
from ai_assistant.llm.profiles import DIRECT_EVAL_PROFILE_KEYS, get_direct_chat_profile
from ai_assistant.storage.database import Database

BASE = "http://127.0.0.1:8000"
TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
NATIVE = {"Authorization": "Bearer " + TOKEN}
BROWSER = {
    "Origin": BASE,
    "X-Assistant-Client": "local-chat",
    "Sec-Fetch-Site": "same-origin",
}


class _FakeDirectBridge:
    def __init__(self, *, slow_cancel: Event | None = None) -> None:
        self.closed = False
        self.started = Event()
        self.slow_cancel = slow_cancel
        self._prof = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])

    def available_profiles(self):
        return (self._prof,)

    def run_turn(
        self, profile, owner, payload, cancel, emit, intent, *, max_frames=256, recheck=None
    ):
        assert payload[:4] == b"DW1B"
        intent("a" * 64, "b" * 64)
        emit("Direct ")
        self.started.set()
        if self.slow_cancel is not None:
            deadline = monotonic() + 5.0
            while not cancel.is_set() and monotonic() < deadline:
                sleep(0.02)
            self.slow_cancel.set()
            from ai_assistant.llm.contracts import GatewayError

            raise GatewayError("DIRECT_REVOKED")
        emit("LPAC reply.")
        return DirectRunMetrics(
            model_tag=profile.profile.model,
            worker_sha256="a" * 64,
            model_sha256="b" * 64,
            lpac_sid="S-1-15-2-1",
            loaded_modules={},
            ttft_ms=10.0,
            total_ms=20.0,
            tokens_generated=2,
            tokens_per_sec=100.0,
            peak_working_set_mib=64.0,
            cpu_user_ms=5.0,
            cpu_kernel_ms=1.0,
            free_ram_before_mib=2000.0,
            free_ram_after_mib=1990.0,
        )

    def close(self) -> None:
        self.closed = True


def _pair_session(client: TestClient) -> dict[str, str]:
    pair_r = client.post("/api/v1/auth/pairings", json={}, headers=NATIVE)
    assert pair_r.status_code == 201
    sess_r = client.post(
        "/api/v1/auth/session",
        json={"code": pair_r.json()["code"]},
        headers=BROWSER,
    )
    assert sess_r.status_code == 200
    return {**BROWSER, "Authorization": "Bearer " + sess_r.json()["token"]}


@pytest.mark.parametrize("cloud", [None, False, True])
def test_direct_chat_app_status_streaming_and_persistence(tmp_path: Path, cloud):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    prof = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    settings = load_local_direct_settings(
        profile=prof.profile,
        database_url="sqlite:///./data/direct.db",
        local_api_token=TOKEN,
    )
    if cloud is not None:
        settings = _live_settings(unified_chat=True, enable_live_chat=cloud)
    bridge = _FakeDirectBridge()
    with Database.for_settings(settings, project_root=tmp_path) as db:
        app = create_app(settings, db, direct_runtime=bridge)  # type: ignore[arg-type]
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            status_r = client.get("/api/v1/system/status", headers=headers)
            assert status_r.status_code == 200
            st = status_r.json()
            assert st["configured_providers"]["direct"] is True
            assert st["local_chat_enabled"] is True
            assert st["live_chat_enabled"] is bool(cloud)
            assert {p["provider"] for p in st["live_chat_profiles"]} == (
                {"openai", "gemini"} if cloud else set()
            )
            assert st["explicit_model_selection"] is (cloud is not None)
            assert st["local_chat_profiles"][0]["provider"] == "direct"
            assert st["local_chat_profiles"][0]["evaluation_only"] is True
            assert any(m["state"] == "evaluation_ready" for m in st["local_models"])

            chat_r = client.post("/api/v1/conversations", json={"title": "Direct"}, headers=headers)
            assert chat_r.status_code == 201
            chat_id = chat_r.json()["id"]

            turn_r = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Hello direct",
                    "expected_revision": 1,
                    "mode": "conversation",
                    "provider_profile": prof.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert turn_r.status_code == 202
            events_path = turn_r.json()["events_path"]

            deltas: list[str] = []
            with client.stream("GET", events_path, headers=headers) as stream_r:
                assert stream_r.status_code == 200
                cur_event = ""
                for line in stream_r.iter_lines():
                    if line.startswith("event: "):
                        cur_event = line.removeprefix("event: ")
                    elif line.startswith("data: "):
                        payload = json.loads(line.removeprefix("data: "))
                        if cur_event == "text_delta":
                            deltas.append(payload["text"])
                        elif cur_event in {"done", "error"}:
                            break
            assert "".join(deltas) == "Direct LPAC reply."

            detail_r = client.get(f"/api/v1/conversations/{chat_id}", headers=headers)
            assert detail_r.status_code == 200
            msgs = detail_r.json()["messages"]
            assert msgs[-1]["role"] == "assistant"
            assert msgs[-1]["content"] == "Direct LPAC reply."
            assert msgs[-1]["provider"] == "direct"
            assert msgs[-1]["model"] == prof.profile.model
    assert bridge.closed is True


def test_direct_chat_app_stop_cancels_active_worker(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    prof = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0])
    settings = load_local_direct_settings(
        profile=prof.profile,
        database_url="sqlite:///./data/direct_stop.db",
        local_api_token=TOKEN,
    )
    cancelled_seen = Event()
    bridge = _FakeDirectBridge(slow_cancel=cancelled_seen)
    with Database.for_settings(settings, project_root=tmp_path) as db:
        app = create_app(settings, db, direct_runtime=bridge)  # type: ignore[arg-type]
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            chat_id = client.post("/api/v1/conversations", json={}, headers=headers).json()["id"]
            turn_r = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={"text": "Stream then stop", "expected_revision": 1, "mode": "conversation"},
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert turn_r.status_code == 202
            turn_id = turn_r.json()["turn_id"]
            assert bridge.started.wait(timeout=3.0)
            stop_r = client.post(
                f"/api/v1/conversations/{chat_id}/stop",
                json={"turn_id": turn_id},
                headers=headers,
            )
            assert stop_r.status_code == 202
            assert cancelled_seen.wait(timeout=3.0)
            assert "interrupted" in client.get(turn_r.json()["events_path"], headers=headers).text
            bridge.slow_cancel = None
            path = f"/api/v1/conversations/{chat_id}"
            for text in ("What is an atom?", "What is RAM?"):
                revision = client.get(path, headers=headers).json()["revision"]
                reply = client.post(
                    path + "/messages",
                    json={"text": text, "expected_revision": revision, "mode": "conversation"},
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                )
                assert reply.status_code == 202
                assert "completed" in client.get(reply.json()["events_path"], headers=headers).text


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("DIRECT_FAILED", "direct_failed"),
        ("DIRECT_CONTEXT_LIMIT", "direct_context_limit"),
        ("LOCAL_ARTIFACT_MISSING", "direct_missing"),
        ("DIRECT_UNQUALIFIED", "direct_unqualified"),
        ("LOCAL_CONTEXT_INVALID", "direct_recovery_failed"),
        ("DEADLINE_EXCEEDED", "direct_timeout"),
        ("DIRECT_REVOKED", "direct_revoked"),
        ("LOCAL_BUSY", "direct_busy"),
    ],
)
def test_direct_status_is_valid_and_provider_specific(failure, expected):
    from ai_assistant.api.events import EventData
    from ai_assistant.api.services import _direct_error_status

    assert EventData(status=_direct_error_status(failure)).status == expected


def test_direct_context_pairs_and_scope():
    from datetime import UTC, datetime

    from ai_assistant.api.services import _direct_history
    from ai_assistant.storage.records import Message

    chat = uuid4()

    def exchange(question, answer):
        turn = uuid4()
        return [
            Message(
                id=uuid4(),
                conversation_id=chat,
                turn_id=turn,
                sequence=i,
                role=role,
                content=content,
                created_at=datetime.now(UTC),
            )
            for i, (role, content) in enumerate([("user", question), ("assistant", answer)], 1)
        ]

    ok = exchange("Choose a color", "Blue")
    orphan = exchange("Abandoned", "partial")
    other = exchange("Read a previous chat", "Unavailable")
    interrupted = orphan[1].model_copy(update={"disposition": "interrupted"})
    assert _direct_history(ok + orphan[:1] + [interrupted] + other, "What color?") == tuple(ok)
    assert not _direct_history(ok, "Summarize another conversation")
    assert _direct_history(ok, "What did I ask in this chat?") == tuple(ok)
    assert not _direct_history([ok[0], orphan[1]], "hello")
    assert _direct_history(exchange("x" * 2800, "y") + ok, "hello") == tuple(ok)
    assert len(_direct_history(sum((exchange("x", "y") for _ in range(18)), []), "z")) == 30


@pytest.mark.parametrize("key", [None, "fixture-only", "bad key"])
def test_unified_rejects_enabled_cloud_without_valid_credentials(key):
    from ai_assistant.config import ConfigurationError

    with pytest.raises(ConfigurationError):
        _live_settings(unified_chat=True, openai_key=key, gemini_key=None)
