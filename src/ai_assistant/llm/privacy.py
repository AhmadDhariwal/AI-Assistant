"""Check trusted provenance and the exact reviewed disclosure at each send."""

import json
import re
from datetime import datetime
from hashlib import sha256

from ai_assistant.llm.contracts import (
    Classification,
    Content,
    Destination,
    GatewayError,
    Grant,
    ModelRequest,
    ToolResult,
)

_CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?<![\w.-])\.env(?:\b|$)|"
    r"\b(?:bearer\s+[a-z0-9_./+=-]+|sk-[a-z0-9_-]{12,}|AIza[a-z0-9_-]{20,}|"
    r"(?:[a-z0-9_]*(?:api[_-]?key|password|token|secret)|authorization|cookie)"
    r"\s*[\"']?\s*[:=]\s*\S+)",
    re.IGNORECASE,
)
_LIVE_FIXTURES = frozenset({Classification.SYNTHETIC_TEST, Classification.PUBLIC})


def contains_credential(text: str) -> bool:
    return _CREDENTIAL.search(text) is not None


def content_digest(content: Content) -> str:
    encoded = json.dumps(
        [content.text, content.minimized, sorted(content.classes)],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    return sha256(encoded).hexdigest()


def continuation_arguments(result: ToolResult) -> Content:
    return Content(
        scope=result.content.scope + ":arguments",
        classes=result.content.classes,
        text=json.dumps(result.proposal.arguments, sort_keys=True, allow_nan=False),
    )


def authorize(
    request: ModelRequest,
    destination: Destination,
    grants: tuple[Grant, ...],
    now: datetime,
    *,
    synthetic_only: bool = False,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Only caller-reviewed fields can contribute text to a provider message."""
    if now.utcoffset() is None or not 1 <= len(request.messages) <= 64:
        raise GatewayError("INVALID_CONTEXT")

    def disclose(content: Content) -> str:
        classes = content.classes
        if (
            classes & {Classification.SECRET, Classification.SENSITIVE}
            or contains_credential(content.text)
            or (synthetic_only and not classes <= _LIVE_FIXTURES)
        ):
            raise GatewayError("EGRESS_DENIED")
        value = content.minimized if content.minimized is not None else content.text
        if not value.strip() or contains_credential(value):
            raise GatewayError("EGRESS_DENIED")
        if Classification.PERSONAL in classes and (
            content.minimized is None
            or len(content.minimized.encode("utf-8")) >= len(content.text.encode("utf-8"))
        ):
            raise GatewayError("REDACTION_REQUIRED")
        if destination.provider == "mock" and classes <= {
            Classification.USER_INSTRUCTION,
            Classification.SYNTHETIC_TEST,
        }:
            return value
        digest = content_digest(content)
        if any(
            grant.destination == destination
            and grant.purpose == request.purpose
            and grant.subject == request.subject
            and grant.owner == request.owner
            and grant.scope == content.scope
            and grant.digest == digest
            and classes <= grant.classes
            and grant.expires_at.utcoffset() is not None
            and now < grant.expires_at
            and (
                destination.provider != "gemini"
                or not classes - _LIVE_FIXTURES
                or grant.paid_privacy_verified
            )
            for grant in grants
        ):
            return value
        raise GatewayError("EGRESS_DENIED")

    instructions = disclose(request.instructions) if request.instructions else None
    history = tuple(disclose(message.content) for message in request.messages)
    result = None
    if request.continuation is not None:
        disclose(continuation_arguments(request.continuation))
        result = disclose(request.continuation.content)
    return instructions, history, result
