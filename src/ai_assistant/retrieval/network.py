"""Pinned-IP HTTP network admission, SSRF controls, decompression bounds, and HTML extraction."""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import typing
import zlib
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from html.parser import HTMLParser
from threading import Event, Lock, Thread
from time import monotonic
from typing import TYPE_CHECKING, Literal, Self
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpcore
import httpx
from httpcore._backends.base import SOCKET_OPTION
from httpcore._backends.sync import SyncStream
from pydantic import Field, model_validator

from ai_assistant.config import is_ci_environment
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.secrets import reject_secret
from ai_assistant.retrieval.contracts import RetrievalError

if TYPE_CHECKING:
    from ai_assistant.retrieval.admission import AdmittedLiveResearchLease

HttpReadMethod = Literal["GET", "HEAD"]
ALLOWED_HTTP_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})
ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {"text/html", "application/xhtml+xml", "text/plain", "text/markdown"}
)
ALLOWED_CONTENT_ENCODINGS: frozenset[str] = frozenset({"", "identity", "gzip", "deflate"})
FORBIDDEN_REQUEST_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "x-api-key",
        "x-auth-token",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
    }
)
PROTECTED_LOCAL_PORTS: frozenset[int] = frozenset({8000, 11434})
TLS_SLICE_SECONDS = 0.05  # How long a TLS call waits before it looks for a cancel again.

_FORBIDDEN_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
    ".localdomain",
)
_DISALLOWED_LINK_SCHEMES = (
    "javascript:",
    "data:",
    "file:",
    "vbscript:",
    "blob:",
    "about:",
    "chrome:",
    "chrome-extension:",
    "view-source:",
    "ws:",
    "wss:",
    "ftp:",
)
_SKIP_HTML_TAGS = frozenset(
    # Not "form": some sites wrap the whole page in one. Search forms are skipped by role.
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "nav",
        "footer",
        "aside",
        "button",
        "select",
    }
)
_SKIP_ARIA_ROLES = frozenset({"navigation", "contentinfo", "search", "complementary"})
_SKIP_HTML_CLASSES = frozenset(
    {
        "sphinxsidebar",
        "related",
        "breadcrumb",
        "breadcrumbs",
        "toctree-wrapper",
        "toc-drawer",
        "sidebar-drawer",
        "headerlink",
        "skip-link",
        "site-nav",
        "nav-menu",
        "edit-this-page",
        "cookie-banner",
    }
)
_MAIN_CONTENT_TAGS = frozenset({"main", "article"})
_MAIN_CONTENT_CLASSES = frozenset({"document", "body"})
_VOID_HTML_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_HEADING_HTML_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_HTML_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "li",
        "tr",
        "br",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "blockquote",
        "dl",
        "dt",
        "table",
        "thead",
        "tbody",
        "main",
        "hr",
    }
)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_BROADCAST = ipaddress.ip_network("255.255.255.255/32")
_BENCHMARK = ipaddress.ip_network("198.18.0.0/15")
_RESERVED_V4 = ipaddress.ip_network("240.0.0.0/4")
_DOC_NETS = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("2001:db8::/32"),
)
_ULA_V6 = ipaddress.ip_network("fc00::/7")
_WHITESPACE = re.compile(r"\s+")
_INLINE_SPACE = re.compile(r"[^\S\n]+")
_RESOLVER_TYPE = Callable[[str, int], Sequence[str]]


class NetworkLimits(Contract):
    """Hard bounds covering redirects, wire size, decompressed size, time, and aggregate budget."""

    max_redirects: int = Field(default=3, ge=0, le=5)
    timeout_seconds: float = Field(default=5.0, gt=0, le=15.0)
    max_transferred_bytes: int = Field(default=262_144, ge=1024, le=1_048_576)
    max_decompressed_bytes: int = Field(default=262_144, ge=1024, le=1_048_576)
    max_aggregate_bytes: int = Field(default=524_288, ge=1024, le=2_097_152)
    max_requests: int = Field(default=4, ge=1, le=10)
    max_retries: Literal[0] = 0


def _canonical_origin(raw: str, *, allow_http: bool) -> str:
    if (
        not raw
        or not raw.isascii()
        or "\\" in raw
        or any(ch.isspace() or ord(ch) < 32 for ch in raw)
    ):
        raise ValueError("Invalid origin format.")
    parsed = urlsplit(raw)
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if (
        parsed.scheme not in allowed_schemes
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Origin must be a canonical scheme://host[:port] URL without credentials.")
    host = parsed.hostname.lower().rstrip(".")
    default_port = 443 if parsed.scheme == "https" else 80
    port = parsed.port or default_port
    if ":" in host:
        return (
            f"{parsed.scheme}://[{host}]"
            if port == default_port
            else f"{parsed.scheme}://[{host}]:{port}"
        )
    return (
        f"{parsed.scheme}://{host}" if port == default_port else f"{parsed.scheme}://{host}:{port}"
    )


class PublicNetworkPolicy(Contract):
    """Strict public-network admission policy; real dispatch remains disabled in P3-03A."""

    allowed_origins: tuple[str, ...] = Field(min_length=1, max_length=16)
    allow_http_public: bool = False
    allow_real_public_dispatch: Literal[False] = False
    limits: NetworkLimits = Field(default_factory=NetworkLimits)

    @model_validator(mode="after")
    def validate_origins(self) -> Self:
        normalized: list[str] = []
        for origin in self.allowed_origins:
            canonical = _canonical_origin(origin, allow_http=self.allow_http_public)
            if canonical not in normalized:
                normalized.append(canonical)
        object.__setattr__(self, "allowed_origins", tuple(normalized))
        return self


class FixtureLoopbackPolicy(Contract):
    """Structurally separate loopback-only test fixture policy.

    Cannot be passed to real public retrieval paths or reach ports 8000 / 11434,
    unrelated local listeners, private ranges, or internet hosts.
    """

    allowed_ports: frozenset[int] = Field(min_length=1, max_length=8)
    allowed_hostnames: tuple[str, ...] = Field(default=("127.0.0.1",), min_length=1, max_length=8)
    allow_http: bool = True
    allow_https: bool = True
    limits: NetworkLimits = Field(default_factory=NetworkLimits)

    @model_validator(mode="after")
    def validate_fixture_scope(self) -> Self:
        if not self.allow_http and not self.allow_https:
            raise ValueError("Fixture policy must permit http or https.")
        for port in self.allowed_ports:
            if port < 1024 or port > 65535 or port in PROTECTED_LOCAL_PORTS:
                raise ValueError("Fixture port is invalid or protected.")
        normalized: list[str] = []
        for host in self.allowed_hostnames:
            lowered = host.strip().lower().rstrip(".")
            if not lowered or not lowered.isascii() or any(ch.isspace() for ch in lowered):
                raise ValueError("Invalid fixture hostname.")
            if lowered == "localhost" or lowered.endswith(".local"):
                raise ValueError("Use explicit loopback IP or synthetic fixture hostname.")
            if lowered not in normalized:
                normalized.append(lowered)
        object.__setattr__(self, "allowed_hostnames", tuple(normalized))
        return self


NetworkPolicy = PublicNetworkPolicy | FixtureLoopbackPolicy


class ExternalAdmissionContext(Contract):
    """Per-request owner intent, approval, expiry, and read-only HTTP method."""

    owner: str = Field(min_length=1, max_length=128, repr=False)
    subject: UUID
    explicit_intent: bool
    egress_approved: bool
    expires_at: datetime
    method: HttpReadMethod = "GET"

    @model_validator(mode="after")
    def require_tz_aware(self) -> Self:
        if self.expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware.")
        return self


class ValidatedTarget(Contract):
    """Canonical validated URL bound to a pinned resolved IP address."""

    url: str = Field(min_length=1, max_length=2048)
    scheme: Literal["http", "https"]
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    origin: str = Field(min_length=1, max_length=256)
    pinned_ip: str = Field(min_length=1, max_length=64)
    resolved_ips: tuple[str, ...] = Field(min_length=1)


class HttpFetchResult(Contract):
    """Verified read-only HTTP retrieval result with byte counts and provenance."""

    requested_url: str = Field(min_length=1, max_length=2048)
    final_url: str = Field(min_length=1, max_length=2048)
    redirect_chain: tuple[str, ...] = ()
    status_code: int = Field(ge=100, le=599)
    content_type: str = Field(min_length=1, max_length=128)
    text: str = Field(repr=False)
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    transferred_bytes: int = Field(ge=0)
    decompressed_bytes: int = Field(ge=0)
    pinned_ip: str = Field(min_length=1, max_length=64)
    retrieved_at: datetime


class ParsedHtmlDocument(Contract):
    """Structured metadata, visible text, and safe links extracted via stdlib html.parser."""

    title: str = ""
    description: str = ""
    canonical_url: str | None = None
    language: str | None = None
    text: str = Field(default="", repr=False)
    links: tuple[tuple[str, str, str], ...] = ()


def is_public_global_ip(raw_ip: str) -> bool:
    """Return True strictly for globally routable unicast public IPv4/IPv6 addresses."""
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None and not is_public_global_ip(str(addr.ipv4_mapped)):
            return False
        if addr.sixtofour is not None and not is_public_global_ip(str(addr.sixtofour)):
            return False
        if addr.teredo is not None:
            server, client = addr.teredo
            if not is_public_global_ip(str(server)) or not is_public_global_ip(str(client)):
                return False
        if addr in _ULA_V6:
            return False
    else:
        if addr in _CGNAT or addr in _BROADCAST or addr in _BENCHMARK or addr in _RESERVED_V4:
            return False
    if any(addr in net for net in _DOC_NETS):
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def _default_system_resolver(host: str, port: int) -> Sequence[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str) and sockaddr[0] not in ips:
            ips.append(sockaddr[0])
    return tuple(ips)


def _is_forbidden_hostname(host: str) -> bool:
    return host == "localhost" or host.endswith(_FORBIDDEN_HOST_SUFFIXES)


def _format_origin(scheme: str, host: str, port: int) -> str:
    default_port = 443 if scheme == "https" else 80
    host_fmt = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_fmt}" if port == default_port else f"{scheme}://{host_fmt}:{port}"


def _parse_and_check_url_syntax(raw_url: str) -> tuple[Literal["http", "https"], str, int, str]:
    if (
        not raw_url
        or len(raw_url) > 2048
        or not raw_url.isascii()
        or "\\" in raw_url
        or any(ch.isspace() or ord(ch) < 32 for ch in raw_url)
    ):
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    parsed = urlsplit(raw_url)
    if parsed.scheme not in {"http", "https"}:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if not parsed.hostname:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    host = parsed.hostname.lower().rstrip(".")
    if not host:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    try:
        parsed_port = parsed.port
    except ValueError:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED") from None
    port = parsed_port if parsed_port is not None else (443 if parsed.scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    scheme: Literal["http", "https"] = "https" if parsed.scheme == "https" else "http"
    return scheme, host, port, _format_origin(scheme, host, port)


def validate_url_and_resolve(
    raw_url: str,
    policy: NetworkPolicy,
    *,
    resolver: _RESOLVER_TYPE | None = None,
) -> ValidatedTarget:
    """Validate URL syntax, scheme, origin, DNS resolution, and SSRF policy, returning pinned IP."""
    scheme, host, port, origin = _parse_and_check_url_syntax(raw_url)

    if isinstance(policy, FixtureLoopbackPolicy):
        if scheme == "http" and not policy.allow_http:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if scheme == "https" and not policy.allow_https:
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if port in PROTECTED_LOCAL_PORTS or port not in policy.allowed_ports:
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        if host not in policy.allowed_hostnames:
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        if resolver is not None:
            resolved = tuple(resolver(host, port))
        elif host == "127.0.0.1":
            resolved = ("127.0.0.1",)
        else:
            # Never fall back to real DNS for synthetic fixture hostnames.
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        if not resolved or any(ip != "127.0.0.1" for ip in resolved):
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        return ValidatedTarget(
            url=raw_url,
            scheme=scheme,
            host=host,
            port=port,
            origin=origin,
            pinned_ip="127.0.0.1",
            resolved_ips=resolved,
        )

    # PublicNetworkPolicy — strict global-only egress admission.
    if scheme == "http" and not policy.allow_http_public:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    allowed_ports = {443, 80} if policy.allow_http_public else {443}
    if port not in allowed_ports:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if origin not in policy.allowed_origins:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if _is_forbidden_hostname(host):
        raise RetrievalError("RETRIEVAL_SSRF_DENIED")

    # Reject literal non-global IPs immediately before consulting any resolver.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not is_public_global_ip(str(literal)):
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        resolved = (str(literal),)
    else:
        resolve_fn = resolver or _default_system_resolver
        try:
            resolved = tuple(dict.fromkeys(resolve_fn(host, port)))
        except OSError:
            raise RetrievalError("RETRIEVAL_NETWORK_ERROR") from None
        if not resolved:
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")
        if any(not is_public_global_ip(ip) for ip in resolved):
            raise RetrievalError("RETRIEVAL_SSRF_DENIED")

    return ValidatedTarget(
        url=raw_url,
        scheme=scheme,
        host=host,
        port=port,
        origin=origin,
        pinned_ip=resolved[0],
        resolved_ips=resolved,
    )


def validate_admission(
    admission: ExternalAdmissionContext,
    *,
    now: datetime,
    configured_secrets: tuple[str, ...] = (),
) -> None:
    """Enforce explicit owner intent, approval, UTC expiry, and read-only HTTP method."""
    if now.utcoffset() is None or admission.expires_at.utcoffset() is None:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if not admission.explicit_intent or not admission.egress_approved:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if now >= admission.expires_at:
        raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
    if admission.method not in ALLOWED_HTTP_METHODS:
        raise RetrievalError("RETRIEVAL_METHOD_DENIED")
    if configured_secrets:
        try:
            reject_secret(admission.owner, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
        except GatewayError:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None


def sanitize_request_headers(
    extra_headers: dict[str, str] | None,
    *,
    configured_secrets: tuple[str, ...] = (),
) -> dict[str, str]:
    """Allow safe read-only headers only; deny cookies, auth, proxy, and secret values."""
    sanitized = {
        "User-Agent": "AI-Assistant-ReadOnly/0.1",
        "Accept": "text/html, application/xhtml+xml, text/plain, text/markdown;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    }
    if extra_headers is None:
        return sanitized
    for key, value in extra_headers.items():
        lowered = key.strip().lower()
        if lowered in FORBIDDEN_REQUEST_HEADERS:
            raise RetrievalError("RETRIEVAL_CREDENTIAL_HEADER_DENIED")
        if any(ord(ch) < 32 for ch in key + value):
            raise RetrievalError("RETRIEVAL_EGRESS_DENIED")
        if contains_credential(value):
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
        try:
            reject_secret(value, configured_secrets, code="RETRIEVAL_CONTENT_DENIED")
        except GatewayError:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
        sanitized[key] = value
    return sanitized


class _TlsStream(SyncStream):
    """Only the thread that uses a TLS socket closes it, and it looks for a cancel all the time.

    OpenSSL keeps the raw handle. If another thread closed it during a read, Windows could give the
    same number to a new connection, and the read would take that connection's bytes.
    """

    def __init__(self, sock: ssl.SSLSocket, backend: PinnedIpNetworkBackend) -> None:
        super().__init__(sock)
        self._tls = sock
        self._backend = backend

    def _in_slices[T](
        self,
        call: Callable[[], T],
        timeout: float | None,
        expired: type[httpcore.TimeoutException],
        failed: type[httpcore.NetworkError],
    ) -> T:
        limit = None if timeout is None else monotonic() + timeout
        while True:
            if self._backend.cancelled:
                raise failed("Request cancelled.")
            left = TLS_SLICE_SECONDS if limit is None else limit - monotonic()
            if left <= 0:
                raise expired("The TLS operation timed out.")
            try:
                self._tls.settimeout(min(left, TLS_SLICE_SECONDS))
                return call()
            except TimeoutError as exc:
                if exc.errno is not None:  # Not the slice: Windows gave the connection up.
                    raise expired(str(exc)) from exc
                continue  # OpenSSL keeps its state, so the same call goes on.
            except OSError as exc:
                raise failed(str(exc)) from exc

    def handshake(self, timeout: float | None) -> None:
        self._in_slices(
            self._tls.do_handshake, timeout, httpcore.ConnectTimeout, httpcore.ConnectError
        )

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._in_slices(
            lambda: self._tls.recv(max_bytes), timeout, httpcore.ReadTimeout, httpcore.ReadError
        )

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        while buffer:
            part = buffer
            sent = self._in_slices(
                lambda part=part: self._tls.send(part),  # type: ignore[misc]
                timeout,
                httpcore.WriteTimeout,
                httpcore.WriteError,
            )
            buffer = buffer[sent:]


class _TrackedSyncStream(SyncStream):
    """SyncStream that removes its socket from the active set once closed."""

    def __init__(self, sock: socket.socket, backend: PinnedIpNetworkBackend) -> None:
        super().__init__(sock)
        self._tracked_sock = sock
        self._backend = backend

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        """Wrapping moves the connection into a new socket, so a cancel must be handled there."""
        try:
            # Under the lock, so that a cancel cannot close the socket while it changes hands.
            with self._backend._sock_lock:
                sock = ssl_context.wrap_socket(
                    self._tracked_sock,
                    server_hostname=server_hostname,
                    do_handshake_on_connect=False,
                )
        except OSError as exc:
            self.close()
            raise httpcore.ConnectError(str(exc)) from exc
        except BaseException:
            self.close()
            raise
        self._backend._untrack_socket(self._tracked_sock)  # It is empty now.
        stream = _TlsStream(sock, self._backend)
        try:
            stream.handshake(timeout)
        except BaseException:
            stream.close()
            raise
        return stream

    def close(self) -> None:
        try:
            super().close()
        finally:
            self._backend._untrack_socket(self._tracked_sock)


class PinnedIpNetworkBackend(httpcore.NetworkBackend):
    """Connect TCP sockets directly to a pre-validated pinned IP with zero secondary DNS."""

    def __init__(
        self,
        expected_host: str,
        expected_port: int,
        pinned_ip: str,
        *,
        cancel: Event | None = None,
    ) -> None:
        self._expected_host = expected_host.lower().rstrip(".")
        self._expected_port = expected_port
        self._addr = ipaddress.ip_address(pinned_ip)
        self._cancel = cancel
        self._sock_lock = Lock()
        self._active_sockets: set[socket.socket] = set()

    @property
    def cancelled(self) -> bool:
        return self._cancel is not None and self._cancel.is_set()

    def _track_socket(self, sock: socket.socket) -> None:
        with self._sock_lock:
            self._active_sockets.add(sock)
        if self._cancel is not None and self._cancel.is_set():
            self.close_active_sockets()

    def _untrack_socket(self, sock: socket.socket) -> None:
        with self._sock_lock:
            self._active_sockets.discard(sock)

    def close_active_sockets(self) -> None:
        with self._sock_lock:
            for sock in self._active_sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
            self._active_sockets.clear()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        if self._cancel is not None and self._cancel.is_set():
            raise httpcore.ConnectError("Request cancelled before TCP connect.")
        if host.lower().rstrip(".") != self._expected_host or port != self._expected_port:
            raise httpcore.ConnectError("Target mismatch against pinned IP destination.")
        family = (
            socket.AF_INET6 if isinstance(self._addr, ipaddress.IPv6Address) else socket.AF_INET
        )
        sock = socket.socket(family, socket.SOCK_STREAM)
        self._track_socket(sock)
        try:
            if self._cancel is not None and self._cancel.is_set():
                raise httpcore.ConnectError("Request cancelled before TCP connect.")
            if timeout is not None:
                sock.settimeout(timeout)
            if local_address is not None:
                sock.bind((local_address, 0))
            if socket_options is not None:
                for option in socket_options:
                    sock.setsockopt(*option)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            target_addr: tuple[str, int] | tuple[str, int, int, int] = (
                (str(self._addr), port, 0, 0)
                if isinstance(self._addr, ipaddress.IPv6Address)
                else (str(self._addr), port)
            )
            sock.connect(target_addr)
            return _TrackedSyncStream(sock, self)
        except TimeoutError as exc:
            self._untrack_socket(sock)
            sock.close()
            raise httpcore.ConnectTimeout(str(exc)) from exc
        except OSError as exc:
            self._untrack_socket(sock)
            sock.close()
            raise httpcore.ConnectError(str(exc)) from exc
        except BaseException:
            self._untrack_socket(sock)
            sock.close()
            raise

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: typing.Iterable[SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("Unix sockets are disabled for external retrieval.")

    def sleep(self, seconds: float) -> None:
        Event().wait(seconds)


class PinnedIpHttpTransport(httpx.BaseTransport):
    """HTTP transport binding each connection to a validated IP while preserving TLS SNI/verify."""

    def __init__(
        self,
        target: ValidatedTarget,
        *,
        ssl_context: ssl.SSLContext | None = None,
        cancel: Event | None = None,
    ) -> None:
        context = ssl_context if ssl_context is not None else ssl.create_default_context()
        if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
            raise RetrievalError("RETRIEVAL_TLS_POLICY_INVALID")
        self._backend = PinnedIpNetworkBackend(
            target.host, target.port, target.pinned_ip, cancel=cancel
        )
        self._cancel = cancel
        self._done = Event()
        self._watcher: Thread | None = None
        if cancel is not None:
            self._watcher = Thread(
                target=self._watch_cancel,
                name="retrieval-cancel-watch",
                daemon=True,
            )
            self._watcher.start()
        self._pool = httpcore.ConnectionPool(
            ssl_context=context,
            network_backend=self._backend,
            retries=0,
            max_connections=1,
            max_keepalive_connections=0,
            http1=True,
            http2=False,
        )

    def _watch_cancel(self) -> None:
        assert self._cancel is not None
        while not self._done.is_set():
            if self._cancel.wait(0.05):
                self._backend.close_active_sockets()
                return

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        core_req = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,  # type: ignore[arg-type]
            extensions=request.extensions,
        )
        try:
            resp = self._pool.handle_request(core_req)
        except httpcore.ConnectTimeout as exc:
            raise httpx.ConnectTimeout(str(exc)) from exc
        except httpcore.ConnectError as exc:
            raise httpx.ConnectError(str(exc)) from exc
        except httpcore.ReadTimeout as exc:
            raise httpx.ReadTimeout(str(exc)) from exc
        except httpcore.PoolTimeout as exc:
            raise httpx.PoolTimeout(str(exc)) from exc
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc)) from exc
        except httpcore.NetworkError as exc:
            raise httpx.NetworkError(str(exc)) from exc
        except httpcore.RemoteProtocolError as exc:
            raise httpx.RemoteProtocolError(str(exc)) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc)) from exc
        assert isinstance(resp.stream, typing.Iterable)
        return httpx.Response(
            status_code=resp.status,
            headers=resp.headers,
            stream=httpx.ByteStream(b"")
            if isinstance(resp.stream, bytes)
            else _IterStream(resp.stream),
            extensions=resp.extensions,
        )

    def close(self) -> None:
        self._done.set()
        self._backend.close_active_sockets()
        self._pool.close()


class _IterStream(httpx.SyncByteStream):
    def __init__(self, stream: typing.Iterable[bytes]) -> None:
        self._stream = stream

    def __iter__(self) -> typing.Iterator[bytes]:
        try:
            yield from self._stream
        except httpcore.ReadTimeout as exc:
            raise httpx.ReadTimeout(str(exc)) from exc
        except httpcore.TimeoutException as exc:
            raise httpx.TimeoutException(str(exc)) from exc
        except httpcore.NetworkError as exc:
            raise httpx.NetworkError(str(exc)) from exc
        except httpcore.RemoteProtocolError as exc:
            raise httpx.RemoteProtocolError(str(exc)) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc)) from exc

    def close(self) -> None:
        close = getattr(self._stream, "close", None)
        if callable(close):
            close()


def _check_control(cancel: Event | None, deadline: float) -> None:
    if cancel is not None and cancel.is_set():
        raise RetrievalError("RETRIEVAL_CANCELLED")
    if monotonic() >= deadline:
        raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED")


def _extract_media_type(header_value: str) -> str:
    return header_value.split(";", 1)[0].strip().lower()


def _read_bounded_body(
    response: httpx.Response,
    *,
    limits: NetworkLimits,
    aggregate_bytes_used: int,
    cancel: Event | None,
    deadline: float,
) -> tuple[bytes, int, int]:
    """Stream raw bytes with independent wire, decompressed, aggregate, and deadline limits."""
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length.strip())
        except ValueError:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
        if declared < 0:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
        if declared > limits.max_transferred_bytes:
            raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
        if aggregate_bytes_used + declared > limits.max_aggregate_bytes:
            raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")

    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ALLOWED_CONTENT_ENCODINGS:
        raise RetrievalError("RETRIEVAL_CONTENT_DENIED")

    decomp: zlib._Decompress | None = None
    if encoding == "gzip":
        decomp = zlib.decompressobj(wbits=31)
    elif encoding == "deflate":
        decomp = zlib.decompressobj(wbits=47)

    transferred = 0
    decompressed = 0
    chunks: list[bytes] = []

    for raw_chunk in response.iter_raw(chunk_size=8192):
        _check_control(cancel, deadline)
        transferred += len(raw_chunk)
        if transferred > limits.max_transferred_bytes:
            raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
        if aggregate_bytes_used + transferred > limits.max_aggregate_bytes:
            raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")

        if decomp is None:
            decompressed += len(raw_chunk)
            if decompressed > limits.max_decompressed_bytes:
                raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
            chunks.append(raw_chunk)
            continue

        remaining = limits.max_decompressed_bytes - decompressed
        try:
            out = decomp.decompress(raw_chunk, remaining + 1)
        except zlib.error:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
        if len(out) > remaining or decomp.unconsumed_tail:
            raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
        decompressed += len(out)
        if out:
            chunks.append(out)

    if decomp is not None:
        remaining = limits.max_decompressed_bytes - decompressed
        try:
            tail = decomp.flush(remaining + 1)
        except zlib.error:
            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None
        if len(tail) > remaining:
            raise RetrievalError("RETRIEVAL_CONTENT_TOO_LARGE")
        decompressed += len(tail)
        if tail:
            chunks.append(tail)

    _check_control(cancel, deadline)
    return b"".join(chunks), transferred, decompressed


read_bounded_body = _read_bounded_body


class GuardedHttpFetcher:
    """Read-only HTTP fetcher enforcing IP pinning, TLS, SSRF, redirects, and byte caps."""

    def __init__(
        self,
        policy: NetworkPolicy,
        *,
        resolver: _RESOLVER_TYPE | None = None,
        ssl_context: ssl.SSLContext | None = None,
        transport_factory: Callable[[ValidatedTarget], httpx.BaseTransport] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        configured_secrets: tuple[str, ...] = (),
    ) -> None:
        self._policy = policy
        self._resolver = resolver
        self._ssl_context = ssl_context
        self._transport_factory = transport_factory
        self._clock = clock
        self._secrets = configured_secrets

    @property
    def policy(self) -> NetworkPolicy:
        return self._policy

    def fetch(
        self,
        url: str,
        admission: ExternalAdmissionContext,
        *,
        extra_headers: dict[str, str] | None = None,
        live_lease: AdmittedLiveResearchLease | None = None,
        cancel: Event | None = None,
    ) -> HttpFetchResult:
        now = self._clock().astimezone(UTC)
        validate_admission(admission, now=now, configured_secrets=self._secrets)
        headers = sanitize_request_headers(extra_headers, configured_secrets=self._secrets)
        limits = self._policy.limits
        deadline = monotonic() + limits.timeout_seconds

        # Real external public dispatch stays disabled unless backed by a sealed live lease.
        if isinstance(self._policy, PublicNetworkPolicy) and self._transport_factory is None:
            if live_lease is None:
                validate_url_and_resolve(url, self._policy, resolver=self._resolver)
                raise RetrievalError("RETRIEVAL_EXTERNAL_DISABLED")
            from ai_assistant.retrieval.admission import is_admitted_lease

            if not is_admitted_lease(live_lease):
                raise RetrievalError("RETRIEVAL_AUTH_INVALID")
            if is_ci_environment():
                raise RetrievalError("RETRIEVAL_CI_FORBIDDEN")
            deadline = min(deadline, live_lease.deadline)
            limits = NetworkLimits(
                max_redirects=limits.max_redirects,
                timeout_seconds=limits.timeout_seconds,
                max_transferred_bytes=min(
                    limits.max_transferred_bytes, live_lease.authorization.max_transferred_bytes
                ),
                max_decompressed_bytes=min(
                    limits.max_decompressed_bytes, live_lease.authorization.max_decompressed_bytes
                ),
                max_aggregate_bytes=min(
                    limits.max_aggregate_bytes, live_lease.authorization.max_aggregate_bytes
                ),
                max_requests=min(limits.max_requests, live_lease.authorization.max_https_requests),
                max_retries=0,
            )
        elif live_lease is not None:
            from ai_assistant.retrieval.admission import is_admitted_lease

            if not is_admitted_lease(live_lease):
                raise RetrievalError("RETRIEVAL_AUTH_INVALID")
            deadline = min(deadline, live_lease.deadline)
            limits = NetworkLimits(
                max_redirects=limits.max_redirects,
                timeout_seconds=limits.timeout_seconds,
                max_transferred_bytes=min(
                    limits.max_transferred_bytes, live_lease.authorization.max_transferred_bytes
                ),
                max_decompressed_bytes=min(
                    limits.max_decompressed_bytes, live_lease.authorization.max_decompressed_bytes
                ),
                max_aggregate_bytes=min(
                    limits.max_aggregate_bytes, live_lease.authorization.max_aggregate_bytes
                ),
                max_requests=min(limits.max_requests, live_lease.authorization.max_https_requests),
                max_retries=0,
            )

        current_url = url
        redirect_chain: list[str] = []
        requests_used = 0
        aggregate_bytes = 0

        for hop in range(limits.max_redirects + 1):
            _check_control(cancel, deadline)
            if requests_used >= limits.max_requests:
                raise RetrievalError("RETRIEVAL_AGGREGATE_LIMIT")
            target = validate_url_and_resolve(current_url, self._policy, resolver=self._resolver)
            if live_lease is not None:
                hop_remaining = live_lease.claim_https_request(
                    target.origin, now=self._clock().astimezone(UTC)
                )
                deadline = min(deadline, monotonic() + hop_remaining)

            _check_control(cancel, deadline)
            remaining_timeout = max(0.05, deadline - monotonic())
            timeout = httpx.Timeout(remaining_timeout)
            requests_used += 1
            if self._transport_factory is not None:
                transport = self._transport_factory(target)
            else:
                transport = PinnedIpHttpTransport(
                    target, ssl_context=self._ssl_context, cancel=cancel
                )

            try:
                with httpx.Client(
                    transport=transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=timeout,
                ) as client:
                    with client.stream(admission.method, target.url, headers=headers) as response:
                        _check_control(cancel, deadline)
                        if response.status_code in {301, 302, 303, 307, 308}:
                            if hop >= limits.max_redirects:
                                raise RetrievalError("RETRIEVAL_REDIRECT_DENIED")
                            location = response.headers.get("location")
                            if not location:
                                raise RetrievalError("RETRIEVAL_REDIRECT_DENIED")
                            _check_control(cancel, deadline)
                            next_url = urljoin(target.url, location.strip())
                            redirect_chain.append(target.url)
                            current_url = next_url
                            continue

                        disposition = response.headers.get("content-disposition", "").lower()
                        if "attachment" in disposition or "filename=" in disposition:
                            raise RetrievalError("RETRIEVAL_DOWNLOAD_DENIED")

                        media_type = _extract_media_type(response.headers.get("content-type", ""))
                        if media_type not in ALLOWED_CONTENT_TYPES:
                            raise RetrievalError("RETRIEVAL_CONTENT_TYPE_DENIED")

                        if admission.method == "HEAD":
                            body_bytes = b""
                            transferred = 0
                            decompressed = 0
                        else:
                            body_bytes, transferred, decompressed = _read_bounded_body(
                                response,
                                limits=limits,
                                aggregate_bytes_used=aggregate_bytes,
                                cancel=cancel,
                                deadline=deadline,
                            )
                        aggregate_bytes += transferred
                        if live_lease is not None:
                            live_lease.record_https_bytes(transferred)

                        try:
                            text = body_bytes.decode("utf-8")
                        except UnicodeDecodeError:
                            raise RetrievalError("RETRIEVAL_INVALID_TEXT") from None
                        if "\x00" in text:
                            raise RetrievalError("RETRIEVAL_INVALID_TEXT")
                        if contains_credential(text):
                            raise RetrievalError("RETRIEVAL_CONTENT_DENIED")
                        try:
                            reject_secret(text, self._secrets, code="RETRIEVAL_CONTENT_DENIED")
                        except GatewayError:
                            raise RetrievalError("RETRIEVAL_CONTENT_DENIED") from None

                        return HttpFetchResult(
                            requested_url=url,
                            final_url=target.url,
                            redirect_chain=tuple(redirect_chain),
                            status_code=response.status_code,
                            content_type=media_type,
                            text=text,
                            content_sha256=sha256(body_bytes).hexdigest(),
                            transferred_bytes=transferred,
                            decompressed_bytes=decompressed,
                            pinned_ip=target.pinned_ip,
                            retrieved_at=self._clock().astimezone(UTC),
                        )
            except RetrievalError:
                raise
            except httpx.TimeoutException:
                if cancel is not None and cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED") from None
                raise RetrievalError("RETRIEVAL_DEADLINE_EXCEEDED") from None
            except (httpx.HTTPError, OSError):
                if cancel is not None and cancel.is_set():
                    raise RetrievalError("RETRIEVAL_CANCELLED") from None
                raise RetrievalError("RETRIEVAL_NETWORK_ERROR") from None

        raise RetrievalError("RETRIEVAL_REDIRECT_DENIED")


class _SafeHtmlExtractor(HTMLParser):
    def __init__(self, base_url: str, *, max_text_chars: int, max_links: int) -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._max_text_chars = max_text_chars
        self._max_links = max_links
        # Only the outermost skipped/main element matters. Counting nested elements of the
        # same tag finds its real end tag in constant time, even for hostile nesting.
        self._skip_tag = ""
        self._skip_depth = 0
        self._main_tag = ""
        self._main_depth = 0
        self._pre_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._description = ""
        self._canonical: str | None = None
        self._language: str | None = None
        self._text_parts: list[str] = []
        self._text_len = 0
        self._main_parts: list[str] = []
        self._main_len = 0
        self._current_link: tuple[str, str] | None = None
        self._link_text: list[str] = []
        self._links: list[tuple[str, str, str]] = []
        self._seen_hrefs: set[str] = set()

    @staticmethod
    def _is_skip_element(tag: str, attr_map: dict[str, str]) -> bool:
        if tag in _SKIP_HTML_TAGS:
            return True
        role = attr_map.get("role", "").strip().lower()
        if role in _SKIP_ARIA_ROLES:
            return True
        classes = set(attr_map.get("class", "").lower().split())
        return bool(classes & _SKIP_HTML_CLASSES)

    @staticmethod
    def _is_main_element(tag: str, attr_map: dict[str, str]) -> bool:
        if tag in _MAIN_CONTENT_TAGS:
            return True
        if attr_map.get("role", "").strip().lower() == "main":
            return True
        if tag == "section" and attr_map.get("id", "").strip().lower() == "pep-content":
            return True
        classes = set(attr_map.get("class", "").lower().split())
        return tag in {"div", "section"} and bool(classes & _MAIN_CONTENT_CLASSES)

    def _append_text(self, chunk: str) -> None:
        if self._text_len < self._max_text_chars:
            remaining = self._max_text_chars - self._text_len
            piece = chunk[:remaining]
            self._text_parts.append(piece)
            self._text_len += len(piece)
        if self._main_depth and self._main_len < self._max_text_chars:
            remaining = self._max_text_chars - self._main_len
            piece = chunk[:remaining]
            self._main_parts.append(piece)
            self._main_len += len(piece)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if lower == "html" and not self._language:
            lang = attr_map.get("lang", "").strip()
            if lang:
                self._language = lang[:32]
        if self._skip_depth:
            if lower == self._skip_tag:
                self._skip_depth += 1
            return
        if lower not in _VOID_HTML_TAGS and self._is_skip_element(lower, attr_map):
            self._skip_tag, self._skip_depth = lower, 1
            return
        if self._main_depth:
            if lower == self._main_tag:
                self._main_depth += 1
        elif lower not in _VOID_HTML_TAGS and self._is_main_element(lower, attr_map):
            self._main_tag, self._main_depth = lower, 1
        if lower == "title":
            self._in_title = True
        elif lower == "meta" and not self._description:
            if attr_map.get("name", "").strip().lower() == "description":
                self._description = _WHITESPACE.sub(" ", attr_map.get("content", "")).strip()[:512]
        elif lower == "link" and self._canonical is None:
            rel_tokens = set(attr_map.get("rel", "").lower().split())
            if "canonical" in rel_tokens:
                href = attr_map.get("href", "").strip()
                if href and not href.lower().startswith(_DISALLOWED_LINK_SCHEMES):
                    resolved = urljoin(self._base_url, href)
                    if urlsplit(resolved).scheme in {"http", "https"}:
                        self._canonical = resolved[:2048]
        elif lower == "pre":
            self._pre_depth += 1
            self._append_text("\n\n")
        elif lower == "dd":
            # Keep definition-list key/value pairs on one readable line (e.g. "Author: Name").
            self._append_text(" ")
        elif lower in _HEADING_HTML_TAGS:
            self._append_text("\n\n")
        elif lower in _BLOCK_HTML_TAGS:
            self._append_text("\n")
        elif lower == "a" and len(self._links) < self._max_links:
            raw_href = attr_map.get("href", "").strip()
            if raw_href and not raw_href.lower().startswith(_DISALLOWED_LINK_SCHEMES):
                resolved = urljoin(self._base_url, raw_href)
                parsed = urlsplit(resolved)
                if parsed.scheme in {"http", "https"} and parsed.hostname:
                    self._current_link = (resolved[:2048], attr_map.get("rel", "").strip()[:64])
                    self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if self._skip_depth:
            if lower == self._skip_tag:
                self._skip_depth -= 1
            return
        if lower == "title":
            self._in_title = False
        elif lower == "pre":
            if self._pre_depth > 0:
                self._pre_depth -= 1
            self._append_text("\n\n")
        elif lower == "dd":
            self._append_text("\n")
        elif lower == "dt":
            pass
        elif lower in _BLOCK_HTML_TAGS:
            self._append_text("\n")
        elif lower == "a" and self._current_link is not None:
            href, rel = self._current_link
            if href not in self._seen_hrefs and len(self._links) < self._max_links:
                self._seen_hrefs.add(href)
                label = _WHITESPACE.sub(" ", "".join(self._link_text)).strip()[:256]
                self._links.append((href, label, rel))
            self._current_link = None
            self._link_text = []
        if self._main_depth and lower == self._main_tag:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._current_link is not None:
            self._link_text.append(data)
        # Highlighters split code into many text nodes, so spaces inside <pre> are significant.
        # Elsewhere source indentation is not content and would waste the evidence budget.
        self._append_text(data if self._pre_depth > 0 else _INLINE_SPACE.sub(" ", data))

    @staticmethod
    def _clean_text(parts: list[str], max_chars: int) -> str:
        raw_text = "".join(parts)
        cleaned: list[str] = []
        prev_blank = True
        for line in raw_text.splitlines():
            stripped_right = line.rstrip()
            if not stripped_right.strip():
                if not prev_blank:
                    cleaned.append("")
                    prev_blank = True
                continue
            leading = len(stripped_right) - len(stripped_right.lstrip(" "))
            if leading >= 2 and not line.lstrip().startswith("\t"):
                cleaned.append((" " * min(leading, 8)) + stripped_right.lstrip())
            else:
                cleaned.append(_WHITESPACE.sub(" ", stripped_right).strip())
            prev_blank = False
        while cleaned and cleaned[-1] == "":
            cleaned.pop()
        return "\n".join(cleaned)[:max_chars]

    def build(self) -> ParsedHtmlDocument:
        main_text = self._clean_text(self._main_parts, self._max_text_chars)
        full_text = self._clean_text(self._text_parts, self._max_text_chars)
        clean_text = main_text if len(main_text) >= 120 else full_text
        title = _WHITESPACE.sub(" ", "".join(self._title_parts)).strip()[:256]
        return ParsedHtmlDocument(
            title=title,
            description=self._description,
            canonical_url=self._canonical,
            language=self._language,
            text=clean_text,
            links=tuple(self._links),
        )


def extract_html_document(
    html: str,
    *,
    base_url: str,
    max_text_chars: int = 32_768,
    max_links: int = 50,
) -> ParsedHtmlDocument:
    """Deterministically parse HTML metadata, visible text, and safe HTTP(S) links."""
    parser = _SafeHtmlExtractor(base_url, max_text_chars=max_text_chars, max_links=max_links)
    parser.feed(html)
    parser.close()
    return parser.build()
