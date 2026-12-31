"""One fingerprint for two steps: approve a search, then run it; approve a synthesis, then run it.

The second step is covered only by the real result of the first one. Written before the code.
REAL here: PhoneConfirmations, the permission table and Authority. SIMULATED: the phone store.
"""

import json
from copy import deepcopy

import pytest
from remote_fixture import ALL_FIXES, ID

from ai_assistant.remote.authority import Admitted, Authority
from ai_assistant.remote.confirmations import PhoneConfirmations
from ai_assistant.remote.constants import PHONE_ORIGIN
from ai_assistant.remote.identity import Call, Claim, Device
from ai_assistant.remote.permissions import BY_NAME, Refused
from ai_assistant.remote.webauthn import encode

OTHER = "00000000-0000-4000-8000-000000000002"
FLOW = "00000000-0000-4000-8000-000000000003"
REF = "00000000-0000-4000-8000-000000000004"
DIGEST = "d" * 64
PHONE = Device(1, 1)

SEARCH = {
    "query": "PEP 695",
    "expected_revision": 1,
    "allowed_domains": ["peps.python.org", "docs.python.org"],
    "allowed_origins": ["https://peps.python.org", "https://docs.python.org"],
    "max_search_results": 3,
    "max_pages_to_fetch": 1,
}
AUTHORIZE = {**SEARCH, "max_https_requests": 2, "confirmed": True}
GRANT = {
    **SEARCH,
    "max_https_requests": 2,
    "provider_id": "tavily",
    "max_search_requests": 1,
    "max_search_credits": 1,
    "monetary_micro_usd": 0,
    "approval_ref": REF,
    "binding_digest": DIGEST,
    "expires_at": "2030-01-01T00:00:00Z",
}
RUN = {**SEARCH, "approval_ref": REF, "binding_digest": DIGEST}

SOURCES = {
    "evidence_id": ID,
    "citation_ids": ["src-1", "src-2"],
    "question": "What is new?",
    "expected_revision": 2,
}
CONSENT = {
    **SOURCES,
    "profile_key": "deepseek-flash-nonthinking-2026-12",
    "max_reservation_micro_usd": 900,
    "confirmed": True,
}
CONSENTED = {
    "consent_id": REF,
    "evidence_id": ID,
    "citation_ids": ["src-1", "src-2"],
    "profile_key": CONSENT["profile_key"],
    "conversation_revision": 2,
    "synthesis_digest": DIGEST,
    "max_reservation_micro_usd": 900,
    "expires_at": "2030-01-01T00:00:00Z",
}
SYNTHESIZE = {
    **SOURCES,
    "provider_profile": CONSENT["profile_key"],
    "consent_id": REF,
    "synthesis_digest": DIGEST,
}
PAIRS = {
    "search": ("research.authorize", AUTHORIZE, GRANT, "research.run", RUN),
    "synthesis": ("research.consent", CONSENT, CONSENTED, "research.synthesize", SYNTHESIZE),
}


class Phones:
    """Only what PhoneConfirmations asks of the phone store."""

    def __init__(self) -> None:
        self.live = PHONE
        self.failed = 0
        self.ended = []

    def on_session_end(self, callback) -> None:
        self.ended.append(callback)

    def active(self, device: Device) -> bool:
        return device == self.live

    def record_failure(self, event: str) -> None:
        self.failed += 1

    def verify_passkey(self, *_: object) -> None:
        return None

    # The device check of Authority: the credential names the device here.

    def authenticate(self, call: Call, *, stop_only: bool, signed: bool) -> Device | None:
        return PHONE if call.credentials.get("signature") else None


class Desk:
    """The core's own admission in front of the confirmations, without the pipe."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.phones = Phones()
        self.used = 0
        self.conf = PhoneConfirmations(
            self.phones, self._audit, stage=5, fixes=ALL_FIXES, clock=lambda: self.now
        )
        self.authority = Authority(
            self.phones, self.conf, lambda: 43200.0, stage=5, fixes=ALL_FIXES
        )

    def _audit(self, event: str, count: int) -> None:
        self.used += event == "remote_confirmation_used"

    def scan(self, operation: str, params: dict, body: dict, device: Device = PHONE) -> str:
        asked = {"operation": operation, "params": params, "body": deepcopy(body)}
        start = BY_NAME["remote.confirm_start"]
        challenge = self.conf._start(Admitted(start, device, {}, asked))["challenge"]
        client = {"type": "webauthn.get", "challenge": challenge, "origin": PHONE_ORIGIN}
        proof = {
            "credential": "AA",
            "client_data": encode(json.dumps({**client, "crossOrigin": False}).encode()),
            "authenticator_data": "AA",
            "signature": "AA",
        }
        reply = self.conf._finish(Admitted(BY_NAME["remote.confirm"], device, {}, proof))
        return str(reply["confirmation"])

    def admit(self, operation: str, params: dict, body: dict, token: str | None) -> Admitted:
        self.authority._windows.clear()
        credentials = {"signature": "device-key"}
        if token is not None:
            credentials["confirmation"] = token
        return self.authority.admit(Call(operation, dict(params), deepcopy(body), credentials))

    def refused(self, operation: str, params: dict, body: dict, token: str | None) -> bool:
        with pytest.raises(Refused) as refusal:
            self.admit(operation, params, body, token)
        assert refusal.value.code == "CONFIRMATION_REQUIRED"
        return True


@pytest.fixture
def desk() -> Desk:
    return Desk()


@pytest.fixture(params=PAIRS)
def pair(request):
    return PAIRS[request.param]


HERE = {"conversation_id": ID}
LINKED = {"conversation_id": ID, "workflow_id": FLOW}


def first(desk: Desk, pair, where=HERE, *, settle: object = ...) -> str:
    """The first step, admitted and finished with its real result."""
    parent, asked, grant, _, _ = pair
    token = desk.scan(parent, where, asked)
    admitted = desk.admit(parent, where, asked, token)
    admitted.settle(deepcopy(grant) if settle is ... else settle)
    return token


@pytest.mark.parametrize("where", [HERE, LINKED], ids=["alone", "in-a-workflow"])
def test_the_result_of_the_first_step_covers_the_second_once(desk, pair, where) -> None:
    _, _, _, child, body = pair
    token = first(desk, pair, where)
    assert desk.admit(child, where, body, token).body == body
    assert desk.used == 2
    assert desk.refused(child, where, body, token)
    assert desk.conf._tokens == {}


def test_the_second_step_needs_the_first_one(desk, pair) -> None:
    parent, asked, _, child, body = pair
    token = desk.scan(parent, HERE, asked)
    # Reordered: nothing was approved yet.
    assert desk.refused(child, HERE, body, token)
    # Admitted, but its work is still running.
    admitted = desk.admit(parent, HERE, asked, token)
    assert desk.refused(child, HERE, body, token)
    # Only now it is done. The first step cannot be repeated with the same fingerprint.
    admitted.settle(deepcopy(pair[2]))
    assert desk.refused(parent, HERE, asked, token)
    assert desk.admit(child, HERE, body, token)


def test_a_failed_first_step_covers_nothing(desk, pair) -> None:
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    admitted = desk.admit(parent, HERE, asked, token)
    admitted.settle(None)
    assert desk.refused(child, HERE, body, token)
    admitted.settle(deepcopy(grant))  # Too late: a failure is final.
    assert desk.refused(child, HERE, body, token)


def test_the_first_result_cannot_be_replaced(desk, pair) -> None:
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    admitted = desk.admit(parent, HERE, asked, token)
    admitted.settle(deepcopy(grant))
    name = "approval_ref" if child == "research.run" else "consent_id"
    admitted.settle({**grant, name: OTHER})
    assert desk.refused(child, HERE, {**body, name: OTHER}, token)


SAME = [
    ("query", "PEP 696"),
    ("query", "PEP 695 "),
    ("expected_revision", 2),
    ("expected_revision", True),
    ("expected_revision", "1"),
    ("allowed_domains", ["docs.python.org", "peps.python.org"]),
    ("allowed_domains", ["peps.python.org"]),
    ("allowed_origins", ["https://docs.python.org", "https://peps.python.org"]),
    ("allowed_origins", [*SEARCH["allowed_origins"], "https://evil.example"]),
    ("max_search_results", 4),
    ("max_search_results", 2),
    ("max_pages_to_fetch", 2),
    ("max_pages_to_fetch", 0),
    ("approval_ref", OTHER),
    ("binding_digest", "e" * 64),
]
SAME_SYNTHESIS = [
    ("evidence_id", OTHER),
    ("citation_ids", ["src-2", "src-1"]),
    ("citation_ids", ["src-1"]),
    ("citation_ids", ["src-1", "src-2", "src-3"]),
    ("question", "What else?"),
    ("expected_revision", 3),
    ("provider_profile", "gpt-5.4-mini-2026-12"),
    ("provider_profile", "mock"),
    ("consent_id", OTHER),
    ("consent_id", None),
    ("synthesis_digest", "e" * 64),
    ("synthesis_digest", None),
]
CHANGES = [("search", *c) for c in SAME] + [("synthesis", *c) for c in SAME_SYNTHESIS]


@pytest.mark.parametrize(("which", "name", "value"), CHANGES)
def test_any_other_second_step_needs_a_new_fingerprint(desk, which, name, value) -> None:
    pair = PAIRS[which]
    _, _, _, child, body = pair
    token = first(desk, pair)
    assert body[name] != value or type(body[name]) is not type(value)
    assert desk.refused(child, HERE, {**body, name: value}, token)
    # Left out or added: a default is never filled in silently.
    assert desk.refused(child, HERE, {k: v for k, v in body.items() if k != name}, token)
    assert desk.refused(child, HERE, {**body, "extra": 1}, token)
    # A wrong attempt does not use up or widen the right one.
    assert desk.admit(child, HERE, body, token)


@pytest.mark.parametrize(
    ("approved", "used"),
    [
        (HERE, {"conversation_id": OTHER}),
        (HERE, LINKED),
        (LINKED, HERE),
        (LINKED, {"conversation_id": ID, "workflow_id": OTHER}),
    ],
    ids=["other-chat", "workflow-added", "workflow-removed", "other-workflow"],
)
def test_another_chat_or_workflow_is_refused(desk, pair, approved, used) -> None:
    _, _, _, child, body = pair
    token = first(desk, pair, approved)
    assert desk.refused(child, used, body, token)


@pytest.mark.parametrize(
    "change",
    [
        {"query": "PEP 696"},
        {"allowed_domains": []},
        {"allowed_origins": ["https://evil.example"]},
        {"expected_revision": 7},
        {"max_search_results": 5},
        {"max_pages_to_fetch": 2},
        {"max_https_requests": 3},
        {"provider_id": "other"},
        {"max_search_requests": 2},
        {"max_search_credits": 2},
        {"max_search_credits": True},
        {"monetary_micro_usd": 1},
        {"approval_ref": ""},
        {"binding_digest": "short"},
        {"binding_digest": None},
    ],
    ids=lambda c: next(iter(c)),
)
def test_a_search_with_other_terms_than_confirmed_is_not_covered(desk, change) -> None:
    grant = {**GRANT, **change}
    token = first(desk, PAIRS["search"], settle=grant)
    body = {name: grant[name] for name in RUN}
    assert desk.refused("research.run", HERE, body, token)
    assert desk.refused("research.run", HERE, RUN, token)


@pytest.mark.parametrize(
    "change",
    [
        {"evidence_id": OTHER},
        {"citation_ids": ["src-2", "src-1"]},
        {"profile_key": "gpt-5.4-mini-2026-12"},
        {"conversation_revision": 3},
        {"max_reservation_micro_usd": 901},
        {"max_reservation_micro_usd": 899},
        {"max_reservation_micro_usd": None},
        {"consent_id": "x"},
        {"synthesis_digest": "short"},
    ],
    ids=lambda c: next(iter(c)),
)
def test_a_synthesis_with_another_price_or_source_is_not_covered(desk, change) -> None:
    token = first(desk, PAIRS["synthesis"], settle={**CONSENTED, **change})
    assert desk.refused("research.synthesize", HERE, SYNTHESIZE, token)


def test_the_normalised_scope_must_be_the_one_that_was_confirmed(desk) -> None:
    """The service writes addresses in one form. If that changes them, the owner looks again."""
    asked = {**AUTHORIZE, "allowed_origins": ["https://PEPS.python.org/"]}
    pair = ("research.authorize", asked, GRANT, "research.run", RUN)
    token = first(desk, pair)
    assert desk.refused("research.run", HERE, RUN, token)


def test_a_search_without_pages_reads_no_page(desk) -> None:
    asked = {**AUTHORIZE, "max_pages_to_fetch": 0}
    grant = {**GRANT, "max_pages_to_fetch": 0, "allowed_origins": [], "max_https_requests": 0}
    body = {**RUN, "max_pages_to_fetch": 0}
    pair = ("research.authorize", asked, grant, "research.run", body)
    token = first(desk, pair)
    assert desk.refused("research.run", HERE, {**body, "max_pages_to_fetch": 1}, token)
    assert desk.admit("research.run", HERE, body, token)


@pytest.mark.parametrize("name", ["max_https_requests", "allowed_domains", "max_search_results"])
def test_a_default_that_was_not_shown_is_not_covered(desk, name) -> None:
    asked = {k: v for k, v in AUTHORIZE.items() if k != name}
    pair = ("research.authorize", asked, GRANT, "research.run", RUN)
    token = first(desk, pair)
    assert desk.refused("research.run", HERE, RUN, token)


def test_sixty_seconds_count_from_the_scan(desk, pair) -> None:
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    desk.now += 40
    desk.admit(parent, HERE, asked, token).settle(deepcopy(grant))
    desk.now += 19.9
    late = deepcopy(desk.conf._tokens)
    assert desk.admit(child, HERE, body, token)
    desk.conf._tokens.update(late)
    desk.now += 0.1
    assert desk.refused(child, HERE, body, token)


def test_a_result_after_sixty_seconds_covers_nothing(desk, pair) -> None:
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    admitted = desk.admit(parent, HERE, asked, token)
    desk.now += 60
    admitted.settle(deepcopy(grant))
    assert desk.refused(child, HERE, body, token)


@pytest.mark.parametrize("when", ["before-the-result", "after-the-result"])
def test_the_end_of_the_session_ends_the_fingerprint(desk, pair, when) -> None:
    """Sign-out, a new sign-in, removal and the end of the period all call the same listener."""
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    admitted = desk.admit(parent, HERE, asked, token)
    if when == "after-the-result":
        admitted.settle(deepcopy(grant))
    for ended in desk.phones.ended:
        ended()
    admitted.settle(deepcopy(grant))
    assert desk.conf._tokens == {}
    assert desk.refused(child, HERE, body, token)


@pytest.mark.parametrize("device", [Device(2, 1), Device(1, 2)], ids=["phone", "session"])
def test_another_phone_or_session_is_refused(desk, pair, device) -> None:
    _, _, _, child, body = pair
    token = first(desk, pair)
    desk.phones.live = device
    claim = Claim(device, child, BY_NAME[child].covered_by, HERE, body)
    assert not desk.conf.redeem(token, claim)
    # The right phone, but no longer signed in.
    claim = Claim(PHONE, child, BY_NAME[child].covered_by, HERE, body)
    assert not desk.conf.redeem(token, claim)


def test_a_result_for_a_session_that_ended_is_not_bound(desk, pair) -> None:
    parent, asked, grant, child, body = pair
    token = desk.scan(parent, HERE, asked)
    admitted = desk.admit(parent, HERE, asked, token)
    desk.phones.live = Device(1, 2)
    admitted.settle(deepcopy(grant))
    desk.phones.live = PHONE
    assert desk.refused(child, HERE, body, token)


def test_a_fingerprint_for_one_pair_never_covers_the_other(desk) -> None:
    search = first(desk, PAIRS["search"])
    synthesis = first(desk, PAIRS["synthesis"])
    assert desk.refused("research.synthesize", HERE, SYNTHESIZE, search)
    assert desk.refused("research.run", HERE, RUN, synthesis)
    for operation in ("chats.send", "coding.approve", "workflows.plan"):
        claim = Claim(PHONE, operation, BY_NAME[operation].covered_by, HERE, dict(RUN))
        assert not desk.conf.redeem(search, claim)


def test_an_own_fingerprint_always_works(desk, pair) -> None:
    """For example synthesis by the mock or a local model, which has no consent."""
    _, _, _, child, body = pair
    token = desk.scan(child, HERE, body)
    assert desk.refused(child, HERE, {**body, "expected_revision": 9}, token)
    assert desk.admit(child, HERE, body, token)
    assert desk.refused(child, HERE, body, token)


def test_an_own_fingerprint_binds_nothing_later(desk) -> None:
    """A result reported for an operation that covers nothing changes nothing."""
    token = desk.scan("coding.approve", {"task_id": ID}, {"decision": "approve"})
    admitted = desk.admit("coding.approve", {"task_id": ID}, {"decision": "approve"}, token)
    admitted.settle({"approval_ref": REF})
    assert desk.conf._tokens == {}


def test_operations_without_a_fingerprint_have_nothing_to_settle(desk) -> None:
    admitted = desk.admit("coding.cancel", {"task_id": ID}, {}, None)
    admitted.settle({"approval_ref": REF})
    assert desk.conf._tokens == {}


def test_values_that_cannot_be_compared_are_refused(desk) -> None:
    token = first(desk, PAIRS["search"])
    for value in (1.0, float("nan"), {"a": 1.5}, 2**60):
        claim = Claim(
            PHONE, "research.run", "research.authorize", HERE, {**RUN, "expected_revision": value}
        )
        assert not desk.conf.redeem(token, claim)
    broken = first(desk, PAIRS["search"], settle={**GRANT, "max_search_results": 3.0})
    assert desk.refused("research.run", HERE, RUN, broken)
