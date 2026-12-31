"""C3: an unused consent belongs to the sign-in that asked for it."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from orchestration_fixture import COMBINED, MODEL, PROFILE, Runtime, proposed
from test_http_chat import BROWSER
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError
from ai_assistant.api.schemas import (
    ChatConsentRequest,
    MessageRequest,
    ResearchAuthorizeRequest,
    ResearchExecuteRequest,
    ResearchSynthesisConsentRequest,
    ResearchSynthesisExecuteRequest,
)
from ai_assistant.api.services import Services
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.storage.repositories import TaskRecords

OWNER = "owner"
QUERY = "PEP 695 type parameter syntax Python"
TEXT = "Consented question"
KINDS = ("chat", "research", "synthesis")
PASSWORD = "fixture passphrase for owner"
SEARCH = {
    "query": QUERY,
    "allowed_domains": ["peps.python.org", "docs.python.org"],
    "allowed_origins": ["https://docs.python.org", "https://peps.python.org"],
    "max_search_results": 3,
    "max_pages_to_fetch": 1,
}


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    seen = []
    original = Services.__init__

    def keep(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    monkeypatch.setattr(Services, "__init__", keep)
    result = Runtime(tmp_path, monkeypatch)
    result.services = seen
    return result


def sign_in(owner) -> dict[str, str]:
    """A new paired browser. It replaces the browser that was signed in before."""
    native = owner.native
    code = owner.http.post("/api/v1/auth/pairings", headers=native, json={}).json()["code"]
    reply = owner.http.post("/api/v1/auth/session", headers=BROWSER, json={"code": code})
    assert reply.status_code == 200, reply.text
    return {**BROWSER, "Authorization": "Bearer " + reply.json()["token"]}


def sign_out(owner, headers) -> None:
    reply = owner.http.post("/api/v1/auth/session/revoke", headers=headers, json={})
    assert reply.status_code == 204


class Consent:
    """One unused consent of each kind, asked for and used over HTTP."""

    def __init__(self, owner, kind: str) -> None:
        self.owner, self.kind = owner, kind
        owner.native = owner.headers
        owner.open_chat()
        if kind != "chat":
            assert self._post("/research/verify-account", owner.native, {}).status_code == 200
        if kind == "synthesis":
            grant = self._authorize(owner.native).json()
            done = self._research(owner.native, grant)
            assert done.status_code == 200, done.text
            self.evidence = {
                "evidence_id": done.json()["evidence_id"],
                "citation_ids": [c["citation_id"] for c in done.json()["citations"]],
                "question": QUERY,
            }
        self.revision = owner.revision()

    def _post(self, path, headers, body, **extra):
        return self.owner.http.post("/api/v1" + path, headers=headers | extra, json=body)

    def _path(self, end: str) -> str:
        return f"/conversations/{self.owner.chat}/{end}"

    def _authorize(self, headers):
        body = {**SEARCH, "expected_revision": self.owner.revision(), "confirmed": True}
        return self._post(
            self._path("research/authorize"), headers, body | {"max_https_requests": 2}
        )

    def _research(self, headers, grant):
        body = {
            **SEARCH,
            "expected_revision": self.owner.revision(),
            "approval_ref": grant["approval_ref"],
            "binding_digest": grant["binding_digest"],
        }
        return self._post(self._path("research"), headers, body)

    def ask(self, headers, status: int = 201) -> dict:
        if self.kind == "research":
            reply = self._authorize(headers)
        elif self.kind == "chat":
            reply = self._post(
                self._path("consent"),
                headers,
                {
                    "profile_key": PROFILE,
                    "text": TEXT,
                    "expected_revision": self.revision,
                    "confirmed": True,
                },
            )
        else:
            reply = self._post(
                self._path("research/synthesize/consent"),
                headers,
                self.evidence
                | {
                    "profile_key": PROFILE,
                    "expected_revision": self.revision,
                    "confirmed": True,
                },
            )
        assert reply.status_code == status, reply.text
        return reply.json()

    def use(self, headers, grant, key: str | None = None):
        if self.kind == "research":
            return self._research(headers, grant)
        if self.kind == "chat":
            body = {
                "text": TEXT,
                "expected_revision": self.revision,
                "provider_profile": PROFILE,
                "consent_id": grant["consent_id"],
                "consent_digest": grant["context_digest"],
            }
            return self._post(
                self._path("messages"), headers, body, **{"Idempotency-Key": key or str(uuid4())}
            )
        body = self.evidence | {
            "provider_profile": PROFILE,
            "expected_revision": self.revision,
            "consent_id": grant["consent_id"],
            "synthesis_digest": grant["synthesis_digest"],
        }
        return self._post(self._path("research/synthesize"), headers, body)

    def refused(self, headers, grant) -> None:
        reply = self.use(headers, grant)
        code = "RETRIEVAL_AUTH_INVALID" if self.kind == "research" else "CONSENT_REQUIRED"
        assert (reply.status_code, reply.json()["error"]["code"]) == (403, code), reply.text

    def accepted(self, headers, grant) -> None:
        reply = self.use(headers, grant)
        assert reply.status_code == (202 if self.kind == "chat" else 200), reply.text

    def spent(self) -> bool:
        reply = self.owner.http.get(
            f"/api/v1/conversations/{self.owner.chat}", headers=self.owner.native
        )
        return reply.json()["revision"] != self.revision


@pytest.mark.parametrize("kind", KINDS)
def test_other_session_is_refused_and_the_owner_of_the_consent_can_still_use_it(runtime, kind):
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        browser = sign_in(owner)
        grant = consent.ask(browser)
        for _ in range(3):
            consent.refused(owner.native, grant)
        assert not consent.spent()
        consent.accepted(browser, grant)
        # Single use is unchanged, for its own session too.
        assert consent.use(browser, grant).status_code in (403, 409)


@pytest.mark.parametrize("ending", ["sign_out", "replaced", "expired"])
@pytest.mark.parametrize("kind", KINDS)
def test_consent_of_an_ended_session_is_never_usable_again(runtime, kind, ending):
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        browser = sign_in(owner)
        if ending == "expired":
            runtime.pass_time(seconds=880)  # Twenty seconds before the idle limit.
            if kind == "research":
                consent._post("/research/verify-account", owner.native, {})
            if kind == "synthesis":
                pytest.skip("Evidence lasts ten minutes, so it ends before the sign-in does.")
        grant = consent.ask(owner.native if ending == "expired" else browser)
        if ending == "expired":
            # Asking extends the browser's idle time, so the browser asks through the service.
            grant = _ask_as(runtime, consent, "laptop:1")
            runtime.pass_time(seconds=25)
        elif ending == "sign_out":
            sign_out(owner, browser)
        again = sign_in(owner)
        assert consent.use(browser, grant).status_code == 401
        consent.refused(again, grant)
        consent.refused(owner.native, grant)
        assert not consent.spent()


def _ask_as(runtime, consent, session: str) -> dict:
    services = runtime.services[-1]
    chat = UUID(consent.owner.chat)
    if consent.kind == "chat":
        body = ChatConsentRequest(
            profile_key=PROFILE, text=TEXT, expected_revision=consent.revision, confirmed=True
        )
        reply = services.request_live_consent(OWNER, chat, body, session=session)
    elif consent.kind == "research":
        body = ResearchAuthorizeRequest(
            **SEARCH, max_https_requests=2, expected_revision=consent.revision, confirmed=True
        )
        reply = services.authorize_public_research(OWNER, chat, body, session=session)
    else:
        body = ResearchSynthesisConsentRequest(
            **consent.evidence,
            profile_key=PROFILE,
            expected_revision=consent.revision,
            confirmed=True,
        )
        reply = services.request_research_synthesis_consent(OWNER, chat, body, session=session)
    return reply.model_dump(mode="json")


@pytest.mark.parametrize("kind", KINDS)
def test_phone_key_separates_sign_ins_of_the_same_phone(runtime, kind):
    """Track C passes phone:<device.id>:<device.session>."""
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        services, chat = runtime.services[-1], UUID(owner.chat)
        grant = _ask_as(runtime, consent, "phone:1:1")

        def use(session: str):
            if kind == "chat":
                body = MessageRequest(
                    text=TEXT,
                    expected_revision=consent.revision,
                    provider_profile=PROFILE,
                    consent_id=grant["consent_id"],
                    consent_digest=grant["context_digest"],
                )
                return services.submit_message(OWNER, chat, str(uuid4()), body, session=session)
            if kind == "research":
                body = ResearchExecuteRequest(
                    **SEARCH,
                    expected_revision=consent.revision,
                    approval_ref=grant["approval_ref"],
                    binding_digest=grant["binding_digest"],
                )
                work = services.execute_public_research
            else:
                body = ResearchSynthesisExecuteRequest(
                    **consent.evidence,
                    expected_revision=consent.revision,
                    provider_profile=PROFILE,
                    consent_id=grant["consent_id"],
                    synthesis_digest=grant["synthesis_digest"],
                )
                work = services.execute_research_synthesis

            async def run():
                return await work(OWNER, chat, body, session=session)

            return owner.http.portal.call(run)

        for other in ("phone:1:2", "phone:2:1", "phone:1", "laptop:1", "native", ""):
            with pytest.raises((PublicError, RetrievalError)):
                use(other)
        consent.refused(owner.native, grant)
        assert not consent.spent()
        assert use("phone:1:1") is not None
        assert consent.spent()


def test_two_signed_in_laptop_browsers_do_not_share_a_consent(runtime):
    with runtime.boot() as owner:
        consent = Consent(owner, "chat")
        owner.http.base_url = "https://127.0.0.1:8000"  # httpx sends Secure cookies over HTTPS.

        def account(action, **body):
            owner.http.cookies.clear()
            reply = owner.http.post(f"/api/v1/account/{action}", headers=BROWSER, json=body)
            assert reply.status_code == 200, reply.text
            cookie = "; ".join(f"{k}={v}" for k, v in owner.http.cookies.items())
            owner.http.cookies.clear()
            return {**BROWSER, "X-Studio-CSRF": reply.json()["csrf"], "Cookie": cookie}

        code = owner.post("/auth/pairings", 201)["code"]
        first = account("enroll", password=PASSWORD, code=code)
        second = account("login", password=PASSWORD)
        grant = consent.ask(first)
        consent.refused(second, grant)
        assert not consent.spent()
        sign_out(owner, first)
        third = account("login", password=PASSWORD)
        for headers in (second, third, owner.native):
            consent.refused(headers, grant)
        assert not consent.spent()


@pytest.mark.parametrize("kind", KINDS)
def test_expired_consent_stays_expired(runtime, kind):
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        grant = consent.ask(owner.native)
        runtime.pass_time(seconds=121 if kind == "research" else 61)
        reply = consent.use(owner.native, grant)
        assert reply.status_code == 410, reply.text


@pytest.mark.parametrize("kind", ["chat", "synthesis"])
def test_another_session_cannot_remove_an_expired_consent(runtime, kind):
    """An expired consent answers 410 only to its own session."""
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        browser = sign_in(owner)
        grant = consent.ask(browser)
        runtime.pass_time(seconds=61)
        consent.refused(owner.native, grant)
        assert consent.use(browser, grant).status_code == 410


@pytest.mark.parametrize("kind", KINDS)
def test_same_question_reuses_the_open_consent_of_the_same_session(runtime, kind):
    """C4 table: another unused approval is not created for the same device and content."""
    name = "approval_ref" if kind == "research" else "consent_id"
    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        browser = sign_in(owner)
        first = consent.ask(browser)
        runtime.pass_time(seconds=10)
        with ThreadPoolExecutor(20) as pool:
            repeats = list(pool.map(lambda _: consent.ask(browser), range(20)))
        assert {r[name] for r in repeats} == {first[name]}
        assert {r["expires_at"] for r in repeats} == {first["expires_at"]}  # Never extended.
        other = consent.ask(owner.native)
        assert other[name] != first[name]
        consent.accepted(browser, first)
        assert consent.use(browser, repeats[0]).status_code in (403, 409)


def test_twenty_identical_first_requests_create_one_consent(runtime):
    with runtime.boot() as owner:
        consent = Consent(owner, "chat")
        with ThreadPoolExecutor(20) as pool:
            grants = list(pool.map(lambda _: consent.ask(owner.native), range(20)))
        assert len({g["consent_id"] for g in grants}) == 1
    connection = sqlite3.connect(runtime.path)
    try:
        granted = connection.execute(
            "SELECT count(*) FROM audit_events WHERE event_code='live_chat_consent_granted'"
        ).fetchone()
    finally:
        connection.close()
    assert granted == (1,)


def test_changed_question_gets_its_own_consent(runtime, monkeypatch):
    with runtime.boot() as owner:
        consent = Consent(owner, "chat")
        first = consent.ask(owner.native)
        monkeypatch.setattr("test_consent_session_c3.TEXT", TEXT + " again")
        assert consent.ask(owner.native)["consent_id"] != first["consent_id"]


def test_planning_consent_carries_the_session_that_confirmed(runtime, monkeypatch):
    seen: list[tuple[str, str]] = []

    def watch(name: str) -> None:
        call = getattr(Services, name)

        def spy(self, *args, **kwargs):
            seen.append((name, kwargs.get("session", "missing")))
            return call(self, *args, **kwargs)

        monkeypatch.setattr(Services, name, spy)

    watch("request_live_consent")
    watch("submit_message")
    with runtime.boot() as owner:
        owner.native = owner.headers
        owner.open_chat()
        plan = owner.ask(COMBINED, provider="deepseek", model=MODEL)
        runtime.reply = lambda _: proposed(("retrieve", "pricing discount", ()))
        owner.headers = sign_in(owner)
        assert owner.propose(plan)["planning"]["state"] == "applied"
        assert len(runtime.sent) == 1
    assert seen == [("request_live_consent", "laptop:1"), ("submit_message", "laptop:1")]


@pytest.mark.parametrize("kind", KINDS)
def test_consent_without_an_audit_entry_is_never_granted(runtime, monkeypatch, kind):
    """A failed audit write must not leave a consent that the next request finds."""
    code = {
        "chat": "live_chat_consent_granted",
        "research": "live_research_auth_registered",
        "synthesis": "research_synthesis_consent_granted",
    }[kind]

    def granted() -> int:
        connection = sqlite3.connect(runtime.path)
        try:
            return connection.execute(
                "SELECT count(*) FROM audit_events WHERE event_code=?", (code,)
            ).fetchone()[0]
        finally:
            connection.close()

    with runtime.boot() as owner:
        consent = Consent(owner, kind)
        before = granted()
        real = TaskRecords.append_audit

        def broken(self, entry):
            if entry.event_code == code:
                raise sqlite3.OperationalError("disk I/O error")
            return real(self, entry)

        with monkeypatch.context() as patch:
            patch.setattr(TaskRecords, "append_audit", broken)
            consent.ask(owner.native, status=503)
        assert granted() == before
        grant = consent.ask(owner.native)
        assert granted() == before + 1
        consent.accepted(owner.native, grant)


def test_planning_stops_when_the_sign_in_ends_after_its_consent(runtime, monkeypatch):
    real = Services.request_live_consent
    with runtime.boot() as owner:
        owner.native = owner.headers
        owner.open_chat()
        plan = owner.ask(COMBINED, provider="deepseek", model=MODEL)
        runtime.reply = lambda _: proposed(("retrieve", "pricing discount", ()))
        browser = owner.headers = sign_in(owner)

        def then_sign_out(self, *args, **kwargs):
            grant = real(self, *args, **kwargs)
            sign_out(owner, browser)
            return grant

        monkeypatch.setattr(Services, "request_live_consent", then_sign_out)
        owner.propose(plan, 401)
        assert runtime.sent == []
        owner.headers = owner.native
        assert owner.workflow(plan)["planning"]["state"] != "running"


def test_session_key_names_one_sign_in(runtime):
    settings = runtime_settings()
    now = [0.0]
    auth = OwnerAuth(settings, lambda: now[0])
    native = auth.authenticate(
        f"Bearer {settings.local_api_token.get_secret_value()}", browser=False, passive=False
    )
    assert auth.session_key(native) == "native"

    def pair() -> Principal:
        token, _ = auth.exchange(auth.issue_pairing(native)[0])
        return auth.authenticate(f"Bearer {token}", browser=True, passive=False)

    first = pair()
    assert auth.session_key(first) == "laptop:1"
    second = pair()
    assert auth.session_key(second) == "laptop:2"
    auth.vault.replace(PASSWORD, "enroll")
    token, _ = auth.vault.issue("binding", False)
    account = Principal("browser", -auth.vault.authenticate(token, "binding", True))
    assert auth.session_key(account) == f"laptop:{account.epoch}"
    now[0] = 1e9
    # An ended sign-in has no key, and a phone never gets one from its principal.
    for ended in (first, second, account, Principal("remote", 1)):
        with pytest.raises(PublicError) as error:
            auth.session_key(ended)
        assert error.value.status == 401


def runtime_settings():
    from test_research_synthesis import _make_settings

    return _make_settings()
