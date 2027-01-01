"""Unified selection preserves the independently guarded local and cloud paths."""

import asyncio
import json
import shutil
from pathlib import Path

import httpx
import pytest
import test_live_browser_chat as cloud_regressions
from test_live_browser_chat import (
    BASE,
    OPENAI_PROFILE,
    _browser_session_async,
    _live_settings,
    _loop,
    _openai_sse_chunks,
    _prepare_live_root,
    _send_consented,
    _wait_sse_done,
)
from test_local_ollama_chat import QWEN_15B_KEY, _sse_ollama_response

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database


def test_unified_default_and_invalid_configuration():
    settings = _live_settings()
    assert not settings.enable_unified_chat
    offline = Settings(local_api_token=settings.local_api_token, enable_unified_chat=True)
    assert offline.enable_unified_chat and not offline.enable_live_chat


@pytest.mark.parametrize("shell_name", ["powershell", "pwsh"])
def test_unified_launcher_start_pair_and_clean_stop(tmp_path, monkeypatch, shell_name):
    shell = shutil.which(shell_name)
    assert shell is not None
    monkeypatch.setattr(
        cloud_regressions,
        "_LIVE_LAUNCHER",
        Path(__file__).resolve().parents[2] / "scripts" / "Start-UnifiedAssistant.ps1",
    )
    cloud_regressions.test_live_powershell_launcher_starts_pairs_checks_status_and_stops_cleanly(
        tmp_path, shell
    )


@pytest.mark.parametrize(
    "scenario",
    [
        "test_consent_binding_expiry_single_use_and_no_provider_fallback",
        "test_history_credential_cross_chunk_leak_and_tool_proposal_blocked",
        "test_budget_exhaustion_uncertain_holds_and_zero_retry_or_fallback",
    ],
)
def test_unified_preserves_cloud_security_regressions(tmp_path, monkeypatch, scenario):
    factory = cloud_regressions._live_settings

    def unified_settings(**kwargs):
        return factory(**kwargs, unified_chat=True)

    monkeypatch.setattr(cloud_regressions, "_live_settings", unified_settings)
    getattr(cloud_regressions, scenario)(tmp_path)


def test_unified_local_cloud_local_continuity_and_accounting(tmp_path, monkeypatch):
    async def deny_network(*args, **kwargs):
        raise AssertionError("Unexpected network request")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny_network)
    root, path = _prepare_live_root(tmp_path)
    settings = _live_settings(unified_chat=True)
    local_calls = []
    cloud_calls = []

    async def local(request):
        body = json.loads(await request.aread())
        assert request.url.host == "127.0.0.1"
        assert request.headers.get("authorization") == "Bearer fixture-only"
        assert "sk-" not in json.dumps(dict(request.headers))
        local_calls.append(body)
        return _sse_ollama_response(body["model"], ["Local continuity"])

    async def cloud(request):
        cloud_calls.append(json.loads(await request.aread()))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "unified-1"},
            content=b"".join(_openai_sse_chunks(["Cloud continuity"])),
        )

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings,
                db,
                local_transport=httpx.MockTransport(local),
                live_transports={"openai": httpx.MockTransport(cloud)},
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
            ):
                headers = await _browser_session_async(client)
                status = (await client.get("/api/v1/system/status", headers=headers)).json()
                assert len(status["local_chat_profiles"]) == 2
                assert len(status["live_chat_profiles"]) == 2
                chat = (
                    await client.post(
                        "/api/v1/conversations", json={"title": "Unified"}, headers=headers
                    )
                ).json()["id"]
                revision = 1
                for index, key in enumerate((QWEN_15B_KEY, OPENAI_PROFILE, QWEN_15B_KEY)):
                    if key == OPENAI_PROFILE:
                        denied = await client.post(
                            f"/api/v1/conversations/{chat}/messages",
                            headers={**headers, "Idempotency-Key": "denied"},
                            json={
                                "text": "Continue",
                                "expected_revision": revision,
                                "provider_profile": key,
                            },
                        )
                        assert denied.status_code in (403, 422)
                        assert not cloud_calls
                        response, consent = await _send_consented(
                            client,
                            headers,
                            chat,
                            profile_key=key,
                            text="Continue",
                            expected_revision=revision,
                            idem_key="cloud",
                        )
                        assert consent["included_message_count"] == 2
                    else:
                        response = await client.post(
                            f"/api/v1/conversations/{chat}/messages",
                            headers={**headers, "Idempotency-Key": f"local-{index}"},
                            json={
                                "text": "Continue",
                                "expected_revision": revision,
                                "provider_profile": key,
                            },
                        )
                    assert response.status_code == 202, response.text
                    await _wait_sse_done(client, headers, response.json()["events_path"])
                    detail = (
                        await client.get(f"/api/v1/conversations/{chat}", headers=headers)
                    ).json()
                    revision = detail["revision"]
                assert [m["provider"] for m in detail["messages"] if m["role"] == "assistant"] == [
                    "ollama",
                    "openai",
                    "ollama",
                ]
                assert "Cloud continuity" in json.dumps(local_calls[-1])
                assert "Local continuity" in json.dumps(cloud_calls[0])
                assert (
                    db.read(
                        lambda c: c.execute(
                            "SELECT count(*) FROM budget_reservations WHERE status='SETTLED'"
                        ).fetchone()[0]
                    )
                    == 1
                )
                assert (
                    db.read(lambda c: c.execute("SELECT count(*) FROM model_usage").fetchone()[0])
                    == 1
                )
                assert len(local_calls) == 2 and len(cloud_calls) == 1

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())


@pytest.mark.parametrize("cloud_enabled", [False, True])
def test_unified_local_failure_never_falls_back(tmp_path, monkeypatch, cloud_enabled):
    async def deny_network(*args, **kwargs):
        raise AssertionError("Unexpected real network")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny_network)
    root, path = _prepare_live_root(tmp_path)
    settings = _live_settings(unified_chat=True, enable_live_chat=cloud_enabled)
    cloud_calls = []

    async def fail_local(request):
        raise httpx.ConnectError("Synthetic local failure", request=request)

    async def cloud(request):
        cloud_calls.append(request)
        raise AssertionError("Cloud fallback attempted")

    async def run():
        with Database.open(path, trusted_root=root / "data") as db:
            app = create_app(
                settings,
                db,
                local_transport=httpx.MockTransport(fail_local),
                live_transports={"openai": httpx.MockTransport(cloud)},
            )
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as client,
            ):
                headers = await _browser_session_async(client)
                chat = (await client.post("/api/v1/conversations", headers=headers, json={})).json()
                response = await client.post(
                    f"/api/v1/conversations/{chat['id']}/messages",
                    headers={**headers, "Idempotency-Key": "local-failure"},
                    json={"provider_profile": QWEN_15B_KEY, "text": "test", "expected_revision": 1},
                )
                assert response.status_code == 202
                await _wait_sse_done(client, headers, response.json()["events_path"])
                assert cloud_calls == []
                assert (
                    db.read(
                        lambda c: c.execute("SELECT count(*) FROM budget_reservations").fetchone()[
                            0
                        ]
                    )
                    == 0
                )

    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(run())
