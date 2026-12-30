"""Offline HTTP contract and browser-session acceptance tests."""

import asyncio
import json
import os
import selectors
import sys
from base64 import urlsafe_b64encode
from collections.abc import Iterator
from datetime import UTC, datetime
from time import sleep
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ai_assistant.api import __main__ as api_cli
from ai_assistant.api.app import create_app
from ai_assistant.api.events import EventData, EventHub
from ai_assistant.api.schemas import ApprovalDecision, ApprovalView, StopRequest, StopResponse
from ai_assistant.api.services import InertControls
from ai_assistant.config import ConfigurationError, Settings
from ai_assistant.storage.database import Database

BASE = "http://127.0.0.1:8000"
TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
NATIVE = {"Authorization": "Bearer " + TOKEN}
BROWSER = {
    "Origin": BASE,
    "X-Assistant-Client": "local-chat",
    "Sec-Fetch-Site": "same-origin",
}


class Clock:
    seconds = datetime(2026, 12, 7, tzinfo=UTC).timestamp()

    def time(self) -> float:
        return self.seconds

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.seconds, UTC)


class _PollingSelector(selectors.SelectSelector):
    """Let offline Windows tests receive executor callbacks without a TCP self-pipe."""

    def select(self, timeout: float | None = None):
        if not self.get_map():
            sleep(0.005 if timeout is None else min(0.005, timeout))
            return []
        return super().select(timeout)


class _OfflineWindowsLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        super().__init__(_PollingSelector())

    def _make_self_pipe(self) -> None:
        pass

    def _close_self_pipe(self) -> None:
        pass

    def _write_to_self(self) -> None:
        pass


def _loop() -> asyncio.AbstractEventLoop:
    return _OfflineWindowsLoop() if os.name == "nt" else asyncio.new_event_loop()


BACKEND = {"loop_factory": _loop}


@pytest.fixture
def client() -> Iterator[tuple[TestClient, Clock]]:
    clock = Clock()
    with (
        Database.open() as database,
        TestClient(
            create_app(
                Settings(
                    local_api_token=TOKEN,
                    default_model_provider="mock",
                    ui_frontend="legacy",
                ),
                database,
                clock=clock.now,
                auth_clock=clock.time,
            ),
            base_url=BASE,
            backend_options=BACKEND,
        ) as http,
    ):
        yield http, clock


def _code(http: TestClient) -> str:
    response = http.post("/api/v1/auth/pairings", headers=NATIVE, json={})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    return str(response.json()["code"])


def _session(http: TestClient, code: str | None = None) -> dict[str, str]:
    result = http.post("/api/v1/auth/session", headers=BROWSER, json={"code": code or _code(http)})
    assert result.status_code == 200, result.text
    return {**BROWSER, "Authorization": "Bearer " + result.json()["token"]}


def _cli_loopback(monkeypatch, http: TestClient) -> None:
    """Route the real CLI HTTP request through the offline ASGI client."""

    class Loopback:
        def __init__(self, host: str, *, timeout: int) -> None:
            assert host == "127.0.0.1:8000" and timeout == 5

        def request(self, method, path, body, headers) -> None:
            assert (method, path, body) == ("POST", "/api/v1/auth/pairings", "{}")
            assert set(headers) == {"Authorization", "Content-Type"}
            self.response = http.request(method, path, content=body, headers=headers)
            self.status = self.response.status_code

        def getresponse(self):
            return self

        def read(self, amount: int) -> bytes:
            return self.response.content[:amount]

        def getheader(self, name: str) -> str | None:
            return self.response.headers.get(name)

        def close(self) -> None:
            pass

    monkeypatch.setattr(api_cli, "HTTPConnection", Loopback)
    monkeypatch.setattr(sys, "argv", ["api", "pair"])


def test_native_cli_uses_only_its_owner_token_and_gets_a_one_use_code(
    client: tuple[TestClient, Clock], monkeypatch, capsys
) -> None:
    http, _ = client
    monkeypatch.setenv("LOCAL_API_TOKEN", TOKEN)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///configuration-for-a-different-process")
    _cli_loopback(monkeypatch, http)
    assert api_cli.main() == 0
    captured = capsys.readouterr()
    code = captured.out.strip()
    assert len(code) == 22 and not captured.err and TOKEN not in captured.out
    browser = _session(http, code)
    assert http.get("/api/v1/tasks", headers=browser).status_code == 200
    assert (
        http.post("/api/v1/auth/session", headers=BROWSER, json={"code": code}).status_code == 401
    )


def test_native_cli_reports_invalid_owner_token_without_disclosing_it(
    client: tuple[TestClient, Clock], monkeypatch, capsys
) -> None:
    http, _ = client
    wrong = urlsafe_b64encode(bytes(range(1, 33))).decode().rstrip("=")
    monkeypatch.setenv("LOCAL_API_TOKEN", wrong)
    _cli_loopback(monkeypatch, http)
    assert api_cli.main() == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert "HTTP 401 UNAUTHORIZED, request ID " in captured.err
    assert wrong not in captured.err and TOKEN not in captured.err


@pytest.mark.parametrize("value", (None, "synthetic-malformed", "A" * 4099))
def test_native_cli_validates_owner_token_before_sending(monkeypatch, capsys, value) -> None:
    if value is None:
        monkeypatch.delenv("LOCAL_API_TOKEN", raising=False)
    else:
        monkeypatch.setenv("LOCAL_API_TOKEN", value)
    monkeypatch.setattr(sys, "argv", ["api", "pair"])
    monkeypatch.setattr(api_cli, "HTTPConnection", lambda *args, **kw: pytest.fail("sent"))
    assert api_cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "LOCAL_API_TOKEN" in captured.err
    if value:
        assert value not in captured.err


def test_cli_diagnostics_discard_untrusted_response_fields(capsys) -> None:
    fake_secret = "SYNTHETIC_REDACTION_SENTINEL"
    packet = json.dumps(
        {
            "error": {"code": fake_secret, "message": fake_secret, "request_id": fake_secret},
        }
    ).encode()
    assert api_cli._rejected(401, packet, fake_secret) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip() == "Pairing request rejected (HTTP 401)."


@pytest.mark.parametrize(
    "bad_headers",
    (
        {"Origin": "http://localhost:8000"},
        {"Origin": "http://127.0.0.1:9000"},
        {"X-Assistant-Client": None},
        {"X-Assistant-Client": "wrong"},
        {"Sec-Fetch-Site": None},
        {"Origin": None},
    ),
)
def test_session_denies_bad_browser_metadata_without_consuming_the_code(
    client: tuple[TestClient, Clock], bad_headers: dict[str, str | None]
) -> None:
    http, _ = client
    code = _code(http)
    headers = {key: value for key, value in {**BROWSER, **bad_headers}.items() if value is not None}
    rejected = http.post("/api/v1/auth/session", headers=headers, json={"code": code})
    assert rejected.status_code == 403 and rejected.json()["error"]["code"] == "ORIGIN_DENIED"
    assert http.get("/api/v1/tasks", headers=_session(http, code)).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/tasks"),
        ("POST", "/api/v1/tasks"),
        ("GET", "/api/v1/tasks/00000000-0000-0000-0000-000000000000"),
        ("POST", "/api/v1/tasks/00000000-0000-0000-0000-000000000000/cancel"),
        ("POST", "/api/v1/tasks/00000000-0000-0000-0000-000000000000/resume"),
        ("GET", "/api/v1/tasks/00000000-0000-0000-0000-000000000000/audit"),
        ("GET", "/api/v1/approvals"),
        ("POST", "/api/v1/approvals/00000000-0000-0000-0000-000000000000/decision"),
        ("GET", "/api/v1/system/status"),
        ("POST", "/api/v1/system/emergency-stop"),
        ("GET", "/api/v1/conversations"),
        ("POST", "/api/v1/conversations"),
        ("GET", "/api/v1/conversations/00000000-0000-0000-0000-000000000000"),
        ("POST", "/api/v1/conversations/00000000-0000-0000-0000-000000000000/messages"),
        ("POST", "/api/v1/conversations/00000000-0000-0000-0000-000000000000/stop"),
        ("GET", "/api/v1/conversations/bad/turns/bad/events"),
        ("POST", "/api/v1/auth/pairings"),
        ("POST", "/api/v1/auth/session/revoke"),
    ],
)
def test_auth01_missing_or_invalid_bearer_precedes_body_parsing(
    client: tuple[TestClient, Clock],
    method: str,
    path: str,
) -> None:
    http, _ = client
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = http.request(method, path, headers=headers, content=b"invalid")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"


def test_auth01_health_and_invalid_configuration(
    client: tuple[TestClient, Clock], monkeypatch: pytest.MonkeyPatch
) -> None:
    http, _ = client
    assert http.get("/health").json() == {"status": "ok"}
    assert http.get("/api/v1/tasks", headers=NATIVE).status_code == 200
    monkeypatch.delenv("LOCAL_API_TOKEN", raising=False)
    with pytest.raises(ConfigurationError):
        Settings()


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ([("Host", "evil.invalid")], 400),
        ([("Host", "localhost:8000"), ("Host", "127.0.0.1:8000")], 400),
        ([("X-Forwarded-Host", "127.0.0.1:8000")], 400),
        ([("Origin", BASE)], 403),
        ([("Origin", "null")], 403),
        ([("X-Assistant-Client", "local-chat")], 403),
        (
            [
                ("X-Assistant-Client", "local-chat"),
                ("Origin", BASE),
                ("Sec-Fetch-Site", "same-site"),
            ],
            403,
        ),
        ([("Authorization", "Bearer invalid")], 401),
        ([("X-Big", "x" * 8192)], 431),
    ],
)
def test_auth02_host_and_origin_checks(
    client: tuple[TestClient, Clock],
    extra: list[tuple[str, str]],
    expected: int,
) -> None:
    http, _ = client
    response = http.get("/api/v1/tasks", headers=[*NATIVE.items(), *extra])
    assert response.status_code == expected
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    ("content", "media", "status"),
    [
        (b'{"instruction":"fixture"}', "text/plain", 415),
        (b'{"instruction":"fixture"}', "application/json; charset=iso-8859-1", 415),
        (b'{"instruction":"secret","instruction":"duplicate"}', "application/json", 400),
        (b'{"instruction":', "application/json", 400),
        (b'{"instruction":"fixture","metadata":{"number":NaN}}', "application/json", 400),
        (b'{"instruction":42}', "application/json", 422),
        (b'{"instruction":"fixture","hidden":"sensitive"}', "application/json", 422),
        (b" " * 32769, "application/json", 413),
    ],
)
def test_auth02_json_caps_and_redaction(
    client: tuple[TestClient, Clock],
    content: bytes,
    media: str,
    status: int,
) -> None:
    http, _ = client
    response = http.post(
        "/api/v1/tasks", headers={**NATIVE, "Content-Type": media}, content=content
    )
    assert response.status_code == status
    assert all(secret not in response.text for secret in ("sensitive", "duplicate", TOKEN))
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


def test_auth_pair_rotation_consumption_and_channel_restrictions(
    client: tuple[TestClient, Clock],
) -> None:
    http, _ = client
    old_code = _code(http)
    new_code = _code(http)
    assert (
        http.post("/api/v1/auth/session", headers=BROWSER, json={"code": old_code}).status_code
        == 401
    )
    old_session = _session(http, new_code)
    assert (
        http.post("/api/v1/auth/session", headers=BROWSER, json={"code": new_code}).status_code
        == 401
    )
    assert http.get("/api/v1/tasks", headers=old_session).status_code == 200
    assert http.get("/api/v1/tasks", headers={**BROWSER, **NATIVE}).status_code == 403
    assert http.post("/api/v1/auth/pairings", headers=old_session, json={}).status_code == 403
    replacement = _session(http)
    assert http.get("/api/v1/tasks", headers=old_session).status_code == 401
    assert http.post("/api/v1/auth/session/revoke", headers=replacement, json={}).status_code == 204
    assert http.get("/api/v1/tasks", headers=replacement).status_code == 401
    assert http.options("/api/v1/auth/session", headers=BROWSER).status_code == 403


def test_auth_pair_idle_absolute_expiry_and_throttle(client: tuple[TestClient, Clock]) -> None:
    http, clock = client
    expired = _code(http)
    clock.seconds += 60
    assert (
        http.post("/api/v1/auth/session", headers=BROWSER, json={"code": expired}).status_code
        == 401
    )
    idle = _session(http)
    clock.seconds += 900
    assert http.get("/api/v1/tasks", headers=idle).status_code == 401
    absolute = _session(http)
    for _ in range(4):
        clock.seconds += 800
        assert http.get("/api/v1/tasks", headers=absolute).status_code == 200
    clock.seconds += 400
    assert http.get("/api/v1/tasks", headers=absolute).status_code == 401
    for _ in range(5):
        _code(http)
    limit = http.post("/api/v1/auth/pairings", headers=NATIVE, json={})
    assert limit.status_code == 429 and int(limit.headers["retry-after"]) > 0


@pytest.fixture
def paused_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep worker claims out of tests that assert the exact intake checkpoint.
    from ai_assistant.runtime.worker import Worker

    async def tick(self: Worker) -> None:
        return None

    monkeypatch.setattr(Worker, "tick", tick)


def test_api01_replay_rate_limit_and_conflict(
    paused_worker: None, client: tuple[TestClient, Clock]
) -> None:
    http, _ = client
    headers = {**NATIVE, "Idempotency-Key": "fixture"}
    body = {"instruction": "synthetic"}
    created = http.post("/api/v1/tasks", headers=headers, json=body)
    assert created.status_code == 202, created.text
    for _ in range(29):
        assert http.post("/api/v1/tasks", headers=NATIVE, json=body).status_code == 202
    denied = http.post("/api/v1/tasks", headers=NATIVE, json=body)
    assert denied.status_code == 429
    replay = http.post("/api/v1/tasks", headers=headers, json=body)
    assert replay.status_code == 200 and replay.json() == created.json()
    assert (
        http.post("/api/v1/tasks", headers=headers, json={"instruction": "different"}).status_code
        == 409
    )
    page = http.get("/api/v1/tasks?status=QUEUED&limit=1&offset=29", headers=NATIVE).json()
    assert page["total"] == 30 and len(page["items"]) == 1


def test_api02_cancel_audit_and_resume_errors(
    paused_worker: None, client: tuple[TestClient, Clock]
) -> None:
    http, _ = client
    created = http.post("/api/v1/tasks", headers=NATIVE, json={"instruction": "synthetic"}).json()
    path = "/api/v1/tasks/" + created["task_id"]
    stale = http.post(
        path + "/resume", headers=NATIVE, json={"action": "retry", "expected_version": 2}
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_VERSION"
    stopped = http.post(path + "/cancel", headers=NATIVE, json={"reason": "private reason"})
    assert stopped.status_code == 202 and stopped.json()["cancellation_status"] == "requested"
    assert http.post(path + "/cancel", headers=NATIVE, json={}).json() == stopped.json()
    audit = http.get(path + "/audit", headers=NATIVE)
    assert audit.json()["total"] == 2 and "private reason" not in audit.text
    assert http.get("/api/v1/tasks?limit=0", headers=NATIVE).status_code == 422
    assert http.get("/api/v1/tasks/" + str(uuid4()), headers=NATIVE).status_code == 404


def test_chat01_history_and_chat02_reconnect_with_durable_fixture(
    client: tuple[TestClient, Clock],
) -> None:
    http, _ = client
    owner = _session(http)
    created = http.post("/api/v1/conversations", json={"title": "Sample"}, headers=owner)
    assert created.status_code == 201
    path = "/api/v1/conversations/" + created.json()["id"]
    request = {"expected_revision": 1, "text": "<img src=x onerror=alert(1)>"}
    headers = {**owner, "Idempotency-Key": "test"}
    response = http.post(path + "/messages", headers=headers, json=request)
    assert response.status_code == 202, response.text
    turn = response.json()
    assert turn["linked_task_id"] is None
    replay = http.post(path + "/messages", headers=headers, json=request)
    assert replay.status_code == 200 and replay.json() == turn
    history = http.get(path, headers=owner).json()
    assert history["messages"][0]["content"] == request["text"]
    assert len(history["messages"]) == 2
    events = http.get(turn["events_path"], headers=owner)
    assert events.status_code == 200
    assert "event: text_delta" in events.text and "event: done" in events.text
    continuation = http.get(turn["events_path"], headers={**owner, "Last-Event-ID": "2"})
    assert "id: 2\n" not in continuation.text and "id: 3\n" in continuation.text
    too_new = http.get(turn["events_path"] + "?cursor=1000", headers=owner)
    assert too_new.status_code == 409
    assert too_new.json()["error"]["code"] == "STREAM_RESYNC_REQUIRED"
    assert http.get(path, headers=owner).json() == history


class FakeControls(InertControls):
    def __init__(self) -> None:
        self.actions: list[str] = []

    def stop(self, owner: str, request: StopRequest, *, source: str | None = None) -> StopResponse:
        self.actions.append(request.action)
        return StopResponse(
            stop_active=True,
            stop_generation=1,
            cancellation_requested_count=0,
            active_local_executions=0,
            unresolved_local_executions=0,
        )

    def decision(self, owner: str, approval: UUID, request: ApprovalDecision) -> ApprovalView:
        self.actions.append(request.decision)
        return ApprovalView(
            approval_id=approval,
            task_id=uuid4(),
            step_id=uuid4(),
            version=1,
            tool_id="synthetic",
            tool_version="1",
            risk="R3",
            reviewed_args={},
            fingerprint=request.fingerprint,
            status="APPROVED",
            expires_at=datetime.now(UTC),
        )


def test_mocked_stop_and_approval_decision_delegate() -> None:
    fake = FakeControls()
    with (
        Database.open() as database,
        TestClient(
            create_app(Settings(local_api_token=TOKEN), database, controls=fake),
            base_url=BASE,
            backend_options=BACKEND,
        ) as http,
    ):
        stop = http.post(
            "/api/v1/system/emergency-stop", headers=NATIVE, json={"action": "activate"}
        )
        assert stop.status_code == 200 and stop.json()["stop_active"] is True
        reset = http.post("/api/v1/system/emergency-stop", headers=NATIVE, json={"action": "reset"})
        assert reset.status_code == 422
        approval = http.post(
            f"/api/v1/approvals/{uuid4()}/decision",
            headers=NATIVE,
            json={"decision": "approve", "expected_version": 1, "fingerprint": "a" * 64},
        )
        assert approval.status_code == 200 and approval.json()["status"] == "APPROVED"
        assert fake.actions == ["activate", "approve"]


def test_chat02_stop_wins_against_late_sse_text_and_closes_stream() -> None:
    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(_stop_race())


async def _stop_race() -> None:
    hub = EventHub()
    with Database.open() as database:
        app = create_app(Settings(local_api_token=TOKEN), database, events=hub)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http:
            chat = await http.post("/api/v1/conversations", headers=NATIVE, json={})
            path = "/api/v1/conversations/" + chat.json()["id"]
            queued = await http.post(
                path + "/messages",
                headers={**NATIVE, "Idempotency-Key": "q"},
                json={"text": "synthetic", "expected_revision": 1},
            )
            turn = queued.json()
            reader = asyncio.create_task(http.get(turn["events_path"], headers=NATIVE))
            await asyncio.sleep(0.15)
            stopped = await http.post(
                path + "/stop", headers=NATIVE, json={"turn_id": turn["turn_id"]}
            )
            assert stopped.status_code == 202
            async with hub.gate:
                assert not hub.publish(UUID(turn["turn_id"]), "text_delta", EventData(text="late"))
            stream = await asyncio.wait_for(reader, timeout=3)
            assert "event: done" in stream.text and "late" not in stream.text
            assert (
                await http.post(path + "/stop", headers=NATIVE, json={"turn_id": turn["turn_id"]})
            ).status_code == 200
            assert (await http.get("/api/v1/tasks", headers=NATIVE)).json()["total"] == 0


@pytest.mark.parametrize("end_session", ["expire", "revoke", "rotate"])
def test_active_stream_rechecks_browser_session(end_session: str) -> None:
    with asyncio.Runner(loop_factory=_loop) as runner:
        runner.run(_expired_stream(end_session))


async def _expired_stream(end_session: str) -> None:
    clock = Clock()
    hub = EventHub()
    with Database.open() as database:
        app = create_app(
            Settings(local_api_token=TOKEN),
            database,
            events=hub,
            clock=clock.now,
            auth_clock=clock.time,
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as http:

            async def pair() -> dict[str, str]:
                issued = await http.post("/api/v1/auth/pairings", headers=NATIVE, json={})
                exchanged = await http.post(
                    "/api/v1/auth/session", headers=BROWSER, json={"code": issued.json()["code"]}
                )
                return {**BROWSER, "Authorization": "Bearer " + exchanged.json()["token"]}

            browser = await pair()
            chat = (await http.post("/api/v1/conversations", headers=browser, json={})).json()
            path = "/api/v1/conversations/" + chat["id"]
            result = await http.post(
                path + "/messages",
                headers={**browser, "Idempotency-Key": "q"},
                json={"text": "synthetic", "expected_revision": 1},
            )
            turn = result.json()
            stream = asyncio.create_task(http.get(turn["events_path"], headers=browser))
            await asyncio.sleep(0.2)
            if end_session == "revoke":
                revoked = await http.post("/api/v1/auth/session/revoke", headers=browser, json={})
                assert revoked.status_code == 204
            elif end_session == "rotate":
                await pair()
            else:
                clock.seconds += 900
            async with hub.gate:
                hub.publish(UUID(turn["turn_id"]), "text_delta", EventData(text="late secret"))
                hub.publish(UUID(turn["turn_id"]), "done", EventData(status="completed"))
            response = await asyncio.wait_for(stream, timeout=3)
            assert response.status_code == 200
            assert "late secret" not in response.text and "event: done" not in response.text
            assert (await http.get(path, headers=browser)).status_code == 401


def test_chat02_old_cursor_is_rejected_before_stream_headers() -> None:
    hub = EventHub(retained=2)
    with (
        Database.open() as database,
        TestClient(
            create_app(
                Settings(
                    local_api_token=TOKEN,
                    default_model_provider="mock",
                    ui_frontend="legacy",
                ),
                database,
                events=hub,
            ),
            base_url=BASE,
            backend_options=BACKEND,
        ) as http,
    ):
        chat = http.post("/api/v1/conversations", headers=NATIVE, json={}).json()
        path = "/api/v1/conversations/" + chat["id"]
        turn = http.post(
            path + "/messages",
            headers={**NATIVE, "Idempotency-Key": "q"},
            json={"text": "synthetic", "expected_revision": 1},
        ).json()
        stale = http.get(turn["events_path"], headers={**NATIVE, "Last-Event-ID": "1"})
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "STREAM_RESYNC_REQUIRED"
        assert len(http.get(path, headers=NATIVE).json()["messages"]) == 2


def test_chat03_static_assets_and_security_headers(client: tuple[TestClient, Clock]) -> None:
    http, _ = client
    public = http.get("/")
    policy = public.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert public.headers["x-frame-options"] == "DENY"
    assert public.headers["cache-control"] == "no-store"
    assert TOKEN not in public.text
    script = http.get("/assets/chat.js").text
    assert "textContent" in script and "fetch(" in script
    assert 'addEventListener("input"' in script and 'addEventListener("keydown"' in script
    assert ".trim().length" in script
    assert not any(sink in script for sink in ("innerHTML", "localStorage", "sessionStorage"))
    assert http.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    with pytest.raises(ValidationError):
        EventData.model_validate({"status": "accepted", "reasoning": "hidden"})


def test_chat04_stop_queued_turn_allows_followup_message(
    client: tuple[TestClient, Clock],
) -> None:
    http, _ = client
    owner = _session(http)
    chat = http.post("/api/v1/conversations", json={}, headers=owner).json()
    path = "/api/v1/conversations/" + chat["id"]
    # Turn created without mock adapter stays QUEUED; stopping it advances revision cleanly.
    with (
        Database.open() as db,
        TestClient(
            create_app(Settings(local_api_token=TOKEN), db),
            base_url=BASE,
            backend_options=BACKEND,
        ) as non_mock,
    ):
        non_mock_owner = _session(non_mock)
        non_mock_chat = non_mock.post(
            "/api/v1/conversations", json={}, headers=non_mock_owner
        ).json()
        nm_path = "/api/v1/conversations/" + non_mock_chat["id"]
        queued = non_mock.post(
            nm_path + "/messages",
            headers={**non_mock_owner, "Idempotency-Key": "before-stop"},
            json={"expected_revision": 1, "text": "first"},
        )
        assert queued.status_code == 202 and queued.json()["state"] == "QUEUED"
        stopped = non_mock.post(
            nm_path + "/stop",
            headers=non_mock_owner,
            json={"turn_id": queued.json()["turn_id"]},
        )
        assert stopped.status_code == 202 and stopped.json()["state"] == "STOP_REQUESTED"
        refreshed = non_mock.get(nm_path, headers=non_mock_owner).json()
        assert refreshed["active_turn"] is None
        assert len(refreshed["messages"]) == 1 and refreshed["messages"][0]["role"] == "user"
        followup = non_mock.post(
            nm_path + "/messages",
            headers={**non_mock_owner, "Idempotency-Key": "after-stop"},
            json={"expected_revision": refreshed["revision"], "text": "second"},
        )
        assert followup.status_code == 202 and followup.json()["state"] == "QUEUED"
    assert http.get(path, headers=owner).status_code == 200
