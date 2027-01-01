"""End-to-end integration and security tests for the P3-04C 7-stage coding workflow."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_assistant.api.app import create_app
from ai_assistant.coding.codex_sandbox import (
    CODEX_PINNED_EXE_SHA256,
    CodexRuntimeAttestation,
    derive_codex_appcontainer_sid,
)
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords

REPO_ROOT = Path(__file__).resolve().parents[2]
PINNED_CODEX_EXE = REPO_ROOT / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"
ENFORCER_EXE = REPO_ROOT / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
OWNER_TOKEN = secrets.token_urlsafe(32)
BASE = "http://127.0.0.1:8000"
NATIVE = {"Authorization": f"Bearer {OWNER_TOKEN}"}

_BUGGY_MODULE = '''"""Synthetic pricing utility."""


def apply_discount_cents(price_cents: int, discount_pct: int) -> int:
    if price_cents < 0:
        raise ValueError("price_cents must be non-negative")
    if not 0 <= discount_pct <= 100:
        raise ValueError("discount_pct must be between 0 and 100")
    discount = (price_cents * discount_pct) // 10
    return max(0, price_cents - discount)
'''

_TEST_MODULE = """import unittest

from pricing_calc import apply_discount_cents


class TestPricingCalc(unittest.TestCase):
    def test_fifteen_percent_discount(self) -> None:
        self.assertEqual(apply_discount_cents(1000, 15), 850)

    def test_zero_and_full_discount(self) -> None:
        self.assertEqual(apply_discount_cents(500, 0), 500)
        self.assertEqual(apply_discount_cents(500, 100), 0)

    def test_negative_rejected(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount_cents(-1, 10)


if __name__ == "__main__":
    unittest.main()
"""


def _settings() -> Settings:
    return Settings(
        app_env="test",
        local_api_token=OWNER_TOKEN,
        database_url="sqlite:///:memory:",
        default_model_provider="mock",
        ui_frontend="angular",
        enable_live_chat=False,
        enable_live_providers=False,
        enable_local_inference=False,
    )


def _make_demo_workspace(base: Path) -> Path:
    ws_root = base / "workspace"
    demo = ws_root / "demo-pricing"
    demo.mkdir(parents=True)
    (demo / "pricing_calc.py").write_text(_BUGGY_MODULE, encoding="utf-8")
    (demo / "test_pricing_calc.py").write_text(_TEST_MODULE, encoding="utf-8")
    git_dir = demo / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("[core]\nbare = false\n", encoding="utf-8")
    return ws_root


def _sse_response(
    events: list[dict[str, Any]],
    *,
    req_id: str = "req_sim",
) -> httpx.Response:
    chunks = [f"event: {evt['type']}\ndata: {json.dumps(evt)}\n\n" for evt in events]
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream", "x-request-id": req_id},
        content="".join(chunks).encode("utf-8"),
    )


def _make_patching_transport() -> httpx.MockTransport:
    turn = [0]

    def _handler(_req: httpx.Request) -> httpx.Response:
        turn[0] += 1
        if turn[0] == 1:
            patch = (
                "*** Begin Patch\n"
                "*** Update File: pricing_calc.py\n"
                "@@\n"
                "-    discount = (price_cents * discount_pct) // 10\n"
                "+    discount = (price_cents * discount_pct) // 100\n"
                "*** End Patch\n"
            )
            call_item = {
                "type": "custom_tool_call",
                "id": "ct_1",
                "call_id": "call_patch_1",
                "name": "apply_patch",
                "input": patch,
                "status": "completed",
            }
            return _sse_response(
                [
                    {"type": "response.output_item.done", "item": call_item},
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_sim_1",
                            "status": "completed",
                            "output": [call_item],
                            "usage": {
                                "input_tokens": 1200,
                                "output_tokens": 60,
                                "total_tokens": 1260,
                            },
                        },
                    },
                ],
                req_id="req_sim_1",
            )
        msg_item = {
            "type": "message",
            "id": "msg_done",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "Fixed pricing_calc.py."}],
        }
        return _sse_response(
            [
                {"type": "response.output_item.done", "item": msg_item},
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_sim_2",
                        "status": "completed",
                        "output": [msg_item],
                        "usage": {
                            "input_tokens": 1300,
                            "input_tokens_details": {"cached_tokens": 1100},
                            "output_tokens": 25,
                            "output_tokens_details": {"reasoning_tokens": 5},
                            "total_tokens": 1325,
                        },
                    },
                },
            ],
            req_id="req_sim_2",
        )

    return httpx.MockTransport(_handler)


def _make_incomplete_transport() -> httpx.MockTransport:
    def _handler(_req: httpx.Request) -> httpx.Response:
        msg_item = {
            "type": "message",
            "id": "msg_inc",
            "role": "assistant",
            "status": "incomplete",
            "content": [{"type": "output_text", "text": "Truncated output."}],
        }
        return _sse_response(
            [
                {"type": "response.output_item.done", "item": msg_item},
                {
                    "type": "response.incomplete",
                    "response": {
                        "id": "resp_inc_1",
                        "status": "incomplete",
                        "incomplete_details": {"reason": "max_output_tokens"},
                        "output": [msg_item],
                        "usage": {
                            "input_tokens": 900,
                            "output_tokens": 1024,
                            "total_tokens": 1924,
                        },
                    },
                },
            ],
            req_id="req_inc_1",
        )

    return httpx.MockTransport(_handler)


def _poll_until_terminal(
    client: TestClient, task_id: str, timeout_s: float = 40.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        res = client.get(f"/api/v1/coding/tasks/{task_id}", headers=NATIVE)
        assert res.status_code == 200
        body = res.json()
        if body["status"] != "running":
            return dict(body)
        time.sleep(0.15)
    raise AssertionError(f"Coding task {task_id} stayed in running state past {timeout_s}s.")


def _mock_attestation(
    *,
    eligible: bool = True,
    digest: str = "a" * 64,
    weight: int = 65532,
) -> Callable[..., CodexRuntimeAttestation]:
    sid = derive_codex_appcontainer_sid() if os.name == "nt" else "S-1-15-2-1"

    def _fn(**_kwargs: object) -> CodexRuntimeAttestation:
        return CodexRuntimeAttestation(
            executable_path=str(PINNED_CODEX_EXE),
            executable_sha256=CODEX_PINNED_EXE_SHA256,
            appcontainer_profile="AI.Assistant.Codex",
            appcontainer_sid=sid,
            capability_sids=(),
            broker_endpoint="http://127.0.0.1:49871/v1",
            wfp_verified=eligible,
            wfp_policy_digest=digest if eligible else None,
            wfp_policy_digest_expected=digest,
            wfp_enforcer_sha256="f" * 64,
            wfp_sublayer_weight=weight if eligible else None,
            expected_sublayer_weight=weight,
            wfp_filter_count=7 if eligible else 0,
            clear_action_right=False,
            external_preempting_permits=0,
            phase2_provider_present=False,
            phase2_sublayer_present=False,
            attested_at=datetime.now(UTC).isoformat(),
            eligible=eligible,
            blockers=() if eligible else ("WFP_POLICY_UNVERIFIED",),
        )

    return _fn


def _skip_unless_live_codex_wfp() -> None:
    if os.name != "nt" or not PINNED_CODEX_EXE.is_file() or not ENFORCER_EXE.is_file():
        pytest.skip("Pinned Codex CLI or enforcer missing on this host")
    if not (REPO_ROOT / "data" / "codex-wfp-host-policy.json").is_file():
        pytest.skip("Live WFP host policy not commissioned on this host")


def test_p304c_real_codex_seven_stage_workflow_apply_and_rollback(tmp_path: Path) -> None:
    _skip_unless_live_codex_wfp()
    ws_root = _make_demo_workspace(tmp_path)
    orig_file = ws_root / "demo-pricing" / "pricing_calc.py"
    orig_text = orig_file.read_text(encoding="utf-8")

    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                workspace_root=ws_root,
                codex_upstream_transport=_make_patching_transport(),
            ),
            base_url=BASE,
        ) as client,
    ):
        # Stage 1: Discovery reports Codex available & gemini_cli strictly blocked.
        agents_res = client.get("/api/v1/coding/agents", headers=NATIVE)
        assert agents_res.status_code == 200
        agents_body = agents_res.json()
        assert agents_body["real_execution_permitted"] is True
        by_id = {a["agent_id"]: a for a in agents_body["agents"]}
        assert by_id["codex"]["execution_permitted"] is True
        assert by_id["codex"]["capability_state"] == "available"
        assert by_id["gemini_cli"]["execution_permitted"] is False
        ws_id = agents_body["workspaces"][0]["workspace_id"]

        # Unqualified agent & unknown workspace denied.
        assert (
            client.post(
                "/api/v1/coding/tasks",
                headers=NATIVE,
                json={
                    "agent_id": "gemini_cli",
                    "workspace_id": ws_id,
                    "goal": "edit",
                    "target_paths": ["pricing_calc.py"],
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/coding/tasks",
                headers=NATIVE,
                json={
                    "agent_id": "codex",
                    "workspace_id": "deadbeefdeadbeef",
                    "goal": "edit",
                    "target_paths": ["pricing_calc.py"],
                },
            ).status_code
            == 403
        )

        # Stage 2: Create R3 proposal (original workspace untouched!).
        create_res = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Fix discount divisor bug in pricing_calc.py",
                "target_paths": ["pricing_calc.py"],
                "verification_profile": "unittest",
                "requested_spend_cap_micro_usd": 50_000,
            },
        )
        assert create_res.status_code == 201
        task = create_res.json()
        task_id = task["task_id"]
        exec_app = task["execution_approval"]
        assert task["status"] == "awaiting_execution_approval"
        assert exec_app["status"] == "PENDING"
        assert orig_file.read_text(encoding="utf-8") == orig_text

        # Stage 3 & 4: Approve single-use R3 execution.
        app_res = client.post(
            f"/api/v1/coding/tasks/{task_id}/approve",
            headers=NATIVE,
            json={
                "approval_id": exec_app["approval_id"],
                "fingerprint": exec_app["fingerprint"],
                "decision": "approve",
            },
        )
        assert app_res.status_code == 202

        # Replay of execution approval MUST be denied!
        replay_res = client.post(
            f"/api/v1/coding/tasks/{task_id}/approve",
            headers=NATIVE,
            json={
                "approval_id": exec_app["approval_id"],
                "fingerprint": exec_app["fingerprint"],
                "decision": "approve",
            },
        )
        assert replay_res.status_code == 409
        assert replay_res.json()["error"]["code"] == "APPROVAL_REPLAY_DENIED"

        # Stage 5 & 6: Wait for isolated Codex run + independent verification.
        done = _poll_until_terminal(client, task_id)
        assert done["status"] == "ready_for_review", (
            done.get("error_code"),
            done.get("error_message"),
            done.get("verification"),
        )
        assert done["verification"]["passed"] is True
        assert done["verification"]["test_exit_code"] == 0
        assert done["verification"]["git_config_unchanged"] is True
        assert done["telemetry"]["requests_forwarded"] == 2
        assert done["telemetry"]["incomplete_responses"] == 0
        assert done["telemetry"]["uncertain_holds"] == 0
        assert done["telemetry"]["settled_micro_usd"] > 0
        assert [c["path"] for c in done["proposed_changes"]] == ["pricing_calc.py"]
        # Original file still untouched prior to Stage 7 explicit apply!
        assert orig_file.read_text(encoding="utf-8") == orig_text

        # SSE stream replays progress frames cleanly.
        sse_res = client.get(f"/api/v1/coding/tasks/{task_id}/events", headers=NATIVE)
        assert sse_res.status_code == 200
        assert "event: coding_progress" in sse_res.text
        assert "ready_for_review" in sse_res.text

        # Stage 7: Explicit apply with separate R3 approval + backup.
        apply_app = done["apply_approval"]
        assert apply_app is not None
        assert apply_app["status"] == "PENDING"
        apply_res = client.post(
            f"/api/v1/coding/tasks/{task_id}/apply",
            headers=NATIVE,
            json={
                "approval_id": apply_app["approval_id"],
                "fingerprint": apply_app["fingerprint"],
                "decision": "apply",
            },
        )
        assert apply_res.status_code == 200
        applied = apply_res.json()
        assert applied["status"] == "applied"
        assert applied["can_rollback"] is True
        assert "// 100" in orig_file.read_text(encoding="utf-8")

        # Replay of apply approval MUST be denied!
        apply_replay = client.post(
            f"/api/v1/coding/tasks/{task_id}/apply",
            headers=NATIVE,
            json={
                "approval_id": apply_app["approval_id"],
                "fingerprint": apply_app["fingerprint"],
                "decision": "apply",
            },
        )
        assert apply_replay.status_code == 409

        # Explicit rollback restores exact original file!
        rb_res = client.post(f"/api/v1/coding/tasks/{task_id}/rollback", headers=NATIVE, json={})
        assert rb_res.status_code == 200
        assert rb_res.json()["status"] == "rolled_back"
        assert orig_file.read_text(encoding="utf-8") == orig_text


def test_p304c_incomplete_provider_response_refused_as_success(tmp_path: Path) -> None:
    _skip_unless_live_codex_wfp()
    ws_root = _make_demo_workspace(tmp_path)

    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                workspace_root=ws_root,
                codex_upstream_transport=_make_incomplete_transport(),
            ),
            base_url=BASE,
        ) as client,
    ):
        ws_id = client.get("/api/v1/coding/agents", headers=NATIVE).json()["workspaces"][0][
            "workspace_id"
        ]
        task = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Fix discount divisor bug",
                "target_paths": ["pricing_calc.py"],
                "verification_profile": "unittest",
            },
        ).json()
        exec_app = task["execution_approval"]
        client.post(
            f"/api/v1/coding/tasks/{task['task_id']}/approve",
            headers=NATIVE,
            json={
                "approval_id": exec_app["approval_id"],
                "fingerprint": exec_app["fingerprint"],
                "decision": "approve",
            },
        )
        done = _poll_until_terminal(client, task["task_id"])
        assert done["status"] == "failed"
        assert done["telemetry"]["incomplete_responses"] == 1
        assert done["verification"]["passed"] is False
        assert "PROVIDER_RESPONSE_INCOMPLETE" in done["verification"]["failure_reasons"]
        assert done["apply_approval"] is None


def test_p304c_stale_patch_and_rollback_conflicts(tmp_path: Path) -> None:
    _skip_unless_live_codex_wfp()
    ws_root = _make_demo_workspace(tmp_path)
    orig_file = ws_root / "demo-pricing" / "pricing_calc.py"

    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                workspace_root=ws_root,
                codex_upstream_transport=_make_patching_transport(),
            ),
            base_url=BASE,
        ) as client,
    ):
        ws_id = client.get("/api/v1/coding/agents", headers=NATIVE).json()["workspaces"][0][
            "workspace_id"
        ]
        task = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Fix divisor bug",
                "target_paths": ["pricing_calc.py"],
                "verification_profile": "unittest",
            },
        ).json()
        exec_app = task["execution_approval"]
        client.post(
            f"/api/v1/coding/tasks/{task['task_id']}/approve",
            headers=NATIVE,
            json={
                "approval_id": exec_app["approval_id"],
                "fingerprint": exec_app["fingerprint"],
                "decision": "approve",
            },
        )
        done = _poll_until_terminal(client, task["task_id"])
        assert done["status"] == "ready_for_review"

        # Modify original file out-of-band before apply -> STALE_PATCH_CONFLICT!
        saved_orig = orig_file.read_text(encoding="utf-8")
        orig_file.write_text(saved_orig + "\n# external edit\n", encoding="utf-8")
        apply_app = done["apply_approval"]
        stale = client.post(
            f"/api/v1/coding/tasks/{task['task_id']}/apply",
            headers=NATIVE,
            json={
                "approval_id": apply_app["approval_id"],
                "fingerprint": apply_app["fingerprint"],
                "decision": "apply",
            },
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "STALE_PATCH_CONFLICT"

        # Restore original -> apply succeeds -> modify post-apply -> ROLLBACK_CONFLICT!
        orig_file.write_text(saved_orig, encoding="utf-8")
        ok = client.post(
            f"/api/v1/coding/tasks/{task['task_id']}/apply",
            headers=NATIVE,
            json={
                "approval_id": apply_app["approval_id"],
                "fingerprint": apply_app["fingerprint"],
                "decision": "apply",
            },
        )
        assert ok.status_code == 200
        orig_file.write_text(
            orig_file.read_text(encoding="utf-8") + "\n# user edit\n", encoding="utf-8"
        )
        rb_conflict = client.post(
            f"/api/v1/coding/tasks/{task['task_id']}/rollback", headers=NATIVE, json={}
        )
        assert rb_conflict.status_code == 409
        assert rb_conflict.json()["error"]["code"] == "ROLLBACK_CONFLICT"


def test_p304c_attestation_drift_cancel_and_emergency_stop(tmp_path: Path) -> None:
    ws_root = _make_demo_workspace(tmp_path)
    digest_state = ["a" * 64]

    def _drifting_att(**kw: object) -> CodexRuntimeAttestation:
        return _mock_attestation(eligible=True, digest=digest_state[0])(**kw)

    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                workspace_root=ws_root,
                codex_upstream_transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
                codex_attestation_fn=_drifting_att,
            ),
            base_url=BASE,
        ) as client,
    ):
        if not PINNED_CODEX_EXE.is_file() or not ENFORCER_EXE.is_file():
            pytest.skip("Codex binary or enforcer missing")
        ws_id = client.get("/api/v1/coding/agents", headers=NATIVE).json()["workspaces"][0][
            "workspace_id"
        ]
        # 1. Attestation drift between proposal and approval -> 409 ATTESTATION_DRIFT.
        task1 = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Fix divisor bug",
                "target_paths": ["pricing_calc.py"],
            },
        ).json()
        digest_state[0] = "b" * 64
        drift_res = client.post(
            f"/api/v1/coding/tasks/{task1['task_id']}/approve",
            headers=NATIVE,
            json={
                "approval_id": task1["execution_approval"]["approval_id"],
                "fingerprint": task1["execution_approval"]["fingerprint"],
                "decision": "approve",
            },
        )
        assert drift_res.status_code == 409
        assert drift_res.json()["error"]["code"] == "ATTESTATION_DRIFT"

        # 2. Cancel pending proposal revokes its approval cleanly.
        cancel_res = client.post(
            f"/api/v1/coding/tasks/{task1['task_id']}/cancel", headers=NATIVE, json={}
        )
        assert cancel_res.status_code == 202
        assert cancel_res.json()["status"] == "cancelled"
        assert cancel_res.json()["execution_approval"]["status"] == "REVOKED"

        # 3. Emergency Stop revokes pending coding proposal & blocks new creation (503 STOP_ACTIVE).
        task2 = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Another edit",
                "target_paths": ["pricing_calc.py"],
            },
        ).json()
        stop_res = client.post(
            "/api/v1/system/emergency-stop",
            headers=NATIVE,
            json={"action": "activate"},
        )
        assert stop_res.status_code == 200
        assert (
            client.get(f"/api/v1/coding/tasks/{task2['task_id']}", headers=NATIVE).json()["status"]
            == "cancelled"
        )
        blocked_res = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Should be blocked",
                "target_paths": ["pricing_calc.py"],
            },
        )
        assert blocked_res.status_code == 503
        assert blocked_res.json()["error"]["code"] == "STOP_ACTIVE"


def test_p304c_budget_exhaustion_denied(tmp_path: Path) -> None:
    from ai_assistant.llm.profiles import get_reviewed_profile
    from ai_assistant.storage.ledger import ReservationRequest, Usage

    if not PINNED_CODEX_EXE.is_file() or not ENFORCER_EXE.is_file():
        pytest.skip("Codex binary or enforcer missing")
    ws_root = _make_demo_workspace(tmp_path)
    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                workspace_root=ws_root,
                codex_upstream_transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
                codex_attestation_fn=_mock_attestation(eligible=True, digest="a" * 64),
            ),
            base_url=BASE,
        ) as client,
    ):
        ws_id = client.get("/api/v1/coding/agents", headers=NATIVE).json()["workspaces"][0][
            "workspace_id"
        ]
        seed = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Seed task for budget test",
                "target_paths": ["pricing_calc.py"],
            },
        ).json()
        now_dt = datetime.now(UTC)
        luna = get_reviewed_profile("openai-gpt-6-luna-standard-2026-12", now_dt)
        month = now_dt.strftime("%Y-%m")
        res_id = uuid4()

        def _consume_budget(conn: Any) -> None:
            led = LedgerRecords(conn)
            led.ensure_rate(luna.pricing.revision)
            led.reserve(
                ReservationRequest(
                    id=res_id,
                    task_id=UUID(seed["task_id"]),
                    profile_id=luna.pricing.revision.id,
                    maximum=26_990_000,
                    at=now_dt,
                    possible_months=(month,),
                )
            )
            led.record_sending(res_id, now_dt, possible_months=(month,))
            led.settle(
                Usage(
                    reservation_id=res_id,
                    month=month,
                    input_tokens=100,
                    output_tokens=100,
                    charge=26_990_000,
                    provenance_ref="test-budget-exhaustion",
                    settled_at=now_dt,
                )
            )

        db.write(_consume_budget)
        budget_res = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Over remaining budget",
                "target_paths": ["pricing_calc.py"],
                "requested_spend_cap_micro_usd": 50_000,
            },
        )
        assert budget_res.status_code == 402
        assert budget_res.json()["error"]["code"] == "BUDGET_DENIED"


def test_p304c_cancel_active_running_codex_execution(tmp_path: Path) -> None:
    import socket
    import threading

    _skip_unless_live_codex_wfp()
    ws_root = _make_demo_workspace(tmp_path)
    started_evt = threading.Event()
    release_evt = threading.Event()

    def _blocking_handler(_req: httpx.Request) -> httpx.Response:
        started_evt.set()
        release_evt.wait(timeout=15.0)
        return _sse_response(
            [
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_cancel_1",
                        "status": "completed",
                        "output": [],
                        "usage": {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105},
                    },
                }
            ],
            req_id="req_cancel_1",
        )

    try:
        with (
            Database.open() as db,
            TestClient(
                create_app(
                    _settings(),
                    db,
                    workspace_root=ws_root,
                    codex_upstream_transport=httpx.MockTransport(_blocking_handler),
                ),
                base_url=BASE,
            ) as client,
        ):
            ws_id = client.get("/api/v1/coding/agents", headers=NATIVE).json()["workspaces"][0][
                "workspace_id"
            ]
            task = client.post(
                "/api/v1/coding/tasks",
                headers=NATIVE,
                json={
                    "agent_id": "codex",
                    "workspace_id": ws_id,
                    "goal": "Fix divisor bug",
                    "target_paths": ["pricing_calc.py"],
                },
            ).json()
            task_id = task["task_id"]
            exec_app = task["execution_approval"]
            app_res = client.post(
                f"/api/v1/coding/tasks/{task_id}/approve",
                headers=NATIVE,
                json={
                    "approval_id": exec_app["approval_id"],
                    "fingerprint": exec_app["fingerprint"],
                    "decision": "approve",
                },
            )
            assert app_res.status_code == 202
            assert started_evt.wait(timeout=15.0), "Codex did not reach simulated broker."

            cancel_res = client.post(
                f"/api/v1/coding/tasks/{task_id}/cancel",
                headers=NATIVE,
                json={},
            )
            release_evt.set()
            assert cancel_res.status_code == 202
            body = cancel_res.json()
            assert body["status"] == "cancelled"
            if body.get("telemetry") is not None:
                assert body["telemetry"]["process_tree_quiesced"] is True

        # Broker port 49871 must be closed cleanly after cancellation.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", 49871))
        finally:
            sock.close()
    finally:
        release_evt.set()
