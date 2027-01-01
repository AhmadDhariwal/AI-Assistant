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

# Never two ``\s*`` around an optional quote: a long run of spaces would then take quadratic time.
_CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?<![\w.-])\.env(?:\b|$)|"
    r"\b(?:bearer\s+[a-z0-9_./+=-]+|sk-[a-z0-9_-]{12,}|AIza[a-z0-9_-]{20,}|tvly-[a-z0-9_-]{12,}|"
    r"(?:[a-z0-9_]*(?:api[_-]?key|password|token|secret)|authorization|cookie)"
    r"\s*(?:[\"']\s*)?[:=]\s*\S+)",
    re.IGNORECASE,
)
_SSN = re.compile(r"(?<![0-9A-Fa-f-])\d{3}-\d{2}-\d{4}(?![0-9A-Fa-f-])")
_SENSITIVE_MARKER = re.compile(
    r"\b(?:ssn|social\s+security|passport(?:\s+number)?|cvv|cvc|iban|routing\s+number|"
    r"bank\s+account|credit\s+card|debit\s+card)\s*(?:[\"']\s*)?[:=#]\s*\S+",
    re.IGNORECASE,
)
_CARD_CANDIDATE = re.compile(r"(?<![0-9A-Za-z])(?:\d[ -]?){13,19}(?![0-9A-Za-z])")
_WORD_CHAR = re.compile(r"\w")
_EMAIL_LOCAL_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._%+-"
)
_EMAIL_DOMAIN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-")
_ASCII_LETTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
_ASCII_WORD = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
_PHONE = re.compile(
    r"(?<![0-9A-Fa-f-])(?:\+\d{1,3}[\s.-])?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9A-Fa-f-])"
)
_WINDOWS_PROFILE_PATH = re.compile(r"(?i)(?:^|[\s\"'(=])[a-z]:[/\\]users[/\\][^\s/\\\"']+")
_LIVE_FIXTURES = frozenset({Classification.SYNTHETIC_TEST, Classification.PUBLIC})


def _luhn_valid(digits: str) -> bool:
    if not 13 <= len(digits) <= 19 or not digits.isdigit():
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = ord(char) - 48
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def contains_credential(text: str) -> bool:
    return _CREDENTIAL.search(text) is not None


def contains_sensitive_data(text: str) -> bool:
    if _SSN.search(text) is not None or _SENSITIVE_MARKER.search(text) is not None:
        return True
    for match in _CARD_CANDIDATE.finditer(text):
        digits = "".join(ch for ch in match.group(0) if ch.isdigit())
        if _luhn_valid(digits):
            return True
    return False


def _is_word_char(char: str) -> bool:
    return char in _ASCII_WORD or (ord(char) > 127 and _WORD_CHAR.match(char) is not None)


def _contains_email(text: str) -> bool:
    """Linear-time equivalent of ``\\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}\\b``.

    Anchoring on ``@`` scans each local-part and domain-part character at most once, avoiding
    quadratic backtracking on long word/punctuation runs such as ``'a.' * 5000``.
    """
    length = len(text)
    pos = 0
    while True:
        at = text.find("@", pos)
        if at < 0:
            return False
        pos = at + 1
        if (
            at == 0
            or at + 4 >= length
            or text[at - 1] not in _EMAIL_LOCAL_CHARS
            or text[at + 1] not in _EMAIL_DOMAIN_CHARS
        ):
            continue
        left = at - 1
        while left > 0 and text[left - 1] in _EMAIL_LOCAL_CHARS:
            left -= 1
        prev_word = left > 0 and _is_word_char(text[left - 1])
        has_local = False
        for index in range(left, at):
            cur_word = text[index] in _ASCII_WORD
            if cur_word != prev_word:
                has_local = True
                break
            prev_word = cur_word
        if not has_local:
            continue
        right = at + 2
        while right < length and text[right] in _EMAIL_DOMAIN_CHARS:
            right += 1
        index = at + 2
        while index < right:
            if text[index] == ".":
                end = index + 1
                while end < right and text[end] in _ASCII_LETTERS:
                    end += 1
                if end - (index + 1) >= 2:
                    if end < right:
                        if text[end] in ".-":
                            return True
                    elif right == length or not _is_word_char(text[right]):
                        return True
                index = end
            else:
                index += 1


def contains_personal_data(text: str) -> bool:
    return (
        _contains_email(text)
        or _PHONE.search(text) is not None
        or _WINDOWS_PROFILE_PATH.search(text) is not None
    )


def classify_chat_text(text: str) -> frozenset[Classification]:
    """Conservatively classify ordinary browser chat text before cloud consent or egress."""
    classes = {Classification.USER_INSTRUCTION}
    if contains_credential(text):
        classes.add(Classification.SECRET)
    if contains_sensitive_data(text):
        classes.add(Classification.SENSITIVE)
    if contains_personal_data(text):
        classes.add(Classification.PERSONAL)
    return frozenset(classes)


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
