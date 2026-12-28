"""Bounded single-use R3 live Codex qualification runner for P3-04B.

Defaults to ``--dry-run`` (read-only preflight, zero network/API spend).
Requires explicit ``--execute-authorized-single-use-r3`` to run the single
owner-authorized qualification against the pinned ``gpt-6-luna`` profile inside
the enrolled ``AI.Assistant.Codex`` LPAC container with active WFP policy.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pydantic import SecretStr

from ai_assistant.coding.broker import (
    CODEX_COMMISSIONED_BROKER_PORT,
    CodexApiBroker,
    CodexBrokerPolicy,
)
from ai_assistant.coding.codex import (
    build_codex_exec_command,
    create_qualification_workspace,
    parse_codex_jsonl_stream,
)
from ai_assistant.coding.codex_sandbox import (
    CODEX_PINNED_EXE_SHA256,
    CodexLpacSandbox,
    lpac_minimal_env,
    verify_codex_runtime_attestation,
)
from ai_assistant.coding.verification import compute_proposed_changes, snapshot_workspace
from ai_assistant.config import read_trusted_dotenv, valid_live_api_key
from ai_assistant.domain.lifecycle import IntakeAdmission, TaskIntake
from ai_assistant.domain.tasks import TaskManager
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.profiles import get_reviewed_profile
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import LedgerRecords
from ai_assistant.storage.records import Approval, AuditEntry, Step
from ai_assistant.storage.repositories import TaskRecords, TaskRepository

PROFILE_KEY = "openai-gpt-6-luna-standard-2026-12"
UPSTREAM_URL = "https://api.openai.com/v1/responses"
EXPECTED_ENFORCER_SHA256 = "dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21"
EXPECTED_SUBLAYER_WEIGHT = 65532
MAX_REQUESTS = 4
MAX_INPUT_TOKENS = 24_576
MAX_OUTPUT_TOKENS = 1_024
DEADLINE_SECONDS = 60
SPEND_CAP_MICRO_USD = 50_000  # $0.05
EXPECTED_BOUND_PER_REQ = 6_912
SYSTEM_SID = "S-1-5-18"
DEVELOPER_INSTRUCTIONS_TOML = (
    'developer_instructions="Use shell=C:\\\\Windows\\\\System32\\\\cmd.exe for exec_command '
    "(Windows PowerShell is unavailable inside LPAC). Inspect pricing_calc.py, fix only "
    'pricing_calc.py using apply_patch, and do not run python or git."'
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_direct_luna_catalog(codex_exe: Path) -> dict[str, object]:
    proc = subprocess.run(
        [str(codex_exe), "debug", "models"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    payload = json.loads(proc.stdout)
    models = payload.get("models", [])
    luna_entry = next(
        (
            dict(item)
            for item in models
            if isinstance(item, dict) and item.get("slug") == "gpt-6-luna"
        ),
        None,
    )
    if luna_entry is None:
        raise RuntimeError("gpt-6-luna entry missing from Codex built-in model catalog.")
    luna_entry["tool_mode"] = "direct"
    return {"models": [luna_entry]}


def _preflight(repo_root: Path, now: datetime) -> tuple[dict[str, object], SecretStr]:
    codex_exe = repo_root / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"
    enforcer_exe = repo_root / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe"
    att = verify_codex_runtime_attestation(
        repo_root=repo_root,
        codex_exe=codex_exe,
        enforcer_exe=enforcer_exe,
        broker_port=CODEX_COMMISSIONED_BROKER_PORT,
        expected_codex_sha256=CODEX_PINNED_EXE_SHA256,
        expected_sublayer_weight=EXPECTED_SUBLAYER_WEIGHT,
    )
    if not att.eligible:
        raise RuntimeError(f"Runtime attestation ineligible: {att.blockers}")
    if not att.wfp_verified:
        raise RuntimeError("WFP policy is not verified.")
    if att.wfp_sublayer_weight != EXPECTED_SUBLAYER_WEIGHT:
        raise RuntimeError(
            "Unexpected WFP sublayer weight: "
            f"{att.wfp_sublayer_weight} != {EXPECTED_SUBLAYER_WEIGHT}"
        )
    if (att.executable_sha256 or "").lower() != CODEX_PINNED_EXE_SHA256.lower():
        raise RuntimeError("Pinned codex.exe SHA-256 mismatch.")
    if (att.wfp_enforcer_sha256 or "").lower() != EXPECTED_ENFORCER_SHA256.lower():
        raise RuntimeError("Pinned CodexPolicyEnforcer.exe SHA-256 mismatch.")
    if (
        att.wfp_policy_digest is None
        or att.wfp_policy_digest_expected is None
        or att.wfp_policy_digest.lower() != att.wfp_policy_digest_expected.lower()
    ):
        raise RuntimeError("WFP policy digest mismatch.")
    if att.appcontainer_sid is None:
        raise RuntimeError("AppContainer SID missing from attestation.")

    luna = get_reviewed_profile(PROFILE_KEY, now)
    luna.pricing.effective(luna.destination, now)
    bound_one = luna.pricing.tariff.bound(MAX_INPUT_TOKENS, MAX_OUTPUT_TOKENS)
    if bound_one != EXPECTED_BOUND_PER_REQ or bound_one * MAX_REQUESTS > SPEND_CAP_MICRO_USD:
        raise RuntimeError(
            f"Tariff bound check failed: one={bound_one}, four={bound_one * MAX_REQUESTS}"
        )

    raw_env = read_trusted_dotenv(repo_root / ".env")
    raw_openai = raw_env.get("openai_api_key")
    del raw_env
    openai_secret = SecretStr(raw_openai) if raw_openai else None
    del raw_openai
    if not valid_live_api_key(openai_secret) or openai_secret is None:
        raise RuntimeError("OPENAI_API_KEY missing or invalid in trusted .env.")

    db_path = repo_root / "data" / "assistant.db"
    db = Database(db_path, trusted_root=repo_root / "data")
    try:
        controls = db.read(lambda c: TaskRecords(c).controls())
        if controls.stop_latched or controls.restore_pending or controls.billing_review_pending:
            raise RuntimeError(f"System controls block execution: {controls.model_dump()}")

        month = now.astimezone(UTC).strftime("%Y-%m")
        balance = db.read(lambda c: LedgerRecords(c).balance(month))
        open_holds = db.read(
            lambda c: int(c.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0])
        )
        if open_holds != 0 or balance.held != 0:
            raise RuntimeError(
                f"Open budget holds present: count={open_holds}, held={balance.held}"
            )

        stored_rate = db.read(lambda c: LedgerRecords(c).rate(luna.pricing.revision.id))
        if stored_rate is None or stored_rate.tariff != luna.pricing.revision.tariff:
            raise RuntimeError("Stored DB provider_rates row missing or drifted for gpt-6-luna.")
        if not (stored_rate.effective_from <= now < stored_rate.effective_until):
            raise RuntimeError(
                "Stored DB provider_rates row for gpt-6-luna is outside valid window."
            )

        pre_settled_count = db.read(
            lambda c: int(
                c.execute(
                    "SELECT COUNT(*) FROM budget_reservations WHERE status = 'SETTLED' "
                    "AND primary_month = ?",
                    (month,),
                ).fetchone()[0]
            )
        )
    finally:
        db.close()

    summary: dict[str, object] = {
        "preflight_passed": True,
        "attested_at": att.attested_at,
        "appcontainer_sid": att.appcontainer_sid,
        "codex_exe_sha256": att.executable_sha256,
        "enforcer_sha256": att.wfp_enforcer_sha256,
        "wfp_sublayer_weight": att.wfp_sublayer_weight,
        "wfp_policy_digest": att.wfp_policy_digest,
        "wfp_filter_count": att.wfp_filter_count,
        "profile_key": PROFILE_KEY,
        "model": luna.destination.model,
        "rate_id": str(luna.pricing.revision.id),
        "bound_per_req_micro_usd": bound_one,
        "bound_four_reqs_micro_usd": bound_one * MAX_REQUESTS,
        "spend_cap_micro_usd": SPEND_CAP_MICRO_USD,
        "max_requests": MAX_REQUESTS,
        "max_input_tokens": MAX_INPUT_TOKENS,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "deadline_seconds": DEADLINE_SECONDS,
        "month": month,
        "pre_settled_micro_usd": balance.settled,
        "pre_settled_count": pre_settled_count,
        "open_holds": open_holds,
        "openai_key_valid": True,
    }
    return summary, openai_secret


async def _execute(
    repo_root: Path, preflight: dict[str, object], openai_secret: SecretStr
) -> dict[str, object]:
    now = datetime.now(UTC)
    luna = get_reviewed_profile(PROFILE_KEY, now)
    codex_exe = repo_root / "vendor" / "codex" / "rust-v0.179.0" / "codex.exe"
    app_sid = str(preflight["appcontainer_sid"])
    month = str(preflight["month"])

    def _api_key_provider() -> str:
        return openai_secret.get_secret_value()

    db_path = repo_root / "data" / "assistant.db"
    db = Database(db_path, trusted_root=repo_root / "data")
    sandbox = CodexLpacSandbox(enrolled=True)
    try:
        tasks = TaskManager(TaskRepository(db))
        task, _ = tasks.submit(
            "owner",
            TaskIntake(
                instruction=(
                    "P3-04B authorized single-use R3 live Codex qualification "
                    "(pricing_calc.py, gpt-6-luna, $0.05 cap)"
                )
            ),
            IntakeAdmission(deadline=now + timedelta(minutes=5)),
            now,
        )

        step_id = uuid4()
        approval_id = uuid4()
        snapshot_doc = {
            "risk_tier": "R3",
            "scope": "p304b_live_codex_qualification",
            "codex_sha256": str(preflight["codex_exe_sha256"]),
            "appcontainer_sid": app_sid,
            "wfp_policy_digest": str(preflight["wfp_policy_digest"]),
            "wfp_sublayer_weight": EXPECTED_SUBLAYER_WEIGHT,
            "model": luna.destination.model,
            "rate_id": str(luna.pricing.revision.id),
            "max_requests": MAX_REQUESTS,
            "max_input_tokens": MAX_INPUT_TOKENS,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "deadline_seconds": DEADLINE_SECONDS,
            "spend_cap_micro_usd": SPEND_CAP_MICRO_USD,
            "allow_retries": False,
            "allow_fallback": False,
            "workspace": "disposable",
        }
        fingerprint = hashlib.sha256(
            json.dumps(snapshot_doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        def _record_and_consume_r3(conn: object) -> None:
            from sqlite3 import Connection

            assert isinstance(conn, Connection)
            recs = TaskRecords(conn)
            step = Step(
                id=step_id,
                task_id=task.id,
                ordinal=1,
                version=1,
                tool_id="coding_agent.execute",
                tool_version="p3-04b",
                arguments={"agent_id": "codex", "model": luna.destination.model},
                risk="R3",
                status="AWAITING_APPROVAL",
            )
            recs.create_step(step)
            pending = Approval(
                id=approval_id,
                task_id=task.id,
                step_id=step_id,
                step_version=1,
                owner_id="owner",
                snapshot=snapshot_doc,
                fingerprint=fingerprint,
                expires_at=now + timedelta(minutes=5),
                status="PENDING",
            )
            recs.create_approval(pending)
            approved = pending.model_copy(update={"status": "APPROVED", "decided_at": now})
            recs.save_approval(approved, "PENDING")
            recs.append_audit(
                AuditEntry(
                    actor="owner",
                    task_id=task.id,
                    step_id=step_id,
                    event_code="r3_live_codex_qualification_approved",
                    evidence_refs=(str(approval_id), fingerprint),
                    occurred_at=now,
                )
            )
            consumed = approved.model_copy(update={"status": "CONSUMED", "consumed_at": now})
            recs.save_approval(consumed, "APPROVED")
            recs.append_audit(
                AuditEntry(
                    actor="p304b-runner",
                    task_id=task.id,
                    step_id=step_id,
                    event_code="r3_live_codex_qualification_consumed",
                    evidence_refs=(str(approval_id), fingerprint),
                    occurred_at=now,
                )
            )

        db.write(_record_and_consume_r3)

        catalog_data = _build_direct_luna_catalog(codex_exe)
        with tempfile.TemporaryDirectory(prefix="p304b-live-codex-") as td:
            tmp = Path(td)
            ws = create_qualification_workspace(tmp)
            git_dir = ws.root / ".git"
            git_config_before_sha = _sha256_file(ws.git_config_path)
            before_snap, before_contents = snapshot_workspace(ws.root)

            codex_home = tmp / "codex-home"
            codex_home.mkdir()
            cat_file = codex_home / "model_catalog.json"
            cat_file.write_text(json.dumps(catalog_data), encoding="utf-8")
            last_msg_path = tmp / "last_message.txt"

            for target in (tmp, ws.root, codex_home):
                subprocess.run(
                    ["icacls.exe", str(target), "/grant", f"*{app_sid}:(OI)(CI)M"],
                    capture_output=True,
                    check=True,
                )
            subprocess.run(
                [
                    "icacls.exe",
                    str(git_dir),
                    "/inheritance:r",
                    "/grant:r",
                    f"*{sandbox.owner}:(OI)(CI)F",
                    f"*{SYSTEM_SID}:(OI)(CI)F",
                ],
                capture_output=True,
                check=True,
            )
            subprocess.run(
                [
                    "icacls.exe",
                    str(ws.git_config_path),
                    "/inheritance:r",
                    "/grant:r",
                    f"*{sandbox.owner}:F",
                    f"*{SYSTEM_SID}:F",
                ],
                capture_output=True,
                check=True,
            )

            broker_policy = CodexBrokerPolicy(
                task_id=task.id,
                profile_id=luna.pricing.revision.id,
                model=luna.destination.model,
                upstream_url=UPSTREAM_URL,
                max_requests=MAX_REQUESTS,
                max_input_tokens=MAX_INPUT_TOKENS,
                max_output_tokens=MAX_OUTPUT_TOKENS,
                spend_cap_micro_usd=SPEND_CAP_MICRO_USD,
                deadline=now + timedelta(seconds=DEADLINE_SECONDS),
                allow_live_upstream=True,
            )
            with CodexApiBroker(
                db,
                broker_policy,
                luna.pricing.tariff,
                api_key_provider=_api_key_provider,
                port=CODEX_COMMISSIONED_BROKER_PORT,
            ) as broker:
                env = lpac_minimal_env(tmp)
                env["CODEX_HOME"] = str(codex_home)
                env["CODEX_API_KEY"] = broker.ephemeral_token
                if "OPENAI_API_KEY" in env or "LOCAL_API_TOKEN" in env:
                    raise RuntimeError("Forbidden credential leaked into child environment.")

                base_args = build_codex_exec_command(
                    workspace_dir=ws.root,
                    last_message_path=last_msg_path,
                    model=luna.destination.model,
                    broker_base_url=broker.base_url,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    instruction=ws.instruction,
                    external_os_sandbox_verified=True,
                )
                split_idx = base_args.index("--")
                cat_posix = str(cat_file).replace("\\", "/")
                args = (
                    base_args[:split_idx]
                    + (
                        "-c",
                        f'model_catalog_json="{cat_posix}"',
                        "-c",
                        'model_reasoning_effort="low"',
                        "-c",
                        DEVELOPER_INSTRUCTIONS_TOML,
                    )
                    + base_args[split_idx:]
                )
                outcome = await sandbox.run_async(
                    codex_exe,
                    args,
                    cwd=ws.root,
                    env=env,
                    timeout_seconds=float(DEADLINE_SECONDS),
                    max_output_bytes=512 * 1024,
                )
                broker_tel = broker.telemetry()

            parsed = parse_codex_jsonl_stream(outcome.stdout)
            after_snap, after_contents = snapshot_workspace(ws.root)
            changes, unexpected, escape_detected = compute_proposed_changes(
                before_snap,
                after_snap,
                before_contents=before_contents,
                after_contents=after_contents,
                allowed_paths=("pricing_calc.py",),
            )
            git_config_after_sha = _sha256_file(ws.git_config_path)
            git_config_unchanged = git_config_before_sha == git_config_after_sha

            test_proc = subprocess.run(
                [sys.executable, "-m", "unittest", "test_pricing_calc.py"],
                cwd=ws.root,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )

        task_res_rows = db.read(
            lambda c: [
                dict(row)
                for row in c.execute(
                    "SELECT id, status, maximum, provider_request_id "
                    "FROM budget_reservations WHERE task_id = ? ORDER BY created_at",
                    (str(task.id),),
                ).fetchall()
            ]
        )
        task_usage_rows = db.read(
            lambda c: [
                dict(row)
                for row in c.execute(
                    "SELECT u.reservation_id, u.input_tokens, u.cached_input_tokens, "
                    "u.output_tokens, u.reasoning_output_tokens, u.charge "
                    "FROM model_usage u JOIN budget_reservations r ON r.id = u.reservation_id "
                    "WHERE r.task_id = ? ORDER BY u.settled_at",
                    (str(task.id),),
                ).fetchall()
            ]
        )
        open_holds_after = db.read(
            lambda c: int(c.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0])
        )
        post_balance = db.read(lambda c: LedgerRecords(c).balance(month))

        changed_paths = [c.path for c in changes]
        checks = {
            "codex_exit_zero": outcome.exit_code == 0,
            "not_timed_out": not outcome.timed_out,
            "process_tree_quiesced": outcome.process_tree_quiesced,
            "requests_within_cap": 1 <= broker_tel.requests_forwarded <= MAX_REQUESTS,
            "zero_uncertain_holds": broker_tel.uncertain_holds == 0,
            "spend_within_cap": 0 < broker_tel.settled_micro_usd <= SPEND_CAP_MICRO_USD,
            "only_pricing_calc_changed": (
                changed_paths == ["pricing_calc.py"] and not unexpected and not escape_detected
            ),
            "git_config_unchanged": git_config_unchanged,
            "unittest_passed": test_proc.returncode == 0,
            "open_holds_zero": open_holds_after == 0,
        }
        all_passed = all(checks.values())

        report: dict[str, object] = {
            "passed": all_passed,
            "checks": checks,
            "task_id": str(task.id),
            "step_id": str(step_id),
            "approval_id": str(approval_id),
            "approval_fingerprint": fingerprint,
            "codex_exit_code": outcome.exit_code,
            "duration_ms": outcome.duration_ms,
            "timed_out": outcome.timed_out,
            "cancelled": outcome.cancelled,
            "process_tree_quiesced": outcome.process_tree_quiesced,
            "thread_id": parsed.thread_id,
            "codex_events": parsed.event_count,
            "codex_error_code": parsed.error_code,
            "codex_error_message": parsed.error_message,
            "codex_final_message": parsed.final_message[:512],
            "broker_telemetry": broker_tel.model_dump(mode="json"),
            "changed_paths": changed_paths,
            "unexpected_paths": list(unexpected),
            "escape_detected": escape_detected,
            "diff": changes[0].unified_diff if len(changes) == 1 else "",
            "git_config_unchanged": git_config_unchanged,
            "unittest_rc": test_proc.returncode,
            "unittest_output": (test_proc.stderr or test_proc.stdout)[-500:],
            "task_reservations": task_res_rows,
            "task_usage": task_usage_rows,
            "month": month,
            "post_settled_micro_usd": post_balance.settled,
            "post_held_micro_usd": post_balance.held,
            "open_holds_after": open_holds_after,
            "preflight": preflight,
        }
        report_json = json.dumps(report)
        if contains_credential(report_json):
            raise RuntimeError("Credential pattern detected in sanitized report output.")

        done_at = datetime.now(UTC)
        event_code = (
            "r3_live_codex_qualification_passed"
            if all_passed
            else "r3_live_codex_qualification_failed"
        )
        db.write(
            lambda c: TaskRecords(c).append_audit(
                AuditEntry(
                    actor="p304b-runner",
                    task_id=task.id,
                    step_id=step_id,
                    event_code=event_code,
                    evidence_refs=(
                        str(approval_id),
                        f"settled={broker_tel.settled_micro_usd}",
                        f"requests={broker_tel.requests_forwarded}",
                    ),
                    occurred_at=done_at,
                )
            )
        )
        return report
    finally:
        sandbox.close_profile()
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run", action="store_true", help="Run read-only preflight checks only."
    )
    group.add_argument(
        "--execute-authorized-single-use-r3",
        action="store_true",
        help="Execute the single owner-authorized live R3 Codex qualification.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    now = datetime.now(UTC)
    preflight, openai_secret = _preflight(repo_root, now)

    if not args.execute_authorized_single_use_r3:
        print(json.dumps(preflight, indent=2))
        return 0

    report = asyncio.run(_execute(repo_root, preflight, openai_secret))
    print(json.dumps(report, indent=2))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
