"""The joined app at Stage 5, only inside tests: a software phone, the laptop's own HTTP routes,
the real gateway process and mock providers. Nothing leaves the computer."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import test_coding_workflow_p304c as pricing
import test_research_synthesis as research
from orchestration_fixture import Runtime
from test_desktop_execution import TOKEN as DESK_TOKEN
from test_desktop_execution import snapshot
from test_remote_integration import Joined, joined
from test_remote_stage3_4 import open_phone_stream

from ai_assistant.config import Settings
from ai_assistant.remote.permissions import BY_NAME, needs_confirmation
from ai_assistant.storage.database import Database
from ai_assistant.tools.desktop_fixture import SyntheticIndicator

SEARCH = {
    "query": research.QUERY_PEP,
    "allowed_domains": ["peps.python.org", "docs.python.org"],
    "allowed_origins": research.ORIGINS,
    "max_search_results": 3,
    "max_pages_to_fetch": 1,
}


class Laptop:
    """The laptop's page: the same HTTP routes and the same sign-in check as always."""

    def __init__(self, app, headers: dict[str, str]) -> None:
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=pricing.BASE, headers=headers
        )

    async def call(self, method: str, path: str, status: int | None = 200, **body):
        content = {"json": body} if method == "POST" else {}
        reply = await self.http.request(method, "/api/v1" + path, **content)
        assert status is None or reply.status_code == status, reply.text
        return reply if status is None else reply.json()

    async def get(self, path: str, status: int | None = 200):
        return await self.call("GET", path, status)

    async def post(self, path: str, status: int | None = 200, **body):
        return await self.call("POST", path, status, **body)


class Desk:
    """Both sides of one running app."""

    def __init__(self, run: Joined, runtime: Runtime | None, laptop: Laptop) -> None:
        self.run, self.runtime, self.laptop = run, runtime, laptop
        self.phone, self.services, self.item = run.phone, run.services, run.item
        self.chat = ""
        self.worked: set[str] = set()
        self.lamp: SyntheticIndicator | None = None

    async def scan(self, operation: str, body: dict, **params: object) -> str:
        self.run.fresh_minute()
        status, reply = await self.phone.confirm(operation, params, body)
        assert status == 200, (operation, reply)
        return str(reply["confirmation"])

    async def ask(self, operation: str, body=None, *, key=None, token=None, **params):
        """One request, exactly as given. Returns the status and the reply."""
        self.run.fresh_minute()
        return await self.phone.act(
            operation, body, params=params, idempotency_key=key, confirmation=token
        )

    async def do(self, operation: str, body=None, *, key=None, token=None, **params):
        """One request that must work, with a fingerprint of its own if it needs one."""
        if token is None and needs_confirmation(BY_NAME[operation], body):
            token = await self.scan(operation, body, **params)
        status, reply = await self.ask(operation, body, key=key, token=token, **params)
        assert status == 200, (operation, status, reply)
        self.worked.add(operation)
        return reply

    async def open_chat(self) -> str:
        self.chat = (await self.do("chats.create", {"title": "Phone"}, key=str(uuid4())))["id"]
        return self.chat

    async def revision(self) -> int:
        return (await self.do("chats.read", conversation_id=self.chat))["revision"]

    async def authorize(self, **extra) -> tuple[dict, dict, str]:
        """The approved search, the body of the run it covers, and the one fingerprint."""
        await self.do("research.verify_account", {}, key=str(uuid4()))
        scope = {**SEARCH, "expected_revision": await self.revision()}
        asked = {**scope, "max_https_requests": 2, "confirmed": True}
        token = await self.scan("research.authorize", asked, conversation_id=self.chat, **extra)
        grant = await self.do(
            "research.authorize", asked, token=token, conversation_id=self.chat, **extra
        )
        return (
            grant,
            {**scope, **{k: grant[k] for k in ("approval_ref", "binding_digest")}},
            token,
        )

    async def search(self) -> dict:
        _, body, token = await self.authorize()
        return await self.do("research.run", body, token=token, conversation_id=self.chat)

    async def price(self) -> int:
        models = (await self.do("remote.models"))["models"]
        return next(
            item["max_reservation_micro_usd"]
            for item in models
            if item["profile_key"] == research.DEEPSEEK_PROFILE
        )

    async def consent(self, found: dict, **extra) -> tuple[dict, dict, str]:
        sources = {
            "evidence_id": found["evidence_id"],
            "citation_ids": [found["citations"][0]["citation_id"]],
            "question": "What does PEP 695 add?",
            "expected_revision": await self.revision(),
        }
        asked = {
            **sources,
            "profile_key": research.DEEPSEEK_PROFILE,
            "max_reservation_micro_usd": await self.price(),
            "confirmed": True,
        }
        token = await self.scan("research.consent", asked, conversation_id=self.chat, **extra)
        grant = await self.do(
            "research.consent", asked, token=token, conversation_id=self.chat, **extra
        )
        body = {
            **sources,
            "provider_profile": research.DEEPSEEK_PROFILE,
            "consent_id": grant["consent_id"],
            "synthesis_digest": grant["synthesis_digest"],
        }
        return grant, body, token

    async def workspace(self) -> dict:
        return (await self.do("coding.agents"))["workspaces"][0]

    async def propose(self, goal: str = "Fix the discount") -> dict:
        space = await self.workspace()
        body = {
            "agent_id": "codex",
            "workspace_id": space["workspace_id"],
            "goal": goal,
            "target_paths": ["pricing_calc.py"],
            "verification_profile": "unittest",
            "requested_spend_cap_micro_usd": 50_000,
        }
        return await self.do("coding.create", body, key=str(uuid4()))

    async def finished(self, task: str, *wanted: str) -> dict:
        async with asyncio.timeout(15):
            while True:
                seen = await self.laptop.get(f"/coding/tasks/{task}")
                if seen["status"] in wanted:
                    return seen
                await asyncio.sleep(0.05)

    async def events(self, task: str, **params: object):
        self.run.fresh_minute()
        return await open_phone_stream(
            self.phone, self.item.port, "coding.events", {"task_id": task, **params}
        )


def decision(task: dict, choice: str = "approve") -> dict:
    approval = task["approval"]
    body = {
        "approval_id": approval["approval_id"],
        "decision": choice,
        "expected_version": approval["version"],
    }
    if choice == "approve":
        body |= {k: approval[k] for k in ("fingerprint", "review_digest")}
    return body


@asynccontextmanager
async def studio(
    tmp_path: Path, monkeypatch, *, stage: int = 5, gate: Event | None = None, runtime=None, **more
) -> AsyncIterator[Desk]:
    """Chat, research, coding and workflows. ``gate`` holds every search until it is set."""
    runtime = runtime or Runtime(tmp_path, monkeypatch)
    found = research._make_tavily_factory()

    def searching(target) -> httpx.BaseTransport:
        inner = found(target)

        def handler(request: httpx.Request) -> httpx.Response:
            if gate is not None and request.url.path.endswith("/search"):
                assert gate.wait(20)
            return inner.handle_request(request)

        return httpx.MockTransport(handler)

    with Database.open(runtime.path, trusted_root=runtime.root) as database:
        research._seed_rates(database)
        async with joined(
            monkeypatch,
            database,
            research._make_settings(),
            stage=stage,
            clock=lambda: runtime.now,
            auth_clock=lambda: runtime.now.timestamp(),
            workspace_root=runtime.workspace,
            tavily_transport_factory=searching,
            public_http_transport_factory=research._make_html_factory(),
            public_resolver=research._resolver,
            live_transports={"deepseek": httpx.MockTransport(runtime._provider)},
            **more,
        ) as run:
            desk = Desk(run, runtime, Laptop(run.app, research._headers()))
            async with desk.laptop.http:
                yield desk


@asynccontextmanager
async def indicator(
    monkeypatch, *, stage: int = 5, before_result=None, **more
) -> AsyncIterator[Desk]:
    """Planner tasks with one action that needs an approval: a simulated lamp in memory."""
    lamp = SyntheticIndicator(snapshot(), before_result=before_result)
    settings = Settings(local_api_token=DESK_TOKEN, app_env="test", database_url=":memory:")
    with Database.open() as database:
        async with joined(
            monkeypatch, database, settings, stage=stage, indicator_fixture=lamp, **more
        ) as run:
            token = settings.local_api_token.get_secret_value()
            headers = {"Authorization": f"Bearer {token}", "Host": "127.0.0.1:8000"}
            desk = Desk(run, None, Laptop(run.app, headers))
            desk.lamp = lamp
            async with desk.laptop.http:
                yield desk


async def read_events(reader: asyncio.StreamReader, count: int, seconds: float = 10) -> list:
    """The next events of an open stream as (number, name, data)."""
    found, text = [], b""
    async with asyncio.timeout(seconds):
        while len(found) < count:
            text += await reader.read(4096)
            found = []
            for block in text.replace(b"\r\n", b"\n").split(b"\n\n"):
                lines = dict(line.split(b": ", 1) for line in block.split(b"\n") if b": " in line)
                if b"id" in lines and b"data" in lines:
                    found.append(
                        (int(lines[b"id"]), lines[b"event"].decode(), json.loads(lines[b"data"]))
                    )
    return found
