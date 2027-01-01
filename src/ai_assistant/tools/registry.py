"""Trusted registry, canonical relative paths, and bounded result schemas."""

import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.records import Document

Risk = Literal["R0", "R1", "R2", "R3", "R4"]
Boundary = Literal["none", "workspace", "git", "indicator_fixture", "coding_workspace", "computer"]
_PATH_PART = re.compile(r"[A-Za-z0-9_. -]{1,128}", re.ASCII)
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])", re.IGNORECASE)
_PRIVATE = {
    ".git",
    ".gitmodules",
    ".gitattributes",
    ".gitignore",
    ".gitconfig",
    ".ssh",
    ".aws",
    ".codex",
    ".agents",
    ".gnupg",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "known_hosts",
    "secrets",
    "secret",
    "tokens",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
}
_KEY_EXT = {".pem", ".key", ".pfx", ".p12", ".kdbx", ".ppk"}
_JSON = TypeAdapter(Document)


class Denied(RuntimeError):
    """Carries only a constant policy or candidate error code."""


def relative_path(value: str) -> str:
    if not 1 <= len(value) <= 512 or len(value.split("/")) > 24:
        raise Denied("PATH_DENIED")
    for component in value.split("/"):
        lower = component.lower()
        stem = lower.partition(".")[0].rstrip(" ")
        if (
            not _PATH_PART.fullmatch(component)
            or component.startswith(" ")
            or component.endswith((".", " "))
            or _DEVICE.fullmatch(stem)
            or lower in _PRIVATE
            or stem in _PRIVATE
            or lower.startswith((".env", ".git", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"))
            or any(lower.endswith(ext) for ext in _KEY_EXT)
            or contains_credential(component)
        ):
            raise Denied("PATH_DENIED")
    return value


class ToolSchema(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)


Relative = Annotated[str, AfterValidator(relative_path)]


class Empty(ToolSchema):
    pass


class ReadArgs(ToolSchema):
    path: Relative


class ListArgs(ToolSchema):
    path: Relative | None = None


class SafeMetadata(ToolSchema):
    status: Literal["ok"]


class TextResult(ToolSchema):
    text: str = Field(max_length=32768, repr=False)
    trust: Literal["untrusted"] = "untrusted"


class NamesResult(ToolSchema):
    entries: tuple[Relative, ...] = Field(max_length=256, repr=False)
    trust: Literal["untrusted"] = "untrusted"


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    arguments: type[ToolSchema]
    output: type[ToolSchema]
    risk: Risk
    boundary: Boundary
    byte_limit: int
    seconds: int
    enabled: bool = False
    version: str = "1"
    retry: Literal["never", "verified_no_effect"] = "never"

    def parse(self, value: Document) -> Document:
        try:
            parsed = self.arguments.model_validate(value)
            return _JSON.validate_python(parsed.model_dump(mode="json", exclude_none=True))
        except ValidationError:
            raise Denied("TOOL_ARGUMENTS_INVALID") from None


class ToolRegistry:
    def __init__(self, tools: tuple[Tool, ...]) -> None:
        self._tools = MappingProxyType({item.name: item for item in tools})
        if len(self._tools) != len(tools):
            raise ValueError("Duplicate tool IDs.")

    def resolve(self, name: str, version: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None or tool.version != version:
            raise Denied("UNKNOWN_TOOL")
        return tool

    def extended(self, tools: tuple[Tool, ...]) -> "ToolRegistry":
        return ToolRegistry((*self._tools.values(), *tools))


PHASE_ONE = ToolRegistry(
    (
        Tool("system_health", Empty, SafeMetadata, "R0", "none", 256, 1, enabled=True),
        Tool("project_metadata", Empty, SafeMetadata, "R0", "none", 256, 1, enabled=True),
        Tool("scoped_fs_list", ListArgs, NamesResult, "R1", "workspace", 32768, 2),
        Tool("scoped_fs_read", ReadArgs, TextResult, "R1", "workspace", 32768, 2),
        Tool("scoped_git_status", Empty, TextResult, "R1", "git", 32768, 3),
        Tool("scoped_git_diff_names", Empty, TextResult, "R3", "git", 32768, 3),
    )
)
