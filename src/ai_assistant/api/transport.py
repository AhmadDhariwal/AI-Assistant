"""ASGI transport checks that run before route parsing and private lookups."""

import json
from re import compile as compile_regex
from re import fullmatch
from typing import Never
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ai_assistant.api.accounts import COOKIE
from ai_assistant.api.auth import OwnerAuth, Principal
from ai_assistant.api.errors import PublicError, forbidden, unauthorized

ORIGIN = "http://127.0.0.1:8000"
ANGULAR_SPA_ROUTES = frozenset(
    {"/chat", "/research", "/tasks", "/coding", "/approvals", "/workspace", "/settings"}
)
ANGULAR_ASSET_RE = compile_regex(r"^/(?:[A-Za-z0-9._-]+\.(?:js|css)|favicon\.svg)$")
ANGULAR_FONT_RE = compile_regex(r"^/fonts/[a-z0-9-]+\.woff2$")
ANGULAR_IMMUTABLE_ASSET_RE = compile_regex(r"^/[A-Za-z0-9_-]+-[A-Za-z0-9]{8,}\.(?:js|css)$")
_PUBLIC = {"/", "/assets/chat.css", "/assets/chat.js", "/health"}
_EXCHANGE = "/api/v1/auth/session"
_SAFE = {"GET", "HEAD"}
_SECURITY_HEADERS = {
    b"permissions-policy": b"microphone=(), camera=()",
    b"cache-control": b"no-store",
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
    b"content-security-policy": (
        b"default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
        b"connect-src 'self'; img-src 'self'; frame-ancestors 'none'; "
        b"base-uri 'none'; form-action 'none'"
    ),
}


def _refuse_remote(principal: object) -> None:
    """Every route on port 8000 is for the laptop. Remote requests use the gateway pipe only."""
    if isinstance(principal, Principal) and principal.channel == "remote":
        raise forbidden()


def _one(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    matches = [value.decode("latin-1") for key, value in headers if key == name]
    if len(matches) > 1:
        if name == b"host":
            raise PublicError(400, "INVALID_HOST", "Invalid Host header.")
        if name == b"authorization":
            raise unauthorized()
        if name in {b"origin", b"sec-fetch-site", b"x-assistant-client"}:
            raise PublicError(403, "ORIGIN_DENIED", "Request origin is forbidden.")
        if name == b"content-type":
            raise PublicError(415, "UNSUPPORTED_MEDIA_TYPE", "Exactly one media type is required.")
        raise PublicError(400, "INVALID_HEADERS", "Duplicate request header.")
    return matches[0] if matches else None


def _browser(headers: list[tuple[bytes, bytes]], method: str) -> bool:
    marker = _one(headers, b"x-assistant-client")
    origin = _one(headers, b"origin")
    fetch_site = _one(headers, b"sec-fetch-site")
    if marker is None and origin is None and fetch_site is None:
        return False
    if (
        marker == "local-chat"
        and fetch_site == "same-origin"
        and (origin == ORIGIN or (method in _SAFE and origin is None))
    ):
        return True
    raise PublicError(403, "ORIGIN_DENIED", "Request origin is forbidden.")


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def _nonfinite(value: str) -> Never:
    raise ValueError("Nonfinite JSON number.")


async def _body(headers: list[tuple[bytes, bytes]], receive: Receive) -> bytes:
    media = _one(headers, b"content-type") or ""
    if (
        not fullmatch(
            r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?', media, flags=2
        )
        or _one(headers, b"content-encoding") is not None
    ):
        raise PublicError(415, "UNSUPPORTED_MEDIA_TYPE", "Expected uncompressed UTF-8 JSON.")
    length = _one(headers, b"content-length")
    if length is not None:
        if not fullmatch(r"[0-9]{1,10}", length):
            raise PublicError(400, "INVALID_HEADERS", "Invalid content length.")
        if int(length) > 32768:
            raise PublicError(413, "BODY_TOO_LARGE", "Request body exceeds 32 KiB.")
    received = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise PublicError(400, "INVALID_JSON", "Request body was interrupted.")
        part = message.get("body", b"")
        if len(received) + len(part) > 32768:
            raise PublicError(413, "BODY_TOO_LARGE", "Request body exceeds 32 KiB.")
        received.extend(part)
        if not message.get("more_body", False):
            break
    try:
        json.loads(received.decode("utf-8"), object_pairs_hook=_object, parse_constant=_nonfinite)
    except (ValueError, RecursionError):
        raise PublicError(400, "INVALID_JSON", "Malformed or ambiguous JSON.") from None
    return bytes(received)


class Transport:
    def __init__(self, app: ASGIApp, auth: OwnerAuth, *, angular_active: bool = False) -> None:
        self.app = app
        self.auth = auth
        self.angular_active = angular_active

    def _is_public_route(self, path: str, method: str) -> bool:
        if method not in _SAFE:
            return False
        if path in _PUBLIC:
            return True
        if not self.angular_active or path.startswith("/api/"):
            return False
        return (
            path in ANGULAR_SPA_ROUTES
            or ANGULAR_ASSET_RE.fullmatch(path) is not None
            or ANGULAR_FONT_RE.fullmatch(path) is not None
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started = False
        method, path = scope["method"], scope["path"]
        immutable_candidate = (
            self.angular_active
            and method in _SAFE
            and (
                ANGULAR_IMMUTABLE_ASSET_RE.fullmatch(path) is not None
                or ANGULAR_FONT_RE.fullmatch(path) is not None
            )
        )

        async def secured_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                status = int(message.get("status", 0))
                existing_headers = list(message.get("headers", []))
                keep_immutable = (
                    immutable_candidate
                    and status == 200
                    and any(
                        k.lower() == b"cache-control" and b"immutable" in v.lower()
                        for k, v in existing_headers
                    )
                )
                blocked_keys = set(_SECURITY_HEADERS.keys())
                if keep_immutable:
                    blocked_keys.discard(b"cache-control")
                headers = [
                    (key, value)
                    for key, value in existing_headers
                    if key.lower() not in blocked_keys
                ]
                sec_items = [
                    (k, v)
                    for k, v in _SECURITY_HEADERS.items()
                    if not (keep_immutable and k == b"cache-control")
                ]
                message["headers"] = [
                    *headers,
                    *sec_items,
                    (b"x-request-id", request_id.encode("ascii")),
                ]
            await send(message)

        try:
            _refuse_remote(state.get("principal"))
            headers = [(key.lower(), value) for key, value in scope["headers"]]
            if sum(len(key) + len(value) + 4 for key, value in headers) > 8192:
                raise PublicError(431, "HEADERS_TOO_LARGE", "Headers exceed 8 KiB.")
            if _one(headers, b"host") not in {"127.0.0.1:8000", "localhost:8000"} or any(
                name in {b"forwarded", b"x-forwarded-host"} for name, _ in headers
            ):
                raise PublicError(400, "INVALID_HOST", "Invalid Host header.")
            if method == "OPTIONS":
                raise PublicError(403, "ORIGIN_DENIED", "Cross-origin requests are forbidden.")
            if self._is_public_route(path, method):
                if (
                    _one(headers, b"origin") not in {None, ORIGIN}
                    or _one(headers, b"sec-fetch-site") == "cross-site"
                ):
                    raise PublicError(403, "ORIGIN_DENIED", "Request origin is forbidden.")
            else:
                browser = _browser(headers, method)
                binding = _one(headers, b"x-studio-csrf")
                if path.startswith("/api/v1/account/") or binding is not None:
                    if (
                        not browser
                        or _one(headers, b"host") != "127.0.0.1:8000"
                        or _one(headers, b"authorization") is not None
                    ):
                        raise unauthorized()
                if method == "POST" and path in {
                    _EXCHANGE,
                    "/api/v1/account/login",
                    "/api/v1/account/enroll",
                    "/api/v1/account/recover",
                }:
                    if not browser:
                        raise PublicError(
                            403, "ORIGIN_DENIED", "Pairing requires same-origin chat."
                        )
                    if _one(headers, b"authorization") is not None:
                        raise unauthorized()
                elif binding is not None:
                    cookie = Request(scope).cookies.get(COOKIE, "")
                    if not fullmatch(r"[A-Za-z0-9_-]{43}", cookie) or not fullmatch(
                        r"[A-Za-z0-9_-]{43}", binding
                    ):
                        raise unauthorized()
                    device = await run_in_threadpool(
                        self.auth.vault.authenticate, cookie, binding, method == "GET"
                    )
                    state["principal"] = Principal("browser", -device)
                else:
                    state["principal"] = self.auth.authenticate(
                        _one(headers, b"authorization") or "",
                        browser=browser,
                        passive=method == "GET" and path.endswith("/events"),
                    )
            _refuse_remote(state.get("principal"))
            if method in {"POST", "PATCH"}:
                body = await _body(headers, receive)
                principal = state.get("principal")
                if isinstance(principal, Principal) and not self.auth.active(principal):
                    raise unauthorized()
                original_receive = receive
                pending = True

                async def replay_body() -> Message:
                    nonlocal pending
                    if pending:
                        pending = False
                        return {"type": "http.request", "body": body}
                    return await original_receive()

                receive = replay_body
            await self.app(scope, receive, secured_send)
        except PublicError as exc:
            if not started:
                await exc.response(request_id)(scope, receive, secured_send)
        except Exception:
            if not started:
                fault = PublicError(500, "INTERNAL_ERROR", "An unexpected error occurred.")
                await fault.response(request_id)(scope, receive, secured_send)
