"""An answer of the search account check that comes after Emergency Stop gives no status.

The search provider is SIMULATED. Everything else is the real app with a real database.
"""

import threading
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import test_research_synthesis as research
from fastapi.testclient import TestClient
from test_live_browser_chat import _prepare_live_root
from test_research_nonblocking_stop import _app_services
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.app import create_app
from ai_assistant.retrieval import TAVILY_SEARCH_ENDPOINT, TAVILY_USAGE_ENDPOINT
from ai_assistant.storage.database import Database

pytestmark = pytest.mark.usefixtures("block_real_network")
STOP = "/api/v1/system/emergency-stop"
CHECK = "/api/v1/research/verify-account"


@pytest.mark.parametrize("moment", ["while it waits", "after the answer"])
@pytest.mark.parametrize("after", ["nothing", "stop", "stop and reset"])
def test_a_late_answer_gives_no_account_status(tmp_path: Path, after: str, moment: str) -> None:
    asked: list[str] = []
    entered, release = threading.Event(), threading.Event()
    answer = research._make_tavily_factory()

    def factory(target) -> httpx.BaseTransport:
        inner = answer(target)

        def handler(request: httpx.Request) -> httpx.Response:
            asked.append(str(request.url))
            if moment == "while it waits":
                entered.set()
                assert release.wait(20)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    root, path = _prepare_live_root(tmp_path)
    (root / "workspace").mkdir(parents=True, exist_ok=True)
    due: list[object] = []  # What still happens after the answer and before the storing.

    def clock():
        if due and asked:
            due.pop()()
        return research.NOW

    with Database.open(path, trusted_root=root) as database:
        research._seed_rates(database)
        app = create_app(
            research._make_settings(),
            database,
            clock=clock,
            workspace_root=root / "workspace",
            tavily_transport_factory=factory,
            public_http_transport_factory=research._make_html_factory(),
            public_resolver=research._resolver,
        )
        with TestClient(app, headers=research._headers()) as http:
            services = _app_services(app)

            def stop() -> None:
                if after == "nothing":
                    return
                assert http.post(STOP, json={"action": "activate"}).status_code == 200
                if after == "stop and reset":
                    seen = http.get("/api/v1/system/status").json()["stop_generation"]
                    reset = {"action": "reset", "expected_generation": seen}
                    assert http.post(STOP, json=reset).status_code == 200

            replies: list[httpx.Response] = []
            key = {"Idempotency-Key": str(uuid4())}
            if moment == "after the answer":
                due.append(stop)
            job = threading.Thread(
                target=lambda: replies.append(http.post(CHECK, json={}, headers=key))
            )
            job.start()
            if moment == "while it waits":
                assert entered.wait(10)
                stop()
                release.set()
            job.join(20)
            (reply,) = replies

            # One request to the usage page, no second try, no search, so no credit.
            assert asked == [TAVILY_USAGE_ENDPOINT] and TAVILY_SEARCH_ENDPOINT not in asked
            stored = database.read(
                lambda c: c.execute(
                    "SELECT count(*) FROM audit_events WHERE event_code='tavily_account_verified'"
                ).fetchone()[0]
            )
            if after == "nothing":  # The other cases really measure the stop.
                assert reply.status_code == 200 and stored == 1
                assert services._tavily_account is not None and services._account_checks
                return
            status, code = (
                (503, "STOP_ACTIVE") if after == "stop" else (409, "TAVILY_VERIFICATION_REQUIRED")
            )
            assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)
            assert services._tavily_account is None and not services._account_checks
            assert stored == 0

            # So no search can be approved with it.
            if after == "stop and reset":
                chat = http.post("/api/v1/conversations", json={"title": "Late"}).json()
                scope = {
                    "query": research.QUERY_PEP,
                    "expected_revision": chat["revision"],
                    "allowed_domains": ["peps.python.org"],
                    "allowed_origins": research.ORIGINS,
                    "max_search_results": 3,
                    "max_pages_to_fetch": 1,
                    "max_https_requests": 2,
                    "confirmed": True,
                }
                refused = http.post(
                    f"/api/v1/conversations/{chat['id']}/research/authorize", json=scope
                )
                assert refused.json()["error"]["code"] == "TAVILY_VERIFICATION_REQUIRED"
                assert asked == [TAVILY_USAGE_ENDPOINT]
