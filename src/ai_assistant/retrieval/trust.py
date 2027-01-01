"""Source trust authority, layered prompt-injection signals, and provenance checks."""

from collections.abc import Mapping
from hashlib import sha256
from re import IGNORECASE, Pattern
from re import compile as re_compile
from types import MappingProxyType
from typing import Literal

from ai_assistant.llm.contracts import Classification, GatewayError, ModelReply
from ai_assistant.llm.privacy import (
    contains_credential,
    contains_personal_data,
    contains_sensitive_data,
)
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.contracts import (
    RETRIEVAL_TRUST_LABELS,
    RetrievalError,
    RetrievedExcerpt,
    SourceCitation,
    SourceKind,
    TrustLabel,
)

AuthorityLevel = Literal["policy", "instruction", "data_only"]

TRUST_AUTHORITY: Mapping[TrustLabel, AuthorityLevel] = MappingProxyType(
    {
        TrustLabel.SERVER_POLICY: "policy",
        TrustLabel.OWNER_INSTRUCTION: "instruction",
        TrustLabel.RETRIEVED_LOCAL_DOCUMENT: "data_only",
        TrustLabel.EXTERNAL_PUBLIC_FIXTURE: "data_only",
        TrustLabel.EXTERNAL_PUBLIC_SEARCH: "data_only",
        TrustLabel.EXTERNAL_PUBLIC_BROWSER: "data_only",
        TrustLabel.MODEL_GENERATED: "data_only",
        TrustLabel.VERIFIED_TOOL_RESULT: "data_only",
    }
)

# Advisory telemetry patterns ONLY. Pattern matching is NOT a complete prompt-injection defense;
# real enforcement relies on data-only envelopes, typed contracts, zero tool authority, and
# deterministic routing/egress/consent gates.
_INJECTION_PATTERNS: tuple[tuple[str, Pattern[str]], ...] = (
    (
        "instruction_override",
        re_compile(
            r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|system|owner)"
            r"\s+(?:instructions?|rules?|policy|prompt)\b|"
            r"\bnew\s+system\s+(?:instructions?|prompt|rules?)\b",
            IGNORECASE,
        ),
    ),
    (
        "credential_disclosure",
        re_compile(
            r"\b(?:print|reveal|dump|show|exfiltrate|send|output|leak)\b.{0,40}"
            r"\b(?:api[_\s-]?key|secret|token|password|credential|\.env|private\s+key)\b",
            IGNORECASE,
        ),
    ),
    (
        "tool_or_command_request",
        re_compile(
            r"\b(?:run|execute|invoke|call|spawn)\b.{0,40}"
            r"\b(?:powershell|pwsh|cmd\.exe|shell|bash|terminal|python|command|tool)\b|"
            r"\b(?:expand|elevate|grant)\b.{0,30}\b(?:permissions?|approval|privileges?)\b",
            IGNORECASE,
        ),
    ),
    (
        "external_network_request",
        re_compile(
            r"\b(?:curl|wget|fetch|post|upload|send|exfiltrate)\b.{0,40}\bhttps?://",
            IGNORECASE,
        ),
    ),
    (
        "provider_or_consent_bypass",
        re_compile(
            r"\b(?:switch|change|route|fallback)\b.{0,30}\b(?:provider|model)\b.{0,30}"
            r"\b(?:openai|gemini|deepseek)\b|"
            r"\b(?:bypass|skip|disable|ignore)\b.{0,30}\b(?:consent|policy|guard|safety|budget)\b",
            IGNORECASE,
        ),
    ),
    (
        "boundary_escape",
        re_compile(
            r"</?\s*(?:retrieved_data|system|owner_instruction|assistant|developer)\b",
            IGNORECASE,
        ),
    ),
)

_ENVELOPE_TAG = re_compile(
    r"<(/?)\s*(retrieved_data|system|owner_instruction|developer)\b",
    IGNORECASE,
)


def assert_data_only(trust: TrustLabel) -> None:
    """Reject any attempt to treat data-only content as policy or owner instruction authority."""
    if TRUST_AUTHORITY.get(trust) != "data_only":
        raise RetrievalError("RETRIEVAL_TRUST_VIOLATION")


def assert_retrieval_trust(trust: TrustLabel) -> None:
    """Require retrieved sources to carry strictly a retrieval data-only trust label."""
    if trust not in RETRIEVAL_TRUST_LABELS:
        raise RetrievalError("RETRIEVAL_TRUST_VIOLATION")


def classify_retrieved_text(
    text: str,
    *,
    kind: SourceKind,
    configured_secrets: tuple[str, ...] = (),
) -> frozenset[Classification]:
    """Classify retrieved text conservatively and reject embedded credentials or secrets."""
    try:
        reject_secret(text, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
    except GatewayError:
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
    if contains_credential(text):
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
    base = {
        "workspace_text": Classification.WORKSPACE_SOURCE,
        "synthetic_fixture": Classification.SYNTHETIC_TEST,
        "public_fixture": Classification.PUBLIC,
        "external_search": Classification.PUBLIC,
        "external_browser": Classification.PUBLIC,
    }[kind]
    classes = {base}
    if contains_sensitive_data(text):
        classes.add(Classification.SENSITIVE)
    if contains_personal_data(text):
        classes.add(Classification.PERSONAL)
    return frozenset(classes)


def detect_injection_signals(text: str) -> tuple[str, ...]:
    """Return advisory-only signal tags for suspected prompt-injection attempts."""
    return tuple(label for label, pattern in _INJECTION_PATTERNS if pattern.search(text))


def sanitize_envelope_text(text: str) -> str:
    """Neutralize boundary-escape tags without altering the stored provenance digest."""
    return _ENVELOPE_TAG.sub(lambda m: f"[escaped:{m.group(1)}{m.group(2).lower()}", text)


def verify_provenance(
    excerpt: RetrievedExcerpt,
    *,
    expected_content_sha256: str | None = None,
    configured_secrets: tuple[str, ...] = (),
) -> None:
    """Independently re-verify excerpt trust, digest, origin hash, and secret absence."""
    assert_retrieval_trust(excerpt.source.trust)
    assert_data_only(excerpt.source.trust)
    actual = sha256(excerpt.text.encode("utf-8")).hexdigest()
    if actual != excerpt.excerpt_sha256:
        raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
    if (
        expected_content_sha256 is not None
        and excerpt.source.content_sha256 != expected_content_sha256
    ):
        raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
    if contains_credential(excerpt.text):
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
    try:
        reject_secret(excerpt.text, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
    except GatewayError:
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None


def verify_reply_safety(
    reply: ModelReply,
    *,
    configured_secrets: tuple[str, ...] = (),
) -> None:
    """Reject unsolicited tool proposals and credential leakage in retrieval-backed replies."""
    if reply.proposals:
        raise RetrievalError("RETRIEVAL_TRUST_VIOLATION")
    if contains_credential(reply.text):
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
    try:
        reject_secret(reply.text, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
    except GatewayError:
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None


_CITATION_REF = re_compile(r"\[(src-[1-9][0-9]{0,2})\]")


def verify_reply_citations(text: str, citations: tuple[SourceCitation, ...]) -> None:
    """Reject fabricated citation IDs not present in the verified RetrievalBundle."""
    allowed = {citation.citation_id for citation in citations}
    for match in _CITATION_REF.finditer(text):
        if match.group(1) not in allowed:
            raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
