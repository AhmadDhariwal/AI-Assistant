"""The single definition of the owner-approved limits for one connected coding run."""

from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.llm.pricing import Tariff

# The provider rejects smaller output caps, so a smaller remainder cannot be used.
MIN_OUTPUT_TOKENS = 16


class CodexRunLimits(BaseModel):
    """Limits shown to the owner, bound into the approval, and enforced by the broker.

    Admission counts actual usage plus the deliberately high pre-send estimates of requests still
    open, so it needs more room than the limit on actual usage.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_requests: int = Field(ge=1)
    max_request_input_tokens: int = Field(ge=1)
    max_request_output_tokens: int = Field(ge=1)
    max_admitted_input_tokens: int = Field(ge=1)
    max_actual_input_tokens: int = Field(ge=1)
    max_total_output_tokens: int = Field(ge=1)
    deadline_seconds: int = Field(ge=1)
    spend_cap_micro_usd: int = Field(ge=1)

    def document(self) -> dict[str, int]:
        """The values shown in the dry run and bound into the approval fingerprint."""
        return {
            "max_requests": self.max_requests,
            "max_input_tokens": self.max_request_input_tokens,
            "max_output_tokens": self.max_request_output_tokens,
            "max_admitted_input_tokens": self.max_admitted_input_tokens,
            "max_actual_input_tokens": self.max_actual_input_tokens,
            "max_total_output_tokens": self.max_total_output_tokens,
            "timeout_seconds": self.deadline_seconds,
            "max_spend_cap_micro_usd": self.spend_cap_micro_usd,
        }

    def broker_fields(self) -> dict[str, int]:
        document = self.document()
        del document["timeout_seconds"], document["max_spend_cap_micro_usd"]
        return document

    def worst_case_request_micro_usd(self, tariff: Tariff) -> int:
        output = min(self.max_request_output_tokens, self.max_total_output_tokens)
        return tariff.bound(self.max_request_input_tokens, output)

    def worst_case_micro_usd(self, tariff: Tariff) -> int:
        """Highest total the broker can reserve. Each request may round up by one micro-dollar."""
        total = tariff.bound(self.max_admitted_input_tokens, self.max_total_output_tokens)
        return total + self.max_requests - 1


CODEX_RUN_LIMITS = CodexRunLimits(
    max_requests=3,
    max_request_input_tokens=24_576,
    max_request_output_tokens=1_024,
    max_admitted_input_tokens=30_000,
    max_actual_input_tokens=20_000,
    max_total_output_tokens=1_000,
    deadline_seconds=60,
    spend_cap_micro_usd=50_000,
)
