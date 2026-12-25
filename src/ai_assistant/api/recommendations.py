"""Explainable destination advice. Detection and ranking never select, commission or execute."""

import json
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

from ai_assistant.api.plan_contract import prompt
from ai_assistant.api.planning import CODE_CAP_MICRO_USD, Workflow
from ai_assistant.api.schemas import CodingAgentsResponse, SystemStatus
from ai_assistant.llm.privacy import contains_personal_data
from ai_assistant.llm.profiles import (
    QUALIFIED_LIVE_CHAT_KEYS,
    get_direct_chat_profile,
    get_live_chat_profile,
    get_local_chat_profile,
    is_direct_chat_profile,
)


class Recommendation(BaseModel):
    target: Literal["planning", "synthesize", "research", "code"]
    kind: Literal["cloud_model", "local_model", "search", "specialist", "fixture"]
    provider: str
    model: str | None = None
    profile_key: str | None = None
    label: str
    state: str
    eligible: bool
    recommended: bool = False
    max_cost_micro_usd: int = 0
    input_limit_bytes: int | None = None
    reasons: list[str] = Field(default_factory=list)


def recommend(
    plan: Workflow,
    status: SystemStatus,
    agents: Callable[[], CodingAgentsResponse],
    memory_mib: Callable[[], tuple[int, int]],
    wire_limit: Callable[[str], int],
) -> list[Recommendation]:
    result: list[Recommendation] = []
    actions = {s.action for s in plan.steps}
    if plan.planning is not None:
        size = len(json.dumps(prompt(plan), ensure_ascii=False).encode()) + 200
        result += _models("planning", plan, status, memory_mib, wire_limit, size)
    if "synthesize" in actions:
        result += _models("synthesize", plan, status, memory_mib, wire_limit, 0)
    if "research" in actions:
        ready = status.public_research_configured
        result.append(
            Recommendation(
                target="research",
                kind="search",
                provider="tavily",
                label="Tavily free tier",
                state="configured" if ready else "blocked",
                eligible=ready,
                recommended=ready,
                reasons=[
                    "One free credit, no monetary spend. The query leaves this computer."
                    if ready
                    else "Public research is not configured in this runtime."
                ],
            )
        )
    if "code" in actions:
        result += _specialists(status, agents())
    return result


def _models(
    target: Literal["planning", "synthesize"],
    plan: Workflow,
    status: SystemStatus,
    memory_mib: Callable[[], tuple[int, int]],
    wire_limit: Callable[[str], int],
    size: int,
) -> list[Recommendation]:
    private = contains_personal_data(plan.objective)
    live = {p.profile_key: p for p in status.live_chat_profiles}
    local = {p.profile_key: p for p in status.local_chat_profiles}
    ranked: list[tuple[tuple[int, ...], Recommendation]] = []
    for capability in status.provider_capabilities:
        reasons: list[str] = []
        key = capability.profile_key
        eligible = capability.eligible
        if key in QUALIFIED_LIVE_CHAT_KEYS:
            profile = live.get(key)  # type: ignore[call-overload]
            limit = wire_limit(key)
            cost = profile.max_reservation_micro_usd if profile else 0
            model = get_live_chat_profile(key).destination.model  # type: ignore[arg-type]
            if not capability.eligible or profile is None:
                eligible = False
                reasons.append("Not configured or not enabled in this runtime mode.")
            else:
                reasons.append(f"Verified tariff. At most ${cost / 1_000_000:.6f} per request.")
                if private:
                    eligible = False
                    reasons.append("Personal data detected. It cannot be sent to a cloud model.")
                if size > limit:
                    eligible = False
                    reasons.append(f"Request is larger than the {limit:,}-byte input limit.")
                if status.budget_status == "exhausted" or status.available_micro_usd < cost:
                    eligible = False
                    reasons.append("Not enough budget remains this month.")
                reasons.append("Content leaves this computer after your confirmation.")
            entry = Recommendation(
                target=target,
                kind="cloud_model",
                provider=capability.provider,
                model=model,
                profile_key=key,
                label=profile.label if profile else f"{capability.provider} · {model}",
                state=capability.state,
                eligible=eligible,
                max_cost_micro_usd=cost,
                input_limit_bytes=limit,
                reasons=reasons,
            )
            ranked.append(((not eligible, 1, 0, cost), entry))
            continue
        view = local.get(key)  # type: ignore[call-overload]
        reviewed = (
            get_direct_chat_profile(key)
            if is_direct_chat_profile(key)
            else get_local_chat_profile(key)  # type: ignore[arg-type]
        ).profile
        if view is None:
            eligible = False
            reasons.append(
                "Detected but not commissioned on this computer."
                if capability.state == "detected"
                else "Not commissioned on this computer."
            )
        else:
            reasons.append("Runs on this computer. No content leaves it and there is no charge.")
            _, free = memory_mib()
            if free and free < reviewed.memory_mib:
                eligible = False
                reasons.append(
                    f"Needs {reviewed.memory_mib:,} MiB of memory. {free:,} MiB is available now."
                )
            if view.evaluation_only:
                reasons.append("Evaluation only. Structured output quality is not verified.")
        entry = Recommendation(
            target=target,
            kind="local_model",
            provider=capability.provider,
            model=capability.model,
            profile_key=key,
            label=view.label if view else f"{capability.provider} · {capability.model}",
            state=capability.state,
            eligible=eligible,
            reasons=reasons,
        )
        # Private requests prefer local. Otherwise unverified structured output ranks lower.
        weak = bool(view and view.evaluation_only)
        ranked.append(((not eligible, 0 if private or not weak else 2, 0, 0), entry))
    if status.configured_providers.get("mock"):
        usable = target == "synthesize"
        ranked.append(
            (
                (not usable, 3, 0, 0),
                Recommendation(
                    target=target,
                    kind="fixture",
                    provider="mock",
                    model="fixture",
                    profile_key="mock",
                    label="Offline fixture",
                    state="fixture",
                    eligible=usable,
                    reasons=[
                        "Fixed offline text for testing. It is not a language model."
                        if usable
                        else "The offline fixture cannot plan. Start a cloud or local mode."
                    ],
                ),
            )
        )
    ranked.sort(key=lambda pair: pair[0])
    entries = [entry for _, entry in ranked]
    if entries and entries[0].eligible:
        entries[0].recommended = True
    return entries


def _specialists(status: SystemStatus, response: CodingAgentsResponse) -> list[Recommendation]:
    result = []
    affordable = status.available_micro_usd >= CODE_CAP_MICRO_USD
    for agent in response.agents:
        eligible = agent.execution_permitted and affordable
        result.append(
            Recommendation(
                target="code",
                kind="specialist",
                provider=agent.agent_id,
                label=agent.display_name,
                state=agent.capability_state,
                eligible=eligible,
                max_cost_micro_usd=CODE_CAP_MICRO_USD if agent.execution_permitted else 0,
                reasons=[
                    "Commissioned here. Edits only a disposable copy after your approval."
                    if agent.execution_permitted
                    else agent.blocked_reason
                ]
                + ([] if affordable else ["Not enough budget remains this month."]),
            )
        )
    result.sort(key=lambda r: not r.eligible)
    if result and result[0].eligible:
        result[0].recommended = True
    return result
