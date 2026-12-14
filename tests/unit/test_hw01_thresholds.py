"""Frozen HW-01 schema retains historical records and model-specific limits."""

import pytest
from pydantic import ValidationError

from ai_assistant.llm.hw_benchmark import (
    HwThresholds,
    approved_thresholds,
    proposed_thresholds_draft,
)


@pytest.mark.parametrize(
    "model,short,long,warm,decode,ram",
    [
        ("qwen2.5:1.5b-instruct-q4_K_M", 1.2, 10.0, 0.30, 9.0, 1800),
        ("qwen2.5:3b-instruct-q4_K_M", 1.5, 14.0, 0.40, 6.5, 2800),
    ],
)
def test_frozen_model_specific_limits(
    model: str, short: float, long: float, warm: float, decode: float, ram: int
) -> None:
    limits = approved_thresholds(model)
    assert limits.owner_approved and limits.frozen_at and limits.approval_ref
    assert limits.max_short_cold_ttft_p95_seconds == short
    assert limits.max_long_cold_ttft_p95_seconds == long
    assert limits.max_short_warm_ttft_p95_seconds == warm
    assert limits.min_decode_tokens_per_sec == decode
    assert limits.max_peak_ram_mib == ram
    assert limits.min_free_ram_headroom_mib == 1024
    assert limits.min_english_accuracy == limits.min_multilingual_accuracy == 1
    assert limits.min_tool_validity == 0.95


def test_historical_thresholds_and_invalid_new_limits() -> None:
    historical = proposed_thresholds_draft().model_dump()
    historical.pop("max_short_cold_ttft_p95_seconds")
    historical.pop("max_long_cold_ttft_p95_seconds")
    assert HwThresholds(**historical).max_short_cold_ttft_p95_seconds is None
    for field in ("max_short_cold_ttft_p95_seconds", "max_long_cold_ttft_p95_seconds"):
        with pytest.raises(ValidationError):
            HwThresholds(**{**historical, field: 0})
