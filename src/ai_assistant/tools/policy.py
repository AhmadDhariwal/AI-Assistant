"""Deterministic, audited evaluation with no execution authority."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from json import dumps
from typing import Literal
from uuid import UUID

from pydantic import Field

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.records import Document, Step, Task, Timestamp
from ai_assistant.tools.registry import PHASE_ONE, Boundary, Denied, Risk, ToolRegistry, ToolSchema


class Scope(ToolSchema):
    """Trusted handle/fixture evidence, never constructed from model arguments."""

    boundary: Boundary
    root_identity: str = Field(pattern=r"^[a-f0-9]{64}$")
    target_identity: str = Field(pattern=r"^[a-f0-9]{64}$")


class Permission(ToolSchema):
    """A server-owned grant bound to the exact reviewed action."""

    owner: str
    task: UUID
    step: UUID
    step_version: int
    tool_id: str
    tool_version: str
    arguments_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    scope: Scope
    expires_at: Timestamp


@dataclass(frozen=True, slots=True)
class Decision:
    result: Literal["allow", "approval_required", "deny"]
    code: str
    arguments: Document | None = None


def canonical(value: Document) -> bytes:
    def check(item: object) -> None:
        if item is None or type(item) in {str, int, bool}:
            return
        if isinstance(item, list):
            for element in item:
                check(element)
        elif isinstance(item, dict) and all(type(key) is str for key in item):
            for element in item.values():
                check(element)
        else:
            raise Denied("NON_CANONICAL_ARGUMENTS")

    check(value)
    try:
        encoded = dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (ValueError, UnicodeError):
        raise Denied("NON_CANONICAL_ARGUMENTS") from None
    if len(encoded) > 16384:
        raise Denied("NON_CANONICAL_ARGUMENTS")
    return encoded


def digest(value: Document) -> str:
    return sha256(canonical(value)).hexdigest()


class Policy:
    def __init__(self, registry: ToolRegistry = PHASE_ONE) -> None:
        self.registry = registry

    def evaluate(
        self,
        task: Task,
        step: Step,
        *,
        owner: str,
        now: datetime,
        stopped: bool,
        scope: Scope | None = None,
        permission: Permission | None = None,
    ) -> Decision:
        try:
            tool = self.registry.resolve(step.tool_id, step.tool_version)
            if not tool.enabled or tool.risk in {"R2", "R4"}:
                raise Denied("CAPABILITY_DISABLED")
            if stopped:
                raise Denied("STOP_ACTIVE")
            if (
                task.owner_id != owner
                or task.id != step.task_id
                or task.cursor != step.ordinal
                or now.utcoffset() is None
                or not task.updated_at <= now < task.deadline
                or task.status not in {"PLANNING", "READY", "AWAITING_APPROVAL"}
                or step.status not in {"PLANNED", "READY", "AWAITING_APPROVAL"}
                or step.risk != tool.risk
            ):
                raise Denied("TASK_SCOPE_DENIED")
            arguments = tool.parse(step.arguments)
            encoded = canonical(arguments)
            if contains_credential(encoded.decode("utf-8")):
                raise Denied("CREDENTIAL_DATA_DENIED")
            if tool.boundary != "none":
                if (
                    scope is None
                    or permission is None
                    or scope.boundary != tool.boundary
                    or permission.scope != scope
                    or permission.owner != owner
                    or permission.task != task.id
                    or permission.step != step.id
                    or permission.step_version != step.version
                    or permission.tool_id != tool.name
                    or permission.tool_version != tool.version
                    or permission.arguments_digest != sha256(encoded).hexdigest()
                    or now >= permission.expires_at
                ):
                    raise Denied("TOOL_SCOPE_DENIED")
            elif scope is not None or permission is not None:
                raise Denied("TOOL_SCOPE_DENIED")
            if tool.risk == "R3":
                return Decision("approval_required", "OWNER_APPROVAL_REQUIRED", arguments)
            return Decision("allow", "POLICY_ALLOWED", arguments)
        except Denied as error:
            return Decision("deny", str(error))


class Snapshot(ToolSchema):
    schema_version: Literal[1] = 1
    task_id: UUID
    task_version: int
    step_id: UUID
    step_version: int
    owner_id: str
    tool_id: str
    tool_version: str
    risk: Risk
    arguments: Document = Field(repr=False)
    scope: Scope | None
    permission_digest: str | None
    requested_at: Timestamp
    expires_at: Timestamp

    def fingerprint(self) -> str:
        return digest(self.model_dump(mode="json"))
