"""Stage 5 handlers: tasks, approvals, coding, research and workflows.

Only ``Authority`` admits a request, and the permission table keeps these closed below Stage 5.
Each call asks again directly before it takes effect whether the phone is still signed in.
"""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import Field, TypeAdapter

from ai_assistant.api import schemas as api
from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import Coordinator, PlanningConfirm, PlanningRequest
from ai_assistant.api.events import ProgressStream
from ai_assistant.api.plan_contract import EditPlan
from ai_assistant.api.planning import RequestPlan
from ai_assistant.api.services import Services
from ai_assistant.api.workflow_routes import Start
from ai_assistant.api.workflow_store import conflict
from ai_assistant.coding.workflow import _fingerprint_doc, _patch_digest
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.link import Handler, Reply
from ai_assistant.remote.permissions import BY_NAME, Refused, check
from ai_assistant.remote.reading import encode_json, pick, refuse_error
from ai_assistant.remote.wire import MAX_REPLY
from ai_assistant.tools.policy import Scope
from ai_assistant.tools.registry import PHASE_ONE, Denied, ToolRegistry, relative_path

type Data = dict[str, Any]
type Active = Callable[[], bool]


class WorkflowActions(Protocol):
    """``LinkedActions``: the laptop's routes use the same three functions."""

    def propose(
        self,
        principal: Principal,
        workflow: UUID,
        body: api.CodingTaskCreateRequest,
        *,
        key: str | None,
        active: Active,
    ) -> api.CodingTaskDetail: ...

    async def research(
        self,
        principal: Principal,
        workflow: UUID,
        chat: UUID,
        body: api.ResearchExecuteRequest,
        *,
        session: str,
        active: Active,
    ) -> api.ResearchTurnResponse: ...

    async def synthesize(
        self,
        principal: Principal,
        workflow: UUID,
        chat: UUID,
        body: api.ResearchSynthesisExecuteRequest,
        *,
        session: str,
        active: Active,
    ) -> api.ResearchSynthesisResponse: ...


class _Page(api.Body):
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=100_000)
    status: api.ApprovalStatus | None = None
    task_id: api.WireUUID | None = None


class _Decision(api.Body):
    decision: Literal["approve", "reject"]
    expected_version: api.Positive
    fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    review_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class _ToolDecision(_Decision):
    task_id: api.WireUUID


class _CodeDecision(_Decision):
    approval_id: api.WireUUID


_TASK = ("task_id", "status", "version", "created_at", "updated_at", "error_code")
_CODE = (
    "task_id",
    "agent_id",
    "workspace_id",
    "workspace_name",
    "status",
    "verification_profile",
    "spend_cap_micro_usd",
    "simulated_provider",
    "created_at",
    "updated_at",
)
_CONTEXT = ("path", "role", "size_bytes", "sha256", "included", "reason")
_CHANGE = (
    "path",
    "kind",
    "before_sha256",
    "after_sha256",
    "added_lines",
    "removed_lines",
    "unified_diff",
)
_LIMITS = (
    "max_requests",
    "max_input_tokens",
    "max_output_tokens",
    "max_admitted_input_tokens",
    "max_actual_input_tokens",
    "max_total_output_tokens",
    "timeout_seconds",
    "max_spend_cap_micro_usd",
)
_SNAPSHOT = (
    "risk_tier",
    "stage",
    "agent_id",
    "codex_sha256",
    "enforcer_sha256",
    "appcontainer_sid",
    "wfp_policy_digest",
    "wfp_sublayer_weight",
    "workspace_id",
    "workspace_name",
    "goal_sha256",
    "target_paths",
    "context_sha256",
    "context_files",
    "context_tokens",
    "developer_instructions_sha256",
    "verification_profile",
    "model",
    "rate_id",
    *_LIMITS,
    "spend_cap_micro_usd",
    "worst_case_run_micro_usd",
    "simulated_provider",
    "allow_retries",
    "allow_fallback",
    "allow_git_mutations",
    "allow_auto_apply",
)
_RESULT = (
    "turn_id",
    "conversation_revision",
    "status",
    "evidence_id",
    "context_digest",
    "provider",
    "model",
    "injection_signals_observed",
    "credits_consumed",
    "credits_uncertain",
    "search_requests_used",
    "https_requests_used",
    "monetary_micro_usd",
)
_SOURCE = ("citation_id", "trust", "content_sha256", "excerpt_sha256")
# A slash that starts a word is a path. These are not: the slash of ``</name>`` and ``/>``, a
# ``// `` with a space (an operator or a comment), and the ``//`` of a web address with a host.
_PRIVATE = re.compile(
    r"(?i)\b[a-z]:[/\\]|\\\\|file:|\busers\\|"
    r"(?<![\w./])(?<!https:(?=//[^/\s]))(?<!http:(?=//[^/\s]))"
    r"(?<!<(?=/(?:[a-z][\w:.-]{0,40})?\s{0,4}>))/(?!/(?:\s|\Z)|>)\S|"
    r"https?://[^/\s]+@|"
    r"(?<![\w.])\\(?!\")|\.\.[/\\]|(?:^|[\s:=])~[/\\]|"
    r"\[(?:diff redacted|diff capped|redacted|truncated|omitted)|\b(?:truncated|redacted)\b"
)
_INVISIBLE = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
_USUAL = frozenset({"\t", "\n", "\r", "\ufe0f", *map(chr, range(0x20, 0x7F))})
_PLACED = re.compile("\r(?!\n)|\ufe0f")  # Allowed only in the right place.
# Not visible, although Unicode calls them letters or marks: fillers, joiners and selectors.
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\U000e0000-\U000e0fff]"
)


def _hidden(text: str) -> bool:
    """Characters that are invisible, or that change the order or the lines of what is shown."""
    if any(
        # This selector is allowed only where it shows the symbol before it in color.
        match[0] == "\r"
        or unicodedata.category(text[match.start() - 1 : match.start()] or " ") != "So"
        for match in _PLACED.finditer(text)
    ):
        return True
    return any(
        unicodedata.category(char) in _INVISIBLE or _BLANK.match(char)
        for char in set(text) - _USUAL
    )


def _laptop() -> Refused:
    return Refused(409, "REVIEW_ON_LAPTOP")


def _safe(value: object) -> None:
    """Inspect values before encoding, including inside a diff. Never shorten a review."""
    if isinstance(value, str):
        if _PRIVATE.search(value) or _hidden(value) or contains_credential(value):
            raise _laptop()
    elif isinstance(value, list):
        for item in value:
            _safe(item)
    elif isinstance(value, dict):
        for name, item in value.items():
            # Review text is generated locally after checking its individual values.
            if name != "review":
                _safe(item)
    elif value is not None and type(value) not in (int, bool):
        raise _laptop()


def _fields(raw: Data, names: tuple[str, ...]) -> Data:
    result = pick(raw, names)
    if any(isinstance(value, (list, dict)) for value in result.values()):
        raise _laptop()
    return result


def _names(values: object) -> list[str]:
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise _laptop()
    return values


def _files(values: object) -> list[str]:
    return [relative_path(item) for item in _names(values)]


def _context(rows: list[Data]) -> list[Data]:
    result = [_fields(item, _CONTEXT) for item in rows]
    for item in result:
        if item.keys() != set(_CONTEXT):
            raise _laptop()
        relative_path(item["path"])
    return result


def _seal(header: Data, details: Data) -> Data:
    """Bind every displayed byte as well as the service's own immutable fingerprint."""
    _safe([header, details])
    if not re.fullmatch("[a-f0-9]{64}", header["fingerprint"]) or header["version"] < 1:
        raise _laptop()
    if datetime.fromisoformat(header["expires_at"]).tzinfo is None:
        raise _laptop()
    text = json.dumps({**header, **details}, sort_keys=True, indent=2, ensure_ascii=False)
    result = {**header, "review": text, "review_digest": sha256(text.encode()).hexdigest()}
    if len(encode_json(result)) > MAX_REPLY:
        raise _laptop()
    return result


def _tool(item: api.ApprovalView, registry: ToolRegistry) -> Data:
    raw = item.model_dump(mode="json")
    header = _fields(raw, ("approval_id", "task_id", "step_id", "version", "status", "expires_at"))
    try:
        args = raw["reviewed_args"]
        scope = Scope.model_validate(args["scope"])
        tool = registry.resolve(item.tool_id, item.tool_version)
        arguments = {k: v for k, v in args.items() if k != "scope"}
        if (
            tool.boundary != scope.boundary
            or item.risk != tool.risk
            or tool.parse(arguments) != arguments
        ):
            raise _laptop()
        reviewed: Data = {"scope": scope.model_dump(mode="json")}
        if scope.boundary == "workspace":
            reviewed["path"] = relative_path(args["path"])
        elif scope.boundary == "indicator_fixture":
            reviewed.update(_fields(args, ("target", "expected")))
            if not reviewed.get("target") or not reviewed.get("expected"):
                raise _laptop()
        elif scope.boundary != "git":
            raise _laptop()
        if args != reviewed or not all((item.tool_id, item.tool_version, item.risk)):
            raise _laptop()
        return _seal(
            {**header, "fingerprint": item.fingerprint},
            {
                "action": item.tool_id,
                "tool_version": item.tool_version,
                "risk": item.risk,
                "workspace": scope.root_identity,
                "destination": scope.target_identity,
                "reviewed_args": reviewed,
                "files": [],
                "diff": "",
                "spend_cap_micro_usd": 0,
            },
        )
    except (Denied, Refused, ValueError, TypeError, KeyError):
        return {**header, "laptop_only": True}


def _coding(task: api.CodingTaskDetail) -> Data:
    raw = task.model_dump(mode="json")
    approval = task.execution_approval
    result = _fields(raw, _CODE)
    header = {
        "approval_id": approval.approval_id,
        "task_id": task.task_id,
        "version": 1,
        "status": approval.status,
        "expires_at": approval.expires_at,
    }
    try:
        summary = approval.summary
        targets = _files(raw["target_paths"])
        context = _context(raw["context_files"])
        if (
            approval.stage != "isolated_execution"
            or set(summary) != set(_SNAPSHOT)
            or _fingerprint_doc(summary) != approval.fingerprint
            or summary["goal_sha256"] != sha256(task.goal.encode()).hexdigest()
            or summary["stage"] != approval.stage
            or any(
                summary[k] != raw[k]
                for k in (
                    "workspace_name",
                    "workspace_id",
                    "agent_id",
                    "target_paths",
                    "context_files",
                    "context_tokens",
                    "spend_cap_micro_usd",
                    "verification_profile",
                    "simulated_provider",
                )
            )
            or not all((task.goal.strip(), task.workspace_name, targets, context, summary["model"]))
            or any(value is None or value == "" for value in summary.values())
        ):
            raise _laptop()
        facts = _fields(
            summary,
            tuple(
                k
                for k in _SNAPSHOT
                if k
                not in (
                    "target_paths",
                    "context_files",
                    "appcontainer_sid",
                    "enforcer_sha256",
                    "wfp_policy_digest",
                    "wfp_sublayer_weight",
                    "rate_id",
                    "codex_sha256",
                    "developer_instructions_sha256",
                )
            ),
        )
        changes = [_fields(item, _CHANGE) for item in raw["proposed_changes"]]
        if changes or task.patch_digest or task.apply_approval:
            if not changes or _patch_digest(tuple(task.proposed_changes)) != task.patch_digest:
                raise _laptop()
            for change in changes:
                relative_path(change["path"])
                if not change["unified_diff"].strip():
                    raise _laptop()
            _safe(changes)
            # Diff review is read-only. Never expose the application approval.
            return {
                **result,
                "changes": changes,
                "patch_digest": task.patch_digest,
                "laptop_only": True,
            }
        if task.status != "awaiting_execution_approval" or approval.status != "PENDING":
            return result
        result["approval"] = _seal(
            {**header, "fingerprint": approval.fingerprint},
            {
                "action": task.goal,
                "workspace": task.workspace_name,
                "destination": summary["model"],
                "files": targets,
                "context_files": context,
                "diff": "",
                **facts,
            },
        )
    except (Denied, Refused, ValueError, TypeError, KeyError):
        result["approval"] = {**header, "laptop_only": True}
    return result


def _match(body: _Decision, current: Data, fingerprint: str, version: int) -> None:
    if body.expected_version != version:
        raise Refused(409, "STALE_VERSION")
    if body.decision == "approve" and (
        current.get("laptop_only")
        or not current.get("review_digest")
        or current.get("review_digest") != body.review_digest
        or fingerprint != body.fingerprint
    ):
        raise _laptop()


def coding_review(services: Services) -> Callable[[api.CodingTaskDetail], Data]:
    """What ``coding.read`` adds: the approval or the changes, completely or not at all."""

    def review(task: api.CodingTaskDetail) -> Data:
        try:
            seen = _coding(task)
            result = pick(seen, ("approval", "changes", "patch_digest", "laptop_only"))
            _safe(result)
            payload = encode_json(result)
            services.guard_workflow_input(payload.decode("utf-8"))
            if len(payload) > MAX_REPLY // 2:  # Room for the rest of the reply.
                raise _laptop()
            return result
        except Exception:
            return {"laptop_only": True}

    return review


def _workflow(raw: Data) -> Data:
    """Without ``result`` and ``reason``: free text that can name files and their fingerprints."""
    result = _fields(
        raw,
        (
            "id",
            "conversation_id",
            "objective",
            "intent",
            "status",
            "revision",
            "cost_cap_micro_usd",
            "provider",
            "model",
            "deadline",
        ),
    )
    result["steps"] = [
        {
            **_fields(
                step,
                (
                    "action",
                    "status",
                    "permission",
                    "verification",
                    "settled_micro_usd",
                    "instruction",
                    "purpose",
                ),
            ),
            "depends_on": list(step["depends_on"]),
            "limits": _fields(
                step["limits"],
                ("max_cost_micro_usd", "max_requests", "max_credits", "timeout_seconds"),
            ),
        }
        for step in raw["steps"]
    ]
    result["planning"] = raw["planning"]["state"] if raw["planning"] else None
    return result


def workflow_review(services: Services) -> Callable[[Data], Data]:
    """What ``workflows.read`` adds before a plan is started: all of it, or nothing."""

    def review(raw: Data) -> Data:
        try:
            seen = _workflow(raw)
            _safe(seen)
            payload = encode_json(seen)
            services.guard_workflow_input(payload.decode("utf-8"))
            if len(payload) > MAX_REPLY // 2:  # Room for the rest of the reply.
                raise _laptop()
            return seen
        except Exception:
            return {"laptop_only": True}

    return review


_STAGES = frozenset(
    {
        "proposal_created",
        "expired",
        "rejected",
        "failed",
        "approval_consumed",
        "disposable_copy_created",
        "broker_started",
        "codex_started",
        "codex_exited",
        "verifying_diff",
        "running_tests",
        "timed_out",
        "ready_for_review",
        "cancelled",
        "cancel_requested",
        "emergency_stop",
        "patch_rejected",
        "apply_failed",
        "patch_applied",
        "patch_rolled_back",
    }
)


class _Events(AsyncIterator[bytes]):
    """Close even before the first read, on cancellation, or on malformed progress."""

    def __init__(self, source: ProgressStream, active: Active) -> None:
        self.source, self.active = source, active

    async def aclose(self) -> None:
        await self.source.aclose()

    async def __anext__(self) -> bytes:
        try:
            frame = await anext(self.source)
            if not self.active():
                raise StopAsyncIteration
            if frame in (b":\n\n", b'event: error\ndata: {"status":"unavailable"}\n\n'):
                return frame
            match = re.fullmatch(rb"id: ([0-9]+)\nevent: coding_progress\ndata: (.+)\n\n", frame)
            if not match:
                raise _laptop()
            # The upstream message can contain local diagnostics and backup identifiers.
            stage = json.loads(match[2])["stage"]
            if stage not in _STAGES:
                raise _laptop()
            event = {"stage": stage}
            return (
                b"id: "
                + match[1]
                + b"\nevent: coding_progress\ndata: "
                + encode_json(event)
                + b"\n\n"
            )
        except (asyncio.CancelledError, StopAsyncIteration):
            await self.aclose()
            raise
        except Exception as exc:
            await self.aclose()
            raise refuse_error(exc) from None


def tasking_handlers(
    services: Services,
    coordinator: Coordinator,
    *,
    active: Callable[[Admitted], bool],
    workflows: WorkflowActions | None = None,
    registry: ToolRegistry = PHASE_ONE,
) -> dict[str, Handler]:
    """``active`` is ``Authority.still``. This does not replace admission or confirmation."""

    reviewed = workflow_review(services)

    async def dispatch(name: str, principal: Principal, call: Admitted, live: Active) -> Data:
        owner, params, body = principal.owner_id, call.params, call.body
        device = call.device
        assert device is not None
        session = f"phone:{device.id}:{device.session}"

        def run[T](fn: Callable[..., T], *args: Any, **kw: Any) -> T:
            if not live():
                raise Refused(401, "UNAUTHORIZED")
            return fn(*args, **kw)

        async def local[T](fn: Callable[..., T], *args: Any, **kw: Any) -> T:
            return await asyncio.to_thread(run, fn, *args, **kw)

        def uid(key: str) -> UUID:
            return UUID(str(params[key]))

        if name == "tasks.create":
            task, _ = await local(
                services.submit_task,
                owner,
                api.TaskRequest.model_validate(body),
                call.key,
                session=session,
                still=live,
            )
            return _fields(task.model_dump(mode="json"), _TASK)
        if name == "tasks.cancel":
            api.CancelRequest.model_validate(body)
            cancelled = await local(services.cancel, owner, uid("task_id"), still=live)
            return _fields(cancelled.model_dump(mode="json"), _TASK)
        if name == "tasks.resume":
            resume = TypeAdapter(api.ResumeRequest).validate_python(body)
            resumed = await local(
                services.resume, owner, uid("task_id"), resume, session=session, still=live
            )
            return _fields(resumed.model_dump(mode="json"), _TASK)
        if name == "approvals.list":
            query = _Page.model_validate(params)
            page = await local(
                services.approvals, owner, query.status, query.task_id, query.limit, query.offset
            )
            return {
                "items": [_tool(item, registry) for item in page.items],
                "total": page.total,
                "offset": page.offset,
                "limit": page.limit,
            }
        if name == "approvals.decide":
            decision = _ToolDecision.model_validate(body)
            pending = await local(services.approvals, owner, "PENDING", decision.task_id, 100, 0)
            record = next(
                (
                    item
                    for item in pending.items
                    if item.approval_id == uid("approval_id") and item.task_id == decision.task_id
                ),
                None,
            )
            if record is None:
                raise Refused(409, "APPROVAL_UNAVAILABLE")
            _match(decision, _tool(record, registry), record.fingerprint, record.version)
            decided = await local(
                services.controls.decision,
                owner,
                record.approval_id,
                api.ApprovalDecision(
                    decision=decision.decision,
                    expected_version=decision.expected_version,
                    fingerprint=record.fingerprint,
                ),
                session=session,
                still=live,
            )
            return _tool(decided, registry)

        workflow = uid("workflow_id") if "workflow_id" in params else None
        if workflow and workflows is None:
            raise Refused(503, "NOT_AVAILABLE")
        if name == "coding.agents":
            agents = await local(services.list_coding_agents)
            return {
                "agents": [
                    _fields(
                        item.model_dump(mode="json"),
                        ("agent_id", "display_name", "capability_state", "execution_permitted"),
                    )
                    for item in agents.agents
                ],
                "workspaces": [
                    _fields(space.model_dump(mode="json"), ("workspace_id", "name", "file_count"))
                    for space in agents.workspaces
                ],
            }
        if name == "coding.prepare":
            prepared = await local(
                services.prepare_coding_task, owner, api.CodingPrepareRequest.model_validate(body)
            )
            raw = prepared.model_dump(mode="json")
            return {
                **_fields(
                    raw,
                    (
                        "agent_id",
                        "display_name",
                        "execution_permitted",
                        "status",
                        "blocked_code",
                        "context_tokens",
                    ),
                ),
                "files": _files(raw["normalized_target_paths"]),
                "context_files": _context(raw["context_files"]),
                "policy": _fields(
                    raw["policy_summary"],
                    ("model", "verification_profile", "spend_cap_micro_usd", *_LIMITS),
                ),
            }
        if name == "coding.proposals":
            proposals = await local(services.coding_proposals, owner)
            items = []
            for proposal in proposals.proposals:
                detail = await local(
                    services.get_coding_task, owner, UUID(str(proposal["task_id"]))
                )
                items.append(_coding(detail))
            return {
                "items": items,
                "verification_results": [
                    _fields(row, ("task_id", "passed", "unittest_rc"))
                    for row in proposals.verification_results
                ],
            }
        if name == "coding.create":
            create = api.CodingTaskCreateRequest.model_validate(body)
            if workflow and workflows:
                return _coding(
                    await local(
                        workflows.propose, principal, workflow, create, key=call.key, active=live
                    )
                )
            return _coding(
                await local(services.create_coding_task, owner, create, key=call.key, still=live)
            )
        if name == "coding.cancel":
            api.Empty.model_validate(body)
            return _coding(await services.cancel_coding_task(owner, uid("task_id"), still=live))
        if name == "coding.approve":
            vote = _CodeDecision.model_validate(body)
            coding = await local(services.get_coding_task, owner, uid("task_id"))
            approval = coding.execution_approval
            if (
                coding.task_id != params["task_id"]
                or str(vote.approval_id) != approval.approval_id
                or approval.stage != "isolated_execution"
                or approval.status != "PENDING"
            ):
                raise Refused(409, "APPROVAL_UNAVAILABLE")
            # Coding execution approvals are immutable, single-use step version 1.
            _match(vote, _coding(coding).get("approval", {}), approval.fingerprint, 1)
            action = api.CodingApprovalActionRequest(
                approval_id=vote.approval_id,
                fingerprint=approval.fingerprint,
                decision=vote.decision,
            )
            outcome, _ = await run(
                services.decide_coding_execution, owner, uid("task_id"), action, still=live
            )
            return _coding(outcome)

        if name == "research.verify_account":
            api.Empty.model_validate(body)
            usage = await local(services.verify_tavily_account, owner, key=call.key, still=live)
            return _fields(
                usage.model_dump(mode="json"),
                (
                    "verified",
                    "plan",
                    "plan_limit",
                    "remaining_credits",
                    "free_tier_eligible",
                    "checked_at",
                ),
            )
        if "conversation_id" in params:
            chat = uid("conversation_id")
            if name == "research.authorize":
                authorization = api.ResearchAuthorizeRequest.model_validate(body)
                auth = await local(
                    services.authorize_public_research,
                    owner,
                    chat,
                    authorization,
                    session=session,
                    still=live,
                )
                return {
                    **_fields(
                        auth.model_dump(mode="json"),
                        (
                            "approval_ref",
                            "binding_digest",
                            "provider_id",
                            "query",
                            "max_search_requests",
                            "max_search_credits",
                            "max_https_requests",
                            "max_pages_to_fetch",
                            "monetary_micro_usd",
                            "context_selection",
                            "expires_at",
                        ),
                    ),
                    "max_search_results": authorization.max_search_results,
                    "expected_revision": authorization.expected_revision,
                    "allowed_domains": _names(auth.allowed_domains),
                    "allowed_origins": _names(auth.allowed_origins),
                }
            if name == "research.select":
                selection = await local(
                    services.select_research_citations,
                    owner,
                    chat,
                    api.ResearchSelectionRequest.model_validate(body),
                )
                return {"citation_ids": _names(selection.citation_ids)}
            if name == "research.consent":
                # The phone signs the highest price that it showed. The laptop's own page has no
                # such field, because it reads the price from the same process.
                fields = dict(body or {})
                price = fields.pop("max_reservation_micro_usd", None)
                if type(price) is not int:
                    raise Refused(422, "INVALID_INPUT")
                consent = await local(
                    services.request_research_synthesis_consent,
                    owner,
                    chat,
                    api.ResearchSynthesisConsentRequest.model_validate(fields),
                    session=session,
                    still=live,
                    price=price,
                )
                return {
                    **_fields(
                        consent.model_dump(mode="json"),
                        (
                            "consent_id",
                            "evidence_id",
                            "profile_key",
                            "provider",
                            "model",
                            "conversation_revision",
                            "context_digest",
                            "synthesis_digest",
                            "estimated_wire_bytes",
                            "max_wire_bytes",
                            "max_reservation_micro_usd",
                            "expires_at",
                        ),
                    ),
                    "citation_ids": _names(consent.citation_ids),
                }
            result: (
                api.ResearchTurnResponse | api.ResearchSynthesisResponse | api.RetrievalTurnResponse
            )
            if name == "research.run":
                search = api.ResearchExecuteRequest.model_validate(body)
                result = (
                    await workflows.research(
                        principal, workflow, chat, search, session=session, active=live
                    )
                    if workflow and workflows
                    else await services.execute_public_research(
                        owner, chat, search, session=session, still=live
                    )
                )
            elif name == "research.synthesize":
                synthesis = api.ResearchSynthesisExecuteRequest.model_validate(body)
                result = (
                    await workflows.synthesize(
                        principal, workflow, chat, synthesis, session=session, active=live
                    )
                    if workflow and workflows
                    else await services.execute_research_synthesis(
                        owner, chat, synthesis, session=session, still=live
                    )
                )
            elif name == "chats.retrieve":
                result = await services.run_workspace_retrieval(
                    owner,
                    chat,
                    api.WorkspaceRetrieveRequest.model_validate(body),
                    key=call.key,
                    still=live,
                )
            else:
                raise Refused(403, "UNKNOWN_OPERATION")
            return {
                **_fields(result.model_dump(mode="json"), _RESULT),
                "citations": [
                    _fields(c.model_dump(mode="json"), _SOURCE) for c in result.citations
                ],
            }

        # Texts that the reply shows again are checked before the effect, not after it.
        if name == "workflows.create":
            wanted = RequestPlan.model_validate(body)
            _safe(body)
            plan = await local(coordinator.preview, owner, wanted, still=live)
        else:
            identifier = uid("identifier")
            if name == "workflows.plan_review":
                review = await local(
                    coordinator.review_planning,
                    owner,
                    identifier,
                    PlanningRequest.model_validate(body),
                )
                return {
                    **_fields(
                        review.model_dump(mode="json"),
                        (
                            "provider",
                            "model",
                            "conversation_revision",
                            "context_digest",
                            "max_reservation_micro_usd",
                        ),
                    ),
                    "messages": [_fields(m, ("role", "text")) for m in review.messages],
                }
            if name == "workflows.recommendations":
                choices = await local(coordinator.recommendations, owner, identifier)
                return {
                    "items": [
                        _fields(
                            choice.model_dump(mode="json"),
                            (
                                "target",
                                "kind",
                                "provider",
                                "model",
                                "profile_key",
                                "label",
                                "state",
                                "eligible",
                                "recommended",
                                "max_cost_micro_usd",
                            ),
                        )
                        for choice in choices
                    ]
                }
            if name == "workflows.handoff":
                handoff = await local(coordinator.handoff, owner, identifier)
                return {
                    **_fields(
                        handoff.model_dump(mode="json"),
                        (
                            "workflow_id",
                            "revision",
                            "action",
                            "ready",
                            "query",
                            "evidence_id",
                            "evidence_expires_at",
                            "question",
                            "profile_key",
                            "workspace_id",
                            "workspace_name",
                            "goal",
                            "agent_id",
                            "verification_profile",
                            "max_cost_micro_usd",
                        ),
                    ),
                    "files": _files(handoff.target_paths),
                    "origins": _names(handoff.origins),
                    "selected_citation_ids": _names(handoff.selected_citation_ids),
                    "citations": [
                        _fields(c.model_dump(mode="json"), _SOURCE) for c in handoff.citations
                    ],
                    "task": _coding(handoff.task) if handoff.task else None,
                }
            if name == "workflows.edit":
                edited = EditPlan.model_validate(body)
                _safe(body)
                plan = await local(coordinator.edit, owner, identifier, edited, still=live)
            elif name == "workflows.advance":
                start = Start.model_validate(body)
                # Only what the phone could show completely may be started there.
                plan = await local(coordinator.current, owner, identifier)
                if plan.status != "preview":
                    return _workflow(plan.model_dump(mode="json"))
                if plan.revision != start.revision:
                    raise conflict("The plan changed after you reviewed it. Review it again.")
                shown = await local(reviewed, plan.model_dump(mode="json"))
                if shown.get("laptop_only"):
                    raise _laptop()
                plan = await coordinator.advance(principal, identifier, start.revision, active=live)
            elif name == "workflows.plan":
                plan = await coordinator.run_planning(
                    principal,
                    identifier,
                    PlanningConfirm.model_validate(body),
                    session=session,
                    active=live,
                )
            elif name == "workflows.refresh":
                api.Empty.model_validate(body)
                plan = await coordinator.refresh_evidence(principal, identifier, active=live)
            elif name == "workflows.cancel":
                api.Empty.model_validate(body)
                plan = await coordinator.cancel(principal, identifier, active=live)
            else:
                raise Refused(403, "UNKNOWN_OPERATION")
        return _workflow(plan.model_dump(mode="json"))

    def bind(name: str) -> Handler:
        operation = BY_NAME[name]

        async def handle(principal: Principal, call: Admitted) -> Reply:
            device = call.device

            def live() -> bool:
                return (
                    device is not None
                    and device.id > 0
                    and device.session > 0
                    # Not built here: only the pipe link may create a remote principal.
                    and (principal.channel, principal.epoch, principal.owner_id)
                    == ("remote", device.id, "owner")
                    and active(call) is True
                )

            # What the first of two linked steps really gave. Nothing, unless it all succeeded.
            granted: Data | None = None
            try:
                if call.operation != operation or not live():
                    raise Refused(401, "UNAUTHORIZED")
                check(operation, call.params, call.body, call.key)
                if call.key is not None and not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", call.key):
                    raise Refused(422, "INVALID_INPUT")
                if name == "coding.events":
                    position = call.params.get("cursor")
                    source = services.subscribe_coding_events(
                        principal.owner_id,
                        UUID(str(call.params["task_id"])),
                        active=live,
                        after=position if type(position) is int else None,
                        remote=True,
                    )
                    return _Events(source, live)
                result = await dispatch(name, principal, call, live)
                if not live():
                    # It may have been done. The page says that this is not known.
                    raise Refused(401, "SESSION_ENDED")
                _safe(result)
                payload = encode_json(result)
                services.guard_workflow_input(payload.decode("utf-8"))
                if len(payload) > MAX_REPLY:
                    raise _laptop()
                granted = result
                return payload
            except Denied:
                raise _laptop() from None
            except Exception as exc:
                raise refuse_error(exc, task_op=name.startswith("tasks.")) from None
            finally:
                call.settle(granted)

        return handle

    # An added permission must never acquire a handler by accident.
    return {
        name: bind(name)
        for name in (
            "approvals.list",
            "approvals.decide",
            "coding.agents",
            "coding.prepare",
            "coding.proposals",
            "coding.create",
            "coding.approve",
            "coding.cancel",
            "coding.events",
            "research.authorize",
            "research.run",
            "research.select",
            "research.consent",
            "research.synthesize",
            "research.verify_account",
            "chats.retrieve",
            "tasks.create",
            "tasks.cancel",
            "tasks.resume",
            "workflows.create",
            "workflows.advance",
            "workflows.cancel",
            "workflows.edit",
            "workflows.refresh",
            "workflows.handoff",
            "workflows.plan",
            "workflows.plan_review",
            "workflows.recommendations",
        )
    }
