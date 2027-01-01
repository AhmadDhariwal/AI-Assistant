"""Host-bound qualification checked against live observations from a trusted broker."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from json import dumps
from typing import Annotated

from pydantic import Field, StringConstraints

from ai_assistant.config import LocalProfile
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.runtime.policy_verifier import Reply, verify

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
LOCAL_TEMPERATURE = 0.2
LOCAL_TOP_P = 0.9


class RuntimeIdentity(Contract):
    host: Digest
    executable: Digest
    manifest: Digest
    inventory: Digest
    model_artifact: Digest
    configuration: Digest
    network_policy: Digest
    process_id: int = Field(gt=0)
    process_created: int = Field(gt=0)


class IsolationApproval(Contract):
    identity: RuntimeIdentity
    local_net_01_report: Digest
    local_net_02_report: Digest
    owner_decision: Digest
    issued_at: datetime
    expires_at: datetime


class RuntimeApproval(IsolationApproval):
    hw_01_report: Digest


class ObservedRuntime(Reply):
    observed: RuntimeIdentity
    observed_at: datetime
    listener_image: str
    runners: tuple["ObservedRunner", ...] = Field(max_length=8)


class ObservedRunner(Contract):
    pid: int = Field(gt=0)
    created: int = Field(gt=0)
    image: str = Field(min_length=1, max_length=1024)
    executable_sha256: Digest


class OllamaEvidence(ObservedRuntime):
    approval: RuntimeApproval


class ScreeningEvidence(ObservedRuntime):
    approval: IsolationApproval


def profile_digest(profile: LocalProfile) -> str:
    settings = {
        "profile": profile.model_dump(mode="json"),
        "adapter": "ollama-openai-chat-v1",
        "temperature": LOCAL_TEMPERATURE,
        "top_p": LOCAL_TOP_P,
        "retries": 0,
    }
    return sha256(dumps(settings, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class RuntimeAdmission:
    """Accept records only from a trusted broker and re-observe the exact runtime on use.

    No CLI flag or settings field supplies these records. Production uses the protected
    policy verifier and denies inference while it is uncommissioned.
    """

    approved: Callable[[LocalProfile], RuntimeApproval | None]
    observed: Callable[[LocalProfile], RuntimeIdentity | None]
    snapshot: Callable[[LocalProfile], OllamaEvidence] | None = None

    def require_hybrid(self) -> None:
        """Legacy Ollama WFP receipts do not attest file or parent-process isolation."""
        raise GatewayError("LOCAL_PROCESS_ISOLATION_UNVERIFIED")

    def require(self, profile: LocalProfile, now: datetime, *, manifest: str | None = None) -> None:
        try:
            if self.snapshot is None:
                approval = self.approved(profile)
                current = self.observed(profile) if approval is not None else None
            else:
                result = self.snapshot(profile)
                if abs((datetime.now(UTC) - result.observed_at).total_seconds()) > 5:
                    raise GatewayError("LOCAL_NOT_QUALIFIED")
                approval, current = result.approval, result.observed
            if current is None or approval is None or current != approval.identity:
                raise GatewayError("LOCAL_NOT_QUALIFIED")
            if (
                approval.issued_at.utcoffset() is None
                or approval.expires_at.utcoffset() is None
                or not approval.issued_at <= now < approval.expires_at
                or current.configuration != profile_digest(profile)
                or current.model_artifact != profile.artifact_sha256
                or (manifest is not None and manifest != current.manifest)
            ):
                raise GatewayError("LOCAL_NOT_QUALIFIED")
        except Exception:
            raise GatewayError("LOCAL_NOT_QUALIFIED") from None


def check_live_processes(result: ObservedRuntime) -> None:
    from contextlib import ExitStack

    from ai_assistant.desktop.session import WindowsIdentity
    from ai_assistant.runtime.windows_listener import ollama_listener_pid

    observed = result.observed
    if ollama_listener_pid() != observed.process_id:
        raise GatewayError("LOCAL_LISTENER_UNVERIFIED")
    native = WindowsIdentity()
    with ExitStack() as processes:
        for pid, created, image in (
            (observed.process_id, observed.process_created, result.listener_image),
            *((runner.pid, runner.created, runner.image) for runner in result.runners),
        ):
            pinned = native.pin(pid)
            processes.callback(pinned.close)
            identity = pinned.identity()
            if (identity.pid, identity.created, identity.image) != (pid, created, image):
                raise GatewayError("LOCAL_PROCESS_CHANGED")


def require_screening(model: str, scope: str, manifest: str, model_artifact: str) -> None:
    """Check an owner-scoped, unscored measurement grant without requiring HW-01."""
    evidence = verify("ollama_screening", model, scope, ScreeningEvidence)
    now = datetime.now(UTC)
    approval = evidence.approval
    observed = evidence.observed
    if (
        any(
            time.utcoffset() is None
            for time in (evidence.observed_at, approval.issued_at, approval.expires_at)
        )
        or not 0 <= (now - evidence.observed_at).total_seconds() <= 5
        or not approval.issued_at <= now < approval.expires_at
        or approval.identity != observed
        or observed.configuration != scope
        or observed.manifest != manifest
        or observed.model_artifact != model_artifact
    ):
        raise GatewayError("LOCAL_SCREENING_NOT_QUALIFIED")
    check_live_processes(evidence)


def production_admission() -> RuntimeAdmission:
    def snapshot(profile: LocalProfile) -> OllamaEvidence:
        result = verify("ollama", profile.model, profile_digest(profile), OllamaEvidence)
        check_live_processes(result)
        return result

    return RuntimeAdmission(lambda _: None, lambda _: None, snapshot=snapshot)
