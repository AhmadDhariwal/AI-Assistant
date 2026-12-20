"""Read-only billing reconciliation against authoritative provider CSV/JSON exports."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from re import fullmatch
from typing import Any, Literal, cast

from pydantic import Field

from ai_assistant.llm.contracts import Contract
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import OPERATIONAL_CEILING

_MAX_EXPORT_BYTES = 2 * 1024 * 1024
_MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
_SHA256_PATTERN = r"^[a-f0-9]{64}$"

ProviderName = Literal["openai", "gemini", "deepseek"]
ExportGranularity = Literal["aggregate", "request"]
ReconciliationStatus = Literal[
    "NOT_VERIFIED",
    "VERIFIED_AGGREGATE",
    "VERIFIED_REQUEST_LEVEL",
    "DISCREPANCY",
]
FindingCode = Literal[
    "CURRENCY_MISMATCH",
    "PERIOD_MISMATCH",
    "ACCOUNT_MISMATCH",
    "PROVIDER_MISMATCH",
    "DUPLICATE_EXPORT_ROW",
    "DUPLICATE_CONFLICT",
    "MISSING_IN_PROVIDER_EXPORT",
    "UNEXPECTED_PROVIDER_USAGE",
    "AMOUNT_DISCREPANCY",
    "TOKEN_DISCREPANCY",
    "UNRESOLVED_LEDGER_HOLD",
    "BILLING_REVIEW_PENDING",
    "REQUEST_ID_UNCONFIRMED",
]


class ReconciliationError(Exception):
    """Fixed safe error code carrying no credentials or raw export payloads."""


class LedgerSettlementRow(Contract):
    reservation_id: str
    provider: ProviderName
    model: str
    primary_month: str
    usage_month: str
    status: str
    provider_request_id: str | None
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    reasoning_output_tokens: int = Field(ge=0)
    charge_micro_usd: int = Field(ge=0)
    provenance_ref: str


class LedgerHoldSummary(Contract):
    reservation_id: str
    provider: ProviderName
    model: str
    status: str
    primary_month: str
    held_micro_usd: int = Field(ge=0)
    provider_request_id: str | None = None


class LedgerPeriodSnapshot(Contract):
    provider: ProviderName
    billing_period: str = Field(pattern=_MONTH_PATTERN)
    ceiling_micro_usd: int = OPERATIONAL_CEILING
    monthly_budget_micro_usd: int = 30_000_000
    safety_reserve_micro_usd: int = 3_000_000
    total_month_settled_micro_usd: int = Field(ge=0)
    total_month_held_micro_usd: int = Field(ge=0)
    available_micro_usd: int = Field(ge=0)
    provider_settled_micro_usd: int = Field(ge=0)
    provider_held_micro_usd: int = Field(ge=0)
    settlements: tuple[LedgerSettlementRow, ...]
    holds: tuple[LedgerHoldSummary, ...]
    unresolved_count: int = Field(ge=0)
    billing_review_pending: bool
    restore_pending: bool


class ProviderExportRow(Contract):
    export_row_id: str | None = None
    provider: str
    account_id: str
    model: str
    billing_period: str
    currency: str
    billed_micro_usd: int = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cached_input_tokens: int | None = Field(default=None, ge=0)
    reasoning_output_tokens: int | None = Field(default=None, ge=0)
    provider_request_id: str | None = None
    source_ref: str


class ProviderExportBatch(Contract):
    export_id: str
    source_format: Literal["csv", "json"]
    source_sha256: str = Field(pattern=_SHA256_PATTERN)
    granularity: ExportGranularity
    provider: ProviderName
    account_id: str
    billing_period: str = Field(pattern=_MONTH_PATTERN)
    rows: tuple[ProviderExportRow, ...]
    imported_at: datetime


class ReconciliationFinding(Contract):
    code: FindingCode
    severity: Literal["info", "warning", "error"]
    model: str | None = None
    provider_request_id: str | None = None
    ledger_micro_usd: int | None = None
    provider_micro_usd: int | None = None
    delta_micro_usd: int | None = None
    summary: str


class ReconciliationReport(Contract):
    provider: ProviderName
    billing_period: str = Field(pattern=_MONTH_PATTERN)
    account_id: str | None = None
    status: ReconciliationStatus
    request_level_confirmed: bool
    duplicate_import: bool = False
    export_sha256: str | None = Field(default=None, pattern=_SHA256_PATTERN)
    export_id: str | None = None
    ledger_settled_micro_usd: int = Field(ge=0)
    ledger_held_micro_usd: int = Field(ge=0)
    ledger_available_micro_usd: int = Field(ge=0)
    ceiling_micro_usd: int = OPERATIONAL_CEILING
    safety_reserve_micro_usd: int = 3_000_000
    provider_billed_micro_usd: int | None = None
    delta_micro_usd: int | None = None
    matched_request_ids: tuple[str, ...] = ()
    unconfirmed_request_ids: tuple[str, ...] = ()
    findings: tuple[ReconciliationFinding, ...] = ()
    reconciled_at: datetime


class _ArchivedBatch(Contract):
    export_id: str
    provider: ProviderName
    billing_period: str
    source_sha256: str
    export_row_ids: tuple[str, ...] = ()
    imported_at: datetime


def _ensure_safe_text(value: str, *, code: str = "EXPORT_INVALID") -> str:
    if "\x00" in value or contains_credential(value):
        raise ReconciliationError("CREDENTIAL_IN_EXPORT" if contains_credential(value) else code)
    return value


def _check_month(period: str) -> str:
    if not fullmatch(_MONTH_PATTERN, period):
        raise ReconciliationError("EXPORT_INVALID")
    return period


def _snapshot_in(
    connection: sqlite3.Connection,
    *,
    provider: ProviderName,
    billing_period: str,
) -> LedgerPeriodSnapshot:
    _check_month(billing_period)
    total_settled = int(
        connection.execute(
            "SELECT COALESCE(SUM(charge), 0) FROM model_usage WHERE month = ?",
            (billing_period,),
        ).fetchone()[0]
    )
    total_held = int(
        connection.execute(
            "SELECT COALESCE(SUM(bound), 0) FROM budget_month_holds WHERE month = ?",
            (billing_period,),
        ).fetchone()[0]
    )
    controls = connection.execute(
        "SELECT restore_pending, billing_review_pending FROM system_control WHERE singleton = 1"
    ).fetchone()
    restore_pending = bool(controls[0]) if controls is not None else False
    billing_review_pending = bool(controls[1]) if controls is not None else False

    settlement_rows = list(
        connection.execute(
            "SELECT r.id AS reservation_id, p.provider AS provider, p.model AS model, "
            "r.primary_month AS primary_month, u.month AS usage_month, r.status AS status, "
            "r.provider_request_id AS provider_request_id, u.input_tokens AS input_tokens, "
            "u.output_tokens AS output_tokens, u.cached_input_tokens AS cached_input_tokens, "
            "u.reasoning_output_tokens AS reasoning_output_tokens, u.charge AS charge, "
            "u.provenance_ref AS provenance_ref "
            "FROM model_usage u "
            "JOIN budget_reservations r ON r.id = u.reservation_id "
            "JOIN provider_rates p ON p.id = r.profile_id "
            "WHERE u.month = ? AND p.provider = ? "
            "ORDER BY u.settled_at, r.id",
            (billing_period, provider),
        )
    )
    settlements: list[LedgerSettlementRow] = []
    for row in settlement_rows:
        req_id = row["provider_request_id"]
        if req_id is not None:
            _ensure_safe_text(str(req_id), code="EXPORT_INVALID")
        prov_ref = _ensure_safe_text(str(row["provenance_ref"]), code="EXPORT_INVALID")
        settlements.append(
            LedgerSettlementRow(
                reservation_id=str(row["reservation_id"]),
                provider=cast(ProviderName, str(row["provider"])),
                model=str(row["model"]),
                primary_month=str(row["primary_month"]),
                usage_month=str(row["usage_month"]),
                status=str(row["status"]),
                provider_request_id=None if req_id is None else str(req_id),
                input_tokens=int(row["input_tokens"]),
                output_tokens=int(row["output_tokens"]),
                cached_input_tokens=int(row["cached_input_tokens"]),
                reasoning_output_tokens=int(row["reasoning_output_tokens"]),
                charge_micro_usd=int(row["charge"]),
                provenance_ref=prov_ref,
            )
        )

    hold_rows = list(
        connection.execute(
            "SELECT r.id AS reservation_id, p.provider AS provider, p.model AS model, "
            "r.status AS status, r.primary_month AS primary_month, h.bound AS bound, "
            "r.provider_request_id AS provider_request_id "
            "FROM budget_month_holds h "
            "JOIN budget_reservations r ON r.id = h.reservation_id "
            "JOIN provider_rates p ON p.id = r.profile_id "
            "WHERE h.month = ? AND p.provider = ? "
            "ORDER BY r.created_at, r.id",
            (billing_period, provider),
        )
    )
    holds: list[LedgerHoldSummary] = []
    for row in hold_rows:
        req_id = row["provider_request_id"]
        if req_id is not None:
            _ensure_safe_text(str(req_id), code="EXPORT_INVALID")
        holds.append(
            LedgerHoldSummary(
                reservation_id=str(row["reservation_id"]),
                provider=cast(ProviderName, str(row["provider"])),
                model=str(row["model"]),
                status=str(row["status"]),
                primary_month=str(row["primary_month"]),
                held_micro_usd=int(row["bound"]),
                provider_request_id=None if req_id is None else str(req_id),
            )
        )

    provider_settled = sum(item.charge_micro_usd for item in settlements)
    provider_held = sum(item.held_micro_usd for item in holds)
    available = max(0, OPERATIONAL_CEILING - total_settled - total_held)
    return LedgerPeriodSnapshot(
        provider=provider,
        billing_period=billing_period,
        total_month_settled_micro_usd=total_settled,
        total_month_held_micro_usd=total_held,
        available_micro_usd=available,
        provider_settled_micro_usd=provider_settled,
        provider_held_micro_usd=provider_held,
        settlements=tuple(settlements),
        holds=tuple(holds),
        unresolved_count=len(holds),
        billing_review_pending=billing_review_pending,
        restore_pending=restore_pending,
    )


def read_ledger_snapshot(
    source: Database | Path,
    *,
    provider: ProviderName,
    billing_period: str,
) -> LedgerPeriodSnapshot:
    """Read a strictly read-only billing snapshot from a Database or SQLite file path."""
    _check_month(billing_period)
    if isinstance(source, Database):
        return source.read(
            lambda cx: _snapshot_in(cx, provider=provider, billing_period=billing_period)
        )
    if not isinstance(source, Path) or not source.is_absolute():
        raise ReconciliationError("INVALID_LEDGER_PATH")
    resolved = source.resolve()
    if not resolved.is_file():
        raise ReconciliationError("INVALID_LEDGER_PATH")
    uri = resolved.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, autocommit=True)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        return _snapshot_in(connection, provider=provider, billing_period=billing_period)
    except sqlite3.Error:
        raise ReconciliationError("INVALID_LEDGER_PATH") from None
    finally:
        connection.close()


def _strict_json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field.")
        result[key] = value
    return result


def _no_nonfinite(constant: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {constant}")


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _parse_int_opt(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ReconciliationError("EXPORT_INVALID")
    if isinstance(value, int):
        if value < 0:
            raise ReconciliationError("EXPORT_INVALID")
        return value
    if isinstance(value, str) and fullmatch(r"[0-9]{1,12}", value.strip()):
        return int(value.strip())
    raise ReconciliationError("EXPORT_INVALID")


def _parse_micro_usd(row: dict[str, Any]) -> int:
    raw_micro = _first_present(row, "billed_micro_usd", "cost_micro_usd", "micro_usd")
    if raw_micro is not None:
        parsed = _parse_int_opt(raw_micro)
        if parsed is None:
            raise ReconciliationError("EXPORT_INVALID")
        return parsed
    raw_usd = _first_present(row, "billed_usd", "cost_usd", "amount_usd", "cost", "amount")
    if raw_usd is None:
        raise ReconciliationError("EXPORT_INVALID")
    if isinstance(raw_usd, bool):
        raise ReconciliationError("EXPORT_INVALID")
    try:
        dec = Decimal(str(raw_usd).strip())
    except InvalidOperation:
        raise ReconciliationError("EXPORT_INVALID") from None
    if not dec.is_finite() or dec < 0:
        raise ReconciliationError("EXPORT_INVALID")
    scaled = (dec * Decimal(1_000_000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(scaled)


def _normalize_export_row(
    raw: dict[str, Any],
    *,
    default_provider: str,
    default_account_id: str,
    default_period: str,
    source_ref: str,
) -> ProviderExportRow:
    lowered = {str(k).strip().lower(): v for k, v in raw.items()}
    row_provider = (
        str(_first_present(lowered, "provider", "vendor") or default_provider).strip().lower()
    )
    account_id = str(
        _first_present(
            lowered,
            "account_id",
            "project_id",
            "billing_account_id",
            "organization_id",
            "org_id",
        )
        or default_account_id
    ).strip()
    model = str(_first_present(lowered, "model", "sku_model", "model_id") or "").strip()
    period = str(
        _first_present(lowered, "billing_period", "month", "usage_month", "period")
        or default_period
    ).strip()
    currency = str(_first_present(lowered, "currency", "currency_code") or "USD").strip().upper()
    export_row_id_raw = _first_present(lowered, "export_row_id", "line_id", "row_id", "id")
    export_row_id = None if export_row_id_raw is None else str(export_row_id_raw).strip()
    req_id_raw = _first_present(
        lowered,
        "provider_request_id",
        "request_id",
        "openai_request_id",
        "gemini_request_id",
        "deepseek_request_id",
    )
    req_id = None if req_id_raw is None else str(req_id_raw).strip()
    if not model or not account_id or not period or not currency:
        raise ReconciliationError("EXPORT_INVALID")
    for text_val in (
        row_provider,
        account_id,
        model,
        period,
        currency,
        export_row_id or "",
        req_id or "",
    ):
        _ensure_safe_text(text_val)
    return ProviderExportRow(
        export_row_id=export_row_id,
        provider=row_provider,
        account_id=account_id,
        model=model,
        billing_period=period,
        currency=currency,
        billed_micro_usd=_parse_micro_usd(lowered),
        input_tokens=_parse_int_opt(_first_present(lowered, "input_tokens", "prompt_tokens")),
        output_tokens=_parse_int_opt(
            _first_present(lowered, "output_tokens", "completion_tokens", "candidates_tokens")
        ),
        cached_input_tokens=_parse_int_opt(
            _first_present(lowered, "cached_input_tokens", "cached_tokens")
        ),
        reasoning_output_tokens=_parse_int_opt(
            _first_present(
                lowered, "reasoning_output_tokens", "reasoning_tokens", "thoughts_tokens"
            )
        ),
        provider_request_id=req_id,
        source_ref=source_ref,
    )


def parse_provider_export(
    raw_bytes: bytes,
    *,
    fmt: Literal["csv", "json"],
    provider: ProviderName,
    billing_period: str,
    expected_account_id: str | None = None,
    export_id: str | None = None,
    now: datetime | None = None,
) -> ProviderExportBatch:
    """Parse and validate a sanitized CSV or JSON billing export without trusting inputs."""
    _check_month(billing_period)
    if fmt not in {"csv", "json"}:
        raise ReconciliationError("UNSUPPORTED_FORMAT")
    if len(raw_bytes) > _MAX_EXPORT_BYTES:
        raise ReconciliationError("EXPORT_TOO_LARGE")
    if not raw_bytes or b"\x00" in raw_bytes:
        raise ReconciliationError("EXPORT_INVALID")
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise ReconciliationError("EXPORT_INVALID") from None
    _ensure_safe_text(text)

    source_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    batch_id = export_id.strip() if export_id else f"export-{source_sha256[:16]}"
    _ensure_safe_text(batch_id)
    account_fallback = expected_account_id or "unspecified-account"
    rows: list[ProviderExportRow] = []

    if fmt == "json":
        try:
            parsed = json.loads(
                text, object_pairs_hook=_strict_json_pairs, parse_constant=_no_nonfinite
            )
        except (ValueError, RecursionError):
            raise ReconciliationError("EXPORT_INVALID") from None
        if isinstance(parsed, dict):
            top_provider = str(parsed.get("provider", provider)).strip().lower()
            top_account = str(
                _first_present(parsed, "account_id", "project_id", "billing_account_id")
                or account_fallback
            ).strip()
            top_period = str(
                _first_present(parsed, "billing_period", "month", "usage_month") or billing_period
            ).strip()
            raw_items = _first_present(parsed, "rows", "items", "line_items", "records")
            if raw_items is None:
                raw_items = [parsed]
            if not isinstance(raw_items, list):
                raise ReconciliationError("EXPORT_INVALID")
        elif isinstance(parsed, list):
            top_provider = provider
            top_account = account_fallback
            top_period = billing_period
            raw_items = parsed
        else:
            raise ReconciliationError("EXPORT_INVALID")
        if len(raw_items) > 10_000:
            raise ReconciliationError("EXPORT_TOO_LARGE")
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                raise ReconciliationError("EXPORT_INVALID")
            rows.append(
                _normalize_export_row(
                    item,
                    default_provider=top_provider,
                    default_account_id=top_account,
                    default_period=top_period,
                    source_ref=f"{batch_id}#json:{idx}",
                )
            )
    else:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames or any(
            name is None or not name.strip() for name in reader.fieldnames
        ):
            raise ReconciliationError("EXPORT_INVALID")
        if len(reader.fieldnames) != len({name.strip().lower() for name in reader.fieldnames}):
            raise ReconciliationError("EXPORT_INVALID")
        for idx, csv_row in enumerate(reader, start=1):
            if idx > 10_000 or None in csv_row:
                raise ReconciliationError("EXPORT_INVALID")
            rows.append(
                _normalize_export_row(
                    dict(csv_row),
                    default_provider=provider,
                    default_account_id=account_fallback,
                    default_period=billing_period,
                    source_ref=f"{batch_id}#csv:{idx}",
                )
            )

    if not rows:
        raise ReconciliationError("EXPORT_INVALID")
    batch_account = rows[0].account_id
    if expected_account_id is not None and any(r.account_id == expected_account_id for r in rows):
        batch_account = expected_account_id
    non_zero_rows = [r for r in rows if r.billed_micro_usd > 0]
    granularity: ExportGranularity = (
        "request"
        if non_zero_rows and all(r.provider_request_id is not None for r in non_zero_rows)
        else "aggregate"
    )
    stamp = now or datetime.now(UTC)
    if stamp.utcoffset() is None:
        raise ReconciliationError("EXPORT_INVALID")
    return ProviderExportBatch(
        export_id=batch_id,
        source_format=fmt,
        source_sha256=source_sha256,
        granularity=granularity,
        provider=provider,
        account_id=batch_account,
        billing_period=billing_period,
        rows=tuple(rows),
        imported_at=stamp.astimezone(UTC),
    )


class ReconciliationArchive:
    """Idempotent provenance registry for imported billing export digests."""

    def __init__(self, archive_path: Path | None = None) -> None:
        if archive_path is not None and not archive_path.is_absolute():
            raise ReconciliationError("INVALID_LEDGER_PATH")
        self._path = archive_path
        self._records: dict[str, _ArchivedBatch] = {}
        if archive_path is not None and archive_path.exists():
            raw = archive_path.read_text(encoding="utf-8")
            _ensure_safe_text(raw)
            loaded = json.loads(raw)
            if not isinstance(loaded, list):
                raise ReconciliationError("EXPORT_INVALID")
            for item in loaded:
                rec = _ArchivedBatch.model_validate(item)
                self._records[rec.export_id] = rec

    def register(self, batch: ProviderExportBatch) -> tuple[bool, bool]:
        """Return (duplicate_import, conflict) without mutating existing batches on conflict."""
        row_ids = tuple(
            sorted({r.export_row_id for r in batch.rows if r.export_row_id is not None})
        )
        for existing in self._records.values():
            if (
                existing.provider == batch.provider
                and existing.billing_period == batch.billing_period
                and existing.source_sha256 == batch.source_sha256
            ):
                return True, False
            if existing.export_id == batch.export_id:
                return False, True
            if (
                existing.provider == batch.provider
                and existing.billing_period == batch.billing_period
                and set(existing.export_row_ids).intersection(row_ids)
            ):
                return False, True
        entry = _ArchivedBatch(
            export_id=batch.export_id,
            provider=batch.provider,
            billing_period=batch.billing_period,
            source_sha256=batch.source_sha256,
            export_row_ids=row_ids,
            imported_at=batch.imported_at,
        )
        self._records[entry.export_id] = entry
        if self._path is not None:
            payload = [rec.model_dump(mode="json") for rec in self._records.values()]
            self._path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return False, False


def _compare_tokens(
    *,
    model: str,
    provider_request_id: str | None,
    ledger_in: int,
    ledger_out: int,
    export_in: int | None,
    export_out: int | None,
) -> list[ReconciliationFinding]:
    findings: list[ReconciliationFinding] = []
    if export_in is not None and export_in != ledger_in:
        findings.append(
            ReconciliationFinding(
                code="TOKEN_DISCREPANCY",
                severity="error",
                model=model,
                provider_request_id=provider_request_id,
                summary=f"Input token count differs: ledger={ledger_in}, export={export_in}.",
            )
        )
    if export_out is not None and export_out != ledger_out:
        findings.append(
            ReconciliationFinding(
                code="TOKEN_DISCREPANCY",
                severity="error",
                model=model,
                provider_request_id=provider_request_id,
                summary=f"Output token count differs: ledger={ledger_out}, export={export_out}.",
            )
        )
    return findings


def reconcile_billing(
    snapshot: LedgerPeriodSnapshot,
    batch: ProviderExportBatch | None = None,
    *,
    expected_account_id: str | None = None,
    archive: ReconciliationArchive | None = None,
    now: datetime | None = None,
) -> ReconciliationReport:
    """Reconcile a read-only ledger snapshot against an optional provider export batch."""
    reconciled_at = (now or datetime.now(UTC)).astimezone(UTC)
    findings: list[ReconciliationFinding] = []
    unconfirmed_ids = tuple(
        row.provider_request_id for row in snapshot.settlements if row.provider_request_id
    )

    for hold in snapshot.holds:
        findings.append(
            ReconciliationFinding(
                code="UNRESOLVED_LEDGER_HOLD",
                severity="error",
                model=hold.model,
                provider_request_id=hold.provider_request_id,
                ledger_micro_usd=hold.held_micro_usd,
                summary=(
                    f"Active ledger hold {hold.reservation_id} in state {hold.status} "
                    "blocks verified reconciliation."
                ),
            )
        )
    if snapshot.billing_review_pending:
        findings.append(
            ReconciliationFinding(
                code="BILLING_REVIEW_PENDING",
                severity="error",
                summary="Ledger flag billing_review_pending is set and requires owner review.",
            )
        )

    if batch is None:
        report = ReconciliationReport(
            provider=snapshot.provider,
            billing_period=snapshot.billing_period,
            account_id=expected_account_id,
            status="NOT_VERIFIED",
            request_level_confirmed=False,
            ledger_settled_micro_usd=snapshot.provider_settled_micro_usd,
            ledger_held_micro_usd=snapshot.provider_held_micro_usd,
            ledger_available_micro_usd=snapshot.available_micro_usd,
            unconfirmed_request_ids=unconfirmed_ids,
            findings=tuple(findings),
            reconciled_at=reconciled_at,
        )
        _ensure_safe_text(report.model_dump_json(), code="CREDENTIAL_IN_EXPORT")
        return report

    duplicate_import = False
    if archive is not None:
        duplicate_import, conflict = archive.register(batch)
        if conflict:
            findings.append(
                ReconciliationFinding(
                    code="DUPLICATE_CONFLICT",
                    severity="error",
                    summary="Export conflicts with an already archived import identifier or row.",
                )
            )

    seen_row_ids: set[str] = set()
    seen_req_ids: set[str] = set()
    for row in batch.rows:
        if row.provider != snapshot.provider:
            findings.append(
                ReconciliationFinding(
                    code="PROVIDER_MISMATCH",
                    severity="error",
                    model=row.model,
                    provider_request_id=row.provider_request_id,
                    provider_micro_usd=row.billed_micro_usd,
                    summary=(
                        f"Export row provider {row.provider!r} does not match "
                        f"{snapshot.provider!r}."
                    ),
                )
            )
        if row.billing_period != snapshot.billing_period:
            findings.append(
                ReconciliationFinding(
                    code="PERIOD_MISMATCH",
                    severity="error",
                    model=row.model,
                    provider_request_id=row.provider_request_id,
                    provider_micro_usd=row.billed_micro_usd,
                    summary=(
                        f"Export row period {row.billing_period!r} does not match "
                        f"{snapshot.billing_period!r}."
                    ),
                )
            )
        if expected_account_id is not None and row.account_id != expected_account_id:
            findings.append(
                ReconciliationFinding(
                    code="ACCOUNT_MISMATCH",
                    severity="error",
                    model=row.model,
                    provider_request_id=row.provider_request_id,
                    provider_micro_usd=row.billed_micro_usd,
                    summary=(
                        f"Export row account {row.account_id!r} does not match expected "
                        f"{expected_account_id!r}."
                    ),
                )
            )
        if row.currency != "USD":
            findings.append(
                ReconciliationFinding(
                    code="CURRENCY_MISMATCH",
                    severity="error",
                    model=row.model,
                    provider_request_id=row.provider_request_id,
                    provider_micro_usd=row.billed_micro_usd,
                    summary=f"Unsupported export currency {row.currency!r}; USD is required.",
                )
            )
        if row.export_row_id is not None:
            if row.export_row_id in seen_row_ids:
                findings.append(
                    ReconciliationFinding(
                        code="DUPLICATE_EXPORT_ROW",
                        severity="error",
                        model=row.model,
                        provider_request_id=row.provider_request_id,
                        provider_micro_usd=row.billed_micro_usd,
                        summary=f"Duplicate export row identifier {row.export_row_id!r}.",
                    )
                )
            seen_row_ids.add(row.export_row_id)
        if row.provider_request_id is not None:
            if row.provider_request_id in seen_req_ids:
                findings.append(
                    ReconciliationFinding(
                        code="DUPLICATE_EXPORT_ROW",
                        severity="error",
                        model=row.model,
                        provider_request_id=row.provider_request_id,
                        provider_micro_usd=row.billed_micro_usd,
                        summary=(
                            f"Duplicate provider_request_id {row.provider_request_id!r} in export."
                        ),
                    )
                )
            seen_req_ids.add(row.provider_request_id)

    matched_ids: list[str] = []
    still_unconfirmed: list[str] = []
    request_level_confirmed = False

    if batch.granularity == "request":
        export_by_req: dict[str, list[ProviderExportRow]] = defaultdict(list)
        for row in batch.rows:
            if row.provider_request_id is not None:
                export_by_req[row.provider_request_id].append(row)
        ledger_by_req: dict[str, LedgerSettlementRow] = {}
        for item in snapshot.settlements:
            if item.provider_request_id is None:
                findings.append(
                    ReconciliationFinding(
                        code="REQUEST_ID_UNCONFIRMED",
                        severity="error",
                        model=item.model,
                        ledger_micro_usd=item.charge_micro_usd,
                        summary=(
                            f"Ledger settlement {item.reservation_id} lacks provider_request_id."
                        ),
                    )
                )
                continue
            ledger_by_req[item.provider_request_id] = item

        for req_id, ledger_row in ledger_by_req.items():
            matched_rows = export_by_req.get(req_id, [])
            if not matched_rows:
                still_unconfirmed.append(req_id)
                findings.append(
                    ReconciliationFinding(
                        code="MISSING_IN_PROVIDER_EXPORT",
                        severity="error",
                        model=ledger_row.model,
                        provider_request_id=req_id,
                        ledger_micro_usd=ledger_row.charge_micro_usd,
                        provider_micro_usd=0,
                        delta_micro_usd=-ledger_row.charge_micro_usd,
                        summary=f"Ledger request {req_id} is missing from provider export.",
                    )
                )
                continue
            matched_ids.append(req_id)
            prov_micro = sum(item.billed_micro_usd for item in matched_rows)
            delta = prov_micro - ledger_row.charge_micro_usd
            if delta != 0:
                findings.append(
                    ReconciliationFinding(
                        code="AMOUNT_DISCREPANCY",
                        severity="error",
                        model=ledger_row.model,
                        provider_request_id=req_id,
                        ledger_micro_usd=ledger_row.charge_micro_usd,
                        provider_micro_usd=prov_micro,
                        delta_micro_usd=delta,
                        summary=(
                            f"Request {req_id} charge discrepancy: ledger="
                            f"{ledger_row.charge_micro_usd}, provider={prov_micro} micro-USD."
                        ),
                    )
                )
            exp_in = (
                sum(item.input_tokens or 0 for item in matched_rows)
                if all(item.input_tokens is not None for item in matched_rows)
                else None
            )
            exp_out = (
                sum(item.output_tokens or 0 for item in matched_rows)
                if all(item.output_tokens is not None for item in matched_rows)
                else None
            )
            findings.extend(
                _compare_tokens(
                    model=ledger_row.model,
                    provider_request_id=req_id,
                    ledger_in=ledger_row.input_tokens,
                    ledger_out=ledger_row.output_tokens,
                    export_in=exp_in,
                    export_out=exp_out,
                )
            )

        for req_id, extra_rows in export_by_req.items():
            if req_id not in ledger_by_req:
                extra_micro = sum(item.billed_micro_usd for item in extra_rows)
                findings.append(
                    ReconciliationFinding(
                        code="UNEXPECTED_PROVIDER_USAGE",
                        severity="error",
                        model=extra_rows[0].model,
                        provider_request_id=req_id,
                        ledger_micro_usd=0,
                        provider_micro_usd=extra_micro,
                        delta_micro_usd=extra_micro,
                        summary=(
                            f"Provider export reports unknown request {req_id} "
                            f"({extra_micro} micro-USD)."
                        ),
                    )
                )
        request_level_confirmed = not any(f.severity == "error" for f in findings)
    else:
        # Aggregate invoice/export: NEVER fabricate request-level confirmation!
        still_unconfirmed = list(unconfirmed_ids)
        findings.append(
            ReconciliationFinding(
                code="REQUEST_ID_UNCONFIRMED",
                severity="info",
                summary=(
                    "Aggregate export reconciled by model/period totals only; individual "
                    "provider request IDs remain unconfirmed by provider invoice."
                ),
            )
        )
        ledger_by_model: dict[str, list[LedgerSettlementRow]] = defaultdict(list)
        for item in snapshot.settlements:
            ledger_by_model[item.model].append(item)
        export_by_model: dict[str, list[ProviderExportRow]] = defaultdict(list)
        for exp_row in batch.rows:
            export_by_model[exp_row.model].append(exp_row)

        for model_name in sorted(set(ledger_by_model) | set(export_by_model)):
            led_rows = ledger_by_model.get(model_name, [])
            exp_rows = export_by_model.get(model_name, [])
            led_sum = sum(r.charge_micro_usd for r in led_rows)
            exp_sum = sum(r.billed_micro_usd for r in exp_rows)
            if led_rows and not exp_rows and led_sum > 0:
                findings.append(
                    ReconciliationFinding(
                        code="MISSING_IN_PROVIDER_EXPORT",
                        severity="error",
                        model=model_name,
                        ledger_micro_usd=led_sum,
                        provider_micro_usd=0,
                        delta_micro_usd=-led_sum,
                        summary=f"Settled charges for model {model_name!r} missing from export.",
                    )
                )
            elif exp_rows and not led_rows and exp_sum > 0:
                findings.append(
                    ReconciliationFinding(
                        code="UNEXPECTED_PROVIDER_USAGE",
                        severity="error",
                        model=model_name,
                        ledger_micro_usd=0,
                        provider_micro_usd=exp_sum,
                        delta_micro_usd=exp_sum,
                        summary=(
                            f"Unexpected provider charges for model {model_name!r} "
                            f"({exp_sum} micro-USD)."
                        ),
                    )
                )
            elif led_sum != exp_sum:
                findings.append(
                    ReconciliationFinding(
                        code="AMOUNT_DISCREPANCY",
                        severity="error",
                        model=model_name,
                        ledger_micro_usd=led_sum,
                        provider_micro_usd=exp_sum,
                        delta_micro_usd=exp_sum - led_sum,
                        summary=(
                            f"Aggregate charge discrepancy for {model_name!r}: "
                            f"ledger={led_sum}, provider={exp_sum} micro-USD."
                        ),
                    )
                )
            if led_rows and exp_rows:
                exp_in = (
                    sum(r.input_tokens or 0 for r in exp_rows)
                    if all(r.input_tokens is not None for r in exp_rows)
                    else None
                )
                exp_out = (
                    sum(r.output_tokens or 0 for r in exp_rows)
                    if all(r.output_tokens is not None for r in exp_rows)
                    else None
                )
                findings.extend(
                    _compare_tokens(
                        model=model_name,
                        provider_request_id=None,
                        ledger_in=sum(r.input_tokens for r in led_rows),
                        ledger_out=sum(r.output_tokens for r in led_rows),
                        export_in=exp_in,
                        export_out=exp_out,
                    )
                )

    provider_total = sum(row.billed_micro_usd for row in batch.rows)
    total_delta = provider_total - snapshot.provider_settled_micro_usd
    has_errors = any(f.severity == "error" for f in findings)
    status: ReconciliationStatus
    if has_errors:
        status = "DISCREPANCY"
    elif request_level_confirmed:
        status = "VERIFIED_REQUEST_LEVEL"
    else:
        status = "VERIFIED_AGGREGATE"

    report = ReconciliationReport(
        provider=snapshot.provider,
        billing_period=snapshot.billing_period,
        account_id=expected_account_id or batch.account_id,
        status=status,
        request_level_confirmed=request_level_confirmed,
        duplicate_import=duplicate_import,
        export_sha256=batch.source_sha256,
        export_id=batch.export_id,
        ledger_settled_micro_usd=snapshot.provider_settled_micro_usd,
        ledger_held_micro_usd=snapshot.provider_held_micro_usd,
        ledger_available_micro_usd=snapshot.available_micro_usd,
        provider_billed_micro_usd=provider_total,
        delta_micro_usd=total_delta,
        matched_request_ids=tuple(matched_ids),
        unconfirmed_request_ids=tuple(still_unconfirmed),
        findings=tuple(findings),
        reconciled_at=reconciled_at,
    )
    _ensure_safe_text(report.model_dump_json(), code="CREDENTIAL_IN_EXPORT")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only cloud ledger vs provider billing export reconciliation"
    )
    parser.add_argument("--database", type=Path, required=True, help="Absolute SQLite ledger path")
    parser.add_argument("--provider", choices=["openai", "gemini", "deepseek"], required=True)
    parser.add_argument("--month", required=True, help="UTC billing period YYYY-MM")
    parser.add_argument("--export-file", type=Path, default=None, help="Sanitized CSV/JSON export")
    parser.add_argument("--format", choices=["csv", "json"], default=None)
    parser.add_argument("--account-id", default=None)
    parser.add_argument("--archive", type=Path, default=None, help="Optional provenance JSON path")
    args = parser.parse_args(argv)
    try:
        provider = cast(ProviderName, args.provider)
        snapshot = read_ledger_snapshot(args.database, provider=provider, billing_period=args.month)
        batch: ProviderExportBatch | None = None
        if args.export_file is not None:
            resolved = args.export_file.resolve()
            if not resolved.is_file():
                raise ReconciliationError("EXPORT_INVALID")
            fmt = args.format
            if fmt is None:
                suffix = resolved.suffix.lower().lstrip(".")
                if suffix not in {"csv", "json"}:
                    raise ReconciliationError("UNSUPPORTED_FORMAT")
                fmt = "csv" if suffix == "csv" else "json"
            raw = resolved.read_bytes()
            batch = parse_provider_export(
                raw,
                fmt=fmt,
                provider=provider,
                billing_period=args.month,
                expected_account_id=args.account_id,
            )
        archive = ReconciliationArchive(args.archive) if args.archive is not None else None
        report = reconcile_billing(
            snapshot,
            batch,
            expected_account_id=args.account_id,
            archive=archive,
        )
        print(report.model_dump_json(indent=2))
        return 0
    except ReconciliationError as err:
        print(f"RECONCILIATION_ERROR:{err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
