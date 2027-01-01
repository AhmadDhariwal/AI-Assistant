"""Strict contract for model-proposed and owner-edited plans. A proposal is never authority."""

import json
import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_assistant.api.planning import INSTRUCTION_LIMIT, LOCAL, RULES, Action, Step, Workflow
from ai_assistant.api.schemas import Body
from ai_assistant.llm.privacy import (
    contains_credential,
    contains_personal_data,
    contains_sensitive_data,
)

PLANNING_MARKER = "[Workflow planning request]"
MAX_STEPS = 6
MAX_MINUTES = 20
Capability = Literal["health", "tasks", "retrieve", "research", "synthesize", "code"]
Specialist = Literal["local", "tavily", "model", "codex"]
SPECIALIST: dict[str, Specialist] = {
    "health": "local",
    "tasks": "local",
    "retrieve": "local",
    "research": "tavily",
    "synthesize": "model",
    "code": "codex",
}
_COMMAND = re.compile(
    r"`|\$\(|&&|\|\||[|<>]\s*\w+\.\w+|\b(powershell|cmd(\.exe)?\s*/c|bash|sudo|curl|wget|"
    r"rm\s+-|del\s+/|pip install|npm (install|run)|git (push|commit|reset)|invoke-\w+|"
    r"python\s+-|eval\(|exec\()",
    re.IGNORECASE,
)
_CLAIMED_EVIDENCE = re.compile(
    r"https?://|\b[a-f0-9]{32,}\b|\[?\bsrc-\d+\b|\[\d+\]|\b(sha-?256|verified|confirmed) "
    r"(digest|hash|evidence|result)\b",
    re.IGNORECASE,
)
_ESCAPE = re.compile(r"\.\.[/\\]|\b[A-Za-z]:[/\\]|(^|\s)[/\\]{1,2}\w|\.env\b|\.git\b")


class PlanRejected(ValueError):
    """Safe, fixed explanation. Rejected model text is never echoed."""


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class ProposedStep(Contract):
    action: Capability
    purpose: str = Field(min_length=1, max_length=200)
    instruction: str = Field(default="", max_length=1200)
    depends_on: list[int] = Field(default_factory=list, max_length=MAX_STEPS)
    evidence: list[Literal["workspace", "public", "none"]] = Field(
        default_factory=list, max_length=3
    )
    specialist: Specialist | None = None
    verification: str = Field(min_length=1, max_length=200)
    cost_micro_usd: int = Field(default=0, ge=0)


class ProposedPlan(Contract):
    """Everything a model may say. Permission and limits are derived, not accepted."""

    objective: str = Field(min_length=1, max_length=400)
    intent: str = Field(min_length=1, max_length=60, pattern=r"^[a-z][a-z_ ]*$")
    capabilities: list[Capability] = Field(min_length=1, max_length=MAX_STEPS)
    workspace_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    deadline_minutes: int = Field(default=MAX_MINUTES, ge=1)
    steps: list[ProposedStep] = Field(min_length=1)


class EditedStep(Body):
    action: Capability
    instruction: str = Field(default="", max_length=1200, repr=False)
    depends_on: list[int] = Field(default_factory=list, max_length=MAX_STEPS)


class EditPlan(Body):
    revision: int = Field(ge=0)
    steps: list[EditedStep] = Field(min_length=1, max_length=MAX_STEPS)
    provider: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    model: str | None = Field(default=None, min_length=1, max_length=160)


def _example(allowed: Sequence[str]) -> str:
    """Return a minimal valid JSON example restricted strictly to allowed capabilities."""
    picked: list[dict[str, object]] = []
    if "retrieve" in allowed:
        picked.append(
            {
                "action": "retrieve",
                "purpose": "Inspect files",
                "instruction": "auth module",
                "depends_on": [],
                "evidence": ["workspace"],
                "verification": "Review",
            }
        )
    elif allowed:
        first = allowed[0]
        ev = ["public"] if first == "research" else ["none"]
        inst = "auth topic" if first in INSTRUCTION_LIMIT else ""
        picked.append(
            {
                "action": first,
                "purpose": "First step",
                "instruction": inst,
                "depends_on": [],
                "evidence": ev,
                "verification": "Review",
            }
        )
    if "research" in allowed and all(s["action"] != "research" for s in picked):
        picked.append(
            {
                "action": "research",
                "purpose": "Check docs",
                "instruction": "auth guidance",
                "depends_on": [],
                "evidence": ["public"],
                "verification": "Check sources",
            }
        )
    if not picked:
        return "{}"
    return json.dumps(
        {
            "objective": "Review auth",
            "intent": "multi_step",
            "capabilities": list(dict.fromkeys(str(s["action"]) for s in picked)),
            "steps": picked,
        },
        separators=(",", ":"),
    )


def prompt(plan: Workflow) -> str:
    """Compact on purpose: the smallest reviewed profile accepts 1,792 wire bytes."""
    allowed = [a for a in plan.allowed if a in SPECIALIST]
    example = _example(allowed)
    code = "code is last, depends on all research/synthesize; " if "code" in allowed else ""
    return (
        f"{PLANNING_MARKER} Reply ONLY with one JSON object, no prose. "
        "Required: objective, intent (lowercase [a-z_ ], max 60 chars), "
        "capabilities (JSON array: exactly the actions used), steps (1-6). "
        "Optional: deadline_minutes (1-20). "
        "Step: action, purpose, instruction (search terms, question or code change), "
        "depends_on (0-based earlier step ints; [] for health/tasks/retrieve), "
        'evidence (JSON array of "workspace","public","none"; only what it or its '
        "dependencies collect), verification. "
        f"Allowed: {', '.join(allowed)}. "
        "Rules: max 3 retrieve, 1 of each other; synthesize depends on retrieve/research; "
        f"{code}no commands/URLs/paths/hashes/claimed results; no other keys. "
        f"Example: {example}\nObjective: " + " ".join(plan.objective.split())
    )


def _graph(
    nodes: Sequence[ProposedStep | EditedStep], allowed: Sequence[Action]
) -> list[tuple[int, list[int]]]:
    """Return (original index, remapped parents), local reads first."""
    if len(nodes) > MAX_STEPS:
        raise PlanRejected(f"The plan exceeds {MAX_STEPS} steps.")
    for i, node in enumerate(nodes):
        if node.action not in allowed:
            raise PlanRejected(f"The plan uses {node.action}, which this request does not allow.")
        if len(set(node.depends_on)) != len(node.depends_on) or any(
            not 0 <= parent < i for parent in node.depends_on
        ):
            raise PlanRejected("The plan has a cyclic, repeated or unknown dependency.")
        if node.action in LOCAL and node.depends_on:
            raise PlanRejected("Local inspection steps cannot depend on other steps.")
        limit = INSTRUCTION_LIMIT.get(node.action, 0)
        if len(node.instruction) > limit and limit:
            raise PlanRejected(f"The {node.action} instruction exceeds {limit} characters.")
        if limit and not node.instruction.strip():
            raise PlanRejected(f"The {node.action} step needs an instruction.")
    actions = [node.action for node in nodes]
    for action in set(actions):
        if actions.count(action) > (3 if action == "retrieve" else 1):
            raise PlanRejected(f"The plan repeats {action} too often.")
    if "code" in actions and actions[-1] != "code":
        raise PlanRejected("The coding step must be last.")
    for i, node in enumerate(nodes):
        if node.action == "synthesize" and not any(
            nodes[p].action in ("retrieve", "research") for p in node.depends_on
        ):
            raise PlanRejected("Synthesis needs a workspace or research prerequisite.")
        if node.action == "code":
            missing = {
                j for j, other in enumerate(nodes[:i]) if other.action in ("research", "synthesize")
            } - set(node.depends_on)
            if missing:
                raise PlanRejected("The coding step must depend on the evidence it follows.")
    order = [i for i, n in enumerate(nodes) if n.action in LOCAL]
    order += [i for i, n in enumerate(nodes) if n.action not in LOCAL]
    position = {old: new for new, old in enumerate(order)}
    return [(old, sorted(position[p] for p in nodes[old].depends_on)) for old in order]


def _private(action: str, text: str) -> None:
    if contains_credential(text) or contains_sensitive_data(text) or "\x00" in text:
        raise PlanRejected("The plan contains restricted data.")
    if action in ("research", "synthesize") and contains_personal_data(text):
        raise PlanRejected("Remove personal data from steps that can leave this computer.")


def parse(raw: str) -> ProposedPlan:
    text = raw.strip()
    if fenced := re.fullmatch(r"```(?:json)?\s*\n(.*)\n```", text, re.DOTALL):
        text = fenced.group(1)
    if len(text) > 8192:
        raise PlanRejected("The model reply is too large.")

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        if len({key for key, _ in pairs}) != len(pairs):
            raise PlanRejected("The model reply repeats a field.")
        return dict(pairs)

    try:
        json.loads(text, object_pairs_hook=unique)
    except PlanRejected:
        raise
    except (ValueError, RecursionError):
        raise PlanRejected("The model reply is not one complete JSON object.") from None
    try:
        return ProposedPlan.model_validate_json(text)
    except ValidationError as error:
        places = sorted({".".join(str(p) for p in e["loc"][:3]) for e in error.errors()})
        known = [p for p in places if re.fullmatch(r"[a-z_]+(\.\d+(\.[a-z_]+)?)?", p)]
        raise PlanRejected(
            "The model reply does not match the plan contract. "
            f"Rejected fields: {', '.join(known[:4]) or 'unknown field'}."
        ) from None


def accept(
    raw: str, plan: Workflow, *, step_caps: dict[str, int], workspaces: set[str]
) -> list[Step]:
    """Validate every model claim against server-side facts, then rebuild trusted steps."""
    proposal = parse(raw)
    order = _graph(proposal.steps, plan.allowed)
    used = {s.action for s in proposal.steps}
    if set(proposal.capabilities) != used:
        raise PlanRejected("Declared capabilities do not match the proposed steps.")
    if proposal.workspace_id is not None and (
        proposal.workspace_id not in workspaces
        or (plan.workspace_id and proposal.workspace_id != plan.workspace_id)
    ):
        raise PlanRejected("The plan names an unavailable workspace.")
    if proposal.deadline_minutes > MAX_MINUTES:
        raise PlanRejected(f"The plan exceeds the {MAX_MINUTES}-minute limit.")
    for text in (proposal.objective, *(s.purpose for s in proposal.steps)):
        _model_text(text)
    for step in proposal.steps:
        for text in (step.instruction, step.verification):
            _model_text(text)
        _private(step.action, step.instruction)
        if step.specialist and step.specialist != SPECIALIST[step.action]:
            raise PlanRejected("The plan assigns a step to an unsupported specialist.")
        if step.cost_micro_usd > step_caps.get(step.action, 0):
            raise PlanRejected("The plan exceeds a step cost limit.")
        collected = {
            kind
            for kind, action in (("workspace", "retrieve"), ("public", "research"))
            if step.action == action or _has(proposal.steps, step.depends_on, action)
        }
        if not set(step.evidence) - {"none"} <= collected:
            raise PlanRejected("The plan relies on evidence that no prerequisite collects.")
    return [
        Step(
            action=proposal.steps[old].action,
            depends_on=parents,
            permission=RULES[proposal.steps[old].action][0],
            verification=(
                f"{RULES[proposal.steps[old].action][1]}. "
                f"Suggested check: {proposal.steps[old].verification.rstrip('.')}."
            ),
            purpose=proposal.steps[old].purpose,
            instruction=" ".join(proposal.steps[old].instruction.split())
            if proposal.steps[old].action in INSTRUCTION_LIMIT
            else "",
        )
        for old, parents in order
    ]


def _has(steps: Sequence[ProposedStep], parents: Sequence[int], action: str) -> bool:
    return any(
        steps[p].action == action or _has(steps, steps[p].depends_on, action) for p in parents
    )


def _model_text(text: str) -> None:
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in text) or _COMMAND.search(text):
        raise PlanRejected("The plan contains an executable command.")
    if _CLAIMED_EVIDENCE.search(text):
        raise PlanRejected("The plan claims evidence that was not collected.")
    if _ESCAPE.search(text):
        raise PlanRejected("The plan names a file location outside the reviewed scope.")


def edit(body: EditPlan, plan: Workflow) -> list[Step]:
    order = _graph(body.steps, plan.allowed)
    earlier = {s.action: s for s in plan.steps}
    result = []
    for old, parents in order:
        node = body.steps[old]
        _private(node.action, node.instruction)
        before = earlier.get(node.action)
        result.append(
            Step(
                action=node.action,
                depends_on=parents,
                permission=RULES[node.action][0],
                verification=before.verification if before else RULES[node.action][1],
                purpose=before.purpose if before else "",
                instruction=" ".join(node.instruction.split())
                if node.action in INSTRUCTION_LIMIT
                else "",
            )
        )
    return result
