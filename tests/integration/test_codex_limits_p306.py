"""Owner-approved Codex run limits: broker admission, approval binding and patch gating.

Every upstream here is a fake. No Codex process and no network request is used.
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import test_coding_workflow_p304c as pricing
from fastapi.testclient import TestClient
from test_codex_p304b import _TEST_TARIFF, NOW, _seed_rate_and_task

from ai_assistant.api.app import create_app
from ai_assistant.api.planning import build_steps, route
from ai_assistant.coding import broker as broker_module
from ai_assistant.coding import workflow as workflow_module
from ai_assistant.coding.broker import CodexApiBroker, CodexBrokerPolicy
from ai_assistant.coding.limits import CODEX_RUN_LIMITS, CodexRunLimits
from ai_assistant.coding.workflow import CodexEligibility, CodingWorkflowManager
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.llm.pricing import Tariff
from ai_assistant.runtime.control import ExecutionControl
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords

LIMITS = CODEX_RUN_LIMITS
P304B_ESTIMATES = (10_168, 10_668, 12_680)
P304B_USAGE = ((5_445, 109), (5_712, 80), (5_830, 43))
Reply = Callable[[httpx.Request], httpx.Response]


def usage(inp: int, out: int = 20, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, json={"id": str(uuid4()), "usage": {"input_tokens": inp, "output_tokens": out}}
    )


class Run:
    """One broker with scripted estimates and a scripted upstream."""

    def __init__(self, broker: CodexApiBroker, db: Database, estimates: list[int]) -> None:
        self.broker, self.db, self.estimates = broker, db, estimates
        self.sent: list[dict] = []

    def ask(self, estimate: int, **body: object) -> tuple[int, str]:
        self.estimates.append(estimate)
        with httpx.Client(trust_env=False, timeout=20) as client:
            response = client.post(
                f"{self.broker.base_url}/responses",
                json={"model": "gpt-6-luna", "input": "synthetic", **body},
                headers={"Authorization": f"Bearer {self.broker.ephemeral_token}"},
            )
        return response.status_code, response.json().get("error", {}).get("code", "")

    @property
    def held(self) -> int:
        return self.db.read(lambda c: LedgerRecords(c).balance("2026-12")).held


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Run]]:
    opened: list[tuple[CodexApiBroker, Database]] = []

    def start(reply: Reply | None, *, tariff: Tariff = _TEST_TARIFF, **policy: object) -> Run:
        db = Database()
        task, rate = _seed_rate_and_task(db)
        estimates: list[int] = []
        monkeypatch.setattr(
            broker_module,
            "estimate_codex_openai_input_tokens",
            lambda *_a, **_k: estimates.pop(0),
        )

        def upstream(request: httpx.Request) -> httpx.Response:
            result.sent.append(json.loads(request.content))
            assert reply is not None
            return reply(request)

        broker = CodexApiBroker(
            db,
            CodexBrokerPolicy(
                **{
                    "task_id": task.id,
                    "profile_id": rate.id,
                    "model": "gpt-6-luna",
                    **LIMITS.broker_fields(),
                    "spend_cap_micro_usd": 50_000,
                    "deadline": NOW + timedelta(seconds=60),
                    **policy,
                }
            ),
            tariff,
            clock=lambda: NOW,
            upstream_transport=httpx.MockTransport(upstream) if reply else None,
        ).start()
        opened.append((broker, db))
        result = Run(broker, db, estimates)
        return result

    yield start
    for broker, db in opened:
        broker.close()
        db.close()


def script(*replies: httpx.Response) -> Reply:
    queue = list(replies)
    return lambda _request: queue.pop(0)


def test_owner_approved_values() -> None:
    assert LIMITS == CodexRunLimits(
        max_requests=3,
        max_request_input_tokens=24_576,
        max_request_output_tokens=1_024,
        max_admitted_input_tokens=30_000,
        max_actual_input_tokens=20_000,
        max_total_output_tokens=1_000,
        deadline_seconds=60,
        spend_cap_micro_usd=50_000,
    )


def test_replay_of_the_three_p304b_requests(run) -> None:
    r = run(script(*(usage(*u) for u in P304B_USAGE)))
    assert [r.ask(e) for e in P304B_ESTIMATES] == [(200, "")] * 3
    assert r.ask(100) == (429, "REQUEST_CAP_EXCEEDED")
    tel = r.broker.telemetry()
    assert (tel.requests_forwarded, tel.input_tokens, tel.output_tokens) == (3, 16_987, 232)
    assert tel.limit_violations == () and r.held == 0
    # Each request is capped by what is left of the 1,000 output tokens.
    assert [b["max_output_tokens"] for b in r.sent] == [1_000, 891, 811]


@pytest.mark.parametrize(("estimate", "code"), [(24_555, ""), (24_556, "RUN_INPUT_LIMIT")])
def test_admission_limit_boundary(run, estimate: int, code: str) -> None:
    r = run(script(usage(5_445), usage(1)))
    r.ask(10_000)
    assert r.ask(estimate)[1] == code  # 5,445 + 24,555 = 30,000
    assert len(r.sent) == (1 if code else 2)


@pytest.mark.parametrize(("estimate", "code"), [(24_576, ""), (24_577, "INPUT_TOKEN_LIMIT")])
def test_per_request_input_boundary(run, estimate: int, code: str) -> None:
    assert run(script(usage(1))).ask(estimate)[1] == code


@pytest.mark.parametrize(
    ("actual", "code", "violations"),
    [
        (19_999, "", ()),
        (20_000, "RUN_INPUT_USED", ()),
        (20_001, "RUN_INPUT_USED", ("INPUT_USAGE_EXCEEDED",)),
    ],
)
def test_actual_input_boundary(run, actual: int, code: str, violations: tuple) -> None:
    r = run(script(usage(actual), usage(1)))
    r.ask(20_100)
    assert r.broker.telemetry().limit_violations == violations
    assert r.ask(100)[1] == code


@pytest.mark.parametrize(("used", "cap"), [(984, 16), (985, None), (1_000, None)])
def test_output_allowance_boundary(run, used: int, cap: int | None) -> None:
    r = run(script(usage(10, used), usage(10, 1)))
    r.ask(100)
    code = r.ask(100)[1]
    assert code == ("" if cap else "RUN_OUTPUT_LIMIT")
    assert [b["max_output_tokens"] for b in r.sent] == [1_000, *([cap] if cap else [])]


def test_output_above_the_allowance_is_a_violation(run) -> None:
    r = run(script(usage(10, 1_001)))
    r.ask(100)
    assert r.broker.telemetry().limit_violations == ("OUTPUT_USAGE_EXCEEDED",)


def test_a_client_cannot_raise_or_hide_its_output_cap(run) -> None:
    r = run(script(usage(1, 500), usage(1, 1)))
    r.ask(100, max_tokens=64)  # Not a Responses API field, so it limits nothing upstream.
    assert r.sent[0]["max_output_tokens"] == 1_000
    r.ask(100, max_output_tokens=900)
    assert r.sent[1]["max_output_tokens"] == 500
    assert r.ask(100, max_output_tokens=1_025)[1] == "OUTPUT_TOKEN_LIMIT"


@pytest.mark.parametrize("scarce", ["input", "output", "requests"])
def test_concurrent_requests_cannot_share_the_last_allowance(run, scarce: str) -> None:
    arrived, release = Event(), Event()

    def slow(_request: httpx.Request) -> httpx.Response:
        arrived.set()
        assert release.wait(15)
        return usage(10)

    policy = {"requests": {"max_requests": 1}}.get(scarce, {})
    r = run(slow, **policy)
    estimate = 16_000 if scarce == "input" else 100
    body = {} if scarce == "output" else {"max_output_tokens": 400}
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(r.ask, estimate, **body) for _ in range(2)]
        assert arrived.wait(15)
        denied = next(j for j in iter(lambda: next((j for j in jobs if j.done()), None), 0) if j)
        release.set()
        assert denied.result()[0] in (403, 429)
        codes = sorted(j.result()[1] for j in jobs)
    expected = {
        "input": "RUN_INPUT_LIMIT",
        "output": "RUN_OUTPUT_LIMIT",
        "requests": "REQUEST_CAP_EXCEEDED",
    }[scarce]
    assert codes == ["", expected] and len(r.sent) == 1


@pytest.mark.parametrize("kind", ["disconnect", "5xx", "malformed", "no_usage"])
def test_uncertain_outcome_keeps_the_full_estimate(run, kind: str) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        if kind == "disconnect":
            raise httpx.ReadError("synthetic", request=request)
        if kind == "5xx":
            return httpx.Response(503, json={})
        return httpx.Response(200, **({"text": "{"} if kind == "malformed" else {"json": {}}))

    r = run(fail)
    r.ask(15_000, max_output_tokens=400)
    assert r.held > 0 and r.broker.telemetry().uncertain_holds == 1
    assert r.ask(15_001)[1] == "RUN_INPUT_LIMIT"
    r.ask(15_000)
    assert r.sent[1]["max_output_tokens"] == 600


def test_usage_that_cannot_be_recorded_is_uncertain(run) -> None:
    repeated = httpx.Response(200, json={"id": "same", "usage": {"input_tokens": 5}})
    r = run(lambda _request: repeated)
    r.ask(100)
    assert r.ask(100) == (502, "SETTLEMENT_FAILED")  # The ledger refuses a repeated request ID.
    assert r.broker.telemetry().uncertain_holds == 1 and r.held > 0


def test_pre_send_failure_releases_everything(run, monkeypatch) -> None:
    r = run(script(usage(5), usage(5), usage(5)))
    real = LedgerRecords.record_sending
    monkeypatch.setattr(
        LedgerRecords, "record_sending", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError())
    )
    assert r.ask(24_000) == (503, "PRE_SEND_FAILED")
    assert r.held == 0 and r.sent == []
    monkeypatch.setattr(LedgerRecords, "record_sending", real)
    assert [r.ask(24_000)[0] for _ in range(3)] == [200] * 3

    offline = run(None)
    assert [offline.ask(24_000)[1] for _ in range(5)] == ["LIVE_UPSTREAM_DISABLED"] * 5
    assert offline.held == 0 and offline.broker.telemetry().requests_forwarded == 0


def test_emergency_stop_and_spend_cap_still_apply(run) -> None:
    dear = _TEST_TARIFF.model_copy(
        update={"base": _TEST_TARIFF.base.model_copy(update={"input_rate": 2_000_000})}
    )
    r = run(lambda _r: httpx.Response(503, json={}), tariff=dear)
    r.ask(14_000, max_output_tokens=400)
    assert r.ask(14_000, max_output_tokens=400) == (
        402,
        "BUDGET_DENIED",
    )  # Both token totals would still allow it.

    stopped = run(script(usage(1)))
    ExecutionControl(stopped.db, ConversationManager(stopped.db), lambda: NOW).stop(
        "owner", activate=True, generation=None
    )
    assert stopped.ask(100) == (403, "STOP_ACTIVE")
    assert stopped.sent == [] and stopped.held == 0


# --- The same values in the dry run, plan, proposal, approval and broker ---


@contextmanager
def studio(tmp_path: Path, monkeypatch, replies: list[httpx.Response]):
    """The real workflow with a fake sandbox that calls the real broker, then edits the copy."""
    root = pricing._make_demo_workspace(tmp_path)
    seen: dict[str, CodexBrokerPolicy] = {}

    class Sandbox:
        owner = "S-1-1-0"

        def __init__(self, **_options: object) -> None: ...

        def close_profile(self) -> None: ...

        async def run_async(self, _exe, args, *, cwd, env, **_options):
            url = next(a for a in args if "base_url=" in a).split('"')[1]

            def talk() -> None:
                with httpx.Client(trust_env=False, timeout=20) as client:
                    for _ in range(len(replies)):
                        client.post(
                            f"{url}/responses",
                            json={"model": "gpt-6-luna", "input": "synthetic"},
                            headers={"Authorization": f"Bearer {env['CODEX_API_KEY']}"},
                        )

            await asyncio.to_thread(talk)
            target = Path(cwd) / "pricing_calc.py"
            target.write_text(target.read_text("utf-8").replace("// 10\n", "// 100\n"), "utf-8")
            return SimpleNamespace(
                stdout=b"",
                exit_code=0,
                duration_ms=1,
                process_tree_quiesced=True,
                timed_out=False,
                cancelled=False,
            )

    class Broker(CodexApiBroker):
        def __init__(self, db, policy, *args, **options) -> None:
            seen["policy"] = policy
            super().__init__(db, policy, *args, **options)

    monkeypatch.setattr(
        CodingWorkflowManager,
        "evaluate_codex_eligibility",
        lambda self, now=None: CodexEligibility(
            execution_permitted=True,
            os_isolation_verified=True,
            simulated_provider=True,
            attestation=pricing._mock_attestation()(),
            available_micro_usd=27_000_000,
        ),
    )
    monkeypatch.setattr(
        broker_module, "estimate_codex_openai_input_tokens", lambda *_a, **_k: 21_000
    )
    monkeypatch.setattr(workflow_module, "CodexLpacSandbox", Sandbox)
    monkeypatch.setattr(workflow_module, "CodexApiBroker", Broker)
    monkeypatch.setattr(workflow_module, "CODEX_COMMISSIONED_BROKER_PORT", 0)
    monkeypatch.setattr(workflow_module, "_build_direct_luna_catalog", lambda _exe: {})
    monkeypatch.setattr(workflow_module, "_apply_disposable_acls", lambda **_k: None)
    db = Database()
    try:
        app = create_app(
            pricing._settings(),
            db,
            workspace_root=root,
            codex_upstream_transport=httpx.MockTransport(script(*replies)),
        )
        with TestClient(app, base_url=pricing.BASE) as client:
            yield client, seen
    finally:
        db.close()


def propose(client: TestClient) -> dict:
    space = client.get("/api/v1/coding/agents", headers=pricing.NATIVE).json()["workspaces"][0]
    response = client.post(
        "/api/v1/coding/tasks",
        headers=pricing.NATIVE,
        json={
            "agent_id": "codex",
            "workspace_id": space["workspace_id"],
            "goal": "Fix the discount",
            "target_paths": ["pricing_calc.py"],
            "verification_profile": "unittest",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def approve(client: TestClient, task: dict) -> httpx.Response:
    return client.post(
        f"/api/v1/coding/tasks/{task['task_id']}/approve",
        headers=pricing.NATIVE,
        json={
            "decision": "approve",
            "approval_id": task["execution_approval"]["approval_id"],
            "fingerprint": task["execution_approval"]["fingerprint"],
        },
    )


def finished(client: TestClient, task: dict) -> dict:
    return pricing._poll_until_terminal(client, task["task_id"])


def test_every_surface_shows_and_uses_the_same_limits(tmp_path, monkeypatch) -> None:
    with studio(tmp_path, monkeypatch, [usage(5_445), usage(5_712)]) as (client, seen):
        dry = client.post(
            "/api/v1/coding/prepare",
            headers=pricing.NATIVE,
            json={"agent_id": "codex", "goal": "Fix", "target_paths": ["pricing_calc.py"]},
        ).json()
        task = propose(client)
        summary = task["execution_approval"]["summary"]
        assert approve(client, task).status_code == 202
        assert finished(client, task)["status"] == "ready_for_review"
    shared = LIMITS.document()
    assert shared.items() <= dry["policy_summary"].items()
    assert shared.items() <= summary.items()
    assert LIMITS.broker_fields().items() <= seen["policy"].model_dump().items()
    tariff = workflow_module.get_reviewed_profile(
        workflow_module.CODEX_PROFILE_KEY, datetime.now(UTC)
    ).pricing.tariff
    worst = LIMITS.worst_case_micro_usd(tariff)
    assert dry["budget_preview"]["worst_case_run_micro_usd"] == worst
    assert summary["worst_case_run_micro_usd"] == worst <= LIMITS.spend_cap_micro_usd

    plan = SimpleNamespace(steps=build_steps(["code"]), provider=None)
    route(
        plan,
        SimpleNamespace(
            stop_active=False,
            available_micro_usd=27_000_000,
            budget_status="ok",
            explicit_model_selection=False,
        ),
    )
    limits = plan.steps[0].limits
    assert (limits.max_requests, limits.timeout_seconds, limits.max_cost_micro_usd) == (
        LIMITS.max_requests,
        LIMITS.deadline_seconds,
        LIMITS.spend_cap_micro_usd,
    )


@pytest.mark.parametrize("name", [n for n in CodexRunLimits.model_fields])
def test_changing_any_limit_invalidates_an_earlier_approval(tmp_path, monkeypatch, name) -> None:
    with studio(tmp_path, monkeypatch, [usage(10)]) as (client, seen):
        task = propose(client)
        changed = LIMITS.model_copy(update={name: getattr(LIMITS, name) - 1})
        monkeypatch.setattr(workflow_module, "CODEX_RUN_LIMITS", changed)
        denied = approve(client, task)
        assert (denied.status_code, denied.json()["error"]["code"]) == (409, "LIMITS_CHANGED")
        # Restoring the old value does not bring the approval back.
        monkeypatch.setattr(workflow_module, "CODEX_RUN_LIMITS", LIMITS)
        assert approve(client, task).status_code == 409
        assert seen == {}


@pytest.mark.parametrize(
    ("replies", "status", "reason"),
    [
        ([usage(20_000)], "ready_for_review", None),
        ([usage(20_001)], "failed", "INPUT_USAGE_EXCEEDED"),
        ([usage(9_000), usage(11_001)], "failed", "INPUT_USAGE_EXCEEDED"),
        ([usage(10, 1_001)], "failed", "OUTPUT_USAGE_EXCEEDED"),
    ],
)
def test_usage_above_a_limit_blocks_the_patch(
    tmp_path, monkeypatch, replies, status, reason
) -> None:
    with studio(tmp_path, monkeypatch, replies) as (client, _):
        task = propose(client)
        assert approve(client, task).status_code == 202
        result = finished(client, task)
    assert result["status"] == status, result
    assert result["verification"]["failure_reasons"] == ([reason] if reason else [])
    assert (result["apply_approval"] is None) == bool(reason)
