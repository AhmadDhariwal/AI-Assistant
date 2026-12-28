"""ADR-0011 offline contracts. Every provider transport is injected and synthetic."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_direct_chat_app import _FakeDirectBridge
from test_http_chat import _loop
from test_live_browser_chat import (
    BASE,
    GEMINI_PROFILE,
    OPENAI_PROFILE,
    TOKEN,
    _browser_session_async,
    _ChunkStream,
    _gemini_sse_chunks,
    _openai_sse_chunks,
    _prepare_live_root,
    _wait_sse_done,
)
from test_local_ollama_chat import QWEN_15B_KEY, _sse_ollama_response
from test_model_gateway import grant, local_profile, scope

from ai_assistant.api.app import create_app
from ai_assistant.api.errors import PublicError
from ai_assistant.api.services import _select_live_history
from ai_assistant.config import ConfigurationError, HybridProfile, Settings
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.llm.adapters import exchange
from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Destination,
    GatewayError,
    Message,
    ModelRequest,
)
from ai_assistant.llm.direct_admission import ProductionDirectRuntime
from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.llm.local_isolation import _SECRET_ENV_KEYS, sanitize_local_environment
from ai_assistant.llm.profiles import DIRECT_EVAL_PROFILE_KEYS
from ai_assistant.llm.routing import Candidate, route
from ai_assistant.llm.runtime_admission import RuntimeAdmission
from ai_assistant.runtime.control import ExecutionControl
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import Message as StoredMessage

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
DEEPSEEK_PROFILE = "deepseek-flash-nonthinking-2026-12"
KEYS = (
    "opaque-openai-credential-987654321",
    "opaque-gemini-credential-987654321",
    "opaque-deepseek-credential-987654321",
    TOKEN,
)
PROVIDERS = ("direct", "ollama", "openai", "gemini", "deepseek")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("Real HTTP forbidden"),
    )


def settings(**extra):
    return Settings(
        app_env="test",
        local_api_token=TOKEN,
        enable_unified_chat=True,
        hybrid_profile=HybridProfile(
            architecture="central-isolated-workers-v1", providers=PROVIDERS
        ),
        openai_api_key=KEYS[0],
        gemini_api_key=KEYS[1],
        deepseek_api_key=KEYS[2],
        **extra,
    )


@pytest.mark.parametrize(
    "extra",
    [
        {"enable_local_inference": True},
        {"enable_live_chat": True},
        {"enable_live_providers": True},
        {"ci": True},
        {"database_url": ":memory:"},
        {"allow_cloud_fallback": True},
    ],
)
def test_hybrid_is_explicit_and_does_not_relax_legacy_modes(extra):
    with pytest.raises(ConfigurationError):
        settings(**extra)


def test_profile_secrets_and_legacy_ollama_process_denial():
    config = settings()
    assert config.hybrid_provider("direct") and config.has_live_chat_provider("deepseek")
    assert all(key not in repr(config) + config.model_dump_json() for key in KEYS)
    assert "DEEPSEEK_API_KEY" in _SECRET_ENV_KEYS
    with pytest.raises(GatewayError, match="LOCAL_PROCESS_ISOLATION_UNVERIFIED"):
        RuntimeAdmission(lambda _: None, lambda _: None).require_hybrid()


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("provider", PROVIDERS)
def test_all_credentials_rejected_from_every_provider_payload(key, provider):
    destination = Destination(
        provider=provider,
        model="fixture:model" if provider in {"direct", "ollama"} else "fixture-model",
    )
    request = ModelRequest(
        owner="owner",
        subject=uuid4(),
        purpose="conversation",
        messages=(
            Message(
                role="user",
                content=Content(
                    text=key, scope="fixture", classes=frozenset({Classification.PUBLIC})
                ),
            ),
        ),
    )

    async def run():
        with pytest.raises(GatewayError, match="EGRESS_DENIED"):
            await exchange(
                destination,
                request,
                (None, (key,), None),
                256,
                protected_credentials=tuple(map(SecretStr, KEYS)),
            )

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_minimal_environments_do_not_inherit_parent_credentials(monkeypatch, tmp_path):
    for name, key in zip(
        ("OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY", "LOCAL_API_TOKEN"),
        KEYS,
        strict=True,
    ):
        monkeypatch.setenv(name, key)
    for env in (
        lpac_minimal_env(tmp_path),
        sanitize_local_environment(dict(os.environ), runtime_dir=tmp_path),
    ):
        assert not _SECRET_ENV_KEYS.intersection(env)
        assert not any(key in value for key in KEYS for value in env.values())


@pytest.mark.parametrize("first", ["local", "cloud"])
@pytest.mark.parametrize("stop", ["cancel", "emergency", "shutdown"])
def test_shared_admission_cancellation_and_release(first, stop):
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(db, "openai", retries=0)
        profile = local_profile().model_copy(update={"timeout_seconds": 10})
        local_destination = Destination(provider="ollama", model=profile.model)
        local_grants = (grant(request, local_destination, request.messages[0].content),)

        async def run():
            entered = asyncio.Event()

            async def paused(_):
                entered.set()
                await asyncio.Event().wait()

            pending = asyncio.create_task(
                gateway.ollama_fixture(request, profile, local_grants, paused)
                if first == "local"
                else gateway.paid_fixture(request, destination, grants, pricing, permit, paused)
            )
            # Only a guard against hanging. The first call loads the provider library from disk.
            await asyncio.wait_for(entered.wait(), 9)
            with pytest.raises(GatewayError, match="INFERENCE_BUSY"):
                await gateway.paid_fixture(
                    request,
                    destination,
                    grants,
                    pricing,
                    permit,
                    lambda _: pytest.fail("Competing dispatch"),
                )
            with pytest.raises(GatewayError, match="LOCAL_BUSY"):
                await gateway.ollama_fixture(
                    request,
                    profile,
                    local_grants,
                    lambda _: pytest.fail("Competing local dispatch"),
                )
            assert db.read(
                lambda c: c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0]
            ) == (first == "cloud")
            if stop == "emergency":
                ExecutionControl(db, ConversationManager(db), lambda: NOW).stop(
                    "owner", activate=True, generation=None
                )
            elif stop == "shutdown":
                with db.execution_gate.lock:
                    db.execution_gate.closing = True
                    db.execution_gate.signal()
            else:
                pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert not db.execution_gate.local_slot.locked()
            assert db.execution_gate.count() == 0

        with asyncio.Runner(loop_factory=_loop) as runner:
            runner.run(run())
        balance = gateway.ledger.read(lambda ledger: ledger.balance("2026-12"))
        assert (balance.held > 0) == (first == "cloud")


def test_cancellation_before_dispatch_leaves_no_reservation():
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(db, "deepseek", retries=0)

        async def run():
            pending = asyncio.create_task(
                gateway.paid_fixture(
                    request,
                    destination,
                    grants,
                    pricing,
                    permit,
                    lambda _: pytest.fail("Cancelled dispatch"),
                )
            )
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending

        with asyncio.Runner(loop_factory=_loop) as runner:
            runner.run(run())
        assert not db.execution_gate.local_slot.locked()
        assert (
            db.read(lambda c: c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[0])
            == 0
        )


@pytest.mark.parametrize("provider", ["openai", "gemini", "deepseek"])
def test_router_never_escalates_without_exact_cloud_authorization(provider):
    with Database.open() as db:
        _, destination, _, _, request, _ = scope(db, provider)
        cloud = Candidate(destination, True, False, False)
        assert route(request, cloud=cloud, selected=destination).kind == "unavailable"
        assert (
            route(request, cloud=cloud, authorized_cloud=destination, selected=destination).model
            == destination
        )
        wrong = Destination(provider="ollama", model="fixture:model")
        assert (
            route(request, cloud=cloud, authorized_cloud=destination, selected=wrong).kind
            == "unavailable"
        )
        direct = Candidate(wrong.model_copy(update={"provider": "direct"}), True, False, False)
        assert route(request, local=direct).kind == "unavailable"


async def _send(
    http, headers, chat, profile, revision, *, text="Synthetic square.", include_history=True
):
    payload = {
        "text": text,
        "expected_revision": revision,
        "mode": "conversation",
        "provider_profile": profile,
    }
    if profile in {OPENAI_PROFILE, GEMINI_PROFILE, DEEPSEEK_PROFILE}:
        consent = await http.post(
            f"/api/v1/conversations/{chat}/consent",
            headers=headers,
            json={
                "profile_key": profile,
                "text": text,
                "expected_revision": revision,
                "confirmed": True,
                "include_history": include_history,
            },
        )
        assert consent.status_code == 201, consent.text
        body = consent.json()
        payload.update(
            consent_id=body["consent_id"],
            consent_digest=body["context_digest"],
            include_history=include_history,
        )
    response = await http.post(
        f"/api/v1/conversations/{chat}/messages",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        json=payload,
    )
    assert response.status_code == 202, response.text
    raw = await _wait_sse_done(http, headers, response.json()["events_path"])
    return raw, (await http.get(f"/api/v1/conversations/{chat}", headers=headers)).json()


def test_five_provider_switching_discovery_persistence_and_restart(tmp_path):
    root, path = _prepare_live_root(tmp_path)
    wires = []
    bridge = _FakeDirectBridge()

    def responder(request):
        body = json.loads(request.content)
        wires.append((request.url.host, body))
        if request.url.host == "127.0.0.1":
            return _sse_ollama_response(body["model"], ["Local synthetic reply."])
        gemini = request.url.host == "generativelanguage.googleapis.com"
        frames = (
            _gemini_sse_chunks(["Cloud synthetic reply."])
            if gemini
            else _openai_sse_chunks(["Cloud synthetic reply."], model=body["model"])
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": f"hybrid-{len(wires)}"},
            content=b"".join(frames),
        )

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(),
                db,
                clock=lambda: NOW,
                direct_runtime=bridge,
                local_transport=httpx.MockTransport(responder),
                live_transports={
                    key: httpx.MockTransport(responder) for key in ("openai", "gemini", "deepseek")
                },
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                status = (await http.get("/api/v1/system/status", headers=headers)).json()
                assert {item["provider"] for item in status["local_chat_profiles"]} == {
                    "direct",
                    "ollama",
                }
                assert {item["provider"] for item in status["live_chat_profiles"]} == {
                    "openai",
                    "gemini",
                    "deepseek",
                }
                assert all(
                    item["state"] == "evaluation_only"
                    for item in status["provider_capabilities"]
                    if item["provider"] == "direct" and item["eligible"]
                )
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                revision = 1
                for key in (
                    DIRECT_EVAL_PROFILE_KEYS[0],
                    QWEN_15B_KEY,
                    DEEPSEEK_PROFILE,
                    OPENAI_PROFILE,
                    GEMINI_PROFILE,
                ):
                    raw, detail = await _send(http, headers, chat, key, revision)
                    assert "event: done" in raw and "event: error" not in raw
                    revision = detail["revision"]
                assert len(wires) == 4
                assert all(
                    not any(secret in json.dumps(body) for secret in KEYS) for _, body in wires
                )
                count = db.read(
                    lambda c: c.execute(
                        "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id=? "
                        "AND role IN ('user','assistant')",
                        (chat,),
                    ).fetchone()[0]
                )
                assert count == 10
                return chat, count

    with asyncio.Runner(loop_factory=_loop) as runner:
        chat, count = runner.run(run())
    with Database.open(path, trusted_root=root / "data") as reopened:
        assert not reopened.execution_gate.local_slot.locked()
        assert (
            reopened.read(
                lambda c: c.execute(
                    "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id=? "
                    "AND role IN ('user','assistant')",
                    (chat,),
                ).fetchone()[0]
            )
            == count
        )


@pytest.mark.parametrize("key", KEYS)
def test_cross_provider_stream_secret_is_held_back(tmp_path, key):
    root, path = _prepare_live_root(tmp_path)
    cut = len(key) // 2
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_ChunkStream(
                _openai_sse_chunks(["Answer ", key[:cut], key[cut:]], model="deepseek-flash")
            ),
        )
    )

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(), db, clock=lambda: NOW, live_transports={"deepseek": transport}
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                raw, _ = await _send(http, headers, chat, DEEPSEEK_PROFILE, 1)
                assert "response_redacted" in raw and key not in raw and key[:cut] not in raw
                assert (
                    db.read(
                        lambda c: c.execute("SELECT status FROM budget_reservations").fetchone()[0]
                    )
                    == "UNCERTAIN"
                )

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_sensitive_local_context_requires_explicit_message_only_consent(tmp_path):
    root, path = _prepare_live_root(tmp_path)
    calls = []

    def reply(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"".join(_openai_sse_chunks(["Safe reply."], model="deepseek-flash")),
        )

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(),
                db,
                clock=lambda: NOW,
                direct_runtime=_FakeDirectBridge(),
                live_transports={"deepseek": httpx.MockTransport(reply)},
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                _, detail = await _send(
                    http, headers, chat, DIRECT_EVAL_PROFILE_KEYS[0], 1, text="ssn=123-45-6789"
                )
                consent_body = {
                    "profile_key": DEEPSEEK_PROFILE,
                    "text": "Public square.",
                    "expected_revision": detail["revision"],
                    "confirmed": True,
                }
                denied = await http.post(
                    f"/api/v1/conversations/{chat}/consent", headers=headers, json=consent_body
                )
                assert denied.status_code == 403 and not calls
                raw, _ = await _send(
                    http,
                    headers,
                    chat,
                    DEEPSEEK_PROFILE,
                    detail["revision"],
                    text="Public square.",
                    include_history=False,
                )
                assert "event: done" in raw
                assert "123-45-6789" not in json.dumps(calls)
                assert len(calls[0]["messages"]) == 1

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_oversized_history_rejected_without_suffix_selection():
    messages = [
        StoredMessage(
            id=uuid4(),
            conversation_id=uuid4(),
            turn_id=uuid4(),
            sequence=i + 1,
            role="user",
            content="x" * 200,
            created_at=NOW,
        )
        for i in range(32)
    ]
    with pytest.raises(PublicError, match="INPUT_LIMIT"):
        _select_live_history(messages, "Current message")


def test_uncommissioned_direct_is_not_advertised():
    def denied(_):
        raise GatewayError("DIRECT_QUALIFICATION_FAILED")

    runtime = ProductionDirectRuntime(enrollment_fn=denied)
    assert runtime.available_profiles() == ()


def test_trusted_hybrid_loader_requires_its_own_mode(tmp_path):
    from ai_assistant.config import load_hybrid_settings, load_live_chat_settings

    root, _ = _prepare_live_root(tmp_path)
    env = root / "hybrid.env"
    env.write_text(
        "ENABLE_LIVE_CHAT=false\nENABLE_LOCAL_INFERENCE=false\nENABLE_LIVE_PROVIDERS=false\n"
        "HYBRID_PROFILE='" + settings().hybrid_profile.model_dump_json() + "'\n",
        encoding="utf-8",
    )
    config = load_hybrid_settings(env, local_api_token=TOKEN)
    assert config.hybrid_profile is not None and config.enable_unified_chat
    assert not config.enable_live_chat and not config.enable_local_inference
    with pytest.raises(ConfigurationError, match="explicit hybrid"):
        load_live_chat_settings(env, local_api_token=TOKEN, unified_chat=True)


def test_context_selection_is_bound_to_consent_and_replay(tmp_path):
    root, path = _prepare_live_root(tmp_path)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"".join(_openai_sse_chunks(["Synthetic."], model="deepseek-flash")),
        )

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(),
                db,
                clock=lambda: NOW,
                live_transports={"deepseek": httpx.MockTransport(respond)},
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                text = "Synthetic square."
                consent = await http.post(
                    f"/api/v1/conversations/{chat}/consent",
                    headers=headers,
                    json={
                        "profile_key": DEEPSEEK_PROFILE,
                        "text": text,
                        "expected_revision": 1,
                        "confirmed": True,
                        "include_history": False,
                    },
                )
                assert consent.status_code == 201
                body = {
                    "text": text,
                    "expected_revision": 1,
                    "provider_profile": DEEPSEEK_PROFILE,
                    "consent_id": consent.json()["consent_id"],
                    "consent_digest": consent.json()["context_digest"],
                    "include_history": True,
                }
                url = f"/api/v1/conversations/{chat}/messages"
                mismatch = await http.post(
                    url, headers={**headers, "Idempotency-Key": "mismatch"}, json=body
                )
                assert mismatch.status_code == 409 and not requests
                body["include_history"] = False
                accepted = await http.post(
                    url, headers={**headers, "Idempotency-Key": "bound"}, json=body
                )
                assert accepted.status_code == 202
                await _wait_sse_done(http, headers, accepted.json()["events_path"])
                body["include_history"] = True
                replay = await http.post(
                    url, headers={**headers, "Idempotency-Key": "bound"}, json=body
                )
                assert replay.status_code == 409 and len(requests) == 1

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_restart_retains_sending_charge_and_releases_process_slot(tmp_path):
    from ai_assistant.storage.ledger import Ledger, ReservationRequest

    root, path = _prepare_live_root(tmp_path)
    with Database.open(path, trusted_root=root / "data") as db:
        gateway, _, pricing, permit, request, _ = scope(db, "deepseek", retries=0)
        maximum = pricing.tariff.bound(permit.profile.input_tokens, permit.profile.output_tokens)
        reservation = ReservationRequest(
            id=uuid4(),
            profile_id=pricing.revision.id,
            turn_id=request.subject,
            run_id=permit.id,
            maximum=maximum,
            at=permit.deadline - timedelta(seconds=1),
            possible_months=("2026-12",),
        )
        gateway.ledger.write(lambda records: records.reserve(reservation))
        gateway.ledger.write(
            lambda records: records.record_sending(
                reservation.id, permit.deadline - timedelta(seconds=1), possible_months=("2026-12",)
            )
        )
    with Database.open(path, trusted_root=root / "data") as db:
        assert not db.execution_gate.local_slot.locked()
        assert (
            Ledger(db).read(lambda records: records.reservation(reservation.id)).status
            == "UNCERTAIN"
        )
        assert Ledger(db).read(lambda records: records.balance("2026-12")).held == maximum


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("provider", ["direct", "ollama"])
def test_configured_credentials_never_reach_local_worker_or_transport(tmp_path, key, provider):
    root, path = _prepare_live_root(tmp_path)
    bridge = _FakeDirectBridge()
    calls = []

    def local(request):
        calls.append(request)
        pytest.fail("Credential reached local transport")

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(),
                db,
                clock=lambda: NOW,
                direct_runtime=bridge,
                local_transport=httpx.MockTransport(local),
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                raw, _ = await _send(
                    http,
                    headers,
                    chat,
                    DIRECT_EVAL_PROFILE_KEYS[0] if provider == "direct" else QWEN_15B_KEY,
                    1,
                    text=key,
                )
                assert "event: error" in raw and key not in raw
                assert not calls and not bridge.started.is_set()
                assert not db.execution_gate.local_slot.locked()

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


def test_direct_inference_excludes_cloud_and_stop_releases_slot(tmp_path):
    from threading import Event

    root, path = _prepare_live_root(tmp_path)
    stopped = Event()
    bridge = _FakeDirectBridge(slow_cancel=stopped)

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings(),
                db,
                clock=lambda: NOW,
                direct_runtime=bridge,
                live_transports={
                    "deepseek": httpx.MockTransport(
                        lambda _: pytest.fail("Competing cloud dispatch")
                    )
                },
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                chat = (await http.post("/api/v1/conversations", headers=headers, json={})).json()[
                    "id"
                ]
                direct = await http.post(
                    f"/api/v1/conversations/{chat}/messages",
                    headers={**headers, "Idempotency-Key": "direct"},
                    json={
                        "text": "Synthetic square.",
                        "expected_revision": 1,
                        "provider_profile": DIRECT_EVAL_PROFILE_KEYS[0],
                    },
                )
                assert direct.status_code == 202
                assert await asyncio.to_thread(bridge.started.wait, 3)
                cloud_chat = (
                    await http.post("/api/v1/conversations", headers=headers, json={})
                ).json()["id"]
                raw, _ = await _send(http, headers, cloud_chat, DEEPSEEK_PROFILE, 1)
                assert "inference_busy" in raw
                assert (
                    db.read(
                        lambda c: c.execute("SELECT COUNT(*) FROM budget_reservations").fetchone()[
                            0
                        ]
                    )
                    == 0
                )
                response = await http.post(
                    f"/api/v1/conversations/{chat}/stop",
                    headers=headers,
                    json={"turn_id": direct.json()["turn_id"]},
                )
                assert response.status_code == 202
                await _wait_sse_done(http, headers, direct.json()["events_path"])
                assert stopped.is_set() and not db.execution_gate.local_slot.locked()

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
