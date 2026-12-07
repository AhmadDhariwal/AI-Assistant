"""Model translation and paid-attempt accounting. P1-05 transports are offline."""

import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Lock
from uuid import UUID, uuid4

from pydantic import Field, ValidationError

from ai_assistant.config import CloudTestProfile, LocalProfile
from ai_assistant.llm.adapters import Delta, MockHandler, WireEvidence, exchange, normalize, usage
from ai_assistant.llm.contracts import (
    Contract,
    Destination,
    GatewayError,
    Grant,
    LiveCase,
    ModelReply,
    ModelRequest,
)
from ai_assistant.llm.pricing import Pricing, billing_months
from ai_assistant.llm.privacy import authorize
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    BudgetDenied,
    Ledger,
    LedgerRecords,
    LiveTestRun,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.repositories import TaskRecords


class RunAuthorization(Contract):
    """An explicit, reviewed, per-run fixture scope supplied by a trusted caller."""

    id: UUID
    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    approval_ref: UUID
    profile: CloudTestProfile
    price_revision: UUID
    cases: frozenset[LiveCase] = Field(min_length=1)
    deadline: datetime
    opt_in: bool = False


@dataclass(slots=True)
class _Run:
    authorization: RunAuthorization
    retries: int = 0


class ModelGateway:
    def __init__(
        self,
        database: Database,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = database
        self.ledger = Ledger(database)
        self._clock = clock
        self._local_lock = Lock()
        self._run_lock = Lock()
        self._runs: dict[UUID, _Run] = {}

    def _now(self) -> datetime:
        now = self._clock()
        if now.utcoffset() is None:
            raise GatewayError("INVALID_CLOCK")
        return now.astimezone(UTC)

    @staticmethod
    def _stop_check(connection: sqlite3.Connection) -> None:
        if TaskRecords(connection).controls().stop_latched:
            raise GatewayError("STOP_ACTIVE")

    def register_run(self, permit: RunAuthorization, pricing: Pricing) -> None:
        now = self._now()
        if (
            not permit.opt_in
            or permit.deadline.utcoffset() is None
            or not 0 < (permit.deadline - now).total_seconds() <= permit.profile.deadline_seconds
            or pricing.revision.id != permit.price_revision
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        profile = permit.profile
        pricing.effective(Destination(provider=profile.provider, model=profile.model), now)

        def register(store: LedgerRecords) -> None:
            self._check_revision(store, pricing)
            store.register_run(
                LiveTestRun(
                    id=permit.id,
                    profile_id=permit.price_revision,
                    authorization_ref=str(permit.approval_ref),
                    scope_ref=str(permit.subject),
                    deadline=permit.deadline,
                    request_cap=profile.max_requests,
                    spend_cap=profile.spend_cap_micro_usd,
                )
            )

        with self._run_lock:
            previous = self._runs.get(permit.id)
            if previous is not None:
                if previous.authorization != permit:
                    raise GatewayError("RUN_NOT_AUTHORIZED")
                return
            self.ledger.write(register)
            self._runs[permit.id] = _Run(permit)

    @staticmethod
    def _check_revision(store: LedgerRecords, pricing: Pricing) -> None:
        if store.rate(pricing.revision.id) != pricing.revision:
            raise GatewayError("UNKNOWN_PRICING")

    def _retry(self, permit: RunAuthorization) -> bool:
        with self._run_lock:
            run = self._runs[permit.id]
            if run.retries >= permit.profile.max_retries:
                return False
            run.retries += 1
            return True

    def _record_sending(
        self,
        attempt_id: UUID,
        now: datetime,
        months: tuple[str, ...],
        pricing: Pricing,
        connection: sqlite3.Connection,
    ) -> None:
        self._stop_check(connection)
        records = LedgerRecords(connection)
        self._check_revision(records, pricing)
        records.record_sending(attempt_id, now, possible_months=months)

    @staticmethod
    def _settle(
        actual: Usage,
        request_id: str | None,
        over_limit: bool,
        connection: sqlite3.Connection,
    ) -> None:
        LedgerRecords(connection).settle(actual, provider_request_id=request_id)
        if over_limit:
            connection.execute(
                "UPDATE system_control SET billing_review_pending=1 WHERE singleton=1"
            )

    @staticmethod
    def _retain_or_release(
        attempt: UUID, stamp: datetime, evidence: WireEvidence, store: LedgerRecords
    ) -> None:
        if not evidence.started or evidence.pre_send_transient:
            proof = "fixture-pre-send-proof" if evidence.pre_send_transient else None
            store.release(attempt, stamp, pre_send_proof_ref=proof)
        else:
            store.record_uncertain(attempt, stamp)

    async def offline(self, request: ModelRequest, *, delta: Delta | None = None) -> ModelReply:
        destination = Destination(provider="mock", model="fixture")
        self._db.read(self._stop_check)
        disclosed = authorize(request, destination, (), self._now())
        if request.tools or request.output or request.continuation:
            raise GatewayError("UNSUPPORTED_CAPABILITY")
        if sum(len(text.encode("utf-8")) for text in disclosed[1]) > 262144:
            raise GatewayError("INPUT_LIMIT")
        async with asyncio.timeout(5):
            response = await exchange(destination, request, disclosed, 256, delta=delta)
        return normalize(request, response, usage(response))

    async def ollama_fixture(
        self,
        request: ModelRequest,
        profile: LocalProfile,
        grants: tuple[Grant, ...],
        handler: MockHandler,
        *,
        delta: Delta | None = None,
    ) -> ModelReply:
        """Exercise pinned Ollama SDK mapping without opening a network connection."""
        destination = Destination(provider="ollama", model=profile.model)
        if not self._local_lock.acquire(blocking=False):
            raise GatewayError("LOCAL_BUSY")
        evidence = WireEvidence()

        def before_send(size: int) -> None:
            self._db.read(self._stop_check)
            authorize(request, destination, grants, self._now(), synthetic_only=True)
            if size > profile.input_tokens:
                raise GatewayError("INPUT_LIMIT")

        try:
            disclosed = authorize(request, destination, grants, self._now(), synthetic_only=True)
            async with asyncio.timeout(profile.timeout_seconds):
                response = await exchange(
                    destination,
                    request,
                    disclosed,
                    profile.output_tokens,
                    handler=handler,
                    before_send=before_send,
                    evidence=evidence,
                    delta=delta,
                )
            meter = usage(response)
            if (
                meter.input_tokens > profile.input_tokens
                or meter.output_tokens > profile.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            return normalize(request, response, meter)
        except GatewayError:
            raise
        except Exception:
            raise GatewayError("LOCAL_FIXTURE_FAILED") from None
        finally:
            self._local_lock.release()

    async def paid_fixture(
        self,
        request: ModelRequest,
        destination: Destination,
        grants: tuple[Grant, ...],
        pricing: Pricing,
        permit: RunAuthorization,
        handler: MockHandler,
        *,
        delta: Delta | None = None,
    ) -> ModelReply:
        """Run one bounded model request. No SDK can access a real HTTP transport."""
        profile = permit.profile
        with self._run_lock:
            run = self._runs.get(permit.id)
            if run is None or run.authorization != permit:
                raise GatewayError("RUN_NOT_AUTHORIZED")
        if (
            not permit.opt_in
            or (destination.provider, destination.model) != (profile.provider, profile.model)
            or request.owner != permit.owner
            or request.subject != permit.subject
            or request.purpose not in permit.cases
            or permit.price_revision != pricing.revision.id
        ):
            raise GatewayError("RUN_NOT_AUTHORIZED")
        maximum = pricing.tariff.bound(profile.input_tokens, profile.output_tokens)
        delay = 0.05
        while True:
            now = self._now()
            remaining = (permit.deadline - now).total_seconds()
            if remaining <= 0:
                raise GatewayError("DEADLINE_EXCEEDED")
            pricing.effective(destination, now)
            disclosed = authorize(request, destination, grants, now, synthetic_only=True)
            attempt = ReservationRequest(
                id=uuid4(),
                profile_id=permit.price_revision,
                task_id=request.subject if request.task else None,
                turn_id=None if request.task else request.subject,
                run_id=permit.id,
                maximum=maximum,
                at=now,
                possible_months=billing_months(
                    now, permit.deadline, pricing.tariff.billing_lag_seconds
                ),
            )

            def reserve(store: LedgerRecords, reservation: ReservationRequest = attempt) -> None:
                self._check_revision(store, pricing)
                store.reserve(reservation)

            try:
                self.ledger.write(reserve)
            except BudgetDenied:
                raise GatewayError("BUDGET_DENIED") from None
            evidence = WireEvidence()
            fragments: list[str] = []

            async def collect(fragment: str, output: list[str] = fragments) -> None:
                output.append(fragment)

            def before_send(size: int, attempt_id: UUID = attempt.id) -> None:
                current = self._now()
                if current >= permit.deadline:
                    raise GatewayError("DEADLINE_EXCEEDED")
                pricing.effective(destination, current)
                authorize(request, destination, grants, current, synthetic_only=True)
                tariff = pricing.tariff
                if (
                    size * tariff.tokens_per_wire_byte + tariff.framing_tokens
                    > profile.input_tokens
                ):
                    raise GatewayError("INPUT_LIMIT")
                months = billing_months(current, permit.deadline, tariff.billing_lag_seconds)

                self._db.write(partial(self._record_sending, attempt_id, current, months, pricing))

            try:
                async with asyncio.timeout(remaining):
                    response = await exchange(
                        destination,
                        request,
                        disclosed,
                        profile.output_tokens,
                        handler=handler,
                        before_send=before_send,
                        evidence=evidence,
                        delta=collect if delta is not None else None,
                    )
                meter = usage(response)
                month = evidence.billing_month
                if len(attempt.possible_months) == 1 and month is None:
                    month = attempt.possible_months[0]
                if meter.input_tokens <= 0 or month not in attempt.possible_months:
                    raise GatewayError("BILLING_UNCERTAIN")
                assert month is not None
                charge = pricing.tariff.charge(meter)
                actual = Usage(
                    reservation_id=attempt.id,
                    month=month,
                    input_tokens=meter.input_tokens,
                    output_tokens=meter.output_tokens,
                    cached_input_tokens=meter.cached_input_tokens,
                    reasoning_output_tokens=meter.reasoning_output_tokens,
                    charge=charge,
                    provenance_ref="fixture-provider-usage",
                    settled_at=self._now(),
                )

                over_limit = (
                    meter.input_tokens > profile.input_tokens
                    or meter.output_tokens > profile.output_tokens
                )
                self._db.write(partial(self._settle, actual, evidence.request_id, over_limit))
            except BaseException as failure:
                stamp = max(now, self._now())
                self.ledger.write(partial(self._retain_or_release, attempt.id, stamp, evidence))
                if not isinstance(failure, Exception):
                    raise
                if (
                    evidence.pre_send_transient
                    and self._now() + timedelta(seconds=delay) < permit.deadline
                    and self._retry(permit)
                ):
                    await asyncio.sleep(delay)
                    delay *= 2
                    continue
                if isinstance(failure, GatewayError):
                    raise
                if isinstance(failure, BudgetDenied):
                    raise GatewayError("BUDGET_DENIED") from None
                if isinstance(failure, TimeoutError):
                    raise GatewayError("DEADLINE_EXCEEDED") from None
                raise GatewayError("PROVIDER_ATTEMPT_FAILED") from None
            if (
                charge > maximum
                or meter.input_tokens > profile.input_tokens
                or meter.output_tokens > profile.output_tokens
            ):
                raise GatewayError("USAGE_LIMIT")
            try:
                reply = normalize(request, response, meter)
            except ValidationError:
                raise GatewayError("INVALID_RESPONSE") from None
            if delta is not None:
                for fragment in fragments:
                    if self._now() >= permit.deadline:
                        raise GatewayError("DEADLINE_EXCEEDED")
                    self._db.read(self._stop_check)
                    await delta(fragment)
            return reply.model_copy(
                update={"request_id": evidence.request_id, "attempt_id": attempt.id}
            )
