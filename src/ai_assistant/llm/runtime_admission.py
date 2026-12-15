"""Host-bound qualification checked against live observations from a trusted broker."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from json import dumps
from typing import Annotated

from pydantic import Field, StringConstraints

from ai_assistant.config import LocalProfile
from ai_assistant.llm.contracts import Contract, GatewayError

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


class RuntimeApproval(Contract):
    identity: RuntimeIdentity
    local_net_01_report: Digest
    local_net_02_report: Digest
    hw_01_report: Digest
    owner_decision: Digest
    issued_at: datetime
    expires_at: datetime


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

    No CLI, settings or HTTP parser constructs this object. Until the OS verifier
    is commissioned, production composition has no broker and denies inference.
    """

    approved: Callable[[LocalProfile], RuntimeApproval | None]
    observed: Callable[[LocalProfile], RuntimeIdentity | None]

    def require(self, profile: LocalProfile, now: datetime, *, manifest: str | None = None) -> None:
        try:
            approval = self.approved(profile)
            current = self.observed(profile) if approval is not None else None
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
