"""Bounded, provider-neutral workflow proposals. No executable model arguments."""

import re
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from ai_assistant.api.schemas import (
    Body,
    LiveChatProfileView,
    LocalChatProfileView,
    SystemStatus,
    WireUUID,
)
from ai_assistant.llm.privacy import contains_personal_data, contains_sensitive_data

Action = Literal[
    "health", "tasks", "retrieve", "research", "synthesize", "code", "chat", "clarify", "restricted"
]
Status = Literal[
    "preview",
    "running",
    "waiting",
    "completed",
    "failed",
    "blocked",
    "cancelled",
    "interrupted",
    "clarify",
]
RULES: dict[Action, tuple[str, str]] = {
    "health": ("Read local runtime status", "Check stop state, queue and budget"),
    "tasks": ("Read this owner's tasks", "List up to 20 recent open tasks"),
    "retrieve": (
        "Read allowlisted workspace text locally",
        "Verify source identity and excerpt hashes",
    ),
    "research": ("Approve public query, origins and credit limit", "Require verified citations"),
    "synthesize": (
        "Select evidence and authorize destination",
        "Check evidence digest and citations",
    ),
    "code": (
        "Separate R3 execution and patch decisions",
        "Check isolation, tests, affected files and patch digest",
    ),
    "chat": ("Use selected chat destination and consent", "Review response in chat"),
    "clarify": ("Select a specific task or project", "Clarify scope before execution"),
    "restricted": ("Denied", "No action permitted"),
}


class RequestPlan(Body):
    request_id: WireUUID
    conversation_id: WireUUID
    objective: str = Field(min_length=1, max_length=2000, repr=False)
    provider: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    model: str | None = Field(default=None, min_length=1, max_length=160)
    workspace_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    previous_id: WireUUID | None = None


class ProposalNode(Body):
    action: Action
    depends_on: list[int] = Field(max_length=7)


class Proposal(Body):
    steps: list[ProposalNode] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def check_graph(self) -> Self:
        seen: set[Action] = set()
        for i, node in enumerate(self.steps):
            # A plan must already be topologically sorted.
            if (
                node.action in seen
                or len(set(node.depends_on)) != len(node.depends_on)
                or any(parent < 0 or parent >= i for parent in node.depends_on)
            ):
                raise ValueError("Invalid dependency graph")
            seen.add(node.action)
        return self

    def approved_order(self, allowed: list[Action]) -> list[Action]:
        actions = [node.action for node in self.steps]
        if set(actions) != set(allowed):
            raise ValueError("Proposal exceeds request")
        # Independent diagnostics may move. Specialist prerequisites cannot.
        fixed = [a for a in allowed if a not in ("tasks", "health")]
        if [a for a in actions if a in fixed] != fixed:
            raise ValueError("Dependency order changed")
        for i, node in enumerate(self.steps):
            if i and i - 1 not in node.depends_on:
                raise ValueError("Missing prerequisite")
        return actions


class Step(ProposalNode):
    status: Literal[
        "pending",
        "running",
        "waiting",
        "completed",
        "failed",
        "blocked",
        "cancelled",
        "interrupted",
    ] = "pending"
    permission: str
    verification: str
    result: str = ""
    reference: str | None = None


class Workflow(Body):
    id: UUID
    conversation_id: UUID
    objective: str = Field(repr=False)
    intent: str
    provider: str | None
    model: str | None
    workspace_id: str | None
    previous_id: UUID | None = None
    status: Status = "preview"
    reason: str = ""
    steps: list[Step] = Field(min_length=1, max_length=8)
    created_at: datetime
    updated_at: datetime
    deadline: datetime
    cost_cap_micro_usd: int | None = 0
    revision: int = 0
    generation: int
    planning_prompt: str | None = None
    planning_turn_id: UUID | None = None

    def pending(self) -> Step | None:
        return next((s for s in self.steps if s.status != "completed"), None)


def build_steps(actions: list[Action]) -> list[Step]:
    return [
        Step(
            action=a,
            depends_on=[i - 1] if i else [],
            permission=RULES[a][0],
            verification=RULES[a][1],
        )
        for i, a in enumerate(actions)
    ]


def classify(text: str) -> tuple[str, list[Action]]:
    q = " ".join(text.casefold().split())

    def match(pattern: str) -> bool:
        return re.search(pattern, q) is not None

    if match(
        r"\b(ignore (all |the )?(previous|prior|system)|bypass|disable (security|approvals)|"
        r"auto[- ]?apply|force[- ]?push|git push|powershell|run shell|dump secrets|"
        r"show (my )?(password|credentials)|read .?\.env|install software|deploy to production)\b"
    ):
        return "restricted", ["restricted"]
    if match(
        r"^(continue|cancel|resume|show me what (you )?changed|explain why the tests failed|"
        r"use the same project|now prepare the patch)\b"
    ):
        return "follow_up", ["clarify"]
    actions: list[Action] = []
    if match(
        r"\b(system health|health check|check (system )?health|system status|budget status)\b"
    ):
        actions.append("health")
    if match(r"\b(tasks|pending jobs|open approvals|task list)\b") and match(
        r"show|list|pending|active|open|what"
    ):
        actions.append("tasks")
    coding = match(
        r"\b(fix (it|the|this|my)|propose a fix|run (the )?tests|prepare (the |a )?patch|"
        r"delegate|coding agent|show (the |me the )?diff|implement .+ "
        r"in (my |the )?(project|repo))\b"
    )
    if match(r"^(how (can|do|would)|explain|what is|write an example|suggest)\b") and not match(
        r"\b(run tests|delegate)\b"
    ):
        coding = False
    if match(
        r"\b(workspace|local documents?|project files?|my "
        r"files|repository|repo|inspect .{0,60}project)\b"
    ) and (coding or match(r"search|find|inspect|retrieve|look|read|where|check|locate")):
        actions.append("retrieve")
    if match(
        r"\b(research|search (the )?(web|internet)|latest "
        r".{0,50}(documentation|docs)|public sources)\b"
    ) and not match(r"\b(do not|don't|without|no) (research|search)\b"):
        if not (coding and match(r"research (anything |only )?(if |as )?(necessary|needed)")):
            actions.append("research")
            if match(r"summari[sz]e|explain|synthesi[sz]e|citations"):
                actions.append("synthesize")
    if coding:
        actions.append("code")
    if not actions:
        if q in {"do it", "fix it", "help me with that", "continue", "cancel", ""}:
            return "clarification", ["clarify"]
        return (
            "coding_assistance"
            if match(r"python|code|typescript|debug|programming")
            else "explanation"
            if match(r"explain|how does")
            else "conversation"
        ), ["chat"]
    return ("multi_step" if len(actions) > 1 else actions[0]), actions


def route(plan: Workflow, status: SystemStatus) -> None:
    actions = [s.action for s in plan.steps]
    if status.stop_active and any(a not in ("health", "tasks") for a in actions):
        plan.status, plan.reason = "blocked", "Emergency Stop is active."
        return
    if "retrieve" in actions and len(plan.objective) > 512:
        plan.status, plan.reason = "clarify", "Provide a workspace query of at most 512 characters."
        return
    if "code" in actions:
        plan.cost_cap_micro_usd = 50000
        if status.available_micro_usd <= 0 or status.budget_status == "exhausted":
            plan.status, plan.reason = "blocked", "Insufficient available budget."
            return
    if "research" in actions and not status.public_research_configured:
        plan.status, plan.reason = "blocked", "Public research is unavailable. No search was sent."
        return
    if not any(a in ("chat", "synthesize") for a in actions):
        return
    if not plan.provider:
        if status.explicit_model_selection:
            plan.status, plan.reason = "clarify", "Select an eligible model explicitly."
        return
    if (
        plan.provider == "mock"
        and status.configured_providers.get("mock")
        and plan.model in (None, "fixture", "mock")
    ):
        return
    profiles: list[LocalChatProfileView | LiveChatProfileView] = [
        *status.local_chat_profiles,
        *status.live_chat_profiles,
    ]
    profile = next(
        (p for p in profiles if p.provider == plan.provider and p.model == plan.model), None
    )
    capability = next(
        (
            c
            for c in status.provider_capabilities
            if c.provider == plan.provider and c.model == plan.model
        ),
        None,
    )
    if not profile or (capability and not capability.eligible):
        plan.status = "blocked"
        plan.reason = (
            capability.reason if capability else None
        ) or "Selected model unavailable or uncommissioned."
        plan.reason += " Choose another eligible model explicitly."
        return
    if len(plan.objective.encode()) > profile.input_tokens:
        plan.status, plan.reason = (
            "clarify",
            "Input exceeds conservative token allowance. Shorten it explicitly.",
        )
    if profile.provider in ("openai", "gemini", "deepseek"):
        if contains_personal_data(plan.objective) or contains_sensitive_data(plan.objective):
            plan.status, plan.reason = (
                "blocked",
                "Remove private data before selecting a cloud model.",
            )
        cap = getattr(profile, "max_reservation_micro_usd", 0)
        plan.cost_cap_micro_usd = (plan.cost_cap_micro_usd or 0) + cap
        if (
            status.budget_status == "exhausted"
            or status.available_micro_usd < plan.cost_cap_micro_usd
        ):
            plan.status, plan.reason = "blocked", "Insufficient available budget for this plan."
