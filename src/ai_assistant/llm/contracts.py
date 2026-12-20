"""Provider-neutral text, typed proposals, and usage contracts."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class GatewayError(Exception):
    """The message is a fixed public code and carries no SDK or payload data."""


class Classification(StrEnum):
    SYNTHETIC_TEST = "SYNTHETIC_TEST"
    PUBLIC = "PUBLIC"
    USER_INSTRUCTION = "USER_INSTRUCTION"
    WORKSPACE_SOURCE = "WORKSPACE_SOURCE"
    PERSONAL = "PERSONAL"
    SENSITIVE = "SENSITIVE"
    SECRET = "SECRET/CREDENTIAL"


CloudProvider = Literal["openai", "gemini", "deepseek"]
Provider = Literal["direct", "mock", "ollama", "openai", "gemini", "deepseek"]
LiveCase = Literal["LIVE-01", "LIVE-02", "LIVE-03"]
Purpose = Literal["conversation", "planning", "LIVE-01", "LIVE-02", "LIVE-03"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class Destination(Contract):
    provider: Provider
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")

    @property
    def cloud_provider(self) -> CloudProvider:
        if self.provider not in {"openai", "gemini", "deepseek"}:
            raise GatewayError("DESTINATION_DENIED")
        return self.provider

    @property
    def endpoint(self) -> str:
        return {
            "direct": "inherited-pipe",
            "mock": "offline",
            "ollama": "http://127.0.0.1:11434/v1",
            "openai": "https://api.openai.com/v1",
            "gemini": "https://generativelanguage.googleapis.com/v1beta",
            "deepseek": "https://api.deepseek.com",
        }[self.provider]

    @model_validator(mode="after")
    def locality(self) -> "Destination":
        if self.provider in {"ollama", "direct"} and (
            ":" not in self.model or "cloud" in self.model.lower()
        ):
            raise ValueError("An enrolled local model tag is required.")
        if self.provider not in {"ollama", "direct"} and ":" in self.model:
            raise ValueError("Unsupported model identifier.")
        return self


class Content(Contract):
    text: str = Field(min_length=1, max_length=32768, repr=False)
    classes: frozenset[Classification] = Field(min_length=1)
    scope: str = Field(min_length=1, max_length=128, repr=False)
    minimized: str | None = Field(default=None, max_length=32768, repr=False)


class Message(Contract):
    role: Literal["user", "assistant"]
    content: Content = Field(repr=False)


class Grant(Contract):
    destination: Destination
    purpose: Purpose
    subject: UUID
    owner: str = Field(min_length=1, max_length=128, repr=False)
    scope: str = Field(min_length=1, max_length=128, repr=False)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    classes: frozenset[Classification] = Field(min_length=1)
    expires_at: datetime
    review_ref: UUID
    paid_privacy_verified: bool = False


class Meter(Contract):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    reasoning_output_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @model_validator(mode="after")
    def subdivisions(self) -> "Meter":
        if (
            self.cached_input_tokens + self.cache_write_tokens > self.input_tokens
            or self.reasoning_output_tokens > self.output_tokens
        ):
            raise ValueError("Invalid usage subdivision.")
        return self


class ToolProposal(Contract):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    call_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    arguments: dict[str, JsonValue] = Field(repr=False)


class ToolResult(Contract):
    proposal: ToolProposal
    content: Content = Field(repr=False)


class ModelReply(Contract):
    text: str = Field(default="", max_length=65536, repr=False)
    structured: dict[str, JsonValue] | None = Field(default=None, repr=False)
    proposals: tuple[ToolProposal, ...] = Field(default=(), max_length=10, repr=False)
    usage: Meter
    request_id: str | None = Field(default=None, repr=False)
    attempt_id: UUID | None = None


@dataclass(frozen=True, repr=False)
class Shape:
    name: str
    schema: type[BaseModel]


@dataclass(frozen=True, repr=False)
class ModelRequest:
    owner: str
    subject: UUID
    purpose: Purpose
    messages: tuple[Message, ...]
    task: bool = False
    instructions: Content | None = None
    tools: tuple[Shape, ...] = ()
    output: Shape | None = None
    continuation: ToolResult | None = None
