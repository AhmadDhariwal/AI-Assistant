"""Controlled offline sources (allowlisted workspace text and fixtures) plus RETRIEVE-03 gate."""

from __future__ import annotations

import ipaddress
import os
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Literal, Protocol
from urllib.parse import urlparse, urlsplit

from pydantic import Field

from ai_assistant.llm.contracts import Classification, Contract
from ai_assistant.llm.privacy import (
    contains_credential,
    contains_personal_data,
    contains_sensitive_data,
)
from ai_assistant.retrieval.contracts import (
    ExternalRetrievalRequest,
    RetrievalError,
    RetrievalQuery,
    SourceIdentity,
    SourceKind,
    TrustLabel,
)
from ai_assistant.retrieval.trust import classify_retrieved_text
from ai_assistant.tools.registry import Denied, relative_path
from ai_assistant.tools.windows_path import Identity, WindowsPathGuard

APPROVED_TEXT_SUFFIXES: frozenset[str] = frozenset(
    {".txt", ".md", ".rst", ".json", ".toml", ".yaml", ".yml", ".csv", ".py"}
)
_MAX_WALK_DEPTH = 6


def canonical_source_url(raw_url: str | None) -> str:
    """Ignore only a trailing slash, a fragment and host case. Never guess at an alias."""
    if not raw_url:
        return ""
    parsed = urlsplit(raw_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = f":{parsed.port}" if parsed.port else ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme.lower()}://{host}{port}{parsed.path.rstrip('/')}{query}"


class LoadedDocument(Contract):
    """Verified source document loaded into memory strictly within configured bounds."""

    source: SourceIdentity
    text: str = Field(repr=False)
    classes: frozenset[Classification] = Field(min_length=1)
    # Addresses observed to serve this same page. Only an extra signal when merging copies.
    pages: frozenset[str] = frozenset()


class RetrievalSource(Protocol):
    @property
    def kind(self) -> SourceKind: ...

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None,
        deadline: float,
        configured_secrets: tuple[str, ...],
    ) -> tuple[tuple[LoadedDocument, ...], int, int]: ...


def _check_control(cancel: Event | None, deadline: float) -> None:
    if cancel is not None and cancel.is_set():
        raise RetrievalError("RETRIEVAL_CANCELLED")
    if monotonic() >= deadline:
        raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")


def _map_denied(code: str) -> RetrievalError:
    mapping = {
        "PATH_DENIED": "RETRIEVAL_PATH_DENIED",
        "CHILD_OPEN_DENIED": "RETRIEVAL_PATH_DENIED",
        "ROOT_PATH_DENIED": "RETRIEVAL_PATH_DENIED",
        "ROOT_IDENTITY_MISMATCH": "RETRIEVAL_PATH_DENIED",
        "HANDLE_IDENTITY_MISMATCH": "RETRIEVAL_PATH_DENIED",
        "UNSAFE_HANDLE": "RETRIEVAL_PATH_DENIED",
        "NONLOCAL_VOLUME": "RETRIEVAL_PATH_DENIED",
        "NONCANONICAL_VOLUME": "RETRIEVAL_PATH_DENIED",
        "UNSUPPORTED_FILESYSTEM": "RETRIEVAL_PATH_DENIED",
        "CASE_SENSITIVE_DIRECTORY": "RETRIEVAL_PATH_DENIED",
        "FILE_TYPE_DENIED": "RETRIEVAL_FILE_TYPE_DENIED",
        "FILE_TOO_LARGE": "RETRIEVAL_FILE_TOO_LARGE",
        "DIRECTORY_LIMIT": "RETRIEVAL_FILE_LIMIT",
        "INVALID_TEXT": "RETRIEVAL_INVALID_TEXT",
        "CONTENT_DENIED": "RETRIEVAL_CONTENT_DENIED",
        "TOOL_DEADLINE": "RETRIEVAL_DEADLINE_EXCEEDED",
    }
    return RetrievalError(mapping.get(code, "RETRIEVAL_UNAVAILABLE"))


class WorkspaceTextSource:
    """Allowlisted local workspace UTF-8 text source backed by WindowsPathGuard."""

    def __init__(
        self,
        root: Path,
        *,
        pinned: Identity | None = None,
        approved_suffixes: frozenset[str] = APPROVED_TEXT_SUFFIXES,
        guard: WindowsPathGuard | None = None,
    ) -> None:
        if not root.is_absolute():
            raise RetrievalError("RETRIEVAL_PATH_DENIED")
        self._root = root
        self._suffixes = approved_suffixes
        self._guard = guard
        self._pinned = pinned

    @property
    def kind(self) -> SourceKind:
        return "workspace_text"

    def _ensure_guard(self) -> tuple[WindowsPathGuard, Identity]:
        if os.name != "nt":
            raise RetrievalError("RETRIEVAL_UNAVAILABLE")
        try:
            guard = self._guard or WindowsPathGuard()
            pinned = self._pinned or guard.inspect_root_for_enrollment(self._root)
        except Denied as exc:
            raise _map_denied(str(exc)) from None
        self._guard = guard
        self._pinned = pinned
        return guard, pinned

    def _read_one(
        self,
        guard: WindowsPathGuard,
        pinned: Identity,
        rel: str,
        *,
        max_bytes: int,
        configured_secrets: tuple[str, ...],
    ) -> LoadedDocument:
        try:
            result, evidence = guard.read(self._root, pinned, rel, approved_suffixes=self._suffixes)
        except Denied as exc:
            raise _map_denied(str(exc)) from None
        if evidence.length > max_bytes:
            raise RetrievalError("RETRIEVAL_FILE_TOO_LARGE")
        classes = classify_retrieved_text(
            result.text, kind="workspace_text", configured_secrets=configured_secrets
        )
        source = SourceIdentity(
            source_id=f"workspace:{rel}",
            kind="workspace_text",
            origin=f"workspace/{rel}",
            trust=TrustLabel.RETRIEVED_LOCAL_DOCUMENT,
            content_sha256=evidence.sha256,
            root_fingerprint=evidence.scope.root_identity,
            target_fingerprint=evidence.scope.target_identity,
        )
        return LoadedDocument(source=source, text=result.text, classes=classes)

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None,
        deadline: float,
        configured_secrets: tuple[str, ...],
    ) -> tuple[tuple[LoadedDocument, ...], int, int]:
        _check_control(cancel, deadline)
        guard, pinned = self._ensure_guard()
        skipped = 0
        denied = 0
        docs: list[LoadedDocument] = []
        limits = query.limits

        if query.subpath is not None:
            try:
                rel = relative_path(query.subpath)
            except Denied:
                raise RetrievalError("RETRIEVAL_PATH_DENIED") from None
            # Attempt directory listing first; if not a directory, treat as an explicit file target.
            try:
                guard.list(self._root, pinned, rel)
                start_dir: str | None = rel
            except Denied as list_exc:
                code = str(list_exc)
                if code in {"CHILD_OPEN_DENIED", "UNSAFE_HANDLE", "HANDLE_IDENTITY_MISMATCH"}:
                    doc = self._read_one(
                        guard,
                        pinned,
                        rel,
                        max_bytes=limits.max_file_bytes,
                        configured_secrets=configured_secrets,
                    )
                    return (doc,), 0, 0
                raise _map_denied(code) from None
        else:
            start_dir = None

        stack: list[tuple[str | None, int]] = [(start_dir, 0)]
        while stack:
            _check_control(cancel, deadline)
            current_dir, depth = stack.pop()
            if depth > _MAX_WALK_DEPTH:
                skipped += 1
                continue
            try:
                listing = guard.list(self._root, pinned, current_dir)
            except Denied as exc:
                if current_dir is None:
                    raise _map_denied(str(exc)) from None
                denied += 1
                continue
            for name in listing.entries:
                _check_control(cancel, deadline)
                rel = name if current_dir is None else f"{current_dir}/{name}"
                try:
                    relative_path(rel)
                except Denied:
                    denied += 1
                    continue
                suffix = Path(name).suffix.lower()
                if suffix in self._suffixes:
                    if len(docs) >= limits.max_files:
                        raise RetrievalError("RETRIEVAL_FILE_LIMIT")
                    try:
                        docs.append(
                            self._read_one(
                                guard,
                                pinned,
                                rel,
                                max_bytes=limits.max_file_bytes,
                                configured_secrets=configured_secrets,
                            )
                        )
                    except RetrievalError as err:
                        if str(err) in {"RETRIEVAL_CANCELLED", "RETRIEVAL_DEADLINE_EXCEEDED"}:
                            raise
                        if str(err) in {"RETRIEVAL_FILE_TYPE_DENIED", "RETRIEVAL_FILE_TOO_LARGE"}:
                            skipped += 1
                        else:
                            denied += 1
                elif "." not in name:
                    # Potential subdirectory — descend via guarded handle listing.
                    stack.append((rel, depth + 1))
                else:
                    skipped += 1
        return tuple(docs), skipped, denied


class FixtureDocument(Contract):
    """Immutable synthetic or public offline fixture document."""

    source_id: str = Field(min_length=1, max_length=128)
    kind: Literal["synthetic_fixture", "public_fixture"] = "synthetic_fixture"
    origin: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=32768, repr=False)
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class FixtureSource:
    """In-memory deterministic source for synthetic and public offline retrieval fixtures."""

    def __init__(
        self,
        documents: tuple[FixtureDocument, ...],
        *,
        kind: Literal["synthetic_fixture", "public_fixture"] = "synthetic_fixture",
    ) -> None:
        self._documents = documents
        self._kind: Literal["synthetic_fixture", "public_fixture"] = kind

    @property
    def kind(self) -> SourceKind:
        return self._kind

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None,
        deadline: float,
        configured_secrets: tuple[str, ...],
    ) -> tuple[tuple[LoadedDocument, ...], int, int]:
        docs: list[LoadedDocument] = []
        skipped = 0
        denied = 0
        for item in self._documents:
            _check_control(cancel, deadline)
            if item.kind != self._kind:
                skipped += 1
                continue
            if len(docs) >= query.limits.max_files:
                raise RetrievalError("RETRIEVAL_FILE_LIMIT")
            raw = item.text.encode("utf-8")
            if len(raw) > query.limits.max_file_bytes:
                skipped += 1
                continue
            if any(ord(ch) < 32 and ch not in "\r\n\t" for ch in item.text):
                denied += 1
                continue
            digest = sha256(raw).hexdigest()
            if item.expected_sha256 is not None and item.expected_sha256 != digest:
                raise RetrievalError("RETRIEVAL_PROVENANCE_INVALID")
            try:
                classes = classify_retrieved_text(
                    item.text, kind=item.kind, configured_secrets=configured_secrets
                )
            except RetrievalError:
                denied += 1
                continue
            source = SourceIdentity(
                source_id=item.source_id,
                kind=item.kind,
                origin=item.origin,
                trust=TrustLabel.EXTERNAL_PUBLIC_FIXTURE,
                content_sha256=digest,
            )
            docs.append(LoadedDocument(source=source, text=item.text, classes=classes))
        return tuple(docs), skipped, denied


def _validate_external_https_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or host in {"localhost", "127.0.0.1", "::1"}
        or host.endswith(".local")
    ):
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return
    if not addr.is_global:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")


class ExternalRetrievalGate:
    """RETRIEVE-03 offline policy contract; all external adapters stay disabled in P3-02."""

    @staticmethod
    def validate_and_deny(request: ExternalRetrievalRequest, *, now: datetime) -> None:
        if now.utcoffset() is None or request.expires_at.utcoffset() is None:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if not request.explicit_intent:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if request.reuse_personal_session or request.export_credentials:
            raise RetrievalError("RETRIEVAL_TRUST_VIOLATION")
        if request.fallback_to_other_adapter:
            raise RetrievalError("RETRIEVAL_TRUST_VIOLATION")
        if not request.egress_approved or now >= request.expires_at:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        _validate_external_https_url(request.origin)
        _validate_external_https_url(request.destination)
        if not request.minimal_query.strip():
            raise RetrievalError("RETRIEVAL_QUERY_INVALID")
        if (
            contains_credential(request.minimal_query)
            or contains_sensitive_data(request.minimal_query)
            or contains_personal_data(request.minimal_query)
        ):
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
        # All four external adapters remain disabled in P3-02 even when preconditions pass.
        raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")
