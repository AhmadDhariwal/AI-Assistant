"""Orchestrate offline retrieval, trust-preserving routing, and ModelGateway dispatch."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import httpx

from ai_assistant.config import LocalProfile, Settings
from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.llm.adapters import Delta, MockHandler
from ai_assistant.llm.contracts import (
    Destination,
    GatewayError,
    Grant,
    Message,
    ModelRequest,
    Purpose,
)
from ai_assistant.llm.local_isolation import LocalIsolationBoundary
from ai_assistant.llm.pricing import Pricing
from ai_assistant.llm.privacy import content_digest
from ai_assistant.llm.profiles import ReviewedDirectProfile
from ai_assistant.llm.routing import Candidate, route
from ai_assistant.retrieval.contracts import (
    AssembledContext,
    RetrievalAnswer,
    RetrievalBundle,
    RetrievalError,
    RetrievalQuery,
)
from ai_assistant.retrieval.search import assemble_context, retrieve_from_sources
from ai_assistant.retrieval.sources import RetrievalSource
from ai_assistant.retrieval.trust import verify_reply_citations, verify_reply_safety
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

if TYPE_CHECKING:
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.gateway import ChatAuthorization, ModelGateway


class RetrievalOrchestrator:
    """Coordinate bounded retrieval and trust-isolated ModelGateway calls."""

    def __init__(
        self,
        database: Database,
        gateway: ModelGateway,
        sources: Sequence[RetrievalSource],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        secrets: tuple[str, ...] = (),
    ) -> None:
        self._db = database
        self._gateway = gateway
        self._sources = tuple(sources)
        self._clock = clock
        self._secrets = secrets

    def _check_admission(self, query: RetrievalQuery) -> None:
        try:
            self._db.execution_gate.check_subject(query.subject)
        except StopActive:
            raise GatewayError("STOP_ACTIVE") from None

        def check_stop(connection: sqlite3.Connection) -> None:
            control = TaskRecords(connection).controls()
            if control.stop_latched or control.restore_pending:
                raise GatewayError("STOP_ACTIVE")

        self._db.read(check_stop)

    def _audit(
        self,
        actor: str,
        event_code: str,
        query: RetrievalQuery,
        refs: tuple[str, ...],
    ) -> None:
        self._db.write(
            lambda connection: TaskRecords(connection).append_audit(
                AuditEntry(
                    actor=actor,
                    event_code=event_code,
                    request_id=str(query.subject),
                    evidence_refs=refs,
                    occurred_at=self._clock().astimezone(UTC),
                )
            )
        )

    def retrieve(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None = None,
    ) -> RetrievalBundle:
        """Retrieve verified excerpts outside DB transactions and record redacted audit metadata."""
        self._check_admission(query)
        try:
            bundle = retrieve_from_sources(
                query,
                self._sources,
                cancel=cancel,
                configured_secrets=self._secrets,
            )
        except RetrievalError as exc:
            self._audit(query.owner, "retrieval_denied", query, (str(exc),))
            raise
        has_signals = any(bool(item.injection_signals) for item in bundle.excerpts)
        event_code = {
            "matched": "retrieval_matched",
            "insufficient": "retrieval_insufficient",
            "unavailable": "retrieval_unavailable",
        }[bundle.status]
        self._audit(
            query.owner,
            event_code,
            query,
            (
                bundle.query_sha256[:16],
                bundle.status,
                f"excerpts:{len(bundle.excerpts)}",
                f"signals:{int(has_signals)}",
            ),
        )
        return bundle

    @staticmethod
    def build_request(
        query: RetrievalQuery,
        context: AssembledContext,
        *,
        purpose: Purpose = "conversation",
    ) -> ModelRequest:
        """Build a zero-tool ModelRequest with separated policy, owner query, and retrieved data."""
        messages: list[Message] = [Message(role="user", content=context.owner_message)]
        if context.retrieved_content is not None:
            messages.append(Message(role="user", content=context.retrieved_content))
        return ModelRequest(
            owner=query.owner,
            subject=query.subject,
            purpose=purpose,
            messages=tuple(messages),
            instructions=context.instructions,
            tools=(),  # Retrieved turns NEVER grant tool execution or proposal authority.
        )

    async def synthesize_bundle(
        self,
        query: RetrievalQuery,
        bundle: RetrievalBundle,
        *,
        selected: Destination | None = None,
        local: Candidate | None = None,
        cloud: Candidate | None = None,
        authorized_cloud: Destination | None = None,
        grants: tuple[Grant, ...] = (),
        settings: Settings | None = None,
        local_profile: LocalProfile | None = None,
        local_handler: MockHandler | None = None,
        local_boundary: LocalIsolationBoundary | None = None,
        direct_profile: ReviewedDirectProfile | None = None,
        direct_runtime: DirectRuntime | None = None,
        cloud_pricing: Pricing | None = None,
        cloud_auth: ChatAuthorization | None = None,
        expected_version: int | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
        cancel: Event | None = None,
        delta: Delta | None = None,
        compact_wire: bool = False,
        source_hashes: Mapping[str, str] | None = None,
    ) -> RetrievalAnswer:
        """Re-verify a RetrievalBundle and run deterministic route -> ModelGateway -> checks."""
        self._check_admission(query)
        if cancel is not None and cancel.is_set():
            raise RetrievalError("RETRIEVAL_CANCELLED")
        if bundle.status != "matched":
            message = (
                "No eligible approved retrieval source is available for this request."
                if bundle.status == "unavailable"
                else "Insufficient verified information in approved sources to answer this query."
            )
            return RetrievalAnswer(status=bundle.status, text=message)

        context = assemble_context(
            query,
            bundle,
            source_hashes=source_hashes,
            configured_secrets=self._secrets,
            compact_wire=compact_wire,
        )
        request = self.build_request(query, context)

        # Routing depends strictly on owner selection, server candidates, and cloud consent —
        # NEVER on retrieved document contents.
        decision = route(
            request,
            local=local,
            cloud=cloud,
            authorized_cloud=authorized_cloud,
            selected=selected,
        )
        if decision.kind != "model" or decision.model is None:
            return RetrievalAnswer(
                status="unavailable",
                text="No eligible authorized model route is available for this request.",
                citations=context.citations,
                excerpts=bundle.excerpts,
                context_digest=context.context_digest,
                injection_signals_observed=context.has_injection_signals,
            )

        target = decision.model
        provider: Literal["direct", "mock", "ollama", "openai", "gemini", "deepseek"] = (
            target.provider
        )
        if provider == "mock":
            effective_grants = grants
            if not effective_grants:
                now = self._clock().astimezone(UTC)
                expires = now + timedelta(seconds=30)
                review_ref = uuid4()
                items = [context.instructions, context.owner_message]
                if context.retrieved_content is not None:
                    items.append(context.retrieved_content)
                effective_grants = tuple(
                    Grant(
                        destination=target,
                        purpose=request.purpose,
                        subject=request.subject,
                        owner=request.owner,
                        scope=item.scope,
                        digest=content_digest(item),
                        classes=item.classes,
                        expires_at=expires,
                        review_ref=review_ref,
                    )
                    for item in items
                )
            reply = await self._gateway.offline(request, delta=delta, grants=effective_grants)
        elif provider == "ollama":
            if local_profile is None:
                raise RetrievalError("RETRIEVAL_UNAVAILABLE")
            if local_handler is not None:
                reply = await self._gateway.ollama_fixture(
                    request,
                    local_profile,
                    grants,
                    local_handler,
                    delta=delta,
                    expected_version=expected_version,
                )
            elif settings is not None:
                reply = await self._gateway.chat_local(
                    request,
                    local_profile,
                    grants,
                    settings,
                    expected_version=expected_version,
                    delta=delta,
                    boundary=local_boundary,
                    inner_transport=inner_transport,
                )
            else:
                raise RetrievalError("RETRIEVAL_UNAVAILABLE")
        elif provider == "direct":
            if (
                direct_profile is None
                or direct_runtime is None
                or settings is None
                or expected_version is None
            ):
                raise RetrievalError("RETRIEVAL_UNAVAILABLE")
            reply = await self._gateway.chat_direct(
                request,
                direct_profile,
                grants,
                direct_runtime,
                settings,
                expected_version=expected_version,
                delta=delta,
            )
        else:
            if (
                cloud_pricing is None
                or cloud_auth is None
                or settings is None
                or expected_version is None
            ):
                raise GatewayError("CONSENT_INVALID")
            reply = await self._gateway.chat_live(
                request,
                target,
                grants,
                cloud_pricing,
                cloud_auth,
                settings,
                expected_version=expected_version,
                delta=delta,
                inner_transport=inner_transport,
            )

        verify_reply_safety(reply, configured_secrets=self._secrets)
        verify_reply_citations(reply.text, context.citations)
        return RetrievalAnswer(
            status="answered",
            text=reply.text,
            citations=context.citations,
            excerpts=bundle.excerpts,
            provider=target.provider,
            model=target.model,
            context_digest=context.context_digest,
            injection_signals_observed=context.has_injection_signals,
            request_id=reply.request_id,
            attempt_id=reply.attempt_id,
        )

    async def answer(
        self,
        query: RetrievalQuery,
        *,
        selected: Destination | None = None,
        local: Candidate | None = None,
        cloud: Candidate | None = None,
        authorized_cloud: Destination | None = None,
        grants: tuple[Grant, ...] = (),
        settings: Settings | None = None,
        local_profile: LocalProfile | None = None,
        local_handler: MockHandler | None = None,
        local_boundary: LocalIsolationBoundary | None = None,
        direct_profile: ReviewedDirectProfile | None = None,
        direct_runtime: DirectRuntime | None = None,
        cloud_pricing: Pricing | None = None,
        cloud_auth: ChatAuthorization | None = None,
        expected_version: int | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
        cancel: Event | None = None,
        delta: Delta | None = None,
        compact_wire: bool = False,
    ) -> RetrievalAnswer:
        """Run retrieval -> deterministic route -> ModelGateway -> safety verification."""
        bundle = await asyncio.to_thread(self.retrieve, query, cancel=cancel)
        return await self.synthesize_bundle(
            query,
            bundle,
            selected=selected,
            local=local,
            cloud=cloud,
            authorized_cloud=authorized_cloud,
            grants=grants,
            settings=settings,
            local_profile=local_profile,
            local_handler=local_handler,
            local_boundary=local_boundary,
            direct_profile=direct_profile,
            direct_runtime=direct_runtime,
            cloud_pricing=cloud_pricing,
            cloud_auth=cloud_auth,
            expected_version=expected_version,
            inner_transport=inner_transport,
            cancel=cancel,
            delta=delta,
            compact_wire=compact_wire,
        )
