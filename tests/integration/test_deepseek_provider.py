"""Deterministic DeepSeek contracts: injected HTTP only, never provider traffic."""

import asyncio
import json
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from test_http_chat import _loop
from test_live_browser_chat import (
    BASE,
    TOKEN,
    _browser_session_async,
    _ChunkStream,
    _openai_sse_chunks,
    _prepare_live_root,
    _RecorderTransport,
    _send_consented,
    _sse_text,
    _wait_sse_done,
)
from test_model_gateway import openai_reply, scope

from ai_assistant.api.app import create_app
from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_local_direct_settings,
    load_local_ollama_settings,
)
from ai_assistant.llm.adapters import exchange
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.live_harness import LiveHarness, run_authorized_provider_qualification
from ai_assistant.llm.profiles import (
    FUTURE_DEEPSEEK_PRO_PROFILE,
    get_direct_chat_profile,
    get_live_chat_profile,
    get_local_chat_profile,
    get_reviewed_profile,
)
from ai_assistant.storage.database import Database
from ai_assistant.storage.migrations import Migration, MigrationError, migrate, packaged_migrations

KEY = "sk-synthetic-deepseek-fixture-0123456789abcdef"
PROFILE = "deepseek-flash-nonthinking-2026-12"
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("Unexpected real HTTP request"),
    )


def test_configuration_profiles_and_secret_redaction():
    settings = Settings(
        app_env="test",
        local_api_token=TOKEN,
        deepseek_api_key=KEY,
        enable_live_chat=True,
    )
    assert settings.has_live_chat_provider("deepseek")
    assert not settings.has_live_chat_provider("gemini")
    assert settings.live_chat_credential("deepseek").get_secret_value() == KEY
    assert KEY not in repr(settings) + settings.model_dump_json()
    profile = get_reviewed_profile(PROFILE, NOW)
    assert profile.destination.endpoint == "https://api.deepseek.com"
    assert profile.destination.model == "deepseek-flash"
    assert profile.qualification_profile.max_requests == 4
    assert profile.qualification_profile.max_retries == 0
    assert profile.qualification_profile.input_tokens == 2048
    assert profile.qualification_profile.output_tokens == 512
    assert profile.qualification_profile.spend_cap_micro_usd == 10_000
    assert profile.pricing.tariff.bound(2048, 512) * 4 == 4916
    assert get_live_chat_profile(PROFILE, NOW) == profile
    assert FUTURE_DEEPSEEK_PRO_PROFILE.destination.model == "deepseek-v4-pro"
    with pytest.raises(GatewayError, match="UNKNOWN_PROFILE"):
        get_reviewed_profile(FUTURE_DEEPSEEK_PRO_PROFILE.key, NOW)


@pytest.mark.parametrize(
    "extra",
    [
        {"ci": True},
        {"enable_desktop_ipc_probe": True, "database_url": ":memory:"},
        {"enable_local_inference": True},
        {"allow_cloud_fallback": True},
    ],
)
def test_credentials_and_mutual_exclusion_fail_closed(extra):
    with pytest.raises(ConfigurationError):
        Settings(app_env="test", local_api_token=TOKEN, deepseek_api_key=KEY, **extra)


@pytest.mark.parametrize("key", ["", "fixture-only", " key ", "bad\nkey", "x" * 513])
def test_invalid_credentials_cannot_enable_chat(key):
    with pytest.raises(ConfigurationError):
        Settings(app_env="test", local_api_token=TOKEN, deepseek_api_key=key, enable_live_chat=True)


@pytest.mark.parametrize("provider", ["direct", "ollama"])
def test_offline_loaders_ignore_ambient_cloud_credentials(monkeypatch, provider):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    monkeypatch.setenv("ENABLE_LIVE_CHAT", "true")
    if provider == "direct":
        profile = get_direct_chat_profile("direct-qwen2.5-1.5b-instruct-q4_K_M").profile
        settings = load_local_direct_settings(profile=profile, local_api_token=TOKEN)
    else:
        profile = get_local_chat_profile("ollama-qwen2.5-1.5b-instruct-q4_K_M").profile
        settings = load_local_ollama_settings(profile=profile, local_api_token=TOKEN)
    assert settings.deepseek_api_key is None
    assert not settings.enable_live_chat and not settings.enable_live_providers
    with pytest.raises(ConfigurationError):
        settings.live_chat_credential("deepseek")


def _reply(**kwargs):
    original = openai_reply(**kwargs)
    body = original.json()
    if "usage" in body:
        body["usage"].pop("prompt_tokens_details", None)
        body["usage"]["prompt_cache_hit_tokens"] = 4
        body["usage"]["prompt_cache_miss_tokens"] = 16
    return httpx.Response(200, headers={"x-request-id": "deepseek-fixture"}, json=body)


@pytest.mark.parametrize("case", ["LIVE-01", "LIVE-02", "LIVE-03"])
def test_success_structured_tools_and_usage(case):
    with Database.open() as db:
        gateway, destination, pricing, permit, _, _ = scope(db, "deepseek", retries=0)
        wires = []

        def handler(request):
            body = json.loads(request.content)
            assert str(request.url) == "https://api.deepseek.com/chat/completions"
            assert body["thinking"] == {"type": "disabled"}
            assert body["max_tokens"] == 256
            assert "max_completion_tokens" not in body
            assert "service_tier" not in body and "store" not in body
            wires.append(body)
            if case == "LIVE-01":
                return _reply(tool=("report_plan", {"steps": ["read", "sort"]}))
            if case == "LIVE-02" and len(wires) == 1:
                return _reply(tool=("fixture_lookup", {"key": "sample"}))
            result = _reply()
            result.headers["x-request-id"] += str(len(wires))
            return result

        with asyncio.Runner(loop_factory=_loop) as runner:
            evidence = runner.run(LiveHarness(gateway).verify_mock(case, permit, pricing, handler))
        assert evidence.mocked_workflow_verified
        assert len(wires) == (2 if case == "LIVE-02" else 1)
        for attempt in evidence.mocked_attempts:
            assert attempt.usage.cached_input_tokens == 4
            assert attempt.usage.reasoning_output_tokens == 3
            assert attempt.charge_micro_usd == 48


@pytest.mark.parametrize(
    "failure", ["auth", "rate", "network", "timeout", "malformed", "missing_usage"]
)
def test_failure_uncertain_charge_and_no_retries(failure):
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(db, "deepseek", retries=0)
        wires = []

        def handler(outbound):
            wires.append(outbound)
            if failure == "auth":
                return httpx.Response(401, json={"error": {"message": "synthetic denied"}})
            if failure == "rate":
                return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {}})
            if failure == "network":
                raise httpx.ConnectError("synthetic failure", request=outbound)
            if failure == "timeout":
                raise httpx.ReadTimeout("synthetic timeout", request=outbound)
            if failure == "malformed":
                return httpx.Response(
                    200, content=b"{broken", headers={"content-type": "application/json"}
                )
            return _reply(usage=False)

        with asyncio.Runner(loop_factory=_loop) as runner, pytest.raises(GatewayError):
            runner.run(gateway.paid_fixture(request, destination, grants, pricing, permit, handler))
        assert len(wires) == 1
        balance = gateway.ledger.read(lambda store: store.balance("2026-12"))
        assert balance.settled == 0
        assert balance.held == pricing.tariff.bound(permit.profile.input_tokens, 256)


@pytest.mark.parametrize("failure", ["input", "output", "proposal", "unknown_tool", "truncated"])
def test_limits_and_tool_validation(failure):
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(
            db,
            "deepseek",
            input_tokens=1 if failure == "input" else 8192,
            retries=0,
        )
        calls = []

        def handler(outbound):
            calls.append(outbound)
            body = _reply().json()
            if failure == "output":
                body["usage"]["completion_tokens"] = 257
            if failure == "truncated":
                body["choices"][0]["finish_reason"] = "length"
            if failure in {"proposal", "unknown_tool"}:
                return _reply(
                    tool=("fixture_lookup" if failure == "proposal" else "shell", {"key": "wrong"})
                )
            return httpx.Response(200, json=body)

        with asyncio.Runner(loop_factory=_loop) as runner, pytest.raises(GatewayError):
            if failure in {"proposal", "unknown_tool"}:
                runner.run(LiveHarness(gateway).verify_mock("LIVE-02", permit, pricing, handler))
            else:
                runner.run(
                    gateway.paid_fixture(request, destination, grants, pricing, permit, handler)
                )
        balance = gateway.ledger.read(lambda store: store.balance("2026-12"))
        assert len(calls) == (0 if failure == "input" else 1)
        assert balance.held == 0
        assert (balance.settled > 0) == (failure != "input")


def test_stream_cancellation_retains_hold():
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(db, "deepseek", retries=0)

        async def run():
            entered = asyncio.Event()
            stream = _ChunkStream(
                _openai_sse_chunks(["First ", "second."], model="fixture-model"),
                gate_after_first=asyncio.Event(),
                on_first_chunk=entered,
            )

            async def delta(text):
                pytest.fail("Buffered fixture text must not escape a cancelled exchange")

            pending = asyncio.create_task(
                gateway.paid_fixture(
                    request,
                    destination,
                    grants,
                    pricing,
                    permit,
                    lambda _: httpx.Response(
                        200, headers={"content-type": "text/event-stream"}, stream=stream
                    ),
                    delta=delta,
                )
            )
            await asyncio.wait_for(entered.wait(), 3)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            assert stream.closed

        with asyncio.Runner(loop_factory=_loop) as runner:
            runner.run(run())
        assert gateway.ledger.read(lambda store: store.balance("2026-12")).held > 0


def test_offline_exchange_and_gateway_cannot_dispatch():
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(db, "deepseek", retries=0)
        with asyncio.Runner(loop_factory=_loop) as runner:
            with pytest.raises(GatewayError, match="REAL_TRANSPORT_DISABLED"):
                runner.run(exchange(destination, request, (None, ("Public fixture",), None), 512))
            settings = Settings(app_env="test", local_api_token=TOKEN)
            with pytest.raises(GatewayError, match="IN_MEMORY_LEDGER_DENIED"):
                runner.run(
                    gateway.paid_live(
                        request, destination, grants, pricing, permit, settings, expected_version=1
                    )
                )
            with pytest.raises(GatewayError, match="EGRESS_DENIED"):
                runner.run(
                    gateway.paid_fixture(
                        request, destination, (), pricing, permit, lambda _: pytest.fail("sent")
                    )
                )


@pytest.mark.parametrize(
    "outcome",
    ["success", "auth", "rate", "network", "timeout", "missing_usage", "malformed", "tool"],
)
def test_browser_deepseek_consent_streaming_and_settlement(tmp_path, outcome):
    root, db_path = _prepare_live_root(tmp_path)

    def respond(request, body, count):
        if outcome in {"auth", "rate"}:
            return httpx.Response(401 if outcome == "auth" else 429, json={"error": {}})
        if outcome in {"network", "timeout"}:
            error = httpx.ConnectError if outcome == "network" else httpx.ReadTimeout
            raise error("Synthetic failure", request=request)
        if outcome == "malformed":
            return httpx.Response(
                200, content=b"data: {broken\n\n", headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "deepseek-stream"},
            stream=_ChunkStream(
                _openai_sse_chunks(["DeepSeek ", "fixture."], model="deepseek-flash")
                if outcome == "success"
                else _openai_sse_chunks(
                    ["Synthetic fixture."],
                    model="deepseek-flash",
                    include_usage=outcome != "missing_usage",
                    tool_call=("shell", {"command": "denied"}) if outcome == "tool" else None,
                )
            ),
        )

    transport = _RecorderTransport(respond)

    async def run():
        settings = Settings(
            app_env="test", local_api_token=TOKEN, deepseek_api_key=KEY, enable_live_chat=True
        )
        with Database.open(db_path, trusted_root=root / "data") as db:
            app = create_app(
                settings, db, clock=lambda: NOW, live_transports={"deepseek": transport}
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http,
            ):
                headers = await _browser_session_async(http)
                status = (await http.get("/api/v1/system/status", headers=headers)).json()
                profiles = status["live_chat_profiles"]
                assert len(profiles) == 1 and profiles[0]["provider"] == "deepseek"
                assert profiles[0]["input_tokens"] == 2048
                assert profiles[0]["label"] == "DeepSeek · deepseek-flash"
                assert KEY not in json.dumps(status)
                chat = (
                    await http.post(
                        "/api/v1/conversations", headers=headers, json={"title": "Synthetic"}
                    )
                ).json()
                denied = await http.post(
                    f"/api/v1/conversations/{chat['id']}/messages",
                    headers={**headers, "Idempotency-Key": "no-consent"},
                    json={
                        "text": "Public synthetic square.",
                        "expected_revision": 1,
                        "provider_profile": PROFILE,
                    },
                )
                assert denied.status_code == 403 and not transport.requests
                sent, consent = await _send_consented(
                    http,
                    headers,
                    chat["id"],
                    profile_key=PROFILE,
                    text="Public synthetic square.",
                    expected_revision=1,
                    idem_key="deepseek-1",
                )
                assert consent["provider"] == "deepseek" and sent.status_code == 202
                raw = await _wait_sse_done(http, headers, sent.json()["events_path"])
                assert (_sse_text(raw) == "DeepSeek fixture.") == (outcome == "success")
                assert ("event: done" in raw) == (outcome == "success")
                assert ("event: error" in raw) == (outcome != "success")
                if outcome == "auth":
                    assert '"status": "provider_auth_failed"' in raw
                from ai_assistant.storage.ledger import Ledger

                balance = Ledger(db).read(lambda store: store.balance("2026-12"))
                if outcome == "success":
                    assert balance.settled > 0 and balance.held == 0
                else:
                    assert balance.settled == 0 and balance.held > 0

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
    assert len(transport.requests) == 1
    url, headers, body = transport.requests[0]
    assert url == "https://api.deepseek.com/chat/completions"
    assert headers["authorization"] == "Bearer " + KEY
    assert body["max_tokens"] == 512 and body["thinking"] == {"type": "disabled"}
    assert body["stream_options"] == {"include_usage": True}


def test_phase2_migration_preserves_rates_and_foreign_keys():
    plan = packaged_migrations()
    with sqlite3.connect(":memory:", autocommit=True) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        migrate(connection, plan[:2])
        connection.execute(
            "INSERT INTO provider_rates VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                "old-rate",
                "openai",
                "fixture",
                "https://api.openai.com/v1",
                "standard",
                "text",
                "{}",
                "fixture",
                "2026-12-01",
                "2027-01-01",
                "2026-12-01",
            ),
        )
        connection.execute(
            "INSERT INTO live_test_runs VALUES (?,?,?,?,?,?,?)",
            ("old-run", "old-rate", "old-approval", "old-scope", "2026-12-21", 4, 10000),
        )
        before = {
            table: connection.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("provider_rates", "live_test_runs")
        }
        migrate(connection)
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
        for table, rows in before.items():
            assert connection.execute(f"SELECT * FROM {table}").fetchall() == rows
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM provider_rates WHERE id='old-rate'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE provider_rates SET provider='unknown'")
        connection.execute("UPDATE provider_rates SET provider='deepseek'")
        migrate(connection)
        assert connection.execute("SELECT COUNT(*) FROM provider_rates").fetchone()[0] == 1


def test_modified_special_migration_is_denied():
    plan = packaged_migrations()
    with sqlite3.connect(":memory:", autocommit=True) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        migrate(connection, plan[:2])
        with pytest.raises(MigrationError, match="does not match"):
            migrate(connection, (*plan[:2], Migration(plan[2].name, plan[2].sql + b" ")))
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_proposed_four_request_smoke_with_injected_transport_only(tmp_path):
    root, db_path = _prepare_live_root(tmp_path)
    profile = get_reviewed_profile(PROFILE, NOW)
    settings = Settings(
        app_env="test",
        local_api_token=TOKEN,
        deepseek_api_key=KEY,
        enable_live_providers=True,
        cloud_test_profile=profile.qualification_profile,
        default_model_provider="deepseek",
        default_model_name="deepseek-flash",
    )
    wires = []

    def handler(request):
        body = json.loads(request.content)
        wires.append(body)
        assert request.headers["authorization"] == "Bearer " + KEY
        assert body["thinking"] == {"type": "disabled"}
        if "tools" in body and body["tools"][0]["function"]["name"] == "report_plan":
            result = _reply(tool=("report_plan", {"steps": ["read", "sort"]}))
        elif "tools" in body and not any(m["role"] == "tool" for m in body["messages"]):
            result = _reply(tool=("fixture_lookup", {"key": "sample"}))
        else:
            result = _reply()
        result.headers["x-request-id"] += str(len(wires))
        return result

    with Database.open(db_path, trusted_root=root / "data") as db:
        with asyncio.Runner(loop_factory=_loop) as runner:
            results = runner.run(
                run_authorized_provider_qualification(
                    db,
                    settings,
                    profile,
                    approval_ref=uuid4(),
                    clock=lambda: NOW,
                    inner_transport=httpx.MockTransport(handler),
                )
            )
        assert all(result.status == "PASS" for result in results), results
        assert len(wires) == 4
        from ai_assistant.storage.ledger import Ledger

        balance = Ledger(db).read(lambda store: store.balance("2026-12"))
        assert balance.held == 0 and 0 < balance.settled < 10_000


@pytest.mark.parametrize("limit", ["spend", "requests"])
def test_budget_and_request_caps_block_before_dispatch(limit):
    with Database.open() as db:
        gateway, destination, pricing, permit, request, grants = scope(
            db,
            "deepseek",
            retries=0,
            spend=1 if limit == "spend" else 27_000_000,
            requests=1,
        )
        with asyncio.Runner(loop_factory=_loop) as runner:
            if limit == "requests":
                runner.run(
                    gateway.paid_fixture(
                        request, destination, grants, pricing, permit, lambda _: _reply()
                    )
                )
            with pytest.raises(GatewayError, match="BUDGET_DENIED"):
                runner.run(
                    gateway.paid_fixture(
                        request,
                        destination,
                        grants,
                        pricing,
                        permit,
                        lambda _: pytest.fail("Over-cap dispatch"),
                    )
                )


def test_deepseek_pricing_verified_at_utc_gate():
    profile = get_reviewed_profile(PROFILE, NOW)
    # Time-eligible after the authentic UTC verification timestamp (2026-12-19T21:38:00Z).
    profile.pricing.effective(profile.destination, datetime(2026, 12, 19, 22, 0, tzinfo=UTC))
    # Still strictly fails closed before verified_at.
    with pytest.raises(GatewayError, match="UNKNOWN_PRICING"):
        profile.pricing.effective(profile.destination, datetime(2026, 12, 19, 21, 0, tzinfo=UTC))
