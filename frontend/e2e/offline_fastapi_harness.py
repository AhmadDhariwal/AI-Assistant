"""Offline FastAPI harness serving the Angular 21 production build for verification.

- Does NOT modify any file under src/ai_assistant/.
- Uses a disposable temporary SQLite database, mock provider only, zero cloud keys,
  zero external network access, and a synthetic approved workspace fixture.
- Wraps the real FastAPI create_app() ASGI application so /api/v1/* and /health
  preserve 100% of production auth, validation, SSE, and security headers.
- Serves frontend/dist/ai-assistant/browser/ static assets and SPA routes with the
  exact Content-Security-Policy from ai_assistant.api.transport.
"""

from __future__ import annotations

import asyncio
import mimetypes
import re
import secrets
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import uvicorn
from pydantic import SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from ai_assistant.api.app import create_app  # noqa: E402
from ai_assistant.api.transport import _SECURITY_HEADERS  # noqa: E402
from ai_assistant.config import Settings  # noqa: E402
from ai_assistant.storage.database import Database  # noqa: E402

DIST_DIR = (PROJECT_ROOT / "frontend" / "dist" / "ai-assistant" / "browser").resolve()
SPA_ROUTES = {
    "/",
    "/chat",
    "/research",
    "/tasks",
    "/coding",
    "/approvals",
    "/workspace",
    "/settings",
}
SAFE_ASSET_RE = re.compile(r"^/([A-Za-z0-9._-]+\.(?:js|css|ico|svg|png))$")


class AngularStaticWrapper:
    """Serves Angular static dist files while delegating /api/* and /health verbatim."""

    def __init__(self, inner: ASGIApp, dist_dir: Path) -> None:
        self.inner = inner
        self.dist_dir = dist_dir

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.inner(scope, receive, send)
            return

        method = scope.get("method", "GET")
        path = scope.get("path", "/")

        # Never intercept API or health endpoints
        if path.startswith("/api/") or path == "/health":
            await self.inner(scope, receive, send)
            return

        if method in {"GET", "HEAD"}:
            target_file: Path | None = None
            cache_header = b"no-store"

            if path in SPA_ROUTES:
                candidate = (self.dist_dir / "index.html").resolve()
                if candidate.is_file() and candidate.is_relative_to(self.dist_dir):
                    target_file = candidate
            else:
                match = SAFE_ASSET_RE.match(path)
                if match:
                    candidate = (self.dist_dir / match.group(1)).resolve()
                    if candidate.is_file() and candidate.is_relative_to(self.dist_dir):
                        target_file = candidate
                        cache_header = b"public, max-age=31536000, immutable"

            if target_file is not None:
                body = target_file.read_bytes() if method == "GET" else b""
                media, _ = mimetypes.guess_type(target_file.name)
                if target_file.suffix == ".js":
                    media = "text/javascript"
                elif target_file.suffix == ".css":
                    media = "text/css"
                elif target_file.suffix == ".html":
                    media = "text/html; charset=utf-8"
                elif target_file.suffix == ".svg":
                    media = "image/svg+xml"

                headers = [
                    (b"content-type", (media or "application/octet-stream").encode("ascii")),
                    (b"content-length", str(len(target_file.read_bytes())).encode("ascii")),
                ]
                for k, v in _SECURITY_HEADERS.items():
                    if k == b"cache-control":
                        headers.append((k, cache_header))
                    else:
                        headers.append((k, v))

                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return

        await self.inner(scope, receive, send)


def _port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def main() -> int:
    if not (DIST_DIR / "index.html").is_file():
        print(f"ERROR: Missing Angular production build at {DIST_DIR}", file=sys.stderr)
        return 1

    if not _port_is_free("127.0.0.1", 8000):
        print("ERROR: Port 127.0.0.1:8000 is already occupied.", file=sys.stderr)
        return 2

    tmp_dir = Path(tempfile.mkdtemp(prefix="ai-assistant-ui-e2e-"))
    (tmp_dir / "data").mkdir(parents=True, exist_ok=True)
    db_path = tmp_dir / "data" / "assistant.db"
    ws_dir = tmp_dir / "workspace"
    (ws_dir / "demo-project").mkdir(parents=True)
    (ws_dir / "demo-project" / "README.md").write_text(
        "# Demo Project\n\n"
        "Synthetic documentation used for offline workspace retrieval verification.\n"
        "PEP 695 introduces compact type parameter syntax in Python 3.12+.\n"
        "WAL mode improves SQLite concurrency for single-writer local applications.\n",
        encoding="utf-8",
    )

    owner_token = secrets.token_urlsafe(32)
    settings = Settings(
        app_env="test",
        database_url="sqlite:///./data/assistant.db",
        local_api_token=SecretStr(owner_token),
        default_model_provider="mock",
        enable_live_providers=False,
        enable_live_chat=False,
        enable_local_inference=False,
        openai_api_key=None,
        gemini_api_key=None,
        deepseek_api_key=None,
        tavily_api_key=None,
    )
    database = Database(db_path, trusted_root=tmp_dir)
    app = create_app(settings, database, workspace_root=ws_dir)

    # Issue a single-use browser pairing code via an in-process ASGI call
    async def issue_code() -> str:
        import json

        body = b"{}"
        sent = False
        chunks: list[bytes] = []

        async def receive() -> dict[str, object]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(msg: dict[str, object]) -> None:
            if msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))  # type: ignore[arg-type]

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/pairings",
            "raw_path": b"/api/v1/auth/pairings",
            "query_string": b"",
            "headers": [
                (b"host", b"127.0.0.1:8000"),
                (b"authorization", f"Bearer {owner_token}".encode("ascii")),
                (b"content-type", b"application/json"),
                (b"content-length", b"2"),
            ],
        }
        await app(scope, receive, send)
        payload = json.loads(b"".join(chunks).decode("utf-8"))
        return str(payload["code"])

    wrapped = AngularStaticWrapper(app, DIST_DIR)
    code_holder = {"code": ""}

    async def serve() -> None:
        config = uvicorn.Config(
            wrapped,
            host="127.0.0.1",
            port=8000,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)

        async def run_and_print() -> None:
            while not server.started:
                await asyncio.sleep(0.05)
            code_holder["code"] = await issue_code()
            print(f"HARNESS_READY url=http://127.0.0.1:8000 code={code_holder['code']}", flush=True)

        asyncio.create_task(run_and_print())
        await server.serve()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    finally:
        database.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)
        print("HARNESS_STOPPED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
