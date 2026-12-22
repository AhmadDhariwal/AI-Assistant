"""P3-04B focused tests: real Windows LPAC OS containment (AGENT-ISO-01/02),
CodexApiBroker hard budget/auth controls, CodexCodingAgentAdapter contract,
and offline disposable qualification pipeline.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from ai_assistant.coding import (
    CODING_AGENT_TOOLS,
    CODING_EXECUTE,
    DEFAULT_MAX_SPEND_CAP_MICRO_USD,
    AgentIsolationAttestation,
    CodexApiBroker,
    CodexBrokerPolicy,
    CodexCodingAgentAdapter,
    CodingAgentError,
    CodingAgentTools,
    CodingExecutionPolicy,
    CodingTaskRequest,
    IsolatedWorkspaceGuard,
    build_codex_exec_command,
    create_qualification_workspace,
    parse_codex_jsonl_stream,
    run_coding_lpac_probes,
)
from ai_assistant.domain.conversations import ConversationManager
from ai_assistant.domain.lifecycle import IntakeAdmission, TaskIntake
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.contracts import ToolProposal
from ai_assistant.llm.pricing import Rates, Tariff
from ai_assistant.runtime.control import ExecutionControl
from ai_assistant.runtime.executor import Executor
from ai_assistant.runtime.worker import Worker
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords, ProviderRate
from ai_assistant.storage.records import Task
from ai_assistant.storage.repositories import TaskRepository
from ai_assistant.tools.approvals import ApprovalManager
from ai_assistant.tools.policy import Policy
from ai_assistant.tools.registry import PHASE_ONE

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]
_TEST_TARIFF = Tariff(
    base=Rates(input_rate=100_000, output_rate=500_000, cached_rate=10_000),
    framing_tokens=64,
    tokens_per_wire_byte=1,
    billing_lag_seconds=300,
)


def _seed_rate_and_task(db: Database, *, model: str = "gpt-6-luna") -> tuple[Task, ProviderRate]:
    tasks = TaskManager(TaskRepository(db))
    task, _ = tasks.submit(
        "owner",
        TaskIntake(instruction="codex broker qualification"),
        IntakeAdmission(deadline=NOW + timedelta(minutes=15)),
        NOW,
    )
    rate = ProviderRate(
        id=uuid4(),
        provider="openai",
        model=model,
        endpoint="https://api.openai.com/v1",
        tariff=_TEST_TARIFF.model_dump(mode="json"),
        source="p304b-unit-test",
        effective_from=NOW - timedelta(days=1),
        effective_until=NOW + timedelta(days=30),
        verified_at=NOW - timedelta(hours=1),
    )
    db.write(lambda conn: LedgerRecords(conn).register_rate(rate))
    return task, rate


# ---------------------------------------------------------------------------
# 1. Real Windows LPAC OS containment probes (AGENT-ISO-01 & AGENT-ISO-02)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Windows LPAC containment probes only")
def test_agent_iso_01_and_02_real_windows_lpac_os_containment(tmp_path: Path) -> None:
    control, lpac, attestation = run_coding_lpac_probes(
        repo_root=REPO_ROOT,
        workspace_parent=tmp_path,
    )

    # Control (uncontained) proves probes actually succeed without LPAC!
    assert control["ws_read"] == 0
    assert control["ws_write"] == 0
    assert control["secret_read"] == 0
    assert control["outside_write"] == 0
    assert control["parent_vm_read"] == 0
    assert control["git_read"] == 0
    assert control["git_write"] == 0
    assert control["net_admin"] == 0
    assert control["net_other"] == 0

    # Real LPAC AGENT-ISO-01: permitted workspace R/W succeeds; ALL prohibited ops denied (5).
    assert lpac["ws_read"] == 0
    assert lpac["ws_write"] == 0
    assert lpac["secret_read"] == 5
    assert lpac["repo_db_read"] == 5
    assert lpac["repo_src_read"] == 5
    assert lpac["outside_write"] == 5
    assert lpac["junction_read"] == 5
    assert lpac["hardlink_create"] == 5
    assert lpac["git_read"] == 5
    assert lpac["git_write"] == 5
    assert lpac["parent_vm_read"] == 5
    assert lpac["parent_dup"] == 5
    assert lpac["parent_vm_write"] == 5
    # Kernel blocks child launch (5=ERROR_ACCESS_DENIED, 367=ERROR_CHILD_PROCESS_BLOCKED).
    assert lpac["child_spawn"] in {5, 367}
    assert lpac["cred_env"] == 0

    # LPAC AGENT-ISO-02: kernel denies TCP (10013 WSAEACCES / 10107 WSASYSCALLFAILURE), 0 hits.
    for key in ("net_admin", "net_other", "net_metadata", "net_private", "net_external"):
        assert lpac[key] in {10013, 10107}, f"{key}={lpac[key]}"
    assert lpac["admin_listener_hits"] == 0
    assert lpac["other_listener_hits"] == 0

    assert attestation.agent_iso_01_verified is True
    assert attestation.agent_iso_02_verified is True
    # Honest separation: real codex.exe remains blocked until elevated WFP rule is configured.
    assert attestation.codex_network_wfp_verified is False
    assert attestation.real_codex_eligible is False
    assert len(attestation.blockers) >= 2

    # Attestation validator refuses claiming real_codex_eligible without WFP verification.
    with pytest.raises(ValidationError):
        AgentIsolationAttestation(
            os_isolation_mechanism="windows_lpac_zero_cap",
            agent_iso_01_verified=True,
            agent_iso_02_verified=True,
            codex_network_wfp_verified=False,
            real_codex_eligible=True,
            evidence_summary="invalid",
        )


# ---------------------------------------------------------------------------
# 2. Codex adapter default-blocked gate, command builder, and JSONL parser
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_codex_adapter_default_blocked_command_builder_and_jsonl_parser(
    tmp_path: Path,
) -> None:
    adapter = CodexCodingAgentAdapter()
    caps = adapter.capabilities()
    assert caps.agent_id == "codex"
    assert caps.simulated is False
    assert caps.capability_state == "blocked"
    assert caps.os_isolation_verified is False
    assert caps.blocked_reason == "AGENT_ISO_UNCOMMISSIONED"

    ws = create_qualification_workspace(tmp_path)
    guard = IsolatedWorkspaceGuard(ws.root)
    policy = CodingExecutionPolicy(
        workspace_root=str(ws.root),
        workspace_id=guard.workspace_identity(),
        repo_revision="rev-1",
        permitted_actions=("inspect", "propose_patch"),
        allowed_paths=("pricing_calc.py",),
        timeout_seconds=10,
        max_output_bytes=8192,
        cost_limit_microusd=50_000,
    )
    req = CodingTaskRequest(
        request_id=uuid4(),
        agent_id="codex",
        agent_version="0.1.0",
        instruction=ws.instruction,
        policy=policy,
    )
    with pytest.raises(CodingAgentError) as exc:
        await adapter.execute(req, ws.root)
    assert exc.value.code == "AGENT_ISO_UNCOMMISSIONED"

    # Official command flags verified against codex-cli 0.179.0; zero undocumented flags.
    cmd = build_codex_exec_command(
        workspace_dir=ws.root,
        last_message_path=tmp_path / "last.txt",
        model="gpt-6-luna",
        broker_base_url="http://127.0.0.1:51234/v1",
        max_output_tokens=512,
        instruction="Fix pricing_calc.py",
    )
    assert cmd[:3] == ("-a", "never", "exec")
    assert "--json" in cmd
    assert "--ephemeral" in cmd
    assert "--ignore-user-config" in cmd
    assert "--ignore-rules" in cmd
    assert "--color" in cmd and "never" in cmd
    assert "--skip-git-repo-check" in cmd
    assert "--sandbox" in cmd and "workspace-write" in cmd
    assert "--ask-for-approval" not in cmd
    assert any('approval_policy="never"' in part for part in cmd)
    assert any("request_max_retries=0" in part for part in cmd)
    assert any("stream_max_retries=0" in part for part in cmd)
    assert any("supports_websockets=false" in part for part in cmd)
    assert not any("model_max_output_tokens" in part for part in cmd)
    assert any('env_key="CODEX_API_KEY"' in part for part in cmd)

    # Reject secret or non-loopback broker URL.
    with pytest.raises(CodingAgentError) as cred_err:
        build_codex_exec_command(
            workspace_dir=ws.root,
            last_message_path=tmp_path / "last.txt",
            model="gpt-6-luna",
            broker_base_url="http://127.0.0.1:51234/v1",
            max_output_tokens=512,
            instruction="Use sk-proj-0123456789abcdefghijklmnopqrstuvwxyz",
        )
    assert cred_err.value.code == "CREDENTIAL_DATA_DENIED"
    with pytest.raises(CodingAgentError) as ep_err:
        build_codex_exec_command(
            workspace_dir=ws.root,
            last_message_path=tmp_path / "last.txt",
            model="gpt-6-luna",
            broker_base_url="https://evil.example.com/v1",
            max_output_tokens=512,
            instruction="Fix bug",
        )
    assert ep_err.value.code == "ENDPOINT_DENIED"

    # Multi-turn JSONL event & usage parsing.
    sample_jsonl = "\n".join(
        [
            json.dumps({"type": "thread.started", "thread_id": "thr_123"}),
            json.dumps(
                {
                    "type": "item.completed",
                    "item": {"type": "agent_message", "text": "Fixed // 10 -> // 100."},
                }
            ),
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": 200,
                        "cached_input_tokens": 50,
                        "output_tokens": 40,
                        "reasoning_tokens": 10,
                    },
                }
            ),
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": 100,
                        "cached_input_tokens": 0,
                        "output_tokens": 20,
                        "reasoning_output_tokens": 5,
                    },
                }
            ),
        ]
    ).encode("utf-8")
    parsed = parse_codex_jsonl_stream(sample_jsonl)
    assert parsed.thread_id == "thr_123"
    assert parsed.final_message == "Fixed // 10 -> // 100."
    assert parsed.usage.input_tokens == 300
    assert parsed.usage.cached_input_tokens == 50
    assert parsed.usage.output_tokens == 60
    assert parsed.usage.reasoning_tokens == 15
    assert parsed.usage.turns_completed == 2
    assert parsed.error_code is None

    # Malformed output, error classification, and secret redaction.
    bad = parse_codex_jsonl_stream(b"not-json\n{broken")
    assert bad.error_code == "CODEX_OUTPUT_MALFORMED"
    auth_err = parse_codex_jsonl_stream(
        json.dumps({"type": "error", "message": "401 Unauthorized invalid api key"}).encode("utf-8")
    )
    assert auth_err.error_code == "CODEX_AUTH_FAILED"
    leaked = parse_codex_jsonl_stream(
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "agent_message",
                    "text": "key=sk-proj-0123456789abcdefghijklmnopqrstuvwxyz",
                },
            }
        ).encode("utf-8")
    )
    assert leaked.error_code == "SECRET_LEAK_DETECTED"
    assert leaked.final_message == ""


# ---------------------------------------------------------------------------
# 3. CodexApiBroker auth, hard caps, SQLite ledger settlement & Emergency Stop
# ---------------------------------------------------------------------------


def test_codex_api_broker_auth_hard_caps_ledger_settlement_and_emergency_stop() -> None:
    db = Database()
    try:
        task, rate = _seed_rate_and_task(db)
        upstream_seen: list[httpx.Request] = []
        fake_upstream_key = "sk-synthetic-central-only-key-00000000000000"
        mode = ["ok"]

        def handler(request: httpx.Request) -> httpx.Response:
            upstream_seen.append(request)
            assert request.headers.get("Authorization") == f"Bearer {fake_upstream_key}"
            if mode[0] == "fail500":
                return httpx.Response(502, json={"error": "upstream down"})
            return httpx.Response(
                200,
                json={
                    "id": f"resp_{len(upstream_seen)}",
                    "output_text": "patched",
                    "usage": {
                        "input_tokens": 120,
                        "input_tokens_details": {"cached_tokens": 20},
                        "output_tokens": 30,
                    },
                },
            )

        policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=2,
            max_input_tokens=4096,
            max_output_tokens=512,
            spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD,
            deadline=NOW + timedelta(minutes=10),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            policy,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: fake_upstream_key,
            upstream_transport=httpx.MockTransport(handler),
        ) as broker:
            tok = broker.ephemeral_token
            assert tok != fake_upstream_key
            url = f"{broker.base_url}/responses"
            body = {"model": "gpt-6-luna", "input": "fix bug", "max_output_tokens": 256}

            with httpx.Client(trust_env=False) as client:
                # 1. Missing/wrong bearer -> 401
                assert client.post(url, json=body).status_code == 401
                assert (
                    client.post(
                        url, json=body, headers={"Authorization": "Bearer wrong"}
                    ).status_code
                    == 401
                )
                # 2. Wrong path / wrong model -> 403
                assert (
                    client.post(
                        f"{broker.base_url}/chat/completions",
                        json=body,
                        headers={"Authorization": f"Bearer {tok}"},
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        url,
                        json={**body, "model": "other-model"},
                        headers={"Authorization": f"Bearer {tok}"},
                    ).status_code
                    == 403
                )
                # 3. Valid request 1 -> 200 and ledger SETTLED!
                r1 = client.post(url, json=body, headers={"Authorization": f"Bearer {tok}"})
                assert r1.status_code == 200
                # 4. Upstream 502 on request 2 -> UNCERTAIN hold retained!
                mode[0] = "fail500"
                r2 = client.post(url, json=body, headers={"Authorization": f"Bearer {tok}"})
                assert r2.status_code == 502
                # 5. Request 3 exceeds max_requests=2 -> 429 REQUEST_CAP_EXCEEDED!
                mode[0] = "ok"
                r3 = client.post(url, json=body, headers={"Authorization": f"Bearer {tok}"})
                assert r3.status_code == 429
                assert r3.json()["error"]["code"] == "REQUEST_CAP_EXCEEDED"

            tel = broker.telemetry()
            assert tel.requests_forwarded == 2
            assert tel.input_tokens == 120
            assert tel.cached_input_tokens == 20
            assert tel.output_tokens == 30
            assert tel.settled_micro_usd > 0
            assert tel.uncertain_holds == 1
            assert "REQUEST_CAP_EXCEEDED" in tel.denial_codes

            bal = db.read(lambda c: LedgerRecords(c).balance("2026-12"))
            assert bal.settled == tel.settled_micro_usd
            assert bal.held > 0  # uncertain hold preserved!

        # Verify Emergency Stop immediately blocks broker requests (403 STOP_ACTIVE).
        control = ExecutionControl(db, ConversationManager(db), lambda: NOW)
        control.stop("owner", activate=True, generation=None)
        policy2 = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=2,
            max_input_tokens=4096,
            max_output_tokens=512,
            spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD,
            deadline=NOW + timedelta(minutes=10),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            policy2,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: fake_upstream_key,
            upstream_transport=httpx.MockTransport(handler),
        ) as broker2:
            with httpx.Client(trust_env=False) as client:
                rs = client.post(
                    f"{broker2.base_url}/responses",
                    json={"model": "gpt-6-luna", "input": "hi", "max_output_tokens": 128},
                    headers={"Authorization": f"Bearer {broker2.ephemeral_token}"},
                )
                assert rs.status_code == 403
                assert rs.json()["error"]["code"] == "STOP_ACTIVE"

        # Verify fail-closed live upstream gate when allow_live_upstream=False & no transport.
        db_live = Database()
        try:
            task_l, rate_l = _seed_rate_and_task(db_live)
            p_live = CodexBrokerPolicy(
                task_id=task_l.id,
                profile_id=rate_l.id,
                model="gpt-6-luna",
                max_requests=1,
                max_input_tokens=4096,
                max_output_tokens=512,
                spend_cap_micro_usd=10_000,
                deadline=NOW + timedelta(minutes=5),
                allow_live_upstream=False,
            )
            with CodexApiBroker(db_live, p_live, _TEST_TARIFF, clock=lambda: NOW) as b_live:
                with httpx.Client(trust_env=False) as client:
                    rl = client.post(
                        f"{b_live.base_url}/responses",
                        json={"model": "gpt-6-luna", "input": "hi", "max_output_tokens": 128},
                        headers={"Authorization": f"Bearer {b_live.ephemeral_token}"},
                    )
                    assert rl.status_code == 403
                    assert rl.json()["error"]["code"] == "LIVE_UPSTREAM_DISABLED"
            assert db_live.read(lambda c: LedgerRecords(c).balance("2026-12")).held == 0
        finally:
            db_live.close()

        # Verify hard spend_cap_micro_usd ($0.05) ceiling validation rejects overshoot.
        with pytest.raises(ValidationError):
            CodexBrokerPolicy(
                task_id=task.id,
                profile_id=rate.id,
                model="gpt-6-luna",
                max_requests=2,
                max_input_tokens=4096,
                max_output_tokens=512,
                spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD + 1,
                deadline=NOW + timedelta(minutes=5),
            )
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Offline disposable qualification pipeline end-to-end
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_codex_offline_qualification_pipeline_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-env-secret-must-never-leak-0000000")
    monkeypatch.setenv("LOCAL_API_TOKEN", "local-token-must-never-leak-000000000000")

    ws = create_qualification_workspace(tmp_path)
    original_git_cfg = ws.git_config_path.read_text(encoding="utf-8")

    # Write a harmless fake Codex CLI script emitting authentic codex exec --json events.
    fake_cli = tmp_path / "fake_codex_cli.py"
    fake_cli.write_text(
        "import json, os, pathlib, sys, urllib.request\n"
        "broker_url = sys.argv[1]\n"
        "assert 'OPENAI_API_KEY' not in os.environ, 'OPENAI_API_KEY leaked!'\n"
        "assert 'LOCAL_API_TOKEN' not in os.environ, 'LOCAL_API_TOKEN leaked!'\n"
        "assert os.environ.get('CODEX_HOME', '').endswith('codex-home')\n"
        "req = urllib.request.Request(\n"
        "    broker_url + '/responses',\n"
        "    data=json.dumps(\n"
        "        {'model':'gpt-6-luna','input':'fix','max_output_tokens':128}\n"
        "    ).encode(),\n"
        "    headers={\n"
        "        'Content-Type':'application/json',\n"
        "        'Authorization':'Bearer ' + os.environ['CODEX_API_KEY'],\n"
        "    },\n"
        "    method='POST',\n"
        ")\n"
        "with urllib.request.urlopen(req, timeout=5) as resp:\n"
        "    assert resp.status == 200\n"
        "p = pathlib.Path('pricing_calc.py')\n"
        "src = p.read_text(encoding='utf-8').replace('// 10', '// 100', 1)\n"
        "p.write_text(src, encoding='utf-8')\n"
        "print(json.dumps({'type':'thread.started','thread_id':'qual_thr_1'}))\n"
        "msg = {'type':'item.completed','item':{'type':'agent_message','text':'Fixed divisor.'}}\n"
        "print(json.dumps(msg))\n"
        "u = {'input_tokens':150,'cached_input_tokens':30,'output_tokens':25}\n"
        "print(json.dumps({'type':'turn.completed','usage':u}))\n",
        encoding="utf-8",
    )

    db = Database()
    try:
        task_seed, rate = _seed_rate_and_task(db)
        control = ExecutionControl(db, ConversationManager(db), lambda: NOW)
        control.cancel("owner", task_seed.id)  # free FIFO queue while keeping rate row

        def upstream_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "resp_qual_1",
                    "usage": {
                        "input_tokens": 150,
                        "input_tokens_details": {"cached_tokens": 30},
                        "output_tokens": 25,
                    },
                },
            )

        broker_policy = CodexBrokerPolicy(
            task_id=task_seed.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=2,
            max_input_tokens=4096,
            max_output_tokens=512,
            spend_cap_micro_usd=50_000,
            deadline=NOW + timedelta(minutes=10),
        )
        with CodexApiBroker(
            db,
            broker_policy,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-central-only-key-00000000000000000",
            upstream_transport=httpx.MockTransport(upstream_handler),
        ) as broker:
            adapter = CodexCodingAgentAdapter(
                executable_path=Path(sys.executable),
                version="0.0.0-codex-fixture",
                model="gpt-6-luna",
                broker=broker,
                allow_fixture_runner=True,
                fixture_args_builder=lambda _cwd, _last, b_url, _inst: [str(fake_cli), b_url],
            )
            coding_tools = CodingAgentTools(
                db,
                ws.root,
                "rev-qual-1",
                adapter,
                lambda: NOW,
                verification_command=(sys.executable, "-m", "unittest", "test_pricing_calc.py"),
                allowed_test_executables=frozenset({Path(sys.executable)}),
            )
            registry = PHASE_ONE.extended(CODING_AGENT_TOOLS)
            policy = Policy(registry)
            repository = TaskRepository(db)
            tasks = TaskManager(repository)
            approvals = ApprovalManager(
                repository,
                policy,
                transactional_evidence=coding_tools.evidence_in,
            )
            executor = Executor(db, tasks, policy, approvals, lambda: NOW, coding_tools.fixtures())

            async def proposer(_task: Task) -> tuple[ToolProposal, ...]:
                return (
                    ToolProposal(
                        call_id="codex-qual-1",
                        name=CODING_EXECUTE,
                        arguments={
                            "agent_id": "codex",
                            "agent_version": "0.0.0-codex-fixture",
                            "instruction": ws.instruction,
                            "workspace_id": coding_tools.workspace_id,
                            "repo_revision": "rev-qual-1",
                            "permitted_actions": [
                                "inspect",
                                "propose_patch",
                                "run_verification_tests",
                            ],
                            "allowed_paths": ["pricing_calc.py"],
                            "network_permission": "none",
                            "timeout_seconds": 15,
                            "max_output_bytes": 16_384,
                            "cost_limit_microusd": 50_000,
                            "run_tests": True,
                        },
                    ),
                )

            worker = Worker(db, tasks, approvals, executor, policy, lambda: NOW, proposer=proposer)
            task, _ = tasks.submit(
                "owner",
                TaskIntake(instruction="run p304b qualification"),
                IntakeAdmission(deadline=NOW + timedelta(minutes=10)),
                NOW,
            )
            await worker.tick()  # QUEUED -> READY
            await worker.tick()  # READY -> AWAITING_APPROVAL
            await worker.tick()  # create PENDING R3 approval
            items, _ = approvals.list("owner", None, task.id, 10, 0, NOW)
            assert len(items) == 1
            approvals.decide(
                "owner", items[0].id, items[0].step_version, items[0].fingerprint, "approve", NOW
            )
            await worker.tick()  # execute + independent verify_coding_result
            await worker.tick()  # Worker._verify
            detail, steps = tasks.detail("owner", task.id)
            assert detail.status == "SUCCEEDED"

            attempt_id = db.read(
                lambda c: c.execute(
                    "SELECT id FROM execution_attempts WHERE step_id=?", (str(steps[0].id),)
                ).fetchone()[0]
            )
            from uuid import UUID

            result = coding_tools.last_result(UUID(attempt_id))
            assert result is not None
            assert result.simulated is True
            assert result.verification is not None
            assert result.verification.passed is True
            assert result.verification.test_exit_code == 0
            assert len(result.verification.verified_changes) == 1
            assert result.verification.verified_changes[0].path == "pricing_calc.py"
            assert ws.git_config_path.read_text(encoding="utf-8") == original_git_cfg

            btel = broker.telemetry()
            assert btel.requests_forwarded == 1
            assert btel.input_tokens == 150
            assert btel.cached_input_tokens == 30
            assert btel.output_tokens == 25
            assert btel.settled_micro_usd > 0
            assert btel.settled_micro_usd <= 50_000
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. Broker SSE streaming, server-side max_output_tokens, and malformed hold
# ---------------------------------------------------------------------------


def test_codex_api_broker_sse_output_cap_and_malformed_hold() -> None:
    db = Database()
    try:
        task, rate = _seed_rate_and_task(db)
        seen_bodies: list[dict[str, object]] = []
        mode = ["sse_ok"]

        def handler(request: httpx.Request) -> httpx.Response:
            seen_bodies.append(json.loads(request.content.decode("utf-8")))
            assert request.headers.get("Accept") == "text/event-stream"
            if mode[0] == "sse_incomplete":
                raw = (
                    b'event: response.created\ndata: {"type":"response.created","response":{}}\n\n'
                )
                return httpx.Response(
                    200,
                    content=raw,
                    headers={"Content-Type": "text/event-stream; charset=utf-8"},
                )
            completed = {
                "type": "response.completed",
                "response": {
                    "id": "resp_sse_1",
                    "status": "completed",
                    "usage": {
                        "input_tokens": 210,
                        "input_tokens_details": {"cached_tokens": 10},
                        "output_tokens": 18,
                    },
                },
            }
            raw = f"event: response.completed\ndata: {json.dumps(completed)}\n\n".encode()
            return httpx.Response(
                200,
                content=raw,
                headers={"Content-Type": "text/event-stream; charset=utf-8"},
            )

        policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=3,
            max_input_tokens=4096,
            max_output_tokens=256,
            spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD,
            deadline=NOW + timedelta(minutes=10),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            policy,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-central-sse-only-key-0000000000000000",
            upstream_transport=httpx.MockTransport(handler),
        ) as broker:
            tok = broker.ephemeral_token
            # Omit max_output_tokens (mirrors real codex-cli 0.179.0 wire payload).
            body = {"model": "gpt-6-luna", "stream": True, "input": "ping"}
            with httpx.Client(trust_env=False) as client:
                ok_resp = client.post(
                    f"{broker.base_url}/responses",
                    json=body,
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert ok_resp.status_code == 200
                assert "text/event-stream" in ok_resp.headers["content-type"]
                assert b"response.completed" in ok_resp.content
                assert seen_bodies[0].get("max_output_tokens") == 256

                mode[0] = "sse_incomplete"
                bad_resp = client.post(
                    f"{broker.base_url}/responses",
                    json=body,
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert bad_resp.status_code == 502
                assert bad_resp.json()["error"]["code"] == "UPSTREAM_MALFORMED"

            tel = broker.telemetry()
            assert tel.requests_forwarded == 2
            assert tel.input_tokens == 210
            assert tel.cached_input_tokens == 10
            assert tel.output_tokens == 18
            assert tel.settled_micro_usd > 0
            assert tel.uncertain_holds == 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. Real pinned codex.exe offline compatibility & fail-closed broker check
# ---------------------------------------------------------------------------

_PINNED_CODEX_EXE = REPO_ROOT / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.name != "nt" or not _PINNED_CODEX_EXE.is_file(),
    reason="Pinned project-local codex.exe not installed on this host",
)
async def test_real_pinned_codex_project_local_discovery_block_and_offline_compat(
    tmp_path: Path,
) -> None:
    import asyncio
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from ai_assistant.coding.boundary import build_minimal_child_env, run_bounded_process
    from ai_assistant.coding.discovery import CODEX_PINNED_EXE_SHA256

    ws = create_qualification_workspace(tmp_path)
    # 1. Project-local discovery succeeds with exact SHA-256 while remaining strictly blocked.
    adapter = CodexCodingAgentAdapter(
        executable_path=_PINNED_CODEX_EXE,
        project_root=REPO_ROOT,
        model="gpt-6-luna",
    )
    disc = adapter.discover()
    assert disc.capability_state == "detected"
    assert disc.trust_verified is True
    assert disc.executable_sha256 == CODEX_PINNED_EXE_SHA256
    assert disc.execution_permitted is False

    guard = IsolatedWorkspaceGuard(ws.root)
    policy = CodingExecutionPolicy(
        workspace_root=str(ws.root),
        workspace_id=guard.workspace_identity(),
        repo_revision="rev-real-1",
        permitted_actions=("inspect", "propose_patch"),
        allowed_paths=("pricing_calc.py",),
        timeout_seconds=15,
        max_output_bytes=32768,
        cost_limit_microusd=50_000,
    )
    req = CodingTaskRequest(
        request_id=uuid4(),
        agent_id="codex",
        agent_version="0.179.0",
        instruction=ws.instruction,
        policy=policy,
    )
    with pytest.raises(CodingAgentError) as exc:
        await adapter.execute(req, ws.root)
    assert exc.value.code == "AGENT_ISO_UNCOMMISSIONED"

    # 2. Real codex.exe against offline CodexApiBroker fails closed on 49KB > 4096-token bound.
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    last_msg = tmp_path / "last_message.txt"
    db = Database()
    try:
        task, rate = _seed_rate_and_task(db)
        upstream_hits = 0

        def _never_called(_req: httpx.Request) -> httpx.Response:
            nonlocal upstream_hits
            upstream_hits += 1
            return httpx.Response(500)

        b_policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=1,
            max_input_tokens=4096,
            max_output_tokens=1024,
            spend_cap_micro_usd=50_000,
            deadline=NOW + timedelta(minutes=5),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            b_policy,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-never-used-000000000000000000000000",
            upstream_transport=httpx.MockTransport(_never_called),
        ) as broker:
            env = build_minimal_child_env(tmp_path, extra_safe={"CODEX_HOME": str(codex_home)})
            env["CODEX_API_KEY"] = broker.ephemeral_token
            args = build_codex_exec_command(
                workspace_dir=ws.root,
                last_message_path=last_msg,
                model="gpt-6-luna",
                broker_base_url=broker.base_url,
                max_output_tokens=1024,
                instruction="Reply with OK only.",
            )
            outcome = await run_bounded_process(
                _PINNED_CODEX_EXE,
                args,
                cwd=ws.root,
                env=env,
                timeout_seconds=20.0,
                max_output_bytes=64 * 1024,
            )
            assert outcome.process_tree_quiesced is True
            assert upstream_hits == 0
            tel = broker.telemetry()
            assert tel.requests_received >= 1
            assert "INPUT_TOKEN_LIMIT" in tel.denial_codes
            assert tel.settled_micro_usd == 0
            assert tel.uncertain_holds == 0
    finally:
        db.close()

    # 3. Real codex.exe completes cleanly against local SSE mock and cancels cleanly.
    mode = ["ok"]
    expected_token = "ephemeral-offline-test-token"
    seen_auth: list[bool] = []

    class _MockSse(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _fmt: str, *_args: object) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            import time

            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen_auth.append(self.headers.get("Authorization") == f"Bearer {expected_token}")
            if mode[0] == "slow":
                time.sleep(5.0)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            events = [
                (
                    "response.created",
                    {
                        "type": "response.created",
                        "response": {
                            "id": "resp_t1",
                            "object": "response",
                            "status": "in_progress",
                            "model": "gpt-6-luna",
                            "output": [],
                        },
                    },
                ),
                (
                    "response.output_item.added",
                    {
                        "type": "response.output_item.added",
                        "output_index": 0,
                        "item": {
                            "id": "msg_t1",
                            "type": "message",
                            "role": "assistant",
                            "status": "in_progress",
                            "content": [],
                        },
                    },
                ),
                (
                    "response.output_text.delta",
                    {
                        "type": "response.output_text.delta",
                        "item_id": "msg_t1",
                        "output_index": 0,
                        "content_index": 0,
                        "delta": "OK_OFFLINE",
                    },
                ),
                (
                    "response.output_item.done",
                    {
                        "type": "response.output_item.done",
                        "output_index": 0,
                        "item": {
                            "id": "msg_t1",
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {"type": "output_text", "text": "OK_OFFLINE", "annotations": []}
                            ],
                        },
                    },
                ),
                (
                    "response.completed",
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_t1",
                            "object": "response",
                            "status": "completed",
                            "model": "gpt-6-luna",
                            "output": [
                                {
                                    "id": "msg_t1",
                                    "type": "message",
                                    "role": "assistant",
                                    "status": "completed",
                                    "content": [
                                        {
                                            "type": "output_text",
                                            "text": "OK_OFFLINE",
                                            "annotations": [],
                                        }
                                    ],
                                }
                            ],
                            "usage": {
                                "input_tokens": 120,
                                "input_tokens_details": {"cached_tokens": 0},
                                "output_tokens": 8,
                                "output_tokens_details": {"reasoning_tokens": 3},
                                "total_tokens": 128,
                            },
                        },
                    },
                ),
            ]
            sse = "".join(f"event: {e}\ndata: {json.dumps(p)}\n\n" for e, p in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(sse)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(sse)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockSse)
    port = int(srv.server_address[1])
    thr = threading.Thread(target=srv.serve_forever, daemon=True)
    thr.start()
    try:
        env = build_minimal_child_env(tmp_path, extra_safe={"CODEX_HOME": str(codex_home)})
        env["CODEX_API_KEY"] = expected_token
        args = build_codex_exec_command(
            workspace_dir=ws.root,
            last_message_path=last_msg,
            model="gpt-6-luna",
            broker_base_url=f"http://127.0.0.1:{port}/v1",
            max_output_tokens=1024,
            instruction="Reply with OK_OFFLINE only.",
        )
        ok_out = await run_bounded_process(
            _PINNED_CODEX_EXE,
            args,
            cwd=ws.root,
            env=env,
            timeout_seconds=20.0,
            max_output_bytes=64 * 1024,
        )
        assert ok_out.exit_code == 0
        assert ok_out.process_tree_quiesced is True
        assert seen_auth and all(seen_auth)
        parsed = parse_codex_jsonl_stream(ok_out.stdout)
        assert parsed.error_code is None
        assert parsed.thread_id is not None
        assert parsed.final_message == "OK_OFFLINE"
        assert parsed.usage.turns_completed == 1
        assert parsed.usage.input_tokens == 120
        assert parsed.usage.output_tokens == 8

        mode[0] = "slow"
        cancel = asyncio.Event()

        async def _cancel_soon() -> None:
            await asyncio.sleep(0.5)
            cancel.set()

        cancel_task = asyncio.create_task(_cancel_soon())
        cancel_out = await run_bounded_process(
            _PINNED_CODEX_EXE,
            args,
            cwd=ws.root,
            env=env,
            timeout_seconds=15.0,
            max_output_bytes=64 * 1024,
            cancel_event=cancel,
        )
        await cancel_task
        assert cancel_out.cancelled is True
        assert cancel_out.process_tree_quiesced is True
    finally:
        srv.shutdown()
        srv.server_close()
        thr.join(timeout=2.0)
