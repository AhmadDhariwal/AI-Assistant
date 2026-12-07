"""Conservative integer pricing resolved from an exact reviewed revision."""

from datetime import UTC, datetime, timedelta

from pydantic import Field, model_validator

from ai_assistant.llm.contracts import Contract, Destination, GatewayError, Meter
from ai_assistant.storage.ledger import OPERATIONAL_CEILING, ProviderRate


class Rates(Contract):
    # Integer micro-USD per million tokens. No floating point arithmetic.
    input_rate: int = Field(gt=0, le=10**12)
    output_rate: int = Field(gt=0, le=10**12)
    cached_rate: int = Field(ge=0, le=10**12)
    cache_write_surcharge: int = Field(default=0, ge=0, le=10**12)

    def charge(self, usage: Meter) -> int:
        amount = (
            (usage.input_tokens - usage.cached_input_tokens) * self.input_rate
            + usage.cached_input_tokens * self.cached_rate
            + usage.cache_write_tokens * self.cache_write_surcharge
            + usage.output_tokens * self.output_rate
        )
        return (amount + 999_999) // 1_000_000


class Tariff(Contract):
    base: Rates
    long_context: Rates | None = None
    long_context_above: int | None = Field(default=None, gt=0)
    framing_tokens: int = Field(ge=0, le=1_000_000)
    tokens_per_wire_byte: int = Field(ge=1, le=16)
    billing_lag_seconds: int = Field(ge=0, le=86_400)

    @model_validator(mode="after")
    def threshold(self) -> "Tariff":
        if (self.long_context is None) != (self.long_context_above is None):
            raise ValueError("Incomplete long-context pricing.")
        return self

    def charge(self, meter: Meter) -> int:
        if (
            self.long_context is not None
            and self.long_context_above is not None
            and meter.input_tokens > self.long_context_above
        ):
            return self.long_context.charge(meter)
        return self.base.charge(meter)

    def bound(self, input_tokens: int, output_tokens: int) -> int:
        tiers = (self.base,) if self.long_context is None else (self.base, self.long_context)
        maximum = max(
            (
                input_tokens
                * (max(rates.input_rate, rates.cached_rate) + rates.cache_write_surcharge)
                + output_tokens * rates.output_rate
                + 999_999
            )
            // 1_000_000
            for rates in tiers
        )
        if not 0 < maximum <= OPERATIONAL_CEILING:
            raise GatewayError("BUDGET_DENIED")
        return maximum


class Pricing(Contract):
    revision: ProviderRate
    tariff: Tariff

    def effective(self, destination: Destination, now: datetime) -> None:
        revision = self.revision
        if (
            (revision.provider, revision.model, revision.endpoint)
            != (destination.provider, destination.model, destination.endpoint)
            or revision.tariff != self.tariff.model_dump(mode="json")
            or not revision.verified_at <= now
            or not revision.effective_from <= now < revision.effective_until
        ):
            raise GatewayError("UNKNOWN_PRICING")


def billing_months(start: datetime, end: datetime, lag_seconds: int) -> tuple[str, ...]:
    first = start.astimezone(UTC).strftime("%Y-%m")
    last = (end.astimezone(UTC) + timedelta(seconds=lag_seconds)).strftime("%Y-%m")
    if end < start or (end - start) > timedelta(days=1):
        raise GatewayError("UNBOUNDED_BILLING_WINDOW")
    return (first,) if first == last else (first, last)
