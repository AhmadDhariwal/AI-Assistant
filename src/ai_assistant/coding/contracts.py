"""Provider-neutral, strictly typed contracts for specialist coding-agent integration.

All model/agent outputs and repository contents are classified as untrusted data.
Detection alone never grants execution permission, and real coding agents remain
blocked until OS-enforced isolation (AGENT-ISO-01 / AGENT-ISO-02) is verified.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from hashlib import sha256
from json import dumps
from pathlib import Path
from typing import Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.tools.registry import Denied, relative_path

CapabilityState = Literal[
    "not_installed",
    "detected",
    "configured",
    "evaluation_only",
    "blocked",
    "qualified",
]
CodingAction = Literal["inspect", "propose_patch", "run_verification_tests"]
NetworkPermission = Literal["none", "approved_provider_only"]
FileChangeKind = Literal["add", "modify", "delete"]
CodingTaskStatus = Literal["completed", "failed", "timed_out", "cancelled", "blocked", "malformed"]
VerificationVerdict = Literal["verified", "postcondition_failed", "inconclusive"]

OPERATIONAL_CEILING_MICROUSD = 27_000_000
MAX_TASK_INSTRUCTION_CHARS = 2048
MAX_DIFF_CHARS = 32_768
MAX_SUMMARY_CHARS = 4096
MAX_TEST_EXCERPT_CHARS = 4096


class CodingAgentError(RuntimeError):
    """Structured fail-closed error carrying a constant policy code and safe message."""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}" if message else code)


def _check_safe_text(value: str, *, field_name: str) -> str:
    if contains_credential(value):
        raise ValueError(f"{field_name} contains disallowed credential-like material.")
    return value


def _check_utc_aware(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC).")
    return value


class CodingAgentCapabilities(BaseModel):
    """Static and runtime capability declaration for a coding-agent adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=128)
    provider_vendor: str = Field(min_length=1, max_length=64)
    supports_programmatic_exec: bool
    supports_structured_output: bool
    supports_workspace_restriction: bool
    supports_cancellation: bool
    native_windows_sandbox: str | None = None
    requires_network: bool
    simulated: bool
    capability_state: CapabilityState
    os_isolation_verified: bool = False
    supported_actions: tuple[CodingAction, ...]
    blocked_reason: str | None = None

    @model_validator(mode="after")
    def _enforce_qualification_gate(self) -> Self:
        if not self.simulated and self.capability_state == "qualified":
            if not self.os_isolation_verified:
                raise ValueError(
                    "Real coding agent cannot be 'qualified' without OS isolation verification."
                )
        if self.simulated and self.capability_state == "qualified":
            raise ValueError("Simulated fixture adapter cannot report 'qualified' state.")
        return self


class CodingAgentDiscovery(BaseModel):
    """Portable discovery record for an optional coding agent.

    Detection alone NEVER sets ``execution_permitted=True``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=128)
    capability_state: CapabilityState
    executable_path: str | None = None
    executable_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    version: str | None = Field(default=None, max_length=128)
    trust_verified: bool = False
    trust_rejection_reason: str | None = None
    os_isolation_verified: bool = False
    execution_permitted: bool = False
    simulated: bool = False
    install_hint: str = ""
    official_docs_url: str = ""
    estimated_download_mb: int = Field(default=0, ge=0)
    estimated_disk_mb: int = Field(default=0, ge=0)
    requires_admin: bool = False

    @model_validator(mode="after")
    def _enforce_detection_is_not_authorization(self) -> Self:
        if self.execution_permitted:
            if self.capability_state not in {"evaluation_only", "qualified"}:
                raise ValueError(
                    "Detection or configuration alone must never grant execution permission."
                )
            if not self.trust_verified:
                raise ValueError("Execution cannot be permitted without verified executable trust.")
            if not self.simulated and not self.os_isolation_verified:
                raise ValueError(
                    "Real agent execution cannot be permitted without OS isolation verification."
                )
        return self


class CodingExecutionPolicy(BaseModel):
    """Bounded, default-deny execution policy for a single coding task."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_root: str = Field(min_length=1, max_length=512)
    workspace_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    repo_revision: str = Field(min_length=1, max_length=64)
    permitted_actions: tuple[CodingAction, ...] = Field(min_length=1)
    allowed_paths: tuple[str, ...] = ()
    network_permission: NetworkPermission = "none"
    timeout_seconds: int = Field(strict=True, ge=1, le=120)
    max_output_bytes: int = Field(strict=True, ge=256, le=65_536)
    cost_limit_microusd: int = Field(strict=True, ge=0, le=OPERATIONAL_CEILING_MICROUSD)
    require_disposable_workspace: bool = True
    allow_git_mutations: Literal[False] = False
    allow_auto_apply: Literal[False] = False
    allow_shell_interpolation: Literal[False] = False
    os_isolation_verified: bool = False

    @field_validator("allowed_paths")
    @classmethod
    def _validate_allowed_paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for item in value:
            try:
                cleaned.append(relative_path(item))
            except Denied as error:
                raise ValueError(str(error)) from error
        return tuple(dict.fromkeys(cleaned))


class CodingApprovalBinding(BaseModel):
    """Immutable binding of owner approval to exact task, agent, scope, and limits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    agent_version: str = Field(min_length=1, max_length=64)
    task_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    workspace_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    repo_revision: str = Field(min_length=1, max_length=64)
    permitted_actions: tuple[CodingAction, ...] = Field(min_length=1)
    allowed_paths: tuple[str, ...] = ()
    network_permission: NetworkPermission = "none"
    timeout_seconds: int = Field(strict=True, ge=1, le=120)
    max_output_bytes: int = Field(strict=True, ge=256, le=65_536)
    cost_limit_microusd: int = Field(strict=True, ge=0, le=OPERATIONAL_CEILING_MICROUSD)
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def _check_expires_utc(cls, value: datetime) -> datetime:
        return _check_utc_aware(value)

    def binding_digest(self) -> str:
        """Compute deterministic SHA-256 over canonical JSON of all bound attributes."""
        payload = self.model_dump(mode="json")
        encoded = dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()


class CodingTaskRequest(BaseModel):
    """Validated request submitted to a CodingAgentAdapter after policy evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: UUID
    agent_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    agent_version: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=1, max_length=MAX_TASK_INSTRUCTION_CHARS)
    policy: CodingExecutionPolicy
    approval_binding: CodingApprovalBinding | None = None
    verification_command: tuple[str, ...] = ()

    @field_validator("instruction")
    @classmethod
    def _reject_secrets_in_instruction(cls, value: str) -> str:
        return _check_safe_text(value, field_name="instruction")

    def task_digest(self) -> str:
        """SHA-256 of the exact task instruction and verification command."""
        encoded = dumps(
            {
                "agent_id": self.agent_id,
                "agent_version": self.agent_version,
                "instruction": self.instruction,
                "verification_command": list(self.verification_command),
            },
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()


class ProposedFileChange(BaseModel):
    """Structured reviewable change record for a single workspace-relative file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str = Field(min_length=1, max_length=512)
    kind: FileChangeKind
    before_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    after_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    unified_diff: str = Field(default="", max_length=MAX_DIFF_CHARS)
    added_lines: int = Field(default=0, ge=0)
    removed_lines: int = Field(default=0, ge=0)
    trust: Literal["untrusted"] = "untrusted"

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        try:
            return relative_path(value)
        except Denied as error:
            raise ValueError(str(error)) from error

    @model_validator(mode="after")
    def _validate_digests(self) -> Self:
        if self.kind == "add" and (self.before_sha256 is not None or self.after_sha256 is None):
            raise ValueError("Added file must have after_sha256 and no before_sha256.")
        if self.kind == "delete" and (self.before_sha256 is None or self.after_sha256 is not None):
            raise ValueError("Deleted file must have before_sha256 and no after_sha256.")
        if self.kind == "modify" and (self.before_sha256 is None or self.after_sha256 is None):
            raise ValueError("Modified file must have both before_sha256 and after_sha256.")
        return self


class CodingExecutionTelemetry(BaseModel):
    """Bounded operational telemetry emitted for a coding-agent execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str = Field(min_length=1, max_length=64)
    agent_version: str = Field(min_length=1, max_length=64)
    simulated: bool
    duration_ms: int = Field(strict=True, ge=0)
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    stdout_bytes: int = Field(strict=True, ge=0)
    stderr_bytes: int = Field(strict=True, ge=0)
    output_truncated: bool = False
    process_tree_quiesced: bool = False
    estimated_cost_microusd: int = Field(strict=True, ge=0, le=OPERATIONAL_CEILING_MICROUSD)
    settled_cost_microusd: int = Field(strict=True, ge=0, le=OPERATIONAL_CEILING_MICROUSD)


class CodingVerificationResult(BaseModel):
    """Independent post-execution verification result (never trusts agent self-report)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    passed: bool
    verdict: VerificationVerdict
    reason_code: str = Field(min_length=1, max_length=64)
    verified_changes: tuple[ProposedFileChange, ...] = ()
    unexpected_mutations: tuple[str, ...] = ()
    escape_detected: bool = False
    tests_executed: bool = False
    test_exit_code: int | None = None
    test_output_excerpt: str = Field(default="", max_length=MAX_TEST_EXCERPT_CHARS)
    test_output_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    change_summary: str = Field(default="", max_length=MAX_SUMMARY_CHARS)
    agent_claim_matched: bool = False


class CodingTaskResult(BaseModel):
    """Result envelope returned by a CodingAgentAdapter (untrusted until verified)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: UUID
    agent_id: str = Field(min_length=1, max_length=64)
    agent_version: str = Field(min_length=1, max_length=64)
    simulated: bool
    status: CodingTaskStatus
    claimed_success: bool
    summary: str = Field(default="", max_length=MAX_SUMMARY_CHARS)
    proposed_changes: tuple[ProposedFileChange, ...] = ()
    telemetry: CodingExecutionTelemetry
    verification: CodingVerificationResult | None = None
    error_code: str | None = None
    trust: Literal["untrusted"] = "untrusted"

    def digest(self) -> str:
        encoded = dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()


class CodingAgentAdapter(Protocol):
    """Provider-neutral interface implemented by fixture and future real coding agents."""

    def capabilities(self) -> CodingAgentCapabilities: ...

    def discover(self) -> CodingAgentDiscovery: ...

    async def execute(
        self,
        request: CodingTaskRequest,
        workspace_dir: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> CodingTaskResult: ...


_REAL_AGENT_METADATA: dict[str, tuple[str, str, str | None, str, str]] = {
    "codex": (
        "OpenAI Codex CLI",
        "openai",
        "mxc (native Windows backend; unverified)",
        "https://developers.openai.com/codex/cli/",
        "Recommended P3-04B candidate; install manually with owner approval after ADR-0013 review.",
    ),
    "gemini_cli": (
        "Google Gemini CLI",
        "google",
        None,
        "https://github.com/google-gemini/gemini-cli",
        "Optional Node/npm package; container sandbox deferred (no Docker ADR).",
    ),
    "claude_code": (
        "Anthropic Claude Code",
        "anthropic",
        None,
        "https://docs.anthropic.com/en/docs/claude-code",
        "Optional vendor CLI; adds a 4th cloud vendor billing pipeline.",
    ),
    "antigravity": (
        "Google Antigravity CLI",
        "google",
        None,
        "https://antigravity.google/docs",
        "Interactive local session coupling; not eligible for scrubbed headless execution.",
    ),
}


class DisabledRealCodingAgentAdapter:
    """Fail-closed adapter for real coding agents while OS isolation is uncommissioned."""

    def __init__(self, agent_id: str, *, discovery: CodingAgentDiscovery | None = None) -> None:
        if agent_id not in _REAL_AGENT_METADATA:
            raise CodingAgentError("AGENT_UNSUPPORTED", f"Unsupported coding agent: {agent_id}")
        self._agent_id = agent_id
        self._discovery = discovery

    def capabilities(self) -> CodingAgentCapabilities:
        display_name, vendor, sandbox, _docs, _hint = _REAL_AGENT_METADATA[self._agent_id]
        return CodingAgentCapabilities(
            agent_id=self._agent_id,
            display_name=display_name,
            provider_vendor=vendor,
            supports_programmatic_exec=True,
            supports_structured_output=True,
            supports_workspace_restriction=True,
            supports_cancellation=True,
            native_windows_sandbox=sandbox,
            requires_network=True,
            simulated=False,
            capability_state="blocked",
            os_isolation_verified=False,
            supported_actions=("inspect", "propose_patch", "run_verification_tests"),
            blocked_reason="AGENT_ISO_UNCOMMISSIONED",
        )

    def discover(self) -> CodingAgentDiscovery:
        if self._discovery is not None:
            return self._discovery
        display_name, _vendor, _sandbox, docs, hint = _REAL_AGENT_METADATA[self._agent_id]
        return CodingAgentDiscovery(
            agent_id=self._agent_id,
            display_name=display_name,
            capability_state="not_installed",
            trust_verified=False,
            os_isolation_verified=False,
            execution_permitted=False,
            simulated=False,
            install_hint=hint,
            official_docs_url=docs,
        )

    async def execute(
        self,
        request: CodingTaskRequest,
        workspace_dir: Path,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> CodingTaskResult:
        _ = (request, workspace_dir, cancel_event)
        raise CodingAgentError(
            "AGENT_ISO_UNCOMMISSIONED",
            f"Real coding agent '{self._agent_id}' is blocked until AGENT-ISO-01 and "
            "AGENT-ISO-02 OS isolation passes in P3-04B.",
        )
