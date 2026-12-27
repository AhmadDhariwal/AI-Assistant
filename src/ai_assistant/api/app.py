"""Factory for the authenticated loopback application."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import stat
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from re import fullmatch
from time import time
from typing import TYPE_CHECKING, Annotated, Literal, cast
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, StreamingResponse

from ai_assistant.api.account_routes import install_accounts
from ai_assistant.api.accounts import COOKIE
from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.errors import PublicError, forbidden
from ai_assistant.api.events import (
    EventData,
    EventHub,
    EventStatus,
    ProgressResponse,
    resync,
    stream_position,
)
from ai_assistant.api.schemas import (
    ApprovalDecision,
    ApprovalStatus,
    ApprovalView,
    AuditView,
    CancelRequest,
    ChatConsentRequest,
    ChatConsentResponse,
    ChatConsentReview,
    ChatReviewRequest,
    CodingAgentsResponse,
    CodingApprovalActionRequest,
    CodingPatchApplyRequest,
    CodingPrepareRequest,
    CodingPrepareResponse,
    CodingProposalsResponse,
    CodingTaskDetail,
    CodingTaskSummary,
    ConversationDeleteRequest,
    ConversationDeletionReview,
    ConversationDetail,
    ConversationRenameRequest,
    ConversationRequest,
    ConversationSummary,
    Empty,
    EnvironmentInfoResponse,
    MessageRequest,
    Page,
    PairingRequest,
    PairingResponse,
    ResearchAuthorizationResponse,
    ResearchAuthorizeRequest,
    ResearchSelectionRequest,
    ResearchSelectionResponse,
    ResearchSynthesisConsentRequest,
    ResearchSynthesisConsentResponse,
    ResumeRequest,
    RetrievalTurnResponse,
    SessionResponse,
    SpeakTurn,
    StopRequest,
    StopResponse,
    StopTurnRequest,
    SystemStatus,
    TaskDetail,
    TaskRequest,
    TaskSummary,
    TavilyUsageView,
    TurnView,
    VoiceAvailability,
    VoiceCapabilityState,
    VoiceCommand,
    VoiceStart,
    VoiceView,
    WorkspaceRetrieveRequest,
)
from ai_assistant.api.services import RuntimeControls, Services
from ai_assistant.api.transport import (
    ANGULAR_ASSET_RE,
    ANGULAR_FONT_RE,
    ANGULAR_IMMUTABLE_ASSET_RE,
    ANGULAR_SPA_ROUTES,
    Transport,
)
from ai_assistant.api.workflow_routes import install_workflows
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.config import ConfigurationError, Settings, resolve_project_paths
from ai_assistant.desktop.protocol import IPCError
from ai_assistant.desktop.supervisor import DesktopSupervisor
from ai_assistant.domain.lifecycle import (
    BudgetUnavailable,
    IdempotencyConflict,
    IllegalTransition,
    LifecycleError,
    NotFound,
    StaleVersion,
    StopActive,
)
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.remote.chatting import chatting_handlers
from ai_assistant.remote.reading import reading_handlers
from ai_assistant.remote.routes import install_remote
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import ValidatedTarget
from ai_assistant.storage.database import Database, DatabaseError
from ai_assistant.storage.records import TaskStatus
from ai_assistant.storage.repositories import Conflict
from ai_assistant.voice.availability import VoiceEnvironment, inspect_voice_environment
from ai_assistant.voice.bridge import AgentAudioBridge
from ai_assistant.voice.contracts import VoiceError
from ai_assistant.voice.enrollment import load_enrollment, require_voice_policy
from ai_assistant.voice.service import Lease, Voice, VoiceOwner
from ai_assistant.voice.synthetic import SyntheticVoice

if TYPE_CHECKING:
    from ai_assistant.coding.codex_sandbox import CodexRuntimeAttestation
    from ai_assistant.llm.direct_admission import DirectRuntime
    from ai_assistant.llm.local_isolation import LocalIsolationBoundary
    from ai_assistant.llm.runtime_admission import RuntimeAdmission
    from ai_assistant.remote.controller import RemoteController
    from ai_assistant.tools.desktop_fixture import SyntheticIndicator

Offset = Annotated[int, Query(ge=0, le=100_000)]
Limit = Annotated[int, Query(ge=1, le=100)]
AuditLimit = Annotated[int, Query(ge=1, le=500)]


def _principal(request: Request) -> Principal:
    return cast(Principal, request.state.principal)


Owner = Annotated[Principal, Depends(_principal)]


def _key(request: Request, *, required: bool) -> str | None:
    keys = request.headers.getlist("idempotency-key")
    if not keys and not required:
        return None
    if len(keys) != 1 or not fullmatch(r"[A-Za-z0-9._-]{1,128}", keys[0]):
        raise PublicError(422, "INVALID_INPUT", "A valid idempotency key is required.")
    return keys[0]


def _error(request: Request, exc: Exception) -> PublicError:
    if isinstance(exc, RetrievalError):
        code = str(exc)
        status, message = {
            "RETRIEVAL_AUTH_REPLAY": (409, "Research authorization was already used."),
            "RETRIEVAL_CANCELLED": (409, "Retrieval or research was cancelled."),
            "RETRIEVAL_AUTH_EXPIRED": (410, "Research authorization has expired."),
            "RETRIEVAL_QUOTA_OR_RATE_LIMITED": (
                429,
                "Tavily free-tier rate limit or credit quota was reached.",
            ),
            "RETRIEVAL_AGGREGATE_LIMIT": (429, "Research request or byte limit was exceeded."),
            "RETRIEVAL_CREDIT_ESCALATION": (
                429,
                "Tavily credit consumption exceeded the basic single-credit bound.",
            ),
            "RETRIEVAL_QUERY_INVALID": (400, "Search or retrieval query is invalid."),
            "RETRIEVAL_FILE_TOO_LARGE": (400, "A document exceeded the size limit."),
            "RETRIEVAL_FILE_LIMIT": (400, "Too many documents matched the retrieval scope."),
            "RETRIEVAL_INVALID_TEXT": (400, "Document content is not valid UTF-8 text."),
            "RETRIEVAL_CONTENT_TOO_LARGE": (400, "Fetched webpage exceeded the safety size limit."),
            "RETRIEVAL_CONTENT_TYPE_DENIED": (400, "Fetched webpage media type is not supported."),
            "RETRIEVAL_PROVENANCE_INVALID": (400, "Source provenance verification failed."),
            "RETRIEVAL_CONTEXT_LIMIT": (400, "Retrieved context exceeded the safety limit."),
            "RETRIEVAL_DEADLINE_EXCEEDED": (503, "Retrieval or research timed out."),
            "RETRIEVAL_NETWORK_ERROR": (503, "External network retrieval failed."),
            "RETRIEVAL_PROVIDER_ERROR": (503, "Search provider returned an invalid response."),
            "RETRIEVAL_UNAVAILABLE": (503, "The requested retrieval source is unavailable."),
        }.get(code, (403, "Retrieval or research request was denied by policy."))
        return PublicError(status, code, message)
    if isinstance(exc, GatewayError):
        code = str(exc)
        status, message = {
            "STOP_ACTIVE": (503, "Continuation is stopped."),
            "INFERENCE_BUSY": (409, "Another model request is active."),
            "BUDGET_DENIED": (503, "Monthly operational budget ceiling reached."),
            "INPUT_LIMIT": (422, "Context exceeds the selected model input limit."),
            "DEADLINE_EXCEEDED": (503, "Provider request timed out before completion."),
            "BILLING_UNCERTAIN": (503, "Provider billing is uncertain; hold retained."),
            "PROVIDER_AUTH_FAILED": (503, "Provider authentication failed."),
            "CREDENTIAL_UNAVAILABLE": (503, "Provider credential is unavailable."),
            "PROVIDER_ATTEMPT_FAILED": (
                502,
                "Provider request failed. No automatic retry or fallback occurred.",
            ),
            "INVALID_RESPONSE": (502, "Provider returned an invalid response."),
            "INCOMPLETE_RESPONSE": (502, "Provider response was truncated or blocked."),
            "RESPONSE_REDACTED": (502, "Provider response was withheld by safety checks."),
            "USAGE_LIMIT": (502, "Provider usage exceeded the configured limit."),
        }.get(code, (403, "Model gateway denied the request."))
        return PublicError(status, code, message)
    if isinstance(exc, VoiceError):
        return PublicError(409, "VOICE_UNAVAILABLE", "Voice action unavailable or expired.")
    if isinstance(exc, PublicError):
        return exc
    if isinstance(exc, NotFound):
        task = request.url.path.startswith("/api/v1/tasks")
        return PublicError(404, "TASK_NOT_FOUND" if task else "NOT_FOUND", "Record was not found.")
    if isinstance(exc, IdempotencyConflict):
        return PublicError(
            409, "IDEMPOTENCY_CONFLICT", "Intake key was reused with different input."
        )
    if isinstance(exc, (StaleVersion, IllegalTransition)) and request.url.path.endswith(
        "/emergency-stop"
    ):
        return PublicError(409, "STOP_RESET_CONFLICT", "Local stop state cannot be reset.")
    if isinstance(exc, StaleVersion):
        return PublicError(
            409, "STALE_VERSION", "The record has changed. Reload its current state."
        )
    if isinstance(exc, StopActive):
        return PublicError(503, "STOP_ACTIVE", "Continuation is stopped.")
    if isinstance(exc, BudgetUnavailable):
        return PublicError(503, "BUDGET_EXHAUSTED", "Budget admission is unavailable.")
    if isinstance(exc, (IllegalTransition, Conflict)):
        cancelling = request.url.path.endswith("/cancel")
        return PublicError(
            409,
            "TASK_NOT_CANCELLABLE" if cancelling else "STATE_CONFLICT",
            "The operation conflicts with the current state.",
        )
    if isinstance(exc, RequestValidationError):
        return PublicError(422, "INVALID_INPUT", "Request data is invalid.")
    if isinstance(exc, (DatabaseError, sqlite3.Error, OSError)):
        return PublicError(503, "STORAGE_UNAVAILABLE", "Local storage is unavailable.")
    if isinstance(exc, HTTPException):
        return PublicError(
            exc.status_code,
            "HTTP_ERROR",
            "The request could not be completed.",
            headers=None if exc.headers is None else dict(exc.headers),
        )
    return PublicError(500, "INTERNAL_ERROR", "An unexpected error occurred.")


_APP_LOG = logging.getLogger("ai_assistant.api")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_INDEX_ASSET_REF_RE = re.compile(
    r"""(?:src|href)=["']/?([A-Za-z0-9._-]+\.(?:js|css|svg))["']""",
    re.IGNORECASE,
)


def _is_reparse_or_symlink(path: Path) -> bool:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _validate_angular_dist(dist_dir: Path) -> tuple[bool, Path | None, str]:
    """Validate that an Angular browser build directory is complete and non-redirected."""
    try:
        if not dist_dir.exists() or _is_reparse_or_symlink(dist_dir):
            return False, None, "Angular build directory is missing or redirected."
        if not dist_dir.is_dir():
            return False, None, "Angular build path is not a directory."
        resolved = dist_dir.resolve(strict=True)
        index_path = resolved / "index.html"
        if not index_path.exists() or _is_reparse_or_symlink(index_path):
            return False, None, "Angular index.html is missing or redirected."
        index_info = os.lstat(index_path)
        if not stat.S_ISREG(index_info.st_mode):
            return False, None, "Angular index.html is not a regular file."
        index_resolved = index_path.resolve(strict=True)
        if not index_resolved.is_relative_to(resolved):
            return False, None, "Angular index.html escapes build directory."
        html_text = index_resolved.read_text(encoding="utf-8")
        refs = _INDEX_ASSET_REF_RE.findall(html_text)
        if not refs:
            return False, None, "Angular index.html references no compiled assets."
        for ref in refs:
            if ANGULAR_ASSET_RE.fullmatch("/" + ref) is None:
                return False, None, f"Angular index.html references disallowed asset: {ref}"
            asset_path = resolved / ref
            if not asset_path.exists() or _is_reparse_or_symlink(asset_path):
                return False, None, f"Angular referenced asset missing or redirected: {ref}"
            asset_info = os.lstat(asset_path)
            if not stat.S_ISREG(asset_info.st_mode):
                return False, None, f"Angular referenced asset is not a regular file: {ref}"
            if not asset_path.resolve(strict=True).is_relative_to(resolved):
                return False, None, f"Angular referenced asset escapes build directory: {ref}"
        return True, resolved, ""
    except (OSError, UnicodeDecodeError):
        return False, None, "Angular build directory could not be validated."


def create_app(
    settings: Settings,
    database: Database,
    *,
    controls: RuntimeControls | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    auth_clock: Callable[[], float] = time,
    events: EventHub | None = None,
    live_transports: Mapping[Literal["openai", "gemini", "deepseek"], httpx.AsyncBaseTransport]
    | None = None,
    local_transport: httpx.AsyncBaseTransport | None = None,
    local_boundaries: Mapping[str, LocalIsolationBoundary] | None = None,
    local_admission: RuntimeAdmission | None = None,
    direct_runtime: DirectRuntime | None = None,
    indicator_fixture: SyntheticIndicator | None = None,
    voice_fixture: SyntheticVoice | AgentAudioBridge | None = None,
    voice_probe: Callable[[], VoiceEnvironment] | None = None,
    native_voice_requested: bool = False,
    workspace_root: Path | None = None,
    tavily_transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
    public_http_transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
    public_resolver: Callable[[str, int], Sequence[str]] | None = None,
    angular_dist_dir: Path | None = None,
    codex_upstream_transport: httpx.BaseTransport | None = None,
    codex_attestation_fn: Callable[..., CodexRuntimeAttestation] | None = None,
    remote: RemoteController | None = None,
) -> FastAPI:
    settings = Settings.model_validate(settings)
    if settings.enable_live_providers:
        raise ConfigurationError("Live providers are not enabled for the HTTP chat runtime.")
    if settings.enable_live_chat and database.path is None:
        raise ConfigurationError("Live browser chat requires a durable file-backed ledger.")
    if settings.enable_local_inference and settings.app_env == "local" and database.path is None:
        raise ConfigurationError("Local browser chat requires a durable file-backed database.")
    auth = OwnerAuth(settings, auth_clock, database.path)
    services = Services(
        database,
        settings,
        controls,
        clock,
        live_transports=live_transports,
        local_transport=local_transport,
        local_boundaries=local_boundaries,
        local_admission=local_admission,
        direct_runtime=direct_runtime,
        indicator_fixture=indicator_fixture,
        workspace_root=workspace_root,
        tavily_transport_factory=tavily_transport_factory,
        public_http_transport_factory=public_http_transport_factory,
        public_resolver=public_resolver,
        codex_upstream_transport=codex_upstream_transport,
        codex_attestation_fn=codex_attestation_fn,
    )
    # Keep a complete direct turn (256 worker frames plus lifecycle events)
    # available even if the subscriber falls behind during a burst.
    hub = events or (EventHub(retained=264) if direct_runtime is not None else EventHub())
    coordinator = Coordinator(WorkflowStore(database, clock), services, auth)
    voice = None
    native_supervisor = None
    enrollment_digest = None
    native_ready = False
    playback_enrolled = False
    native_state: Literal["pending_hardware_qualification", "agent_unavailable"] = (
        "pending_hardware_qualification"
    )
    if native_voice_requested:
        from ai_assistant.config import is_ci_environment

        if (
            settings.app_env != "local"
            or settings.ci
            or is_ci_environment()
            or database.path is None
            or voice_fixture is not None
        ):
            raise ConfigurationError("Native voice needs an explicitly requested local runtime.")
        try:
            enrollment, enrollment_digest = load_enrollment()
            playback_enrolled = bool(enrollment and enrollment.playback_enrolled)
        except (GatewayError, OSError, RuntimeError, ValueError):
            pass
        if enrollment_digest is not None:
            native_supervisor = DesktopSupervisor(database)
            voice = Voice(
                database,
                AgentAudioBridge(
                    native_supervisor, offline_test_only=False, enrollment_digest=enrollment_digest
                ),
            )
    if voice_fixture is not None:
        valid_bridge = (
            isinstance(voice_fixture, AgentAudioBridge) and voice_fixture.offline_test_only
        )
        if (
            (type(voice_fixture) is not SyntheticVoice and not valid_bridge)
            or settings.app_env != "test"
            or settings.default_model_provider != "mock"
            or database.path is not None
            or controls is not None
            or settings.enable_local_inference
            or settings.enable_live_chat
            or settings.enable_desktop_ipc_probe
            or settings.openai_api_key
            or settings.gemini_api_key
            or settings.deepseek_api_key
            or settings.tavily_api_key
        ):
            raise ConfigurationError("Voice fixtures require a disposable mock-only test app.")
        voice = Voice(database, voice_fixture)
    if remote is not None:
        # Once, before remote access can start: the phone works on the laptop's own hub, services
        # and coordinator. The stage still decides what it may use.
        remote.attach(
            reading_handlers(
                services, coordinator, hub=hub, reap_voice=None if voice is None else voice.reap
            )
            | chatting_handlers(services, hub)
        )

    async def monitor_audio(active: Voice) -> None:
        while True:
            try:
                active.reap()
            except (OSError, sqlite3.Error, DatabaseError):
                active.abort_all()
            await asyncio.sleep(0.1)

    async def qualify_audio(active: Voice, supervisor: DesktopSupervisor, digest: str) -> None:
        nonlocal native_ready, native_state
        try:
            await asyncio.to_thread(require_voice_policy, digest)
            native_state = "agent_unavailable"
            await supervisor.probe(voice_enrollment=digest)
            native_ready = True
            while True:
                await asyncio.sleep(2)
                await asyncio.to_thread(require_voice_policy, digest)
        except (GatewayError, IPCError, OSError, TimeoutError):
            pass
        finally:
            native_ready = False
            active.abort_all()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(services.reconcile_startup)
        coordinator.store.interrupt(
            "Restarted. Review history before starting a fresh request.", startup=True
        )
        services.start()
        if remote is not None:
            await remote.start()
        monitor = asyncio.create_task(monitor_audio(voice)) if voice is not None else None
        qualification = (
            asyncio.create_task(qualify_audio(voice, native_supervisor, enrollment_digest))
            if voice is not None and native_supervisor is not None and enrollment_digest is not None
            else None
        )
        try:
            yield
        finally:
            if remote is not None:
                try:
                    await remote.shutdown()
                except Exception:  # The rest of the shutdown must still run.
                    _APP_LOG.error("remote_shutdown_failed")
            if qualification is not None:
                qualification.cancel()
                await asyncio.gather(qualification, return_exceptions=True)
            if monitor is not None and voice is not None:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
                await voice.close()
            await services.shutdown()
            auth.vault.close()
            if direct_runtime is not None:
                direct_runtime.close()

    resolved_project_root = (
        database.path.parent.parent
        if database.path is not None and database.path.parent.name.lower() == "data"
        else resolve_project_paths(verify_filesystem=False).project_root
    )
    candidate_angular_dir = (
        angular_dist_dir
        if angular_dist_dir is not None
        else (resolved_project_root / "frontend" / "dist" / "ai-assistant" / "browser")
    )
    angular_build_ok, resolved_angular_dir, angular_build_reason = _validate_angular_dist(
        candidate_angular_dir
    )
    angular_active = settings.ui_frontend == "angular" and angular_build_ok
    angular_fallback_active = settings.ui_frontend == "angular" and not angular_build_ok
    if angular_fallback_active:
        _APP_LOG.warning(
            "angular_frontend_fallback_to_legacy",
            extra={"reason": angular_build_reason},
        )

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.add_middleware(Transport, auth=auth, angular_active=angular_active)
    install_accounts(app, auth)
    install_workflows(app, coordinator, lambda request: _key(request, required=False))
    install_remote(app, remote)

    async def handle(request: Request, exc: Exception) -> JSONResponse:
        return _error(request, exc).response(request.state.request_id)

    for error in (
        PublicError,
        LifecycleError,
        Conflict,
        RequestValidationError,
        VoiceError,
        RetrievalError,
        GatewayError,
        sqlite3.Error,
        DatabaseError,
        OSError,
        HTTPException,
    ):
        app.add_exception_handler(error, handle)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    def legacy_asset(name: str, media: str) -> Response:
        return Response(
            files("ai_assistant.api").joinpath("web", name).read_bytes(), media_type=media
        )

    def serve_angular_index() -> Response:
        assert resolved_angular_dir is not None
        index_bytes = (resolved_angular_dir / "index.html").read_bytes()
        return Response(
            index_bytes,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    def serve_angular_asset(asset_name: str) -> Response:
        if not angular_active or resolved_angular_dir is None:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.")
        if ANGULAR_ASSET_RE.fullmatch("/" + asset_name) is None:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.")
        candidate = resolved_angular_dir / asset_name
        try:
            if not candidate.exists() or _is_reparse_or_symlink(candidate):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            info = os.lstat(candidate)
            if not stat.S_ISREG(info.st_mode):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(resolved_angular_dir):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            payload = resolved.read_bytes()
        except PublicError:
            raise
        except OSError:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.") from None
        if asset_name.endswith(".js"):
            media = "text/javascript; charset=utf-8"
        elif asset_name.endswith(".css"):
            media = "text/css; charset=utf-8"
        elif asset_name.endswith(".svg"):
            media = "image/svg+xml"
        else:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.")
        cache_header = (
            "public, max-age=31536000, immutable"
            if ANGULAR_IMMUTABLE_ASSET_RE.fullmatch("/" + asset_name) is not None
            else "no-store"
        )
        return Response(payload, media_type=media, headers={"Cache-Control": cache_header})

    def serve_angular_font(font_name: str) -> Response:
        if not angular_active or resolved_angular_dir is None:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.")
        if ANGULAR_FONT_RE.fullmatch("/fonts/" + font_name) is None:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.")
        fonts_dir = resolved_angular_dir / "fonts"
        try:
            if not fonts_dir.exists() or _is_reparse_or_symlink(fonts_dir):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            if not fonts_dir.is_dir():
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            candidate = fonts_dir / font_name
            if not candidate.exists() or _is_reparse_or_symlink(candidate):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            info = os.lstat(candidate)
            if not stat.S_ISREG(info.st_mode):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(resolved_angular_dir):
                raise PublicError(404, "NOT_FOUND", "Asset was not found.")
            payload = resolved.read_bytes()
        except PublicError:
            raise
        except OSError:
            raise PublicError(404, "NOT_FOUND", "Asset was not found.") from None
        return Response(
            payload,
            media_type="font/woff2",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    @app.get("/")
    def index() -> Response:
        if angular_active:
            return serve_angular_index()
        return legacy_asset("index.html", "text/html")

    @app.get("/assets/chat.css")
    def css() -> Response:
        return legacy_asset("chat.css", "text/css")

    @app.get("/assets/chat.js")
    def javascript() -> Response:
        return legacy_asset("chat.js", "text/javascript")

    if angular_active:
        for _spa_route in sorted(ANGULAR_SPA_ROUTES):
            app.add_api_route(
                _spa_route,
                serve_angular_index,
                methods=["GET", "HEAD"],
                include_in_schema=False,
            )

    @app.post("/api/v1/auth/pairings", status_code=201)
    def pair(body: Empty, owner: Owner) -> PairingResponse:
        code, expiry = auth.issue_pairing(owner)
        return PairingResponse(code=code, expires_at=expiry)

    @app.post("/api/v1/auth/session")
    async def session(body: PairingRequest) -> SessionResponse:
        async with hub.gate:
            token, expiry = auth.exchange(body.code)
            if voice is not None:
                voice.reap()
        return SessionResponse(token=token, expires_at=expiry)

    @app.post("/api/v1/auth/session/revoke", status_code=204)
    async def revoke(body: Empty, owner: Owner) -> Response:
        async with hub.gate:
            auth.revoke(owner)
            if voice is not None:
                voice.reap()
        response = Response(status_code=204)
        if owner.epoch < 0:
            response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
        return response

    @app.post("/api/v1/tasks", status_code=202)
    def submit(
        request: Request, response: Response, body: TaskRequest, owner: Owner
    ) -> TaskSummary:
        task, replay = services.submit_task(owner.owner_id, body, _key(request, required=False))
        if replay:
            response.status_code = 200
        return task

    @app.get("/api/v1/tasks")
    def tasks(
        owner: Owner,
        status: TaskStatus | None = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> Page[TaskSummary]:
        return services.tasks(owner.owner_id, status, limit, offset)

    @app.get("/api/v1/tasks/{task_id}")
    def task(owner: Owner, task_id: UUID) -> TaskDetail:
        return services.task(owner.owner_id, task_id)

    @app.post("/api/v1/tasks/{task_id}/cancel", status_code=202)
    def cancel(owner: Owner, task_id: UUID, body: CancelRequest) -> TaskDetail:
        return services.cancel(owner.owner_id, task_id)

    @app.post("/api/v1/tasks/{task_id}/resume", status_code=202)
    def resume(owner: Owner, task_id: UUID, body: ResumeRequest) -> TaskDetail:
        return services.resume(owner.owner_id, task_id, body)

    @app.get("/api/v1/tasks/{task_id}/audit")
    def audit(
        owner: Owner,
        task_id: UUID,
        limit: AuditLimit = 100,
        offset: Offset = 0,
    ) -> Page[AuditView]:
        return services.audit(owner.owner_id, task_id, limit, offset)

    @app.get("/api/v1/approvals")
    def approvals(
        owner: Owner,
        status: ApprovalStatus | None = None,
        task_id: UUID | None = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> Page[ApprovalView]:
        return services.approvals(owner.owner_id, status, task_id, limit, offset)

    @app.post("/api/v1/approvals/{approval_id}/decision")
    def decision(owner: Owner, approval_id: UUID, body: ApprovalDecision) -> ApprovalView:
        return services.controls.decision(owner.owner_id, approval_id, body)

    @app.get("/api/v1/system/status")
    def system_status(owner: Owner) -> SystemStatus:
        return services.status()

    @app.get("/api/v1/system/environment")
    async def system_environment(owner: Owner) -> EnvironmentInfoResponse:
        ui_active: Literal["legacy", "angular"] = "angular" if angular_active else "legacy"
        return await run_in_threadpool(
            services.environment_info,
            project_root=resolved_project_root,
            ui_frontend_configured=settings.ui_frontend,
            ui_frontend_active=ui_active,
            angular_build_available=angular_build_ok,
            angular_fallback_active=angular_fallback_active,
        )

    @app.get("/api/v1/coding/agents")
    def coding_agents(owner: Owner) -> CodingAgentsResponse:
        return services.list_coding_agents()

    @app.post("/api/v1/coding/prepare")
    def coding_prepare(owner: Owner, body: CodingPrepareRequest) -> CodingPrepareResponse:
        return services.prepare_coding_task(owner.owner_id, body)

    @app.get("/api/v1/coding/proposals")
    def coding_proposals(owner: Owner) -> CodingProposalsResponse:
        return services.coding_proposals(owner.owner_id)

    @app.get("/api/v1/coding/tasks")
    def coding_list_tasks(owner: Owner) -> list[CodingTaskSummary]:
        return services.list_coding_tasks(owner.owner_id)

    @app.get("/api/v1/coding/tasks/{task_id}")
    def coding_get_task(owner: Owner, task_id: UUID) -> CodingTaskDetail:
        return services.get_coding_task(owner.owner_id, task_id)

    @app.post("/api/v1/coding/tasks/{task_id}/approve", status_code=202)
    async def coding_approve_task(
        owner: Owner,
        task_id: UUID,
        body: CodingApprovalActionRequest,
        response: Response,
    ) -> CodingTaskDetail:
        detail, status_code = await services.decide_coding_execution(owner.owner_id, task_id, body)
        response.status_code = status_code
        return detail

    @app.get("/api/v1/coding/tasks/{task_id}/events")
    async def coding_task_events(
        owner: Owner,
        task_id: UUID,
        request: Request,
        cursor: Annotated[int | None, Query(ge=0, le=2**53 - 1)] = None,
    ) -> StreamingResponse:
        after = stream_position(request.headers.getlist("last-event-id"), cursor)
        return ProgressResponse(
            services.subscribe_coding_events(
                owner.owner_id, task_id, active=lambda: auth.active(owner), after=after
            )
        )

    @app.post("/api/v1/coding/tasks/{task_id}/cancel", status_code=202)
    async def coding_cancel_task(owner: Owner, task_id: UUID) -> CodingTaskDetail:
        return await services.cancel_coding_task(owner.owner_id, task_id)

    @app.post("/api/v1/coding/tasks/{task_id}/apply")
    def coding_apply_patch(
        owner: Owner, task_id: UUID, body: CodingPatchApplyRequest
    ) -> CodingTaskDetail:
        return services.apply_coding_patch(owner.owner_id, task_id, body)

    @app.post("/api/v1/coding/tasks/{task_id}/rollback")
    def coding_rollback_patch(owner: Owner, task_id: UUID) -> CodingTaskDetail:
        return services.rollback_coding_patch(owner.owner_id, task_id)

    @app.post("/api/v1/system/emergency-stop")
    async def emergency_stop(owner: Owner, body: StopRequest) -> StopResponse:
        async with hub.gate:
            try:
                result = await run_in_threadpool(services.controls.stop, owner.owner_id, body)
            finally:
                if body.action == "activate" and voice is not None:
                    voice.reap()
            if body.action == "activate" and result.stop_active:
                hub.stop_all()
                services.cancel_active_turns()
                for cancel in coordinator.cancels.values():
                    cancel.set()
                coordinator.store.interrupt("Emergency Stop activated.")
            return result

    @app.post("/api/v1/conversations", status_code=201)
    def create_conversation(
        owner: Owner, body: ConversationRequest, request: Request
    ) -> ConversationSummary:
        return services.create_chat(owner.owner_id, body.title, key=_key(request, required=False))

    @app.get("/api/v1/conversations")
    def conversations(
        owner: Owner,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> Page[ConversationSummary]:
        return services.chats(owner.owner_id, limit, offset)

    @app.get("/api/v1/conversations/{conversation_id}")
    def conversation(
        owner: Owner,
        conversation_id: UUID,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Limit = 100,
    ) -> ConversationDetail:
        return services.conversation(owner.owner_id, conversation_id, after, limit)

    @app.patch("/api/v1/conversations/{conversation_id}")
    def rename_conversation(
        owner: Owner, conversation_id: UUID, body: ConversationRenameRequest
    ) -> ConversationSummary:
        return services.rename_chat(owner.owner_id, conversation_id, body)

    @app.post("/api/v1/conversations/{conversation_id}/deletion/review", status_code=201)
    def review_deletion(
        owner: Owner, conversation_id: UUID, body: Empty
    ) -> ConversationDeletionReview:
        if owner.channel != "browser":
            raise forbidden()
        # Record deadlines and coding results first, so finished work does not block deletion.
        for plan in coordinator.store.unfinished(owner.owner_id, conversation_id):
            coordinator.project(owner.owner_id, plan)
        return services.review_chat_deletion(owner.owner_id, conversation_id)

    @app.post("/api/v1/conversations/{conversation_id}/deletion")
    async def delete_conversation(
        owner: Owner, conversation_id: UUID, body: ConversationDeleteRequest
    ) -> Response:
        if owner.channel != "browser":
            raise forbidden()
        if voice is not None and not voice.release(conversation_id):
            raise PublicError(
                409, "CHAT_BUSY", "Voice is in use in this chat. Stop it, then delete the chat."
            )
        turns = await run_in_threadpool(services.delete_chat, owner.owner_id, conversation_id, body)
        async with hub.gate:
            hub.forget(turns)
        return Response(status_code=204)

    @app.post("/api/v1/conversations/{conversation_id}/consent/review")
    def review_consent(
        owner: Owner, conversation_id: UUID, body: ChatReviewRequest
    ) -> ChatConsentReview:
        return services.review_live_consent(owner.owner_id, conversation_id, body)

    @app.post("/api/v1/conversations/{conversation_id}/consent", status_code=201)
    def consent(
        owner: Owner, conversation_id: UUID, body: ChatConsentRequest
    ) -> ChatConsentResponse:
        return services.request_live_consent(
            owner.owner_id, conversation_id, body, session=auth.session_key(owner)
        )

    @app.post("/api/v1/research/verify-account")
    async def verify_research_account(
        owner: Owner, body: Empty, request: Request
    ) -> TavilyUsageView:
        return await run_in_threadpool(
            services.verify_tavily_account, owner.owner_id, key=_key(request, required=False)
        )

    @app.post("/api/v1/conversations/{conversation_id}/retrieve")
    async def workspace_retrieve(
        owner: Owner, conversation_id: UUID, body: WorkspaceRetrieveRequest, request: Request
    ) -> RetrievalTurnResponse:
        return await services.run_workspace_retrieval(
            owner.owner_id, conversation_id, body, key=_key(request, required=False)
        )

    @app.post("/api/v1/conversations/{conversation_id}/research/authorize", status_code=201)
    def authorize_research(
        owner: Owner, conversation_id: UUID, body: ResearchAuthorizeRequest
    ) -> ResearchAuthorizationResponse:
        return services.authorize_public_research(
            owner.owner_id, conversation_id, body, session=auth.session_key(owner)
        )

    @app.post("/api/v1/conversations/{conversation_id}/research/synthesize/selection")
    def research_selection(
        owner: Owner, conversation_id: UUID, body: ResearchSelectionRequest
    ) -> ResearchSelectionResponse:
        return services.select_research_citations(owner.owner_id, conversation_id, body)

    @app.post(
        "/api/v1/conversations/{conversation_id}/research/synthesize/consent",
        status_code=201,
    )
    def research_synthesis_consent(
        owner: Owner, conversation_id: UUID, body: ResearchSynthesisConsentRequest
    ) -> ResearchSynthesisConsentResponse:
        return services.request_research_synthesis_consent(
            owner.owner_id, conversation_id, body, session=auth.session_key(owner)
        )

    def voice_owner(owner: Principal) -> VoiceOwner:
        if owner.channel != "browser" or not auth.active(owner):
            raise PublicError(403, "VOICE_SESSION_REQUIRED", "A paired browser is required.")
        return VoiceOwner(owner.owner_id, owner.epoch)

    def voice_access(owner: Principal) -> tuple[Voice, VoiceOwner]:
        session = voice_owner(owner)
        if voice is None or (native_voice_requested and not native_ready):
            raise PublicError(403, "VOICE_DISABLED", "Local voice is unavailable.")
        return voice, session

    def voice_view(lease: Lease) -> VoiceView:
        return VoiceView(
            lease_id=lease.id, phase=lease.phase, quiesced=lease.quiesced, preview=lease.text
        )

    @app.get("/api/v1/voice")
    def available_voice(owner: Owner) -> VoiceAvailability:
        voice_owner(owner)
        if database.execution_gate.failed:
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state="agent_unavailable",
                playback_state="agent_unavailable",
                mode="disabled",
                state="agent_unavailable",
                reason="Local voice agent is unavailable or quarantined.",
            )
        if native_voice_requested and native_ready:
            playback_state: VoiceCapabilityState = (
                "ready_qualified" if playback_enrolled else "disabled_by_config"
            )
            return VoiceAvailability(
                input_enabled=True,
                playback_enabled=playback_enrolled,
                input_state="ready_qualified",
                playback_state=playback_state,
                mode="local",
                state="ready_qualified",
                reason=(
                    "Local voice is enrolled, qualified and ready."
                    if playback_enrolled
                    else "Local voice input is ready. Playback is disabled."
                ),
            )
        if voice_fixture is not None:
            return VoiceAvailability(
                input_enabled=True,
                playback_enabled=True,
                input_state="ready_synthetic",
                playback_state="ready_synthetic",
                mode="synthetic",
                state="ready_synthetic",
                reason="Ready for synthetic testing (microphone and speaker access disabled).",
            )
        env = (
            voice_probe()
            if voice_probe is not None
            else inspect_voice_environment(runtime_enabled=native_voice_requested)
        )
        if native_voice_requested and enrollment_digest is not None:
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state=native_state,
                playback_state=native_state if playback_enrolled else "disabled_by_config",
                mode="disabled",
                state=native_state,
                reason=(
                    "Voice is enrolled. Current isolation, VOICE-02 and"
                    " authenticated agent readiness are required."
                ),
            )
        missing: list[str] = []
        if not env.comtypes_installed:
            missing.append("comtypes")
        if not env.whisper_installed:
            missing.append("whisper.cpp")
        if not env.model_installed:
            missing.append("whisper_model")
        unenrolled: list[str] = []
        if not env.artifacts_enrolled:
            if env.whisper_installed:
                unenrolled.append("whisper.cpp")
            if env.model_installed:
                unenrolled.append("whisper_model")

        def playback_fallback(input_state_value: VoiceCapabilityState) -> VoiceCapabilityState:
            if not env.runtime_enabled:
                return "disabled_by_config"
            if not env.sapi_host_installed:
                return "missing_dependency"
            return input_state_value

        if not env.runtime_enabled:
            if missing:
                detail = "Missing local speech prerequisites: " + ", ".join(missing) + "."
            elif unenrolled:
                detail = (
                    "Local speech artifacts are installed but not enrolled, "
                    "and VOICE-02 hardware qualification is pending."
                )
            elif not env.hardware_qualified:
                detail = "VOICE-02 hardware qualification is pending."
            else:
                detail = "Hardware qualification passed; runtime remains disabled by configuration."
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state="disabled_by_config",
                playback_state="disabled_by_config",
                mode="disabled",
                state="disabled_by_config",
                reason=(
                    f"Local voice is disabled by configuration (ALLOW_LOCAL_VOICE=false). {detail}"
                ),
                missing_dependencies=missing,
                unenrolled_artifacts=unenrolled,
            )
        if missing:
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state="missing_dependency",
                playback_state=playback_fallback("missing_dependency"),
                mode="disabled",
                state="missing_dependency",
                reason=(
                    "Local voice is missing required speech software: " + ", ".join(missing) + "."
                ),
                missing_dependencies=missing,
                unenrolled_artifacts=unenrolled,
            )
        if not env.artifacts_enrolled:
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state="artifacts_not_enrolled",
                playback_state=playback_fallback("artifacts_not_enrolled"),
                mode="disabled",
                state="artifacts_not_enrolled",
                reason=(
                    "Local speech artifacts are installed but not enrolled with pinned digests."
                ),
                unenrolled_artifacts=unenrolled,
            )
        if not env.hardware_qualified:
            return VoiceAvailability(
                input_enabled=False,
                playback_enabled=False,
                input_state="pending_hardware_qualification",
                playback_state=playback_fallback("pending_hardware_qualification"),
                mode="disabled",
                state="pending_hardware_qualification",
                reason=(
                    "Local speech software is installed and enrolled; "
                    "VOICE-02 hardware qualification is pending."
                ),
            )
        return VoiceAvailability(
            input_enabled=False,
            playback_enabled=False,
            input_state="agent_unavailable",
            playback_state=playback_fallback("agent_unavailable"),
            mode="disabled",
            state="agent_unavailable",
            reason="Native voice requires a qualified, authenticated agent.",
        )

    @app.post("/api/v1/conversations/{conversation_id}/voice/capture", status_code=202)
    async def capture_voice(owner: Owner, conversation_id: UUID, body: VoiceStart) -> VoiceView:
        active, session = voice_access(owner)
        if not body.gesture:
            raise VoiceError("Capture needs an explicit gesture.")
        await run_in_threadpool(services.conversation, owner.owner_id, conversation_id, 0, 1)
        return voice_view(active.start(session, conversation_id, lambda: auth.active(owner)))

    @app.get("/api/v1/conversations/{conversation_id}/voice/{lease_id}")
    async def voice_status(owner: Owner, conversation_id: UUID, lease_id: UUID) -> VoiceView:
        active, session = voice_access(owner)
        return voice_view(active.status(session, conversation_id, lease_id))

    @app.post("/api/v1/conversations/{conversation_id}/voice/{lease_id}/command")
    async def voice_command(
        owner: Owner, conversation_id: UUID, lease_id: UUID, body: VoiceCommand
    ) -> VoiceView:
        active, session = voice_access(owner)
        return voice_view(active.change(session, conversation_id, lease_id, body.action))

    @app.post("/api/v1/conversations/{conversation_id}/voice/speak", status_code=202)
    async def speak_voice(owner: Owner, conversation_id: UUID, body: SpeakTurn) -> VoiceView:
        active, session = voice_access(owner)
        if native_voice_requested and not playback_enrolled:
            raise PublicError(403, "VOICE_DISABLED", "Local playback is unavailable.")
        reply = await run_in_threadpool(
            services.spoken_reply, owner.owner_id, conversation_id, body.turn_id
        )
        return voice_view(active.speak(session, conversation_id, lambda: auth.active(owner), reply))

    @app.post("/api/v1/conversations/{conversation_id}/messages", status_code=202)
    async def message(
        owner: Owner,
        conversation_id: UUID,
        body: MessageRequest,
        request: Request,
        response: Response,
    ) -> TurnView:
        key = _key(request, required=True)
        assert key is not None
        lease_header = request.headers.getlist("X-Voice-Lease")

        def submit_text() -> tuple[TurnView, bool]:
            return services.submit_message(
                owner.owner_id, conversation_id, key, body, session=auth.session_key(owner)
            )

        def submit_text_or_voice() -> tuple[TurnView, bool]:
            if not lease_header:
                return submit_text()
            active, session = voice_access(owner)
            if len(lease_header) != 1 or not fullmatch(r"[a-f0-9-]{36}", lease_header[0]):
                raise VoiceError("Invalid voice lease.")
            try:
                identifier = UUID(lease_header[0])
            except ValueError:
                raise VoiceError("Invalid voice lease.") from None
            return active.confirm(session, conversation_id, identifier, key, submit_text)

        async with hub.gate:
            turn, replay = await run_in_threadpool(submit_text_or_voice)
            if replay:
                response.status_code = 200
                return turn
            hub.publish(turn.turn_id, "progress", EventData(status="accepted"))
            async_turn = (
                services.has_live_turn(turn.turn_id)
                or services.has_local_turn(turn.turn_id)
                or services.has_direct_turn(turn.turn_id)
            )
            if (
                not async_turn
                and not services.mock
                and not (body.mode != "conversation" and body.text.startswith("/task "))
            ):
                hub.publish(turn.turn_id, "progress", EventData(status="unavailable"))
                return turn

        identifier = turn.turn_id

        async def delta(fragment: str) -> None:
            async with hub.gate:
                hub.publish(identifier, "text_delta", EventData(text=fragment))

        if async_turn:

            async def on_started() -> None:
                async with hub.gate:
                    hub.publish(identifier, "progress", EventData(status="started"))

            async def on_complete(result: TurnView, error_status: EventStatus | None) -> None:
                async with hub.gate:
                    if result.state == "FAILED":
                        hub.publish(identifier, "error", EventData(status=error_status or "failed"))
                    elif result.state == "INTERRUPTED":
                        hub.stop(identifier, terminal=True)
                    else:
                        hub.publish(identifier, "done", EventData(status="completed"))

            services.schedule_turn(
                owner.owner_id,
                conversation_id,
                turn,
                body,
                delta,
                on_started=on_started,
                on_complete=on_complete,
            )
            return turn

        result = await asyncio.shield(
            services.schedule_turn(owner.owner_id, conversation_id, turn, body, delta)
        )
        async with hub.gate:
            if result.linked_task_id is not None:
                hub.publish(
                    identifier,
                    "progress",
                    EventData(
                        status="started",
                        task_id=result.linked_task_id,
                    ),
                )
            elif result.state == "FAILED":
                hub.publish(identifier, "error", EventData(status="failed"))
            elif result.state == "INTERRUPTED":
                hub.stop(identifier, terminal=True)
            else:
                hub.publish(identifier, "done", EventData(status="completed"))
        return result

    @app.post("/api/v1/conversations/{conversation_id}/stop", status_code=202)
    async def stop(
        owner: Owner,
        conversation_id: UUID,
        body: StopTurnRequest,
        response: Response,
    ) -> TurnView:
        async with hub.gate:
            turn, requested, terminal = await run_in_threadpool(
                services.stop_turn,
                owner.owner_id,
                conversation_id,
                body.turn_id,
            )
            if requested:
                hub.stop(body.turn_id, terminal=terminal)
                services.cancel_turn(body.turn_id)
            else:
                response.status_code = 200
            return turn

    @app.get("/api/v1/conversations/{conversation_id}/turns/{turn_id}/events")
    async def stream(
        owner: Owner,
        conversation_id: UUID,
        turn_id: UUID,
        request: Request,
        cursor: Annotated[int | None, Query(ge=0, le=2**53 - 1)] = None,
    ) -> StreamingResponse:
        headers = request.headers.getlist("last-event-id")
        if headers:
            if len(headers) != 1 or cursor is not None or not fullmatch(r"[0-9]{1,16}", headers[0]):
                raise resync()
            cursor = int(headers[0])
        async with hub.gate:
            turn = await run_in_threadpool(services.turn, owner.owner_id, conversation_id, turn_id)
            topic, position = hub.subscribe(turn_id, cursor)
            if (
                turn.linked_task_id is None
                and turn.state in {"COMPLETED", "FAILED", "INTERRUPTED"}
                and not topic.terminal
            ):
                if turn.state == "FAILED":
                    hub.publish(
                        turn_id,
                        "error",
                        EventData(status=services.turn_error_status(turn_id)),
                    )
                else:
                    terminal_status: Literal["completed", "interrupted"] = (
                        "completed" if turn.state == "COMPLETED" else "interrupted"
                    )
                    hub.publish(turn_id, "done", EventData(status=terminal_status))

            def project() -> tuple[str, UUID, list[UUID]] | None:
                current = services.turn(owner.owner_id, conversation_id, turn_id)
                if current.linked_task_id is None:
                    if current.state == "FAILED":
                        return (f"FAILED:{services.turn_error_status(turn_id)}", turn_id, [])
                    return (current.state, turn_id, [])
                task = services.task(owner.owner_id, current.linked_task_id)
                return (task.status, task.task_id, task.pending_approval_ids)

            return hub.stream(topic, position, auth, owner, turn_id, project)

    if angular_active:
        app.add_api_route(
            "/fonts/{font_name}",
            serve_angular_font,
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        app.add_api_route(
            "/{asset_name}",
            serve_angular_asset,
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )

    return app
