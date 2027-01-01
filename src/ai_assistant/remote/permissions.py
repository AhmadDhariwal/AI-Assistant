"""The remote permission table (docs/phase-4/P4_IMPLEMENTATION_PLAN.md) as one typed source.

The core and the gateway both use it. Anything that is not listed here is denied.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from ai_assistant.remote.constants import DONE_FIXES, ENABLED_STAGE


class Decision(StrEnum):
    ALLOWED = "ALLOWED"
    CONFIRM = "ALLOWED WITH FRESH CONFIRMATION"
    LAPTOP = "LAPTOP ONLY"


class Rule(StrEnum):
    ACTIVATE_ONLY = "Emergency Stop can be activated, never reset"
    NO_RECONCILE = "Only answer and retry; declaring an outcome is laptop only"
    CHAT_ONLY = "Conversation mode only, no /task text and no voice lease"
    NEEDS_KEY = "An idempotency key is required"
    REJECT_FREE = "Rejecting needs no fresh confirmation"
    LOCAL_FREE = "A local reply without a consent needs no fresh confirmation"
    REDUCED = "The handler returns a reduced view"


@dataclass(frozen=True, slots=True)
class Operation:
    number: int
    method: str
    path: str
    name: str
    decision: Decision
    stage: int | None = None
    rules: frozenset[Rule] = frozenset()
    query: tuple[tuple[str, str], ...] = ()
    needs: str | None = None  # A fix from the plan that must be finished first.
    covered_by: str | None = None  # The scan for that operation also covers this one request.
    max_run: int = 0  # Longest work this can start, in seconds.
    stream: bool = False
    open: bool = False  # Usable before sign-in.

    @property
    def read(self) -> bool:
        return self.method == "GET"

    @property
    def signed(self) -> bool:
        """Needs the device key. Only these count as activity; a background refresh does not."""
        return not self.read or self.stream

    @property
    def params(self) -> dict[str, str]:
        return dict.fromkeys(re.findall(r"\{(\w+)\}", self.path), "uuid") | dict(self.query)


A, C, L = Decision.ALLOWED, Decision.CONFIRM, Decision.LAPTOP
_PAGE = (("limit", "count"), ("offset", "count"))
_CHAT = "/conversations/{conversation_id}"
_CODE = "/coding/tasks/{task_id}"
_FLOW = "/workflows/{identifier}"
_WORK = (("workflow_id", "uuid"),)


def _op(
    number: int,
    route: str,
    name: str,
    decision: Decision,
    stage: int | None = None,
    *rules: Rule,
    query: tuple[tuple[str, str], ...] = (),
    needs: str | None = None,
    covered_by: str | None = None,
    max_run: int = 0,
    stream: bool = False,
) -> Operation:
    method, path = route.split(" ")
    return Operation(
        number,
        method,
        "/api/v1" + path,
        name,
        decision,
        stage,
        frozenset(rules),
        query,
        needs,
        covered_by,
        max_run,
        stream,
    )


TABLE: tuple[Operation, ...] = (
    _op(1, "POST /account/activity", "account.activity", L),
    _op(2, "GET /account/devices", "account.devices", L),
    _op(3, "POST /account/enroll", "account.enroll", L),
    _op(4, "POST /account/login", "account.login", L),
    _op(5, "POST /account/password", "account.password", L),
    _op(6, "POST /account/recover", "account.recover", L),
    _op(7, "POST /account/revoke", "account.revoke", L),
    _op(
        8,
        "GET /approvals",
        "approvals.list",
        A,
        5,
        query=(*_PAGE, ("status", "word"), ("task_id", "uuid")),
        needs="C1",
    ),
    _op(9, "POST /approvals/{approval_id}/decision", "approvals.decide", C, 5, Rule.REJECT_FREE),
    _op(10, "POST /auth/pairings", "auth.pairings", L),
    _op(11, "POST /auth/session", "auth.session", L),
    _op(12, "POST /auth/session/revoke", "auth.revoke", L),
    _op(13, "GET /coding/agents", "coding.agents", A, 5),
    _op(14, "POST /coding/prepare", "coding.prepare", A, 5),
    _op(15, "GET /coding/proposals", "coding.proposals", A, 5),
    _op(16, "GET /coding/tasks", "coding.list", A, 3),
    _op(
        17,
        "POST /coding/tasks",
        "coding.create",
        A,
        5,
        Rule.NEEDS_KEY,
        query=_WORK,
        needs="C4",
    ),
    _op(18, f"GET {_CODE}", "coding.read", A, 3, Rule.REDUCED),
    _op(19, f"POST {_CODE}/apply", "coding.apply", L),
    _op(20, f"POST {_CODE}/approve", "coding.approve", C, 5, Rule.REJECT_FREE, max_run=60),
    _op(21, f"POST {_CODE}/cancel", "coding.cancel", A, 5),
    _op(
        22,
        f"GET {_CODE}/events",
        "coding.events",
        A,
        5,
        query=(("cursor", "count"),),
        needs="C2",
        stream=True,
    ),
    _op(23, f"POST {_CODE}/rollback", "coding.rollback", L),
    _op(24, "GET /conversations", "chats.list", A, 3, query=_PAGE),
    _op(25, "POST /conversations", "chats.create", A, 4, Rule.NEEDS_KEY, needs="C4"),
    _op(26, f"GET {_CHAT}", "chats.read", A, 3, query=(("after", "count"), ("limit", "count"))),
    _op(27, f"PATCH {_CHAT}", "chats.rename", A, 4),
    _op(28, f"POST {_CHAT}/consent", "chats.consent", C, 4, needs="C3"),
    _op(29, f"POST {_CHAT}/consent/review", "chats.consent_review", A, 4),
    _op(30, f"POST {_CHAT}/deletion", "chats.delete", L),
    _op(31, f"POST {_CHAT}/deletion/review", "chats.delete_review", L),
    _op(
        32,
        f"POST {_CHAT}/messages",
        "chats.send",
        C,
        4,
        Rule.CHAT_ONLY,
        Rule.NEEDS_KEY,
        Rule.LOCAL_FREE,
        covered_by="chats.consent",
        max_run=120,
    ),
    _op(
        33,
        f"POST {_CHAT}/research",
        "research.run",
        C,
        5,
        query=_WORK,
        covered_by="research.authorize",
        max_run=120,
    ),
    _op(
        34,
        f"POST {_CHAT}/research/authorize",
        "research.authorize",
        C,
        5,
        query=_WORK,
        needs="C3",
    ),
    _op(
        35,
        f"POST {_CHAT}/research/synthesize",
        "research.synthesize",
        C,
        5,
        query=_WORK,
        covered_by="research.consent",
        max_run=120,
    ),
    _op(
        36,
        f"POST {_CHAT}/research/synthesize/consent",
        "research.consent",
        C,
        5,
        query=_WORK,
        needs="C3",
    ),
    _op(37, f"POST {_CHAT}/research/synthesize/selection", "research.select", A, 5),
    _op(38, f"POST {_CHAT}/retrieve", "chats.retrieve", A, 5, Rule.NEEDS_KEY, needs="C4"),
    _op(39, f"POST {_CHAT}/stop", "chats.stop", A, 4),
    _op(
        40,
        f"GET {_CHAT}/turns/{{turn_id}}/events",
        "chats.events",
        A,
        4,
        query=(("cursor", "count"),),
        stream=True,
    ),
    _op(41, f"POST {_CHAT}/voice/capture", "voice.capture", L),
    _op(42, f"POST {_CHAT}/voice/speak", "voice.speak", L),
    _op(43, f"GET {_CHAT}/voice/{{lease_id}}", "voice.lease", L),
    _op(44, f"POST {_CHAT}/voice/{{lease_id}}/command", "voice.command", L),
    _op(
        45,
        "POST /research/verify-account",
        "research.verify_account",
        C,
        5,
        Rule.NEEDS_KEY,
        needs="C4",
    ),
    _op(46, "POST /system/emergency-stop", "system.stop", A, 3, Rule.ACTIVATE_ONLY),
    _op(47, "GET /system/environment", "system.environment", L),
    _op(48, "GET /system/status", "system.status", A, 3, Rule.REDUCED),
    _op(49, "GET /tasks", "tasks.list", A, 3, query=(*_PAGE, ("status", "word"))),
    _op(50, "POST /tasks", "tasks.create", A, 5, Rule.NEEDS_KEY, max_run=1200),
    _op(51, "GET /tasks/{task_id}", "tasks.read", A, 3),
    _op(52, "GET /tasks/{task_id}/audit", "tasks.audit", A, 3, query=_PAGE),
    _op(53, "POST /tasks/{task_id}/cancel", "tasks.cancel", A, 5),
    _op(54, "POST /tasks/{task_id}/resume", "tasks.resume", C, 5, Rule.NO_RECONCILE, max_run=1200),
    _op(55, "GET /voice", "voice.status", L),
    _op(56, "GET /workflows", "workflows.list", A, 3, query=(("conversation_id", "uuid"),)),
    _op(57, "POST /workflows", "workflows.create", A, 5),
    _op(58, f"GET {_FLOW}", "workflows.read", A, 3),
    _op(59, f"POST {_FLOW}/advance", "workflows.advance", A, 5, max_run=1200),
    _op(60, f"POST {_FLOW}/cancel", "workflows.cancel", A, 5),
    _op(61, f"POST {_FLOW}/edit", "workflows.edit", A, 5),
    _op(62, f"POST {_FLOW}/evidence/refresh", "workflows.refresh", A, 5),
    _op(63, f"GET {_FLOW}/handoff", "workflows.handoff", A, 5),
    _op(64, f"POST {_FLOW}/planning", "workflows.plan", C, 5, max_run=1200),
    _op(65, f"POST {_FLOW}/planning/review", "workflows.plan_review", A, 5),
    _op(66, f"GET {_FLOW}/recommendations", "workflows.recommendations", A, 5),
)


def _phone(
    number: int, method: str, name: str, stage: int = 2, *, open: bool = False, **more: Any
) -> Operation:
    return Operation(number, method, "/v1/op/" + name, name, A, stage, open=open, **more)


# Phone operations with no route on port 8000.
STATUS = Operation(101, "GET", "/v1/status", "remote.status", A, 1, open=True)
PAIR_CHECK = _phone(104, "GET", "remote.pair_check", open=True, query=(("pairing", "uuid"),))
PHONE_ONLY: tuple[Operation, ...] = (
    STATUS,
    _phone(102, "POST", "remote.pair_start", open=True),
    _phone(103, "POST", "remote.pair_finish", open=True),
    PAIR_CHECK,
    _phone(105, "POST", "remote.sign_in_start", open=True),
    _phone(106, "POST", "remote.sign_in", open=True),
    _phone(107, "POST", "remote.sign_out"),
    _phone(108, "GET", "remote.session"),
    _phone(109, "GET", "remote.test_stream", stream=True),
    _phone(110, "POST", "remote.confirm", 4),  # First needed by Stage 4.
    # WebAuthn requires a laptop-issued challenge bound to the exact Claim before signing.
    _phone(111, "POST", "remote.confirm_start", 4),
    # Minimal selectable chat model list for Stage 4 without adding model details to system.status.
    _phone(112, "GET", "remote.models", 4),
)

# New controls on port 8000. They are not remote operations, so the phone cannot name them.
LAPTOP_CONTROLS = (
    ("GET", "/api/v1/remote"),
    ("POST", "/api/v1/remote/power"),
    ("POST", "/api/v1/remote/pairing"),
    ("POST", "/api/v1/remote/pairing/decision"),
    ("POST", "/api/v1/remote/phone/revoke"),
    # Computer control (ADR-0018, ADR-0019): only a signed-in browser on the laptop.
    ("GET", "/api/v1/computer"),
    ("POST", "/api/v1/computer/settings"),
    ("POST", "/api/v1/computer/commands"),
    ("GET", "/api/v1/computer/commands/{task_id}"),
)

EMERGENCY_STOP = "system.stop"
BY_NAME = MappingProxyType({item.name: item for item in (*TABLE, *PHONE_ONLY)})

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_WORD = re.compile(r"[A-Z_]{1,32}")


class Refused(Exception):
    """A fixed public reason. It never contains request data."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def find(name: str, *, stage: int = ENABLED_STAGE, fixes: frozenset[str] = DONE_FIXES) -> Operation:
    """Return an operation that is enabled now, or refuse."""
    operation = BY_NAME.get(name)
    if operation is None:
        raise Refused(403, "UNKNOWN_OPERATION")
    if operation.decision is Decision.LAPTOP or operation.stage is None:
        raise Refused(403, "LAPTOP_ONLY")
    if operation.stage > stage or (operation.needs is not None and operation.needs not in fixes):
        raise Refused(403, "NOT_ENABLED")
    return operation


def _starts_task(text: str) -> bool:
    """Ignore invisible leading characters, so they cannot hide the command."""
    visible = (char for char in text if unicodedata.category(char)[0] not in "CZ")
    return "".join(char for char, _ in zip(visible, range(5), strict=False)).casefold() == "/task"


def check(
    operation: Operation, params: dict[str, object], body: dict[str, object] | None, key: str | None
) -> None:
    """Refuse wrong parameters and every special condition in the table."""
    known = operation.params
    if params.keys() - known.keys() or any(
        name not in params for name in re.findall(r"\{(\w+)\}", operation.path)
    ):
        raise Refused(422, "INVALID_INPUT")
    for name, value in params.items():
        kind = known[name]
        valid = (
            type(value) is int and 0 <= value < 2**53
            if kind == "count"
            else isinstance(value, str)
            and (_UUID if kind == "uuid" else _WORD).fullmatch(value) is not None
        )
        if not valid:
            raise Refused(422, "INVALID_INPUT")
    if operation.read != (body is None):
        raise Refused(422, "INVALID_INPUT")
    if Rule.NEEDS_KEY in operation.rules and not key:
        raise Refused(422, "IDEMPOTENCY_KEY_REQUIRED")
    if body is None:
        return
    action = body.get("action")
    if Rule.ACTIVATE_ONLY in operation.rules and action != "activate":
        raise Refused(403, "LAPTOP_ONLY")
    if Rule.NO_RECONCILE in operation.rules and action not in ("answer", "retry"):
        raise Refused(403, "LAPTOP_ONLY")
    if Rule.CHAT_ONLY in operation.rules:
        text = body.get("text")
        if not isinstance(text, str):
            raise Refused(422, "INVALID_INPUT")
        if (
            _starts_task(text)
            or body.get("mode", "conversation") != "conversation"
            or any("voice" in name.casefold() or "lease" in name.casefold() for name in body)
        ):
            raise Refused(403, "LAPTOP_ONLY")


def needs_confirmation(operation: Operation, body: dict[str, object] | None) -> bool:
    if operation.decision is not Decision.CONFIRM:
        return False
    if body is not None:
        if Rule.REJECT_FREE in operation.rules and body.get("decision") == "reject":
            return False
        if Rule.LOCAL_FREE in operation.rules:
            return body.get("consent_id") is not None or body.get("consent_digest") is not None
    return True


def core_body(operation: Operation, body: dict[str, object] | None) -> dict[str, object] | None:
    """What the handler receives. The core sets the mode; the phone's value is not used."""
    if body is not None and Rule.CHAT_ONLY in operation.rules:
        return {**body, "mode": "conversation"}
    return body
