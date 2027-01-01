"""A stop ends a running HTTPS request (docs/phase-4/P4_FIXES.md, F7).

REAL here: sockets, TLS, certificate checks, PinnedIpHttpTransport, GuardedHttpFetcher, the Tavily
adapter, create_app and the Emergency Stop route. SIMULATED here: the websites. They are one TLS
server on this laptop, with certificates made during the test.
"""

from __future__ import annotations

import json
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import httpcore
import pytest
import test_research_nonblocking_stop as nb
import test_research_synthesis as research
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pydantic import SecretStr
from test_live_browser_chat import _prepare_live_root
from test_research_synthesis import block_real_network  # noqa: F401

from ai_assistant.api.app import create_app
from ai_assistant.retrieval.contracts import RetrievalError
from ai_assistant.retrieval.network import (
    ExternalAdmissionContext,
    FixtureLoopbackPolicy,
    GuardedHttpFetcher,
    NetworkLimits,
    PinnedIpHttpTransport,
    PinnedIpNetworkBackend,
    _TlsStream,
)
from ai_assistant.retrieval.search_adapter import SearchLimits, SearchQuery, SearchRequest
from ai_assistant.retrieval.tavily import TavilySearchAdapter
from ai_assistant.storage.database import Database

pytestmark = pytest.mark.usefixtures("block_real_network")

PAGE = "page.test"
TAVILY = "api.tavily.com"
STAGES = ["handshake", "waiting", "reading"]
WATCHERS = ("retrieval-cancel-watch", "public-research")
USAGE = {
    "key": {"usage": 3, "limit": 1000},
    "account": {
        "current_plan": "Researcher",
        "plan_usage": 3,
        "plan_limit": 1000,
        "paygo_usage": 0,
        "paygo_limit": 0,
    },
}


class Authority:
    """A certificate authority that exists only during one test."""

    def __init__(self, folder: Path, name: str = "Test authority") -> None:
        self.folder = folder
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = datetime.now(UTC)
        self.certificate = (
            x509.CertificateBuilder()
            .subject_name(self.name)
            .issuer_name(self.name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=30))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(self.key, hashes.SHA256())
        )

    def trusted(self) -> ssl.SSLContext:
        pem = self.certificate.public_bytes(serialization.Encoding.PEM).decode()
        return ssl.create_default_context(cadata=pem)

    def server(self, *names: str, expired: bool = False) -> ssl.SSLContext:
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
            .issuer_name(self.name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=10))
            .not_valid_after(now + timedelta(days=-1 if expired else 10))
            .add_extension(
                x509.SubjectAlternativeName([x509.DNSName(name) for name in names]), critical=False
            )
            .sign(self.key, hashes.SHA256())
        )
        path = self.folder / f"{uuid4().hex}.pem"
        path.write_bytes(
            certificate.public_bytes(serialization.Encoding.PEM)
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(path)
        return context


class Website:
    """Goes silent at one stage: in the handshake, before the answer, or in the middle of it."""

    def __init__(self, context: ssl.SSLContext, stage: str = "") -> None:
        self.context = context
        self.stage = stage
        self.reached = threading.Event()
        self.release = threading.Event()
        self.requests: list[bytes] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        self._threads = [threading.Thread(target=self._accept, daemon=True)]
        self._threads[0].start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            thread = threading.Thread(target=self._serve, args=(connection,), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _silent(self) -> None:
        self.reached.set()
        self.release.wait(30.0)

    def _serve(self, plain: socket.socket) -> None:
        try:
            plain.settimeout(30.0)
            if self.stage == "slow":
                time.sleep(0.2)
            if self.stage == "handshake":
                with plain:
                    plain.recv(16_384)  # The browser's greeting. It gets no answer.
                    self._silent()
                return
            with self.context.wrap_socket(plain, server_side=True) as tls:
                request = b""
                while b"\r\n\r\n" not in request:
                    part = tls.recv(16_384)
                    if not part:
                        return
                    request += part
                self.requests.append(request)
                if b" /usage " in request:
                    body = json.dumps(USAGE).encode()
                    tls.sendall(self._head("application/json", len(body)) + body)
                    return
                if self.stage == "slow":
                    time.sleep(0.2)
                    tls.sendall(self._head("text/plain", 40_000))
                    for _ in range(4):
                        time.sleep(0.15)
                        tls.sendall(b"0123456789" * 1_000)
                    return
                if self.stage == "waiting":
                    self._silent()
                    return
                tls.sendall(self._head("text/plain", 5_000) + b"part")
                self._silent()
        except OSError:
            plain.close()

    @staticmethod
    def _head(kind: str, length: int) -> bytes:
        return (
            f"HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {length}\r\n\r\n"
        ).encode()

    def close(self) -> None:
        self.release.set()
        self._listener.close()
        for thread in self._threads:
            thread.join(5.0)


@pytest.fixture
def authority(tmp_path: Path) -> Authority:
    folder = tmp_path / "certificates"
    folder.mkdir()
    return Authority(folder)


@pytest.fixture
def website(authority: Authority):
    made: list[Website] = []

    def make(stage: str = "", context: ssl.SSLContext | None = None) -> Website:
        made.append(Website(context or authority.server(PAGE, TAVILY), stage))
        return made[-1]

    yield make
    for item in made:
        item.close()


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch):
    """Every socket that the transport ever used, and what must be true at the end."""
    seen: list[socket.socket] = []
    backends: list[PinnedIpNetworkBackend] = []
    owner: dict[int, int] = {}
    closed_by: dict[int, int] = {}
    track, begin = PinnedIpNetworkBackend._track_socket, PinnedIpNetworkBackend.__init__
    wrap, real_close = ssl.SSLContext.wrap_socket, ssl.SSLSocket._real_close

    def tracking(self, sock):
        seen.append(sock)
        track(self, sock)

    def beginning(self, *args, **kwargs):
        begin(self, *args, **kwargs)
        backends.append(self)

    def wrapping(self, sock, *args, **kwargs):
        wrapped = wrap(self, sock, *args, **kwargs)
        if not kwargs.get("server_side"):
            seen.append(wrapped)
            owner[id(wrapped)] = threading.get_ident()
        return wrapped

    def closing(self):
        closed_by.setdefault(id(self), threading.get_ident())
        real_close(self)

    monkeypatch.setattr(PinnedIpNetworkBackend, "_track_socket", tracking)
    monkeypatch.setattr(PinnedIpNetworkBackend, "__init__", beginning)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrapping)
    monkeypatch.setattr(ssl.SSLSocket, "_real_close", closing)

    def nothing_left() -> None:
        assert owner and backends
        assert [sock.fileno() for sock in seen] == [-1] * len(seen)
        assert all(not backend._active_sockets for backend in backends)
        # Never by the thread that stops: Windows could already use the handle for something else.
        assert {key: closed_by[key] for key in owner} == owner
        limit = time.monotonic() + 1.0
        while time.monotonic() < limit and _watchers():
            time.sleep(0.01)
        assert _watchers() == []

    return nothing_left


def _watchers() -> list[str]:
    return [thread.name for thread in threading.enumerate() if thread.name in WATCHERS]


def to_this_laptop(monkeypatch: pytest.MonkeyPatch, site: Website) -> None:
    """Only the last hop is changed: the checked public address leads to the test website."""
    connect = PinnedIpNetworkBackend.connect_tcp

    def local(self, host, port, *args, **kwargs):
        assert host == self._expected_host and port == self._expected_port == 443
        assert str(self._addr) == research.PUBLIC_IP
        self._addr, self._expected_port = type(self._addr)("127.0.0.1"), site.port
        return connect(self, host, site.port, *args, **kwargs)

    monkeypatch.setattr(PinnedIpNetworkBackend, "connect_tcp", local)


def load_page(site: Website, trusted, cancel: threading.Event, limit: float = 8.0):
    policy = FixtureLoopbackPolicy(
        allowed_ports=frozenset({site.port}),
        allowed_hostnames=(PAGE,),
        allow_http=False,
        allow_https=True,
        limits=NetworkLimits(max_redirects=0, timeout_seconds=limit, max_requests=1),
    )
    fetcher = GuardedHttpFetcher(policy, resolver=lambda *_: ["127.0.0.1"], ssl_context=trusted)
    admission = ExternalAdmissionContext(
        owner="owner",
        subject=uuid4(),
        explicit_intent=True,
        egress_approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )
    return fetcher.fetch(f"https://{PAGE}:{site.port}/page", admission, cancel=cancel)


def search_tavily(trusted: ssl.SSLContext, cancel: threading.Event):
    adapter = TavilySearchAdapter(
        SecretStr(research.TAVILY_KEY),
        resolver=research._resolver,
        transport_factory=lambda target: PinnedIpHttpTransport(
            target, ssl_context=trusted, cancel=cancel
        ),
    )
    request = SearchRequest(
        owner="owner",
        subject=uuid4(),
        query=SearchQuery(text=research.QUERY_PEP),
        provider_id="tavily",
        explicit_intent=True,
        egress_approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
        limits=SearchLimits(timeout_seconds=8.0),
    )
    return adapter.search(request, cancel=cancel)


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("what", ["page", "tavily"])
def test_cancel_ends_an_https_request_at_once(
    monkeypatch, authority, website, sockets, what, stage
) -> None:
    site, cancel, results = website(stage), threading.Event(), []
    trusted = authority.trusted()
    if what == "tavily":
        to_this_laptop(monkeypatch, site)

    def work() -> None:
        try:
            if what == "page":
                load_page(site, trusted, cancel)
            else:
                search_tavily(trusted, cancel)
            results.append("finished")
        except BaseException as exc:
            results.append(f"{type(exc).__name__}: {exc}")

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    assert site.reached.wait(5.0)
    time.sleep(0.1)  # The request now really waits inside TLS.
    assert worker.is_alive()
    began = time.monotonic()
    cancel.set()
    worker.join(12.0)
    took = time.monotonic() - began
    assert not worker.is_alive()
    assert took < 0.5, f"{what}, {stage}: ended after {took:.2f} s"
    assert results == ["RetrievalError: RETRIEVAL_CANCELLED"]
    sockets()


@pytest.mark.parametrize("stage", STAGES)
def test_emergency_stop_ends_a_running_https_search(
    tmp_path, monkeypatch, authority, website, sockets, stage
) -> None:
    """The program's own transport, without a factory, through the laptop's real HTTP routes."""
    site, trusted = website("waiting"), authority.trusted()
    to_this_laptop(monkeypatch, site)
    monkeypatch.setattr(ssl, "create_default_context", lambda *_, **__: trusted)
    root, db_path = _prepare_live_root(tmp_path)
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    db = Database(db_path, trusted_root=root)
    research._seed_rates(db)
    app = create_app(
        research._make_settings(),
        db,
        clock=lambda: research.NOW,
        workspace_root=workspace,
        public_resolver=research._resolver,
    )
    services = nb._app_services(app)
    server, thread, sock, port = nb._start_uvicorn(app)
    headers = research._headers()
    try:
        chat, _, body = nb._authorize_laptop_search(port, headers)
        before = services._tavily_account.remaining_credits
        site.stage = stage
        answers: list[int] = []

        def search() -> None:
            path = f"/api/v1/conversations/{chat}/research"
            answers.append(
                nb._http_json(port, "POST", path, headers=headers, body=body, timeout=20.0)[0]
            )

        request = threading.Thread(target=search, daemon=True)
        request.start()
        assert site.reached.wait(5.0)
        time.sleep(0.1)
        assert "public-research" in _watchers()
        began = time.monotonic()
        status, reply = nb._http_json(
            port,
            "POST",
            "/api/v1/system/emergency-stop",
            headers=headers,
            body={"action": "activate", "reason": "test stop"},
        )
        assert (status, reply["stop_active"]) == (200, True)
        while _watchers() and time.monotonic() - began < 12.0:
            time.sleep(0.01)
        took = time.monotonic() - began
        assert took < 1.0, f"{stage}: the search thread ended after {took:.2f} s"
        request.join(5.0)
        assert not request.is_alive() and answers[0] in (409, 503)
        assert services.lingering_research_count() == 0
        # It ended by itself, so it was never given up as "still running".
        audit = nb._audit_codes(db)
        assert "live_research_still_running" not in [code for code, _ in audit]
        unclear = [refs for code, refs in audit if code == "live_research_credit_uncertain"]
        assert len(unclear) == 1 and "credits_uncertain:1" in unclear[0]
        assert services._tavily_account.remaining_credits == before - 1
        sockets()
    finally:
        site.release.set()
        nb._stop_uvicorn(server, thread, sock)
        db.close()


@pytest.mark.parametrize("fault", ["unknown", "wrong-name", "expired"])
@pytest.mark.parametrize("what", ["page", "tavily"])
def test_bad_certificates_are_still_refused(
    tmp_path, monkeypatch, authority, website, sockets, what, fault
) -> None:
    if fault == "unknown":
        other = tmp_path / "stranger"
        other.mkdir()
        context = Authority(other, "Stranger").server(PAGE, TAVILY)
    elif fault == "wrong-name":
        context = authority.server("other.test")
    else:
        context = authority.server(PAGE, TAVILY, expired=True)
    site, cancel, reasons = website(context=context), threading.Event(), []
    shake = ssl.SSLSocket.do_handshake

    def watched(self, *args, **kwargs):
        try:
            return shake(self, *args, **kwargs)
        except ssl.SSLCertVerificationError as exc:
            reasons.append(exc.verify_message)
            raise

    monkeypatch.setattr(ssl.SSLSocket, "do_handshake", watched)
    if what == "tavily":
        to_this_laptop(monkeypatch, site)
    with pytest.raises(RetrievalError, match="RETRIEVAL_NETWORK_ERROR"):
        if what == "page":
            load_page(site, authority.trusted(), cancel)
        else:
            search_tavily(authority.trusted(), cancel)
    expected = {
        "unknown": "unable to get local issuer certificate",
        "wrong-name": "Hostname mismatch",
        "expired": "certificate has expired",
    }[fault]
    assert len(reasons) == 1 and expected in reasons[0]
    assert site.requests == []  # Nothing was sent, so no key either.
    sockets()


def test_a_good_certificate_works(authority, website, sockets) -> None:
    """The control for the test above. The answer is cut at the end, so it is not shortened text."""
    site = website("reading")
    site.release.set()
    with pytest.raises(RetrievalError, match="RETRIEVAL_NETWORK_ERROR"):
        load_page(site, authority.trusted(), threading.Event())
    assert len(site.requests) == 1
    sockets()


def test_cancel_while_the_socket_is_wrapped(monkeypatch, authority, website, sockets) -> None:
    """The cancel comes after the TCP connection and before the handshake."""
    site, cancel, trusted = website("handshake"), threading.Event(), authority.trusted()
    wrap = trusted.wrap_socket

    class Context:
        check_hostname, verify_mode = True, ssl.CERT_REQUIRED

        def __getattr__(self, name):
            return getattr(trusted, name)

        def wrap_socket(self, *args, **kwargs):
            wrapped = wrap(*args, **kwargs)
            cancel.set()
            return wrapped

    began = time.monotonic()
    with pytest.raises(RetrievalError, match="RETRIEVAL_CANCELLED"):
        load_page(site, Context(), cancel)
    assert time.monotonic() - began < 0.5
    sockets()


def test_a_cancel_waits_while_the_socket_changes_hands(authority, website, sockets) -> None:
    """Without the lock, the same Windows handle could be closed twice."""
    site, cancel, trusted = website("handshake"), threading.Event(), authority.trusted()
    wrap, open_after_the_cancel = trusted.wrap_socket, []

    class Context:
        check_hostname, verify_mode = True, ssl.CERT_REQUIRED

        def __getattr__(self, name):
            return getattr(trusted, name)

        def wrap_socket(self, sock, *args, **kwargs):
            cancel.set()
            time.sleep(0.3)
            open_after_the_cancel.append(sock.fileno() != -1)
            return wrap(sock, *args, **kwargs)

    with pytest.raises(RetrievalError, match="RETRIEVAL_CANCELLED"):
        load_page(site, Context(), cancel)
    assert open_after_the_cancel == [True]
    sockets()


def test_a_slow_website_still_works(authority, website, sockets) -> None:
    """Every wait here is longer than one slice. Nothing is lost, repeated or cut."""
    result = load_page(website("slow"), authority.trusted(), threading.Event())
    assert result.text == "0123456789" * 4_000
    sockets()


@pytest.mark.parametrize("stage", STAGES)
def test_the_time_limit_still_counts(authority, website, sockets, stage) -> None:
    began = time.monotonic()
    with pytest.raises(RetrievalError, match="RETRIEVAL_DEADLINE_EXCEEDED"):
        load_page(website(stage), authority.trusted(), threading.Event(), limit=0.6)
    assert 0.5 < time.monotonic() - began < 2.0
    sockets()


def test_a_long_request_is_sent_completely(authority, website) -> None:
    """More than fits into the buffers, so sending also needs several slices."""
    ours, theirs = socket.socketpair()
    data, got = bytes(range(256)) * 40_000, bytearray()

    def receive() -> None:
        with authority.server(PAGE).wrap_socket(theirs, server_side=True) as tls:
            time.sleep(0.3)
            while len(got) < len(data) and (part := tls.recv(65_536)):
                got.extend(part)
            tls.sendall(b"done")

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    context = authority.trusted()
    tls = context.wrap_socket(ours, server_hostname=PAGE, do_handshake_on_connect=False)
    stream = _TlsStream(tls, PinnedIpNetworkBackend(PAGE, 443, "127.0.0.1"))
    stream.handshake(5.0)
    stream.write(data, 10.0)
    assert stream.read(10, 10.0) == b"done"
    stream.close()
    reader.join(10.0)
    assert bytes(got) == data


def test_a_connection_that_windows_gave_up_is_not_tried_again() -> None:
    lost = Mock(recv=Mock(side_effect=TimeoutError(10060, "connection timed out")))
    stream = _TlsStream(lost, PinnedIpNetworkBackend(PAGE, 443, "127.0.0.1"))
    with pytest.raises(httpcore.ReadTimeout):
        stream.read(10, 0.3)
    assert lost.recv.call_count == 1
