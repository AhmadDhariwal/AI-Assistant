"""Atomic accounting under the shared monthly ceiling."""

import re
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from ai_assistant.storage.database import Database
from ai_assistant.storage.records import (
    Document,
    Nonnegative,
    Positive,
    Record,
    Timestamp,
    utc_text,
)
from ai_assistant.storage.repositories import Conflict, columns, decode, insert, update

OPERATIONAL_CEILING = 27_000_000
_ACTIVE = "('RESERVED','SENDING','UNCERTAIN')"
Month = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
Bound = Annotated[int, Field(strict=True, gt=0, le=OPERATIONAL_CEILING)]
ReservationStatus = Literal["RESERVED", "SENDING", "UNCERTAIN", "RELEASED", "SETTLED"]


class BudgetDenied(Conflict):
    """The shared ledger cannot reserve the requested bound."""


class ProviderRate(Record):
    id: UUID
    provider: Literal["openai", "gemini", "deepseek"]
    model: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    tier: Literal["standard"] = "standard"
    modality: Literal["text"] = "text"
    tariff: Document
    source: str = Field(min_length=1)
    effective_from: Timestamp
    effective_until: Timestamp
    verified_at: Timestamp

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if (
            not self.tariff
            or self.effective_from >= self.effective_until
            or self.verified_at >= self.effective_until
        ):
            raise ValueError("Invalid provider rate revision.")
        return self


class LiveTestRun(Record):
    id: UUID
    profile_id: UUID
    authorization_ref: str = Field(min_length=1, repr=False)
    scope_ref: str = Field(min_length=1, repr=False)
    deadline: Timestamp
    request_cap: Positive
    spend_cap: Bound


class ReservationRequest(Record):
    id: UUID
    task_id: UUID | None = None
    turn_id: UUID | None = None
    step_id: UUID | None = None
    profile_id: UUID
    run_id: UUID | None = None
    maximum: Bound
    at: Timestamp
    possible_months: tuple[Month, ...]

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if (self.task_id is None) == (self.turn_id is None):
            raise ValueError("A reservation must have exactly one task or turn.")
        if self.step_id is not None and self.task_id is None:
            raise ValueError("A step must belong to a task.")
        year, month = self.at.year, self.at.month
        primary = f"{year:04d}-{month:02d}"
        following = f"{year + (month == 12):04d}-{month % 12 + 1:02d}"
        if self.possible_months not in {(primary,), (primary, following)}:
            raise ValueError("Billing months must include the current UTC month and any rollover.")
        return self


class Reservation(Record):
    id: UUID
    task_id: UUID | None
    turn_id: UUID | None
    step_id: UUID | None
    profile_id: UUID
    run_id: UUID | None
    primary_month: Month
    maximum: Bound
    status: ReservationStatus
    created_at: Timestamp
    updated_at: Timestamp
    dispatched_at: Timestamp | None = None
    provider_request_id: str | None = Field(default=None, repr=False)


class Usage(Record):
    reservation_id: UUID
    month: Month
    input_tokens: Nonnegative
    output_tokens: Nonnegative
    cached_input_tokens: Nonnegative = 0
    reasoning_output_tokens: Nonnegative = 0
    charge: Nonnegative
    provenance_ref: str = Field(min_length=1, repr=False)
    settled_at: Timestamp


class MonthBalance(Record):
    settled: int
    held: int

    @property
    def available(self) -> int:
        return max(0, OPERATIONAL_CEILING - self.settled - self.held)


class LedgerRecords:
    """Transaction-scoped accounting primitives for trusted callers."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def register_rate(self, rate: ProviderRate) -> None:
        data = columns(rate, ("tariff",))
        collision = self._connection.execute(
            "SELECT 1 FROM provider_rates WHERE provider = ? AND model = ? AND endpoint = ? "
            "AND tier = ? AND modality = ? AND effective_from < ? AND effective_until > ?",
            tuple(
                data[key]
                for key in (
                    "provider",
                    "model",
                    "endpoint",
                    "tier",
                    "modality",
                    "effective_until",
                    "effective_from",
                )
            ),
        ).fetchone()
        if collision:
            raise Conflict("Rate revision overlaps an existing revision.")
        insert(self._connection, "provider_rates", data)

    def ensure_rate(self, rate: ProviderRate) -> ProviderRate:
        """Return an identical stored rate revision or register it idempotently."""
        existing = self.rate(rate.id)
        if existing is not None:
            if existing != rate:
                raise Conflict("Stored provider rate revision does not match reviewed profile.")
            return existing
        self.register_rate(rate)
        return rate

    def register_run(self, run: LiveTestRun) -> None:
        insert(self._connection, "live_test_runs", columns(run))

    def rate(self, identifier: UUID) -> ProviderRate | None:
        row = self._connection.execute(
            "SELECT * FROM provider_rates WHERE id = ?", (str(identifier),)
        ).fetchone()
        return None if row is None else decode(ProviderRate, row, ("tariff",))

    def reservation(self, identifier: UUID) -> Reservation | None:
        row = self._connection.execute(
            "SELECT * FROM budget_reservations WHERE id = ?", (str(identifier),)
        ).fetchone()
        return None if row is None else decode(Reservation, row)

    def usage(self, identifier: UUID) -> Usage | None:
        row = self._connection.execute(
            "SELECT * FROM model_usage WHERE reservation_id = ?", (str(identifier),)
        ).fetchone()
        return None if row is None else decode(Usage, row)

    def holds(self, identifier: UUID) -> dict[str, int]:
        return {
            row["month"]: row["bound"]
            for row in self._connection.execute(
                "SELECT month, bound FROM budget_month_holds WHERE reservation_id = ? "
                "ORDER BY month",
                (str(identifier),),
            )
        }

    def balance(self, month: str) -> MonthBalance:
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("Invalid UTC month.")
        settled = self._connection.execute(
            "SELECT charge FROM model_usage WHERE month = ?", (month,)
        )
        held = self._connection.execute(
            "SELECT bound FROM budget_month_holds WHERE month = ?", (month,)
        )
        return MonthBalance(
            settled=sum(row[0] for row in settled), held=sum(row[0] for row in held)
        )

    def reserve(self, request: ReservationRequest) -> Reservation:
        request = ReservationRequest.model_validate(request)
        self._check_reviews()
        self._check_rate(request.profile_id, request.at)
        if (
            request.step_id is not None
            and self._connection.execute(
                "SELECT 1 FROM task_steps WHERE id = ? AND task_id = ?",
                (str(request.step_id), str(request.task_id)),
            ).fetchone()
            is None
        ):
            raise BudgetDenied("Reservation does not match the stored task step.")
        if request.run_id is not None:
            self._check_run(request.run_id, request.profile_id, request.at, request.maximum)
        for month in request.possible_months:
            if request.maximum > self.balance(month).available:
                raise BudgetDenied("Shared monthly operational ceiling reached.")
        reservation = Reservation(
            id=request.id,
            task_id=request.task_id,
            turn_id=request.turn_id,
            step_id=request.step_id,
            profile_id=request.profile_id,
            run_id=request.run_id,
            primary_month=request.possible_months[0],
            maximum=request.maximum,
            created_at=request.at,
            updated_at=request.at,
            status="RESERVED",
        )
        insert(self._connection, "budget_reservations", columns(reservation))
        self._connection.executemany(
            "INSERT INTO budget_month_holds VALUES (?, ?, ?)",
            [(str(request.id), month, request.maximum) for month in request.possible_months],
        )
        return reservation

    def _check_reviews(self) -> None:
        flags = self._connection.execute(
            "SELECT restore_pending, billing_review_pending FROM system_control WHERE singleton=1"
        ).fetchone()
        if flags is None or any(flags):
            raise BudgetDenied("Accounting reconciliation is required.")

    def _check_rate(self, profile: UUID, at: datetime) -> None:
        stamp = utc_text(at)
        if (
            self._connection.execute(
                "SELECT 1 FROM provider_rates WHERE id = ? AND effective_from <= ? "
                "AND effective_until > ? AND verified_at <= ?",
                (str(profile), stamp, stamp, stamp),
            ).fetchone()
            is None
        ):
            raise BudgetDenied("No effective verified rate revision.")

    def _check_run(self, run_id: UUID, profile: UUID, at: datetime, extra: int) -> None:
        run = self._connection.execute(
            "SELECT * FROM live_test_runs WHERE id = ? AND profile_id = ? AND deadline > ?",
            (str(run_id), str(profile), utc_text(at)),
        ).fetchone()
        if run is None:
            raise BudgetDenied("Live test run has no current matching scope.")
        charges = list(
            self._connection.execute(
                f"SELECT CASE WHEN r.status IN {_ACTIVE} THEN r.maximum "
                "ELSE COALESCE(u.charge, 0) END "
                "FROM budget_reservations r LEFT JOIN model_usage u ON r.id = u.reservation_id "
                "WHERE r.run_id = ?",
                (str(run_id),),
            )
        )
        if (
            extra > 0
            and len(charges) >= run["request_cap"]
            or sum(row[0] for row in charges) + extra > run["spend_cap"]
        ):
            raise BudgetDenied("Live test request or spending cap reached.")

    def record_sending(
        self, identifier: UUID, at: datetime, *, possible_months: tuple[str, ...]
    ) -> None:
        """Record a dispatch intent in the caller's already-admitted gate transaction."""
        reservation = self._require(identifier)
        stamp = utc_text(at)
        self._check_reviews()
        self._check_rate(reservation.profile_id, at)
        if (
            reservation.status != "RESERVED"
            or reservation.primary_month != stamp[:7]
            or at < reservation.created_at
            or possible_months != tuple(self.holds(identifier))
        ):
            raise BudgetDenied("Reservation must be repriced or is no longer eligible.")
        if reservation.run_id is not None:
            self._check_run(reservation.run_id, reservation.profile_id, at, 0)
        self._transition(
            reservation,
            "SENDING",
            at,
            dispatched_at=stamp,
        )

    def record_uncertain(self, identifier: UUID, at: datetime) -> None:
        reservation = self._require(identifier)
        if reservation.status == "UNCERTAIN":
            return
        if reservation.status != "SENDING":
            raise Conflict("Only a send intent can become uncertain.")
        self._transition(reservation, "UNCERTAIN", at)

    def release(
        self, identifier: UUID, at: datetime, *, pre_send_proof_ref: str | None = None
    ) -> None:
        reservation = self._require(identifier)
        if reservation.status == "RELEASED":
            return
        if reservation.status != "RESERVED" and not (
            reservation.status == "SENDING" and pre_send_proof_ref and pre_send_proof_ref.strip()
        ):
            raise Conflict("A possible charge must remain held.")
        self._transition(reservation, "RELEASED", at)
        self._clear_holds(identifier)
        if pre_send_proof_ref:
            self._audit("budget_pre_send_release", identifier, at, pre_send_proof_ref)

    def settle(self, usage: Usage, *, provider_request_id: str | None = None) -> Usage:
        reservation = self._require(usage.reservation_id)
        old = self.usage(usage.reservation_id)
        if old is not None:
            if (
                old.model_dump(exclude={"settled_at"}) != usage.model_dump(exclude={"settled_at"})
                or reservation.provider_request_id != provider_request_id
            ):
                raise Conflict("Settlement differs from the durable charge.")
            return old
        if reservation.status not in {"SENDING", "UNCERTAIN"}:
            raise Conflict("Settlement requires a sent or uncertain reservation.")
        held_months = self.holds(reservation.id)
        insert(self._connection, "model_usage", columns(usage))
        self._transition(
            reservation, "SETTLED", usage.settled_at, provider_request_id=provider_request_id
        )
        self._clear_holds(reservation.id)
        if usage.charge > reservation.maximum or usage.month not in held_months:
            self._connection.execute(
                "UPDATE system_control SET billing_review_pending = 1 WHERE singleton = 1"
            )
            self._audit(
                "budget_bound_exceeded", reservation.id, usage.settled_at, usage.provenance_ref
            )
        return usage

    def reconcile_restart(self, at: datetime) -> None:
        """Release durable pre-send reservations and retain every uncertain charge."""
        rows = list(
            self._connection.execute(
                "SELECT * FROM budget_reservations WHERE status IN ('RESERVED','SENDING')"
            )
        )
        for row in rows:
            reservation = decode(Reservation, row)
            stamp = max(at, reservation.updated_at)
            if reservation.status == "RESERVED":
                self.release(reservation.id, stamp)
            else:
                self.record_uncertain(reservation.id, stamp)

    def _require(self, identifier: UUID) -> Reservation:
        reservation = self.reservation(identifier)
        if reservation is None:
            raise Conflict("Reservation does not exist.")
        return reservation

    def _transition(
        self,
        reservation: Reservation,
        status: ReservationStatus,
        at: datetime,
        **extra: str | None,
    ) -> None:
        if at < reservation.updated_at:
            raise Conflict("Reservation timestamps cannot move backwards.")
        update(
            self._connection,
            "budget_reservations",
            {"status": status, "updated_at": utc_text(at), **extra},
            "id = ? AND status = ?",
            (str(reservation.id), reservation.status),
        )

    def _clear_holds(self, identifier: UUID) -> None:
        self._connection.execute(
            "DELETE FROM budget_month_holds WHERE reservation_id = ?", (str(identifier),)
        )

    def _audit(self, code: str, identifier: UUID, at: datetime, proof_ref: str) -> None:
        from ai_assistant.storage.records import AuditEntry
        from ai_assistant.storage.repositories import TaskRecords

        TaskRecords(self._connection).append_audit(
            AuditEntry(
                actor="ledger",
                event_code=code,
                evidence_refs=(str(identifier), proof_ref),
                occurred_at=at,
            )
        )


class Ledger:
    def __init__(self, database: Database) -> None:
        self._database = database

    def read[T](self, operation: Callable[[LedgerRecords], T]) -> T:
        return self._database.read(lambda connection: operation(LedgerRecords(connection)))

    def write[T](self, operation: Callable[[LedgerRecords], T]) -> T:
        return self._database.write(lambda connection: operation(LedgerRecords(connection)))
