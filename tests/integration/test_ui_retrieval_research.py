"""Integration tests for P3-03B-UI retrieval, research, budget, and Emergency Stop routes."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_live_browser_chat import TOKEN, _prepare_live_root

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.retrieval import (
    DEFAULT_CHROME_PATH,
    TAVILY_SEARCH_ENDPOINT,
    TAVILY_USAGE_ENDPOINT,
    ValidatedTarget,
    verify_tavily_free_tier_account,
)
from ai_assistant.storage.database import Database

NOW = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
TAVILY_KEY = "tvly-synthetic-ui-test-key-0123456789"
PUBLIC_IP = "93.184.216.34"
ORIGINS = ["https://docs.python.org", "https://peps.python.org"]
QUERY_1 = "Python 3.12 sqlite3 WAL journal mode documentation"


@pytest.fixture(autouse=True)
def block_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TAVILY_API_KEY", "CI", "APP_ENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda *_: pytest.fail("Unexpected real sync HTTP request"),
    )
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport,
        "handle_async_request",
        lambda *_: pytest.fail("Unexpected real async HTTP request"),
    )


def _headers(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Host": "127.0.0.1:8000"}


def _resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


def _make_settings(*, with_tavily: bool = True) -> Settings:
    return Settings(
        app_env="test",
        default_model_provider="mock",
        ui_frontend="legacy",
        database_url="sqlite:///./data/assistant.db",
        local_api_token=SecretStr(TOKEN),
        tavily_api_key=SecretStr(TAVILY_KEY) if with_tavily else None,
    )


def _make_tavily_factory(
    *,
    plan: str = "Researcher",
    plan_usage: int = 10,
    plan_limit: int = 1000,
    paygo_usage: int = 0,
    paygo_limit: int = 0,
    key_usage: int = 10,
    key_limit: int | None = 1000,
):
    seen: list[tuple[str, str, dict[str, object] | None, str | None]] = []

    def factory(target: ValidatedTarget) -> httpx.BaseTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization")
            body = json.loads(request.content.decode("utf-8")) if request.content else None
            seen.append((request.method, str(request.url), body, auth))
            if str(request.url) == TAVILY_USAGE_ENDPOINT:
                payload = json.dumps(
                    {
                        "key": {"usage": key_usage, "limit": key_limit},
                        "account": {
                            "current_plan": plan,
                            "plan_usage": plan_usage,
                            "plan_limit": plan_limit,
                            "paygo_usage": paygo_usage,
                            "paygo_limit": paygo_limit,
                        },
                    }
                ).encode("utf-8")
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    stream=httpx.ByteStream(payload),
                )
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                assert body is not None
                assert body["search_depth"] == "basic"
                assert body["auto_parameters"] is False
                assert body["include_answer"] is False
                assert body["include_raw_content"] is False
                assert body["include_images"] is False
                payload = json.dumps(
                    {
                        "results": [
                            {
                                "title": "sqlite3 — DB-API 2.0 interface for SQLite",
                                "url": "https://docs.python.org/3/library/sqlite3.html",
                                "content": (
                                    "SQLite WAL journal mode allows concurrent readers. "
                                    + ("WAL documentation details. " * 18)
                                ),
                                "score": 0.94,
                            }
                        ],
                        "request_id": "req-ui-001",
                        "usage": {"credits": 1},
                    }
                ).encode("utf-8")
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    stream=httpx.ByteStream(payload),
                )
            return httpx.Response(404)

        return httpx.MockTransport(handler)

    return factory, seen


def _make_html_factory():
    fetched: list[str] = []

    def factory(target: ValidatedTarget) -> httpx.BaseTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            fetched.append(str(request.url))
            assert "authorization" not in {k.lower() for k in request.headers}
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                stream=httpx.ByteStream(
                    b"<html><head><title>sqlite3 WAL docs</title></head>"
                    b"<body><main><h1>SQLite WAL</h1>"
                    b"<p>Write-Ahead Logging (WAL) journal mode in SQLite 3.12 allows "
                    b"readers and a writer to proceed concurrently.</p>"
                    b"</main></body></html>"
                ),
            )

        return httpx.MockTransport(handler)

    return factory, fetched


def _build_env(tmp_path: Path, **tavily_kwargs):
    root, db_path = _prepare_live_root(tmp_path)
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "notes.md").write_text(
        "# Local Architecture Notes\n\n"
        "The assistant enforces default-deny security boundaries and SQLite WAL mode.\n",
        encoding="utf-8",
    )
    settings = _make_settings()
    tavily_factory, tavily_seen = _make_tavily_factory(**tavily_kwargs)
    html_factory, html_seen = _make_html_factory()
    db = Database(db_path, trusted_root=root)
    app = create_app(
        settings,
        db,
        clock=lambda: NOW,
        workspace_root=workspace,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=html_factory,
        public_resolver=_resolver,
    )
    return root, db_path, db, app, workspace, tavily_seen, html_seen


def test_verify_tavily_free_tier_account_eligibility() -> None:
    eligible_factory, seen = _make_tavily_factory(plan="Researcher", paygo_limit=0, paygo_usage=0)
    ok = verify_tavily_free_tier_account(
        SecretStr(TAVILY_KEY),
        resolver=_resolver,
        transport_factory=eligible_factory,
        clock=lambda: NOW,
    )
    assert ok.free_tier_eligible is True
    assert ok.remaining_credits == 990
    assert seen[0][0] == "GET"
    assert seen[0][1] == TAVILY_USAGE_ENDPOINT
    assert seen[0][3] == f"Bearer {TAVILY_KEY}"

    paid_factory, _ = _make_tavily_factory(plan="Project", paygo_limit=0)
    paid = verify_tavily_free_tier_account(
        SecretStr(TAVILY_KEY),
        resolver=_resolver,
        transport_factory=paid_factory,
        clock=lambda: NOW,
    )
    assert paid.free_tier_eligible is False
    assert "Project" in (paid.ineligible_reason or "")

    paygo_factory, _ = _make_tavily_factory(plan="Researcher", paygo_limit=100)
    paygo = verify_tavily_free_tier_account(
        SecretStr(TAVILY_KEY),
        resolver=_resolver,
        transport_factory=paygo_factory,
        clock=lambda: NOW,
    )
    assert paygo.free_tier_eligible is False
    assert "pay-as-you-go" in (paygo.ineligible_reason or "").lower()

    empty_factory, _ = _make_tavily_factory(plan="Researcher", plan_usage=1000, plan_limit=1000)
    empty = verify_tavily_free_tier_account(
        SecretStr(TAVILY_KEY),
        resolver=_resolver,
        transport_factory=empty_factory,
        clock=lambda: NOW,
    )
    assert empty.free_tier_eligible is False


def test_workspace_retrieval_endpoint_citations_and_path_denial(tmp_path: Path) -> None:
    _, _, db, app, _, _, _ = _build_env(tmp_path)
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/v1/conversations", json={"title": "Retrieval"}, headers=_headers()
            ).json()
            res = client.post(
                f"/api/v1/conversations/{chat['id']}/retrieve",
                json={
                    "query": "default-deny security SQLite WAL",
                    "expected_revision": chat["revision"],
                    "subpath": "notes.md",
                },
                headers=_headers(),
            )
            assert res.status_code == 200, res.text
            data = res.json()
            assert data["status"] == "answered"
            assert data["provider"] == "mock"
            assert len(data["citations"]) >= 1
            assert data["citations"][0]["origin"] == "workspace/notes.md"

            # Conversation persists both user and assistant messages.
            detail = client.get(f"/api/v1/conversations/{chat['id']}", headers=_headers()).json()
            assert len(detail["messages"]) == 2
            assert "[Workspace Retrieval]" in detail["messages"][0]["content"]
            assert "src-1" in detail["messages"][1]["content"]

            # Path traversal rejected with 403.
            bad = client.post(
                f"/api/v1/conversations/{chat['id']}/retrieve",
                json={
                    "query": "leak secrets",
                    "expected_revision": detail["revision"],
                    "subpath": "../.env",
                },
                headers=_headers(),
            )
            assert bad.status_code == 403
            assert bad.json()["error"]["code"] == "RETRIEVAL_PATH_DENIED"
    finally:
        db.close()


def test_research_endpoints_consent_paygo_block_and_replay_rejection(tmp_path: Path) -> None:
    _, _, db, app, _, tavily_seen, html_seen = _build_env(tmp_path)
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/v1/conversations", json={"title": "Research"}, headers=_headers()
            ).json()

            # Status never calls Tavily automatically.
            st = client.get("/api/v1/system/status", headers=_headers()).json()
            assert st["public_research_configured"] is True
            assert st["tavily_account"] is None
            assert tavily_seen == []

            # Authorizing before verifying Tavily account is denied.
            unverified = client.post(
                f"/api/v1/conversations/{chat['id']}/research/authorize",
                json={
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                    "confirmed": True,
                },
                headers=_headers(),
            )
            assert unverified.status_code == 403
            assert unverified.json()["error"]["code"] == "TAVILY_VERIFICATION_REQUIRED"

            # Verify Researcher Free Tier account.
            ver = client.post("/api/v1/research/verify-account", json={}, headers=_headers())
            assert ver.status_code == 200, ver.text
            assert ver.json()["free_tier_eligible"] is True

            # Authorize single-use research.
            auth_res = client.post(
                f"/api/v1/conversations/{chat['id']}/research/authorize",
                json={
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                    "max_search_results": 3,
                    "max_pages_to_fetch": 1,
                    "max_https_requests": 2,
                    "confirmed": True,
                },
                headers=_headers(),
            )
            assert auth_res.status_code == 201, auth_res.text
            auth = auth_res.json()
            assert auth["monetary_micro_usd"] == 0
            assert "no prior conversation history" in auth["context_selection"].lower()

            # Forged / unregistered approval_ref denied.
            forged = client.post(
                f"/api/v1/conversations/{chat['id']}/research",
                json={
                    "approval_ref": "00000000-0000-4000-8000-000000000099",
                    "binding_digest": auth["binding_digest"],
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                },
                headers=_headers(),
            )
            assert forged.status_code == 403
            assert forged.json()["error"]["code"] == "RETRIEVAL_AUTH_INVALID"

            # Scope mismatch (altered query) denied without consuming authorization.
            mismatch = client.post(
                f"/api/v1/conversations/{chat['id']}/research",
                json={
                    "approval_ref": auth["approval_ref"],
                    "binding_digest": auth["binding_digest"],
                    "query": "different unapproved query",
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                },
                headers=_headers(),
            )
            assert mismatch.status_code == 403
            assert mismatch.json()["error"]["code"] == "RETRIEVAL_AUTH_SCOPE_MISMATCH"

            # Valid execution succeeds with citations, fetched page, $0.00 spend.
            exec_payload = {
                "approval_ref": auth["approval_ref"],
                "binding_digest": auth["binding_digest"],
                "query": QUERY_1,
                "expected_revision": chat["revision"],
                "allowed_domains": ["docs.python.org"],
                "allowed_origins": ORIGINS,
                "max_search_results": 3,
                "max_pages_to_fetch": 1,
            }
            done = client.post(
                f"/api/v1/conversations/{chat['id']}/research",
                json=exec_payload,
                headers=_headers(),
            )
            assert done.status_code == 200, done.text
            result = done.json()
            assert result["status"] == "answered"
            assert result["credits_consumed"] == 1
            assert result["monetary_micro_usd"] == 0
            assert result["https_requests_used"] == 1
            assert len(result["fetched_pages"]) == 1
            assert len(result["citations"]) >= 1
            assert html_seen == ["https://docs.python.org/3/library/sqlite3.html"]
            # Tavily key never sent to fetched page.
            assert TAVILY_KEY not in json.dumps(result)

            # Replaying consumed authorization returns 409 RETRIEVAL_AUTH_REPLAY.
            replay = client.post(
                f"/api/v1/conversations/{chat['id']}/research",
                json=exec_payload,
                headers=_headers(),
            )
            assert replay.status_code == 409
            assert replay.json()["error"]["code"] == "RETRIEVAL_AUTH_REPLAY"
    finally:
        db.close()


def test_paygo_account_blocks_research_authorization(tmp_path: Path) -> None:
    _, _, db, app, _, _, _ = _build_env(tmp_path, plan="Researcher", paygo_limit=500, paygo_usage=0)
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/v1/conversations", json={"title": "Paygo Block"}, headers=_headers()
            ).json()
            ver = client.post("/api/v1/research/verify-account", json={}, headers=_headers())
            assert ver.status_code == 200
            assert ver.json()["free_tier_eligible"] is False

            auth = client.post(
                f"/api/v1/conversations/{chat['id']}/research/authorize",
                json={
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                    "confirmed": True,
                },
                headers=_headers(),
            )
            assert auth.status_code == 403
            assert auth.json()["error"]["code"] == "FREE_TIER_REQUIRED"
    finally:
        db.close()


def test_oversized_fetched_page_is_skipped_while_keeping_search_citations(tmp_path: Path) -> None:
    root, db_path = _prepare_live_root(tmp_path)
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    settings = _make_settings()
    tavily_factory, _ = _make_tavily_factory()

    def oversized_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        body = b"<html><body>" + (b"x" * 300_000) + b"</body></html>"
        return httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "content-length": str(len(body)),
                },
                stream=httpx.ByteStream(body),
            )
        )

    db = Database(db_path, trusted_root=root)
    app = create_app(
        settings,
        db,
        clock=lambda: NOW,
        workspace_root=workspace,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=oversized_factory,
        public_resolver=_resolver,
    )
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/v1/conversations", json={"title": "Oversized Skip"}, headers=_headers()
            ).json()
            assert (
                client.post(
                    "/api/v1/research/verify-account", json={}, headers=_headers()
                ).status_code
                == 200
            )
            auth = client.post(
                f"/api/v1/conversations/{chat['id']}/research/authorize",
                json={
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                    "max_search_results": 3,
                    "max_pages_to_fetch": 1,
                    "max_https_requests": 2,
                    "confirmed": True,
                },
                headers=_headers(),
            ).json()
            done = client.post(
                f"/api/v1/conversations/{chat['id']}/research",
                json={
                    "approval_ref": auth["approval_ref"],
                    "binding_digest": auth["binding_digest"],
                    "query": QUERY_1,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["docs.python.org"],
                    "allowed_origins": ORIGINS,
                    "max_search_results": 3,
                    "max_pages_to_fetch": 1,
                },
                headers=_headers(),
            )
            assert done.status_code == 200, done.text
            result = done.json()
            assert result["status"] == "answered"
            assert result["monetary_micro_usd"] == 0
            assert result["fetched_pages"] == []
            assert result["skipped_urls"] == ["https://docs.python.org/3/library/sqlite3.html"]
            assert len(result["citations"]) >= 1
    finally:
        db.close()


def test_emergency_stop_durable_latch_and_explicit_reset(tmp_path: Path) -> None:
    root, db_path, db, app, workspace, _, _ = _build_env(tmp_path)
    try:
        with TestClient(app) as client:
            chat = client.post(
                "/api/v1/conversations", json={"title": "Stop Test"}, headers=_headers()
            ).json()
            stopped = client.post(
                "/api/v1/system/emergency-stop",
                json={"action": "activate"},
                headers=_headers(),
            )
            assert stopped.status_code == 200
            gen = stopped.json()["stop_generation"]
            assert stopped.json()["stop_active"] is True

            blocked = client.post(
                f"/api/v1/conversations/{chat['id']}/retrieve",
                json={"query": "SQLite", "expected_revision": chat["revision"]},
                headers=_headers(),
            )
            assert blocked.status_code == 503
            assert blocked.json()["error"]["code"] == "STOP_ACTIVE"
    finally:
        db.close()

    # Reopen database and app to confirm durable latch persists across restart.
    db2 = Database(db_path, trusted_root=root)
    try:
        tavily_factory, _ = _make_tavily_factory()
        app2 = create_app(
            _make_settings(),
            db2,
            clock=lambda: NOW,
            workspace_root=workspace,
            tavily_transport_factory=tavily_factory,
            public_resolver=_resolver,
        )
        with TestClient(app2) as client2:
            st = client2.get("/api/v1/system/status", headers=_headers()).json()
            assert st["stop_active"] is True
            assert st["stop_generation"] == gen

            # Stale generation rejected.
            stale = client2.post(
                "/api/v1/system/emergency-stop",
                json={"action": "reset", "expected_generation": gen + 9},
                headers=_headers(),
            )
            assert stale.status_code == 409

            reset = client2.post(
                "/api/v1/system/emergency-stop",
                json={"action": "reset", "expected_generation": gen},
                headers=_headers(),
            )
            assert reset.status_code == 200
            assert reset.json()["stop_active"] is False
    finally:
        db2.close()


@pytest.mark.skipif(
    os.getenv("P104_RUN_BROWSER_FIXTURE") != "1" or not DEFAULT_CHROME_PATH.exists(),
    reason="Headless Chromium UI fixture disabled",
)
def test_browser_ui_modes_citations_budget_and_emergency_stop(tmp_path: Path) -> None:
    """Drive the real loopback UI with headless Chromium over mocked retrieval/research."""
    import subprocess
    import urllib.request

    import websockets.sync.client as ws_client

    # Skip cleanly if port 8000 is currently held by another listener.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 8000))
    except OSError:
        pytest.skip("Port 8000 is occupied by an active listener.")
    finally:
        sock.close()

    _, _, db, app, _, _, _ = _build_env(tmp_path)
    config = uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="warning", workers=1)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    chrome_proc: subprocess.Popen[bytes] | None = None
    profile_dir = tmp_path / "chrome-ui-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    try:
        for _ in range(50):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started

        req = urllib.request.Request(
            "http://127.0.0.1:8000/api/v1/auth/pairings",
            data=b"{}",
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            pair_code = json.loads(resp.read().decode("utf-8"))["code"]

        chrome_proc = subprocess.Popen(
            [
                str(DEFAULT_CHROME_PATH),
                "--headless=new",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                "--disable-extensions",
                f"--user-data-dir={profile_dir}",
                "--remote-debugging-port=0",
                "http://127.0.0.1:8000/",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        port_file = profile_dir / "DevToolsActivePort"
        for _ in range(50):
            if port_file.exists():
                break
            time.sleep(0.1)
        cdp_port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=5) as resp:
            pages = json.loads(resp.read().decode("utf-8"))
        ws_url = next(p["webSocketDebuggerUrl"] for p in pages if p.get("type") == "page")

        msg_id = 0
        with ws_client.connect(ws_url, open_timeout=10, close_timeout=5) as ws:

            def eval_js(expr: str):
                nonlocal msg_id
                msg_id += 1
                ws.send(
                    json.dumps(
                        {
                            "id": msg_id,
                            "method": "Runtime.evaluate",
                            "params": {
                                "expression": expr,
                                "awaitPromise": True,
                                "returnByValue": True,
                            },
                        }
                    )
                )
                while True:
                    payload = json.loads(ws.recv(timeout=15))
                    if payload.get("id") == msg_id:
                        res = payload.get("result", {}).get("result", {})
                        if "exceptionDetails" in payload.get("result", {}):
                            raise AssertionError(payload["result"]["exceptionDetails"])
                        return res.get("value")

            def wait_for(expr: str, timeout_s: float = 10.0) -> None:
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    if eval_js(expr):
                        return
                    time.sleep(0.1)
                msg = eval_js("document.getElementById('notice')?.textContent || ''")
                raise AssertionError(f"Timed out waiting for: {expr} | notice={msg!r}")

            wait_for(
                "document.getElementById('pair-form')?.getAttribute('data-ready') === 'true' "
                "&& !document.getElementById('code')?.disabled"
            )
            eval_js(
                f"""
                document.getElementById('code').value = {json.dumps(pair_code)};
                document.getElementById('pair-form').requestSubmit();
                """
            )
            wait_for(
                "!document.getElementById('chat').hidden "
                "&& !document.getElementById('message').disabled"
            )
            budget_text = eval_js("document.getElementById('budget-summary').textContent")
            assert "$27.00" in budget_text and "$3.00" in budget_text

            # Workspace retrieval mode -> citation card rendered.
            eval_js(
                """
                (() => {
                  const wf = document.getElementById('interaction-mode');
                  wf.value = 'workspace';
                  wf.dispatchEvent(new Event('change'));
                  document.getElementById('workspace-subpath').value = 'notes.md';
                  const msg = document.getElementById('message');
                  msg.value = 'SQLite WAL security boundaries';
                  msg.dispatchEvent(new Event('input'));
                  document.getElementById('composer').requestSubmit();
                })();
                """
            )
            wait_for("!document.getElementById('sources-panel').hidden")
            wait_for("!document.getElementById('message').disabled")
            cite_text = eval_js("document.getElementById('sources-list').textContent")
            assert "workspace/notes.md" in cite_text

            # Public research: verify free tier -> consent -> execute -> clickable https link.
            eval_js(
                """
                (() => {
                  const wf = document.getElementById('interaction-mode');
                  wf.value = 'research';
                  wf.dispatchEvent(new Event('change'));
                })();
                """
            )
            wait_for("!document.getElementById('research-verify-btn').disabled")
            eval_js("document.getElementById('research-verify-btn').click()")
            wait_for("document.getElementById('tavily-summary').textContent.includes('eligible')")
            eval_js(
                f"""
                (() => {{
                  document.getElementById('research-domains').value = 'docs.python.org';
                  const msg = document.getElementById('message');
                  msg.value = {json.dumps(QUERY_1)};
                  msg.dispatchEvent(new Event('input'));
                  const consent = document.getElementById('research-consent');
                  consent.checked = true;
                  consent.dispatchEvent(new Event('change'));
                  document.getElementById('composer').requestSubmit();
                }})();
                """
            )
            wait_for("document.getElementById('notice').textContent.includes('Research complete')")
            link_href = eval_js(
                "document.querySelector('#sources-list a')?.getAttribute('href') || ''"
            )
            assert link_href.startswith("https://docs.python.org/")

            # Emergency Stop activate & explicit Reset Stop.
            eval_js("document.getElementById('emergency-stop').click()")
            wait_for("!document.getElementById('stop-banner').hidden")
            assert eval_js("document.getElementById('send').disabled") is True
            assert eval_js("document.getElementById('emergency-reset').hidden") is False
            eval_js("document.getElementById('emergency-reset').click()")
            wait_for("document.getElementById('stop-banner').hidden")
    finally:
        if chrome_proc is not None:
            chrome_proc.terminate()
            try:
                chrome_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                chrome_proc.kill()
        server.should_exit = True
        thread.join(timeout=5)
        db.close()
