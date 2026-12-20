"""Deterministic selection of proposals. Dispatch authority stays with the shared gate."""

from dataclasses import dataclass
from typing import Literal

from ai_assistant.config import LocalProfile
from ai_assistant.llm.contracts import Destination, ModelRequest, ToolProposal


@dataclass(frozen=True)
class LocalEvidence:
    profile: LocalProfile
    local_net_01: bool
    local_net_02: bool
    hw_01: bool
    current_inventory: bool
    resource_limits_verified: bool

    def eligible(self, destination: Destination, profile: LocalProfile) -> bool:
        return (
            destination.provider == "ollama"
            and destination.model == profile.model
            and self.profile == profile
            and self.local_net_01
            and self.local_net_02
            and self.hw_01
            and self.current_inventory
            and self.resource_limits_verified
        )


@dataclass(frozen=True)
class Candidate:
    destination: Destination
    enabled: bool
    tools: bool
    structured: bool
    local_evidence: LocalEvidence | None = None
    local_profile: LocalProfile | None = None
    direct_verified: bool = False

    def eligible(self, request: ModelRequest) -> bool:
        if (
            not self.enabled
            or (request.tools and not self.tools)
            or (request.output and not self.structured)
        ):
            return False
        if self.destination.provider == "ollama":
            return (
                self.local_evidence is not None
                and self.local_profile is not None
                and self.local_evidence.eligible(self.destination, self.local_profile)
            )
        if self.destination.provider == "direct":
            return self.direct_verified and not (
                request.tools or request.output or request.continuation
            )
        return True


@dataclass(frozen=True)
class Route:
    kind: Literal["skill", "model", "clarify", "unavailable"]
    skill: ToolProposal | None = None
    model: Destination | None = None


def route(
    request: ModelRequest,
    *,
    exact_skills: tuple[ToolProposal, ...] = (),
    local: Candidate | None = None,
    cloud: Candidate | None = None,
    authorized_cloud: Destination | None = None,
    needs_clarification: bool = False,
    selected: Destination | None = None,
) -> Route:
    if needs_clarification or len(exact_skills) > 1:
        return Route("clarify")
    if exact_skills:
        return Route("skill", skill=exact_skills[0])
    if (
        local
        and local.destination.provider in {"mock", "ollama", "direct"}
        and (selected is None or selected == local.destination)
        and local.eligible(request)
    ):
        return Route("model", model=local.destination)
    if (
        cloud
        and cloud.destination.provider in {"openai", "gemini", "deepseek"}
        and cloud.destination == authorized_cloud
        and (selected is None or selected == cloud.destination)
        and cloud.eligible(request)
    ):
        return Route("model", model=cloud.destination)
    return Route("unavailable")
