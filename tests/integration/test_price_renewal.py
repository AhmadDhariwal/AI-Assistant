"""Price changeover: exact boundaries, restart, old reservations, warnings, consent binding."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_codex_limits_p306 import approve, finished, propose, studio
from test_direct_chat_app import BASE, _pair_session
from test_live_browser_chat import _live_settings

from ai_assistant.api.app import create_app
from ai_assistant.coding import workflow as workflow_module
from ai_assistant.domain.lifecycle import IntakeAdmission, TaskIntake
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.contracts import GatewayError, Meter
from ai_assistant.llm.profiles import (
    EFFECTIVE_UNTIL,
    FUTURE_DEEPSEEK_PRO_REVISIONS,
    GEMINI_4_CACHE_WRITES_FROM,
    PROFILE_REVISIONS,
    QUALIFIED_LIVE_CHAT_KEYS,
    RENEWAL_UNTIL,
    get_live_chat_profile,
    get_reviewed_profile,
    resolve_reviewed_profile,
)
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    BudgetDenied,
    Ledger,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.repositories import Conflict, TaskRepository

SECOND = timedelta(seconds=1)
LUNA = "openai-gpt-6-luna-standard-2026-12"
DEEPSEEK = "deepseek-flash-nonthinking-2026-12"
HYDROGEN = "gemini-4-hydrogen-standard-2026-12"
ALL_REVISIONS = (*PROFILE_REVISIONS.values(), FUTURE_DEEPSEEK_PRO_REVISIONS)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.mark.parametrize("revisions", ALL_REVISIONS, ids=lambda item: item[0].key)
def test_revisions_are_contiguous_bounded_and_distinct(revisions) -> None:
    rates = [item.pricing.revision for item in revisions]
    assert rates[0].effective_until == EFFECTIVE_UNTIL == datetime(2027, 1, 1, tzinfo=UTC)
    for old, new in zip(rates, rates[1:], strict=False):
        assert old.effective_until == new.effective_from
        assert (old.provider, old.model, old.endpoint) == (new.provider, new.model, new.endpoint)
    # Three months from the review date, not from the changeover.
    assert rates[-1].effective_until == RENEWAL_UNTIL == datetime(2027, 3, 26, tzinfo=UTC)
    # Renewing a price changes no limit.
    assert len({item.qualification_profile.model_dump_json() for item in revisions}) == 1


def test_rate_ids_are_unique_and_the_first_prices_are_unedited() -> None:
    rates = [item.pricing.revision for revisions in ALL_REVISIONS for item in revisions]
    assert len({rate.id for rate in rates}) == len(rates) == 15
    first = {
        key: (str(item[0].pricing.revision.id)[-12:], item[0].pricing.tariff.base.model_dump())
        for key, item in PROFILE_REVISIONS.items()
    }
    assert {key: (tail, *base.values()) for key, (tail, base) in first.items()} == {
        DEEPSEEK: ("03d500000101", 300_000, 1_200_000, 6_000, 0),
        LUNA: ("01a600000101", 100_000, 500_000, 10_000, 25_000),
        "gemini-3.5-flash-lite-standard-2026-12": ("02b350000101", 300_000, 2_500_000, 30_000, 0),
        "openai-gpt-6.1-terra-standard-2026-12": (
            "01a610000102",
            1_000_000,
            5_000_000,
            25_000,
            250_000,
        ),
        "gemini-3.8-flash-standard-2026-12": ("02b380000102", 750_000, 3_750_000, 75_000, 0),
        HYDROGEN: ("02b400000103", 1_500_000, 7_500_000, 75_000, 0),
    }


@pytest.mark.parametrize("key", PROFILE_REVISIONS)
def test_exactly_one_price_applies_around_every_changeover(key: str) -> None:
    revisions = PROFILE_REVISIONS[key]
    for old, new in zip(revisions, revisions[1:], strict=False):
        change = new.pricing.revision.effective_from
        for at, expected, other in (
            (change - SECOND, old, new),
            (change, new, old),
            (change + SECOND, new, old),
        ):
            found = get_reviewed_profile(key, at)
            assert found is expected
            found.pricing.effective(found.destination, at)
            assert resolve_reviewed_profile(found.destination, found.pricing) is found
            with pytest.raises(GatewayError, match="UNKNOWN_PRICING"):
                other.pricing.effective(other.destination, at)


@pytest.mark.parametrize("key", PROFILE_REVISIONS)
def test_a_price_is_never_extended(key: str) -> None:
    last = get_reviewed_profile(key, RENEWAL_UNTIL - SECOND)
    last.pricing.effective(last.destination, RENEWAL_UNTIL - SECOND)
    for at in (RENEWAL_UNTIL, RENEWAL_UNTIL + SECOND, datetime(2026, 12, 1, tzinfo=UTC)):
        profile = get_reviewed_profile(key, at)
        with pytest.raises(GatewayError, match="UNKNOWN_PRICING"):
            profile.pricing.effective(profile.destination, at)


def test_announced_changes_take_effect_on_their_dates() -> None:
    flash = "gemini-3.8-flash-standard-2026-12"
    meter = Meter(input_tokens=1000, output_tokens=1000)
    before = get_reviewed_profile(flash, EFFECTIVE_UNTIL - SECOND).pricing.tariff.charge(meter)
    after = get_reviewed_profile(flash, EFFECTIVE_UNTIL).pricing.tariff.charge(meter)
    assert (before, after) == (4_500, 9_000)
    writes = Meter(input_tokens=1000, output_tokens=0, cache_write_tokens=1000)
    change = GEMINI_4_CACHE_WRITES_FROM
    free = get_reviewed_profile(HYDROGEN, change - SECOND).pricing.tariff.charge(writes)
    paid = get_reviewed_profile(HYDROGEN, change).pricing.tariff.charge(writes)
    assert (free, paid) == (1_500, 1_875)


def _task(db: Database, now: datetime) -> UUID:
    task, _ = TaskManager(TaskRepository(db)).submit(
        "owner",
        TaskIntake(instruction="price renewal"),
        IntakeAdmission(deadline=now + timedelta(minutes=15)),
        now,
    )
    return task.id


def _reservation(task: UUID, rate: UUID, at: datetime, *months: str) -> ReservationRequest:
    return ReservationRequest(
        id=uuid4(), task_id=task, profile_id=rate, maximum=1_000, at=at, possible_months=months
    )


def test_ledger_boundaries_old_reservations_and_restart(tmp_path: Path) -> None:
    before, change = EFFECTIVE_UNTIL - SECOND, EFFECTIVE_UNTIL
    old, new = (item.pricing.revision for item in PROFILE_REVISIONS[LUNA])
    path = tmp_path / "ledger.db"
    with Database.open(path, trusted_root=tmp_path) as db:
        ledger, task = Ledger(db), _task(db, before)
        for rate in (old, new, old, new):  # Registering again changes nothing.
            ledger.write(lambda s, rate=rate: s.ensure_rate(rate))
        with pytest.raises(Conflict):
            ledger.write(lambda s: s.ensure_rate(old.model_copy(update={"source": "edited"})))
        early = _reservation(task, new.id, before, "2026-12")
        with pytest.raises(BudgetDenied):
            ledger.write(lambda s: s.reserve(early))
        unknown = _reservation(task, uuid4(), before, "2026-12")
        with pytest.raises(BudgetDenied):
            ledger.write(lambda s: s.reserve(unknown))
        sent, unsent = (_reservation(task, old.id, before, "2026-12", "2027-01") for _ in "ab")
        ledger.write(lambda s: (s.reserve(sent), s.reserve(unsent)))
        ledger.write(
            lambda s: s.record_sending(sent.id, before, possible_months=sent.possible_months)
        )
    with Database.open(path, trusted_root=tmp_path) as db:
        ledger = Ledger(db)
        # An unsent request cannot go out at the old price after the changeover.
        with pytest.raises(BudgetDenied):
            ledger.write(
                lambda s: s.record_sending(unsent.id, change, possible_months=sent.possible_months)
            )
        ledger.write(lambda s: s.reconcile_restart(change))
        assert ledger.read(lambda s: s.reservation(unsent.id)).status == "RELEASED"
        assert ledger.read(lambda s: s.reservation(sent.id)).status == "UNCERTAIN"
        assert ledger.read(lambda s: s.balance("2027-01")).held == 1_000
        ledger.write(
            lambda s: s.settle(
                Usage(
                    reservation_id=sent.id,
                    month="2026-12",
                    input_tokens=10,
                    output_tokens=10,
                    charge=6,
                    provenance_ref="test",
                    settled_at=change,
                )
            )
        )
        assert ledger.read(lambda s: s.reservation(sent.id)).profile_id == old.id
        assert ledger.read(lambda s: s.rate(old.id)) == old
        for at in (change, change + SECOND):
            stale = _reservation(task, old.id, at, "2027-01")
            with pytest.raises(BudgetDenied):
                ledger.write(lambda s, stale=stale: s.reserve(stale))
            fresh = _reservation(task, new.id, at, "2027-01")
            ledger.write(lambda s, fresh=fresh: s.reserve(fresh))
        late = _reservation(task, new.id, RENEWAL_UNTIL, "2027-03")
        with pytest.raises(BudgetDenied):
            ledger.write(lambda s: s.reserve(late))


def _app(tmp_path: Path, db: Database, clock: Clock):
    settings = _live_settings(unified_chat=True).model_copy(
        update={"deepseek_api_key": SecretStr("sk-synthetic-renewal-fixture-0123456789")}
    )

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Nothing may be sent.")

    return create_app(
        settings, db, clock=clock, live_transports={"deepseek": httpx.MockTransport(refuse)}
    )


def _stored_rates(db: Database) -> set[str]:
    return db.read(lambda c: {row[0] for row in c.execute("SELECT id FROM provider_rates")})


def test_studio_stores_future_prices_and_keeps_models_across_changeover(tmp_path: Path) -> None:
    clock = Clock(EFFECTIVE_UNTIL - SECOND)
    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "studio.db"

    def models(client: TestClient, headers: dict[str, str]) -> set[str]:
        status = client.get("/api/v1/system/status", headers=headers).json()
        assert status["price_warnings"] == []
        assert (status["ceiling_micro_usd"], status["safety_reserve_micro_usd"]) == (
            27_000_000,
            3_000_000,
        )
        return {item["profile_key"] for item in status["live_chat_profiles"]}

    with Database.open(path, trusted_root=tmp_path) as db:
        with TestClient(_app(tmp_path, db, clock), base_url=BASE) as client:
            headers = _pair_session(client)
            usable = models(client, headers)
            assert usable == set(QUALIFIED_LIVE_CHAT_KEYS)
            stored = _stored_rates(db)
            assert stored == {
                str(item.pricing.revision.id) for key in usable for item in PROFILE_REVISIONS[key]
            }
            for step in (EFFECTIVE_UNTIL, EFFECTIVE_UNTIL + SECOND):  # No restart.
                clock.now = step
                assert models(client, headers) == usable
    with Database.open(path, trusted_root=tmp_path) as db:  # Restart on the other side.
        with TestClient(_app(tmp_path, db, clock), base_url=BASE) as client:
            assert models(client, _pair_session(client)) == usable
            assert _stored_rates(db) == stored


@pytest.mark.parametrize(
    ("at", "expected"),
    (
        (RENEWAL_UNTIL - timedelta(days=14) - SECOND, None),
        (RENEWAL_UNTIL - timedelta(days=14), False),
        (RENEWAL_UNTIL - SECOND, False),
        (RENEWAL_UNTIL, True),
    ),
)
def test_studio_warns_14_days_before_expiry(tmp_path: Path, at, expected) -> None:
    (tmp_path / "data").mkdir()
    with Database.open(tmp_path / "data" / "warn.db", trusted_root=tmp_path) as db:
        with TestClient(_app(tmp_path, db, Clock(at)), base_url=BASE) as client:
            status = client.get("/api/v1/system/status", headers=_pair_session(client)).json()
    warned = {item["profile_key"]: item["expired"] for item in status["price_warnings"]}
    assert warned == ({} if expected is None else dict.fromkeys(QUALIFIED_LIVE_CHAT_KEYS, expected))
    assert bool(status["live_chat_profiles"]) is (expected is not True)


def test_consent_given_before_the_changeover_is_refused_after_it(tmp_path: Path) -> None:
    clock = Clock(EFFECTIVE_UNTIL - SECOND)
    (tmp_path / "data").mkdir()
    with Database.open(tmp_path / "data" / "consent.db", trusted_root=tmp_path) as db:
        with TestClient(_app(tmp_path, db, clock), base_url=BASE) as client:
            headers = _pair_session(client)
            chat = client.post("/api/v1/conversations", json={}, headers=headers).json()["id"]
            url = f"/api/v1/conversations/{chat}"
            body = {
                "profile_key": DEEPSEEK,
                "text": "hello",
                "expected_revision": 1,
                "include_history": True,
            }
            review = client.post(url + "/consent/review", json=body, headers=headers).json()
            grant = client.post(
                url + "/consent",
                json={**body, "confirmed": True, "review_digest": review["context_digest"]},
                headers=headers,
            ).json()
            clock.now = EFFECTIVE_UNTIL
            sent = client.post(
                url + "/messages",
                json={
                    "text": "hello",
                    "expected_revision": 1,
                    "provider_profile": DEEPSEEK,
                    "consent_id": grant["consent_id"],
                    "consent_digest": grant["context_digest"],
                },
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert (sent.status_code, sent.json()["error"]["code"]) == (409, "CONSENT_MISMATCH")
            count = "SELECT COUNT(*) FROM budget_reservations"
            assert db.read(lambda c: c.execute(count).fetchone()[0]) == 0


def test_unknown_profile_is_refused() -> None:
    for lookup in (get_live_chat_profile, get_reviewed_profile):
        with pytest.raises(GatewayError, match="UNKNOWN_PROFILE"):
            lookup("openai-unknown", EFFECTIVE_UNTIL)


@pytest.mark.parametrize("when", ("before_approval", "after_approval"))
def test_a_coding_run_never_uses_a_price_the_owner_did_not_approve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    approved, renewed = PROFILE_REVISIONS[LUNA]
    calls = {"left": None}

    def lookup(_key: str, _at: datetime):
        if calls["left"] is None:
            return approved
        calls["left"] -= 1
        return approved if calls["left"] >= 0 else renewed

    monkeypatch.setattr(workflow_module, "get_reviewed_profile", lookup)
    with studio(tmp_path, monkeypatch, []) as (client, seen):
        task = propose(client)
        assert task["execution_approval"]["summary"]["rate_id"] == str(approved.pricing.revision.id)
        if when == "before_approval":
            calls["left"] = 0
            refused = approve(client, task)
            assert (refused.status_code, refused.json()["error"]["code"]) == (409, "PRICE_CHANGED")
        else:
            calls["left"] = 1  # The approval check still sees the approved price.
            assert approve(client, task).status_code == 202
            done = finished(client, task)
            assert (done["status"], done["error_code"]) == ("failed", "PRICE_CHANGED")
        assert "policy" not in seen
