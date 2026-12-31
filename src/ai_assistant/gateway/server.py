"""The gateway's HTTP side: loopback only, one request per connection, fixed paths.

Tailscale Serve passes the phone's requests to it. Any local program can also connect and forge
every header, so no header is ever proof of anything.

It repeats the core's permission table so that refused requests stop here. The core checks
everything again.
"""

import json
import re
import socket
from collections.abc import Callable, Iterator, Mapping
from hashlib import sha256
from pathlib import Path
from threading import Lock, Thread

import h11

from ai_assistant.gateway.client import CoreClient
from ai_assistant.remote.clock import awake
from ai_assistant.remote.constants import (
    DONE_FIXES,
    ENABLED_STAGE,
    FILES_PER_MINUTE,
    MAX_BODY,
    MAX_CONNECTIONS,
    MAX_HEADERS,
    MAX_STREAMS,
    PHONE_HOST,
    PHONE_ORIGIN,
    READS_PER_MINUTE,
    STOP_CONNECTIONS,
    WRITES_PER_MINUTE,
)
from ai_assistant.remote.limits import Window
from ai_assistant.remote.permissions import (
    BY_NAME,
    EMERGENCY_STOP,
    PHONE_ONLY,
    STATUS,
    Refused,
    check,
    find,
)
from ai_assistant.remote.wire import COOKIE_VALUE, CREDENTIALS, KEY, LOGIN, WireError, loads

STATUS_PATH = "/v1/status"
STOP_PATH = "/v1/emergency-stop"
_OPERATION = re.compile(r"/v1/op/([a-z_]{1,32}\.[a-z_]{1,31})")
_CREDENTIAL = re.compile(r"[A-Za-z0-9._~+/=-]{1,1024}")
COOKIE = "__Host-studio-remote"
READ_SECONDS, STOP_READ_SECONDS, SEND_SECONDS = 5.0, 2.0, 10.0
KEEP_ALIVE_BEATS = 30

_HEADERS = [
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "microphone=(), camera=()"),
    # The same policy as Studio on the laptop, and the manifest of the installable page.
    (
        "Content-Security-Policy",
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'none'; manifest-src 'self'",
    ),
    ("Connection", "close"),
]
_ONCE = {
    b"host",
    b"origin",
    b"cookie",
    b"content-type",
    b"content-length",
    b"sec-fetch-site",
    b"idempotency-key",
    b"tailscale-user-login",
    b"x-forwarded-host",
    b"x-forwarded-proto",
}
_PAGE_FILE = re.compile(
    r"index\.html|favicon\.svg|manifest\.webmanifest|icon-192\.png|icon-512\.png"
    r"|icon-maskable-512\.png|[A-Za-z0-9_-]{1,80}\.(?:js|css)"
)
_MEDIA = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webmanifest": "application/manifest+json",
}
MAX_PAGE = 2 * 1024 * 1024

type Page = Mapping[str, tuple[str, bytes]]


def load_page(folder: Path) -> Page:
    """Read the phone page once. Later requests can name only these files, never a path."""
    page: dict[str, tuple[str, bytes]] = {}
    for file in sorted(folder.iterdir()):
        if not _PAGE_FILE.fullmatch(file.name) or not file.is_file():
            raise RuntimeError("Unexpected file in the phone page.")
        page["/" + file.name] = (_MEDIA[file.suffix], file.read_bytes())
    if "/index.html" not in page or sum(len(item) for _, item in page.values()) > MAX_PAGE:
        raise RuntimeError("The phone page is incomplete.")
    page["/"] = page.pop("/index.html")
    if "/sw.js" in page:
        shell_files = sorted(path for path in page if path != "/sw.js")
        digest = sha256()
        for path in shell_files:
            digest.update(path.encode("utf-8"))
            digest.update(b"\0")
            digest.update(page[path][1])
            digest.update(b"\0")
        media, sw_bytes = page["/sw.js"]
        digest.update(sw_bytes)
        version = digest.hexdigest()[:16]
        stamped = (
            sw_bytes.decode("utf-8")
            .replace("__STUDIO_SHELL_VERSION__", version)
            .replace("/*__STUDIO_SHELL_FILES__*/[]", json.dumps(shell_files))
            .encode("utf-8")
        )
        page["/sw.js"] = (media, stamped)
        if sum(len(item) for _, item in page.values()) > MAX_PAGE:
            raise RuntimeError("The phone page is incomplete.")
    return page


class _Visitor:
    """One connection. ``busy`` is true only while a complete request is being answered."""

    def __init__(self, connection: socket.socket, *, spare: bool) -> None:
        self.socket, self.spare = connection, spare
        self.busy = False

    def drop(self) -> None:
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Server:
    def __init__(
        self,
        client: CoreClient,
        port: int,
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
        clock: Callable[[], float] = awake,
        page: Page | None = None,
    ) -> None:
        self._client, self._stage, self._page = client, stage, page or {}
        self._fixes = fixes
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._listener.setsockopt(
                socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1
            )
            self._listener.bind(("127.0.0.1", port))
            self._listener.listen(MAX_CONNECTIONS + STOP_CONNECTIONS)
        except BaseException:
            self._listener.close()
            raise
        self.port: int = self._listener.getsockname()[1]
        self._lock = Lock()
        self._visitors: list[_Visitor] = []
        self._streams = self._stops = 0
        self._reads = Window(READS_PER_MINUTE, clock)
        self._writes = Window(WRITES_PER_MINUTE, clock)
        self._files = Window(FILES_PER_MINUTE, clock)
        # As in the core: failed pairing and sign-in attempts use up nothing else.
        self._open = {
            item.name: Window(READS_PER_MINUTE if item.read else WRITES_PER_MINUTE, clock)
            for item in PHONE_ONLY
            if item.open
        }

    def run(self) -> None:
        """Accept until ``close``. Runs on its own thread."""
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            visitor = self._seat(connection)
            if visitor is None:
                connection.close()
                continue
            Thread(target=self._visit, args=(visitor,), name="visitor", daemon=True).start()

    def close(self) -> None:
        self._listener.close()
        with self._lock:
            for visitor in self._visitors:
                visitor.drop()

    def _seat(self, connection: socket.socket) -> _Visitor | None:
        """Give a place. Spare places are only for finding an Emergency Stop.

        When the spare places are also full, the oldest one that is still sending its request, or
        was already refused, gives way. So slow connections cannot keep a stop out.
        """
        with self._lock:
            spare = sum(not visitor.spare for visitor in self._visitors) >= MAX_CONNECTIONS
            if spare and sum(v.spare for v in self._visitors) >= STOP_CONNECTIONS:
                idle = next((v for v in self._visitors if v.spare and not v.busy), None)
                if idle is None:
                    return None
                self._visitors.remove(idle)
                idle.drop()
            visitor = _Visitor(connection, spare=spare)
            self._visitors.append(visitor)
            return visitor

    def _visit(self, visitor: _Visitor) -> None:
        parser = h11.Connection(h11.SERVER, max_incomplete_event_size=MAX_HEADERS)
        try:
            with visitor.socket:
                try:
                    try:
                        self._answer(visitor, parser)
                    finally:
                        visitor.busy = False
                except Refused as reason:
                    self._refuse(visitor.socket, parser, reason)
                except h11.RemoteProtocolError as error:
                    status = error.error_status_hint
                    self._refuse(
                        visitor.socket,
                        parser,
                        Refused(431, "HEADERS_TOO_LARGE")
                        if status == 431
                        else Refused(400, "INVALID_REQUEST"),
                    )
        except (OSError, h11.ProtocolError):
            pass  # The phone went away.
        finally:
            with self._lock:
                if visitor in self._visitors:
                    self._visitors.remove(visitor)

    @staticmethod
    def _event(
        connection: socket.socket, parser: h11.Connection, deadline: float
    ) -> h11.Event | type[h11.NEED_DATA] | type[h11.PAUSED]:
        while (event := parser.next_event()) is h11.NEED_DATA:
            left = deadline - awake()
            if left <= 0:
                raise Refused(408, "REQUEST_TIMEOUT")
            connection.settimeout(left)
            try:
                parser.receive_data(connection.recv(4096))
            except TimeoutError:
                raise Refused(408, "REQUEST_TIMEOUT") from None
        return event

    def _answer(self, visitor: _Visitor, parser: h11.Connection) -> None:
        deadline = awake() + (STOP_READ_SECONDS if visitor.spare else READ_SECONDS)
        request = self._event(visitor.socket, parser, deadline)
        if not isinstance(request, h11.Request):
            return
        path, method = request.target.decode("ascii", "replace"), request.method.decode("ascii")
        stop = path == STOP_PATH and method == "POST"
        if visitor.spare and not stop:
            raise Refused(503, "BUSY")
        headers = self._headers(request, method, path)
        body = self._body(visitor.socket, parser, headers, deadline) if method == "POST" else None
        visitor.busy = True
        if stop:
            self._emergency_stop(visitor.socket, parser, headers)
            return
        if method == "GET" and path in self._page:
            if not self._client.ready():
                raise Refused(503, "REMOTE_OFF")
            if not self._files.take():
                raise Refused(429, "RATE_LIMITED")
            visitor.socket.settimeout(SEND_SECONDS)
            self._send(visitor.socket, parser, 200, *self._page[path])
            return
        params: dict[str, object] = {}
        inner: dict[str, object] | None = None
        if path == STATUS_PATH and method == "GET":
            name = STATUS.name
        elif method == "POST" and (match := _OPERATION.fullmatch(path)):
            name = match[1]
            params, inner = self._typed(name, body or {})
        else:
            raise Refused(404, "NOT_FOUND")
        operation = find(name, stage=self._stage, fixes=self._fixes)
        key = headers.get(b"idempotency-key")
        check(operation, params, inner, key)
        shared = self._reads if operation.read else self._writes
        if not self._open.get(operation.name, shared).take():
            raise Refused(429, "RATE_LIMITED")
        with self._lock:
            if operation.stream and self._streams >= MAX_STREAMS:
                raise Refused(429, "TOO_MANY_STREAMS")
            self._streams += operation.stream
        try:
            self._relay(visitor.socket, parser, name, params, inner, headers, key)
        finally:
            with self._lock:
                self._streams -= operation.stream

    @staticmethod
    def _headers(request: h11.Request, method: str, path: str) -> dict[bytes, str]:
        """Exact host and origin. Proxy and Funnel headers never grant anything."""
        headers: dict[bytes, str] = {}
        size = len(request.target) + sum(len(n) + len(v) + 4 for n, v in request.headers)
        if size > MAX_HEADERS:
            raise Refused(431, "HEADERS_TOO_LARGE")
        for name, value in request.headers:
            if name in _ONCE or name.startswith(b"x-studio-"):
                if name in headers:
                    raise Refused(400, "INVALID_HEADERS")
                headers[name] = value.decode("latin-1")
            elif name in (b"forwarded", b"tailscale-funnel-request", b"transfer-encoding"):
                raise Refused(400, "INVALID_HEADERS")
        if (
            headers.get(b"host") != PHONE_HOST
            or headers.get(b"x-forwarded-host", PHONE_HOST) != PHONE_HOST
            or headers.get(b"x-forwarded-proto", "https") != "https"
        ):
            raise Refused(400, "INVALID_HOST")
        if method not in ("GET", "POST"):
            raise Refused(405, "METHOD_NOT_ALLOWED")
        origin, site = headers.get(b"origin"), headers.get(b"sec-fetch-site")
        if (origin is None and method != "GET") or origin not in (None, PHONE_ORIGIN):
            raise Refused(403, "ORIGIN_DENIED")
        # Opening the page itself may start anywhere, for example in the camera app.
        if site not in (None, "same-origin") and path != "/":
            raise Refused(403, "ORIGIN_DENIED")
        key = headers.get(b"idempotency-key")
        if key is not None and not KEY(key):
            raise Refused(422, "INVALID_INPUT")
        return headers

    def _body(
        self,
        connection: socket.socket,
        parser: h11.Connection,
        headers: dict[bytes, str],
        deadline: float,
    ) -> dict[str, object]:
        length = headers.get(b"content-length")
        if length is None:
            raise Refused(411, "LENGTH_REQUIRED")
        if int(length) > MAX_BODY:
            raise Refused(413, "BODY_TOO_LARGE")
        if headers.get(b"content-type") not in (
            "application/json",
            "application/json; charset=utf-8",
        ):
            raise Refused(415, "UNSUPPORTED_MEDIA_TYPE")
        content = bytearray()
        while isinstance(event := self._event(connection, parser, deadline), h11.Data):
            content += event.data
        if not isinstance(event, h11.EndOfMessage):
            raise Refused(400, "INVALID_REQUEST")
        try:
            return loads(bytes(content))
        except WireError:
            raise Refused(400, "INVALID_JSON") from None

    @staticmethod
    def _typed(
        name: str, body: dict[str, object]
    ) -> tuple[dict[str, object], dict[str, object] | None]:
        """The request may hold only typed parameters and the operation's own body."""
        params, inner = body.get("params", {}), body.get("body")
        if (
            body.keys() - {"params", "body"}
            or not isinstance(params, dict)
            or not (inner is None or isinstance(inner, dict))
        ):
            raise Refused(422, "INVALID_INPUT")
        if name not in BY_NAME:
            raise Refused(403, "UNKNOWN_OPERATION")
        return params, inner

    @staticmethod
    def _credentials(headers: dict[bytes, str]) -> dict[str, str]:
        """Passed to the core unread. The gateway never stores or logs them."""
        found: dict[str, str] = {}
        for part in headers.get(b"cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                if "session" in found or not COOKIE_VALUE(value):
                    raise Refused(400, "INVALID_HEADERS")
                found["session"] = value
        for name in CREDENTIALS - {"session"}:
            value = headers.get(b"x-studio-" + name.encode("ascii"), "")
            if value:
                if not _CREDENTIAL.fullmatch(value):
                    raise Refused(400, "INVALID_HEADERS")
                found[name] = value
        login = headers.get(b"tailscale-user-login", "")
        if login:
            if not LOGIN(login):
                raise Refused(400, "INVALID_HEADERS")
            found["login"] = login
        return found

    def _emergency_stop(
        self, connection: socket.socket, parser: h11.Connection, headers: dict[bytes, str]
    ) -> None:
        """Own allowance. No other limit is checked on this path, and nothing can be reset."""
        find(EMERGENCY_STOP, stage=self._stage, fixes=self._fixes)
        with self._lock:
            if self._stops >= STOP_CONNECTIONS:
                raise Refused(503, "BUSY")
            self._stops += 1
        try:
            self._relay(
                connection, parser, EMERGENCY_STOP, {}, {"action": "activate"}, headers, None
            )
        finally:
            with self._lock:
                self._stops -= 1

    def _relay(
        self,
        connection: socket.socket,
        parser: h11.Connection,
        name: str,
        params: dict[str, object],
        body: dict[str, object] | None,
        headers: dict[bytes, str],
        key: str | None,
    ) -> None:
        exchange = self._client.request(name, params, body, self._credentials(headers), key)
        try:
            connection.settimeout(SEND_SECONDS)
            if exchange.head():
                self._relay_stream(connection, parser, exchange.pieces())
                return
            content = b"".join(part for part in exchange.pieces() if part)
            self._send(connection, parser, 200, "application/json", content, exchange.cookie)
        finally:
            exchange.close()

    @staticmethod
    def _relay_stream(
        connection: socket.socket, parser: h11.Connection, pieces: Iterator[bytes | None]
    ) -> None:
        head = parser.send(
            h11.Response(
                status_code=200,
                headers=[("Content-Type", "text/event-stream; charset=utf-8"), *_HEADERS],
            )
        )
        connection.sendall(head or b"")
        quiet = 0
        for part in pieces:
            quiet = 0 if part else quiet + 1
            if quiet >= KEEP_ALIVE_BEATS:  # Also finds out that the phone has gone.
                part, quiet = b": keep-alive\n\n", 0
            if part:
                connection.sendall(parser.send(h11.Data(data=part)) or b"")
        connection.sendall(parser.send(h11.EndOfMessage()) or b"")

    @staticmethod
    def _send(
        connection: socket.socket,
        parser: h11.Connection,
        status: int,
        media: str,
        content: bytes,
        cookie: str | None = None,
    ) -> None:
        # The core chooses the value; every attribute is fixed here.
        attributes = "Path=/; Secure; HttpOnly; SameSite=Strict"
        if cookie == "":
            attributes += "; Max-Age=0"
        extra = [] if cookie is None else [("Set-Cookie", f"{COOKIE}={cookie}; {attributes}")]
        head = parser.send(
            h11.Response(
                status_code=status,
                headers=[
                    ("Content-Type", media),
                    ("Content-Length", str(len(content))),
                    *extra,
                    *_HEADERS,
                ],
            )
        )
        connection.sendall((head or b"") + (parser.send(h11.Data(data=content)) or b""))
        connection.sendall(parser.send(h11.EndOfMessage()) or b"")

    def _refuse(self, connection: socket.socket, parser: h11.Connection, reason: Refused) -> None:
        if parser.our_state not in (h11.IDLE, h11.SEND_RESPONSE):
            return  # A stream already started; closing it is the only signal left.
        connection.settimeout(SEND_SECONDS)
        content = json.dumps({"error": {"code": reason.code}}).encode("ascii")
        self._send(connection, parser, reason.status, "application/json", content)
        # Let the refused sender finish, so that Windows does not discard the reply.
        connection.shutdown(socket.SHUT_WR)
        connection.settimeout(0.5)
        for _ in range(16):
            if not connection.recv(4096):
                break
