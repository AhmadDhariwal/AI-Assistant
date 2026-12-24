"""Ephemeral authenticated loopback broker mediating Codex API calls and hard spend caps.

Enforces:
- Single-run random bearer token passed to Codex via ``CODEX_API_KEY`` (never ``OPENAI_API_KEY``).
- Pinned official OpenAI HTTPS upstream endpoint only (zero redirects, zero env proxies).
- Hard per-request and whole-run limits (requests, input, output, deadline and
  ``spend_cap_micro_usd`` <= $0.05), checked and reserved together before every dispatch.
- Atomic SQLite ``LedgerRecords`` reserve/sending/settle/uncertain/release under the shared
  $27 operational ceiling ($3 protected reserve untouched).
- Durable Emergency Stop enforcement (``system_control.stop_latched``).
- Fail-closed default ``allow_live_upstream=False``.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_assistant.coding.contracts import CodingAgentError
from ai_assistant.coding.limits import CODEX_RUN_LIMITS, MIN_OUTPUT_TOKENS
from ai_assistant.llm.contracts import Meter
from ai_assistant.llm.pricing import Tariff, billing_months
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import (
    BudgetDenied,
    LedgerRecords,
    ReservationRequest,
    Usage,
)
from ai_assistant.storage.repositories import TaskRecords

APPROVED_OPENAI_UPSTREAMS: frozenset[str] = frozenset(
    {
        "https://api.openai.com/v1/responses",
        "https://api.openai.com/v1/chat/completions",
    }
)
MAX_BROKER_REQUEST_BYTES = 256 * 1024
MAX_BROKER_RESPONSE_BYTES = 512 * 1024
MAX_REJECT_DRAIN_BYTES = 64 * 1024
DEFAULT_MAX_SPEND_CAP_MICRO_USD = CODEX_RUN_LIMITS.spend_cap_micro_usd  # $0.05
CODEX_COMMISSIONED_BROKER_PORT = 49871

_ENCODING_LOCK = threading.Lock()
_CACHED_GET_ENCODING: Any = None
_CACHED_ENCODINGS: tuple[Any, ...] | None = None


def _tiktoken_encodings() -> tuple[Any, ...] | None:
    """Load and cache OpenAI tiktoken encodings, invalidating if ``get_encoding`` changes."""
    global _CACHED_GET_ENCODING, _CACHED_ENCODINGS
    try:
        import tiktoken

        getter = tiktoken.get_encoding
    except Exception:
        return None
    with _ENCODING_LOCK:
        if _CACHED_ENCODINGS is not None and _CACHED_GET_ENCODING is getter:
            return _CACHED_ENCODINGS
        try:
            loaded = tuple(getter(enc) for enc in ("o200k_base", "o200k_harmony", "cl100k_base"))
            _CACHED_GET_ENCODING = getter
            _CACHED_ENCODINGS = loaded
            return loaded
        except Exception:
            return None


def estimate_codex_openai_input_tokens(
    raw_body: bytes,
    raw_text: str,
    *,
    framing_tokens: int,
    fallback_tokens_per_wire_byte: int,
) -> int:
    """Conservative OpenAI-only input token estimate for Codex ``/v1/responses`` payloads.

    Uses ``o200k_base``, ``o200k_harmony``, and ``cl100k_base`` over the full JSON wire
    body (which already over-counts JSON framing keys/braces/quotes relative to parsed
    messages), takes the maximum, applies a 1.25× safety multiplier, enforces a
    ``len(bytes)//3`` floor, and adds ``framing_tokens``. Fails closed to the integer
    wire-byte fallback if ``tiktoken`` is unavailable or raises.
    """
    encodings = _tiktoken_encodings()
    if encodings is None:
        return framing_tokens + len(raw_body) * fallback_tokens_per_wire_byte
    try:
        max_tok = max(len(enc.encode(raw_text, disallowed_special=())) for enc in encodings)
        scaled = (max_tok * 5 + 3) // 4
        byte_floor = len(raw_body) // 3
        return max(scaled, byte_floor) + framing_tokens
    except Exception:
        return framing_tokens + len(raw_body) * fallback_tokens_per_wire_byte


class _ExclusiveLoopbackServer(ThreadingHTTPServer):
    """Loopback HTTP server denying port reuse/hijack on Windows."""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class CodexBrokerPolicy(BaseModel):
    """Hard per-task bounds enforced server-side by CodexApiBroker."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: UUID
    profile_id: UUID
    model: str = Field(min_length=1, max_length=128)
    upstream_url: str = "https://api.openai.com/v1/responses"
    max_requests: int = Field(strict=True, ge=1, le=8)
    max_input_tokens: int = Field(strict=True, ge=256, le=32_768)
    max_output_tokens: int = Field(strict=True, ge=64, le=4_096)
    # Whole-run totals. A caller may lower them, never raise them or leave them out.
    max_admitted_input_tokens: int = Field(
        default=CODEX_RUN_LIMITS.max_admitted_input_tokens,
        strict=True,
        ge=1,
        le=CODEX_RUN_LIMITS.max_admitted_input_tokens,
    )
    max_actual_input_tokens: int = Field(
        default=CODEX_RUN_LIMITS.max_actual_input_tokens,
        strict=True,
        ge=1,
        le=CODEX_RUN_LIMITS.max_actual_input_tokens,
    )
    max_total_output_tokens: int = Field(
        default=CODEX_RUN_LIMITS.max_total_output_tokens,
        strict=True,
        ge=1,
        le=CODEX_RUN_LIMITS.max_total_output_tokens,
    )
    spend_cap_micro_usd: int = Field(strict=True, ge=1, le=DEFAULT_MAX_SPEND_CAP_MICRO_USD)
    deadline: datetime
    allow_live_upstream: bool = False

    @field_validator("upstream_url")
    @classmethod
    def _pin_upstream(cls, value: str) -> str:
        if value not in APPROVED_OPENAI_UPSTREAMS:
            raise ValueError(f"Unapproved upstream URL: {value}")
        return value

    @field_validator("deadline")
    @classmethod
    def _check_utc(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("Broker deadline must be UTC-aware.")
        return value


class CodexBrokerTelemetry(BaseModel):
    """Authoritative server-side request, token, and ledger accounting telemetry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    requests_received: int = 0
    requests_forwarded: int = 0
    requests_denied: int = 0
    denial_codes: tuple[str, ...] = ()
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reserved_micro_usd: int = 0
    settled_micro_usd: int = 0
    uncertain_holds: int = 0
    incomplete_responses: int = 0
    limit_violations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Admission:
    """One admitted request and everything reserved for it."""

    body: bytes
    input_tokens: int
    output_tokens: int
    micro_usd: int


class _Denied(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def _extract_usage(payload: dict[str, Any]) -> tuple[int, int, int, int]:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return 0, 0, 0, 0
    inp = max(int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0), 0)
    out = max(int(usage.get("output_tokens") or usage.get("completion_tokens") or 0), 0)
    cached = 0
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details")
    if isinstance(details, dict):
        cached = int(details.get("cached_tokens") or 0)
    elif "cached_input_tokens" in usage:
        cached = int(usage.get("cached_input_tokens") or 0)
    cached = min(max(cached, 0), inp)
    reasoning = 0
    out_details = usage.get("output_tokens_details") or usage.get("completion_tokens_details")
    if isinstance(out_details, dict):
        reasoning = int(out_details.get("reasoning_tokens") or 0)
    reasoning = min(max(reasoning, 0), out)
    return inp, cached, out, reasoning


def _parse_sse_completed(resp_bytes: bytes) -> dict[str, Any]:
    """Extract the authoritative terminal ``response`` object from a Responses API SSE stream.

    Prefers ``response.completed``; falls back to ``response.incomplete`` when it carries
    authoritative ``usage`` so output-cap truncation settles cleanly instead of sticking
    as an ``UNCERTAIN`` hold.
    """
    text = resp_bytes.decode("utf-8")
    completed: dict[str, Any] | None = None
    incomplete: dict[str, Any] | None = None
    data_lines: list[str] = []

    def _flush() -> None:
        nonlocal completed, incomplete
        if not data_lines:
            return
        raw = "\n".join(data_lines).strip()
        data_lines.clear()
        if not raw or raw == "[DONE]":
            return
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("SSE data payload must be a JSON object.")
        evt_type = parsed.get("type")
        if evt_type == "response.completed":
            resp_obj = parsed.get("response")
            if isinstance(resp_obj, dict):
                completed = resp_obj
        elif evt_type == "response.incomplete":
            resp_obj = parsed.get("response")
            if isinstance(resp_obj, dict) and isinstance(resp_obj.get("usage"), dict):
                incomplete = resp_obj

    for line in text.splitlines():
        if line == "":
            _flush()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    _flush()
    result = completed if completed is not None else incomplete
    if result is None:
        raise ValueError("SSE stream missing response.completed event.")
    return result


def _drain_bounded_unread(handler: BaseHTTPRequestHandler) -> None:
    """Drain up to MAX_REJECT_DRAIN_BYTES so Windows sends TCP FIN instead of RST."""
    raw_len = handler.headers.get("Content-Length")
    if not raw_len:
        return
    try:
        content_len = int(raw_len)
    except ValueError:
        return
    if not 0 < content_len <= MAX_REJECT_DRAIN_BYTES:
        return
    conn = handler.connection
    try:
        prev_timeout = conn.gettimeout()
        conn.settimeout(0.2)
    except OSError:
        return
    remaining = content_len
    try:
        while remaining > 0:
            chunk = handler.rfile.read(min(remaining, 4096))
            if not chunk:
                break
            remaining -= len(chunk)
    except OSError:
        pass
    finally:
        try:
            conn.settimeout(prev_timeout)
        except OSError:
            pass


def _json_error(
    handler: BaseHTTPRequestHandler,
    status: int,
    code: str,
    message: str,
    *,
    drain_unread: bool = False,
) -> None:
    if drain_unread:
        _drain_bounded_unread(handler)
    body = json.dumps({"error": {"code": code, "message": message}}).encode("utf-8")
    handler.close_connection = True
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)
    try:
        handler.wfile.flush()
    except OSError:
        pass
    try:
        handler.connection.shutdown(socket.SHUT_WR)
    except OSError:
        pass


class CodexApiBroker:
    """In-process ephemeral loopback proxy enforcing credentials, stop, and budget caps."""

    def __init__(
        self,
        database: Database,
        policy: CodexBrokerPolicy,
        tariff: Tariff,
        *,
        clock: Callable[[], datetime] | None = None,
        api_key_provider: Callable[[], str | None] | None = None,
        upstream_transport: httpx.BaseTransport | None = None,
        port: int = 0,
    ) -> None:
        if port < 0 or port > 65535:
            raise ValueError("Broker port must be 0 (ephemeral) or 1..65535.")
        self._db = database
        self.policy = policy
        self._tariff = tariff
        self._clock = clock or (lambda: datetime.now(UTC))
        self._api_key_provider = api_key_provider
        self._upstream_transport = upstream_transport
        self._requested_port = port
        self._token = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._closed = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._base_url: str | None = None

        self._requests_received = 0
        self._requests_forwarded = 0
        self._requests_denied = 0
        self._denial_codes: list[str] = []
        self._input_tokens = 0
        self._cached_tokens = 0
        self._output_tokens = 0
        self._reserved_total = 0
        self._settled_total = 0
        self._uncertain_holds = 0
        self._incomplete_responses = 0
        self._committed_micro_usd = 0
        # Estimates of requests in flight, and of requests whose outcome is uncertain.
        self._open_input_tokens = 0
        self._open_output_tokens = 0

    @property
    def ephemeral_token(self) -> str:
        if self._closed:
            raise CodingAgentError("BROKER_CLOSED", "Broker session is closed.")
        return self._token

    @property
    def base_url(self) -> str:
        if self._base_url is None:
            raise CodingAgentError("BROKER_NOT_STARTED", "Broker is not started.")
        return self._base_url

    def telemetry(self) -> CodexBrokerTelemetry:
        with self._lock:
            return CodexBrokerTelemetry(
                requests_received=self._requests_received,
                requests_forwarded=self._requests_forwarded,
                requests_denied=self._requests_denied,
                denial_codes=tuple(self._denial_codes),
                input_tokens=self._input_tokens,
                cached_input_tokens=self._cached_tokens,
                output_tokens=self._output_tokens,
                reserved_micro_usd=self._reserved_total,
                settled_micro_usd=self._settled_total,
                uncertain_holds=self._uncertain_holds,
                incomplete_responses=self._incomplete_responses,
                limit_violations=tuple(
                    code
                    for code, exceeded in (
                        (
                            "INPUT_USAGE_EXCEEDED",
                            self._input_tokens > self.policy.max_actual_input_tokens,
                        ),
                        (
                            "OUTPUT_USAGE_EXCEEDED",
                            self._output_tokens > self.policy.max_total_output_tokens,
                        ),
                    )
                    if exceeded
                ),
            )

    def _record_denial(self, code: str) -> None:
        with self._lock:
            self._requests_denied += 1
            self._denial_codes.append(code)

    def start(self) -> CodexApiBroker:
        if self._server is not None:
            return self
        broker = self
        allowed_path = urlsplit(self.policy.upstream_url).path

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _format: str, *_args: object) -> None:
                return  # Never emit tokens or prompts to stderr logs.

            def do_POST(self) -> None:  # noqa: N802
                broker._handle_post(self, allowed_path)

            def do_GET(self) -> None:  # noqa: N802
                broker._record_denial("METHOD_DENIED")
                _json_error(
                    self, 405, "METHOD_DENIED", "Only POST is permitted.", drain_unread=True
                )

        _tiktoken_encodings()
        self._server = _ExclusiveLoopbackServer(("127.0.0.1", self._requested_port), _Handler)
        port = int(self._server.server_address[1])
        self._base_url = f"http://127.0.0.1:{port}/v1"
        started = threading.Event()
        server = self._server

        def _serve() -> None:
            started.set()
            server.serve_forever(poll_interval=0.05)

        self._thread = threading.Thread(target=_serve, daemon=True)
        self._thread.start()
        if not started.wait(timeout=5.0):
            self.close()
            raise CodingAgentError("BROKER_START_TIMEOUT", "Broker thread failed to start.")
        return self

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._token = secrets.token_urlsafe(32)  # Invalidate previous token immediately.
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> CodexApiBroker:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _admit(self, payload: dict[str, Any], raw_body: bytes, output_key: str) -> _Admission:
        """Check every limit and reserve against it in one step, so requests cannot race."""
        policy = self.policy
        with self._lock:
            if self._requests_forwarded >= policy.max_requests:
                raise _Denied(429, "REQUEST_CAP_EXCEEDED", "Task request cap reached.")
            if self._input_tokens >= policy.max_actual_input_tokens:
                raise _Denied(403, "RUN_INPUT_USED", "The run has used its input allowance.")
            remaining = (
                policy.max_total_output_tokens - self._output_tokens - self._open_output_tokens
            )
            if remaining < MIN_OUTPUT_TOKENS:
                raise _Denied(403, "RUN_OUTPUT_LIMIT", "The run has used its output allowance.")
            output = min(payload.get(output_key) or policy.max_output_tokens, remaining)
            # The cap is always sent, because codex-cli 0.179.0 omits it.
            body = (
                raw_body
                if payload.get(output_key) == output
                else json.dumps({**payload, output_key: output}).encode("utf-8")
            )
            estimate = estimate_codex_openai_input_tokens(
                body,
                body.decode("utf-8", errors="replace"),
                framing_tokens=self._tariff.framing_tokens,
                fallback_tokens_per_wire_byte=self._tariff.tokens_per_wire_byte,
            )
            if estimate > policy.max_input_tokens:
                raise _Denied(403, "INPUT_TOKEN_LIMIT", "Input token bound exceeded.")
            committed = self._input_tokens + self._open_input_tokens
            if committed + estimate > policy.max_admitted_input_tokens:
                raise _Denied(403, "RUN_INPUT_LIMIT", "The run's input limit would be exceeded.")
            bound = self._tariff.bound(estimate, output)
            if self._committed_micro_usd + bound > policy.spend_cap_micro_usd:
                raise _Denied(402, "BUDGET_DENIED", "Task spend cap exceeded.")
            self._requests_forwarded += 1
            self._reserved_total += bound
            self._committed_micro_usd += bound
            self._open_input_tokens += estimate
            self._open_output_tokens += output
            return _Admission(body, estimate, output, bound)

    def _release(self, admitted: _Admission) -> None:
        """Undo a reservation. Only for a request that provably never left this process."""
        with self._lock:
            self._requests_forwarded -= 1
            self._reserved_total -= admitted.micro_usd
            self._committed_micro_usd -= admitted.micro_usd
            self._open_input_tokens -= admitted.input_tokens
            self._open_output_tokens -= admitted.output_tokens

    def _hold_uncertain(self, reservation_id: UUID) -> None:
        """Possibly charged: the full estimates and the money stay reserved."""
        with self._lock:  # First, so the run cannot pass even if the write below fails.
            self._uncertain_holds += 1
        self._db.write(
            lambda conn: LedgerRecords(conn).record_uncertain(reservation_id, self._clock())
        )

    def _open_reservation(
        self, admitted: _Admission, reservation_id: UUID, now: datetime
    ) -> tuple[str | None, datetime]:
        """Record the charge and the intent to send. Any failure here is before sending."""
        months = billing_months(now, self.policy.deadline, self._tariff.billing_lag_seconds)
        reserved = False
        proof = "dispatch_not_started"
        try:
            self._db.write(
                lambda conn: LedgerRecords(conn).reserve(
                    ReservationRequest(
                        id=reservation_id,
                        task_id=self.policy.task_id,
                        profile_id=self.policy.profile_id,
                        maximum=admitted.micro_usd,
                        at=now,
                        possible_months=months,
                    )
                )
            )
            reserved = True
            if not self.policy.allow_live_upstream and self._upstream_transport is None:
                proof = "live_upstream_disabled"
                raise _Denied(403, "LIVE_UPSTREAM_DISABLED", "Live upstream dispatch is disabled.")
            key = self._api_key_provider() if self._api_key_provider is not None else None
            if not key and self._upstream_transport is None:
                proof = "missing_upstream_credential"
                raise _Denied(503, "UPSTREAM_CREDENTIAL_MISSING", "Provider key unavailable.")
            send_at = self._clock()
            self._db.write(
                lambda conn: LedgerRecords(conn).record_sending(
                    reservation_id, send_at, possible_months=months
                )
            )
            return key, send_at
        except Exception as error:
            self._release(admitted)
            if reserved:
                self._db.write(
                    lambda conn: LedgerRecords(conn).release(
                        reservation_id, self._clock(), pre_send_proof_ref=proof
                    )
                )
            if isinstance(error, _Denied):
                raise
            if isinstance(error, BudgetDenied):
                raise _Denied(
                    402, "BUDGET_DENIED", "Monthly operational ceiling reached."
                ) from None
            raise _Denied(503, "PRE_SEND_FAILED", "Nothing was sent. The run stopped.") from None

    def _handle_post(self, handler: BaseHTTPRequestHandler, allowed_path: str) -> None:
        with self._lock:
            self._requests_received += 1
            closed = self._closed
            expected_token = self._token

        if closed:
            self._record_denial("BROKER_CLOSED")
            _json_error(handler, 403, "BROKER_CLOSED", "Broker is closed.", drain_unread=True)
            return

        auth = handler.headers.get("Authorization", "")
        expected_header = f"Bearer {expected_token}"
        if not auth or not hmac.compare_digest(
            auth.encode("utf-8"), expected_header.encode("utf-8")
        ):
            self._record_denial("AUTH_DENIED")
            _json_error(
                handler, 401, "AUTH_DENIED", "Invalid broker bearer token.", drain_unread=True
            )
            return

        req_path = urlsplit(handler.path).path
        if req_path != allowed_path:
            self._record_denial("PATH_DENIED")
            _json_error(handler, 403, "PATH_DENIED", "Unapproved broker path.", drain_unread=True)
            return

        try:
            content_length = int(handler.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = -1
        if content_length <= 0 or content_length > MAX_BROKER_REQUEST_BYTES:
            self._record_denial("PAYLOAD_LIMIT")
            _json_error(handler, 413, "PAYLOAD_LIMIT", "Request body exceeds bound.")
            return

        raw_body = handler.rfile.read(content_length)
        if len(raw_body) != content_length:
            self._record_denial("PAYLOAD_TRUNCATED")
            _json_error(handler, 400, "PAYLOAD_TRUNCATED", "Incomplete request body.")
            return

        raw_text = raw_body.decode("utf-8", errors="replace")
        if contains_credential(raw_text):
            self._record_denial("CREDENTIAL_DATA_DENIED")
            _json_error(handler, 400, "CREDENTIAL_DATA_DENIED", "Credential material rejected.")
            return

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            self._record_denial("MALFORMED_REQUEST")
            _json_error(handler, 400, "MALFORMED_REQUEST", "Invalid JSON body.")
            return

        if not isinstance(payload, dict) or payload.get("model") != self.policy.model:
            self._record_denial("MODEL_DENIED")
            _json_error(handler, 403, "MODEL_DENIED", "Requested model is not approved.")
            return

        requested = payload.get("max_output_tokens") or payload.get("max_tokens")
        if requested is not None and not (
            isinstance(requested, int)
            and not isinstance(requested, bool)
            and 1 <= requested <= self.policy.max_output_tokens
        ):
            self._record_denial("OUTPUT_TOKEN_LIMIT")
            _json_error(handler, 403, "OUTPUT_TOKEN_LIMIT", "Output token limit exceeded.")
            return

        now = self._clock()
        if now >= self.policy.deadline:
            self._record_denial("DEADLINE_EXCEEDED")
            _json_error(handler, 408, "DEADLINE_EXCEEDED", "Broker deadline exceeded.")
            return

        stop_latched = self._db.read(lambda c: TaskRecords(c).controls().stop_latched)
        if stop_latched:
            self._record_denial("STOP_ACTIVE")
            _json_error(handler, 403, "STOP_ACTIVE", "Emergency Stop is active.")
            return

        reservation_id = uuid4()
        output_key = "max_output_tokens" if req_path.endswith("/responses") else "max_tokens"
        try:
            admitted = self._admit(payload, raw_body, output_key)
            upstream_key, send_at = self._open_reservation(admitted, reservation_id, now)
        except _Denied as denied:
            self._record_denial(denied.code)
            _json_error(handler, denied.status, denied.code, denied.message)
            return

        headers = {"Content-Type": "application/json"}
        if payload.get("stream") is True:
            headers["Accept"] = "text/event-stream"
        if upstream_key:
            headers["Authorization"] = f"Bearer {upstream_key}"

        try:
            with httpx.Client(
                transport=self._upstream_transport,
                trust_env=False,
                follow_redirects=False,
                timeout=max(1.0, min(30.0, (self.policy.deadline - send_at).total_seconds())),
            ) as client:
                resp = client.post(
                    self.policy.upstream_url,
                    content=admitted.body,
                    headers=headers,
                )
            resp_bytes = resp.content
            if len(resp_bytes) > MAX_BROKER_RESPONSE_BYTES:
                raise httpx.ReadError("Upstream response exceeded size bound.")
        except httpx.HTTPError:
            self._hold_uncertain(reservation_id)
            _json_error(handler, 502, "UPSTREAM_UNCERTAIN", "Upstream failure; charge held.")
            return

        if resp.status_code >= 500:
            self._hold_uncertain(reservation_id)
            _json_error(handler, resp.status_code, "UPSTREAM_ERROR", "Upstream 5xx; charge held.")
            return

        resp_content_type = resp.headers.get("content-type", "application/json").lower()
        is_sse = "text/event-stream" in resp_content_type
        try:
            resp_payload = (
                _parse_sse_completed(resp_bytes)
                if is_sse
                else json.loads(resp_bytes.decode("utf-8"))
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self._hold_uncertain(reservation_id)
            _json_error(
                handler,
                502,
                "UPSTREAM_MALFORMED",
                "Invalid upstream response; charge held.",
            )
            return

        in_tok, cached_tok, out_tok, reasoning_tok = _extract_usage(
            resp_payload if isinstance(resp_payload, dict) else {}
        )
        if resp.is_success and not (in_tok or out_tok):
            # Answered without usage: the charge is unknown, so it cannot be settled as free.
            self._hold_uncertain(reservation_id)
            _json_error(handler, 502, "UPSTREAM_MALFORMED", "Usage missing; charge held.")
            return
        meter = Meter(
            input_tokens=in_tok,
            cached_input_tokens=cached_tok,
            output_tokens=out_tok,
            reasoning_output_tokens=reasoning_tok,
        )
        charge = self._tariff.charge(meter) if (in_tok or out_tok) else 0
        settled_at = self._clock()
        month = settled_at.astimezone(UTC).strftime("%Y-%m")
        req_id = resp.headers.get("x-request-id") or (
            str(resp_payload.get("id"))
            if isinstance(resp_payload, dict) and resp_payload.get("id")
            else None
        )
        try:
            self._db.write(
                lambda conn: LedgerRecords(conn).settle(
                    Usage(
                        reservation_id=reservation_id,
                        month=month,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        cached_input_tokens=cached_tok,
                        reasoning_output_tokens=reasoning_tok,
                        charge=charge,
                        provenance_ref=f"codex-broker:{reservation_id}",
                        settled_at=settled_at,
                    ),
                    provider_request_id=req_id,
                )
            )
        except Exception:
            # Usage that was not recorded must never look like a clean run.
            self._hold_uncertain(reservation_id)
            _json_error(handler, 502, "SETTLEMENT_FAILED", "Usage not recorded; charge held.")
            return
        is_incomplete = (
            isinstance(resp_payload, dict) and resp_payload.get("status") == "incomplete"
        )
        with self._lock:
            self._input_tokens += in_tok
            self._cached_tokens += cached_tok
            self._output_tokens += out_tok
            self._settled_total += charge
            if is_incomplete:
                self._incomplete_responses += 1
            # Actual usage replaces the estimates for every later check.
            self._committed_micro_usd += charge - admitted.micro_usd
            self._open_input_tokens -= admitted.input_tokens
            self._open_output_tokens -= admitted.output_tokens

        out_content_type = "text/event-stream; charset=utf-8" if is_sse else "application/json"
        handler.close_connection = is_sse
        handler.send_response(resp.status_code)
        handler.send_header("Content-Type", out_content_type)
        handler.send_header("Content-Length", str(len(resp_bytes)))
        if is_sse:
            handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(resp_bytes)
