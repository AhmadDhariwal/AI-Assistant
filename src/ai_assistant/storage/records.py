"""Typed, server-owned persistence records."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
)


def utc_text(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required.")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


Timestamp = Annotated[
    AwareDatetime,
    AfterValidator(lambda value: value.astimezone(UTC)),
    PlainSerializer(utc_text, return_type=str, when_used="json"),
]
Positive = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Nonnegative = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
Document = dict[str, JsonValue]

TaskStatus = Literal[
    "QUEUED",
    "PLANNING",
    "READY",
    "AWAITING_APPROVAL",
    "RUNNING",
    "VERIFYING",
    "NEEDS_USER_INPUT",
    "WAITING_BUDGET",
    "INTERRUPTED",
    "CANCEL_REQUESTED",
    "UNKNOWN_OUTCOME",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "BLOCKED",
]
StepStatus = Literal[
    "PLANNED",
    "READY",
    "AWAITING_APPROVAL",
    "INTENT_PERSISTED",
    "RUNNING",
    "VERIFYING",
    "SUCCEEDED",
    "FAILED",
    "BLOCKED",
    "CANCEL_REQUESTED",
    "CANCELLED",
    "UNKNOWN_OUTCOME",
]
AttemptOutcome = Literal["NOT_EXECUTED", "STARTED", "CONFIRMED", "FAILED", "UNKNOWN"]
TurnMode = Literal["auto", "conversation", "action"]
TurnState = Literal["QUEUED", "GENERATING", "STOP_REQUESTED", "COMPLETED", "FAILED", "INTERRUPTED"]


class Record(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


ExecutionOwner = Literal["legacy", "planner", "coding", "research", "retrieval", "specialist"]


class Task(Record):
    execution_owner: ExecutionOwner = "planner"
    id: UUID
    owner_id: str
    instruction: str = Field(repr=False)
    routing: Document = Field(default_factory=dict, repr=False)
    metadata: Document = Field(default_factory=dict, repr=False)
    status: TaskStatus = "QUEUED"
    version: Positive = 1
    cursor: Nonnegative = 0
    cancellation_cause: str | None = None
    cancellation_at: Timestamp | None = None
    deadline: Timestamp
    recovery_count: Nonnegative = 0
    plan: Document = Field(default_factory=dict, repr=False)
    evidence: Document = Field(default_factory=dict, repr=False)
    error_code: str | None = None
    idempotency_key: str | None = Field(default=None, repr=False)
    request_hash: str
    normalized_intake: Document = Field(default_factory=dict, repr=False)
    created_at: Timestamp
    updated_at: Timestamp


class Step(Record):
    id: UUID
    task_id: UUID
    ordinal: Nonnegative
    version: Positive = 1
    tool_id: str
    tool_version: str
    arguments: Document = Field(default_factory=dict, repr=False)
    risk: Literal["R0", "R1", "R2", "R3", "R4"]
    status: StepStatus = "PLANNED"
    outcome: AttemptOutcome | None = None
    evidence: Document = Field(default_factory=dict, repr=False)


class Approval(Record):
    id: UUID
    task_id: UUID
    step_id: UUID
    step_version: Positive
    owner_id: str
    snapshot: Document = Field(repr=False)
    fingerprint: str
    expires_at: Timestamp
    status: Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"]
    decided_at: Timestamp | None = None
    consumed_at: Timestamp | None = None


class Attempt(Record):
    id: UUID
    step_id: UUID
    attempt_no: Positive
    approval_id: UUID | None = None
    fingerprint: str
    phase: Literal["INTENT", "LAUNCHED", "RESULT", "CLOSED"] = "INTENT"
    launch_evidence: Document = Field(default_factory=dict, repr=False)
    result_evidence: Document = Field(default_factory=dict, repr=False)
    created_at: Timestamp
    updated_at: Timestamp
    outcome: AttemptOutcome | None = None


class AuditEntry(Record):
    actor: str
    task_id: UUID | None = None
    step_id: UUID | None = None
    attempt_id: UUID | None = None
    event_code: str
    evidence_refs: tuple[str, ...] = Field(default=(), repr=False)
    request_id: str | None = None
    occurred_at: Timestamp


class AuditEvent(AuditEntry):
    sequence: Positive


class SystemControl(Record):
    stop_latched: bool
    generation: Nonnegative
    reason_code: str | None
    stop_audit_sequence: int | None
    reset_audit_sequence: int | None
    restore_pending: bool
    billing_review_pending: bool


class Conversation(Record):
    id: UUID
    owner_id: str
    title: str = Field(max_length=200, repr=False)
    status: Literal["OPEN", "ARCHIVED"] = "OPEN"
    revision: Positive = 1
    next_sequence: Positive = 1
    created_at: Timestamp
    updated_at: Timestamp
    deleted_at: Timestamp | None = None


class Message(Record):
    id: UUID
    conversation_id: UUID
    turn_id: UUID
    sequence: Positive
    role: Literal["user", "assistant", "status"]
    content: str = Field(max_length=16384, repr=False)
    created_at: Timestamp
    disposition: Literal["complete", "interrupted", "failed"] = "complete"
    provider: str | None = None
    model: str | None = None
    linked_task_id: UUID | None = None


class Turn(Record):
    id: UUID
    conversation_id: UUID
    user_message_id: UUID | None
    request_key: str = Field(min_length=1, max_length=128, repr=False)
    fingerprint: str = Field(repr=False)
    expected_revision: Positive
    mode: TurnMode
    state: TurnState = "QUEUED"
    started_at: Timestamp | None = None
    ended_at: Timestamp | None = None
    linked_task_id: UUID | None = None


class TurnIntake(Record):
    conversation_id: UUID
    owner_id: str
    request_key: str = Field(min_length=1, max_length=128, repr=False)
    expected_revision: Positive
    content: str = Field(min_length=1, max_length=16384, repr=False)
    mode: TurnMode = "auto"
    provider_profile: str | None = None
    include_history: bool = True
    received_at: Timestamp
