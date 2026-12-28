"""Fresh passkey confirmations for remote operations (Stage 4+).

One laptop-issued challenge is bound to one exact Claim (device, sign-in session, operation,
parameters, and body). A verified passkey scan mints a single-use, 60-second confirmation token
that also covers one dependent request named via ``covered_by``:

- ``chats.consent`` -> ``chats.send``: the confirmed body already names what the message must match.
- ``research.authorize`` -> ``research.run`` and ``research.consent`` -> ``research.synthesize``:
  only the real result of the first step decides what the second one must be (``settle``).

All challenges and tokens clear immediately on sign-out, session rotation, revocation, or
remote off.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import RLock
from typing import TYPE_CHECKING

from ai_assistant.api.auth import Principal
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.clock import elapsed
from ai_assistant.remote.constants import DONE_FIXES, ENABLED_STAGE
from ai_assistant.remote.identity import Claim, Device
from ai_assistant.remote.link import Handler, Reply
from ai_assistant.remote.permissions import TABLE, Decision, Refused, Rule, check, find
from ai_assistant.remote.webauthn import challenge_of, decode

if TYPE_CHECKING:
    from ai_assistant.remote.phones import Phones

CONFIRM_SECONDS = 60.0
MAX_CHALLENGES = 8
MAX_TOKENS = 16
_MAX_NUMBER = 2**53 - 1
_HEX64 = re.compile(r"[0-9a-f]{64}")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_COVERED_PARENTS: frozenset[str] = frozenset(
    item.covered_by for item in TABLE if item.covered_by is not None
)


def _check_plain(value: object) -> None:
    """Allow only values that serialize deterministically across Python and JavaScript."""
    if value is None or isinstance(value, (bool, str)):
        return
    if type(value) is int and abs(value) <= _MAX_NUMBER:
        return
    if isinstance(value, list):
        for item in value:
            _check_plain(item)
        return
    if isinstance(value, dict) and all(isinstance(key, str) and key.isascii() for key in value):
        for item in value.values():
            _check_plain(item)
        return
    raise ValueError("Unsupported value in confirmation claim.")


def _canonical(value: object) -> str:
    _check_plain(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _fields(body: dict[str, object] | None, *names: str) -> list[str]:
    if body is None or body.keys() != set(names):
        raise Refused(422, "INVALID_INPUT")
    values = [body[name] for name in names]
    if not all(isinstance(value, str) and len(value) <= 8192 for value in values):
        raise Refused(422, "INVALID_INPUT")
    return [str(value) for value in values]


# The price of a search. It is fixed, and the phone shows it before the scan.
_SEARCH_PRICE = {
    "provider_id": "tavily",
    "max_search_requests": 1,
    "max_search_credits": 1,
    "monetary_micro_usd": 0,
}


def _second_step(
    operation: str, body: Mapping[str, object], result: Mapping[str, object]
) -> str | None:
    """The one second step that this result allows, or None if it is not what was confirmed.

    A field that the phone left out is a KeyError: a default that was not shown is not confirmed.
    """
    if body.get("confirmed") is not True:
        return None
    if operation == "research.authorize":
        keep = (
            "query",
            "expected_revision",
            "allowed_domains",
            "allowed_origins",
            "max_search_results",
            "max_pages_to_fetch",
        )
        # Without pages, the service allows no address and no page request at all.
        reads = body["max_pages_to_fetch"] != 0
        confirmed = {
            **{name: body[name] for name in keep},
            "allowed_origins": body["allowed_origins"] if reads else [],
            "max_https_requests": body["max_https_requests"] if reads else 0,
            **_SEARCH_PRICE,
        }
        following = {name: body[name] for name in keep}
        reference, digest = "approval_ref", "binding_digest"
    elif operation == "research.consent":
        confirmed = {
            "evidence_id": body["evidence_id"],
            "citation_ids": body["citation_ids"],
            "profile_key": body["profile_key"],
            "conversation_revision": body["expected_revision"],
            "max_reservation_micro_usd": body["max_reservation_micro_usd"],
        }
        following = {
            "evidence_id": body["evidence_id"],
            "citation_ids": body["citation_ids"],
            "question": body["question"],
            "expected_revision": body["expected_revision"],
            "provider_profile": body["profile_key"],
        }
        reference, digest = "consent_id", "synthesis_digest"
    else:
        return None
    if _canonical({name: result[name] for name in confirmed}) != _canonical(confirmed):
        return None
    for name, form in ((reference, _UUID), (digest, _HEX64)):
        value = result[name]
        if not isinstance(value, str) or form.fullmatch(value) is None:
            return None
        following[name] = value
    return _canonical(following)


@dataclass(frozen=True, slots=True)
class _Challenge:
    device: Device
    operation: str
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)
    params_canon: str = field(repr=False)
    body_canon: str = field(repr=False)
    expires: float


@dataclass(slots=True)
class _Token:
    device: Device
    operation: str
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)
    params_canon: str = field(repr=False)
    body_canon: str = field(repr=False)
    expires: float
    primary_used: bool = False
    # Set once, from the first step's real result: the exact body of the one second step.
    following: str | None = field(default=None, repr=False)


class PhoneConfirmations:
    """Real Confirmations implementation backed by the paired phone's passkey."""

    def __init__(
        self,
        phones: Phones,
        audit: Callable[[str, int], None],
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
        clock: Callable[[], float] = elapsed,
    ) -> None:
        self._phones = phones
        self._audit = audit
        self._stage = stage
        self._fixes = fixes
        self._clock = clock
        self._lock = RLock()
        self._challenges: OrderedDict[str, _Challenge] = OrderedDict()
        self._tokens: OrderedDict[str, _Token] = OrderedDict()
        self._generation = 0
        phones.on_session_end(self.clear)

    def clear(self) -> None:
        """Drop every pending challenge and issued token immediately."""
        with self._lock:
            self._generation += 1
            self._challenges.clear()
            self._tokens.clear()

    def _prune(self, now: float) -> None:
        for key in [k for k, v in self._challenges.items() if now >= v.expires]:
            self._challenges.pop(key, None)
        for key in [k for k, v in self._tokens.items() if now >= v.expires]:
            self._tokens.pop(key, None)

    def _refuse_confirmation(self) -> bool:
        self._phones.record_failure("remote_confirmation_refused")
        return False

    def _covered_match(self, entry: _Token, claim: Claim) -> bool:
        """Check that a covered follow-up request matches the confirmed primary consent."""
        if entry.operation in ("research.authorize", "research.consent"):
            try:
                return (
                    entry.following is not None
                    and _canonical(claim.params) == entry.params_canon
                    and _canonical(claim.body) == entry.following
                )
            except ValueError:
                return False
        if (
            claim.operation != "chats.send"
            or entry.operation != "chats.consent"
            or claim.params != entry.params
            or not isinstance(claim.body, dict)
            or not isinstance(entry.body, dict)
        ):
            return False
        consent_id = claim.body.get("consent_id")
        if not isinstance(consent_id, str) or not consent_id:
            return False
        review_digest = entry.body.get("review_digest")
        if (
            not isinstance(review_digest, str)
            or _HEX64.fullmatch(review_digest) is None
            or claim.body.get("consent_digest") != review_digest
        ):
            return False
        send_rev = claim.body.get("expected_revision")
        consent_rev = entry.body.get("expected_revision")
        send_hist = claim.body.get("include_history", True)
        consent_hist = entry.body.get("include_history", True)
        return (
            claim.body.get("text") == entry.body.get("text")
            and type(send_rev) is int
            and type(consent_rev) is int
            and send_rev == consent_rev
            and claim.body.get("provider_profile") == entry.body.get("profile_key")
            and type(send_hist) is bool
            and type(consent_hist) is bool
            and send_hist == consent_hist
        )

    def redeem(self, token: str, claim: Claim) -> bool:
        """Redeem a confirmation token once for its exact Claim (or its one covered follow-up)."""
        if claim.device.session <= 0 or not self._phones.active(claim.device):
            return self._refuse_confirmation()
        used = False
        with self._lock:
            now = self._clock()
            self._prune(now)
            entry = self._tokens.get(token)
            if entry is not None and now < entry.expires and entry.device == claim.device:
                if claim.operation == entry.operation and not entry.primary_used:
                    try:
                        params_canon = _canonical(claim.params)
                        body_canon = _canonical(claim.body)
                    except ValueError:
                        used = False
                    else:
                        if params_canon == entry.params_canon and body_canon == entry.body_canon:
                            if entry.operation in _COVERED_PARENTS:
                                entry.primary_used = True
                            else:
                                self._tokens.pop(token, None)
                            used = True
                elif claim.covered_by == entry.operation and entry.primary_used:
                    if self._covered_match(entry, claim):
                        self._tokens.pop(token, None)
                        used = True

        if not used:
            return self._refuse_confirmation()
        self._audit("remote_confirmation_used", 0)
        return True

    def settle(self, token: str, claim: Claim, result: Mapping[str, object] | None) -> None:
        """Bind the second step to what the first one really gave. A failure ends the token.

        Nothing is bound after 60 seconds, after the session ended, or a second time.
        """
        if claim.operation not in ("research.authorize", "research.consent"):
            return
        following = None
        if result is not None and self._phones.active(claim.device):
            try:
                following = _second_step(claim.operation, claim.body or {}, result)
            except (KeyError, ValueError):
                following = None
        with self._lock:
            self._prune(self._clock())
            entry = self._tokens.get(token)
            if (
                entry is None
                or entry.device != claim.device
                or entry.operation != claim.operation
                or not entry.primary_used
                or entry.following is not None
            ):
                return
            if following is None:
                del self._tokens[token]
            else:
                entry.following = following

    def _start(self, admitted: Admitted) -> dict[str, object]:
        device = admitted.device
        if device is None or device.id <= 0 or device.session <= 0:
            raise Refused(401, "UNAUTHORIZED")
        body = admitted.body
        if body is None or body.keys() != {"operation", "params", "body"}:
            raise Refused(422, "INVALID_INPUT")
        op_name = body["operation"]
        params = body["params"]
        op_body = body["body"]
        if (
            not isinstance(op_name, str)
            or not isinstance(params, dict)
            or not (op_body is None or isinstance(op_body, dict))
        ):
            raise Refused(422, "INVALID_INPUT")
        operation = find(op_name, stage=self._stage, fixes=self._fixes)
        if operation.decision is not Decision.CONFIRM:
            raise Refused(403, "LAPTOP_ONLY")
        check(
            operation,
            params,
            op_body,
            "k" if Rule.NEEDS_KEY in operation.rules else None,
        )
        if operation.name == "chats.consent":
            digest = op_body.get("review_digest") if isinstance(op_body, dict) else None
            if not isinstance(digest, str) or _HEX64.fullmatch(digest) is None:
                raise Refused(422, "INVALID_INPUT")
        try:
            params_canon = _canonical(params)
            body_canon = _canonical(op_body)
        except ValueError:
            raise Refused(422, "INVALID_INPUT") from None
        challenge = token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._prune(now)
            self._challenges[challenge] = _Challenge(
                device=device,
                operation=operation.name,
                params=deepcopy(params),
                body=deepcopy(op_body),
                params_canon=params_canon,
                body_canon=body_canon,
                expires=now + CONFIRM_SECONDS,
            )
            while len(self._challenges) > MAX_CHALLENGES:
                self._challenges.popitem(last=False)
        return {"challenge": challenge, "expires_in": int(CONFIRM_SECONDS)}

    def _finish(self, admitted: Admitted) -> dict[str, object]:
        device = admitted.device
        if device is None or device.id <= 0 or device.session <= 0:
            raise Refused(401, "UNAUTHORIZED")
        credential, client_data, authenticator, signature = _fields(
            admitted.body, "credential", "client_data", "authenticator_data", "signature"
        )
        try:
            raw = decode(client_data)
            challenge = challenge_of(raw, "webauthn.get")
        except ValueError:
            self._phones.record_failure("remote_confirmation_refused")
            raise Refused(403, "CONFIRMATION_FAILED") from None
        with self._lock:
            now = self._clock()
            self._prune(now)
            generation = self._generation
            # Single-use even if verification fails.
            pending = self._challenges.pop(challenge, None)
        if pending is None or now >= pending.expires or pending.device != device:
            self._phones.record_failure("remote_confirmation_refused")
            raise Refused(403, "CONFIRMATION_FAILED")
        try:
            self._phones.verify_passkey(
                device, credential, raw, decode(authenticator), decode(signature)
            )
        except ValueError:
            self._phones.record_failure("remote_confirmation_refused")
            raise Refused(403, "CONFIRMATION_FAILED") from None
        if not self._phones.active(device):
            raise Refused(401, "UNAUTHORIZED")
        token = token_urlsafe(32)
        with self._lock:
            if self._generation != generation:
                raise Refused(401, "UNAUTHORIZED")
            now = self._clock()
            self._prune(now)
            self._tokens[token] = _Token(
                device=device,
                operation=pending.operation,
                params=pending.params,
                body=pending.body,
                params_canon=pending.params_canon,
                body_canon=pending.body_canon,
                expires=now + CONFIRM_SECONDS,
            )
            while len(self._tokens) > MAX_TOKENS:
                self._tokens.popitem(last=False)
        return {"confirmation": token, "expires_in": int(CONFIRM_SECONDS)}

    def handlers(self) -> dict[str, Handler]:
        def on_thread(action: Callable[[Admitted], dict[str, object]]) -> Handler:
            async def handle(_: Principal, admitted: Admitted) -> Reply:
                result = await asyncio.to_thread(action, admitted)
                return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

            return handle

        return {
            "remote.confirm_start": on_thread(self._start),
            "remote.confirm": on_thread(self._finish),
        }
