"""Offline tests for P1-08 provider billing reconciliation and provenance archive."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from ai_assistant.llm.reconciliation import (
    ReconciliationArchive,
    ReconciliationError,
    parse_provider_export,
    read_ledger_snapshot,
    reconcile_billing,
)
from ai_assistant.llm.reconciliation import main as reconciliation_main
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    OPERATIONAL_CEILING,
    Ledger,
    ProviderRate,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.records import Conversation, TurnIntake

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _seed_temp_ledger(db_path: Path) -> tuple[Path, list[str], list[str]]:
    oa_rate_id = uuid4()
    gem_rate_id = uuid4()
    oa_req_ids = ["req-oa-001", "req-oa-002"]
    gem_req_ids = ["req-gem-001"]
    with Database.open(db_path, trusted_root=db_path.parent) as db:
        repo = ConversationRepository(db)
        chat = Conversation(
            id=uuid4(), owner_id="owner", title="Billing", created_at=NOW, updated_at=NOW
        )
        repo.create(chat)
        turn = repo.queue_turn(
            TurnIntake(
                conversation_id=chat.id,
                owner_id="owner",
                request_key="billing-seed",
                expected_revision=1,
                content="Synthetic billing fixture",
                received_at=NOW,
            )
        )
        tariff = {
            "base": {"input_rate": 100_000, "output_rate": 500_000, "cached_rate": 10_000},
            "framing_tokens": 256,
            "tokens_per_wire_byte": 1,
            "billing_lag_seconds": 300,
        }

        def setup(store: object) -> None:
            from ai_assistant.storage.ledger import LedgerRecords

            assert isinstance(store, LedgerRecords)
            store.register_rate(
                ProviderRate(
                    id=oa_rate_id,
                    provider="openai",
                    model="gpt-6-luna",
                    endpoint="https://api.openai.com/v1",
                    tariff=tariff,
                    source="synthetic",
                    effective_from=NOW - timedelta(days=5),
                    effective_until=NOW + timedelta(days=15),
                    verified_at=NOW - timedelta(days=4),
                )
            )
            store.register_rate(
                ProviderRate(
                    id=gem_rate_id,
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    endpoint="https://generativelanguage.googleapis.com/v1beta",
                    tariff=tariff,
                    source="synthetic",
                    effective_from=NOW - timedelta(days=5),
                    effective_until=NOW + timedelta(days=15),
                    verified_at=NOW - timedelta(days=4),
                )
            )
            for idx, (rid, pid, in_t, out_t, chg) in enumerate(
                [
                    (oa_req_ids[0], oa_rate_id, 100, 20, 20),
                    (oa_req_ids[1], oa_rate_id, 200, 40, 40),
                    (gem_req_ids[0], gem_rate_id, 150, 30, 120),
                ]
            ):
                res_id = uuid4()
                store.reserve(
                    ReservationRequest(
                        id=res_id,
                        turn_id=turn.id,
                        profile_id=pid,
                        maximum=1500,
                        at=NOW + timedelta(seconds=idx),
                        possible_months=("2026-12",),
                    )
                )
                store.record_sending(
                    res_id, NOW + timedelta(seconds=idx), possible_months=("2026-12",)
                )
                store.settle(
                    Usage(
                        reservation_id=res_id,
                        month="2026-12",
                        input_tokens=in_t,
                        output_tokens=out_t,
                        charge=chg,
                        provenance_ref="live-provider-usage",
                        settled_at=NOW + timedelta(seconds=idx),
                    ),
                    provider_request_id=rid,
                )

        Ledger(db).write(setup)
    return db_path, oa_req_ids, gem_req_ids


def test_reconcile_missing_export_returns_not_verified_and_preserves_ro(tmp_path: Path) -> None:
    db_file = tmp_path / "ledger.db"
    _seed_temp_ledger(db_file)
    snap = read_ledger_snapshot(db_file, provider="openai", billing_period="2026-12")
    assert snap.ceiling_micro_usd == OPERATIONAL_CEILING == 27_000_000
    assert snap.safety_reserve_micro_usd == 3_000_000
    assert snap.total_month_settled_micro_usd == 180
    assert snap.provider_settled_micro_usd == 60
    assert snap.available_micro_usd == 27_000_000 - 180

    report = reconcile_billing(snap, None, now=NOW)
    assert report.status == "NOT_VERIFIED"
    assert report.request_level_confirmed is False
    assert report.provider_billed_micro_usd is None
    assert set(report.unconfirmed_request_ids) == {"req-oa-001", "req-oa-002"}


def test_aggregate_csv_export_never_fabricates_request_confirmation(tmp_path: Path) -> None:
    db_file = tmp_path / "ledger.db"
    _seed_temp_ledger(db_file)
    snap = read_ledger_snapshot(db_file, provider="openai", billing_period="2026-12")

    # Provider CSV supplies aggregate model total ($0.000060 = 60 micro-USD), NO request IDs.
    csv_bytes = (
        b"provider,project_id,model,billing_period,currency,billed_usd,input_tokens,output_tokens,id\n"
        b"openai,proj-owner-1,gpt-6-luna,2026-12,USD,0.000060,300,60,row-oa-agg-1\n"
    )
    archive = ReconciliationArchive(tmp_path / "archive.json")
    batch = parse_provider_export(
        csv_bytes,
        fmt="csv",
        provider="openai",
        billing_period="2026-12",
        expected_account_id="proj-owner-1",
        export_id="oa-dec-agg",
        now=NOW,
    )
    assert batch.granularity == "aggregate"
    report = reconcile_billing(
        snap, batch, expected_account_id="proj-owner-1", archive=archive, now=NOW
    )
    assert report.status == "VERIFIED_AGGREGATE"
    assert report.request_level_confirmed is False
    assert set(report.unconfirmed_request_ids) == {"req-oa-001", "req-oa-002"}
    assert report.delta_micro_usd == 0
    assert any(f.code == "REQUEST_ID_UNCONFIRMED" and f.severity == "info" for f in report.findings)

    # Exact idempotent re-import succeeds with duplicate_import=True.
    replay = reconcile_billing(
        snap, batch, expected_account_id="proj-owner-1", archive=archive, now=NOW
    )
    assert replay.duplicate_import is True
    assert replay.status == "VERIFIED_AGGREGATE"

    # Altered payload reusing same export_id / export_row_id triggers DUPLICATE_CONFLICT.
    altered_csv = (
        b"provider,project_id,model,billing_period,currency,billed_usd,input_tokens,output_tokens,id\n"
        b"openai,proj-owner-1,gpt-6-luna,2026-12,USD,0.000061,300,60,row-oa-agg-1\n"
    )
    altered_batch = parse_provider_export(
        altered_csv,
        fmt="csv",
        provider="openai",
        billing_period="2026-12",
        expected_account_id="proj-owner-1",
        export_id="oa-dec-agg",
        now=NOW,
    )
    conflict = reconcile_billing(
        snap, altered_batch, expected_account_id="proj-owner-1", archive=archive, now=NOW
    )
    assert conflict.status == "DISCREPANCY"
    assert any(f.code == "DUPLICATE_CONFLICT" for f in conflict.findings)


def test_request_level_json_export_confirms_gemini_and_detects_discrepancies(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "ledger.db"
    _seed_temp_ledger(db_file)
    snap = read_ledger_snapshot(db_file, provider="gemini", billing_period="2026-12")
    matching_json = json.dumps(
        {
            "provider": "gemini",
            "account_id": "gcp-billing-1",
            "billing_period": "2026-12",
            "rows": [
                {
                    "export_row_id": "g-1",
                    "model": "gemini-3.5-flash-lite",
                    "currency": "USD",
                    "billed_micro_usd": 120,
                    "input_tokens": 150,
                    "output_tokens": 30,
                    "provider_request_id": "req-gem-001",
                }
            ],
        }
    ).encode("utf-8")
    batch = parse_provider_export(
        matching_json,
        fmt="json",
        provider="gemini",
        billing_period="2026-12",
        expected_account_id="gcp-billing-1",
        now=NOW,
    )
    assert batch.granularity == "request"
    ok = reconcile_billing(snap, batch, expected_account_id="gcp-billing-1", now=NOW)
    assert ok.status == "VERIFIED_REQUEST_LEVEL"
    assert ok.request_level_confirmed is True
    assert ok.matched_request_ids == ("req-gem-001",)
    assert ok.unconfirmed_request_ids == ()
    assert ok.delta_micro_usd == 0

    # Inject duplicate row, currency/period mismatch, unexpected charge, and amount drift.
    bad_json = json.dumps(
        {
            "provider": "openai",
            "account_id": "wrong-acct",
            "billing_period": "2026-11",
            "rows": [
                {
                    "export_row_id": "dup-1",
                    "model": "gemini-3.5-flash-lite",
                    "currency": "EUR",
                    "billed_micro_usd": 125,
                    "input_tokens": 151,
                    "output_tokens": 30,
                    "provider_request_id": "req-gem-001",
                },
                {
                    "export_row_id": "dup-1",
                    "model": "gemini-3.5-flash-lite",
                    "currency": "USD",
                    "billed_micro_usd": 999,
                    "provider_request_id": "req-rogue-999",
                },
            ],
        }
    ).encode("utf-8")
    bad_batch = parse_provider_export(
        bad_json, fmt="json", provider="gemini", billing_period="2026-12", now=NOW
    )
    bad = reconcile_billing(snap, bad_batch, expected_account_id="gcp-billing-1", now=NOW)
    assert bad.status == "DISCREPANCY"
    assert bad.request_level_confirmed is False
    codes = {f.code for f in bad.findings}
    assert {
        "PROVIDER_MISMATCH",
        "ACCOUNT_MISMATCH",
        "PERIOD_MISMATCH",
        "CURRENCY_MISMATCH",
        "DUPLICATE_EXPORT_ROW",
        "AMOUNT_DISCREPANCY",
        "TOKEN_DISCREPANCY",
        "UNEXPECTED_PROVIDER_USAGE",
    } <= codes


def test_missing_ledger_charge_and_unresolved_hold_block_verification(tmp_path: Path) -> None:
    db_file = tmp_path / "ledger.db"
    _seed_temp_ledger(db_file)
    # Add an unresolved UNCERTAIN hold to the OpenAI ledger.
    with Database.open(db_file, trusted_root=db_file.parent) as db:
        rate_id = db.read(
            lambda cx: cx.execute(
                "SELECT id FROM provider_rates WHERE provider='openai'"
            ).fetchone()[0]
        )
        turn_id = db.read(lambda cx: cx.execute("SELECT id FROM conversation_turns").fetchone()[0])

        def add_hold(store: object) -> None:
            from ai_assistant.storage.ledger import LedgerRecords

            assert isinstance(store, LedgerRecords)
            hid = uuid4()
            store.reserve(
                ReservationRequest(
                    id=hid,
                    turn_id=turn_id,
                    profile_id=rate_id,
                    maximum=1408,
                    at=NOW + timedelta(seconds=10),
                    possible_months=("2026-12",),
                )
            )
            store.record_sending(hid, NOW + timedelta(seconds=10), possible_months=("2026-12",))
            store.record_uncertain(hid, NOW + timedelta(seconds=11))

        Ledger(db).write(add_hold)

    snap = read_ledger_snapshot(db_file, provider="openai", billing_period="2026-12")
    assert snap.unresolved_count == 1
    assert snap.provider_held_micro_usd == 1408
    # Export omits req-oa-002 (MISSING_IN_PROVIDER_EXPORT) AND active hold exists.
    partial_json = json.dumps(
        [
            {
                "provider": "openai",
                "account_id": "proj-1",
                "model": "gpt-6-luna",
                "billing_period": "2026-12",
                "currency": "USD",
                "billed_micro_usd": 20,
                "input_tokens": 100,
                "output_tokens": 20,
                "provider_request_id": "req-oa-001",
            }
        ]
    ).encode("utf-8")
    batch = parse_provider_export(
        partial_json, fmt="json", provider="openai", billing_period="2026-12", now=NOW
    )
    report = reconcile_billing(snap, batch, now=NOW)
    assert report.status == "DISCREPANCY"
    assert report.request_level_confirmed is False
    codes = {f.code for f in report.findings}
    assert "MISSING_IN_PROVIDER_EXPORT" in codes
    assert "UNRESOLVED_LEDGER_HOLD" in codes


def test_export_rejects_credentials_and_oversized_inputs(tmp_path: Path) -> None:
    secret = "sk-should-never-appear-in-export-123456"
    with pytest.raises(ReconciliationError, match="CREDENTIAL_IN_EXPORT") as exc_info:
        parse_provider_export(
            f"provider,model,billed_usd\nopenai,gpt-6-luna,0.001 # {secret}\n".encode(),
            fmt="csv",
            provider="openai",
            billing_period="2026-12",
        )
    assert secret not in str(exc_info.value)
    with pytest.raises(ReconciliationError, match="EXPORT_TOO_LARGE"):
        parse_provider_export(
            b"a" * (2 * 1024 * 1024 + 1),
            fmt="json",
            provider="openai",
            billing_period="2026-12",
        )


def test_reconciliation_cli_and_production_ro_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_file = tmp_path / "cli-ledger.db"
    _seed_temp_ledger(db_file)
    exit_code = reconciliation_main(
        ["--database", str(db_file), "--provider", "openai", "--month", "2026-12"]
    )
    assert exit_code == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["status"] == "NOT_VERIFIED"
    assert cli_out["ceiling_micro_usd"] == 27_000_000
    assert cli_out["safety_reserve_micro_usd"] == 3_000_000

    prod_db = Path(r"D:\AI-Assistant\data\assistant.db")
    if prod_db.is_file():
        snap = read_ledger_snapshot(prod_db, provider="openai", billing_period="2026-12")
        assert snap.ceiling_micro_usd == 27_000_000
        assert snap.safety_reserve_micro_usd == 3_000_000
        assert snap.total_month_settled_micro_usd + snap.total_month_held_micro_usd <= 27_000_000

    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "ai_assistant.llm.reconciliation",
            "--database",
            str(prod_db if prod_db.is_file() else db_file),
            "--provider",
            "openai",
            "--month",
            "2026-12",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout)
    assert parsed["status"] == "NOT_VERIFIED"
    assert parsed["ceiling_micro_usd"] == 27_000_000
    assert parsed["safety_reserve_micro_usd"] == 3_000_000
