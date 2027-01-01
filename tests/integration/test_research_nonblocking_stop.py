"""Proof tests for non-blocking laptop public research, Emergency Stop, sign-out, and shutdown."""

from __future__ import annotations

import asyncio
import http.client
import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import test_research_synthesis as research
import uvicorn
from test_live_browser_chat import TOKEN, _prepare_live_root
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.app import create_app
from ai_assistant.api.services import Services
from ai_assistant.coding.workflow import CodingWorkflowManager
from ai_assistant.retrieval import (
    TAVILY_SEARCH_ENDPOINT,
    TAVILY_USAGE_ENDPOINT,
    ValidatedTarget,
)
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import (
    ExternalAdmissionContext,
    FixtureLoopbackPolicy,
    GuardedHttpFetcher,
    NetworkLimits,
)
from ai_assistant.storage.database import Database

pytestmark = pytest.mark.usefixtures("block_real_network")


def _app_services(app) -> Services:
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        closure = getattr(endpoint, "__closure__", None)
        if not closure:
            continue
        for cell in closure:
            val = cell.cell_contents
            if isinstance(val, Services):
                return val
    raise AssertionError("Services instance not found on FastAPI app")


def _http_json(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    body: dict[str, object] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, object]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        req_headers = dict(headers)
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
        return resp.status, parsed
    finally:
        conn.close()


def _start_uvicorn(app):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "uvicorn failed to start"
    return server, thread, sock, port


def _stop_uvicorn(server, thread, sock) -> float:
    t0 = time.monotonic()
    server.should_exit = True
    thread.join(timeout=10.0)
    sock.close()
    assert not thread.is_alive(), "uvicorn server hung during shutdown"
    return time.monotonic() - t0


def _authorize_laptop_search(
    port: int,
    headers: dict[str, str],
    *,
    max_pages_to_fetch: int = 1,
    max_https_requests: int = 2,
) -> tuple[str, dict[str, object], dict[str, object]]:
    st, chat = _http_json(
        port, "POST", "/api/v1/conversations", headers=headers, body={"title": "R"}
    )
    assert st == 201, chat
    chat_id = str(chat["id"])
    st, verified = _http_json(
        port, "POST", "/api/v1/research/verify-account", headers=headers, body={}
    )
    assert st == 200, verified
    st, grant = _http_json(
        port,
        "POST",
        f"/api/v1/conversations/{chat_id}/research/authorize",
        headers=headers,
        body={
            "query": research.QUERY_PEP,
            "allowed_domains": ["peps.python.org", "docs.python.org"],
            "allowed_origins": research.ORIGINS,
            "max_search_results": 3,
            "max_pages_to_fetch": max_pages_to_fetch,
            "max_https_requests": max_https_requests,
            "expected_revision": 1,
            "confirmed": True,
        },
    )
    assert st == 201, grant
    run_body: dict[str, object] = {
        "approval_ref": grant["approval_ref"],
        "binding_digest": grant["binding_digest"],
        "query": research.QUERY_PEP,
        "allowed_domains": ["peps.python.org", "docs.python.org"],
        "allowed_origins": research.ORIGINS,
        "max_search_results": 3,
        "max_pages_to_fetch": max_pages_to_fetch,
        "expected_revision": 1,
    }
    return chat_id, grant, run_body


def _audit_codes(db: Database) -> list[tuple[str, str]]:
    return db.read(
        lambda conn: [
            (str(row[0]), str(row[1]))
            for row in conn.execute(
                "SELECT event_code, evidence_refs FROM audit_events ORDER BY sequence"
            ).fetchall()
        ]
    )


def test_emergency_stop_during_held_laptop_search_proves_all_five_invariants(
    tmp_path: Path,
) -> None:
    """Proves invariants 1..5 when a laptop Tavily search is held open across Emergency Stop."""
    entered = threading.Event()
    release = threading.Event()
    search_calls: list[str] = []
    page_calls: list[str] = []
    base_tavily = research._make_tavily_factory()
    base_html = research._make_html_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                search_calls.append(str(request.url))
                entered.set()
                release.wait(timeout=15.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    def html_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_html(target)

        def handler(request: httpx.Request) -> httpx.Response:
            page_calls.append(str(request.url))
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=html_factory,
        public_resolver=research._resolver,
    )
    services = _app_services(app)
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, grant, run_body = _authorize_laptop_search(port, headers)
        assert services._tavily_account is not None
        credits_before = services._tavily_account.remaining_credits

        search_outcome: dict[str, object] = {}

        def do_search() -> None:
            t0 = time.monotonic()
            st, data = _http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/research",
                headers=headers,
                body=run_body,
                timeout=10.0,
            )
            search_outcome["status"] = st
            search_outcome["data"] = data
            search_outcome["elapsed"] = time.monotonic() - t0

        search_thread = threading.Thread(target=do_search, daemon=True)
        search_thread.start()
        assert entered.wait(timeout=5.0), "search never reached transport"

        # Proof 1: Emergency Stop through the real HTTP route answers within 1 second.
        t_stop = time.monotonic()
        stop_st, stop_data = _http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate", "reason": "test stop"},
            timeout=2.5,
        )
        stop_elapsed = time.monotonic() - t_stop
        assert stop_st == 200 and stop_data["stop_active"] is True
        assert stop_elapsed < 1.0, f"Emergency Stop took {stop_elapsed:.3f}s"

        # Proof 3: The in-flight search request ends within the fixed grace time and is counted as
        # "may still be running" while the underlying network call is still blocked.
        search_thread.join(timeout=2.0)
        assert not search_thread.is_alive(), "search HTTP request did not end within grace window"
        assert search_outcome["status"] in (409, 503), search_outcome
        assert services.lingering_research_count() == 1
        codes = _audit_codes(db)
        assert any(code == "live_research_still_running" for code, _ in codes)

        # Proof 5 (before late thread exits): 1 credit is recorded as uncertain, never lost.
        assert services._tavily_account.remaining_credits == credits_before - 1
        assert any(
            code == "live_research_credit_uncertain" and "credits_uncertain:1" in refs
            for code, refs in codes
        ), codes

        # Snapshot chat, evidence, and approval state right after stop.
        st_chat, chat_after_stop = _http_json(
            port, "GET", f"/api/v1/conversations/{chat_id}", headers=headers
        )
        assert st_chat == 200
        rev_after_stop = chat_after_stop["revision"]
        msg_count_after_stop = len(chat_after_stop["messages"])
        assert services.current_research("owner", UUID(chat_id)) == []
        assert UUID(str(grant["approval_ref"])) not in services._research_auths

        # Release the late network call and wait for the lingering thread to exit.
        release.set()
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert services.lingering_research_count() == 0

        # Proof 2: No further search or page request began after stop.
        assert len(search_calls) == 1
        assert page_calls == []

        # Proof 4: Late result changed neither chat, evidence, nor approval.
        st_chat2, chat_after_late = _http_json(
            port, "GET", f"/api/v1/conversations/{chat_id}", headers=headers
        )
        assert st_chat2 == 200
        assert chat_after_late["revision"] == rev_after_stop
        assert len(chat_after_late["messages"]) == msg_count_after_stop
        assert services.current_research("owner", UUID(chat_id)) == []
        assert UUID(str(grant["approval_ref"])) not in services._research_auths

        # Proof 5 (after late thread exits): credit was never refunded or double-deducted.
        assert services._tavily_account.remaining_credits == credits_before - 1
    finally:
        release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_emergency_stop_during_held_page_fetch_stops_second_page_and_keeps_consumed_credit(
    tmp_path: Path,
) -> None:
    """Stop during page 1 fetch answers <1s, skips page 2, preserves 1 consumed credit."""
    page1_entered = threading.Event()
    page1_release = threading.Event()
    fetched_urls: list[str] = []
    base_html = research._make_html_factory()

    def tavily_two_urls(target: ValidatedTarget) -> httpx.BaseTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TAVILY_USAGE_ENDPOINT:
                payload = json.dumps(
                    {
                        "key": {"usage": 3, "limit": 1000},
                        "account": {
                            "current_plan": "Researcher",
                            "plan_usage": 3,
                            "plan_limit": 1000,
                            "paygo_usage": 0,
                            "paygo_limit": 0,
                        },
                    }
                ).encode()
                return httpx.Response(200, stream=httpx.ByteStream(payload))
            payload = json.dumps(
                {
                    "results": [
                        {
                            "title": "PEP 695",
                            "url": "https://peps.python.org/pep-0695/",
                            "content": "PEP 695 type parameter syntax in Python 3.12.",
                        },
                        {
                            "title": "Python Docs",
                            "url": "https://docs.python.org/3/reference/compound_stmts.html",
                            "content": "Python 3.12 generic syntax documentation.",
                        },
                    ],
                    "request_id": "tvly-page-stop-1",
                    "usage": {"credits": 1},
                }
            ).encode()
            return httpx.Response(200, stream=httpx.ByteStream(payload))

        return httpx.MockTransport(handler)

    def html_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_html(target)

        def handler(request: httpx.Request) -> httpx.Response:
            fetched_urls.append(str(request.url))
            if len(fetched_urls) == 1:
                page1_entered.set()
                page1_release.wait(timeout=15.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_two_urls,
        public_http_transport_factory=html_factory,
        public_resolver=research._resolver,
    )
    services = _app_services(app)
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, grant, run_body = _authorize_laptop_search(
            port, headers, max_pages_to_fetch=2, max_https_requests=3
        )
        assert services._tavily_account is not None
        credits_before = services._tavily_account.remaining_credits
        usage_before = services._tavily_account.plan_usage

        outcome: dict[str, object] = {}

        def do_search() -> None:
            st, data = _http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/research",
                headers=headers,
                body=run_body,
                timeout=10.0,
            )
            outcome["status"] = st
            outcome["data"] = data

        t = threading.Thread(target=do_search, daemon=True)
        t.start()
        assert page1_entered.wait(timeout=5.0), "page 1 never started"

        t0 = time.monotonic()
        stop_st, stop_data = _http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate"},
            timeout=2.5,
        )
        assert stop_st == 200 and stop_data["stop_active"] is True
        assert time.monotonic() - t0 < 1.0

        t.join(timeout=2.0)
        assert not t.is_alive()
        assert outcome["status"] in (409, 503), outcome
        assert services.lingering_research_count() == 1

        # Tavily search already succeeded before page 1 hung: 1 credit consumed must be recorded.
        assert services._tavily_account.plan_usage == usage_before + 1
        assert services._tavily_account.remaining_credits == credits_before - 1

        st_c1, chat_before_late = _http_json(
            port, "GET", f"/api/v1/conversations/{chat_id}", headers=headers
        )
        assert st_c1 == 200

        page1_release.set()
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert services.lingering_research_count() == 0

        # Page 2 must never have started; late page 1 must not alter chat/evidence/credits.
        assert fetched_urls == ["https://peps.python.org/pep-0695/"]
        st_c2, chat_after_late = _http_json(
            port, "GET", f"/api/v1/conversations/{chat_id}", headers=headers
        )
        assert st_c2 == 200 and chat_after_late["revision"] == chat_before_late["revision"]
        assert services.current_research("owner", UUID(chat_id)) == []
        assert services._tavily_account.plan_usage == usage_before + 1
        assert services._tavily_account.remaining_credits == credits_before - 1
    finally:
        page1_release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_emergency_stop_blocks_redirect_hop(tmp_path: Path) -> None:
    """After Emergency Stop during hop 1, a 302 redirect target (hop 2) must never be requested."""
    hop1_entered = threading.Event()
    hop1_release = threading.Event()
    seen_urls: list[str] = []

    def redirect_html_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            if len(seen_urls) == 1:
                hop1_entered.set()
                hop1_release.wait(timeout=15.0)
                return httpx.Response(
                    302,
                    headers={"location": "https://docs.python.org/3/whatsnew/3.12.html"},
                )
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                stream=httpx.ByteStream(b"<html><body>Should never be fetched</body></html>"),
            )

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=research._make_tavily_factory(),
        public_http_transport_factory=redirect_html_factory,
        public_resolver=research._resolver,
    )
    services = _app_services(app)
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = _authorize_laptop_search(
            port, headers, max_pages_to_fetch=1, max_https_requests=3
        )

        def run_search_for_shutdown() -> None:
            try:
                _http_json(
                    port,
                    "POST",
                    f"/api/v1/conversations/{chat_id}/research",
                    headers=headers,
                    body=run_body,
                    timeout=10.0,
                )
            except (http.client.HTTPException, OSError, json.JSONDecodeError):
                pass

        t = threading.Thread(target=run_search_for_shutdown, daemon=True)
        t.start()
        assert hop1_entered.wait(timeout=5.0)
        stop_st, _ = _http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate"},
            timeout=5.0,
        )
        assert stop_st == 200
        hop1_release.set()
        t.join(timeout=5.0)
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert seen_urls == ["https://peps.python.org/pep-0695/"]
    finally:
        hop1_release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_body_read_cancellation_records_uncertain_tavily_credit(tmp_path: Path) -> None:
    """Cancelling while reading a 200 Tavily response body must record 1 uncertain credit."""
    chunk_entered = threading.Event()
    chunk_release = threading.Event()

    class _SlowSearchStream(httpx.SyncByteStream):
        def __iter__(self):
            chunk_entered.set()
            chunk_release.wait(timeout=15.0)
            yield b'{"results": []}'

    base_tavily = research._make_tavily_factory()

    def tavily_streaming_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                return httpx.Response(
                    200,
                    headers={"content-type": "application/json"},
                    stream=_SlowSearchStream(),
                )
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_streaming_factory,
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    services = _app_services(app)
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = _authorize_laptop_search(port, headers)
        assert services._tavily_account is not None
        credits_before = services._tavily_account.remaining_credits

        def run_search_for_shutdown() -> None:
            try:
                _http_json(
                    port,
                    "POST",
                    f"/api/v1/conversations/{chat_id}/research",
                    headers=headers,
                    body=run_body,
                    timeout=10.0,
                )
            except (http.client.HTTPException, OSError, json.JSONDecodeError):
                pass

        t = threading.Thread(target=run_search_for_shutdown, daemon=True)
        t.start()
        assert chunk_entered.wait(timeout=5.0)
        stop_st, _ = _http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate"},
            timeout=5.0,
        )
        assert stop_st == 200
        # Release immediately so read_bounded_body itself raises RETRIEVAL_CANCELLED inside grace.
        chunk_release.set()
        t.join(timeout=5.0)
        assert not t.is_alive()
        assert services._tavily_account.remaining_credits == credits_before - 1
        codes = _audit_codes(db)
        assert any(
            code == "live_research_credit_uncertain" and "credits_uncertain:1" in refs
            for code, refs in codes
        ), codes
    finally:
        chunk_release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_pinned_socket_aborts_promptly_when_cancel_event_is_set() -> None:
    """Real loopback TCP connection held open by server ends in <1s when cancel is set."""
    accepted = threading.Event()
    release_server = threading.Event()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    port = listener.getsockname()[1]

    def hold_socket() -> None:
        try:
            conn, _ = listener.accept()
            accepted.set()
            release_server.wait(timeout=15.0)
            conn.close()
        except OSError:
            pass

    srv = threading.Thread(target=hold_socket, daemon=True)
    srv.start()
    try:
        policy = FixtureLoopbackPolicy(
            allowed_ports=frozenset({port}),
            allow_http=True,
            allow_https=False,
            limits=NetworkLimits(timeout_seconds=10.0, max_redirects=0),
        )
        fetcher = GuardedHttpFetcher(policy)
        cancel = threading.Event()
        admission = ExternalAdmissionContext(
            owner="owner",
            subject=uuid4(),
            explicit_intent=True,
            egress_approved=True,
            expires_at=datetime.now(UTC) + timedelta(minutes=2),
        )
        errors: list[Exception] = []

        def run_fetch() -> None:
            try:
                fetcher.fetch(f"http://127.0.0.1:{port}/hang", admission, cancel=cancel)
            except Exception as exc:
                errors.append(exc)

        ft = threading.Thread(target=run_fetch, daemon=True)
        ft.start()
        assert accepted.wait(timeout=5.0), "client never connected"
        t0 = time.monotonic()
        cancel.set()
        ft.join(timeout=2.0)
        elapsed = time.monotonic() - t0
        assert not ft.is_alive(), "PinnedIpHttpTransport socket did not abort on cancel"
        assert elapsed < 1.0, f"socket cancel took {elapsed:.3f}s"
        assert errors and isinstance(errors[0], RetrievalError)
        assert str(errors[0]) == "RETRIEVAL_CANCELLED"
    finally:
        release_server.set()
        listener.close()
        srv.join(timeout=2.0)


def test_pinned_socket_aborts_promptly_mid_body_when_cancel_event_is_set() -> None:
    """Real loopback TCP connection stalled mid-body ends in <1s as RETRIEVAL_CANCELLED."""
    headers_sent = threading.Event()
    release_server = threading.Event()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    port = listener.getsockname()[1]

    def hold_mid_body() -> None:
        try:
            conn, _ = listener.accept()
            conn.recv(4096)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain\r\n"
                b"Content-Length: 1024\r\n"
                b"\r\n"
                b"partial-"
            )
            headers_sent.set()
            release_server.wait(timeout=15.0)
            conn.close()
        except OSError:
            pass

    srv = threading.Thread(target=hold_mid_body, daemon=True)
    srv.start()
    try:
        policy = FixtureLoopbackPolicy(
            allowed_ports=frozenset({port}),
            allow_http=True,
            allow_https=False,
            limits=NetworkLimits(timeout_seconds=10.0, max_redirects=0),
        )
        fetcher = GuardedHttpFetcher(policy)
        cancel = threading.Event()
        admission = ExternalAdmissionContext(
            owner="owner",
            subject=uuid4(),
            explicit_intent=True,
            egress_approved=True,
            expires_at=datetime.now(UTC) + timedelta(minutes=2),
        )
        errors: list[Exception] = []

        def run_fetch() -> None:
            try:
                fetcher.fetch(f"http://127.0.0.1:{port}/partial", admission, cancel=cancel)
            except Exception as exc:
                errors.append(exc)

        ft = threading.Thread(target=run_fetch, daemon=True)
        ft.start()
        assert headers_sent.wait(timeout=5.0), "server never sent response headers"
        time.sleep(0.05)
        t0 = time.monotonic()
        cancel.set()
        ft.join(timeout=2.0)
        elapsed = time.monotonic() - t0
        assert not ft.is_alive(), "PinnedIpHttpTransport stalled mid-body on cancel"
        assert elapsed < 1.0, f"mid-body socket cancel took {elapsed:.3f}s"
        assert errors and isinstance(errors[0], RetrievalError)
        assert str(errors[0]) == "RETRIEVAL_CANCELLED"
    finally:
        release_server.set()
        listener.close()
        srv.join(timeout=2.0)


def test_shutdown_finishes_promptly_while_laptop_search_is_held_open(tmp_path: Path) -> None:
    """App shutdown does not hang on a blocked search thread and late exit does not crash."""
    entered = threading.Event()
    release = threading.Event()
    base_tavily = research._make_tavily_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                entered.set()
                release.wait(timeout=15.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    services = _app_services(app)
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = _authorize_laptop_search(port, headers)

        def run_search_for_shutdown() -> None:
            try:
                _http_json(
                    port,
                    "POST",
                    f"/api/v1/conversations/{chat_id}/research",
                    headers=headers,
                    body=run_body,
                    timeout=10.0,
                )
            except (http.client.HTTPException, OSError, json.JSONDecodeError):
                pass

        t = threading.Thread(target=run_search_for_shutdown, daemon=True)
        t.start()
        assert entered.wait(timeout=5.0)

        shutdown_elapsed = _stop_uvicorn(server, thread, sock)
        assert shutdown_elapsed < 3.0, f"shutdown took {shutdown_elapsed:.3f}s"
        assert services.lingering_research_count() == 1
        t.join(timeout=3.0)
        db.close()
        # Late thread unblocks AFTER db.close(): must exit cleanly with no crash.
        release.set()
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert services.lingering_research_count() == 0
    finally:
        release.set()
        if thread.is_alive():
            _stop_uvicorn(server, thread, sock)
        db.close()


def test_laptop_sign_out_does_not_wait_for_running_search(tmp_path: Path) -> None:
    """Laptop sign-out answers <1s during a held search, revokes session, search still finishes."""
    entered = threading.Event()
    release = threading.Event()
    base_tavily = research._make_tavily_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                entered.set()
                release.wait(timeout=15.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    server, thread, sock, port = _start_uvicorn(app)
    native_headers = research._headers()
    try:
        # Pair a browser session.
        st, pair = _http_json(
            port, "POST", "/api/v1/auth/pairings", headers=native_headers, body={}
        )
        assert st == 201, pair
        browser_origin = {
            "Host": "127.0.0.1:8000",
            "Origin": "http://127.0.0.1:8000",
            "Sec-Fetch-Site": "same-origin",
            "X-Assistant-Client": "local-chat",
        }
        st, sess = _http_json(
            port,
            "POST",
            "/api/v1/auth/session",
            headers=browser_origin,
            body={"code": pair["code"]},
        )
        assert st == 200, sess
        browser_headers = {**browser_origin, "Authorization": f"Bearer {sess['token']}"}

        chat_id, _, run_body = _authorize_laptop_search(port, browser_headers)
        outcome: dict[str, object] = {}

        def do_search() -> None:
            st_r, data_r = _http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/research",
                headers=browser_headers,
                body=run_body,
                timeout=10.0,
            )
            outcome["status"] = st_r
            outcome["data"] = data_r

        t = threading.Thread(target=do_search, daemon=True)
        t.start()
        assert entered.wait(timeout=5.0)

        t0 = time.monotonic()
        st_out, _ = _http_json(
            port,
            "POST",
            "/api/v1/auth/session/revoke",
            headers=browser_headers,
            body={},
            timeout=2.5,
        )
        signout_elapsed = time.monotonic() - t0
        assert st_out == 204
        assert signout_elapsed < 1.0, f"sign-out waited {signout_elapsed:.3f}s"

        # Revoked browser session is rejected immediately.
        st_after, _ = _http_json(port, "GET", "/api/v1/system/status", headers=browser_headers)
        assert st_after == 401

        # Laptop search keeps today's behavior and finishes once released.
        release.set()
        t.join(timeout=5.0)
        assert outcome["status"] == 200, outcome
        assert outcome["data"]["status"] == "answered"
    finally:
        release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_two_simultaneous_laptop_searches_cannot_use_one_approval_twice(tmp_path: Path) -> None:
    """Two concurrent requests with the same approval_ref execute exactly once; second gets 409."""
    entered = threading.Event()
    release = threading.Event()
    search_count = 0
    lock = threading.Lock()
    base_tavily = research._make_tavily_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal search_count
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                with lock:
                    search_count += 1
                entered.set()
                release.wait(timeout=10.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = _authorize_laptop_search(port, headers)
        results: list[tuple[int, dict[str, object]]] = []
        res_lock = threading.Lock()
        barrier = threading.Barrier(2)

        def worker() -> None:
            barrier.wait(timeout=5.0)
            st, data = _http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/research",
                headers=headers,
                body=run_body,
                timeout=10.0,
            )
            with res_lock:
                results.append((st, data))

        t1 = threading.Thread(target=worker, daemon=True)
        t2 = threading.Thread(target=worker, daemon=True)
        t1.start()
        t2.start()
        assert entered.wait(timeout=5.0)
        # Wait briefly so the second thread definitely hits the active approval check while held.
        time.sleep(0.15)
        release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        statuses = sorted(st for st, _ in results)
        assert statuses == [200, 409], results
        assert search_count == 1
        loser = next(data for st, data in results if st == 409)
        assert loser["error"]["code"] == "RETRIEVAL_AUTH_REPLAY"
        winner = next(data for st, data in results if st == 200)
        assert winner["status"] == "answered" and winner["credits_consumed"] == 1
        assert winner["evidence_id"] is not None
    finally:
        release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


def test_workspace_retrieve_and_coding_eligibility_do_not_block_emergency_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same small threadpool fix: /retrieve and coding eligibility must not block Emergency Stop."""
    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "notes.txt").write_text("Emergency Stop documentation and notes.\n", encoding="utf-8")
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=research._make_tavily_factory(),
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    entered = threading.Event()
    release = threading.Event()
    from ai_assistant.retrieval.orchestrator import RetrievalOrchestrator

    orig_retrieve = RetrievalOrchestrator.retrieve

    def slow_retrieve(self, query, *, cancel=None):
        entered.set()
        release.wait(timeout=10.0)
        return orig_retrieve(self, query, cancel=cancel)

    monkeypatch.setattr(RetrievalOrchestrator, "retrieve", slow_retrieve)

    server, thread, sock, port = _start_uvicorn(app)
    headers = research._headers()
    try:
        st, chat = _http_json(
            port, "POST", "/api/v1/conversations", headers=headers, body={"title": "W"}
        )
        assert st == 201
        chat_id = str(chat["id"])
        t = threading.Thread(
            target=lambda: _http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/retrieve",
                headers=headers,
                body={"query": "Emergency Stop", "expected_revision": 1},
                timeout=10.0,
            ),
            daemon=True,
        )
        t.start()
        assert entered.wait(timeout=5.0)
        t0 = time.monotonic()
        stop_st, stop_data = _http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate"},
            timeout=2.5,
        )
        elapsed = time.monotonic() - t0
        assert stop_st == 200 and stop_data["stop_active"] is True
        assert elapsed < 1.0, f"Emergency Stop waited {elapsed:.3f}s behind /retrieve"
        release.set()
        t.join(timeout=5.0)
    finally:
        release.set()
        _stop_uvicorn(server, thread, sock)
        db.close()


async def test_coding_eligibility_and_projected_run_off_event_loop_for_laptop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Laptop coding _eligibility and workflow _projected do not block the event loop."""
    from test_coding_workflow_p304c import _make_demo_workspace, _mock_attestation

    from ai_assistant.api.auth import Principal
    from ai_assistant.api.coordinator import Coordinator
    from ai_assistant.api.planning import RequestPlan
    from ai_assistant.api.workflow_store import WorkflowStore

    root = _make_demo_workspace(tmp_path)
    with Database.open() as db:
        from pydantic import SecretStr

        from ai_assistant.api.services import ApprovalControls
        from ai_assistant.config import Settings
        from ai_assistant.storage.repositories import TaskRepository

        now = research.NOW
        settings = Settings.model_construct(
            local_api_token=SecretStr(TOKEN),
            app_env="test",
            default_model_provider="mock",
            database_url=":memory:",
        )
        services = Services(
            db,
            settings,
            ApprovalControls(TaskRepository(db), lambda: now),
            lambda: now,
            workspace_root=root,
            codex_attestation_fn=_mock_attestation(),
        )
        orig_elig = CodingWorkflowManager.evaluate_codex_eligibility
        entered = threading.Event()
        release = threading.Event()

        def slow_elig(self, at=None):
            entered.set()
            release.wait(timeout=5.0)
            return orig_elig(self, at)

        monkeypatch.setattr(CodingWorkflowManager, "evaluate_codex_eligibility", slow_elig)
        # Measure event-loop responsiveness during _eligibility(now, still=None).
        ticks = 0

        async def pulse() -> None:
            nonlocal ticks
            while not release.is_set():
                await asyncio.sleep(0.02)
                ticks += 1

        pt = asyncio.create_task(pulse())
        elig_task = asyncio.create_task(services._coding._eligibility(now, None))
        await asyncio.to_thread(entered.wait, 5.0)
        await asyncio.sleep(0.15)
        assert not elig_task.done()
        assert ticks >= 3, f"event loop was blocked during laptop _eligibility (ticks={ticks})"
        release.set()
        await elig_task
        await pt

        # Same check for Coordinator._projected with browser principal.
        entered.clear()
        release.clear()
        ticks = 0
        co = Coordinator(
            WorkflowStore(db, lambda: now), services, type("A", (), {"active": lambda *_: True})()
        )
        chat = services.create_chat("owner", "p")
        orig_project = co.project

        def slow_project(owner, plan):
            entered.set()
            release.wait(timeout=5.0)
            return orig_project(owner, plan)

        monkeypatch.setattr(co, "project", slow_project)
        plan = co.preview(
            "owner", RequestPlan(request_id=uuid4(), conversation_id=chat.id, objective="health")
        )
        pt2 = asyncio.create_task(pulse())
        proj_task = asyncio.create_task(co._projected(Principal("browser", 1), plan))
        await asyncio.to_thread(entered.wait, 5.0)
        await asyncio.sleep(0.15)
        assert not proj_task.done()
        assert ticks >= 3, f"event loop was blocked during laptop _projected (ticks={ticks})"
        release.set()
        await proj_task
        await pt2
