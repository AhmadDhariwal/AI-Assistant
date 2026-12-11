"""P1-08 integrated provider fixtures and release-reporting invariants."""

import asyncio
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from test_http_chat import _loop
from test_model_gateway import NOW, gemini_reply, openai_reply, scope

from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.llm.contracts import Destination, GatewayError
from ai_assistant.llm.live_harness import (
    AttemptEvidence,
    CaseEvidence,
    LiveHarness,
    pending_matrix,
    result_matrix,
)
from ai_assistant.storage.database import Database


@pytest.mark.parametrize("provider", ("openai", "gemini"))
@pytest.mark.parametrize("case", ("LIVE-01", "LIVE-02", "LIVE-03"))
def test_p108_provider_harness_uses_active_turn_gate_and_shared_ledger(
    provider,
    case,
    monkeypatch,
):
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-fixture-only")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-fixture-only")
    with Database.open() as db:
        gateway, destination, pricing, permit, _, _ = scope(db, provider)
        chat_id, revision = db.read(
            lambda connection: tuple(
                connection.execute(
                    "SELECT c.id,c.revision FROM conversations c JOIN conversation_turns t "
                    "ON t.conversation_id=c.id WHERE t.id=?",
                    (str(permit.subject),),
                ).fetchone()
            )
        )
        conversations = ConversationManager(db)
        conversations.claim_generation("owner", UUID(chat_id), permit.subject, revision, NOW)
        version = revision + 1
        count = 0
        reply = openai_reply if provider == "openai" else gemini_reply

        def handler(outbound):
            nonlocal count
            count += 1
            assert str(outbound.url).startswith(destination.endpoint)
            assert db.execution_gate is gateway._gate
            assert db.execution_gate.count(permit.subject) == 1
            assert (
                db.read(
                    lambda connection: connection.execute(
                        "SELECT COUNT(*) FROM budget_reservations "
                        "WHERE turn_id=? AND status='SENDING'",
                        (str(permit.subject),),
                    ).fetchone()[0]
                )
                == 1
            )
            if case == "LIVE-01":
                response = reply(tool=("report_plan", {"steps": ["read", "sort"]}))
            elif case == "LIVE-02" and count == 1:
                response = reply(tool=("fixture_lookup", {"key": "sample"}))
            else:
                response = reply()
            header = "x-request-id" if provider == "openai" else "x-goog-request-id"
            response.headers[header] = f"integrated-{provider}-{count}"
            return response

        with asyncio.Runner(loop_factory=_loop) as runner:
            evidence = runner.run(
                LiveHarness(gateway).verify_mock(
                    case,
                    permit,
                    pricing,
                    handler,
                    expected_version=version,
                )
            )
        assert count == (2 if case == "LIVE-02" else 1)
        assert evidence.status == "NOT RUN" and evidence.mocked_workflow_verified
        assert evidence.live_attempts == ()
        assert len(evidence.mocked_attempts) == count
        assert db.execution_gate.count() == 0
        balance = gateway.ledger.read(lambda ledger: ledger.balance("2026-12"))
        assert balance.settled == 48 * count and balance.held == 0
        assert balance.available + balance.settled == 27_000_000
        for recorded in evidence.mocked_attempts:
            reservation = gateway.ledger.read(
                lambda ledger, attempt=recorded.attempt_id: ledger.reservation(attempt)
            )
            assert reservation.turn_id == permit.subject and reservation.run_id == permit.id
            assert reservation.status == "SETTLED" and reservation.profile_id == pricing.revision.id
            assert recorded.usage.total_tokens == 30 and recorded.charge_micro_usd == 48
        # Recording provider usage never independently marks the turn completed.
        assert (
            db.read(
                lambda connection: connection.execute(
                    "SELECT state FROM conversation_turns WHERE id=?",
                    (str(permit.subject),),
                ).fetchone()[0]
            )
            == "GENERATING"
        )
        with pytest.raises(GatewayError, match="HARNESS_LIVE_EVIDENCE_REQUIRED"):
            replace(evidence, status="PASS")
        conversations.finish_generation(
            "owner",
            UUID(chat_id),
            permit.subject,
            version,
            "COMPLETED",
            NOW,
            text="Synthetic acceptance response.",
        )


@pytest.mark.parametrize("provider", ("openai", "gemini"))
def test_p108_stale_turn_version_rejects_before_provider_send(provider, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-fixture-only")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-fixture-only")
    with Database.open() as db, asyncio.Runner(loop_factory=_loop) as runner:
        gateway, _, pricing, permit, _, _ = scope(db, provider)
        with pytest.raises(GatewayError, match="SUBJECT_NOT_ELIGIBLE"):
            runner.run(
                LiveHarness(gateway).verify_mock(
                    "LIVE-03",
                    permit,
                    pricing,
                    lambda _: pytest.fail("Unauthorized transport send."),
                    expected_version=1,
                )
            )
        assert (
            db.read(
                lambda connection: connection.execute(
                    "SELECT COUNT(*) FROM budget_reservations"
                ).fetchone()[0]
            )
            == 0
        )
        assert db.execution_gate.count() == 0


def test_p108_report_requires_six_distinct_provider_test_results():
    pending = pending_matrix()
    assert len(result_matrix(pending)) == 6
    assert all(row.status == "NOT RUN" and row.reason for row in pending)
    for incomplete in (pending[:-1], (*pending[:-1], pending[0]), (*pending, pending[0])):
        with pytest.raises(GatewayError, match="HARNESS_MATRIX_INCOMPLETE"):
            result_matrix(incomplete)


@pytest.mark.parametrize("status", ("FAIL", "NOT RUN", "BLOCKED"))
def test_p108_unexecuted_or_failed_reporting_requires_reason(status):
    with pytest.raises(GatewayError, match="HARNESS_REPORT_REASON_REQUIRED"):
        CaseEvidence("openai", "LIVE-01", status)
    row = CaseEvidence("openai", "LIVE-01", status, "Reviewed prerequisite is unavailable.")
    assert row.reason


def test_p108_report_cannot_claim_unexecuted_live_pass_or_disclose_credentials():
    with pytest.raises(GatewayError, match="HARNESS_LIVE_EVIDENCE_REQUIRED"):
        CaseEvidence("gemini", "LIVE-03", "PASS")
    with pytest.raises(GatewayError, match="HARNESS_REPORT_INVALID"):
        CaseEvidence("openai", "LIVE-01", "BLOCKED", "Authorization: Bearer synthetic-sentinel")


def test_p108_uncertain_evidence_retains_hold_and_cannot_report_pass():
    attempt = AttemptEvidence(
        uuid4(),
        None,
        None,
        0,
        settlement="UNCERTAIN",
        held_micro_usd=8960,
    )
    scope_fields = {
        "destination": Destination(provider="openai", model="fixture-model"),
        "run_id": uuid4(),
        "authorization_ref": uuid4(),
        "live_attempts": (attempt,),
    }
    failed = CaseEvidence("openai", "LIVE-03", "FAIL", "Delivery is uncertain.", **scope_fields)
    assert failed.live_attempts[0].held_micro_usd == 8960
    assert failed.live_attempts[0].usage is None
    with pytest.raises(GatewayError, match="HARNESS_LIVE_EVIDENCE_REQUIRED"):
        replace(failed, status="PASS")
    with pytest.raises(GatewayError, match="HARNESS_EVIDENCE_INVALID"):
        replace(attempt, settlement="SETTLED", held_micro_usd=0)
    with pytest.raises(GatewayError, match="HARNESS_LIVE_SCOPE_REQUIRED"):
        CaseEvidence(
            "openai", "LIVE-03", "FAIL", "Delivery is uncertain.", live_attempts=(attempt,)
        )
