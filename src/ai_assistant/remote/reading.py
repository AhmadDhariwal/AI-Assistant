"""Stage 3 remote handlers: strict allowlisted read views and Emergency Stop (activate only).

Every response dict is assembled from an explicit tuple of allowed field names so a new field in
a core schema can never reach the phone by accident.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, cast, get_args
from uuid import UUID

from pydantic import ValidationError

from ai_assistant.api.auth import Principal
from ai_assistant.api.coordinator import COLLECTED
from ai_assistant.api.errors import PublicError, retrieval_failure
from ai_assistant.api.schemas import ActivateStop, CodingTaskDetail, StopResponse
from ai_assistant.domain.lifecycle import (
    BudgetUnavailable,
    IdempotencyConflict,
    IllegalTransition,
    NotFound,
    StaleVersion,
    StopActive,
)
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.link import Handler, Reply
from ai_assistant.remote.permissions import Refused
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.storage.database import DatabaseError
from ai_assistant.storage.records import TaskStatus
from ai_assistant.storage.repositories import Conflict

if TYPE_CHECKING:
    from ai_assistant.api.coordinator import Coordinator
    from ai_assistant.api.events import EventHub
    from ai_assistant.api.services import Services

_CODE_RE = re.compile(r"[A-Z_]{1,64}")
_TASK_STATUSES: frozenset[str] = frozenset(get_args(TaskStatus))

_GATEWAY_CODES: dict[str, tuple[int, str]] = {
    "STOP_ACTIVE": (503, "STOP_ACTIVE"),
    "INFERENCE_BUSY": (409, "INFERENCE_BUSY"),
    "BUDGET_DENIED": (503, "BUDGET_EXHAUSTED"),
    "INPUT_LIMIT": (422, "INPUT_LIMIT"),
    "DEADLINE_EXCEEDED": (503, "DEADLINE_EXCEEDED"),
    "BILLING_UNCERTAIN": (503, "BILLING_UNCERTAIN"),
    "PROVIDER_AUTH_FAILED": (503, "PROVIDER_AUTH_FAILED"),
    "CREDENTIAL_UNAVAILABLE": (503, "CREDENTIAL_UNAVAILABLE"),
    "PROVIDER_ATTEMPT_FAILED": (502, "PROVIDER_ATTEMPT_FAILED"),
    "INVALID_RESPONSE": (502, "INVALID_RESPONSE"),
    "INCOMPLETE_RESPONSE": (502, "INCOMPLETE_RESPONSE"),
    "RESPONSE_REDACTED": (502, "RESPONSE_REDACTED"),
    "USAGE_LIMIT": (502, "USAGE_LIMIT"),
    "PROVIDER_UNAVAILABLE": (503, "PROVIDER_UNAVAILABLE"),
    "LOCAL_UNAVAILABLE": (503, "LOCAL_UNAVAILABLE"),
    "LOCAL_BUSY": (409, "LOCAL_BUSY"),
    "LOCAL_NOT_QUALIFIED": (403, "LOCAL_NOT_QUALIFIED"),
    "LOCAL_INFERENCE_DISABLED": (403, "LOCAL_INFERENCE_DISABLED"),
    "EGRESS_DENIED": (403, "EGRESS_DENIED"),
    "REDACTION_REQUIRED": (403, "REDACTION_REQUIRED"),
    "PRICE_CHANGED": (409, "PRICE_CHANGED"),
    "PRICE_EXPIRED": (409, "PRICE_EXPIRED"),
    "CONSENT_INVALID": (409, "CONSENT_MISMATCH"),
}

_PAGE_FIELDS = ("total", "limit", "offset")
_CHAT_SUMMARY_FIELDS = ("id", "title", "state", "revision", "created_at", "updated_at")
_MESSAGE_FIELDS = (
    "id",
    "sequence",
    "role",
    "content",
    "disposition",
    "provider",
    "model",
    "linked_task_id",
)
_TURN_FIELDS = (
    "turn_id",
    "user_message_id",
    "state",
    "conversation_revision",
    "linked_task_id",
)
_TASK_SUMMARY_FIELDS = ("task_id", "status", "version", "created_at", "updated_at", "error_code")
_TASK_STEP_FIELDS = ("step_id", "ordinal", "tool_id", "status", "outcome")
_TASK_QUESTION_FIELDS = ("question_id", "text")
_TASK_DETAIL_FIELDS = (
    *_TASK_SUMMARY_FIELDS,
    "pending_approval_ids",
    "verifier_outcome_code",
    "cancellation_status",
    "usage_micro_usd",
)
_AUDIT_FIELDS = ("sequence", "timestamp", "event_code", "step_id", "outcome_code")
_CODING_SUMMARY_FIELDS = (
    "task_id",
    "agent_id",
    "workspace_name",
    "goal",
    "status",
    "simulated_provider",
    "changed_file_count",
    "verification_passed",
    "settled_micro_usd",
    "created_at",
    "updated_at",
)
# Without ``result`` and ``reason``: they are free text and can name files and their fingerprints.
_WORKFLOW_STEP_FIELDS = (
    "action",
    "status",
    "permission",
    "verification",
    "settled_micro_usd",
)
_WORKFLOW_FIELDS = (
    "id",
    "conversation_id",
    "objective",
    "intent",
    "status",
    "revision",
    "cost_cap_micro_usd",
    "created_at",
    "updated_at",
    "deadline",
)
# Stage 3 system.status: stop state, queue, and budget ONLY.
_SYSTEM_STATUS_FIELDS = (
    "stop_active",
    "stop_generation",
    "active_local_executions",
    "unresolved_local_executions",
    "queued_tasks",
    "month_utc",
    "ceiling_micro_usd",
    "monthly_budget_micro_usd",
    "safety_reserve_micro_usd",
    "settled_micro_usd",
    "held_micro_usd",
    "available_micro_usd",
    "budget_status",
)
_STOP_RESPONSE_FIELDS = (
    "stop_active",
    "stop_generation",
    "cancellation_requested_count",
    "active_local_executions",
    "unresolved_local_executions",
)


def _safe_refused(status: int, code: str) -> Refused:
    if not (400 <= status <= 599) or _CODE_RE.fullmatch(code) is None:
        return Refused(500, "INTERNAL_ERROR")
    return Refused(status, code)


def refuse_error(exc: Exception, *, task_op: bool = False) -> Refused:
    """Translate core exceptions into strict, redacted wire-safe Refused values."""
    if isinstance(exc, Refused):
        return _safe_refused(exc.status, exc.code)
    if isinstance(exc, PublicError):
        return _safe_refused(exc.status, exc.code)
    if isinstance(exc, ValidationError):
        return Refused(422, "INVALID_INPUT")
    if isinstance(exc, NotFound):
        return Refused(404, "TASK_NOT_FOUND" if task_op else "NOT_FOUND")
    if isinstance(exc, IdempotencyConflict):
        return Refused(409, "IDEMPOTENCY_CONFLICT")
    if isinstance(exc, StaleVersion):
        return Refused(409, "STALE_VERSION")
    if isinstance(exc, StopActive):
        return Refused(503, "STOP_ACTIVE")
    if isinstance(exc, BudgetUnavailable):
        return Refused(503, "BUDGET_EXHAUSTED")
    if isinstance(exc, (IllegalTransition, Conflict)):
        return Refused(409, "STATE_CONFLICT")
    if isinstance(exc, GatewayError):
        status, code = _GATEWAY_CODES.get(str(exc), (403, "MODEL_DENIED"))
        return Refused(status, code)
    if isinstance(exc, RetrievalError):
        return _safe_refused(retrieval_failure(str(exc))[0], str(exc))
    if isinstance(exc, (sqlite3.Error, DatabaseError, OSError)):
        return Refused(503, "STORAGE_UNAVAILABLE")
    return Refused(500, "INTERNAL_ERROR")


def pick(source: Mapping[str, object], fields: tuple[str, ...]) -> dict[str, object]:
    """Build a fresh dict containing only the explicitly allowlisted field names."""
    return {name: source[name] for name in fields if name in source}


def encode_json(data: object) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _int_param(params: Mapping[str, object], name: str, default: int, low: int, high: int) -> int:
    raw = params.get(name, default)
    if type(raw) is not int or not low <= raw <= high:
        raise Refused(422, "INVALID_INPUT")
    return raw


def _uuid_param(params: Mapping[str, object], name: str) -> UUID:
    raw = params.get(name)
    if not isinstance(raw, str):
        raise Refused(422, "INVALID_INPUT")
    try:
        return UUID(raw)
    except ValueError:
        raise Refused(422, "INVALID_INPUT") from None


def _opt_uuid_param(params: Mapping[str, object], name: str) -> UUID | None:
    if name not in params:
        return None
    return _uuid_param(params, name)


def _status_param(params: Mapping[str, object]) -> TaskStatus | None:
    if "status" not in params:
        return None
    raw = params["status"]
    if not isinstance(raw, str) or raw not in _TASK_STATUSES:
        raise Refused(422, "INVALID_INPUT")
    return cast(TaskStatus, raw)


def project_chat_summary(raw: Mapping[str, object]) -> dict[str, object]:
    return pick(raw, _CHAT_SUMMARY_FIELDS)


def project_turn(raw: Mapping[str, object]) -> dict[str, object]:
    return pick(raw, _TURN_FIELDS)


def _project_chat_detail(raw: Mapping[str, object]) -> dict[str, object]:
    result = project_chat_summary(raw)
    messages = raw.get("messages")
    result["messages"] = [
        pick(cast(Mapping[str, object], item), _MESSAGE_FIELDS)
        for item in (messages if isinstance(messages, list) else ())
    ]
    active = raw.get("active_turn")
    result["active_turn"] = (
        project_turn(cast(Mapping[str, object], active)) if isinstance(active, Mapping) else None
    )
    return result


def _project_task_detail(raw: Mapping[str, object]) -> dict[str, object]:
    result = pick(raw, _TASK_DETAIL_FIELDS)
    steps = raw.get("steps")
    result["steps"] = [
        pick(cast(Mapping[str, object], item), _TASK_STEP_FIELDS)
        for item in (steps if isinstance(steps, list) else ())
    ]
    question = raw.get("input_question")
    result["input_question"] = (
        pick(cast(Mapping[str, object], question), _TASK_QUESTION_FIELDS)
        if isinstance(question, Mapping)
        else None
    )
    return result


def _project_workflow(raw: Mapping[str, object]) -> dict[str, object]:
    result = pick(raw, _WORKFLOW_FIELDS)
    steps = raw.get("steps")
    result["steps"] = [
        pick(cast(Mapping[str, object], item), _WORKFLOW_STEP_FIELDS)
        for item in (steps if isinstance(steps, list) else ())
    ]
    return result


def _owner_goal(raw: Mapping[str, object]) -> object:
    """Without what a workflow has added: a model's summary, addresses and fingerprints."""
    goal = raw.get("goal")
    return goal.split(COLLECTED, 1)[0] if isinstance(goal, str) else goal


def _project_coding_item(raw: Mapping[str, object]) -> dict[str, object]:
    return {**pick(raw, _CODING_SUMMARY_FIELDS), "goal": _owner_goal(raw)}


def _project_coding_detail(raw: Mapping[str, object]) -> dict[str, object]:
    """No diffs, no approval details, no file paths. That is why ``summary`` is missing: it is the
    coding agent's last message, and usually names the changed files."""
    changes = raw.get("proposed_changes")
    verification = raw.get("verification")
    telemetry = raw.get("telemetry")
    return {
        "task_id": raw.get("task_id"),
        "agent_id": raw.get("agent_id"),
        "display_name": raw.get("display_name"),
        "workspace_name": raw.get("workspace_name"),
        "goal": _owner_goal(raw),
        "status": raw.get("status"),
        "simulated_provider": bool(raw.get("simulated_provider", False)),
        "verification_profile": raw.get("verification_profile"),
        "spend_cap_micro_usd": raw.get("spend_cap_micro_usd"),
        "error_code": raw.get("error_code"),
        "changed_file_count": len(changes) if isinstance(changes, list) else 0,
        "verification_passed": (
            verification.get("passed") if isinstance(verification, Mapping) else None
        ),
        "settled_micro_usd": (
            int(telemetry.get("settled_micro_usd", 0))
            if isinstance(telemetry, Mapping) and type(telemetry.get("settled_micro_usd", 0)) is int
            else 0
        ),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
    }


def _project_page(raw: Mapping[str, object], item_fields: tuple[str, ...]) -> dict[str, object]:
    items = raw.get("items")
    result = pick(raw, _PAGE_FIELDS)
    result["items"] = [
        pick(cast(Mapping[str, object], item), item_fields)
        for item in (items if isinstance(items, list) else ())
    ]
    return result


def _wrap(
    action: Callable[[Principal, Admitted], object],
    *,
    task_op: bool = False,
) -> Handler:
    async def handle(principal: Principal, admitted: Admitted) -> Reply:
        try:
            payload = await asyncio.to_thread(action, principal, admitted)
            return encode_json(payload)
        except Exception as exc:
            raise refuse_error(exc, task_op=task_op) from None

    return handle


def reading_handlers(
    services: Services,
    coordinator: Coordinator,
    *,
    hub: EventHub | None = None,
    reap_voice: Callable[[], None] | None = None,
    review: Callable[[CodingTaskDetail], dict[str, object]] | None = None,
    plans: Callable[[dict[str, object]], dict[str, object]] | None = None,
) -> dict[str, Handler]:
    """Return the exact 11 Stage 3 handlers bound to the core's services and coordinator.

    ``review`` and ``plans`` add what the owner has to see before a decision or before a plan is
    started. They are given only from Stage 5 on.
    """

    # Emergency Stop has its own threads: other work can fill the shared ones for a long time.
    stopping = ThreadPoolExecutor(2, "remote-stop-now")

    def chats_list(principal: Principal, admitted: Admitted) -> object:
        limit = _int_param(admitted.params, "limit", 20, 1, 50)
        offset = _int_param(admitted.params, "offset", 0, 0, 100_000)
        page = services.chats(principal.owner_id, limit, offset)
        return _project_page(page.model_dump(mode="json"), _CHAT_SUMMARY_FIELDS)

    def chats_read(principal: Principal, admitted: Admitted) -> object:
        chat_id = _uuid_param(admitted.params, "conversation_id")
        # Without ``after``, the phone gets the newest messages.
        after = (
            _int_param(admitted.params, "after", 0, 0, 2**53 - 1)
            if "after" in admitted.params
            else None
        )
        limit = _int_param(admitted.params, "limit", 50, 1, 100)
        detail = services.conversation(principal.owner_id, chat_id, after, limit)
        return _project_chat_detail(detail.model_dump(mode="json"))

    def tasks_list(principal: Principal, admitted: Admitted) -> object:
        status = _status_param(admitted.params)
        limit = _int_param(admitted.params, "limit", 20, 1, 50)
        offset = _int_param(admitted.params, "offset", 0, 0, 100_000)
        page = services.tasks(principal.owner_id, status, limit, offset)
        return _project_page(page.model_dump(mode="json"), _TASK_SUMMARY_FIELDS)

    def tasks_read(principal: Principal, admitted: Admitted) -> object:
        task_id = _uuid_param(admitted.params, "task_id")
        detail = services.task(principal.owner_id, task_id)
        return _project_task_detail(detail.model_dump(mode="json"))

    def tasks_audit(principal: Principal, admitted: Admitted) -> object:
        task_id = _uuid_param(admitted.params, "task_id")
        limit = _int_param(admitted.params, "limit", 50, 1, 200)
        offset = _int_param(admitted.params, "offset", 0, 0, 100_000)
        page = services.audit(principal.owner_id, task_id, limit, offset)
        return _project_page(page.model_dump(mode="json"), _AUDIT_FIELDS)

    def coding_list(principal: Principal, _: Admitted) -> object:
        items = services.list_coding_tasks(principal.owner_id)
        return {"items": [_project_coding_item(item.model_dump(mode="json")) for item in items]}

    def coding_read(principal: Principal, admitted: Admitted) -> object:
        task_id = _uuid_param(admitted.params, "task_id")
        detail = services.get_coding_task(principal.owner_id, task_id)
        reduced = _project_coding_detail(detail.model_dump(mode="json"))
        return reduced if review is None else {**reduced, **review(detail)}

    def workflows_list(principal: Principal, admitted: Admitted) -> object:
        chat_id = _opt_uuid_param(admitted.params, "conversation_id")
        items = [
            _project_workflow(coordinator.project(principal.owner_id, plan).model_dump(mode="json"))
            for plan in coordinator.store.history(principal.owner_id, chat_id)
        ]
        return {"items": items}

    def workflows_read(principal: Principal, admitted: Admitted) -> object:
        identifier = _uuid_param(admitted.params, "identifier")
        plan = coordinator.project(
            principal.owner_id, coordinator.store.get(principal.owner_id, identifier)
        )
        raw = plan.model_dump(mode="json")
        reduced = _project_workflow(raw)
        return reduced if plans is None else {**reduced, **plans(raw)}

    def system_status(_: Principal, __: Admitted) -> object:
        status = services.status()
        return pick(status.model_dump(mode="json"), _SYSTEM_STATUS_FIELDS)

    async def system_stop(principal: Principal, admitted: Admitted) -> Reply:
        try:
            raw_body = admitted.body
            if not isinstance(raw_body, dict) or raw_body.get("action") != "activate":
                raise Refused(403, "LAPTOP_ONLY")
            body = ActivateStop.model_validate(raw_body)

            def stop() -> StopResponse:
                try:
                    return services.controls.stop(principal.owner_id, body, source="phone")
                finally:
                    if reap_voice is not None:
                        reap_voice()

            # It does not wait for ``hub.gate``: that is held while a message is being saved. The
            # stop in the database refuses a message that is saved later, and ends one that was
            # saved before. ``stop_all`` itself never waits, so no event can come in between.
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(stopping, stop)
            if result.stop_active:
                if hub is not None:
                    hub.stop_all()
                services.cancel_active_turns()
                for cancel in list(coordinator.cancels.values()):
                    cancel.set()
                await loop.run_in_executor(
                    stopping, coordinator.store.interrupt, "Emergency Stop activated."
                )
            return encode_json(pick(result.model_dump(mode="json"), _STOP_RESPONSE_FIELDS))
        except Exception as exc:
            raise refuse_error(exc) from None

    return {
        "chats.list": _wrap(chats_list),
        "chats.read": _wrap(chats_read),
        "tasks.list": _wrap(tasks_list, task_op=True),
        "tasks.read": _wrap(tasks_read, task_op=True),
        "tasks.audit": _wrap(tasks_audit, task_op=True),
        "coding.list": _wrap(coding_list),
        "coding.read": _wrap(coding_read),
        "workflows.list": _wrap(workflows_list),
        "workflows.read": _wrap(workflows_read),
        "system.status": _wrap(system_status),
        "system.stop": system_stop,
    }
