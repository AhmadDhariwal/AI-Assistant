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
    assert any("--disable" in part for part in cmd)
    assert "--no-subagents" in cmd
    assert "system_proxy_fallback" in cmd
    assert "unbounded_connection_retries" in cmd
    assert "--dangerously-bypass-approvals-and-sandbox" not in cmd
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


# ---------------------------------------------------------------------------
# 7. Rapid rejection TCP FIN stability (WinError 10053 regression)
# ---------------------------------------------------------------------------


def test_codex_api_broker_rapid_rejections_no_winerror_10053() -> None:
    db = Database()
    try:
        task, rate = _seed_rate_and_task(db)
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
        with CodexApiBroker(db, policy, _TEST_TARIFF, clock=lambda: NOW) as broker:
            tok = broker.ephemeral_token
            payload = {"model": "gpt-6-luna", "input": "x" * 1024, "max_output_tokens": 128}
            with httpx.Client(trust_env=False) as client:
                for idx in range(25):
                    mod = idx % 4
                    if mod == 0:
                        r = client.post(f"{broker.base_url}/responses", json=payload)
                        assert r.status_code == 401
                    elif mod == 1:
                        r = client.post(
                            f"{broker.base_url}/chat/completions",
                            json=payload,
                            headers={"Authorization": f"Bearer {tok}"},
                        )
                        assert r.status_code == 403
                    elif mod == 2:
                        r = client.post(
                            f"{broker.base_url}/responses",
                            json={**payload, "model": "wrong-model"},
                            headers={"Authorization": f"Bearer {tok}"},
                        )
                        assert r.status_code == 403
                    else:
                        r = client.get(f"{broker.base_url}/responses")
                        assert r.status_code == 405
            assert broker.telemetry().requests_forwarded == 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 8. Conservative tiktoken estimator & worst-case gpt-6-luna $0.05 math
# ---------------------------------------------------------------------------


def test_codex_api_broker_tiktoken_estimator_and_worst_case_luna_budget() -> None:
    import tiktoken

    from ai_assistant.coding.broker import estimate_codex_openai_input_tokens
    from ai_assistant.llm.profiles import get_reviewed_profile

    synthetic_text = json.dumps({"model": "gpt-6-luna", "input": "Fix bug in code. " * 2000})
    synthetic_bytes = synthetic_text.encode("utf-8")
    raw_o200k = len(tiktoken.get_encoding("o200k_base").encode(synthetic_text))
    est = estimate_codex_openai_input_tokens(
        synthetic_bytes,
        synthetic_text,
        framing_tokens=256,
        fallback_tokens_per_wire_byte=1,
    )
    assert est > raw_o200k
    assert est < 24_576

    # Reviewed gpt-6-luna tariff (worst-case conservative long-context tier bound in Tariff.bound):
    # ceil((24576 * (200000 + 50000) + 1024 * 750000) / 1e6) = 6,912 uUSD ($0.006912/req).
    # 4 * 6,912 = 27,648 uUSD ($0.027648) <= $0.05 (50,000 uUSD).
    luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    luna_bound = luna.pricing.tariff.bound(24_576, 1_024)
    assert luna_bound == 6_912
    assert luna_bound * 4 == 27_648
    assert luna_bound * 4 <= DEFAULT_MAX_SPEND_CAP_MICRO_USD

    # Reviewed gpt-6.1-terra tariff exceeds $0.05 for a single 24,576-in turn -> disqualified!
    terra = get_reviewed_profile("openai-gpt-6.1-terra-standard-2026-12", NOW)
    terra_bound = terra.pricing.tariff.bound(24_576, 1_024)
    assert terra_bound > DEFAULT_MAX_SPEND_CAP_MICRO_USD

    # Verify uncertain hold still counts against $0.05 cap even before max_requests=4!
    db = Database()
    try:
        tasks = TaskManager(TaskRepository(db))
        task, _ = tasks.submit(
            "owner",
            TaskIntake(instruction="uncertain cap check"),
            IntakeAdmission(deadline=NOW + timedelta(minutes=15)),
            NOW,
        )
        db.write(lambda conn: LedgerRecords(conn).register_rate(terra.pricing.revision))
        policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=terra.pricing.revision.id,
            model=terra.destination.model,
            max_requests=4,
            max_input_tokens=24_576,
            max_output_tokens=1_024,
            spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD,
            deadline=NOW + timedelta(minutes=5),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            policy,
            terra.pricing.tariff,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-never-called-00000000000000000000000",
            upstream_transport=httpx.MockTransport(lambda _r: httpx.Response(502)),
        ) as broker:
            with httpx.Client(trust_env=False) as client:
                # Request 1 reserves ~25,000 uUSD (held UNCERTAIN on 502).
                r1 = client.post(
                    f"{broker.base_url}/responses",
                    json={
                        "model": terra.destination.model,
                        "input": "x" * 28_000,
                        # Within every run token limit, so the spend cap denies request 2.
                        "max_output_tokens": 500,
                    },
                    headers={"Authorization": f"Bearer {broker.ephemeral_token}"},
                )
                assert r1.status_code == 502
                assert broker.telemetry().uncertain_holds == 1
                # Request 2 is blocked by the $0.05 cap even though max_requests=4!
                r2 = client.post(
                    f"{broker.base_url}/responses",
                    json={
                        "model": terra.destination.model,
                        "input": "x" * 28_000,
                        # Within every run token limit, so the spend cap denies request 2.
                        "max_output_tokens": 500,
                    },
                    headers={"Authorization": f"Bearer {broker.ephemeral_token}"},
                )
                assert r2.status_code == 402
                assert r2.json()["error"]["code"] == "BUDGET_DENIED"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 9. Real Codex LPAC AGENT-ISO-01 qualification
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.name != "nt" or not _PINNED_CODEX_EXE.is_file(),
    reason="Pinned project-local codex.exe not installed on this host",
)
async def test_real_codex_lpac_agent_iso_01_filesystem_process_and_cleanup(
    tmp_path: Path,
) -> None:
    from ai_assistant.coding.codex_sandbox import run_codex_lpac_iso_01_qualification

    res = await run_codex_lpac_iso_01_qualification(
        repo_root=REPO_ROOT,
        workspace_parent=tmp_path,
        codex_exe=_PINNED_CODEX_EXE,
    )
    assert res.codex_version_exit_code == 0
    assert "0.179.0" in res.codex_version_output
    assert res.iso_01_verified is True, f"probe={res.probe_results}"
    assert res.non_broker_net_denied is True, f"probe={res.probe_results}"
    assert res.child_timeout_quiesced is True
    assert res.child_cancel_quiesced is True
    # Must NEVER contain internetClient (S-1-15-3-1).
    assert "S-1-15-3-1" not in res.capability_sids
    assert "S-1-15-3-3" in res.capability_sids


# ---------------------------------------------------------------------------
# 10. Real codex.exe offline pricing_calc.py qualification (simulated provider)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.name != "nt" or not _PINNED_CODEX_EXE.is_file(),
    reason="Pinned project-local codex.exe not installed on this host",
)
async def test_real_codex_offline_pricing_calc_qualification_end_to_end(
    tmp_path: Path,
) -> None:
    from ai_assistant.coding.boundary import build_minimal_child_env, run_bounded_process
    from ai_assistant.coding.limits import CODEX_RUN_LIMITS
    from ai_assistant.coding.verification import compute_proposed_changes, snapshot_workspace
    from ai_assistant.llm.profiles import get_reviewed_profile

    luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", NOW)
    patch_text = (
        "*** Begin Patch\n"
        "*** Update File: pricing_calc.py\n"
        "@@\n"
        "-    discount = (price_cents * discount_pct) // 10\n"
        "+    discount = (price_cents * discount_pct) // 100\n"
        "*** End Patch\n"
    )

    ws = create_qualification_workspace(tmp_path)
    orig_git = ws.git_config_path.read_text(encoding="utf-8")
    guard = IsolatedWorkspaceGuard(ws.root)
    before_snap, before_contents = snapshot_workspace(ws.root, repo_revision="rev-q", guard=guard)
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    last_msg = tmp_path / "last.txt"

    db = Database()
    try:
        tasks = TaskManager(TaskRepository(db))
        task, _ = tasks.submit(
            "owner",
            TaskIntake(instruction="real codex offline qualification"),
            IntakeAdmission(deadline=NOW + timedelta(minutes=15)),
            NOW,
        )
        db.write(lambda conn: LedgerRecords(conn).register_rate(luna.pricing.revision))
        turn = [0]

        def _simulated_upstream(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            turn[0] += 1
            expected_caps = {
                1: CODEX_RUN_LIMITS.max_total_output_tokens,
                2: CODEX_RUN_LIMITS.max_total_output_tokens - 48,
            }
            assert body.get("max_output_tokens") == expected_caps[turn[0]]
            if turn[0] == 1:
                tc = {
                    "id": "tc_qual_1",
                    "type": "custom_tool_call",
                    "call_id": "call_qual_1",
                    "name": "apply_patch",
                    "input": patch_text,
                }
                events = [
                    (
                        "response.created",
                        {
                            "type": "response.created",
                            "response": {
                                "id": "resp_sim_1",
                                "object": "response",
                                "status": "in_progress",
                                "model": luna.destination.model,
                                "output": [],
                            },
                        },
                    ),
                    (
                        "response.output_item.added",
                        {"type": "response.output_item.added", "output_index": 0, "item": tc},
                    ),
                    (
                        "response.output_item.done",
                        {"type": "response.output_item.done", "output_index": 0, "item": tc},
                    ),
                    (
                        "response.completed",
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp_sim_1",
                                "object": "response",
                                "status": "completed",
                                "model": luna.destination.model,
                                "output": [tc],
                                "usage": {
                                    "input_tokens": 8600,
                                    "input_tokens_details": {"cached_tokens": 0},
                                    "output_tokens": 48,
                                    "total_tokens": 8648,
                                },
                            },
                        },
                    ),
                ]
            else:
                msg = {
                    "id": "msg_qual_2",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "SIMULATED_OFFLINE_PATCH_DONE",
                            "annotations": [],
                        }
                    ],
                }
                events = [
                    (
                        "response.created",
                        {
                            "type": "response.created",
                            "response": {
                                "id": "resp_sim_2",
                                "object": "response",
                                "status": "in_progress",
                                "model": luna.destination.model,
                                "output": [],
                            },
                        },
                    ),
                    (
                        "response.output_item.done",
                        {"type": "response.output_item.done", "output_index": 0, "item": msg},
                    ),
                    (
                        "response.completed",
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp_sim_2",
                                "object": "response",
                                "status": "completed",
                                "model": luna.destination.model,
                                "output": [msg],
                                "usage": {
                                    "input_tokens": 8700,
                                    "input_tokens_details": {"cached_tokens": 8000},
                                    "output_tokens": 12,
                                    "total_tokens": 8712,
                                },
                            },
                        },
                    ),
                ]
            sse = "".join(f"event: {e}\ndata: {json.dumps(p)}\n\n" for e, p in events).encode()
            return httpx.Response(
                200,
                content=sse,
                headers={"Content-Type": "text/event-stream; charset=utf-8"},
            )

        b_policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=luna.pricing.revision.id,
            model=luna.destination.model,
            max_requests=4,
            max_input_tokens=24_576,
            max_output_tokens=1_024,
            spend_cap_micro_usd=50_000,
            deadline=NOW + timedelta(minutes=5),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            b_policy,
            luna.pricing.tariff,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-simulated-central-only-00000000000000",
            upstream_transport=httpx.MockTransport(_simulated_upstream),
        ) as broker:
            env = build_minimal_child_env(tmp_path, extra_safe={"CODEX_HOME": str(codex_home)})
            env["CODEX_API_KEY"] = broker.ephemeral_token
            args = build_codex_exec_command(
                workspace_dir=ws.root,
                last_message_path=last_msg,
                model=luna.destination.model,
                broker_base_url=broker.base_url,
                max_output_tokens=1_024,
                instruction=ws.instruction,
                external_os_sandbox_verified=True,  # offline temp-workspace test only
            )
            outcome = await run_bounded_process(
                _PINNED_CODEX_EXE,
                args,
                cwd=ws.root,
                env=env,
                timeout_seconds=25.0,
                max_output_bytes=64 * 1024,
            )
            assert outcome.exit_code == 0, outcome.stdout.decode("utf-8", "replace")
            assert outcome.process_tree_quiesced is True
            tel = broker.telemetry()
            assert tel.requests_forwarded == 2
            assert tel.settled_micro_usd > 0
            assert tel.settled_micro_usd <= 50_000
            assert tel.uncertain_holds == 0

        after_snap, after_contents = snapshot_workspace(ws.root, repo_revision="rev-q", guard=guard)
        changes, unexpected, escape = compute_proposed_changes(
            before_snap,
            after_snap,
            before_contents=before_contents,
            after_contents=after_contents,
            allowed_paths=("pricing_calc.py",),
        )
        assert not unexpected
        assert not escape
        assert [c.path for c in changes] == ["pricing_calc.py"]
        assert ws.git_config_path.read_text(encoding="utf-8") == orig_git

        # Independent unittest verification.
        import subprocess

        ut = subprocess.run(
            [sys.executable, "-m", "unittest", "test_pricing_calc.py"],
            cwd=str(ws.root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert ut.returncode == 0, ut.stderr
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 11. CodexPolicyEnforcer.exe & Commission-CodexIsolation.ps1 plan contract
# ---------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="Windows WFP enforcer only")
def test_codex_policy_enforcer_plan_and_script_ast() -> None:
    import subprocess

    from ai_assistant.coding.codex_sandbox import derive_codex_appcontainer_sid

    enforcer = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    if not enforcer.is_file():
        pytest.skip("CodexPolicyEnforcer.exe not built yet")
    codex_sid = derive_codex_appcontainer_sid()
    res = subprocess.run(
        [
            str(enforcer),
            "--describe-plan-v1",
            "--codex-sid",
            codex_sid,
            "--broker-port",
            "49871",
            "--owner-sid",
            "S-1-5-21-1-2-3-1000",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    plan = json.loads(res.stdout)
    assert plan["provider_key"] == "8a7e4f10-3c52-4b9a-9f12-00a1a5515711"
    assert plan["sublayer_key"] == "8a7e4f10-3c52-4b9a-9f12-00a1a5515712"
    assert plan["sublayer_weight"] == 0xFFFE
    assert plan["phase2_non_conflicting"] is True
    assert plan["condition_key"] == "71bc78fa-f17c-4997-a602-6abb261f351c"
    assert plan["clear_action_right"] is False
    assert plan["weight_type"] == "FWP_UINT64"
    assert plan["filter_count"] == 7
    block_filters = [f for f in plan["filters"] if f["action"] == "block"]
    permit_filters = [f for f in plan["filters"] if f["action"] == "permit"]
    assert len(block_filters) == 6
    assert len(permit_filters) == 1
    assert all(f["weight"] == 100 and f["weight_type"] == "FWP_UINT64" for f in block_filters)
    assert permit_filters[0]["weight"] == 200
    assert permit_filters[0]["weight_type"] == "FWP_UINT64"
    assert permit_filters[0]["weight"] > block_filters[0]["weight"]

    self_res = subprocess.run(
        [str(enforcer), "--selftest-marshaling-v1"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert self_res.returncode == 0, self_res.stderr
    selftest = json.loads(self_res.stdout)
    assert selftest["passed"] is True
    assert selftest["weight_type"] == "FWP_UINT64"
    assert selftest["sublayer_flags_type"] == "UINT32"
    assert selftest["sublayer_roundtrip"] == {"flags": 1, "weight": 0xFFFE}
    assert selftest["sublayer_candidate_0xfffc_roundtrip"] == {"flags": 1, "weight": 0xFFFC}
    assert selftest["value_size"] == 16
    assert selftest["filter_size"] == 200
    assert selftest["weight_offset"] == 96
    assert selftest["effective_weight_offset"] == 184

    for weight_arg in ("65532", "0xFFFC"):
        cand_res = subprocess.run(
            [
                str(enforcer),
                "--describe-plan-v1",
                "--codex-sid",
                codex_sid,
                "--broker-port",
                "49871",
                "--owner-sid",
                "S-1-5-21-1-2-3-1000",
                "--sublayer-weight",
                weight_arg,
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert cand_res.returncode == 0, cand_res.stderr
        cand_plan = json.loads(cand_res.stdout)
        assert cand_plan["sublayer_weight"] == 0xFFFC
        assert cand_plan["sublayer_weight_hex"] == "0xfffc"
        assert cand_plan["reviewed_weight_min"] == 0xFF00
        assert cand_plan["reviewed_weight_max"] == 0xFFFE

    for bad_weight in ("65535", "0xFFFF", "65279", "0"):
        bad_res = subprocess.run(
            [
                str(enforcer),
                "--describe-plan-v1",
                "--codex-sid",
                codex_sid,
                "--broker-port",
                "49871",
                "--owner-sid",
                "S-1-5-21-1-2-3-1000",
                "--sublayer-weight",
                bad_weight,
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert bad_res.returncode != 0
        assert "INVALID_SUBLAYER_WEIGHT" in bad_res.stderr

    pf_res = subprocess.run(
        [str(enforcer), "--preflight-v1", "--sublayer-weight", "65532"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert pf_res.returncode != 0
    assert "ADMINISTRATOR_REQUIRED" in pf_res.stderr

    insp_res = subprocess.run(
        [str(enforcer), "--inspect-state-v1", "--broker-port", "49871"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert insp_res.returncode == 0, insp_res.stderr
    state = json.loads(insp_res.stdout)
    assert isinstance(state["codex_provider_present"], bool)
    assert isinstance(state["codex_sublayer_present"], bool)
    assert isinstance(state["codex_filter_count"], int)

    script_path = REPO_ROOT / "scripts" / "Commission-CodexIsolation.ps1"
    ast_cmd = (
        "$err = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{script_path}', [ref]$null, [ref]$err); "
        "if ($err.Count -gt 0) { $err | ForEach-Object { $_.Message }; exit 1 }"
    )
    ast_res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ast_cmd],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert ast_res.returncode == 0, ast_res.stdout + ast_res.stderr

    ps_res = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-Mode",
            "Plan",
            "-SublayerWeight",
            "65532",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert ps_res.returncode == 0, ps_res.stderr
    assert "AI.Assistant.Codex" in ps_res.stdout
    assert "-Mode Preflight" in ps_res.stdout
    assert "-SublayerWeight 65532" in ps_res.stdout
    assert "0xfffc" in ps_res.stdout


# ---------------------------------------------------------------------------
# 12. Section 5 token estimator edge cases & runtime re-attestation fail-closed
# ---------------------------------------------------------------------------


def test_codex_token_estimator_edge_cases_and_multiturn_growth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tiktoken

    from ai_assistant.coding.broker import estimate_codex_openai_input_tokens

    encs = [tiktoken.get_encoding(n) for n in ("o200k_base", "o200k_harmony", "cl100k_base")]
    cases = {
        "unicode_mixed": {
            "model": "gpt-6-luna",
            "input": "中文テスト العربية 🚀 café naïve " * 80,
        },
        "json_escaped": {
            "model": "gpt-6-luna",
            "input": 'line\\n"quoted"\\t\u001b[31mred\u001b[0m\\n' * 200,
        },
        "high_entropy_hex": {
            "model": "gpt-6-luna",
            "input": "a7f3c91d0e8b4625" * 400,
        },
        "base64_like": {
            "model": "gpt-6-luna",
            "input": "QmFzZTY0UGF5bG9hZEZvclRva2VuQm91bmRDaGVjazAxMjM0NTY3ODk=" * 120,
        },
        "multiturn_turn4_growth": {
            "model": "gpt-6-luna",
            "input": [
                {"role": "developer", "content": "System & tool schema. " * 1400},
                {"role": "user", "content": "Fix pricing_calc.py divisor from // 10 to // 100."},
                {"role": "assistant", "content": "apply_patch pricing_calc.py\n" * 15},
                {"role": "tool", "content": "Success. Updated pricing_calc.py\nRan 3 tests OK."},
                {"role": "assistant", "content": "Verified unittest exit 0.\n" * 10},
            ],
        },
    }
    for name, payload in cases.items():
        text = json.dumps(payload, ensure_ascii=False)
        raw = text.encode("utf-8")
        est = estimate_codex_openai_input_tokens(
            raw,
            text,
            framing_tokens=256,
            fallback_tokens_per_wire_byte=1,
        )
        raw_max = max(len(e.encode(text, disallowed_special=())) for e in encs)
        assert est >= raw_max + 256, f"{name}: est={est} < raw_max+framing={raw_max + 256}"
        assert est >= (len(raw) // 3) + 256, f"{name}: failed byte floor"
        if name == "multiturn_turn4_growth":
            assert est <= 24_576, f"turn4 unexpectedly exceeded 24,576: {est}"

    # Text that cannot be encoded counts at least one token per byte.
    def _boom(_text: str) -> int:
        raise RuntimeError("cannot encode")

    monkeypatch.setattr("ai_assistant.coding.broker.count_tokens", _boom)
    sample = '{"model":"gpt-6-luna","input":"hi"}'
    fallback = estimate_codex_openai_input_tokens(
        sample.encode("utf-8"),
        sample,
        framing_tokens=256,
        fallback_tokens_per_wire_byte=1,
    )
    assert fallback == 256 + len(sample.encode("utf-8"))


@pytest.mark.skipif(
    os.name != "nt" or not _PINNED_CODEX_EXE.is_file(),
    reason="Pinned project-local codex.exe not installed on this host",
)
def test_codex_runtime_attestation_deterministic_states(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    from hashlib import file_digest

    from pydantic import ValidationError

    from ai_assistant.coding.codex_sandbox import (
        CODEX_WFP_DEFAULT_SUBLAYER_WEIGHT,
        CodexWfpHostPolicy,
        derive_codex_appcontainer_sid,
        verify_codex_runtime_attestation,
    )

    enforcer = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    if not enforcer.is_file():
        pytest.skip("CodexPolicyEnforcer.exe not built yet")
    with enforcer.open("rb") as fh:
        enforcer_sha = file_digest(fh, "sha256").hexdigest()
    sid = derive_codex_appcontainer_sid()

    mock_reply = {
        "returncode": 0,
        "stdout": json.dumps(
            {
                "verified": True,
                "policy_digest": "a" * 64,
                "sublayer_weight": 0xFFFC,
                "filter_count": 7,
                "clear_action_right": False,
                "external_preempting_permits": 0,
                "phase2_provider_present": False,
                "phase2_sublayer_present": False,
            }
        ),
        "stderr": "",
    }

    def _fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=[],
            returncode=int(mock_reply["returncode"]),
            stdout=str(mock_reply["stdout"]),
            stderr=str(mock_reply["stderr"]),
        )

    monkeypatch.setattr("ai_assistant.coding.codex_sandbox.subprocess.run", _fake_run)

    # Reject out-of-range weights (including 0xFFFF reserved for Phase 2).
    with pytest.raises(ValidationError):
        CodexWfpHostPolicy(
            schema_version=1,
            approved_sublayer_weight=0xFFFF,
            broker_port=49871,
            appcontainer_sid=sid,
            enforcer_sha256=enforcer_sha,
            policy_digest="a" * 64,
            installed_at="2026-12-22T00:00:00Z",
        )

    policy_file = tmp_path / "codex-wfp-host-policy.json"
    policy_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "approved_sublayer_weight": 0xFFFC,
                "broker_port": 49871,
                "appcontainer_sid": sid,
                "enforcer_sha256": enforcer_sha,
                "policy_digest": "a" * 64,
                "installed_at": "2026-12-22T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    # 1. Commissioned state: all fields match -> eligible=True.
    att_ok = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=policy_file,
    )
    assert att_ok.eligible is True
    assert att_ok.wfp_verified is True
    assert att_ok.wfp_sublayer_weight == 0xFFFC
    assert att_ok.wfp_policy_digest == "a" * 64
    assert att_ok.blockers == ()

    # 2. Uncommissioned state: enforcer reports policy missing -> fail closed.
    mock_reply.update(returncode=1, stdout="", stderr="WFP_POLICY_MISSING")
    att_uncomm = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=policy_file,
    )
    assert att_uncomm.eligible is False
    assert att_uncomm.wfp_verified is False
    assert any("WFP_POLICY_UNVERIFIED" in b for b in att_uncomm.blockers)

    # 3. Missing host policy: falls back to default weight (0xFFFE) and fails closed if unverified.
    missing_policy = tmp_path / "does-not-exist.json"
    att_missing = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=missing_policy,
    )
    assert att_missing.eligible is False
    assert att_missing.expected_sublayer_weight == CODEX_WFP_DEFAULT_SUBLAYER_WEIGHT
    assert att_missing.wfp_policy_digest_expected is None
    assert any("WFP_POLICY_UNVERIFIED" in b for b in att_missing.blockers)

    # Restore verified enforcer response for mismatch/drift scenarios.
    mock_reply.update(
        returncode=0,
        stdout=json.dumps(
            {
                "verified": True,
                "policy_digest": "a" * 64,
                "sublayer_weight": 0xFFFC,
                "filter_count": 7,
                "clear_action_right": False,
                "external_preempting_permits": 0,
                "phase2_provider_present": False,
                "phase2_sublayer_present": False,
            }
        ),
        stderr="",
    )

    # 4. Incorrect codex.exe SHA-256 -> CODEX_EXE_SHA256_MISMATCH.
    att_exe_drift = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        expected_codex_sha256="0" * 64,
        host_policy_path=policy_file,
    )
    assert att_exe_drift.eligible is False
    assert "CODEX_EXE_SHA256_MISMATCH" in att_exe_drift.blockers

    # 5. Mismatched policy digest -> WFP_POLICY_DIGEST_MISMATCH.
    policy_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "approved_sublayer_weight": 0xFFFC,
                "broker_port": 49871,
                "appcontainer_sid": sid,
                "enforcer_sha256": enforcer_sha,
                "policy_digest": "b" * 64,
                "installed_at": "2026-12-22T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    att_digest_mismatch = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=policy_file,
    )
    assert att_digest_mismatch.eligible is False
    assert att_digest_mismatch.wfp_policy_digest_expected == "b" * 64
    assert "WFP_POLICY_DIGEST_MISMATCH" in att_digest_mismatch.blockers

    # 6. Explicit weight override conflicting with host-approved policy.
    att_conflict = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        expected_sublayer_weight=0xFFFE,
        host_policy_path=policy_file,
    )
    assert att_conflict.eligible is False
    assert "WFP_HOST_POLICY_WEIGHT_CONFLICT" in att_conflict.blockers

    # 7. Enforcer SHA-256 drift against pinned host policy.
    policy_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "approved_sublayer_weight": 0xFFFC,
                "broker_port": 49871,
                "appcontainer_sid": sid,
                "enforcer_sha256": "0" * 64,
                "policy_digest": "a" * 64,
                "installed_at": "2026-12-22T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    att_enf = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=policy_file,
    )
    assert att_enf.eligible is False
    assert "WFP_ENFORCER_SHA256_MISMATCH" in att_enf.blockers

    # 8. Corrupt host policy JSON cleanly fails closed.
    policy_file.write_text("{not-json", encoding="utf-8")
    att_bad = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        host_policy_path=policy_file,
    )
    assert att_bad.eligible is False
    assert any("WFP_HOST_POLICY_INVALID" in b for b in att_bad.blockers)

    # 9. External preempting permits or clear_action_right=True fail closed.
    policy_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "approved_sublayer_weight": 0xFFFC,
                "broker_port": 49871,
                "appcontainer_sid": sid,
                "enforcer_sha256": enforcer_sha,
                "policy_digest": "a" * 64,
                "installed_at": "2026-12-22T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    for bad_field, bad_val in (("clear_action_right", True), ("external_preempting_permits", 1)):
        mock_reply["stdout"] = json.dumps(
            {
                "verified": True,
                "policy_digest": "a" * 64,
                "sublayer_weight": 0xFFFC,
                "filter_count": 7,
                "clear_action_right": bad_val if bad_field == "clear_action_right" else False,
                "external_preempting_permits": (
                    bad_val if bad_field == "external_preempting_permits" else 0
                ),
                "phase2_provider_present": False,
                "phase2_sublayer_present": False,
            }
        )
        att_preempt = verify_codex_runtime_attestation(
            repo_root=REPO_ROOT,
            codex_exe=_PINNED_CODEX_EXE,
            enforcer_exe=enforcer,
            broker_port=49871,
            host_policy_path=policy_file,
        )
        assert att_preempt.eligible is False
        assert "WFP_POLICY_DRIFT" in att_preempt.blockers


@pytest.mark.skipif(
    os.name != "nt" or not _PINNED_CODEX_EXE.is_file(),
    reason="Pinned project-local codex.exe not installed on this host",
)
def test_codex_runtime_attestation_live_host_os() -> None:
    """Verify actual OS attestation state (commissioned or uncommissioned) without mocking."""
    from ai_assistant.coding.codex_sandbox import (
        CODEX_WFP_HOST_POLICY_FILENAME,
        INTERNET_CLIENT_SID,
        verify_codex_runtime_attestation,
    )

    enforcer = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    if not enforcer.is_file():
        pytest.skip("CodexPolicyEnforcer.exe not built yet")

    att = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
    )
    assert att.appcontainer_sid is not None
    assert INTERNET_CLIENT_SID not in att.capability_sids
    host_policy_file = REPO_ROOT / "data" / CODEX_WFP_HOST_POLICY_FILENAME
    if host_policy_file.is_file():
        assert att.eligible is True
        assert att.wfp_verified is True
        assert att.wfp_sublayer_weight == att.expected_sublayer_weight
        assert att.wfp_policy_digest == att.wfp_policy_digest_expected
        assert att.clear_action_right is False
        assert att.external_preempting_permits == 0
        assert att.blockers == ()
    else:
        assert att.eligible is False
        assert att.wfp_verified is False

    # Real hash-drift rejection must always fire regardless of WFP state.
    att_drift = verify_codex_runtime_attestation(
        repo_root=REPO_ROOT,
        codex_exe=_PINNED_CODEX_EXE,
        enforcer_exe=enforcer,
        broker_port=49871,
        expected_codex_sha256="0" * 64,
    )
    assert att_drift.eligible is False
    assert "CODEX_EXE_SHA256_MISMATCH" in att_drift.blockers


@pytest.mark.skipif(os.name != "nt", reason="Windows SDK ABI probe only")
def test_codex_policy_enforcer_windows_sdk_abi_parity(tmp_path: Path) -> None:
    import subprocess

    enforcer = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    probe_c = REPO_ROOT / "native" / "codex-policy-enforcer" / "abi_probe.c"
    vcvars = Path(
        r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
    )
    if not enforcer.is_file() or not probe_c.is_file() or not vcvars.is_file():
        pytest.skip("MSVC/Windows SDK ABI probe prerequisites not available")

    probe_exe = tmp_path / "abi_probe.exe"
    probe_obj = tmp_path / "abi_probe.obj"
    build_bat = tmp_path / "build_abi_probe.cmd"
    build_bat.write_text(
        "@echo off\n"
        f'call "{vcvars}" >nul || exit /b %errorlevel%\n'
        f'cl.exe /nologo /std:c11 "{probe_c}" /Fe:"{probe_exe}" /Fo:"{probe_obj}"\n',
        encoding="utf-8",
    )
    comp = subprocess.run(
        ["cmd.exe", "/d", "/c", str(build_bat)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert comp.returncode == 0, comp.stdout + comp.stderr

    c_res = subprocess.run(
        [str(probe_exe)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert c_res.returncode == 0, c_res.stderr
    c_abi = json.loads(c_res.stdout)

    cs_res = subprocess.run(
        [str(enforcer), "--selftest-marshaling-v1"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert cs_res.returncode == 0, cs_res.stderr
    cs_abi = json.loads(cs_res.stdout)
    assert cs_abi["passed"] is True
    assert cs_abi["sublayer_flags_type"] == "UINT32"
    assert cs_abi["sublayer_roundtrip"] == {"flags": 1, "weight": 0xFFFE}
    assert cs_abi["block_weight"] == 100
    assert cs_abi["permit_weight"] == 200
    assert cs_abi["dynamic_probe_weight"] == 210

    assert set(cs_abi["structs"].keys()) == set(c_abi["structs"].keys())
    for sname, c_info in c_abi["structs"].items():
        cs_info = cs_abi["structs"][sname]
        assert cs_info["blittable"] is True, f"{sname} is not blittable"
        assert cs_info["sizeof"] == c_info["sizeof"], (
            f"{sname} sizeof mismatch: cs={cs_info['sizeof']} c={c_info['sizeof']}"
        )
        for fname, cs_off in cs_info["fields"].items():
            assert fname in c_info["fields"], f"{sname}.{fname} missing in C probe"
            c_off = c_info["fields"][fname]["offset"]
            assert cs_off == c_off, f"{sname}.{fname} offset mismatch: cs={cs_off} c={c_off}"

    assert c_abi["structs"]["FWPM_SUBLAYER0"]["fields"]["flags"] == {"offset": 32, "size": 4}
    assert c_abi["structs"]["FWPM_SUBLAYER0"]["fields"]["weight"] == {"offset": 64, "size": 2}
    assert cs_abi["constants"] == c_abi["constants"]
    assert cs_abi["constants"]["FWPM_GENERIC_READ"] == 0x000201D4
    assert cs_abi["constants"]["FWPM_GENERIC_ALL"] == 0x000F07FF
    assert cs_abi["guids"] == c_abi["guids"]


def test_codex_api_broker_settles_sse_incomplete_and_reasoning_tokens() -> None:
    db = Database()
    try:
        task, rate = _seed_rate_and_task(db)
        sse_body = (
            "event: response.incomplete\n"
            + "data: "
            + json.dumps(
                {
                    "type": "response.incomplete",
                    "response": {
                        "id": "resp_inc_1",
                        "status": "incomplete",
                        "incomplete_details": {"reason": "max_output_tokens"},
                        "usage": {
                            "input_tokens": 500,
                            "input_tokens_details": {"cached_tokens": 100},
                            "output_tokens": 1024,
                            "output_tokens_details": {"reasoning_tokens": 700},
                            "total_tokens": 1524,
                        },
                    },
                }
            )
            + "\n\n"
        )

        def _handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "x-request-id": "req_inc_1"},
                content=sse_body.encode("utf-8"),
            )

        policy = CodexBrokerPolicy(
            task_id=task.id,
            profile_id=rate.id,
            model="gpt-6-luna",
            max_requests=2,
            max_input_tokens=4096,
            max_output_tokens=1024,
            spend_cap_micro_usd=DEFAULT_MAX_SPEND_CAP_MICRO_USD,
            deadline=NOW + timedelta(minutes=5),
            allow_live_upstream=False,
        )
        with CodexApiBroker(
            db,
            policy,
            _TEST_TARIFF,
            clock=lambda: NOW,
            api_key_provider=lambda: "sk-test-incomplete-000000000000000000",
            upstream_transport=httpx.MockTransport(_handler),
        ) as broker:
            with httpx.Client(trust_env=False) as client:
                resp = client.post(
                    f"{broker.base_url}/responses",
                    json={"model": "gpt-6-luna", "input": "hi", "stream": True},
                    headers={"Authorization": f"Bearer {broker.ephemeral_token}"},
                )
            assert resp.status_code == 200
            tel = broker.telemetry()
            assert tel.uncertain_holds == 0
            assert tel.incomplete_responses == 1
            assert tel.requests_forwarded == 1
            assert tel.input_tokens == 500
            assert tel.cached_input_tokens == 100
            assert tel.output_tokens == 1024
            assert tel.settled_micro_usd > 0

        bal = db.read(lambda c: LedgerRecords(c).balance("2026-12"))
        assert bal.held == 0
        assert bal.settled == tel.settled_micro_usd
        row = db.read(
            lambda c: c.execute(
                "SELECT input_tokens, cached_input_tokens, output_tokens, reasoning_output_tokens "
                "FROM model_usage"
            ).fetchone()
        )
        assert row is not None
        assert tuple(row) == (500, 100, 1024, 700)
    finally:
        db.close()
