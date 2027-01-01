"""Canonical state graphs and typed lifecycle inputs."""

import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from ai_assistant.storage.records import Document, Nonnegative, Positive, Record, Timestamp


class LifecycleError(RuntimeError):
    """A domain operation failed without committing a state change."""


class NotFound(LifecycleError):
    """The requested owner-scoped record does not exist."""


class StaleVersion(LifecycleError):
    """A record no longer has the expected revision."""


class IllegalTransition(LifecycleError):
    """The state or evidence does not allow the requested operation."""


class IdempotencyConflict(LifecycleError):
    """An intake key is already bound to a different request."""


class StopActive(LifecycleError):
    """The persisted stop or restore latch prevents continuation."""


class BudgetUnavailable(LifecycleError):
    """The caller has no current priced admission evidence."""


TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"PLANNING", "CANCEL_REQUESTED", "FAILED"}),
    "PLANNING": frozenset(
        {
            "READY",
            "NEEDS_USER_INPUT",
            "WAITING_BUDGET",
            "BLOCKED",
            "FAILED",
            "INTERRUPTED",
            "CANCEL_REQUESTED",
        }
    ),
    "READY": frozenset(
        {
            "AWAITING_APPROVAL",
            "RUNNING",
            "WAITING_BUDGET",
            "BLOCKED",
            "FAILED",
            "CANCEL_REQUESTED",
        }
    ),
    "AWAITING_APPROVAL": frozenset({"READY", "BLOCKED", "FAILED", "CANCEL_REQUESTED"}),
    "RUNNING": frozenset(
        {
            "VERIFYING",
            "READY",
            "WAITING_BUDGET",
            "FAILED",
            "BLOCKED",
            "INTERRUPTED",
            "UNKNOWN_OUTCOME",
            "CANCEL_REQUESTED",
        }
    ),
    "VERIFYING": frozenset(
        {
            "READY",
            "SUCCEEDED",
            "BLOCKED",
            "FAILED",
            "UNKNOWN_OUTCOME",
            "CANCEL_REQUESTED",
        }
    ),
    "NEEDS_USER_INPUT": frozenset({"QUEUED", "FAILED", "CANCEL_REQUESTED"}),
    "WAITING_BUDGET": frozenset({"QUEUED", "FAILED", "CANCEL_REQUESTED"}),
    "INTERRUPTED": frozenset({"QUEUED", "FAILED", "CANCEL_REQUESTED"}),
    "CANCEL_REQUESTED": frozenset({"CANCELLED", "UNKNOWN_OUTCOME"}),
    "UNKNOWN_OUTCOME": frozenset({"BLOCKED"}),
}
TERMINAL_TASKS = frozenset({"SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED"})

STEP_TRANSITIONS: dict[str, frozenset[str]] = {
    "PLANNED": frozenset({"READY", "AWAITING_APPROVAL", "BLOCKED", "FAILED", "CANCELLED"}),
    "AWAITING_APPROVAL": frozenset({"READY", "BLOCKED", "FAILED", "CANCELLED"}),
    "READY": frozenset({"AWAITING_APPROVAL", "INTENT_PERSISTED", "BLOCKED", "FAILED", "CANCELLED"}),
    "INTENT_PERSISTED": frozenset({"RUNNING", "CANCELLED", "FAILED", "UNKNOWN_OUTCOME"}),
    "RUNNING": frozenset(
        {
            "VERIFYING",
            "READY",
            "FAILED",
            "BLOCKED",
            "CANCEL_REQUESTED",
            "UNKNOWN_OUTCOME",
        }
    ),
    "VERIFYING": frozenset(
        {"SUCCEEDED", "FAILED", "BLOCKED", "CANCEL_REQUESTED", "UNKNOWN_OUTCOME"}
    ),
    "CANCEL_REQUESTED": frozenset({"CANCELLED", "UNKNOWN_OUTCOME"}),
    "UNKNOWN_OUTCOME": frozenset({"BLOCKED"}),
}
TURN_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"GENERATING", "STOP_REQUESTED"}),
    "GENERATING": frozenset({"COMPLETED", "FAILED", "STOP_REQUESTED"}),
    "STOP_REQUESTED": frozenset({"INTERRUPTED"}),
}


def require_transition(graph: dict[str, frozenset[str]], current: str, target: str) -> None:
    if target not in graph.get(current, ()):
        raise IllegalTransition(f"Invalid lifecycle transition from {current} to {target}.")


Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,128}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=4000)]
Ref = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:/-]{1,200}$")]
MetadataValue = Annotated[str, StringConstraints(max_length=256)] | int | bool | None


class TaskIntake(Record):
    instruction: Text = Field(repr=False)
    idempotency_key: Key | None = Field(default=None, repr=False)
    routing_profile: Key | None = None
    metadata: dict[Key, MetadataValue] = Field(default_factory=dict, max_length=16, repr=False)

    def canonical(self) -> tuple[Document, str]:
        data = self.model_dump(mode="json", exclude={"idempotency_key"})
        payload = {"schema": 1, **data}
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        return payload, hashlib.sha256(encoded.encode("ascii")).hexdigest()


class IntakeAdmission(Record):
    """Trusted application input, evaluated after exact replay lookup."""

    deadline: Timestamp
    route_available: bool = True
    rate_available: bool = True
    budget_available: bool = True
    session: str | None = Field(default=None, repr=False)  # The phone's sign-in, if it asked.


class Claim(Record):
    task_id: UUID
    version: Positive
    token: UUID = Field(repr=False)
    kind: Literal["planning", "ready_step", "verify_only"]
    step_id: UUID | None = None
    step_version: Positive | None = None
    attempt_id: UUID | None = None


class OwnerAnswer(Record):
    question_id: UUID
    answer: Text = Field(repr=False)


class RetryAdvice(Record):
    """Evidence from the application or recovery verifier, never authorization."""

    priced_at: Timestamp | None = None
    price_expires_at: Timestamp | None = None
    safe_checkpoint_ref: Ref | None = None


class EffectEvidence(Record):
    attempt_id: UUID
    outcome: Literal["effect_present", "effect_absent", "inconclusive"]
    reference: Ref
    no_launch: bool = False


class CleanupEvidence(Record):
    quiescence_ref: Ref
    effects: tuple[EffectEvidence, ...] = ()


class Verification(Record):
    verdict: Literal["verified", "postcondition_failed", "blocked", "inconclusive"]
    reference: Ref


class Advance(Record):
    target: Literal[
        "READY", "NEEDS_USER_INPUT", "WAITING_BUDGET", "AWAITING_APPROVAL", "BLOCKED", "FAILED"
    ]
    reference: Ref
    question_id: UUID | None = None
    attempts_remaining: Nonnegative = 0
    error_code: Key | None = None
