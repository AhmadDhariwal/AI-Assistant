"""Run the loopback listener or request a one-use pairing code locally."""

import argparse
import json
import sys
from http.client import HTTPConnection, HTTPException
from os import getenv
from pathlib import Path
from re import fullmatch

from pydantic import SecretStr, ValidationError

from ai_assistant.api.schemas import PairingResponse
from ai_assistant.api.transport import ORIGIN
from ai_assistant.config import validate_owner_token

_MAX_RESPONSE_BYTES = 4096
_PUBLIC_PAIR_ERRORS = {
    400: {"INVALID_HOST", "INVALID_HEADERS", "INVALID_JSON"},
    401: {"UNAUTHORIZED"},
    403: {"FORBIDDEN", "ORIGIN_DENIED"},
    413: {"BODY_TOO_LARGE"},
    415: {"UNSUPPORTED_MEDIA_TYPE"},
    422: {"VALIDATION_ERROR"},
    429: {"RATE_LIMITED"},
    431: {"HEADERS_TOO_LARGE"},
    500: {"INTERNAL_ERROR"},
    503: {"STORAGE_UNAVAILABLE"},
}


def _request_id(value: object) -> str | None:
    if isinstance(value, str) and fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value
    ):
        return value
    return None


def _rejected(status: int, raw: bytes, header_id: str | None) -> int:
    try:
        document = json.loads(raw)
    except (ValueError, RecursionError):
        document = None
    error = document.get("error") if isinstance(document, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    body_id = error.get("request_id") if isinstance(error, dict) else None
    request_id = _request_id(header_id) or _request_id(body_id)
    message = f"Pairing request rejected (HTTP {status}"
    if isinstance(code, str) and code in _PUBLIC_PAIR_ERRORS.get(status, ()):
        message += f" {code}"
    if request_id:
        message += f", request ID {request_id}"
    print(message + ").", file=sys.stderr)
    return 1


def _pair() -> int:
    value = getenv("LOCAL_API_TOKEN")
    if not value:
        print("Set LOCAL_API_TOKEN in this shell to the server's owner token.", file=sys.stderr)
        return 1
    try:
        token = validate_owner_token(SecretStr(value))
    except ValueError:
        print("LOCAL_API_TOKEN has invalid owner credential encoding.", file=sys.stderr)
        return 1

    connection = HTTPConnection(ORIGIN.removeprefix("http://"), timeout=5)
    try:
        connection.request(
            "POST",
            "/api/v1/auth/pairings",
            body="{}",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token.get_secret_value()}",
            },
        )
        response = connection.getresponse()
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            raw = b""
        if response.status != 201:
            return _rejected(response.status, raw, response.getheader("X-Request-ID"))
        try:
            result = PairingResponse.model_validate_json(raw)
        except ValidationError:
            result = None
        if (
            result is None
            or result.expires_at.utcoffset() is None
            or not fullmatch(r"[A-Za-z0-9_-]{22}", result.code)
        ):
            request_id = _request_id(response.getheader("X-Request-ID"))
            context = f"HTTP 201, request ID {request_id}" if request_id else "HTTP 201"
            print(
                f"Pairing server returned an invalid success response ({context}).", file=sys.stderr
            )
            return 1
        print(result.code)
        return 0
    except (OSError, HTTPException):
        print(f"Pairing could not complete a request to {ORIGIN}.", file=sys.stderr)
        return 1
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Local assistant HTTP and browser pairing")
    parser.add_argument("action", choices=["serve", "pair"])
    parser.add_argument("--shutdown-on-stdin", action="store_true", help=argparse.SUPPRESS)
    voice = parser.add_mutually_exclusive_group()
    voice.add_argument("--local-voice", action="store_true", help="Request enrolled local voice")
    voice.add_argument(
        "--synthetic-voice", action="store_true", help="Synthetic voice in mock test mode"
    )
    parser.add_argument("--live-chat", action="store_true", help="Enable bounded live browser chat")
    parser.add_argument(
        "--unified-chat", action="store_true", help="Enable explicit Local and Cloud selection"
    )
    parser.add_argument(
        "--local-ollama", action="store_true", help="Enable bounded local Ollama browser chat"
    )
    parser.add_argument(
        "--local-direct",
        action="store_true",
        help="Enable controlled LPAC evaluation direct llama.cpp browser chat",
    )
    parser.add_argument(
        "--direct-worker", type=Path, default=None, help="Verified DirectWorker.exe path"
    )
    parser.add_argument(
        "--direct-production",
        action="store_true",
        help="Use administrator-enrolled ProgramData direct runtime admission",
    )
    parser.add_argument("--hybrid", action="store_true", help="Explicit ADR-0011 hybrid profile")
    parser.add_argument("--env-file", type=Path, default=None, help="Trusted absolute .env path")
    parser.add_argument("--project-root", help="Trusted absolute project root")
    parser.add_argument(
        "--database-url",
        default=None,
        help="SQLite URL scoped to the trusted project's data directory",
    )
    parser.add_argument(
        "--ui-frontend",
        choices=["legacy", "angular"],
        default=None,
        help="Select browser frontend served on loopback (default: angular)",
    )
    options = parser.parse_args()
    if options.action != "serve" and (
        options.shutdown_on_stdin
        or options.live_chat
        or options.local_ollama
        or options.local_direct
        or options.direct_worker is not None
        or options.direct_production
        or options.unified_chat
        or options.hybrid
        or options.env_file is not None
        or options.project_root is not None
        or options.database_url is not None
        or options.ui_frontend is not None
        or options.local_voice
        or options.synthetic_voice
    ):
        parser.error("Server options are only available for serve.")
    if options.hybrid and (not options.unified_chat or options.env_file is None):
        parser.error("--hybrid requires --unified-chat and --env-file.")
    mode_count = sum(
        (options.live_chat, options.local_ollama, options.local_direct, options.unified_chat)
    )
    if mode_count > 1:
        parser.error("Choose at most one runtime chat mode.")
    if (
        not options.live_chat
        and not options.local_ollama
        and not options.local_direct
        and not options.unified_chat
        and options.env_file is not None
    ):
        parser.error("--env-file requires live or unified chat.")
    if (options.live_chat or options.unified_chat) and (
        options.project_root is None
        or (
            options.env_file is None
            and not (options.unified_chat and (options.direct_worker or options.direct_production))
        )
    ):
        parser.error("Live chat requires --env-file and --project-root.")
    if (options.local_ollama or options.local_direct) and options.env_file is not None:
        parser.error("Local modes do not accept --env-file.")
    if options.direct_production and options.direct_worker is not None:
        parser.error("--direct-production cannot be combined with --direct-worker.")
    if options.local_direct and (
        (options.direct_worker is None and not options.direct_production)
        or options.project_root is None
    ):
        parser.error("Direct local mode requires --direct-worker or --direct-production.")
    if not (options.local_direct or options.unified_chat) and (
        options.direct_worker is not None or options.direct_production
    ):
        parser.error(
            "--direct-worker and --direct-production require --local-direct or --unified-chat."
        )
    try:
        if options.action == "pair":
            return _pair()

        from ai_assistant.api.listener import serve

        return serve(
            shutdown_on_stdin=options.shutdown_on_stdin,
            live_chat=options.live_chat,
            local_ollama=options.local_ollama,
            local_direct=options.local_direct,
            direct_worker=options.direct_worker,
            direct_production=options.direct_production,
            unified_chat=options.unified_chat,
            hybrid=options.hybrid,
            env_file=options.env_file,
            project_root=options.project_root,
            database_url=options.database_url,
            ui_frontend=options.ui_frontend,
            **({"native_voice": True} if options.local_voice else {}),
            **({"synthetic_voice": True} if options.synthetic_voice else {}),
        )
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("Local assistant HTTP operation failed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
