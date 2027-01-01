"""Typed contracts for offline retrieval, provenance, trust labels, and context assembly."""

from datetime import datetime
from enum import StrEnum
from hashlib import sha256
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from ai_assistant.llm.contracts import Classification, Content, Contract, Provider
from ai_assistant.tools.registry import Denied, relative_path

SourceKind = Literal[
    "workspace_text", "synthetic_fixture", "public_fixture", "external_search", "external_browser"
]
ExternalAdapterKind = Literal[
    "public_search", "public_browser", "authenticated_site", "chatgpt_browser"
]


class TrustLabel(StrEnum):
    """Explicit separation of origin/authority classes for context assembly."""

    OWNER_INSTRUCTION = "owner_instruction"
    SERVER_POLICY = "server_policy"
    RETRIEVED_LOCAL_DOCUMENT = "retrieved_local_document"
    EXTERNAL_PUBLIC_FIXTURE = "external_public_fixture"
    EXTERNAL_PUBLIC_SEARCH = "external_public_search"
    EXTERNAL_PUBLIC_BROWSER = "external_public_browser"
    MODEL_GENERATED = "model_generated"
    VERIFIED_TOOL_RESULT = "verified_tool_result"


RETRIEVAL_TRUST_LABELS: frozenset[TrustLabel] = frozenset(
    {
        TrustLabel.RETRIEVED_LOCAL_DOCUMENT,
        TrustLabel.EXTERNAL_PUBLIC_FIXTURE,
        TrustLabel.EXTERNAL_PUBLIC_SEARCH,
        TrustLabel.EXTERNAL_PUBLIC_BROWSER,
    }
)


class RetrievalError(Exception):
    """Fixed public error code carrying no raw document text, query, or secret values."""


class RetrievalLimits(Contract):
    """Strict resource bounds for offline retrieval and context assembly."""

    max_files: int = Field(default=64, ge=1, le=256)
    max_file_bytes: int = Field(default=32768, ge=1, le=32768)
    max_results: int = Field(default=5, ge=1, le=12)
    max_excerpt_chars: int = Field(default=600, ge=64, le=2048)
    max_context_chars: int = Field(default=4096, ge=256, le=8192)
    deadline_seconds: float = Field(default=2.0, gt=0, le=10.0)


class RetrievalQuery(Contract):
    """Bounded, owner-scoped retrieval request over explicitly approved offline sources."""

    text: str = Field(min_length=1, max_length=512, repr=False)
    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    source_kinds: tuple[SourceKind, ...] = Field(
        default=("workspace_text", "synthetic_fixture"), min_length=1, max_length=5
    )
    subpath: str | None = Field(default=None, max_length=512)
    limits: RetrievalLimits = Field(default_factory=RetrievalLimits)

    @model_validator(mode="after")
    def validate_query(self) -> Self:
        if not self.text.strip() or any(ord(ch) < 32 and ch != "\t" for ch in self.text):
            raise ValueError("Invalid retrieval query text.")
        if len(set(self.source_kinds)) != len(self.source_kinds):
            raise ValueError("Duplicate source kinds.")
        if self.subpath is not None:
            try:
                relative_path(self.subpath)
            except Denied:
                raise RetrievalError("RETRIEVAL_PATH_DENIED") from None
        return self


class SourceIdentity(Contract):
    """Immutable source provenance record bound to content digest and trust label."""

    source_id: str = Field(min_length=1, max_length=256)
    kind: SourceKind
    origin: str = Field(min_length=1, max_length=256)
    trust: TrustLabel
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    root_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    target_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    source_url: str | None = Field(default=None, max_length=2048)
    retrieved_at: datetime | None = None

    @model_validator(mode="after")
    def match_kind_and_trust(self) -> Self:
        if self.trust not in RETRIEVAL_TRUST_LABELS:
            raise ValueError("Retrieved sources must carry a data-only retrieval trust label.")
        expected_map = {
            "workspace_text": TrustLabel.RETRIEVED_LOCAL_DOCUMENT,
            "synthetic_fixture": TrustLabel.EXTERNAL_PUBLIC_FIXTURE,
            "public_fixture": TrustLabel.EXTERNAL_PUBLIC_FIXTURE,
            "external_search": TrustLabel.EXTERNAL_PUBLIC_SEARCH,
            "external_browser": TrustLabel.EXTERNAL_PUBLIC_BROWSER,
        }
        if self.trust != expected_map[self.kind]:
            raise ValueError("Source trust label does not match source kind.")
        if self.kind in {"external_search", "external_browser"}:
            if not self.source_url or self.retrieved_at is None:
                raise ValueError("External sources require source_url and retrieved_at metadata.")
            if self.retrieved_at.utcoffset() is None:
                raise ValueError("External retrieved_at timestamp must be timezone-aware.")
        if self.source_url is not None and any(ord(ch) < 32 for ch in self.source_url):
            raise ValueError("Control characters are forbidden in source_url.")
        if any(ord(ch) < 32 for ch in self.source_id + self.origin):
            raise ValueError("Control characters are forbidden in provenance metadata.")
        return self


class ExcerptLocation(Contract):
    """Exact 1-based line and 0-based character span within a retrieved source."""

    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if self.end_line < self.start_line or self.end_char <= self.start_char:
            raise ValueError("Invalid excerpt span.")
        return self


class RetrievedExcerpt(Contract):
    """Verified excerpt carrying digest-checked text, classification, and advisory signals."""

    source: SourceIdentity
    location: ExcerptLocation
    text: str = Field(min_length=1, max_length=2048, repr=False)
    excerpt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    classes: frozenset[Classification] = Field(min_length=1)
    score: int = Field(ge=1)
    matched_terms: tuple[str, ...] = Field(min_length=1, max_length=32)
    injection_signals: tuple[str, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def verify_integrity_and_class(self) -> Self:
        actual = sha256(self.text.encode("utf-8")).hexdigest()
        if actual != self.excerpt_sha256:
            raise ValueError("Excerpt digest does not match excerpt content.")
        if (
            self.source.kind == "workspace_text"
            and Classification.WORKSPACE_SOURCE not in self.classes
        ):
            raise ValueError("Workspace excerpts must carry WORKSPACE_SOURCE classification.")
        if (
            self.source.kind == "synthetic_fixture"
            and Classification.SYNTHETIC_TEST not in self.classes
        ):
            raise ValueError("Synthetic fixtures must carry SYNTHETIC_TEST classification.")
        if self.source.kind == "public_fixture" and Classification.PUBLIC not in self.classes:
            raise ValueError("Public fixtures must carry PUBLIC classification.")
        if self.source.kind in {"external_search", "external_browser"} and not (
            self.classes & {Classification.PUBLIC, Classification.SYNTHETIC_TEST}
        ):
            raise ValueError("External sources must carry PUBLIC or SYNTHETIC_TEST classification.")
        return self


class SourceCitation(Contract):
    """Compact provenance reference surfaced alongside assistant answers."""

    citation_id: str = Field(pattern=r"^src-[1-9][0-9]{0,2}$")
    source_id: str = Field(min_length=1, max_length=256)
    origin: str = Field(min_length=1, max_length=256)
    trust: TrustLabel
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    excerpt_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_url: str | None = Field(default=None, max_length=2048)
    retrieved_at: datetime | None = None


class RetrievalBundle(Contract):
    """Deterministic output of an offline retrieval scan."""

    query_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["matched", "insufficient", "unavailable"]
    excerpts: tuple[RetrievedExcerpt, ...] = ()
    citations: tuple[SourceCitation, ...] = ()
    scanned_sources: int = Field(default=0, ge=0)
    skipped_sources: int = Field(default=0, ge=0)
    denied_sources: int = Field(default=0, ge=0)
    insufficient_reason: str | None = None


class AssembledContext(Contract):
    """Provenance-preserving context separating policy, owner input, and data-only excerpts."""

    instructions: Content = Field(repr=False)
    owner_message: Content = Field(repr=False)
    retrieved_content: Content | None = Field(default=None, repr=False)
    citations: tuple[SourceCitation, ...] = ()
    classes: frozenset[Classification] = Field(min_length=1)
    context_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["matched", "insufficient", "unavailable"]
    total_chars: int = Field(ge=0)
    has_injection_signals: bool = False


class RetrievalAnswer(Contract):
    """Grounded orchestrator result with provenance citations and zero implicit tool actions."""

    status: Literal["answered", "insufficient", "unavailable"]
    text: str = Field(repr=False)
    citations: tuple[SourceCitation, ...] = ()
    excerpts: tuple[RetrievedExcerpt, ...] = ()
    provider: Provider | None = None
    model: str | None = None
    context_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    injection_signals_observed: bool = False
    request_id: str | None = Field(default=None, repr=False)
    attempt_id: UUID | None = None


class ExternalRetrievalRequest(Contract):
    """RETRIEVE-03 offline contract for future disabled external research adapters."""

    adapter: ExternalAdapterKind
    explicit_intent: bool
    origin: str = Field(min_length=1, max_length=256)
    destination: str = Field(min_length=1, max_length=256)
    minimal_query: str = Field(min_length=1, max_length=256, repr=False)
    scope: str = Field(min_length=1, max_length=128)
    expires_at: datetime
    egress_approved: bool = False
    reuse_personal_session: bool = False
    export_credentials: bool = False
    fallback_to_other_adapter: bool = False
