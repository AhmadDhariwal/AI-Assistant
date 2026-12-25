"""Shared synthetic runtime for P3-05E: disposable data, no provider, search or agent."""

import asyncio
import json
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import test_coding_workflow_p304c as pricing
import test_research_synthesis as research
from fastapi.testclient import TestClient
from test_live_browser_chat import _ChunkStream, _openai_sse_chunks
from test_studio_workflows import FIXED, PRICING, _simulated_run

from ai_assistant.api.app import create_app
from ai_assistant.coding.workflow import CodexEligibility, CodingWorkflowManager
from ai_assistant.storage.database import Database

PROFILE = research.DEEPSEEK_PROFILE
MODEL = "deepseek-flash"
AUTH_DOC = "Authentication implementation uses owner sessions with rotating identifiers.\n"
COMBINED = (
    "Inspect my project's pricing discount calculation, research the PEP 695 type parameter "
    "syntax, propose a fix and run the relevant tests."
)


def proposed(*steps: tuple, **extra) -> str:
    """Compact valid model output. Each step is (action, instruction, parents)."""
    kinds = {"retrieve": ["workspace"], "research": ["public"]}
    return json.dumps(
        {
            "objective": "Synthetic objective",
            "intent": "multi step",
            "capabilities": sorted({s[0] for s in steps}),
            "steps": [
                {
                    "action": action,
                    "purpose": "Synthetic purpose",
                    "instruction": instruction,
                    "depends_on": list(parents),
                    "evidence": kinds.get(action, ["none"]),
                    "verification": "Owner reviews the outcome",
                }
                for action, instruction, parents in steps
            ],
            **extra,
        }
    )


class Runtime:
    """One restartable installation with a controllable clock and provider."""

    def __init__(self, tmp_path: Path, monkeypatch, *, code: bool = True, live: bool = True):
        self.root, self.path = research._prepare_live_root(tmp_path)
        self.workspace = pricing._make_demo_workspace(self.root)
        self.project = self.workspace / "demo-pricing"
        (self.project / "authentication.md").write_text(AUTH_DOC, encoding="utf-8")
        self.now = datetime(2026, 12, 21, 8, 0, tzinfo=UTC)
        self.live = live
        self.sent: list[dict] = []
        self.hold = Event()
        self.reply: Callable[[dict], str | httpx.Response] = lambda _: "Grounded reply [src-1]."
        monkeypatch.chdir(self.root)
        monkeypatch.setattr(
            CodingWorkflowManager,
            "evaluate_codex_eligibility",
            lambda _self, now=None: CodexEligibility(
                execution_permitted=code,
                os_isolation_verified=code,
                simulated_provider=True,
                attestation=pricing._mock_attestation()(),
                available_micro_usd=27_000_000,
            ),
        )
        monkeypatch.setattr(CodingWorkflowManager, "_run_isolated_execution", _simulated_run)

    async def _provider(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        self.sent.append(payload)
        while self.hold.is_set():
            await asyncio.sleep(0.01)
        reply = self.reply(payload)
        if isinstance(reply, httpx.Response):
            return reply
        if payload.get("stream"):
            chunks = _openai_sse_chunks([reply], model=MODEL)
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=_ChunkStream(chunks)
            )
        return research._openai_json_response(reply, model=MODEL)

    @contextmanager
    def boot(self, **options):
        db = Database(self.path, trusted_root=self.root)
        research._seed_rates(db)
        settings = research._make_settings(enable_live=self.live)
        if not self.live:
            settings = settings.model_copy(update={"default_model_provider": "mock"})
        app = create_app(
            settings,
            db,
            clock=lambda: self.now,
            auth_clock=lambda: self.now.timestamp(),
            workspace_root=self.workspace,
            tavily_transport_factory=research._make_tavily_factory(),
            public_http_transport_factory=research._make_html_factory(),
            public_resolver=research._resolver,
            live_transports={"deepseek": httpx.MockTransport(self._provider)},
            **options,
        )
        try:
            with TestClient(app, base_url=pricing.BASE) as http:
                yield Owner(self, http)
        finally:
            db.close()

    def pass_time(self, **delta) -> None:
        self.now += timedelta(**delta)


class Owner:
    """What the Angular client does, one reviewed request at a time."""

    def __init__(self, runtime: Runtime, http: TestClient):
        self.runtime = runtime
        self.http = http
        self.headers = research._headers()
        self.chat = ""

    def call(self, method: str, path: str, status: int = 200, **body):
        response = self.http.request(
            method,
            "/api/v1" + path,
            headers=self.headers,
            **({"json": body} if method == "POST" else {}),
        )
        assert response.status_code == status, response.text
        return response.json()

    def post(self, path: str, status: int = 200, **body):
        return self.call("POST", path, status, **body)

    def get(self, path: str, status: int = 200):
        return self.call("GET", path, status)

    def open_chat(self) -> str:
        self.chat = self.post("/conversations", 201)["id"]
        return self.chat

    def revision(self) -> int:
        return self.get(f"/conversations/{self.chat}")["revision"]

    def ask(self, text: str, **extra):
        extra.setdefault("request_id", str(uuid4()))
        return self.post("/workflows", conversation_id=self.chat, objective=text, **extra)

    def start(self, plan: dict, status: int = 200):
        return self.post(f"/workflows/{plan['id']}/advance", status, revision=plan["revision"])

    def workflow(self, plan: dict):
        return self.get(f"/workflows/{plan['id']}")

    def handoff(self, plan: dict, status: int = 200):
        return self.get(f"/workflows/{plan['id']}/handoff", status)

    def review(self, plan: dict, status: int = 200, profile: str = PROFILE):
        return self.post(
            f"/workflows/{plan['id']}/planning/review",
            status,
            revision=plan["revision"],
            conversation_revision=self.revision(),
            profile_key=profile,
        )

    def propose(self, plan: dict, status: int = 200, digest: str | None = None):
        digest = digest or self.review(plan)["context_digest"]
        return self.post(
            f"/workflows/{plan['id']}/planning",
            status,
            revision=plan["revision"],
            conversation_revision=self.revision(),
            profile_key=PROFILE,
            confirmed=True,
            review_digest=digest,
        )

    def research(self, plan: dict, status: int = 200):
        self.post("/research/verify-account")
        view = self.handoff(plan)
        body = dict(
            query=view["query"],
            expected_revision=self.revision(),
            allowed_domains=["peps.python.org", "docs.python.org"],
            allowed_origins=view["origins"],
            max_search_results=3,
            max_pages_to_fetch=1,
        )
        root = f"/conversations/{self.chat}/research"
        grant = self.post(root + "/authorize", 201, **body, max_https_requests=2, confirmed=True)
        return self.post(
            f"{root}?workflow_id={plan['id']}",
            status,
            **body,
            approval_ref=grant["approval_ref"],
            binding_digest=grant["binding_digest"],
        )

    def synthesis_body(self, view: dict) -> dict:
        body = dict(
            evidence_id=view["evidence_id"],
            citation_ids=view["selected_citation_ids"],
            question=view["question"],
            expected_revision=self.revision(),
        )
        grant = self.post(
            f"/conversations/{self.chat}/research/synthesize/consent",
            201,
            **body,
            profile_key=view["profile_key"],
            confirmed=True,
        )
        return body | dict(
            provider_profile=view["profile_key"],
            consent_id=grant["consent_id"],
            synthesis_digest=grant["synthesis_digest"],
        )

    def synthesize(self, plan: dict, status: int = 200, body: dict | None = None):
        body = body or self.synthesis_body(self.handoff(plan))
        return self.post(
            f"/conversations/{self.chat}/research/synthesize?workflow_id={plan['id']}",
            status,
            **body,
        )

    def propose_code(self, plan: dict, status: int = 201, **patch):
        view = self.handoff(plan)
        return self.post(
            f"/coding/tasks?workflow_id={plan['id']}",
            status,
            **dict(
                agent_id=view["agent_id"],
                workspace_id=view["workspace_id"],
                goal=view["goal"],
                target_paths=[PRICING],
                verification_profile="unittest",
                requested_spend_cap_micro_usd=50_000,
            )
            | patch,
        )

    def decide(self, task: dict, decision: str, status: int = 202):
        approval = task["execution_approval"]
        return self.post(
            f"/coding/tasks/{task['task_id']}/approve",
            status,
            approval_id=approval["approval_id"],
            fingerprint=approval["fingerprint"],
            decision=decision,
        )

    def patch(self, task: dict, decision: str, status: int = 200):
        approval = task["apply_approval"]
        return self.post(
            f"/coding/tasks/{task['task_id']}/apply",
            status,
            approval_id=approval["approval_id"],
            fingerprint=approval["fingerprint"],
            decision=decision,
        )

    def finished(self, task: dict) -> dict:
        return pricing._poll_until_terminal(
            _Authorized(self.http, self.headers), task["task_id"], 15
        )


class _Authorized:
    def __init__(self, http, headers):
        self.http, self.headers = http, headers

    def get(self, path, headers=None):
        return self.http.get(path, headers=self.headers)


__all__ = ["AUTH_DOC", "COMBINED", "FIXED", "MODEL", "PRICING", "PROFILE", "Runtime", "proposed"]
