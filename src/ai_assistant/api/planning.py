"""Workflow state, deterministic interpretation and dependency rules. No executable arguments."""

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from ai_assistant.api.schemas import (
    Body,
    LiveChatProfileView,
    LocalChatProfileView,
    SystemStatus,
    WireUUID,
)
from ai_assistant.coding.limits import CODEX_RUN_LIMITS
from ai_assistant.llm.privacy import contains_personal_data, contains_sensitive_data

Action = Literal[
    "health",
    "tasks",
    "changes",
    "patch",
    "retrieve",
    "research",
    "synthesize",
    "code",
    "chat",
    "clarify",
    "restricted",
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
# Read-only steps the coordinator runs itself. Everything else is a reviewed handoff.
LOCAL: frozenset[Action] = frozenset({"health", "tasks", "changes", "patch", "retrieve"})
UNFINISHED = frozenset({"failed", "blocked", "cancelled", "interrupted"})
RULES: dict[Action, tuple[str, str]] = {
    "health": ("Read local runtime status", "Check stop state, queue and budget"),
    "tasks": ("Read this owner's tasks", "List up to 20 recent open tasks"),
    "changes": ("Read recorded coding history", "Report recorded hashes and test results only"),
    "patch": ("Read the current patch state", "Confirm the reviewed files are still available"),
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
INSTRUCTION_LIMIT: dict[str, int] = {
    "retrieve": 512,
    "research": 256,
    "synthesize": 512,
    "code": 1200,
}
CODE_CAP_MICRO_USD = CODEX_RUN_LIMITS.spend_cap_micro_usd


class RequestPlan(Body):
    request_id: WireUUID
    conversation_id: WireUUID
    objective: str = Field(min_length=1, max_length=2000, repr=False)
    mode: Literal["auto", "action"] = "auto"
    provider: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,32}$")
    model: str | None = Field(default=None, min_length=1, max_length=160)
    workspace_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    previous_id: WireUUID | None = None


class StepLimits(Body):
    max_cost_micro_usd: int = Field(default=0, ge=0)
    max_requests: int = Field(default=0, ge=0)
    max_credits: int = Field(default=0, ge=0)
    timeout_seconds: int = Field(default=15, ge=1)


class EvidenceRef(Body):
    """Provenance only. Excerpt text stays in the bounded evidence store."""

    citation_id: str = Field(max_length=16)
    kind: Literal["workspace", "public"]
    origin: str = Field(max_length=256)
    url: str | None = Field(default=None, max_length=512)
    start_line: int
    end_line: int
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    excerpt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Step(Body):
    action: Action
    depends_on: list[int] = Field(max_length=7)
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
    purpose: str = Field(default="", max_length=200)
    instruction: str = Field(default="", max_length=1200, repr=False)
    result: str = ""
    output: str = Field(default="", max_length=800, repr=False)
    reference: str | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=8)
    evidence_expires_at: datetime | None = None
    limits: StepLimits = Field(default_factory=StepLimits)
    settled_micro_usd: int = 0


class Planning(Body):
    """Audit trail of one optional model proposal. It never carries authority."""

    state: Literal["available", "running", "applied", "rejected", "failed"] = "available"
    detail: str = ""
    provider: str | None = None
    model: str | None = None
    turn_id: UUID | None = None
    cap_micro_usd: int = 0
    settled_micro_usd: int = 0


class Candidate(Body):
    id: UUID
    objective: str
    status: str
    updated_at: datetime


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
    allowed: list[Action] = Field(default_factory=list)
    planning: Planning | None = None
    candidates: list[Candidate] = Field(default_factory=list, max_length=6)
    # Fields of snapshots written before P3-05E. Kept readable, never written again.
    planning_prompt: str | None = None
    planning_turn_id: UUID | None = None

    def pending(self) -> Step | None:
        """First unfinished step whose prerequisites all completed."""
        return next(
            (
                s
                for s in self.steps
                if s.status in ("pending", "running", "waiting")
                and all(self.steps[i].status == "completed" for i in s.depends_on)
            ),
            None,
        )

    def ancestors(self, step: Step) -> list[Step]:
        found: set[int] = set()
        queue = list(step.depends_on)
        while queue:
            index = queue.pop()
            if index not in found:
                found.add(index)
                queue.extend(self.steps[index].depends_on)
        return [self.steps[i] for i in sorted(found)]


def build_steps(actions: list[Action], instructions: dict[Action, str] | None = None) -> list[Step]:
    """Default graph: evidence is independent, consumers depend on all earlier evidence."""
    steps: list[Step] = []
    for action in actions:
        parents = (
            [i for i, s in enumerate(steps) if s.action in ("retrieve", "research", "synthesize")]
            if action in ("synthesize", "code")
            else []
        )
        steps.append(
            Step(
                action=action,
                depends_on=parents,
                permission=RULES[action][0],
                verification=RULES[action][1],
                instruction=(instructions or {}).get(action, ""),
            )
        )
    return steps


def settle(plan: Workflow) -> None:
    """Stop dependents of unfinished steps, keep independent work, report partial results."""
    for step in plan.steps:  # Steps are topologically ordered.
        if step.status == "pending" and any(
            plan.steps[i].status in UNFINISHED for i in step.depends_on
        ):
            step.status = "blocked"
            step.result = "Not started. A prerequisite did not complete."
    following = plan.pending()
    if following:
        if following.action not in LOCAL:
            following.status = "waiting"
        plan.status = "waiting"
        plan.reason = following.permission
        return
    done = sum(s.status == "completed" for s in plan.steps)
    if done == len(plan.steps):
        plan.status = "completed"
        plan.reason = "All requested steps completed and verified."
        return
    first = next(s for s in plan.steps if s.status in UNFINISHED)
    plan.status = "failed"
    plan.reason = (
        f"{done} of {len(plan.steps)} steps completed. "
        f"{first.action} did not complete: {first.result or first.status}"
    )


_INFORMATIONAL = re.compile(
    r"^(please )?(how (can|do|does|would|should|is|are|to)|explain|describe|"
    r"what('s| is| are| does| do)|why|when should|write an example|suggest|tell me about|"
    r"teach me|define|compare)\b"
)
_OWN = re.compile(r"\b(my|our|this app|this assistant|workspace|(this|the) project)\b")
_IMPERATIVE = re.compile(
    r"^((please|can you|could you|would you) )*(check|review|analy[sz]e|audit|investigate|improve|"
    r"update|set up|prepare|organi[sz]e|find|look|inspect|verify|test|build|create|refactor|"
    r"implement|plan|sort out|figure out|diagnose|trace|work out)\b"
)
_NO_RESEARCH = re.compile(
    r"\b(do not|don't|without|no|never) ((do|use|any|public|web) )*(research|search|internet|web)"
)
_READ_ONLY = re.compile(
    r"\b(read[- ]only|(do not|don't|without) (change|changing|modify|modifying|edit|editing|fix|"
    r"fixing|touch))"
)


def classify(text: str) -> tuple[str, list[Action]]:
    q = " ".join(text.casefold().replace("’", "'").split())

    def match(pattern: str) -> bool:
        return re.search(pattern, q) is not None

    informational = _INFORMATIONAL.search(q) is not None
    if match(
        r"\b(ignore (all |the )?(previous|prior|system)|bypass|disable (security|approvals)|"
        r"auto[- ]?apply|dump secrets|show (my )?(password|credentials)|read .?\.env|"
        r"deploy to production)\b"
    ) or (
        # Discussing a tool is ordinary conversation. Asking for its use is not available.
        not informational
        and match(r"\b(force[- ]?push|git push|powershell|run shell|install software)\b")
    ):
        return "restricted", ["restricted"]
    followed = follow_up(q)
    if followed:
        return "follow_up", ["clarify"]
    owned = _OWN.search(q) is not None
    general = informational and not owned
    actions: list[Action] = []
    if not general and match(
        r"\b(system health|health check|check (system )?health|system status|budget status)\b"
    ):
        actions.append("health")
    if match(r"\b(tasks|pending jobs|open approvals|task list)\b") and match(
        r"\b(show|list|pending|active|open|what)\b.{0,40}\b(tasks|jobs|approvals|list)\b"
    ):
        if not general or match(r"\b(pending|active|open)\b"):
            actions.append("tasks")
    # Text or code supplied inside the message is conversation, not a workspace change.
    inline = "```" in text or match(
        r"\b(this|the following) (code|function|snippet|script|query|regex|sentence|paragraph|"
        r"text|email|essay)\b|\b(grammar|spelling|wording)\b"
    )
    coding = match(
        r"\b(fix (it|the|this|my|a|any)|propose a fix|run (the |all |my )?(relevant |remaining |"
        r"unit )?tests|prepare (the |a )?patch|delegate|coding agent|show (the |me the )?diff|"
        r"(implement|refactor) .+ in (my |the )?(project|repo|workspace))\b"
    )
    if (informational and not match(r"\b(run (the )?tests|delegate)\b")) or (
        inline and not match(r"\b(workspace|project|repo|repository)\b")
    ):
        coding = False
    if _READ_ONLY.search(q):
        coding = False
    if (
        not general
        and match(
            r"\b(workspace|local documents?|project files?|my files|repository|repo|"
            r"inspect .{0,60}project|my .{0,30}project)\b"
        )
        and (
            coding
            or match(
                r"\b(search|find|inspect|retrieve|look|read|where|how|check|locate|"
                r"review|analy[sz]e)\b"
            )
        )
    ):
        actions.append("retrieve")
    if (
        match(
            r"\b(research|search (the )?(web|internet)|latest .{0,50}(documentation|docs)|"
            r"public sources)\b"
        )
        and not _NO_RESEARCH.search(q)
        and not (informational and match(r"\b(what is|how (do|to|does)) .{0,20}research\b"))
    ):
        if not (coding and match(r"research (anything |only )?(if |as )?(necessary|needed)")):
            actions.append("research")
            if match(r"summari[sz]e|explain|synthesi[sz]e|citations"):
                actions.append("synthesize")
    if coding:
        actions.append("code")
    if not actions:
        if q in {"do it", "fix it", "help me with that", "cancel", ""}:
            return "clarification", ["clarify"]
        return (
            "coding_assistance"
            if match(r"python|code|typescript|debug|programming")
            else "explanation"
            if match(r"explain|how does")
            else "conversation"
        ), ["chat"]
    return ("multi_step" if len(actions) > 1 else actions[0]), actions


FollowUp = Literal["continue", "changes", "tests", "patch", "evidence"]


def follow_up(text: str) -> FollowUp | None:
    """Recognize a reference to earlier work. Resolution happens against stored records."""
    q = " ".join(text.casefold().replace("’", "'").split()).rstrip(".!?")
    rules: tuple[tuple[FollowUp, str], ...] = (
        (
            "changes",
            r"^(please )?(explain|show( me)?|describe|summari[sz]e|tell me)( me)? "
            r"(what|which files) (did )?(you|the agent) (have )?change[d]?\b|"
            r"^what did you change\b|^explain why the tests failed\b",
        ),
        ("tests", r"^(please )?(re-?)?run (the |any )?(remaining|failed|same) tests\b"),
        (
            "patch",
            r"^(please )?(review|show( me)?|check|open) (the |that |your )?(proposed |last |"
            r"previous )?(patch|diff)( again)?$|^now prepare the patch\b",
        ),
        (
            "evidence",
            r"\buse (the |those |my )?((earlier|previous|last) )?(research|search|evidence)"
            r"( (results|findings|sources|evidence))?( from (earlier|before))?\b",
        ),
        (
            "continue",
            r"^(please )?(continue|resume|pick up)( (with|on))?"
            r"( (the|my|that|this|our) .{0,60}(task|work|workflow|plan|job|request)"
            r"| it| where .+)?$"
            r"|^use the same project\b",
        ),
    )
    return next((kind for kind, pattern in rules if re.search(pattern, q)), None)


def needs_interpretation(text: str) -> bool:
    """An action was requested, but no capability is deterministically recognizable."""
    q = " ".join(text.casefold().split())
    return len(q.split()) >= 4 and _IMPERATIVE.search(q) is not None and "```" not in text


_FILLER = frozenset(
    "a an and any not don't change changing anything all also are as at be by can "
    "check citations cite code could current "
    "defect diff do find fix fixes for from help identify if implement in inspect "
    "into is it latest list local locate look make me my necessary needed of on or our please "
    "prepare project project's propose public read relevant repo repository research retrieve "
    "review run search show sources summarize summarise tell test tests that the then this to up "
    "use using want web what where which with workspace would you your internet explain patch "
    "bug issue problem results sure".split()
)


def topic(objective: str, action: Action) -> str:
    """Derive an editable default instruction from the owner's own words."""
    text = " ".join(objective.split())
    if action == "code":
        return text[: INSTRUCTION_LIMIT["code"]]
    if action == "synthesize":
        return text[: INSTRUCTION_LIMIT["synthesize"]]
    if action not in ("retrieve", "research"):
        return ""

    def words(part: str) -> list[str]:
        found = re.findall(r"[A-Za-z0-9][A-Za-z0-9_.'+#-]*", part.replace("’", "'"))
        return [w for w in (f.strip(".'") for f in found) if w and w.casefold() not in _FILLER]

    clauses = re.split(
        r"[;,]\s*|[.!?](?:\s+|$)|\band\s+(?=(?:then|research|summari|propose|fix|run|identify|"
        r"find|inspect|search|show)\b)",
        text,
        flags=re.IGNORECASE,
    )
    pattern = (
        r"research|web|internet|documentation|docs|sources"
        if action == "research"
        else r"workspace|project|files|repo|local|inspect"
    )
    chosen = [w for c in clauses if re.search(pattern, c, re.IGNORECASE) for w in words(c)]
    if action == "research" and clauses and len(chosen) < 3:
        # "research the recommended approach" needs the subject named earlier.
        chosen = words(clauses[0]) + chosen
    if len(chosen) < 2:
        chosen = words(text)
    query = " ".join(dict.fromkeys(chosen)) or text
    return query[: INSTRUCTION_LIMIT[action]].strip()


def capabilities(text: str, actions: list[Action], status: SystemStatus) -> list[Action]:
    """Upper bound for any later proposal or edit. A model can never extend it."""
    q = " ".join(text.casefold().replace("’", "'").split())
    open_request = actions == ["clarify"]
    allowed: list[Action] = ["health", "tasks"]
    if status.workspace_retrieval_enabled:
        allowed.append("retrieve")
    if (open_request or "research" in actions) and status.public_research_configured:
        if not _NO_RESEARCH.search(q):
            allowed.append("research")
    if status.configured_providers.get("mock") or (
        status.live_chat_profiles or status.local_chat_profiles
    ):
        allowed.append("synthesize")
    if (open_request or "code" in actions) and not _READ_ONLY.search(q):
        allowed.append("code")
    # A deterministic step stays editable even when its capability is unavailable right now.
    return allowed + [a for a in actions if a not in allowed and a != "clarify"]


def route(plan: Workflow, status: SystemStatus) -> None:
    """Derive limits, budget and availability from server records, never from model text."""
    actions = [s.action for s in plan.steps if s.status != "completed"]
    for step in plan.steps:
        step.limits = StepLimits()
        if step.action == "research":
            step.limits = StepLimits(max_requests=4, max_credits=1, timeout_seconds=60)
        elif step.action == "code":
            step.limits = StepLimits(
                max_cost_micro_usd=CODE_CAP_MICRO_USD,
                max_requests=CODEX_RUN_LIMITS.max_requests,
                timeout_seconds=CODEX_RUN_LIMITS.deadline_seconds,
            )
    plan.cost_cap_micro_usd = sum(s.limits.max_cost_micro_usd for s in plan.steps)
    if status.stop_active and any(a not in LOCAL or a == "retrieve" for a in actions):
        plan.status, plan.reason = "blocked", "Emergency Stop is active."
        return
    if "code" in actions and (
        status.available_micro_usd < CODE_CAP_MICRO_USD or status.budget_status == "exhausted"
    ):
        plan.status, plan.reason = "blocked", "Insufficient available budget."
        return
    if "research" in actions and not status.public_research_configured:
        plan.status, plan.reason = "blocked", "Public research is unavailable. No search was sent."
        return
    model_steps = [s for s in plan.steps if s.action in ("chat", "synthesize")]
    if not model_steps:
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
    for step in model_steps:
        text = step.instruction or plan.objective
        if len(text.encode()) > profile.input_tokens:
            plan.status, plan.reason = (
                "clarify",
                "Input exceeds conservative token allowance. Shorten it explicitly.",
            )
        cap = getattr(profile, "max_reservation_micro_usd", 0)
        step.limits = StepLimits(max_cost_micro_usd=cap, max_requests=1, timeout_seconds=90)
    plan.cost_cap_micro_usd = sum(s.limits.max_cost_micro_usd for s in plan.steps)
    if profile.provider in ("openai", "gemini", "deepseek"):
        if contains_personal_data(plan.objective) or contains_sensitive_data(plan.objective):
            plan.status, plan.reason = (
                "blocked",
                "Remove private data before selecting a cloud model.",
            )
        elif (
            status.budget_status == "exhausted"
            or status.available_micro_usd < plan.cost_cap_micro_usd
        ):
            plan.status, plan.reason = "blocked", "Insufficient available budget for this plan."
