"""Read-only browser contracts, HTTP primary adapter, and fixture-only Chromium CDP adapter."""

from __future__ import annotations

import base64
import json
import msvcrt
import os
import queue
import shutil
import sqlite3
import ssl
import tempfile
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any, Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import Field, model_validator

from ai_assistant.domain.lifecycle import StopActive
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.contracts import (
    RetrievalError,
    RetrievalQuery,
    SourceIdentity,
    SourceKind,
    TrustLabel,
)
from ai_assistant.retrieval.network import (
    ALLOWED_HTTP_METHODS,
    ExternalAdmissionContext,
    FixtureLoopbackPolicy,
    GuardedHttpFetcher,
    HttpFetchResult,
    NetworkLimits,
    NetworkPolicy,
    ValidatedTarget,
    extract_html_document,
    validate_admission,
    validate_url_and_resolve,
)
from ai_assistant.retrieval.sources import LoadedDocument, canonical_source_url
from ai_assistant.retrieval.trust import classify_retrieved_text
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.storage.database import Database
from ai_assistant.storage.repositories import TaskRecords

if TYPE_CHECKING:
    from ai_assistant.retrieval.admission import AdmittedLiveResearchLease

BrowserState = Literal["idle", "open", "navigating", "ready", "closed", "quarantined"]
BrowserAdapterKind = Literal["http_readonly", "chromium_cdp_fixture"]


def discover_chromium_browser(explicit_path: Path | None = None) -> Path | None:
    """Locate a canonical non-symlink Chromium browser without relying on cwd or PATH hijacking."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(explicit_path)
    for env_key, suffix in (
        ("ProgramFiles", r"Google\Chrome\Application\chrome.exe"),
        ("ProgramFiles(x86)", r"Google\Chrome\Application\chrome.exe"),
        ("LocalAppData", r"Google\Chrome\Application\chrome.exe"),
        ("ProgramFiles", r"Microsoft\Edge\Application\msedge.exe"),
        ("ProgramFiles(x86)", r"Microsoft\Edge\Application\msedge.exe"),
    ):
        base = os.environ.get(env_key, "").strip()
        if base:
            candidates.append(Path(base) / suffix)
    # Fixed standard Windows fallbacks when environment variables are scrubbed.
    candidates.extend(
        (
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        )
    )
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate).casefold()
        if key in seen or not candidate.is_absolute():
            continue
        seen.add(key)
        try:
            if (
                candidate.is_file()
                and not candidate.is_symlink()
                and candidate.resolve(strict=True) == candidate
            ):
                return candidate
        except OSError:
            continue
    return None


DEFAULT_CHROME_PATH = discover_chromium_browser() or Path(
    r"C:\Program Files\Google\Chrome\Application\chrome.exe"
)
_DENIED_CDP_RESOURCE_TYPES = frozenset(
    {"WebSocket", "EventSource", "Ping", "Beacon", "Prefetch", "CSPReport", "Manifest"}
)
_BLOCKED_TARGET_TYPES = frozenset({"page", "service_worker", "shared_worker", "worker"})
_RESOLVER_TYPE = Callable[[str, int], Sequence[str]]


class BrowserLimits(Contract):
    """Strict bounds enforcing 1 session, 1 page, network caps, and extraction limits."""

    max_sessions: Literal[1] = 1
    max_pages: Literal[1] = 1
    network: NetworkLimits = Field(default_factory=NetworkLimits)
    max_text_chars: int = Field(default=32_768, ge=256, le=65_536)
    max_links: int = Field(default=50, ge=1, le=200)


class BrowserNavigationRequest(Contract):
    """Authorized read-only navigation request to a single approved destination."""

    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    url: str = Field(min_length=1, max_length=2048)
    explicit_intent: bool
    egress_approved: bool
    expires_at: datetime
    limits: BrowserLimits = Field(default_factory=BrowserLimits)

    @model_validator(mode="after")
    def require_tz_aware(self) -> Self:
        if self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware.")
        return self


class PageMetadata(Contract):
    """Provenance and document metadata captured during read-only navigation."""

    requested_url: str = Field(min_length=1, max_length=2048)
    final_url: str = Field(min_length=1, max_length=2048)
    redirect_chain: tuple[str, ...] = ()
    title: str = ""
    description: str = ""
    canonical_url: str | None = None
    language: str | None = None
    content_type: str = Field(min_length=1, max_length=128)
    status_code: int = Field(ge=100, le=599)
    retrieved_at: datetime
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    transferred_bytes: int = Field(ge=0)
    decompressed_bytes: int = Field(ge=0)


class ExtractedLink(Contract):
    """Safe HTTP(S) hyperlink discovered on a read-only page."""

    href: str = Field(min_length=1, max_length=2048)
    text: str = Field(default="", max_length=256)
    rel: str = Field(default="", max_length=64)


class PageSnapshot(Contract):
    """Complete immutable snapshot produced by a read-only browser adapter."""

    metadata: PageMetadata
    text: str = Field(default="", repr=False)
    links: tuple[ExtractedLink, ...] = ()
    blocked_requests: tuple[str, ...] = ()
    blocked_targets: tuple[str, ...] = ()
    adapter_kind: BrowserAdapterKind


class BrowserFailure(Contract):
    """Structured sanitized browser failure."""

    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=256)


class BrowserSessionInfo(Contract):
    """Current lifecycle state of a read-only browser adapter session."""

    session_id: UUID
    adapter_kind: BrowserAdapterKind
    state: BrowserState
    active_pages: int = Field(ge=0, le=1)
    current_url: str | None = None
    fixture_only: bool


class BrowserAdapter(Protocol):
    def open_session(self) -> BrowserSessionInfo: ...

    def navigate(
        self,
        request: BrowserNavigationRequest,
        *,
        live_lease: AdmittedLiveResearchLease | None = None,
        cancel: Event | None = None,
    ) -> PageSnapshot: ...

    def extract_metadata(self) -> PageMetadata: ...

    def extract_text(self) -> str: ...

    def discover_links(self) -> tuple[ExtractedLink, ...]: ...

    def state(self) -> BrowserSessionInfo: ...

    def close(self) -> BrowserSessionInfo: ...


def _check_database_stop(database: Database | None, subject: UUID | None) -> None:
    if database is None:
        return
    if subject is not None:
        try:
            database.execution_gate.check_subject(subject)
        except StopActive:
            raise GatewayError("STOP_ACTIVE") from None

    def check_stop(connection: sqlite3.Connection) -> None:
        control = TaskRecords(connection).controls()
        if control.stop_latched or control.restore_pending:
            raise GatewayError("STOP_ACTIVE")

    database.read(check_stop)


class HttpReadOnlyBrowserAdapter:
    """Primary read-only browser adapter backed by GuardedHttpFetcher and stdlib HTMLParser."""

    def __init__(
        self,
        policy: NetworkPolicy,
        *,
        database: Database | None = None,
        resolver: _RESOLVER_TYPE | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        configured_secrets: tuple[str, ...] = (),
    ) -> None:
        self._fetcher = GuardedHttpFetcher(
            policy,
            resolver=resolver,
            ssl_context=ssl_context,
            transport_factory=transport_factory,
            clock=clock,
            configured_secrets=configured_secrets,
        )
        self._policy = policy
        self._database = database
        self._clock = clock
        self._session_id = uuid4()
        self._state: BrowserState = "idle"
        self._snapshot: PageSnapshot | None = None

    def open_session(self) -> BrowserSessionInfo:
        _check_database_stop(self._database, None)
        if self._state == "open" or self._state == "ready":
            return self.state()
        if self._state in {"closed", "quarantined"}:
            raise RetrievalError("RETRIEVAL_BROWSER_CLOSED")
        self._state = "open"
        return self.state()

    def navigate(
        self,
        request: BrowserNavigationRequest,
        *,
        live_lease: AdmittedLiveResearchLease | None = None,
        cancel: Event | None = None,
    ) -> PageSnapshot:
        if (cancel is not None and cancel.is_set()) or (
            live_lease is not None and live_lease.is_abandoned
        ):
            raise RetrievalError("RETRIEVAL_CANCELLED")
        _check_database_stop(self._database, request.subject)
        if self._state == "idle":
            self.open_session()
        if self._state not in {"open", "ready"}:
            raise RetrievalError("RETRIEVAL_BROWSER_CLOSED")
        if cancel is not None and cancel.is_set():
            raise RetrievalError("RETRIEVAL_CANCELLED")
        self._state = "navigating"
        admission = ExternalAdmissionContext(
            owner=request.owner,
            subject=request.subject,
            explicit_intent=request.explicit_intent,
            egress_approved=request.egress_approved,
            expires_at=request.expires_at,
            method="GET",
        )
        try:
            fetched = self._fetcher.fetch(
                request.url, admission, live_lease=live_lease, cancel=cancel
            )
            if fetched.content_type in {"text/html", "application/xhtml+xml"}:
                parsed = extract_html_document(
                    fetched.text,
                    base_url=fetched.final_url,
                    max_text_chars=request.limits.max_text_chars,
                    max_links=request.limits.max_links,
                )
                title = parsed.title
                description = parsed.description
                canonical = parsed.canonical_url
                language = parsed.language
                text = parsed.text
                links = tuple(
                    ExtractedLink(href=href, text=label, rel=rel)
                    for href, label, rel in parsed.links
                )
            else:
                title = ""
                description = ""
                canonical = None
                language = None
                text = fetched.text[: request.limits.max_text_chars]
                links = ()
            metadata = PageMetadata(
                requested_url=fetched.requested_url,
                final_url=fetched.final_url,
                redirect_chain=fetched.redirect_chain,
                title=title,
                description=description,
                canonical_url=canonical,
                language=language,
                content_type=fetched.content_type,
                status_code=fetched.status_code,
                retrieved_at=fetched.retrieved_at,
                content_sha256=fetched.content_sha256,
                transferred_bytes=fetched.transferred_bytes,
                decompressed_bytes=fetched.decompressed_bytes,
            )
            self._snapshot = PageSnapshot(
                metadata=metadata,
                text=text,
                links=links,
                adapter_kind="http_readonly",
            )
            self._state = "ready"
            return self._snapshot
        except BaseException:
            if self._state == "navigating":
                self._state = "open"
            raise

    def _require_snapshot(self) -> PageSnapshot:
        if self._snapshot is None or self._state != "ready":
            raise RetrievalError("RETRIEVAL_UNAVAILABLE")
        return self._snapshot

    def extract_metadata(self) -> PageMetadata:
        return self._require_snapshot().metadata

    def extract_text(self) -> str:
        return self._require_snapshot().text

    def discover_links(self) -> tuple[ExtractedLink, ...]:
        return self._require_snapshot().links

    def state(self) -> BrowserSessionInfo:
        return BrowserSessionInfo(
            session_id=self._session_id,
            adapter_kind="http_readonly",
            state=self._state,
            active_pages=1 if self._snapshot is not None and self._state == "ready" else 0,
            current_url=self._snapshot.metadata.final_url if self._snapshot is not None else None,
            fixture_only=isinstance(self._policy, FixtureLoopbackPolicy),
        )

    def close(self) -> BrowserSessionInfo:
        self._snapshot = None
        self._state = "closed"
        return self.state()


class IsolatedChromiumReadOnlyAdapter:
    """Fixture-only read-only Chromium CDP adapter over anonymous OS pipes and WindowsJob.

    CDP interception, ephemeral profiles, stripped environments, --host-resolver-rules, and
    Windows Job Objects are supplementary controls, NOT comprehensive OS isolation. This
    adapter therefore accepts strictly FixtureLoopbackPolicy and fails closed for real public
    network policies pending OS-enforced containment in P3-03B.
    """

    def __init__(
        self,
        policy: NetworkPolicy,
        *,
        chrome_path: Path = DEFAULT_CHROME_PATH,
        database: Database | None = None,
        resolver: _RESOLVER_TYPE | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        configured_secrets: tuple[str, ...] = (),
        post_load_drain_seconds: float = 0.25,
    ) -> None:
        if not isinstance(policy, FixtureLoopbackPolicy):
            raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")
        if os.name != "nt" or not chrome_path.is_file():
            raise RetrievalError("RETRIEVAL_UNAVAILABLE")
        self._policy = policy
        self._chrome_path = chrome_path.resolve()
        self._database = database
        self._resolver = resolver
        self._clock = clock
        self._secrets = configured_secrets
        self._drain_seconds = max(0.05, min(post_load_drain_seconds, 1.0))
        self._fetcher = GuardedHttpFetcher(
            policy,
            resolver=resolver,
            clock=clock,
            configured_secrets=configured_secrets,
        )

        self._session_id = uuid4()
        self._state: BrowserState = "idle"
        self._snapshot: PageSnapshot | None = None
        self._temp_root: Path | None = None
        self._profile_dir: Path | None = None
        self._job: WindowsJob | None = None
        self._pipe_write_fd: int | None = None
        self._pipe_read_fd: int | None = None
        self._msg_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._seq = 0
        self._primary_tid: str | None = None
        self._primary_sid: str | None = None
        self._primary_frame_id: str | None = None
        self._child_env_keys: tuple[str, ...] = ()

        # Per-navigation tracking state.
        self._nav_loaded = False
        self._nav_requested_url = ""
        self._nav_final_url = ""
        self._nav_redirect_chain: list[str] = []
        self._nav_requests_used = 0
        self._nav_denied_code: str | None = None
        self._nav_blocked_requests: list[str] = []
        self._nav_blocked_targets: list[str] = []
        self._nav_limits = NetworkLimits()
        self._nav_status_code = 200
        self._nav_content_type = "text/html"
        self._nav_admission: ExternalAdmissionContext | None = None
        self._nav_cancel: Event | None = None
        self._nav_fetch_result: HttpFetchResult | None = None

    @property
    def profile_dir(self) -> Path | None:
        return self._profile_dir

    @property
    def child_env_keys(self) -> tuple[str, ...]:
        return self._child_env_keys

    @property
    def job_active_count(self) -> int:
        if self._job is None or not self._job._job:
            return 0
        return self._job.active_count()

    def _build_minimal_env(self, temp_root: Path) -> dict[str, str]:
        env = {
            "SystemRoot": os.environ["SystemRoot"],
            "TEMP": str(temp_root),
            "TMP": str(temp_root),
        }
        self._child_env_keys = tuple(sorted(env))
        return env

    def _send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> int:
        if self._pipe_write_fd is None:
            raise RetrievalError("RETRIEVAL_BROWSER_CLOSED")
        self._seq += 1
        payload: dict[str, Any] = {"id": self._seq, "method": method, "params": params or {}}
        if session_id is not None:
            payload["sessionId"] = session_id
        encoded = json.dumps(payload).encode("utf-8") + b"\x00"
        os.write(self._pipe_write_fd, encoded)
        return self._seq

    def _reader_loop(self, read_fd: int) -> None:
        buf = bytearray()
        try:
            while True:
                chunk = os.read(read_fd, 65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while b"\x00" in buf:
                    raw, _, rest = buf.partition(b"\x00")
                    buf[:] = rest
                    if raw:
                        self._msg_queue.put(json.loads(raw.decode("utf-8")))
        except (OSError, ValueError):
            pass
        finally:
            self._msg_queue.put(None)

    def _handle_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Target.attachedToTarget":
            target_info = params.get("targetInfo") or {}
            tid = str(target_info.get("targetId", ""))
            ttype = str(target_info.get("type", ""))
            turl = str(target_info.get("url", ""))
            sid = str(params.get("sessionId", ""))
            waiting = bool(params.get("waitingForDebugger"))
            if tid == self._primary_tid:
                if waiting and sid:
                    self._safe_send("Runtime.runIfWaitingForDebugger", {}, sid)
                return
            if ttype in _BLOCKED_TARGET_TYPES:
                if turl.startswith(("chrome://", "chrome-extension://")):
                    if waiting and sid:
                        self._safe_send("Runtime.runIfWaitingForDebugger", {}, sid)
                else:
                    self._nav_blocked_targets.append(f"{ttype}:{turl}")
                    if tid:
                        self._safe_send("Target.closeTarget", {"targetId": tid})
                return
            if ttype == "iframe" and sid:
                self._safe_send("Network.enable", {}, sid)
                self._safe_send("Network.setBlockedURLs", {"urls": ["ws://*", "wss://*"]}, sid)
            if waiting and sid:
                self._safe_send("Runtime.runIfWaitingForDebugger", {}, sid)
            return

        if method == "Fetch.requestPaused":
            request_id = str(params.get("requestId", ""))
            req = params.get("request") or {}
            req_url = str(req.get("url", ""))
            req_method = str(req.get("method", "")).upper()
            resource_type = str(params.get("resourceType", ""))
            frame_id = params.get("frameId")
            is_doc = resource_type == "Document" and frame_id is not None
            is_main_doc = is_doc and (
                self._primary_frame_id is not None and str(frame_id) == self._primary_frame_id
            )

            denied_code: str | None = None
            if req_method not in ALLOWED_HTTP_METHODS:
                denied_code = "RETRIEVAL_METHOD_DENIED"
            elif resource_type in _DENIED_CDP_RESOURCE_TYPES:
                denied_code = "RETRIEVAL_EGRESS_DENIED"
            elif self._nav_requests_used >= self._nav_limits.max_requests:
                denied_code = "RETRIEVAL_AGGREGATE_LIMIT"
            else:
                try:
                    validate_url_and_resolve(req_url, self._policy, resolver=self._resolver)
                except RetrievalError as exc:
                    denied_code = str(exc)

            if denied_code is not None or not is_main_doc or self._nav_admission is None:
                self._nav_blocked_requests.append(req_url)
                if is_main_doc and self._nav_denied_code is None:
                    self._nav_denied_code = denied_code or "RETRIEVAL_EGRESS_DENIED"
                self._safe_send(
                    "Fetch.failRequest",
                    {"requestId": request_id, "errorReason": "BlockedByClient"},
                )
                return

            try:
                fetched = self._fetcher.fetch(req_url, self._nav_admission, cancel=self._nav_cancel)
            except RetrievalError as exc:
                self._nav_blocked_requests.append(req_url)
                if self._nav_denied_code is None:
                    self._nav_denied_code = str(exc)
                self._safe_send(
                    "Fetch.failRequest",
                    {"requestId": request_id, "errorReason": "BlockedByClient"},
                )
                return

            self._nav_requests_used += 1
            self._nav_fetch_result = fetched
            self._nav_final_url = fetched.final_url
            self._nav_redirect_chain = list(fetched.redirect_chain)
            self._nav_status_code = fetched.status_code
            self._nav_content_type = fetched.content_type
            csp = (
                "connect-src 'none'; frame-src 'none'; worker-src 'none'; "
                "object-src 'none'; form-action 'none'; base-uri 'none'"
            )
            self._safe_send(
                "Fetch.fulfillRequest",
                {
                    "requestId": request_id,
                    "responseCode": fetched.status_code,
                    "responseHeaders": [
                        {"name": "Content-Type", "value": f"{fetched.content_type}; charset=utf-8"},
                        {"name": "Content-Security-Policy", "value": csp},
                    ],
                    "body": base64.b64encode(fetched.text.encode("utf-8")).decode("ascii"),
                },
            )
            return

        if method == "Network.responseReceived":
            response = params.get("response") or {}
            if params.get("type") == "Document" and response.get("url") == self._nav_final_url:
                status = response.get("status")
                mime = response.get("mimeType")
                if isinstance(status, int):
                    self._nav_status_code = status
                if isinstance(mime, str) and mime:
                    self._nav_content_type = mime.lower()
            return

        if method == "Page.loadEventFired":
            self._nav_loaded = True

    def _safe_send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> None:
        try:
            self._send(method, params, session_id)
        except (OSError, RetrievalError):
            pass

    def _call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float = 5.0,
        cancel: Event | None = None,
    ) -> dict[str, Any]:
        cid = self._send(method, params, session_id)
        end = monotonic() + timeout
        while True:
            if cancel is not None and cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED")
            remaining = end - monotonic()
            if remaining <= 0:
                raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
            try:
                msg = self._msg_queue.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            if msg is None:
                raise RetrievalError("RETRIEVAL_NETWORK_ERROR")
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RetrievalError("RETRIEVAL_NETWORK_ERROR")
                return dict(msg.get("result") or {})
            self._handle_event(msg)

    def open_session(self) -> BrowserSessionInfo:
        _check_database_stop(self._database, None)
        if self._state in {"open", "ready"}:
            return self.state()
        if self._state in {"closed", "quarantined"}:
            raise RetrievalError("RETRIEVAL_BROWSER_CLOSED")

        temp_root = Path(tempfile.mkdtemp(prefix="ai_assistant_cdp_"))
        profile_dir = temp_root / "profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        # Ensure we never touch any existing owner browser profile directory.
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if local_app_data:
            owner_chrome = (Path(local_app_data) / "Google" / "Chrome" / "User Data").resolve()
            if profile_dir.resolve().is_relative_to(owner_chrome):
                shutil.rmtree(temp_root, ignore_errors=True)
                raise RetrievalError("RETRIEVAL_PATH_DENIED")

        self._temp_root = temp_root
        self._profile_dir = profile_dir

        r_in: int | None = None
        w_in: int | None = None
        r_out: int | None = None
        w_out: int | None = None
        nul_r: int | None = None
        nul_w: int | None = None
        try:
            r_in, w_in = os.pipe()
            r_out, w_out = os.pipe()
            nul_r = os.open(os.devnull, os.O_RDONLY)
            nul_w = os.open(os.devnull, os.O_WRONLY)
            h_in = msvcrt.get_osfhandle(r_in)
            h_out = msvcrt.get_osfhandle(w_out)
            h_nr = msvcrt.get_osfhandle(nul_r)
            h_nw = msvcrt.get_osfhandle(nul_w)
            for handle in (h_in, h_out, h_nr, h_nw):
                os.set_handle_inheritable(handle, True)

            args = (
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-component-extensions-with-background-pages",
                "--disable-background-networking",
                "--disable-sync",
                "--disable-default-apps",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--proxy-server=http://proxy.invalid:9",
                "--proxy-bypass-list=<-loopback>",
                f"--user-data-dir={profile_dir}",
                f"--remote-debugging-io-pipes={h_in},{h_out}",
                "--remote-debugging-pipe",
                "about:blank",
            )
            env = self._build_minimal_env(temp_root)
            self._job = WindowsJob(
                self._chrome_path,
                args,
                temp_root,
                environment=env,
                streams=(h_nr, h_nw, h_nw),
                extra_handles=(h_in, h_out),
            )
            # Close child ends in parent immediately after CreateProcessW.
            for fd in (r_in, w_out, nul_r, nul_w):
                os.close(fd)
            r_in = w_out = nul_r = nul_w = None
            self._pipe_write_fd = w_in
            self._pipe_read_fd = r_out
            w_in = r_out = None

            self._reader_thread = threading.Thread(
                target=self._reader_loop,
                args=(self._pipe_read_fd,),
                daemon=True,
            )
            self._reader_thread.start()

            self._call("Browser.setDownloadBehavior", {"behavior": "deny"}, timeout=10.0)
            self._call(
                "Fetch.enable",
                {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
                timeout=10.0,
            )
            targets_res = self._call("Target.getTargets", timeout=10.0)
            targets = targets_res.get("targetInfos") or []
            primary = next((t for t in targets if t.get("type") == "page"), None)
            if primary is None:
                raise RetrievalError("RETRIEVAL_UNAVAILABLE")
            self._primary_tid = str(primary["targetId"])
            attached = self._call(
                "Target.attachToTarget",
                {"targetId": self._primary_tid, "flatten": True},
                timeout=10.0,
            )
            self._primary_sid = str(attached["sessionId"])
            self._call(
                "Target.setAutoAttach",
                {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True},
                timeout=10.0,
            )
            self._call(
                "Target.setAutoAttach",
                {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True},
                session_id=self._primary_sid,
                timeout=10.0,
            )
            self._call("Network.enable", session_id=self._primary_sid, timeout=10.0)
            self._call(
                "Network.setBlockedURLs",
                {"urls": ["ws://*", "wss://*"]},
                session_id=self._primary_sid,
                timeout=10.0,
            )
            self._call("Page.enable", session_id=self._primary_sid, timeout=10.0)
            tree_res = self._call("Page.getFrameTree", session_id=self._primary_sid, timeout=10.0)
            frame_info = (tree_res.get("frameTree") or {}).get("frame") or {}
            frame_id = frame_info.get("id")
            if isinstance(frame_id, str) and frame_id:
                self._primary_frame_id = frame_id
            self._state = "open"
            return self.state()
        except BaseException:
            for open_fd in (r_in, w_in, r_out, w_out, nul_r, nul_w):
                if open_fd is not None:
                    try:
                        os.close(open_fd)
                    except OSError:
                        pass
            self.close()
            raise

    def navigate(
        self,
        request: BrowserNavigationRequest,
        *,
        live_lease: AdmittedLiveResearchLease | None = None,
        cancel: Event | None = None,
    ) -> PageSnapshot:
        _check_database_stop(self._database, request.subject)
        now = self._clock().astimezone(UTC)
        admission = ExternalAdmissionContext(
            owner=request.owner,
            subject=request.subject,
            explicit_intent=request.explicit_intent,
            egress_approved=request.egress_approved,
            expires_at=request.expires_at,
            method="GET",
        )
        validate_admission(admission, now=now, configured_secrets=self._secrets)
        if cancel is not None and cancel.is_set():
            raise RetrievalError("RETRIEVAL_CANCELLED")
        validate_url_and_resolve(request.url, self._policy, resolver=self._resolver)
        if self._state == "idle":
            self.open_session()
        if self._state not in {"open", "ready"} or self._primary_sid is None:
            raise RetrievalError("RETRIEVAL_BROWSER_CLOSED")

        self._state = "navigating"
        self._nav_loaded = False
        self._nav_requested_url = request.url
        self._nav_final_url = ""
        self._nav_redirect_chain = []
        self._nav_requests_used = 0
        self._nav_denied_code = None
        self._nav_blocked_requests = []
        self._nav_blocked_targets = []
        self._nav_limits = request.limits.network
        self._nav_status_code = 200
        self._nav_content_type = "text/html"
        self._nav_admission = admission
        self._nav_cancel = cancel
        self._nav_fetch_result = None
        deadline = monotonic() + request.limits.network.timeout_seconds

        try:
            self._call(
                "Page.navigate",
                {"url": request.url},
                session_id=self._primary_sid,
                timeout=max(0.1, deadline - monotonic()),
                cancel=cancel,
            )
            while not self._nav_loaded:
                if cancel is not None and cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                _check_database_stop(self._database, request.subject)
                if self._nav_denied_code is not None:
                    raise RetrievalError(self._nav_denied_code)
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
                try:
                    msg = self._msg_queue.get(timeout=min(0.1, remaining))
                except queue.Empty:
                    continue
                if msg is None:
                    raise RetrievalError("RETRIEVAL_NETWORK_ERROR")
                self._handle_event(msg)

            drain_end = min(deadline, monotonic() + self._drain_seconds)
            while monotonic() < drain_end:
                if cancel is not None and cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED")
                try:
                    msg = self._msg_queue.get(timeout=0.05)
                except queue.Empty:
                    break
                if msg is None:
                    break
                self._handle_event(msg)

            if self._nav_denied_code is not None:
                raise RetrievalError(self._nav_denied_code)

            # Extract rendered DOM without calling Runtime.evaluate.
            doc_res = self._call(
                "DOM.getDocument",
                {"depth": 1},
                session_id=self._primary_sid,
                timeout=max(0.1, deadline - monotonic()),
                cancel=cancel,
            )
            root_node = doc_res.get("root") or {}
            node_id = root_node.get("nodeId")
            if not isinstance(node_id, int):
                raise RetrievalError("RETRIEVAL_NETWORK_ERROR")
            html_res = self._call(
                "DOM.getOuterHTML",
                {"nodeId": node_id},
                session_id=self._primary_sid,
                timeout=max(0.1, deadline - monotonic()),
                cancel=cancel,
            )
            outer_html = str(html_res.get("outerHTML", ""))
            html_bytes = outer_html.encode("utf-8")
            if len(html_bytes) > request.limits.network.max_decompressed_bytes:
                raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
            if contains_credential(outer_html):
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
            try:
                reject_secret(outer_html, self._secrets, code="RETRIEVAL_CONTENT_DENIED")
            except GatewayError:
                raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None

            final_url = self._nav_final_url or request.url
            fetched = self._nav_fetch_result
            parsed = extract_html_document(
                outer_html,
                base_url=final_url,
                max_text_chars=request.limits.max_text_chars,
                max_links=request.limits.max_links,
            )
            metadata = PageMetadata(
                requested_url=request.url,
                final_url=final_url,
                redirect_chain=tuple(self._nav_redirect_chain),
                title=parsed.title,
                description=parsed.description,
                canonical_url=parsed.canonical_url,
                language=parsed.language,
                content_type=self._nav_content_type,
                status_code=self._nav_status_code,
                retrieved_at=self._clock().astimezone(UTC),
                content_sha256=sha256(html_bytes).hexdigest(),
                transferred_bytes=fetched.transferred_bytes
                if fetched is not None
                else len(html_bytes),
                decompressed_bytes=max(
                    len(html_bytes), fetched.decompressed_bytes if fetched is not None else 0
                ),
            )
            self._snapshot = PageSnapshot(
                metadata=metadata,
                text=parsed.text,
                links=tuple(
                    ExtractedLink(href=href, text=label, rel=rel)
                    for href, label, rel in parsed.links
                ),
                blocked_requests=tuple(self._nav_blocked_requests),
                blocked_targets=tuple(self._nav_blocked_targets),
                adapter_kind="chromium_cdp_fixture",
            )
            self._state = "ready"
            return self._snapshot
        except BaseException:
            if self._state == "navigating":
                self._state = "open"
            raise

    def _require_snapshot(self) -> PageSnapshot:
        if self._snapshot is None or self._state != "ready":
            raise RetrievalError("RETRIEVAL_UNAVAILABLE")
        return self._snapshot

    def extract_metadata(self) -> PageMetadata:
        return self._require_snapshot().metadata

    def extract_text(self) -> str:
        return self._require_snapshot().text

    def discover_links(self) -> tuple[ExtractedLink, ...]:
        return self._require_snapshot().links

    def state(self) -> BrowserSessionInfo:
        return BrowserSessionInfo(
            session_id=self._session_id,
            adapter_kind="chromium_cdp_fixture",
            state=self._state,
            active_pages=1 if self._snapshot is not None and self._state == "ready" else 0,
            current_url=self._snapshot.metadata.final_url if self._snapshot is not None else None,
            fixture_only=True,
        )

    def close(self) -> BrowserSessionInfo:
        if self._state == "closed":
            return self.state()
        self._snapshot = None
        cleanup_ok = True
        if self._pipe_write_fd is not None:
            self._safe_send("Browser.close")
        if self._job is not None:
            try:
                end = monotonic() + 3.0
                while self._job._job and self._job.active_count() > 0 and monotonic() < end:
                    sleep(0.05)
                if self._job._job and self._job.active_count() > 0:
                    self._job.terminate_sync()
                    term_end = monotonic() + 3.0
                    while (
                        self._job._job and self._job.active_count() > 0 and monotonic() < term_end
                    ):
                        sleep(0.05)
                if self._job._job and self._job.active_count() > 0:
                    cleanup_ok = False
            except OSError:
                cleanup_ok = False
            finally:
                try:
                    self._job._release()
                except OSError:
                    cleanup_ok = False
                self._job = None

        for attr in ("_pipe_write_fd", "_pipe_read_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)

        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)
            self._reader_thread = None

        if self._temp_root is not None:
            removed = False
            for _ in range(10):
                try:
                    shutil.rmtree(self._temp_root)
                    removed = not self._temp_root.exists()
                    break
                except OSError:
                    sleep(0.1)
            if not removed and self._temp_root.exists():
                cleanup_ok = False
            else:
                self._temp_root = None
                self._profile_dir = None

        self._primary_sid = None
        self._primary_tid = None
        self._state = "closed" if cleanup_ok else "quarantined"
        return self.state()


def _observed_addresses(metadata: PageMetadata) -> frozenset[str]:
    """Addresses this fetch proved to be one page. A canonical link must share its origin."""
    seen = [metadata.requested_url, *metadata.redirect_chain, metadata.final_url]
    if metadata.canonical_url:
        final, canonical = urlsplit(metadata.final_url), urlsplit(metadata.canonical_url)
        if (final.scheme, final.netloc.lower()) == (canonical.scheme, canonical.netloc.lower()):
            seen.append(metadata.canonical_url)
    return frozenset(canonical_source_url(url) for url in seen)


class BrowserRetrievalSource:
    """Bridge verified PageSnapshot outputs into P3-02 RetrievalSource with data-only trust."""

    def __init__(self, snapshots: Sequence[PageSnapshot]) -> None:
        self._snapshots = tuple(snapshots)

    @property
    def kind(self) -> SourceKind:
        return "external_browser"

    def load_documents(
        self,
        query: RetrievalQuery,
        *,
        cancel: Event | None,
        deadline: float,
        configured_secrets: tuple[str, ...],
    ) -> tuple[tuple[LoadedDocument, ...], int, int]:
        if cancel is not None and cancel.is_set():
            raise RetrievalError("RETRIEVAL_CANCELLED")
        if monotonic() >= deadline:
            raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
        docs: list[LoadedDocument] = []
        skipped = 0
        denied = 0
        for idx, snapshot in enumerate(self._snapshots, start=1):
            if cancel is not None and cancel.is_set():
                raise RetrievalError("RETRIEVAL_CANCELLED")
            if monotonic() >= deadline:
                raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")
            if len(docs) >= query.limits.max_files:
                raise RetrievalError("RETRIEVAL_FILE_LIMIT")
            parts = [p for p in (snapshot.metadata.title, snapshot.text) if p]
            text = "\n".join(parts)
            if not text.strip():
                skipped += 1
                continue
            raw = text.encode("utf-8")
            if len(raw) > query.limits.max_file_bytes:
                # The extractor caps characters, not bytes, so a long page always lands here.
                # Keep whole lines from its start instead of losing the page.
                text = raw[: query.limits.max_file_bytes].decode("utf-8", errors="ignore")
                text = text[: text.rfind("\n") + 1].rstrip() or text
                raw = text.encode("utf-8")
            try:
                classes = classify_retrieved_text(
                    text, kind="external_browser", configured_secrets=configured_secrets
                )
            except RetrievalError:
                denied += 1
                continue
            host = (urlsplit(snapshot.metadata.final_url).hostname or "unknown").lower()
            source = SourceIdentity(
                source_id=f"browser:{snapshot.adapter_kind}:{idx}",
                kind="external_browser",
                origin=f"browser/{host}",
                trust=TrustLabel.EXTERNAL_PUBLIC_BROWSER,
                content_sha256=sha256(raw).hexdigest(),
                source_url=snapshot.metadata.final_url,
                retrieved_at=snapshot.metadata.retrieved_at,
            )
            docs.append(
                LoadedDocument(
                    source=source,
                    text=text,
                    classes=classes,
                    pages=_observed_addresses(snapshot.metadata),
                )
            )
        return tuple(docs), skipped, denied
