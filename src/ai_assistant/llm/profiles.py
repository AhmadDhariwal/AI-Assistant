"""Reviewed, versioned Standard-tier destination and pricing profiles for live testing."""

from datetime import UTC, datetime, timedelta
from typing import Literal, Self
from uuid import UUID

from pydantic import model_validator

from ai_assistant.config import CloudTestProfile, LocalProfile
from ai_assistant.llm.contracts import Contract, Destination, GatewayError
from ai_assistant.llm.pricing import Pricing, Rates, Tariff
from ai_assistant.storage.ledger import ProviderRate

EFFECTIVE_FROM = datetime(2026, 12, 6, tzinfo=UTC)
VERIFIED_AT = datetime(2026, 12, 11, tzinfo=UTC)
EFFECTIVE_UNTIL = datetime(2027, 1, 1, tzinfo=UTC)

# Second review. The end date is fixed: a later one needs a new review and new rate IDs.
RENEWAL_VERIFIED_AT = datetime(2026, 12, 26, 9, 52, tzinfo=UTC)
RENEWAL_UNTIL = datetime(2027, 3, 26, tzinfo=UTC)
# Google starts charging for Gemini 4 cache writes on this date.
GEMINI_4_CACHE_WRITES_FROM = datetime(2027, 1, 12, tzinfo=UTC)
PRICE_WARNING_PERIOD = timedelta(days=14)

TransportAPI = Literal["openai_chat", "openai_responses", "gemini_generate_content"]


class ReviewedLiveProfile(Contract):
    """Exact reviewed destination, transport shape, tariff revision, and qualification bounds."""

    key: str
    destination: Destination
    transport_api: TransportAPI
    reasoning_effort: Literal["none", "low"] | None = None
    pricing: Pricing
    qualification_profile: CloudTestProfile


def _build_profile(
    *,
    key: str,
    provider: Literal["openai", "gemini", "deepseek"],
    model: str,
    transport_api: TransportAPI,
    reasoning_effort: Literal["none", "low"] | None,
    rate_id: str,
    tariff: Tariff,
    source: str,
    input_tokens: int,
    output_tokens: int,
    max_requests: int = 4,
    max_retries: int = 0,
    deadline_seconds: int = 90,
    spend_cap_micro_usd: int = 250_000,
    verified_at: datetime = VERIFIED_AT,
) -> ReviewedLiveProfile:
    destination = Destination(provider=provider, model=model)
    revision = ProviderRate(
        id=UUID(rate_id),
        provider=provider,
        model=model,
        endpoint=destination.endpoint,
        tariff=tariff.model_dump(mode="json"),
        source=source,
        effective_from=EFFECTIVE_FROM,
        effective_until=EFFECTIVE_UNTIL,
        verified_at=verified_at,
    )
    return ReviewedLiveProfile(
        key=key,
        destination=destination,
        transport_api=transport_api,
        reasoning_effort=reasoning_effort,
        pricing=Pricing(revision=revision, tariff=tariff),
        qualification_profile=CloudTestProfile(
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            max_requests=max_requests,
            max_retries=max_retries,
            deadline_seconds=deadline_seconds,
            spend_cap_micro_usd=spend_cap_micro_usd,
        ),
    )


_OPENAI_SOURCE = "OpenAI Standard Tier pricing verified 2026-12-11 (https://developers.openai.com/api/docs/pricing)"
_GEMINI_SOURCE = (
    "Google Gemini Developer API Paid Standard pricing verified 2026-12-11 "
    "(https://ai.google.dev/gemini-api/docs/pricing)"
)

# The "2026-12" in a key names the profile, not its price period. Chats, scripts and settings
# refer to these keys, so they stay the same when a price is renewed.
_FIRST_REVISIONS: dict[str, ReviewedLiveProfile] = {
    "deepseek-flash-nonthinking-2026-12": _build_profile(
        key="deepseek-flash-nonthinking-2026-12",
        provider="deepseek",
        model="deepseek-flash",
        transport_api="openai_chat",
        reasoning_effort="none",
        rate_id="6c9a5e10-2d41-4c73-9b14-03d500000101",
        tariff=Tariff(
            base=Rates(input_rate=300_000, output_rate=1_200_000, cached_rate=6_000),
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source="DeepSeek peak text pricing verified 2026-12-19 UTC (2026-12-20 Asia/Karachi) "
        "(https://api-docs.deepseek.com/quick_start/pricing)",
        input_tokens=2048,
        output_tokens=512,
        max_requests=4,
        max_retries=0,
        deadline_seconds=90,
        spend_cap_micro_usd=10_000,
        verified_at=datetime(2026, 12, 19, 21, 38, tzinfo=UTC),
    ),
    "openai-gpt-6-luna-standard-2026-12": _build_profile(
        key="openai-gpt-6-luna-standard-2026-12",
        provider="openai",
        model="gpt-6-luna",
        transport_api="openai_chat",
        reasoning_effort="none",
        rate_id="6c9a5e10-2d41-4c73-9b14-01a600000101",
        tariff=Tariff(
            base=Rates(
                input_rate=100_000,
                output_rate=500_000,
                cached_rate=10_000,
                cache_write_surcharge=25_000,
            ),
            long_context=Rates(
                input_rate=200_000,
                output_rate=750_000,
                cached_rate=20_000,
                cache_write_surcharge=50_000,
            ),
            long_context_above=272_000,
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source=_OPENAI_SOURCE,
        input_tokens=4096,
        output_tokens=512,
    ),
    "gemini-3.5-flash-lite-standard-2026-12": _build_profile(
        key="gemini-3.5-flash-lite-standard-2026-12",
        provider="gemini",
        model="gemini-3.5-flash-lite",
        transport_api="gemini_generate_content",
        reasoning_effort=None,
        rate_id="6c9a5e10-2d41-4c73-9b14-02b350000101",
        tariff=Tariff(
            base=Rates(
                input_rate=300_000,
                output_rate=2_500_000,
                cached_rate=30_000,
                cache_write_surcharge=0,
            ),
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source=_GEMINI_SOURCE,
        input_tokens=4096,
        output_tokens=512,
    ),
    "openai-gpt-6.1-terra-standard-2026-12": _build_profile(
        key="openai-gpt-6.1-terra-standard-2026-12",
        provider="openai",
        model="gpt-6.1-terra",
        transport_api="openai_responses",
        reasoning_effort="none",
        rate_id="6c9a5e10-2d41-4c73-9b14-01a610000102",
        tariff=Tariff(
            base=Rates(
                input_rate=1_000_000,
                output_rate=5_000_000,
                cached_rate=25_000,
                cache_write_surcharge=250_000,
            ),
            long_context=Rates(
                input_rate=2_000_000,
                output_rate=7_500_000,
                cached_rate=50_000,
                cache_write_surcharge=500_000,
            ),
            long_context_above=272_000,
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source=_OPENAI_SOURCE,
        input_tokens=4096,
        output_tokens=512,
    ),
    "gemini-3.8-flash-standard-2026-12": _build_profile(
        key="gemini-3.8-flash-standard-2026-12",
        provider="gemini",
        model="gemini-3.8-flash",
        transport_api="gemini_generate_content",
        reasoning_effort=None,
        rate_id="6c9a5e10-2d41-4c73-9b14-02b380000102",
        tariff=Tariff(
            base=Rates(
                input_rate=750_000,
                output_rate=3_750_000,
                cached_rate=75_000,
                cache_write_surcharge=0,
            ),
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source=_GEMINI_SOURCE,
        input_tokens=4096,
        output_tokens=1024,
    ),
    "gemini-4-hydrogen-standard-2026-12": _build_profile(
        key="gemini-4-hydrogen-standard-2026-12",
        provider="gemini",
        model="gemini-4-hydrogen",
        transport_api="gemini_generate_content",
        reasoning_effort=None,
        rate_id="6c9a5e10-2d41-4c73-9b14-02b400000103",
        tariff=Tariff(
            base=Rates(
                input_rate=1_500_000,
                output_rate=7_500_000,
                cached_rate=75_000,
                cache_write_surcharge=0,
            ),
            framing_tokens=256,
            tokens_per_wire_byte=1,
            billing_lag_seconds=300,
        ),
        source=_GEMINI_SOURCE,
        input_tokens=4096,
        output_tokens=1024,
    ),
}


def _renew(
    first: ReviewedLiveProfile, *renewals: tuple[str, datetime, datetime, Tariff, str]
) -> tuple[ReviewedLiveProfile, ...]:
    """Append price revisions. Each must start exactly when the one before it ends."""
    revisions = [first]
    for rate_id, start, end, tariff, source in renewals:
        previous = revisions[-1].pricing.revision
        if start != previous.effective_until:
            raise ValueError(f"Price revisions for {first.key} have a gap or overlap.")
        revision = ProviderRate(
            id=UUID(rate_id),
            provider=previous.provider,
            model=previous.model,
            endpoint=previous.endpoint,
            tariff=tariff.model_dump(mode="json"),
            source=source,
            effective_from=start,
            effective_until=end,
            verified_at=RENEWAL_VERIFIED_AT,
        )
        revisions.append(
            first.model_copy(update={"pricing": Pricing(revision=revision, tariff=tariff)})
        )
    return tuple(revisions)


def _tariff(base: Rates, long_context: Rates | None = None) -> Tariff:
    return Tariff(
        base=base,
        long_context=long_context,
        long_context_above=None if long_context is None else 272_000,
        framing_tokens=256,
        tokens_per_wire_byte=1,
        billing_lag_seconds=300,
    )


_OPENAI_RENEWAL_SOURCE = (
    "OpenAI Standard Tier pricing verified 2026-12-26 "
    "(https://developers.openai.com/api/docs/pricing)"
)
_GEMINI_RENEWAL_SOURCE = (
    "Google Gemini Developer API Paid Standard pricing verified 2026-12-26 "
    "(https://aistudio.google.com/docs/pricing)"
)
_DEEPSEEK_RENEWAL_SOURCE = (
    "DeepSeek peak text pricing verified 2026-12-26 "
    "(https://api-docs.deepseek.com/quick_start/pricing)"
)

# Every reviewed price of every profile, oldest first. Never edit an entry: past costs use it.
PROFILE_REVISIONS: dict[str, tuple[ReviewedLiveProfile, ...]] = {
    "deepseek-flash-nonthinking-2026-12": _renew(
        _FIRST_REVISIONS["deepseek-flash-nonthinking-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-03d500000201",
            EFFECTIVE_UNTIL,
            RENEWAL_UNTIL,
            _tariff(Rates(input_rate=300_000, output_rate=1_200_000, cached_rate=6_000)),
            _DEEPSEEK_RENEWAL_SOURCE,
        ),
    ),
    "openai-gpt-6-luna-standard-2026-12": _renew(
        _FIRST_REVISIONS["openai-gpt-6-luna-standard-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-01a600000201",
            EFFECTIVE_UNTIL,
            RENEWAL_UNTIL,
            _tariff(
                Rates(
                    input_rate=100_000,
                    output_rate=500_000,
                    cached_rate=10_000,
                    cache_write_surcharge=25_000,
                ),
                Rates(
                    input_rate=200_000,
                    output_rate=750_000,
                    cached_rate=20_000,
                    cache_write_surcharge=50_000,
                ),
            ),
            _OPENAI_RENEWAL_SOURCE,
        ),
    ),
    "gemini-3.5-flash-lite-standard-2026-12": _renew(
        _FIRST_REVISIONS["gemini-3.5-flash-lite-standard-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-02b350000201",
            EFFECTIVE_UNTIL,
            RENEWAL_UNTIL,
            _tariff(Rates(input_rate=300_000, output_rate=2_500_000, cached_rate=30_000)),
            _GEMINI_RENEWAL_SOURCE,
        ),
    ),
    "openai-gpt-6.1-terra-standard-2026-12": _renew(
        _FIRST_REVISIONS["openai-gpt-6.1-terra-standard-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-01a610000202",
            EFFECTIVE_UNTIL,
            RENEWAL_UNTIL,
            _tariff(
                Rates(
                    input_rate=1_000_000,
                    output_rate=5_000_000,
                    cached_rate=50_000,
                    cache_write_surcharge=250_000,
                ),
                Rates(
                    input_rate=2_000_000,
                    output_rate=7_500_000,
                    cached_rate=100_000,
                    cache_write_surcharge=500_000,
                ),
            ),
            _OPENAI_RENEWAL_SOURCE,
        ),
    ),
    "gemini-3.8-flash-standard-2026-12": _renew(
        _FIRST_REVISIONS["gemini-3.8-flash-standard-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-02b380000202",
            EFFECTIVE_UNTIL,
            RENEWAL_UNTIL,
            _tariff(Rates(input_rate=1_500_000, output_rate=7_500_000, cached_rate=150_000)),
            _GEMINI_RENEWAL_SOURCE,
        ),
    ),
    "gemini-4-hydrogen-standard-2026-12": _renew(
        _FIRST_REVISIONS["gemini-4-hydrogen-standard-2026-12"],
        (
            "6c9a5e10-2d41-4c73-9b14-02b400000203",
            EFFECTIVE_UNTIL,
            GEMINI_4_CACHE_WRITES_FROM,
            _tariff(Rates(input_rate=1_500_000, output_rate=7_500_000, cached_rate=75_000)),
            _GEMINI_RENEWAL_SOURCE,
        ),
        (
            "6c9a5e10-2d41-4c73-9b14-02b400000303",
            GEMINI_4_CACHE_WRITES_FROM,
            RENEWAL_UNTIL,
            _tariff(
                Rates(
                    input_rate=1_500_000,
                    output_rate=7_500_000,
                    cached_rate=75_000,
                    cache_write_surcharge=375_000,
                )
            ),
            _GEMINI_RENEWAL_SOURCE,
        ),
    ),
}

DEFAULT_QUALIFICATION_KEYS: dict[Literal["openai", "gemini", "deepseek"], str] = {
    "deepseek": "deepseek-flash-nonthinking-2026-12",
    "openai": "openai-gpt-6-luna-standard-2026-12",
    "gemini": "gemini-3.5-flash-lite-standard-2026-12",
}

# Separate future configuration, deliberately absent from both dispatch registries.
# Activation requires its own owner scope, current pricing review and contract tests.
FUTURE_DEEPSEEK_PRO_PROFILE = _build_profile(
    key="deepseek-v4-pro-nonthinking-future",
    provider="deepseek",
    model="deepseek-v4-pro",
    transport_api="openai_chat",
    reasoning_effort="none",
    rate_id="6c9a5e10-2d41-4c73-9b14-03d400000102",
    tariff=Tariff(
        base=Rates(input_rate=1_320_000, output_rate=3_960_000, cached_rate=44_000),
        framing_tokens=256,
        tokens_per_wire_byte=1,
        billing_lag_seconds=300,
    ),
    source="DeepSeek peak text pricing verified 2026-12-19 UTC (2026-12-20 Asia/Karachi) "
    "(https://api-docs.deepseek.com/quick_start/pricing)",
    input_tokens=2048,
    output_tokens=512,
    max_requests=1,
    max_retries=0,
    spend_cap_micro_usd=10_000,
    verified_at=datetime(2026, 12, 19, 21, 38, tzinfo=UTC),
)

FUTURE_DEEPSEEK_PRO_REVISIONS = _renew(
    FUTURE_DEEPSEEK_PRO_PROFILE,
    (
        "6c9a5e10-2d41-4c73-9b14-03d400000202",
        EFFECTIVE_UNTIL,
        RENEWAL_UNTIL,
        _tariff(Rates(input_rate=1_320_000, output_rate=3_960_000, cached_rate=44_000)),
        _DEEPSEEK_RENEWAL_SOURCE,
    ),
)

LiveChatProfileKey = Literal[
    "deepseek-flash-nonthinking-2026-12",
    "openai-gpt-6-luna-standard-2026-12",
    "gemini-3.5-flash-lite-standard-2026-12",
]
QUALIFIED_LIVE_CHAT_KEYS: tuple[LiveChatProfileKey, ...] = (
    "openai-gpt-6-luna-standard-2026-12",
    "gemini-3.5-flash-lite-standard-2026-12",
    "deepseek-flash-nonthinking-2026-12",
)
LIVE_CHAT_MAX_INPUT_TOKENS = 4096
LIVE_CHAT_MAX_OUTPUT_TOKENS = 512
LIVE_CHAT_MAX_REQUESTS = 1
LIVE_CHAT_MAX_RETRIES = 0
LIVE_CHAT_DEADLINE_SECONDS = 90
LIVE_CHAT_MAX_RESERVATION_MICRO_USD = 250_000


def get_live_chat_profile(key: str, at: datetime) -> ReviewedLiveProfile:
    """Look up a qualified live browser chat profile with its price at the given time."""
    if key not in QUALIFIED_LIVE_CHAT_KEYS:
        raise GatewayError("UNKNOWN_PROFILE")
    return get_reviewed_profile(key, at)


def price_reviewed_until(key: str) -> datetime:
    """When the last reviewed price of a profile ends. After that the model is refused."""
    return PROFILE_REVISIONS[key][-1].pricing.revision.effective_until


class LocalScreeningProfile(Contract):
    """Offline screening bounds. These profiles never enter the production registry."""

    model: Literal[
        "qwen3:0.6b-q4_K_M",
        "qwen2.5:0.5b-instruct-q4_K_M",
        "gemma3:1b-it-q4_K_M",
        "qwen3:1.7b-q4_K_M",
        "qwen3.5:0.8b-q8_0",
    ]
    architecture: str
    license_name: str
    quantization: Literal["Q4_K_M", "Q8_0"]
    thinking: bool
    context_tokens: Literal[2048, 4096] = 2048
    cpu_threads: Literal[2, 3, 4] = 2
    output_tokens: Literal[128, 256, 512] = 256
    resident_models: Literal[1] = 1
    concurrent_inferences: Literal[1] = 1
    production_enabled: Literal[False] = False
    qualified_tools: Literal[False] = False

    @model_validator(mode="after")
    def match_quantization(self) -> Self:
        if not self.model.lower().endswith("-" + self.quantization.lower()):
            raise ValueError("The quantization must match the exact registry tag.")
        return self

    def native_options(self) -> dict[str, object]:
        """Documented native chat payload for a future separately qualified runner."""
        payload: dict[str, object] = {
            "model": self.model,
            "stream": True,
            "keep_alive": 0,
            "options": {
                "num_ctx": self.context_tokens,
                "num_thread": self.cpu_threads,
                "num_predict": self.output_tokens,
                "num_gpu": 0,
                "temperature": 0.2,
                "top_p": 0.9,
            },
        }
        if self.thinking:
            payload["think"] = False
        return payload


LOCAL_SCREENING_PROFILES = (
    LocalScreeningProfile(
        model="qwen3:0.6b-q4_K_M",
        architecture="qwen3",
        license_name="Apache-2.0",
        quantization="Q4_K_M",
        thinking=True,
    ),
    LocalScreeningProfile(
        model="qwen2.5:0.5b-instruct-q4_K_M",
        architecture="qwen2",
        license_name="Apache-2.0",
        quantization="Q4_K_M",
        thinking=False,
    ),
    LocalScreeningProfile(
        model="gemma3:1b-it-q4_K_M",
        architecture="gemma3",
        license_name="Gemma Terms of Use",
        quantization="Q4_K_M",
        thinking=False,
    ),
    LocalScreeningProfile(
        model="qwen3:1.7b-q4_K_M",
        architecture="qwen3",
        license_name="Apache-2.0",
        quantization="Q4_K_M",
        thinking=True,
    ),
    LocalScreeningProfile(
        model="qwen3.5:0.8b-q8_0",
        architecture="qwen35",
        license_name="Apache-2.0",
        quantization="Q8_0",
        thinking=True,
    ),
)


def get_reviewed_profile(key: str, at: datetime) -> ReviewedLiveProfile:
    """Look up a reviewed profile with its price at the given time.

    Outside every reviewed period this returns the nearest revision, and
    ``Pricing.effective`` then refuses it. A price is never extended.
    """
    revisions = PROFILE_REVISIONS.get(key)
    if revisions is None:
        raise GatewayError("UNKNOWN_PROFILE")
    started = [item for item in revisions if item.pricing.revision.effective_from <= at]
    return started[-1] if started else revisions[0]


def resolve_reviewed_profile(destination: Destination, pricing: Pricing) -> ReviewedLiveProfile:
    """Verify that the destination and pricing exactly match a reviewed Standard-tier profile."""
    for revisions in PROFILE_REVISIONS.values():
        for profile in revisions:
            if profile.destination == destination and profile.pricing == pricing:
                return profile
    raise GatewayError("UNKNOWN_PRICING")


LocalChatProfileKey = Literal[
    "ollama-qwen2.5-1.5b-instruct-q4_K_M",
    "ollama-qwen2.5-3b-instruct-q4_K_M",
]
QUALIFIED_LOCAL_CHAT_KEYS: tuple[LocalChatProfileKey, ...] = (
    "ollama-qwen2.5-1.5b-instruct-q4_K_M",
    "ollama-qwen2.5-3b-instruct-q4_K_M",
)


class ReviewedLocalProfile(Contract):
    """Enrolled CPU-first local Ollama GGUF artifact and runtime bounds."""

    key: LocalChatProfileKey
    destination: Destination
    profile: LocalProfile
    label: str
    quantization: str
    manifest_digest: str


def _build_local_profile(
    *,
    key: LocalChatProfileKey,
    model: str,
    label: str,
    quantization: str,
    manifest_digest: str,
    artifact_sha256: str,
    memory_mib: int = 4096,
    timeout_seconds: int = 120,
) -> ReviewedLocalProfile:
    return ReviewedLocalProfile(
        key=key,
        destination=Destination(provider="ollama", model=model),
        profile=LocalProfile(
            model=model,
            artifact_sha256=artifact_sha256,
            context_tokens=4096,
            input_tokens=3584,
            output_tokens=512,
            queue_capacity=1,
            cpu_threads=4,
            memory_mib=memory_mib,
            timeout_seconds=timeout_seconds,
        ),
        label=label,
        quantization=quantization,
        manifest_digest=manifest_digest,
    )


QUALIFIED_LOCAL_CHAT_PROFILES: dict[str, ReviewedLocalProfile] = {
    "ollama-qwen2.5-1.5b-instruct-q4_K_M": _build_local_profile(
        key="ollama-qwen2.5-1.5b-instruct-q4_K_M",
        model="qwen2.5:1.5b-instruct-q4_K_M",
        label="Ollama · Qwen 2.5 1.5B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b",
        artifact_sha256="183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4",
    ),
    "ollama-qwen2.5-3b-instruct-q4_K_M": _build_local_profile(
        key="ollama-qwen2.5-3b-instruct-q4_K_M",
        model="qwen2.5:3b-instruct-q4_K_M",
        label="Ollama · Qwen 2.5 3B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b",
        artifact_sha256="5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6",
    ),
}


def is_local_chat_profile(key: str | None) -> bool:
    """Return True when the profile key refers to an enrolled local Ollama profile."""
    return key in QUALIFIED_LOCAL_CHAT_PROFILES


def get_local_chat_profile(key: str) -> ReviewedLocalProfile:
    """Look up an explicitly enrolled local Ollama profile by its exact key."""
    profile = QUALIFIED_LOCAL_CHAT_PROFILES.get(key)
    if profile is None:
        raise GatewayError("UNKNOWN_PROFILE")
    return profile


DirectChatProfileKey = Literal[
    "direct-qwen2.5-1.5b-instruct-q4_K_M",
    "direct-qwen2.5-0.5b-instruct-q4_K_M",
    "direct-qwen3-0.6b-q4_K_M",
    "direct-gemma3-1b-it-q4_K_M",
    "direct-qwen2.5-3b-instruct-q4_K_M",
]
DIRECT_EVAL_PROFILE_KEYS: tuple[DirectChatProfileKey, ...] = (
    "direct-qwen2.5-1.5b-instruct-q4_K_M",
    "direct-qwen2.5-0.5b-instruct-q4_K_M",
    "direct-qwen3-0.6b-q4_K_M",
    "direct-gemma3-1b-it-q4_K_M",
    "direct-qwen2.5-3b-instruct-q4_K_M",
)
RECOMMENDED_DIRECT_SHORTLIST: tuple[str, ...] = (
    "qwen3:0.6b-q4_K_M",
    "qwen2.5:1.5b-instruct-q4_K_M",
)
RECOMMENDED_DIRECT_CPU_THREADS = 2


class ReviewedDirectProfile(Contract):
    """Controlled direct llama.cpp GGUF artifact and evaluation bounds."""

    key: DirectChatProfileKey
    destination: Destination
    profile: LocalProfile
    label: str
    quantization: str
    manifest_digest: str
    architecture: str
    thinking: bool = False
    evaluation_only: Literal[True] = True


def _build_direct_profile(
    *,
    key: DirectChatProfileKey,
    model: str,
    label: str,
    quantization: str,
    manifest_digest: str,
    artifact_sha256: str,
    architecture: str,
    thinking: bool = False,
    memory_mib: int = 4096,
    timeout_seconds: int = 90,
) -> ReviewedDirectProfile:
    return ReviewedDirectProfile(
        key=key,
        destination=Destination(provider="direct", model=model),
        profile=LocalProfile(
            model=model,
            artifact_sha256=artifact_sha256,
            context_tokens=2048,
            input_tokens=1792,
            output_tokens=256,
            queue_capacity=1,
            cpu_threads=2,
            memory_mib=memory_mib,
            timeout_seconds=timeout_seconds,
        ),
        label=label,
        quantization=quantization,
        manifest_digest=manifest_digest,
        architecture=architecture,
        thinking=thinking,
    )


DIRECT_EVAL_PROFILES: dict[str, ReviewedDirectProfile] = {
    "direct-qwen2.5-1.5b-instruct-q4_K_M": _build_direct_profile(
        key="direct-qwen2.5-1.5b-instruct-q4_K_M",
        model="qwen2.5:1.5b-instruct-q4_K_M",
        label="Direct LPAC · Qwen 2.5 1.5B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b",
        artifact_sha256="183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4",
        architecture="qwen2",
        timeout_seconds=90,
    ),
    "direct-qwen2.5-0.5b-instruct-q4_K_M": _build_direct_profile(
        key="direct-qwen2.5-0.5b-instruct-q4_K_M",
        model="qwen2.5:0.5b-instruct-q4_K_M",
        label="Direct LPAC · Qwen 2.5 0.5B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67",
        artifact_sha256="c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515",
        architecture="qwen2",
        timeout_seconds=60,
    ),
    "direct-qwen3-0.6b-q4_K_M": _build_direct_profile(
        key="direct-qwen3-0.6b-q4_K_M",
        model="qwen3:0.6b-q4_K_M",
        label="Direct LPAC · Qwen 3 0.6B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435",
        artifact_sha256="7f4030143c1c477224c5434f8272c662a8b042079a0a584f0a27a1684fe2e1fa",
        architecture="qwen3",
        thinking=True,
        timeout_seconds=60,
    ),
    "direct-gemma3-1b-it-q4_K_M": _build_direct_profile(
        key="direct-gemma3-1b-it-q4_K_M",
        model="gemma3:1b-it-q4_K_M",
        label="Direct LPAC · Gemma 3 1B IT (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="97558784bdc9175075a72655bf360b15da17df6b3b9e5182af9f8c0c8e58ba7c",
        artifact_sha256="2f8c3d137f2496dcb4019e17a50f2974b89c1be1a742db3c80cc86f91cafeeef",
        architecture="gemma3",
        timeout_seconds=90,
    ),
    "direct-qwen2.5-3b-instruct-q4_K_M": _build_direct_profile(
        key="direct-qwen2.5-3b-instruct-q4_K_M",
        model="qwen2.5:3b-instruct-q4_K_M",
        label="Direct LPAC · Qwen 2.5 3B (Q4_K_M)",
        quantization="Q4_K_M",
        manifest_digest="357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b",
        artifact_sha256="5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6",
        architecture="qwen2",
        timeout_seconds=120,
    ),
}


def is_direct_chat_profile(key: str | None) -> bool:
    """Return True when the profile key refers to a controlled direct LPAC profile."""
    return key in DIRECT_EVAL_PROFILES


def get_direct_chat_profile(key: str) -> ReviewedDirectProfile:
    """Look up a controlled direct LPAC profile by its exact key."""
    profile = DIRECT_EVAL_PROFILES.get(key)
    if profile is None:
        raise GatewayError("UNKNOWN_PROFILE")
    return profile
