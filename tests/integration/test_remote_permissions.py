"""Permission table, core decisions and the existing HTTP routes (T11). All tests are SIMULATED:
they use in-memory parts and a raised test stage."""

import ast
import re
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from remote_fixture import (
    ALL_FIXES,
    ID,
    SESSION,
    Clock,
    Rig,
    TestConfirmations,
    TestDevices,
    sample,
)
from starlette.routing import Route
from test_http_chat import BACKEND, BASE, BROWSER, NATIVE, TOKEN

from ai_assistant.api.app import create_app
from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.config import Settings
from ai_assistant.remote.authority import Authority
from ai_assistant.remote.constants import DONE_FIXES, ENABLED_STAGE, PHONE_ORIGIN
from ai_assistant.remote.identity import Call, Claim, Device, NoConfirmations, NoDevices
from ai_assistant.remote.permissions import (
    BY_NAME,
    LAPTOP_CONTROLS,
    PHONE_ONLY,
    TABLE,
    Decision,
    Refused,
    needs_confirmation,
)
from ai_assistant.storage.database import Database

ROOT = Path(__file__).resolve().parents[2]
SIGNED = {"session": SESSION, "signature": "device-key"}


def settings() -> Settings:
    return Settings(app_env="test", default_model_provider="mock", local_api_token=TOKEN)


def authority(stage: int = 5, fixes: frozenset[str] = ALL_FIXES, **parts) -> Authority:
    return Authority(
        parts.get("devices", TestDevices()),
        parts.get("confirmations", TestConfirmations()),
        parts.get("left", lambda: 43200.0),
        stage=stage,
        fixes=fixes,
        clock=parts.get("clock", Clock()),
    )


def call(operation, **changes) -> Call:
    params, body = sample(operation)
    return replace(Call(operation.name, params, body, dict(SIGNED), "key"), **changes)


def refusal(core: Authority, request: Call) -> str:
    with pytest.raises(Refused) as caught:
        core.admit(request)
    return caught.value.code


def confirmed(core_confirmations: TestConfirmations, request: Call, token: str = "t") -> Call:
    operation = BY_NAME[request.operation]
    core_confirmations.give(
        token,
        Claim(Device(1), operation.name, operation.covered_by, request.params, request.body),
    )
    return replace(request, credentials={**request.credentials, "confirmation": token})


# The table.


def test_sim_table_matches_the_running_application() -> None:
    with Database.open() as database:
        app = create_app(settings(), database)
        routes = {
            (method, route.path)
            for route in app.routes
            if isinstance(route, Route) and route.path.startswith("/api/")
            for method in route.methods or ()
        }
    listed = [(item.method, item.path) for item in TABLE]
    assert len(listed) == len(set(listed)) == 66
    assert routes == set(listed) | set(LAPTOP_CONTROLS)


def test_sim_table_matches_the_plan() -> None:
    plan = (ROOT / "docs/phase-4/P4_IMPLEMENTATION_PLAN.md").read_text(encoding="utf-8")
    rows = re.findall(
        r"^\| (\d+) \| `(\w+) (\S+)` \| .*? \| "
        r"(ALLOWED WITH FRESH CONFIRMATION|ALLOWED|LAPTOP ONLY) \| (\S+) \|",
        plan,
        re.M,
    )
    assert [
        (str(o.number), o.method, o.path.removeprefix("/api/v1"), o.decision, str(o.stage or "-"))
        for o in TABLE
    ] == rows
    assert len(BY_NAME) == len(TABLE) + len(PHONE_ONLY)


def test_sim_production_constants_enable_only_the_phone_operations() -> None:
    assert (ENABLED_STAGE, DONE_FIXES) == (4, frozenset({"C1", "C2", "C3", "C4"}))
    core = Authority(NoDevices(), NoConfirmations(), lambda: 43200.0)
    assert core.admit(Call("remote.status", {}, None, {})).device is None
    for operation in TABLE:
        code = refusal(core, call(operation))
        if operation.decision is Decision.LAPTOP:
            assert code == "LAPTOP_ONLY"
        else:  # No phone is paired in this test, so an enabled operation says UNAUTHORIZED.
            enabled = operation.stage is not None and operation.stage <= ENABLED_STAGE
            assert code == ("UNAUTHORIZED" if enabled else "NOT_ENABLED")
    assert core.refused == 66
    assert {item.name for item in PHONE_ONLY if item.stage <= 2} == {
        "remote.status",
        "remote.pair_start",
        "remote.pair_finish",
        "remote.pair_check",
        "remote.sign_in_start",
        "remote.sign_in",
        "remote.sign_out",
        "remote.session",
        "remote.test_stream",
    }
    for name in ("remote.sign_out", "remote.session", "remote.test_stream"):
        assert refusal(core, Call(name, {}, None if "out" not in name else {}, {})) == (
            "UNAUTHORIZED"
        )
    assert refusal(core, Call("remote.confirm", {}, {}, {})) == "UNAUTHORIZED"


@pytest.mark.parametrize("operation", TABLE, ids=lambda item: f"{item.number}-{item.name}")
def test_sim_row_at_every_stage(operation) -> None:
    for stage in range(1, 6):
        for fixes in (DONE_FIXES, ALL_FIXES):
            confirmations = TestConfirmations()
            core = authority(stage, fixes, confirmations=confirmations)
            request = call(operation)
            if operation.decision is Decision.LAPTOP:
                assert refusal(core, request) == "LAPTOP_ONLY"
            elif stage < operation.stage or (operation.needs and operation.needs not in fixes):
                assert refusal(core, request) == "NOT_ENABLED"
            else:
                if operation.decision is Decision.CONFIRM:
                    assert refusal(core, request) == "CONFIRMATION_REQUIRED"
                    request = confirmed(confirmations, request)
                assert core.admit(request).operation is operation
                anonymous = replace(request, credentials={})
                assert refusal(core, anonymous) == "UNAUTHORIZED"


# Special conditions.


@pytest.mark.parametrize("action", ["reset", "ACTIVATE", "", None, 1, ["activate"]])
def test_sim_emergency_stop_activates_only(action: object) -> None:
    body = {"action": action, "expected_generation": 1}
    assert refusal(authority(), Call("system.stop", {}, body, SIGNED)) == "LAPTOP_ONLY"
    assert refusal(authority(), Call("system.stop", {}, {}, SIGNED)) == "LAPTOP_ONLY"


def test_sim_reconcile_is_laptop_only() -> None:
    body = {"action": "reconcile", "expected_version": 1, "asserted_outcome": "effect_present"}
    assert refusal(authority(), Call("tasks.resume", {"task_id": ID}, body, SIGNED)) == (
        "LAPTOP_ONLY"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"text": "/task delete"},
        {"text": "  \n/TASK x"},
        {"text": "\u200b/task x"},
        {"text": "/\u200btask x"},
        {"text": "\ufeff\u00a0/task"},
        {"mode": "auto"},
        {"mode": "task"},
        {"voice_lease": ID},
        {"X-Voice-Lease": ID},
    ],
)
def test_sim_message_cannot_start_a_task_or_use_voice(change: dict[str, object]) -> None:
    body = {"text": "hello", "expected_revision": 1, **change}
    request = Call("chats.send", {"conversation_id": ID}, body, SIGNED, "key")
    assert refusal(authority(), request) == "LAPTOP_ONLY"


def test_sim_core_sets_conversation_mode() -> None:
    request = Call("chats.send", {"conversation_id": ID}, {"text": "about /task"}, SIGNED, "key")
    admitted = authority().admit(request)  # No consent, so a local reply: no confirmation.
    assert admitted.body == {"text": "about /task", "mode": "conversation"}


def test_sim_confirmation_exceptions_are_exact() -> None:
    decide, send, approve = (
        BY_NAME[name] for name in ("approvals.decide", "chats.send", "coding.approve")
    )
    assert not needs_confirmation(decide, {"decision": "reject"})
    assert needs_confirmation(decide, {"decision": "approve"})
    assert needs_confirmation(decide, {})
    # Rejecting only prevents something, so it must not wait for a scan. Approving always does.
    assert not needs_confirmation(approve, {"decision": "reject"})
    assert needs_confirmation(approve, {"decision": "approve"})
    assert needs_confirmation(approve, {})
    assert needs_confirmation(approve, {"decision": "Reject"})
    assert needs_confirmation(send, {"text": "x", "consent_id": ID})
    assert needs_confirmation(send, {"text": "x", "consent_digest": "0" * 64})
    assert not needs_confirmation(send, {"text": "x"})


def test_sim_confirmation_is_single_use_exact_and_can_expire() -> None:
    store = TestConfirmations()
    core = authority(confirmations=store)
    approve = call(BY_NAME["coding.approve"], body={"decision": "approve", "fingerprint": "a"})
    request = confirmed(store, approve)
    changed = replace(request, body={"decision": "approve", "fingerprint": "b"})
    other = replace(request, params={"task_id": ID.replace("1", "2")})
    assert refusal(core, changed) == refusal(core, other) == "CONFIRMATION_REQUIRED"
    assert core.admit(request)
    assert refusal(core, request) == "CONFIRMATION_REQUIRED"
    late = confirmed(store, approve, "late")
    store.expire("late")
    assert refusal(core, late) == "CONFIRMATION_REQUIRED"


def test_sim_refused_request_does_not_use_up_a_confirmation() -> None:
    store, left = TestConfirmations(), [30.0]
    core = authority(confirmations=store, left=lambda: left[0])
    request = confirmed(store, call(BY_NAME["coding.approve"], body={"decision": "approve"}))
    assert refusal(core, request) == "NOT_ENOUGH_TIME_LEFT"
    left[0] = 61.0
    assert core.admit(request)


def test_sim_work_that_could_outlast_the_period_is_refused() -> None:
    core = authority(left=lambda: 1199.0)
    assert refusal(core, call(BY_NAME["tasks.create"])) == "NOT_ENOUGH_TIME_LEFT"
    assert authority(left=lambda: 1200.0).admit(call(BY_NAME["tasks.create"]))
    assert refusal(authority(left=lambda: 0.0), call(BY_NAME["tasks.list"])) == "REMOTE_OFF"


@pytest.mark.parametrize(
    "change",
    [
        {"params": {}},
        {"params": {"task_id": ID, "url": "http://127.0.0.1:11434"}},
        {"params": {"task_id": "../approvals"}},
        {"params": {"task_id": ID.upper().replace("0", "A")}},
        {"params": {"task_id": 1}},
        {"body": None},
    ],
)
def test_sim_wrong_parameters_are_refused(change: dict[str, object]) -> None:
    request = call(BY_NAME["tasks.cancel"], **change)
    assert refusal(authority(), request) == "INVALID_INPUT"


def test_sim_list_parameters_are_typed() -> None:
    read = BY_NAME["tasks.list"]
    assert authority().admit(call(read, params={"limit": 5, "status": "RUNNING"}))
    for params in ({"limit": True}, {"limit": -1}, {"limit": "5"}, {"status": "x' OR 1"}):
        assert refusal(authority(), call(read, params=params)) == "INVALID_INPUT"
    assert refusal(authority(), call(read, body={})) == "INVALID_INPUT"


def test_sim_required_idempotency_keys() -> None:
    needing = {item.name for item in TABLE if "NEEDS_KEY" in {rule.name for rule in item.rules}}
    assert needing == {
        "coding.create",
        "chats.create",
        "chats.send",
        "chats.retrieve",
        "research.verify_account",
        "tasks.create",
    }
    for name in needing:
        assert refusal(authority(), call(BY_NAME[name], key=None)) == "IDEMPOTENCY_KEY_REQUIRED"


# Devices and limits.


def test_sim_revoked_device_is_refused_at_once() -> None:
    devices = TestDevices()
    core = authority(devices=devices)
    admitted = core.admit(call(BY_NAME["chats.list"]))
    assert core.still(admitted)
    devices.revoke_all()
    assert not core.still(admitted)
    assert refusal(core, call(BY_NAME["chats.list"])) == "UNAUTHORIZED"
    assert refusal(core, call(BY_NAME["system.stop"])) == "UNAUTHORIZED"


def test_sim_emergency_stop_works_with_an_expired_session_and_full_limits() -> None:
    clock = Clock()
    core = authority(clock=clock)
    for _ in range(60):
        core.admit(call(BY_NAME["chats.list"]))
    for _ in range(10):
        core.admit(call(BY_NAME["chats.rename"]))
    assert refusal(core, call(BY_NAME["chats.list"])) == "RATE_LIMITED"
    assert refusal(core, call(BY_NAME["chats.rename"])) == "RATE_LIMITED"
    stop = call(BY_NAME["system.stop"], credentials={"signature": "device-key"})
    assert core.admit(stop)
    # Failed attempts by someone else do not use up the owner's allowance.
    for _ in range(100):
        assert refusal(core, replace(stop, credentials={})) == "UNAUTHORIZED"
    assert core.admit(stop)
    clock.now += 60
    assert core.admit(call(BY_NAME["chats.list"]))


@pytest.mark.parametrize(
    "name", ["", "system.reset", "remote.power", "GET /api/v1/tasks", "tasks.list ", "account.all"]
)
def test_sim_invented_operations_are_refused(name: str) -> None:
    assert refusal(authority(), Call(name, {}, {}, SIGNED)) == "UNKNOWN_OPERATION"


# Port 8000.


def test_sim_every_http_route_refuses_a_remote_principal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if a bug made HTTP sign-in return a remote principal, no route would accept it."""
    remote = Principal("remote", 1)
    with Database.open() as database:
        app = create_app(settings(), database)
        monkeypatch.setattr(OwnerAuth, "authenticate", lambda *_, **__: remote)
        with TestClient(app, base_url=BASE, backend_options=BACKEND) as client:
            for method, path in [(o.method, o.path) for o in TABLE] + list(LAPTOP_CONTROLS):
                url = re.sub(r"\{\w+\}", ID, path)
                body = None if method == "GET" else {}
                for headers in (NATIVE, NATIVE | BROWSER):
                    reply = client.request(method, url, json=body, headers=headers)
                    assert reply.status_code in (401, 403), (method, path, reply.status_code)
        # The same principal placed directly in the request.
        inner = app.build_middleware_stack()

        async def marked(scope, receive, send) -> None:
            await inner({**scope, "state": {"principal": remote}}, receive, send)

        with TestClient(marked, base_url=BASE, backend_options=BACKEND) as client:
            for route in app.routes:
                for method in getattr(route, "methods", None) or ():
                    url = re.sub(r"\{\w+\}", ID, route.path)
                    assert client.request(method, url).status_code == 403, (method, url)
    auth = OwnerAuth(settings())
    assert not auth.active(remote)


def test_sim_only_the_pipe_link_creates_a_remote_principal() -> None:
    found = []
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Principal":
                if any(getattr(a, "value", None) == "remote" for a in node.args) or node.keywords:
                    found.append(path.name)
    assert found == ["link.py"]


def test_sim_laptop_controls_without_setup() -> None:
    with Database.open() as database:
        app = create_app(settings(), database)
        with TestClient(app, base_url=BASE, backend_options=BACKEND) as client:
            assert client.get("/api/v1/remote", headers=NATIVE).json() == {
                "state": "not_installed",
                "seconds_left": 0,
                "ends_at": None,
                "published": False,
                "warning": None,
                "address": PHONE_ORIGIN,
                "phone": None,
                "pairing": None,
            }
            assert client.get("/api/v1/remote").status_code == 401
            power = "/api/v1/remote/power"
            bodies = {
                power: {"on": True},
                "/api/v1/remote/pairing": {},
                "/api/v1/remote/pairing/decision": {"number": "012345", "accept": True},
                "/api/v1/remote/phone/revoke": {},
            }
            for path, body in bodies.items():  # Not with the command-line token.
                assert client.post(path, json=body, headers=NATIVE).status_code == 403
            code = client.post("/api/v1/auth/pairings", json={}, headers=NATIVE).json()["code"]
            token = client.post(
                "/api/v1/auth/session", json={"code": code}, headers=BROWSER
            ).json()["token"]
            signed = BROWSER | {"Authorization": f"Bearer {token}"}
            for path, body in bodies.items():
                reply = client.post(path, json=body, headers=signed)
                assert (reply.status_code, reply.json()["error"]["code"]) == (
                    409,
                    "REMOTE_NOT_INSTALLED",
                )


def test_sim_laptop_controls_check_their_input_and_the_state() -> None:
    item = Rig(phones=True)
    with Database.open() as database:
        app = create_app(settings(), database, remote=item.controller)
        with TestClient(app, base_url=BASE, backend_options=BACKEND) as client:
            code = client.post("/api/v1/auth/pairings", json={}, headers=NATIVE).json()["code"]
            token = client.post(
                "/api/v1/auth/session", json={"code": code}, headers=BROWSER
            ).json()["token"]
            signed = BROWSER | {"Authorization": f"Bearer {token}"}
            decision = "/api/v1/remote/pairing/decision"
            for path, body, status, expected in (
                ("/api/v1/remote/power", {"on": "yes"}, 422, None),
                ("/api/v1/remote/power", {"on": True, "port": 8000}, 422, None),
                (decision, {"number": "12345x", "accept": True}, 422, None),
                (decision, {"number": "123456", "accept": 1}, 422, None),
                (decision, {"number": "123456", "accept": True}, 409, "REMOTE_OFF"),
                ("/api/v1/remote/pairing", {}, 409, "REMOTE_OFF"),
                ("/api/v1/remote/pairing", {"x": 1}, 422, None),
                ("/api/v1/remote/phone/revoke", {}, 200, None),
            ):
                reply = client.post(path, json=body, headers=signed)
                assert reply.status_code == status, (path, body)
                assert expected is None or reply.json()["error"]["code"] == expected
            assert client.get("/api/v1/remote", headers=signed).json()["state"] == "off"
