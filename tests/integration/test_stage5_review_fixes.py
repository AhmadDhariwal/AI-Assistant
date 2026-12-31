"""Failing-first regression tests for the fresh-reviewer audit of 68206c3..HEAD."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import test_research_nonblocking_stop as nb
import test_research_synthesis as research
from pydantic import SecretStr
from test_coding_workflow_p304c import _make_demo_workspace, _mock_attestation
from test_live_browser_chat import TOKEN, _prepare_live_root
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.app import create_app
from ai_assistant.api.schemas import (
    CodingApprovalActionRequest,
    CodingFileChangeView,
    CodingTaskCreateRequest,
    CodingVerificationView,
    ResearchAuthorizeRequest,
    ResearchExecuteRequest,
)
from ai_assistant.api.services import ApprovalControls, Services
from ai_assistant.coding.workflow import (
    CODEX_PROFILE_KEY,
    CodexEligibility,
    CodingWorkflowManager,
)
from ai_assistant.config import Settings
from ai_assistant.llm.profiles import get_reviewed_profile
from ai_assistant.retrieval import TAVILY_SEARCH_ENDPOINT, TAVILY_USAGE_ENDPOINT, ValidatedTarget
from ai_assistant.retrieval.admission import (
    BoundSearchQuery,
    LiveResearchAuthorization,
    consume_live_research_authorization,
    register_live_research_authorization,
)
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import (
    ExternalAdmissionContext,
    FixtureLoopbackPolicy,
    GuardedHttpFetcher,
    NetworkLimits,
    PinnedIpHttpTransport,
    PublicNetworkPolicy,
)
from ai_assistant.retrieval.search_adapter import SearchLimits, SearchQuery, SearchRequest
from ai_assistant.retrieval.tavily import TavilySearchAdapter
from ai_assistant.storage.database import Database
from ai_assistant.storage.repositories import TaskRepository

pytestmark = pytest.mark.usefixtures("block_real_network")


def test_abandoned_search_threads_cannot_pile_up_unboundedly(tmp_path: Path) -> None:
    """Finding F1 (High): lingering abandoned search threads are bounded; excess calls fail 503."""
    entered: list[threading.Event] = []
    release = threading.Event()
    call_count = 0
    count_lock = threading.Lock()
    base_tavily = research._make_tavily_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                ev = threading.Event()
                with count_lock:
                    call_count += 1
                    entered.append(ev)
                ev.set()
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
    services = nb._app_services(app)
    server, thread, sock, port = nb._start_uvicorn(app)
    headers = research._headers()
    try:
        # Abandon 2 blocked searches via Emergency Stop + reset.
        for _ in range(2):
            chat_id, _, run_body = nb._authorize_laptop_search(port, headers)
            before_n = len(entered)
            t = threading.Thread(
                target=lambda c=chat_id, b=run_body: nb._http_json(
                    port,
                    "POST",
                    f"/api/v1/conversations/{c}/research",
                    headers=headers,
                    body=b,
                    timeout=10.0,
                ),
                daemon=True,
            )
            t.start()
            deadline = time.monotonic() + 5.0
            while len(entered) <= before_n and time.monotonic() < deadline:
                time.sleep(0.02)
            assert len(entered) > before_n
            st, stop_data = nb._http_json(
                port,
                "POST",
                "/api/v1/system/emergency-stop",
                headers=headers,
                body={"action": "activate"},
            )
            assert st == 200
            t.join(timeout=3.0)
            assert not t.is_alive()
            st_reset, _ = nb._http_json(
                port,
                "POST",
                "/api/v1/system/emergency-stop",
                headers=headers,
                body={"action": "reset", "expected_generation": stop_data["stop_generation"]},
            )
            assert st_reset == 200

        assert services.lingering_research_count() == 2

        # A 3rd search must be refused immediately without starting a thread or consuming its auth.
        chat_id3, grant3, run_body3 = nb._authorize_laptop_search(port, headers)
        assert services._tavily_account is not None
        credits_before_third = services._tavily_account.remaining_credits
        st3, body3 = nb._http_json(
            port,
            "POST",
            f"/api/v1/conversations/{chat_id3}/research",
            headers=headers,
            body=run_body3,
            timeout=3.0,
        )
        assert st3 == 503, body3
        assert call_count == 2
        assert services.lingering_research_count() == 2
        assert services._tavily_account.remaining_credits == credits_before_third
        assert UUID(str(grant3["approval_ref"])) in services._research_auths

        # Once lingering searches exit, the unused authorization can run cleanly.
        release.set()
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert services.lingering_research_count() == 0
        st3_retry, body3_retry = nb._http_json(
            port,
            "POST",
            f"/api/v1/conversations/{chat_id3}/research",
            headers=headers,
            body=run_body3,
            timeout=5.0,
        )
        assert st3_retry == 200 and body3_retry["status"] == "answered", body3_retry
    finally:
        release.set()
        nb._stop_uvicorn(server, thread, sock)
        db.close()


def test_abandoned_search_never_touches_database_after_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding F2 (High): once abandoned and db closed, a late search thread makes 0 DB calls."""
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

    closed_flag = threading.Event()
    db_calls_after_close: list[str] = []
    orig_read = db.read
    orig_write = db.write

    def tracked_read(op):
        if closed_flag.is_set():
            db_calls_after_close.append("read")
        return orig_read(op)

    def tracked_write(op):
        if closed_flag.is_set():
            db_calls_after_close.append("write")
        return orig_write(op)

    monkeypatch.setattr(db, "read", tracked_read)
    monkeypatch.setattr(db, "write", tracked_write)

    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=ws,
        tavily_transport_factory=tavily_factory,
        public_http_transport_factory=research._make_html_factory(),
        public_resolver=research._resolver,
    )
    services = nb._app_services(app)
    server, thread, sock, port = nb._start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = nb._authorize_laptop_search(port, headers, max_pages_to_fetch=1)

        def do_search() -> None:
            try:
                nb._http_json(
                    port,
                    "POST",
                    f"/api/v1/conversations/{chat_id}/research",
                    headers=headers,
                    body=run_body,
                    timeout=10.0,
                )
            except Exception:
                pass

        t = threading.Thread(target=do_search, daemon=True)
        t.start()
        assert entered.wait(timeout=5.0)
        nb._stop_uvicorn(server, thread, sock)
        t.join(timeout=3.0)
        assert services.lingering_research_count() == 1
        db.close()
        closed_flag.set()

        # Unblock Tavily after DB is closed: the lingering worker must NOT touch DB at all.
        release.set()
        deadline = time.monotonic() + 5.0
        while services.lingering_research_count() > 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert services.lingering_research_count() == 0
        assert db_calls_after_close == [], f"Late thread hit closed DB: {db_calls_after_close}"
    finally:
        release.set()
        if thread.is_alive():
            nb._stop_uvicorn(server, thread, sock)
        db.close()


def test_record_completion_race_cannot_touch_db_after_abandon_returns(tmp_path: Path) -> None:
    """Finding F2 (High): abandoned lease rejects late worker DB writes and claim_* DB reads."""
    root, db_path = _prepare_live_root(tmp_path)
    db = Database(db_path, trusted_root=root)
    try:
        auth = LiveResearchAuthorization(
            approval_ref=uuid4(),
            owner="owner",
            subject=uuid4(),
            allow_public_search=True,
            search_provider_id="tavily",
            allowed_queries=(BoundSearchQuery(text="q", allowed_domains=(), max_results=1),),
            max_search_requests=1,
            max_search_credits=1,
            allow_public_https_fetch=True,
            allowed_origins=("https://peps.python.org",),
            max_https_requests=1,
            expires_at=research.NOW + timedelta(minutes=5),
        )
        register_live_research_authorization(db, auth, clock=lambda: research.NOW)
        lease = consume_live_research_authorization(db, auth, clock=lambda: research.NOW)
        lease.mark_search_dispatched()
        lease.record_search_settled(1)

        # Simulate abandon_and_summarize() completing on the event loop before worker finishes.
        lease.abandon_and_summarize()
        db_ops: list[str] = []
        orig_read = db.read
        orig_write = db.write

        def counting_read(op):
            db_ops.append("read")
            return orig_read(op)

        def counting_write(op):
            db_ops.append("write")
            return orig_write(op)

        db.read = counting_read  # type: ignore[method-assign]
        db.write = counting_write  # type: ignore[method-assign]

        # Worker calls to claim_* and record_completion() must NOT touch DB once abandoned!
        with pytest.raises(RetrievalError, match="RETRIEVAL_CANCELLED"):
            lease.claim_https_request("https://peps.python.org", now=research.NOW)
        with pytest.raises(RetrievalError, match="RETRIEVAL_CANCELLED"):
            lease.claim_search(
                SearchQuery(text="q", allowed_domains=()),
                max_results=1,
                provider_id="tavily",
                now=research.NOW,
            )
        lease.record_completion(clock=lambda: research.NOW)
        assert db_ops == [], f"Abandoned lease touched DB from worker path: {db_ops}"

        # Explicit abandoner completion call writes exactly once, and repeat is a no-op.
        lease.record_completion(clock=lambda: research.NOW, allow_abandoned=True)
        assert db_ops == ["write"]
        lease.record_completion(clock=lambda: research.NOW, allow_abandoned=True)
        assert db_ops == ["write"]

        # Concurrency check: if a worker is already inside record_completion's DB write,
        # an abandoner's record_completion waits for that write to finish before returning.
        auth2 = LiveResearchAuthorization(
            approval_ref=uuid4(),
            owner="owner",
            subject=uuid4(),
            allow_public_search=True,
            search_provider_id="tavily",
            allowed_queries=(BoundSearchQuery(text="q", allowed_domains=(), max_results=1),),
            max_search_requests=1,
            max_search_credits=1,
            expires_at=research.NOW + timedelta(minutes=5),
        )
        db.read = orig_read  # type: ignore[method-assign]
        db.write = orig_write  # type: ignore[method-assign]
        register_live_research_authorization(db, auth2, clock=lambda: research.NOW)
        lease2 = consume_live_research_authorization(db, auth2, clock=lambda: research.NOW)

        in_write = threading.Event()
        release_write = threading.Event()
        write_finished = threading.Event()

        def slow_write(op):
            in_write.set()
            release_write.wait(timeout=5.0)
            try:
                return orig_write(op)
            finally:
                write_finished.set()

        db.write = slow_write  # type: ignore[method-assign]
        worker = threading.Thread(
            target=lambda: lease2.record_completion(clock=lambda: research.NOW),
            daemon=True,
        )
        worker.start()
        assert in_write.wait(timeout=3.0)

        abandoner_done = threading.Event()

        def abandoner() -> None:
            lease2.abandon_and_summarize()
            lease2.record_completion(clock=lambda: research.NOW, allow_abandoned=True)
            abandoner_done.set()

        ab_thread = threading.Thread(target=abandoner, daemon=True)
        ab_thread.start()
        # Abandoner MUST block until worker's in-flight DB write completes.
        assert not abandoner_done.wait(timeout=0.15)
        release_write.set()
        assert abandoner_done.wait(timeout=3.0)
        assert write_finished.is_set()
        worker.join(timeout=3.0)
    finally:
        db.close()


def test_zero_credit_and_429_tavily_responses_are_not_flipped_to_uncertain_on_stop(
    tmp_path: Path,
) -> None:
    """Finding F3 (Medium): 0-credit, 429, and 2-search leases record credits accurately once."""
    page_entered = threading.Event()
    page_release = threading.Event()
    base_html = research._make_html_factory()

    def tavily_zero_credit(target: ValidatedTarget) -> httpx.BaseTransport:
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
                            "content": "PEP 695 syntax.",
                        }
                    ],
                    "request_id": "tvly-zero-credit",
                    "usage": {"credits": 0},
                }
            ).encode()
            return httpx.Response(200, stream=httpx.ByteStream(payload))

        return httpx.MockTransport(handler)

    def slow_html(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_html(target)

        def handler(request: httpx.Request) -> httpx.Response:
            page_entered.set()
            page_release.wait(timeout=15.0)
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
        tavily_transport_factory=tavily_zero_credit,
        public_http_transport_factory=slow_html,
        public_resolver=research._resolver,
    )
    services = nb._app_services(app)
    server, thread, sock, port = nb._start_uvicorn(app)
    headers = research._headers()
    try:
        chat_id, _, run_body = nb._authorize_laptop_search(port, headers, max_pages_to_fetch=1)
        assert services._tavily_account is not None
        credits_before = services._tavily_account.remaining_credits

        t = threading.Thread(
            target=lambda: nb._http_json(
                port,
                "POST",
                f"/api/v1/conversations/{chat_id}/research",
                headers=headers,
                body=run_body,
                timeout=10.0,
            ),
            daemon=True,
        )
        t.start()
        assert page_entered.wait(timeout=5.0)
        st, stop_data = nb._http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate"},
        )
        assert st == 200
        t.join(timeout=3.0)
        assert not t.is_alive()

        # Case 1: Tavily explicitly returned usage.credits == 0; Stop must NOT fabricate uncertain!
        assert services._tavily_account.remaining_credits == credits_before
        codes = nb._audit_codes(db)
        assert not any(code == "live_research_credit_uncertain" for code, _ in codes), codes
        assert any(
            code == "live_research_run_completed"
            and "credits_settled:0" in refs
            and "credits_uncertain:0" in refs
            for code, refs in codes
        ), codes

        # Reset Emergency Stop so direct lease/Tavily checks can run on the same DB.
        st_r, _ = nb._http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "reset", "expected_generation": stop_data["stop_generation"]},
        )
        assert st_r == 200

        # Case 2: Tavily HTTP 429 must mark the search as NOT used so abandon stays 0 uncertain.
        auth_429 = LiveResearchAuthorization(
            approval_ref=uuid4(),
            owner="owner",
            subject=uuid4(),
            allow_public_search=True,
            search_provider_id="tavily",
            allowed_queries=(
                BoundSearchQuery(text="rate limited", allowed_domains=(), max_results=1),
            ),
            max_search_requests=1,
            max_search_credits=1,
            expires_at=research.NOW + timedelta(minutes=5),
        )
        register_live_research_authorization(db, auth_429, clock=lambda: research.NOW)
        lease_429 = consume_live_research_authorization(db, auth_429, clock=lambda: research.NOW)
        adapter_429 = TavilySearchAdapter(
            SecretStr("tvly-dev-test-key-0123456789"),
            live_lease=lease_429,
            resolver=research._resolver,
            transport_factory=lambda _t: httpx.MockTransport(lambda _r: httpx.Response(429)),
            clock=lambda: research.NOW,
        )
        with pytest.raises(RetrievalError, match="RETRIEVAL_QUOTA_OR_RATE_LIMITED"):
            adapter_429.search(
                SearchRequest(
                    owner="owner",
                    subject=auth_429.subject,
                    provider_id="tavily",
                    query=SearchQuery(text="rate limited", allowed_domains=()),
                    explicit_intent=True,
                    egress_approved=True,
                    expires_at=auth_429.expires_at,
                    limits=SearchLimits(max_results=1, timeout_seconds=5.0),
                )
            )
        snap_429 = lease_429.abandon_and_summarize()
        assert snap_429.credits_consumed == 0
        assert snap_429.credits_uncertain == 0

        # Case 3: Multi-search lease: search 1 settled (1), search 2 abandoned -> (1, 1).
        auth_two = LiveResearchAuthorization(
            approval_ref=uuid4(),
            owner="owner",
            subject=uuid4(),
            allow_public_search=True,
            search_provider_id="tavily",
            allowed_queries=(BoundSearchQuery(text="two", allowed_domains=(), max_results=1),),
            max_search_requests=2,
            max_search_credits=2,
            expires_at=research.NOW + timedelta(minutes=5),
        )
        register_live_research_authorization(db, auth_two, clock=lambda: research.NOW)
        lease_two = consume_live_research_authorization(db, auth_two, clock=lambda: research.NOW)
        lease_two.mark_search_dispatched()
        lease_two.record_search_settled(1)
        lease_two.mark_search_dispatched()
        snap_two = lease_two.abandon_and_summarize()
        assert snap_two.credits_consumed == 1
        assert snap_two.credits_uncertain == 1
    finally:
        page_release.set()
        nb._stop_uvicorn(server, thread, sock)
        db.close()


def test_pinned_transport_not_leaked_and_protocol_errors_mapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding F4a (Medium): cancel before request never leaks PinnedIpHttpTransport watcher."""
    created_transports: list[PinnedIpHttpTransport] = []
    orig_init = PinnedIpHttpTransport.__init__

    def tracking_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        created_transports.append(self)

    monkeypatch.setattr(PinnedIpHttpTransport, "__init__", tracking_init)

    # 1) Real PinnedIpHttpTransport path (no transport_factory): cancel triggered in resolver
    # MUST NOT leave a running cancel-watcher thread behind.
    policy_loop = FixtureLoopbackPolicy(
        allowed_ports=frozenset({19876}),
        allowed_hostnames=("127.0.0.1",),
        allow_http=True,
        allow_https=False,
        limits=NetworkLimits(max_redirects=2, timeout_seconds=5.0, max_requests=3),
    )
    cancel = threading.Event()

    def cancelling_resolver(host: str, port: int) -> list[str]:
        cancel.set()
        return ["127.0.0.1"]

    fetcher = GuardedHttpFetcher(
        policy_loop, resolver=cancelling_resolver, clock=lambda: research.NOW
    )
    admission = ExternalAdmissionContext(
        owner="owner",
        subject=uuid4(),
        explicit_intent=True,
        egress_approved=True,
        expires_at=research.NOW + timedelta(minutes=2),
    )
    with pytest.raises(RetrievalError, match="RETRIEVAL_CANCELLED"):
        fetcher.fetch("http://127.0.0.1:19876/page", admission, cancel=cancel)
    assert all(t._done.is_set() for t in created_transports), (
        "PinnedIpHttpTransport watcher leaked!"
    )


def test_pinned_transport_maps_remote_protocol_error_and_repins_redirects() -> None:
    """Finding F4b (Medium): RemoteProtocolError is mapped to RetrievalError; redirects re-pin."""
    admission = ExternalAdmissionContext(
        owner="owner",
        subject=uuid4(),
        explicit_intent=True,
        egress_approved=True,
        expires_at=research.NOW + timedelta(minutes=2),
    )

    # 2) Peer disconnect without headers on real PinnedIpHttpTransport MUST raise RetrievalError,
    # never raw httpcore.RemoteProtocolError.
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(4)

    def close_immediately() -> None:
        try:
            srv.settimeout(5.0)
            conn, _ = srv.accept()
            conn.recv(4096)
            conn.close()
        finally:
            srv.close()

    st = threading.Thread(target=close_immediately, daemon=True)
    st.start()
    policy_close = FixtureLoopbackPolicy(
        allowed_ports=frozenset({port}),
        allowed_hostnames=("127.0.0.1",),
        allow_http=True,
        allow_https=False,
        limits=NetworkLimits(max_redirects=1, timeout_seconds=5.0, max_requests=2),
    )
    fetcher_close = GuardedHttpFetcher(policy_close, clock=lambda: research.NOW)
    with pytest.raises(RetrievalError, match="RETRIEVAL_NETWORK_ERROR"):
        fetcher_close.fetch(f"http://127.0.0.1:{port}/drop", admission)
    st.join(timeout=2.0)

    # 3) Each redirect hop re-validates & re-pins its own target IP and blocks private redirects.
    public_policy = PublicNetworkPolicy(
        allowed_origins=("https://peps.python.org", "https://docs.python.org"),
        allow_http_public=False,
        limits=NetworkLimits(max_redirects=2, timeout_seconds=5.0, max_requests=3),
    )
    pinned_targets: list[tuple[str, str]] = []

    def multi_resolver(host: str, port: int) -> list[str]:
        if host == "peps.python.org":
            return ["93.184.216.34"]
        if host == "docs.python.org":
            return ["151.101.0.223"]
        return ["127.0.0.1"]

    def redirect_transport(target: ValidatedTarget) -> httpx.BaseTransport:
        pinned_targets.append((target.host, target.pinned_ip))
        if target.host == "peps.python.org":
            return httpx.MockTransport(
                lambda _: httpx.Response(
                    302, headers={"location": "https://docs.python.org/3/index.html"}
                )
            )
        return httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                headers={"content-type": "text/html"},
                stream=httpx.ByteStream(b"<html><body>Pinned hop 2</body></html>"),
            )
        )

    fetcher2 = GuardedHttpFetcher(
        public_policy,
        resolver=multi_resolver,
        transport_factory=redirect_transport,
        clock=lambda: research.NOW,
    )
    res = fetcher2.fetch("https://peps.python.org/pep-0695/", admission)
    assert res.pinned_ip == "151.101.0.223"
    assert pinned_targets == [
        ("peps.python.org", "93.184.216.34"),
        ("docs.python.org", "151.101.0.223"),
    ]

    # Redirect to private IP / unapproved origin is blocked before hop 2 connects.
    hop2_called = False

    def bad_redirect_transport(target: ValidatedTarget) -> httpx.BaseTransport:
        nonlocal hop2_called
        if target.host == "peps.python.org":
            return httpx.MockTransport(
                lambda _: httpx.Response(302, headers={"location": "https://127.0.0.1/secret"})
            )
        hop2_called = True
        return httpx.MockTransport(lambda _: httpx.Response(200))

    fetcher3 = GuardedHttpFetcher(
        public_policy,
        resolver=multi_resolver,
        transport_factory=bad_redirect_transport,
        clock=lambda: research.NOW,
    )
    with pytest.raises(RetrievalError, match="RETRIEVAL_(EGRESS|SSRF)_DENIED"):
        fetcher3.fetch("https://peps.python.org/pep-0695/", admission)
    assert not hop2_called


def test_real_socket_cancel_during_waiting_reading_and_redirect() -> None:
    """Verify real PinnedIpHttpTransport cancels quickly during waiting, reading, and redirect."""

    def run_socket_case(handler, *, path: str = "/start") -> tuple[bool, float, str]:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(4)
        entered = threading.Event()
        stop_srv = threading.Event()

        def serve() -> None:
            try:
                srv.settimeout(5.0)
                handler(srv, port, entered, stop_srv)
            except Exception:
                pass
            finally:
                srv.close()

        st = threading.Thread(target=serve, daemon=True)
        st.start()
        policy = FixtureLoopbackPolicy(
            allowed_ports=frozenset({port}),
            allowed_hostnames=("127.0.0.1",),
            allow_http=True,
            allow_https=False,
            limits=NetworkLimits(max_redirects=2, timeout_seconds=5.0, max_requests=3),
        )
        fetcher = GuardedHttpFetcher(policy, clock=lambda: research.NOW)
        cancel = threading.Event()
        adm = ExternalAdmissionContext(
            owner="owner",
            subject=uuid4(),
            explicit_intent=True,
            egress_approved=True,
            expires_at=research.NOW + timedelta(minutes=2),
        )
        result: list[str] = []

        def worker() -> None:
            try:
                fetcher.fetch(f"http://127.0.0.1:{port}{path}", adm, cancel=cancel)
                result.append("OK")
            except RetrievalError as exc:
                result.append(str(exc))
            except BaseException as exc:
                result.append(f"{type(exc).__name__}:{exc}")

        wt = threading.Thread(target=worker, daemon=True)
        wt.start()
        assert entered.wait(timeout=3.0)
        time.sleep(0.05)
        t0 = time.perf_counter()
        cancel.set()
        wt.join(timeout=2.0)
        dt = time.perf_counter() - t0
        stop_srv.set()
        st.join(timeout=2.0)
        return (not wt.is_alive(), dt, result[0] if result else "NONE")

    def waiting_handler(srv, port, entered, stop):
        conn, _ = srv.accept()
        with conn:
            conn.recv(4096)
            entered.set()
            stop.wait(5.0)

    def reading_handler(srv, port, entered, stop):
        conn, _ = srv.accept()
        with conn:
            conn.recv(4096)
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 5000\r\n\r\npart"
            )
            entered.set()
            stop.wait(5.0)

    def redirect_handler(srv, port, entered, stop):
        c1, _ = srv.accept()
        with c1:
            c1.recv(4096)
            c1.sendall(
                (
                    f"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:{port}/hop2\r\n"
                    "Content-Length: 0\r\n\r\n"
                ).encode()
            )
        c2, _ = srv.accept()
        with c2:
            c2.recv(4096)
            entered.set()
            stop.wait(5.0)

    for label, fn in (
        ("waiting", waiting_handler),
        ("reading", reading_handler),
        ("redirect", redirect_handler),
    ):
        exited, dt, code = run_socket_case(fn)
        assert exited, f"{label} did not exit"
        assert dt < 0.5, f"{label} took {dt:.3f}s"
        assert code == "RETRIEVAL_CANCELLED", f"{label} got {code}"


async def test_laptop_and_phone_cannot_use_one_research_approval_concurrently(
    tmp_path: Path,
) -> None:
    """Verify laptop+phone and phone+phone concurrent races on one approval_ref execute once."""
    entered = threading.Event()
    release = threading.Event()
    search_calls = 0
    call_lock = threading.Lock()
    base_tavily = research._make_tavily_factory()

    def tavily_factory(target: ValidatedTarget) -> httpx.BaseTransport:
        inner = base_tavily(target)

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal search_calls
            if str(request.url) == TAVILY_SEARCH_ENDPOINT:
                with call_lock:
                    search_calls += 1
                entered.set()
                release.wait(timeout=10.0)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, db_path = _prepare_live_root(tmp_path)
    ws = root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    with Database.open(db_path, trusted_root=root) as db:
        research._seed_rates(db)
        services = Services(
            db,
            research._make_settings(),
            ApprovalControls(TaskRepository(db), lambda: research.NOW),
            lambda: research.NOW,
            workspace_root=ws,
            tavily_transport_factory=tavily_factory,
            public_http_transport_factory=research._make_html_factory(),
            public_resolver=research._resolver,
        )
        services.verify_tavily_account("owner")
        chat = services.create_chat("owner", "Race")
        auth_req = ResearchAuthorizeRequest(
            query=research.QUERY_PEP,
            allowed_domains=["peps.python.org", "docs.python.org"],
            allowed_origins=research.ORIGINS,
            max_search_results=3,
            max_pages_to_fetch=0,
            max_https_requests=0,
            expected_revision=1,
            confirmed=True,
        )
        grant = services.authorize_public_research("owner", chat.id, auth_req, session="phone:1:s1")
        run_req = ResearchExecuteRequest(
            approval_ref=grant.approval_ref,
            binding_digest=grant.binding_digest,
            query=research.QUERY_PEP,
            allowed_domains=["peps.python.org", "docs.python.org"],
            allowed_origins=research.ORIGINS,
            max_search_results=3,
            max_pages_to_fetch=0,
            expected_revision=1,
        )

        t_phone = asyncio.create_task(
            services.execute_public_research(
                "owner", chat.id, run_req, session="phone:1:s1", still=lambda: True
            )
        )
        t_laptop = asyncio.create_task(
            services.execute_public_research("owner", chat.id, run_req, session="native")
        )
        t_phone_dup = asyncio.create_task(
            services.execute_public_research(
                "owner", chat.id, run_req, session="phone:1:s1", still=lambda: True
            )
        )
        await asyncio.to_thread(entered.wait, 5.0)
        await asyncio.sleep(0.1)
        release.set()
        results = await asyncio.gather(t_phone, t_laptop, t_phone_dup, return_exceptions=True)
        successes = [r for r in results if not isinstance(r, BaseException)]
        errors = [r for r in results if isinstance(r, BaseException)]
        assert len(successes) == 1
        assert len(errors) == 2
        assert search_calls == 1
        assert all(
            isinstance(e, RetrievalError)
            and str(e) in {"RETRIEVAL_AUTH_INVALID", "RETRIEVAL_AUTH_REPLAY"}
            for e in errors
        ), errors


def _stub_codex_eligible(monkeypatch: pytest.MonkeyPatch, on_elig=None) -> None:
    att = _mock_attestation()()

    def _elig(self, at=None) -> CodexEligibility:
        if on_elig is not None:
            on_elig()
        return CodexEligibility(
            execution_permitted=True,
            os_isolation_verified=True,
            simulated_provider=True,
            attestation=att,
            available_micro_usd=27_000_000,
            rate_id=str(get_reviewed_profile(CODEX_PROFILE_KEY, self._clock()).pricing.revision.id),
        )

    async def _noop_run(self, state, _att) -> None:
        return None

    monkeypatch.setattr(CodingWorkflowManager, "evaluate_codex_eligibility", _elig)
    monkeypatch.setattr(CodingWorkflowManager, "_run_isolated_execution", _noop_run)


async def test_laptop_execution_approval_rechecks_expiry_after_threaded_eligibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding F5 (Medium): laptop decide_execution rejects approval expired during _eligibility."""
    root = _make_demo_workspace(tmp_path)
    clock_now = [research.NOW]
    advance_clock = [False]

    def on_elig() -> None:
        if advance_clock[0]:
            clock_now[0] = clock_now[0] + timedelta(minutes=20)

    _stub_codex_eligible(monkeypatch, on_elig=on_elig)
    with Database.open() as db:
        settings = Settings.model_construct(
            local_api_token=SecretStr(TOKEN),
            app_env="test",
            default_model_provider="mock",
            database_url=":memory:",
        )
        services = Services(
            db,
            settings,
            ApprovalControls(TaskRepository(db), lambda: clock_now[0]),
            lambda: clock_now[0],
            workspace_root=root,
        )
        ws_id = services.list_coding_agents().workspaces[0].workspace_id
        task = services.create_coding_task(
            "owner",
            CodingTaskCreateRequest(
                agent_id="codex",
                workspace_id=ws_id,
                goal="Fix discount bug",
                target_paths=["pricing_calc.py"],
                verification_profile="unittest",
                requested_spend_cap_micro_usd=50_000,
            ),
        )
        advance_clock[0] = True
        with pytest.raises(Exception) as exc_info:
            await services._coding.decide_execution(
                "owner",
                UUID(task.task_id),
                CodingApprovalActionRequest(
                    approval_id=UUID(task.execution_approval.approval_id),
                    decision="approve",
                    fingerprint=task.execution_approval.fingerprint,
                ),
                still=None,
            )
        assert getattr(exc_info.value, "status", None) == 410
        assert getattr(exc_info.value, "code", None) == "APPROVAL_EXPIRED"


async def test_laptop_and_phone_cannot_consume_one_coding_execution_approval_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent laptop + phone decide_execution on one approval_id executes exactly once."""
    root = _make_demo_workspace(tmp_path)
    both_in_elig = threading.Barrier(2, timeout=5.0)
    use_barrier = [False]

    def on_elig() -> None:
        if use_barrier[0]:
            both_in_elig.wait()

    _stub_codex_eligible(monkeypatch, on_elig=on_elig)
    with Database.open() as db:
        settings = Settings.model_construct(
            local_api_token=SecretStr(TOKEN),
            app_env="test",
            default_model_provider="mock",
            database_url=":memory:",
        )
        services = Services(
            db,
            settings,
            ApprovalControls(TaskRepository(db), lambda: research.NOW),
            lambda: research.NOW,
            workspace_root=root,
        )
        ws_id = services.list_coding_agents().workspaces[0].workspace_id
        task = services.create_coding_task(
            "owner",
            CodingTaskCreateRequest(
                agent_id="codex",
                workspace_id=ws_id,
                goal="Fix discount bug",
                target_paths=["pricing_calc.py"],
                verification_profile="unittest",
                requested_spend_cap_micro_usd=50_000,
            ),
        )
        req = CodingApprovalActionRequest(
            approval_id=UUID(task.execution_approval.approval_id),
            decision="approve",
            fingerprint=task.execution_approval.fingerprint,
        )
        use_barrier[0] = True
        res_laptop, res_phone = await asyncio.gather(
            services._coding.decide_execution("owner", UUID(task.task_id), req, still=None),
            services._coding.decide_execution("owner", UUID(task.task_id), req, still=lambda: True),
            return_exceptions=True,
        )
        ok = [r for r in (res_laptop, res_phone) if not isinstance(r, BaseException)]
        err = [r for r in (res_laptop, res_phone) if isinstance(r, BaseException)]
        assert len(ok) == 1
        assert len(err) == 1
        await services._coding.shutdown()


def test_coding_detail_view_never_sees_torn_state_under_concurrent_prepare_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding F6 (Medium): threadpool _detail_view never sees torn apply_approval/status state."""
    root = _make_demo_workspace(tmp_path)
    _stub_codex_eligible(monkeypatch)
    with Database.open() as db:
        settings = Settings.model_construct(
            local_api_token=SecretStr(TOKEN),
            app_env="test",
            default_model_provider="mock",
            database_url=":memory:",
        )
        services = Services(
            db,
            settings,
            ApprovalControls(TaskRepository(db), lambda: research.NOW),
            lambda: research.NOW,
            workspace_root=root,
        )
        ws_id = services.list_coding_agents().workspaces[0].workspace_id
        task = services.create_coding_task(
            "owner",
            CodingTaskCreateRequest(
                agent_id="codex",
                workspace_id=ws_id,
                goal="Fix discount bug",
                target_paths=["pricing_calc.py"],
                verification_profile="unittest",
                requested_spend_cap_micro_usd=50_000,
            ),
        )
        state = services._coding._state[UUID(task.task_id)]
        assert hasattr(services._coding, "_state_lock")

        state.status = "running"
        state.staged_changes = (
            CodingFileChangeView(
                path="pricing_calc.py",
                kind="modify",
                before_sha256="a" * 64,
                after_sha256="b" * 64,
                size_bytes=42,
                added_lines=1,
                removed_lines=1,
                unified_diff=(
                    "--- a/pricing_calc.py\n+++ b/pricing_calc.py\n@@ -1 +1 @@\n-old\n+new\n"
                ),
            ),
        )
        state.verification = CodingVerificationView(
            profile="unittest",
            passed=True,
            exit_code=0,
            duration_ms=10,
            output_excerpt="OK",
        )

        stop = threading.Event()
        errors: list[BaseException] = []

        def reader() -> None:
            while not stop.is_set():
                try:
                    detail = services._coding._detail_view(state, None)
                    if detail.status == "ready_for_review":
                        assert detail.apply_approval is not None
                        assert detail.patch_digest is not None
                except BaseException as exc:
                    errors.append(exc)
                    return

        rt = threading.Thread(target=reader, daemon=True)
        rt.start()
        try:
            services._coding._prepare_review(state)
            for i in range(40):
                services._coding._emit(state, "ready_for_review", f"tick {i}")
        finally:
            stop.set()
            rt.join(timeout=5.0)
        assert errors == [], errors
