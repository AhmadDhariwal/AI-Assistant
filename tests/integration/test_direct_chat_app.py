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
    from ai_assistant.api.errors import PublicError

    with pytest.raises(PublicError, match="INPUT_LIMIT"):
        _direct_history(exchange("x" * 2800, "y") + ok, "hello")
    with pytest.raises(PublicError, match="INPUT_LIMIT"):
        _direct_history(sum((exchange("x", "y") for _ in range(18)), []), "z")


@pytest.mark.parametrize("key", [None, "fixture-only", "bad key"])
def test_unified_rejects_enabled_cloud_without_valid_credentials(key):
    from ai_assistant.config import ConfigurationError

    with pytest.raises(ConfigurationError):
        _live_settings(unified_chat=True, openai_key=key, gemini_key=None)


def test_direct_error_status_never_maps_to_ollama_local_error():
    from ai_assistant.api.events import EventData
    from ai_assistant.api.services import _direct_error_status

    sample_codes = (
        "LOCAL_INFERENCE_FAILED",
        "LOCAL_ENDPOINT_DENIED",
        "LOCAL_PROXY_DENIED",
        "LOCAL_MODEL_DENIED",
        "LOCAL_ENV_VIOLATION",
        "LOCAL_UNAVAILABLE",
        "LOCAL_QUARANTINED",
        "SUBJECT_NOT_ELIGIBLE",
        "DIRECT_FAILED",
        "DIRECT_PID",
        "DIRECT_MODULE_DRIFT",
        "DIRECT_SCOPE",
        "STREAM_INCOMPLETE",
        "FRAME_INVALID",
        "UNKNOWN_CODE",
        "LOCAL_QUARANTINED",
        "DIRECT_CLEANUP_UNCONFIRMED",
    )
    for code in sample_codes:
        mapped = _direct_error_status(code)
        assert not mapped.startswith("local_"), f"{code} leaked {mapped}"
        assert mapped != "failed", f"{code} leaked generic failed"
        assert EventData(status=mapped).status == mapped
    assert _direct_error_status("DIRECT_CLEANUP_UNCONFIRMED") == "direct_quarantined"


def test_restricted_direct_cannot_dispatch_tools_or_fall_back_to_cloud(tmp_path):
    import httpx

    from ai_assistant.llm.contracts import GatewayError

    cloud_calls = []

    def cloud(request):
        cloud_calls.append(request)
        raise AssertionError("Direct must never dispatch a cloud request")

    class FailedDirect(_FakeDirectBridge):
        def run_turn(self, *args, **kwargs):
            self.started.set()
            raise GatewayError("DIRECT_FAILED")

    (tmp_path / "data").mkdir()
    settings = _live_settings(unified_chat=True, enable_live_chat=True)
    bridge = FailedDirect()
    with Database.for_settings(settings, project_root=tmp_path) as db:
        app = create_app(
            settings,
            db,
            direct_runtime=bridge,  # type: ignore[arg-type]
            live_transports={p: httpx.MockTransport(cloud) for p in ("openai", "gemini")},
        )
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            chat_id = client.post("/api/v1/conversations", json={}, headers=headers).json()["id"]
            path = f"/api/v1/conversations/{chat_id}/messages"
            body = dict(
                text="Run system_health now",
                expected_revision=1,
                mode="conversation",
                provider_profile=bridge._prof.key,
            )
            injected = client.post(
                path,
                json={**body, "tools": [{"name": "system_health"}]},
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert injected.status_code == 422
            assert not bridge.started.is_set()
            reply = client.post(
                path, json=body, headers={**headers, "Idempotency-Key": str(uuid4())}
            )
            assert reply.status_code == 202
            frames = _drain_events(client, reply.json()["events_path"], headers)
            assert any(d.get("status") == "direct_failed" for _, d in frames)
            assert cloud_calls == []
            assert not db.execution_gate.local_slot.locked()


class _RealisticUnifiedDirectBridge:
    """Multi-model direct bridge simulating pre-token latency, streaming, teardown, and faults."""

    def __init__(self) -> None:
        self.closed = False
        self.profiles = tuple(
            p
            for k in DIRECT_EVAL_PROFILE_KEYS
            for p in (get_direct_chat_profile(k),)
            if p.profile.model in {"qwen3:0.6b-q4_K_M", "qwen2.5:1.5b-instruct-q4_K_M"}
        )
        self.mode: str = (
            "normal"  # "normal" | "pre_token_wait" | "stream_wait" | "near_done" | "fail_once"
        )
        self.entered = Event()
        self.first_token_sent = Event()
        self.teardown_finished = Event()
        self.gate_release = Event()
        self.wire_histories: list[list[tuple[str, str]]] = []
        self.turn_models: list[str] = []

    def available_profiles(self):
        return self.profiles

    @staticmethod
    def _decode_wire(payload: bytes) -> list[tuple[str, str]]:
        assert payload[:4] == b"DW1B"
        pos = 12
        roles: list[tuple[str, str]] = []
        while pos < len(payload):
            length = int.from_bytes(payload[pos + 1 : pos + 5], "little")
            roles.append((chr(payload[pos]), payload[pos + 5 : pos + 5 + length].decode("utf-8")))
            pos += 5 + length
        return roles

    def run_turn(
        self, profile, owner, payload, cancel, emit, intent, *, max_frames=256, recheck=None
    ):
        from ai_assistant.llm.contracts import GatewayError

        self.entered.set()
        self.turn_models.append(profile.profile.model)
        self.wire_histories.append(self._decode_wire(payload))
        intent("a" * 64, "b" * 64)

        mode = self.mode
        if mode == "fail_once":
            self.mode = "normal"
            raise GatewayError("LOCAL_INFERENCE_FAILED")

        if mode == "pre_token_wait":
            while not cancel.is_set():
                sleep(0.01)
            sleep(0.15)
            self.teardown_finished.set()
            raise GatewayError("DIRECT_REVOKED")

        if mode == "stream_wait":
            emit("Partial chunk ")
            self.first_token_sent.set()
            while not cancel.is_set():
                sleep(0.01)
            sleep(0.20)
            self.teardown_finished.set()
            raise GatewayError("DIRECT_REVOKED")

        if mode == "near_done":
            emit("Almost finished")
            self.first_token_sent.set()
            self.gate_release.wait(timeout=3.0)
            if cancel.is_set():
                sleep(0.10)
                self.teardown_finished.set()
                raise GatewayError("DIRECT_REVOKED")
            emit(".")
            self.teardown_finished.set()
        else:
            emit(f"[{profile.profile.model}] Answer.")
            self.first_token_sent.set()

        return DirectRunMetrics(
            model_tag=profile.profile.model,
            worker_sha256="a" * 64,
            model_sha256="b" * 64,
            lpac_sid="S-1-15-2-1",
            loaded_modules={},
            ttft_ms=5.0,
            total_ms=10.0,
            tokens_generated=3,
            tokens_per_sec=100.0,
            peak_working_set_mib=64.0,
            cpu_user_ms=2.0,
            cpu_kernel_ms=0.5,
            free_ram_before_mib=2000.0,
            free_ram_after_mib=1990.0,
        )

    def close(self) -> None:
        self.closed = True


def _drain_events(
    client: TestClient, events_path: str, headers: dict[str, str]
) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    with client.stream("GET", events_path, headers=headers) as stream_r:
        assert stream_r.status_code == 200
        cur_event = ""
        for line in stream_r.iter_lines():
            if line.startswith("event: "):
                cur_event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                frames.append((cur_event, data))
                if cur_event in {"done", "error"}:
                    break
    return frames


def _send_and_expect_complete(
    client: TestClient,
    chat_id: str,
    headers: dict[str, str],
    profile_key: str,
    text: str,
) -> list[tuple[str, dict]]:
    chat = client.get(f"/api/v1/conversations/{chat_id}", headers=headers).json()
    assert chat["active_turn"] is None
    reply = client.post(
        f"/api/v1/conversations/{chat_id}/messages",
        json={
            "text": text,
            "expected_revision": chat["revision"],
            "mode": "conversation",
            "provider_profile": profile_key,
        },
        headers={**headers, "Idempotency-Key": str(uuid4())},
    )
    assert reply.status_code == 202, reply.text
    frames = _drain_events(client, reply.json()["events_path"], headers)
    assert any(kind == "done" and data.get("status") == "completed" for kind, data in frames), (
        frames
    )
    assert not any(kind == "error" for kind, _ in frames), frames
    return frames


@pytest.mark.parametrize(
    "model_tag",
    ["qwen3:0.6b-q4_K_M", "qwen2.5:1.5b-instruct-q4_K_M"],
)
def test_unified_repeated_cancellation_timings_and_recovery(tmp_path: Path, model_tag: str):
    (tmp_path / "data").mkdir()
    settings = _live_settings(unified_chat=True, enable_live_chat=False)
    bridge = _RealisticUnifiedDirectBridge()
    prof = next(p for p in bridge.profiles if p.profile.model == model_tag)

    with Database.for_settings(settings, project_root=tmp_path) as db:
        app = create_app(settings, db, direct_runtime=bridge)  # type: ignore[arg-type]
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            chat_id = client.post(
                "/api/v1/conversations", json={"title": model_tag}, headers=headers
            ).json()["id"]

            # 1. Stop before first response token + 3 consecutive Stop requests.
            bridge.mode = "pre_token_wait"
            bridge.entered.clear()
            bridge.teardown_finished.clear()
            t1 = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Wait before token",
                    "expected_revision": 1,
                    "mode": "conversation",
                    "provider_profile": prof.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert t1.status_code == 202
            assert bridge.entered.wait(timeout=3.0)
            for _ in range(3):
                sr = client.post(
                    f"/api/v1/conversations/{chat_id}/stop",
                    json={"turn_id": t1.json()["turn_id"]},
                    headers=headers,
                )
                assert sr.status_code in {200, 202}
            frames1 = _drain_events(client, t1.json()["events_path"], headers)
            assert any(k == "done" and d.get("status") == "interrupted" for k, d in frames1), (
                frames1
            )
            assert bridge.teardown_finished.is_set() is True
            assert db.execution_gate.local_slot.locked() is False
            bridge.mode = "normal"
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 1A: What is RAM?"
            )
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 1B: What is an atom?"
            )

            # 2. Stop during streaming with slow teardown; confirm worker exit finishes first.
            bridge.mode = "stream_wait"
            bridge.first_token_sent.clear()
            bridge.teardown_finished.clear()
            rev = client.get(f"/api/v1/conversations/{chat_id}", headers=headers).json()["revision"]
            t2 = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Stream then stop",
                    "expected_revision": rev,
                    "mode": "conversation",
                    "provider_profile": prof.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert t2.status_code == 202
            assert bridge.first_token_sent.wait(timeout=3.0)
            assert (
                client.post(
                    f"/api/v1/conversations/{chat_id}/stop",
                    json={"turn_id": t2.json()["turn_id"]},
                    headers=headers,
                ).status_code
                == 202
            )
            frames2 = _drain_events(client, t2.json()["events_path"], headers)
            assert any(k == "done" and d.get("status") == "interrupted" for k, d in frames2), (
                frames2
            )
            assert bridge.teardown_finished.is_set() is True
            assert db.execution_gate.local_slot.locked() is False
            bridge.mode = "normal"
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 2A: Remember Blue Kite."
            )
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 2B: Why is the sky blue?"
            )

            # 3. Stop racing near completion (interrupted or completed cleanly), then 2 follow-ups.
            bridge.mode = "near_done"
            bridge.first_token_sent.clear()
            bridge.teardown_finished.clear()
            bridge.gate_release.clear()
            rev = client.get(f"/api/v1/conversations/{chat_id}", headers=headers).json()["revision"]
            t3 = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Near completion",
                    "expected_revision": rev,
                    "mode": "conversation",
                    "provider_profile": prof.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert t3.status_code == 202
            assert bridge.first_token_sent.wait(timeout=3.0)
            bridge.gate_release.set()
            sr3 = client.post(
                f"/api/v1/conversations/{chat_id}/stop",
                json={"turn_id": t3.json()["turn_id"]},
                headers=headers,
            )
            assert sr3.status_code in {200, 202}
            frames3 = _drain_events(client, t3.json()["events_path"], headers)
            assert any(
                k == "done" and d.get("status") in {"interrupted", "completed"} for k, d in frames3
            ), frames3
            assert not any(k == "error" for k, _ in frames3)
            bridge.mode = "normal"
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 3A: What was the codename?"
            )
            _send_and_expect_complete(
                client, chat_id, headers, prof.key, "Follow-up 3B: Summarize briefly."
            )


def test_unified_queued_stop_failed_turn_model_switch_restart_and_emergency_stop(tmp_path: Path):
    (tmp_path / "data").mkdir()
    settings = _live_settings(unified_chat=True, enable_live_chat=True)
    bridge = _RealisticUnifiedDirectBridge()
    qwen3 = next(p for p in bridge.profiles if p.profile.model == "qwen3:0.6b-q4_K_M")
    qwen25 = next(p for p in bridge.profiles if p.profile.model == "qwen2.5:1.5b-instruct-q4_K_M")

    # 1. Deterministic QUEUED fast-stop at Services layer + immediate HTTP Stop before first token.
    from ai_assistant.api.schemas import MessageRequest
    from ai_assistant.api.services import Services

    with Database.for_settings(settings, project_root=tmp_path) as db:
        svc = Services(db, settings, direct_runtime=bridge)  # type: ignore[arg-type]
        qchat = svc.create_chat("local-owner", "QueuedStop")
        qturn, replay = svc.submit_message(
            "local-owner",
            qchat.id,
            str(uuid4()),
            MessageRequest(
                text="Stop while queued",
                expected_revision=1,
                mode="conversation",
                provider_profile=qwen3.key,
            ),
            session="native",
        )
        assert replay is False
        assert qturn.state == "QUEUED"
        assert svc.has_direct_turn(qturn.turn_id)
        snapshot, requested, terminal = svc.stop_turn("local-owner", qchat.id, qturn.turn_id)
        assert requested is True
        assert terminal is True
        assert snapshot.state in {"STOP_REQUESTED", "INTERRUPTED"}
        assert svc.turn("local-owner", qchat.id, qturn.turn_id).state == "INTERRUPTED"
        assert not svc.has_direct_turn(qturn.turn_id)

        app = create_app(settings, db, direct_runtime=bridge)  # type: ignore[arg-type]
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            status = client.get("/api/v1/system/status", headers=headers).json()
            assert status["configured_providers"]["direct"] is True
            assert {p["provider"] for p in status["live_chat_profiles"]} == {"openai", "gemini"}

            chat_id = client.post(
                "/api/v1/conversations", json={"title": "Recovery"}, headers=headers
            ).json()["id"]
            bridge.mode = "pre_token_wait"
            t_queued = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Stop immediately",
                    "expected_revision": 1,
                    "mode": "conversation",
                    "provider_profile": qwen3.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert t_queued.status_code == 202
            s_queued = client.post(
                f"/api/v1/conversations/{chat_id}/stop",
                json={"turn_id": t_queued.json()["turn_id"]},
                headers=headers,
            )
            assert s_queued.status_code == 202
            frames_q = _drain_events(client, t_queued.json()["events_path"], headers)
            assert any(k == "done" and d.get("status") == "interrupted" for k, d in frames_q), (
                frames_q
            )
            assert not any(k == "error" for k, _ in frames_q)

            # 2. Simulate failed direct turn (LOCAL_INFERENCE_FAILED): emit direct_failed only.
            bridge.mode = "fail_once"
            rev = client.get(f"/api/v1/conversations/{chat_id}", headers=headers).json()["revision"]
            t_fail = client.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Trigger failure",
                    "expected_revision": rev,
                    "mode": "conversation",
                    "provider_profile": qwen3.key,
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert t_fail.status_code == 202
            frames_fail = _drain_events(client, t_fail.json()["events_path"], headers)
            assert any(
                k == "error" and d.get("status") == "direct_failed" for k, d in frames_fail
            ), frames_fail
            assert not any(d.get("status") == "local_error" for _, d in frames_fail)

            # 3. Recover in the SAME chat across Qwen3 0.6B and Qwen2.5 1.5B, preserving context.
            bridge.mode = "normal"
            _send_and_expect_complete(
                client, chat_id, headers, qwen3.key, "Remember code Indigo Seven."
            )
            _send_and_expect_complete(
                client, chat_id, headers, qwen25.key, "What code did I give you?"
            )
            last_wire = bridge.wire_histories[-1]
            assert ("U", "Remember code Indigo Seven.") in last_wire
            assert all(text != "Trigger failure" for _, text in last_wire)

    # 4. Restart against same SQLite DB; verify recovery and durable Emergency Stop separation.
    bridge2 = _RealisticUnifiedDirectBridge()
    with Database.for_settings(settings, project_root=tmp_path) as db2:
        app2 = create_app(settings, db2, direct_runtime=bridge2)  # type: ignore[arg-type]
        with TestClient(app2, base_url=BASE) as client2:
            headers2 = _pair_session(client2)
            _send_and_expect_complete(
                client2, chat_id, headers2, qwen25.key, "What is Indigo Seven?"
            )
            assert ("U", "Remember code Indigo Seven.") in bridge2.wire_histories[-1]

            # Activate Emergency Stop while streaming; blocks new turns without auto-resetting.
            bridge2.mode = "stream_wait"
            bridge2.first_token_sent.clear()
            bridge2.teardown_finished.clear()
            rev2 = client2.get(f"/api/v1/conversations/{chat_id}", headers=headers2).json()[
                "revision"
            ]
            t_es = client2.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Stream until E-Stop",
                    "expected_revision": rev2,
                    "mode": "conversation",
                    "provider_profile": qwen3.key,
                },
                headers={**headers2, "Idempotency-Key": str(uuid4())},
            )
            assert t_es.status_code == 202
            assert bridge2.first_token_sent.wait(timeout=3.0)
            estop_r = client2.post(
                "/api/v1/system/emergency-stop", json={"action": "activate"}, headers=headers2
            )
            assert estop_r.status_code == 200
            assert estop_r.json()["stop_active"] is True
            frames_es = _drain_events(client2, t_es.json()["events_path"], headers2)
            assert any(k == "done" and d.get("status") == "interrupted" for k, d in frames_es), (
                frames_es
            )

            rev3 = client2.get(f"/api/v1/conversations/{chat_id}", headers=headers2).json()[
                "revision"
            ]
            blocked_r = client2.post(
                f"/api/v1/conversations/{chat_id}/messages",
                json={
                    "text": "Should fail while E-Stop active",
                    "expected_revision": rev3,
                    "mode": "conversation",
                    "provider_profile": qwen3.key,
                },
                headers={**headers2, "Idempotency-Key": str(uuid4())},
            )
            assert blocked_r.status_code == 503
            assert blocked_r.json()["error"]["code"] == "STOP_ACTIVE"


def test_production_direct_runtime_status_and_quarantine(tmp_path: Path):

    from ai_assistant.llm.contracts import GatewayError
    from ai_assistant.llm.direct_admission import ProductionDirectRuntime
    from ai_assistant.llm.direct_enrollment import MODEL
    from ai_assistant.llm.profiles import get_direct_chat_profile

    (tmp_path / "data").mkdir()
    qwen_prof = next(
        p
        for k in DIRECT_EVAL_PROFILE_KEYS
        for p in (get_direct_chat_profile(k),)
        if p.profile.model == MODEL
    )
    settings = load_local_direct_settings(
        profile=qwen_prof.profile,
        unified_chat=True,
        database_url="sqlite:///./data/prod_direct.db",
        local_api_token=TOKEN,
    )

    class _FakeProductionRuntime(ProductionDirectRuntime):
        def available_profiles(self):
            return (qwen_prof,)

    rt = _FakeProductionRuntime()
    with Database.for_settings(settings, project_root=tmp_path) as db:
        app = create_app(settings, db, direct_runtime=rt)
        with TestClient(app, base_url=BASE) as client:
            headers = _pair_session(client)
            status = client.get("/api/v1/system/status", headers=headers).json()
            assert status["local_chat_enabled"] is True
            assert len(status["local_chat_profiles"]) == 1
            assert status["local_chat_profiles"][0]["evaluation_only"] is False
            ready_entries = [
                m
                for m in status["local_models"]
                if m["model"] == MODEL and m["provider"] == "direct"
            ]
            assert ready_entries and ready_entries[0]["state"] == "ready"
            assert ready_entries[0]["candidate"] is False

            # Quarantining execution gate immediately disables direct profile admission.
            db.execution_gate.failed = True
            q_status = client.get("/api/v1/system/status", headers=headers).json()
            assert q_status["local_chat_enabled"] is False
            assert q_status["local_chat_profiles"] == []

    # Fail closed on missing commissioning.
    def deny(_chat: bool):
        raise GatewayError("COMMISSIONING_ARTIFACT_MISSING")

    uncommissioned = ProductionDirectRuntime(enrollment_fn=deny)
    assert uncommissioned.available_profiles() == ()
