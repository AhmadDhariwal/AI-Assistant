"""UI-01 server fixture. Seeded chats and a simulated coding run, inside a disposable project."""

import difflib
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import test_coding_workflow_p304c as pricing
from test_studio_workflows import FIXED, PRICING, _install_fixture

from ai_assistant.api import app
from ai_assistant.api.schemas import (
    CodingFileChangeView,
    CodingTelemetryView,
    CodingVerificationCheckView,
    CodingVerificationView,
)
from ai_assistant.coding.workflow import CodingWorkflowManager
from ai_assistant.storage.conversations import ConversationRepository
from ai_assistant.storage.records import Conversation

LONG = "Compare the retention, backup and restore options for a local-first assistant database"
CHECKS = (
    ("Process exit & quiescence", "exit=0, quiesced=True"),
    ("Provider responses complete", "incomplete_responses=0"),
    ("Ledger holds settled", "uncertain_holds=0"),
    ("Input tokens within run limit", "16,912 of 60,000"),
    ("Output tokens within run limit", "228 of 4,000"),
    ("Workspace containment & .git integrity", "unexpected=0, escape=False, git_ok=True"),
    ("Secret leak check", "Clean"),
    ("Proposed changes present", "1 allowed file change(s)"),
    ("Independent tests (unittest)", "exit_code=0"),
)
STAGES = (
    ("disposable_copy_created", "Disposable workspace copy created and hashed."),
    ("broker_started", "Loopback API broker started with run limits."),
    ("codex_started", "Codex started inside the isolated sandbox."),
    ("codex_exited", "Codex exited with code 0."),
    ("verifying_diff", "Verifying changed files against the snapshot."),
    ("running_tests", "Running independent unittest verification."),
)


def _seed(database) -> None:
    store = ConversationRepository(database)
    if store.list_conversations("owner", limit=1):
        return
    now = datetime.now(UTC)
    count = int(Path("chats").read_text()) if Path("chats").exists() else 30
    for number in range(1, count + 1):
        title = f"Chat {number:02d}"
        if number % 4 == 2:
            title = f"{title} {LONG} {LONG[:60]}"
        at = now - timedelta(minutes=number)
        store.create(
            Conversation(id=uuid4(), owner_id="owner", title=title, created_at=at, updated_at=at)
        )


async def _run(manager, state, attestation) -> None:
    assert state.simulated_provider and state.exec_approval_status == "CONSUMED"
    try:
        for stage, message in STAGES:
            manager._emit(state, stage, message)
        before = (state.workspace_path / PRICING).read_text(encoding="utf-8")
        assert before == pricing._BUGGY_MODULE
        candidate = FIXED.encode()
        state.staged_changes = (
            CodingFileChangeView(
                path=PRICING,
                kind="modify",
                before_sha256=state.expected_original_digests[PRICING],
                after_sha256=sha256(candidate).hexdigest(),
                unified_diff="".join(
                    difflib.unified_diff(
                        before.splitlines(True), FIXED.splitlines(True), "a/" + PRICING, PRICING
                    )
                ),
                added_lines=1,
                removed_lines=1,
            ),
        )
        state.staged_after_bytes = {PRICING: candidate}
        failing = "failing tests" in state.goal
        state.verification = CodingVerificationView(
            passed=not failing,
            checks=[
                CodingVerificationCheckView(
                    label=label,
                    passed=not (failing and label.startswith("Independent")),
                    detail="exit_code=1" if failing and label.startswith("Independent") else detail,
                )
                for label, detail in CHECKS
            ],
            failure_reasons=["TESTS_FAILED"] if failing else [],
            test_profile="unittest",
            test_passed=not failing,
            test_exit_code=int(failing),
            test_output_excerpt="Ran 3 tests in 0.001s\n\n" + ("FAILED" if failing else "OK"),
        )
        state.telemetry = CodingTelemetryView(
            duration_ms=15021,
            exit_code=0,
            process_tree_quiesced=True,
            requests_forwarded=3,
            input_tokens=16912,
            cached_input_tokens=11099,
            output_tokens=228,
            settled_micro_usd=807,
            simulated_provider=True,
        )
        state.summary = "Corrected the divisor so a percentage discount is applied once."
        if failing:
            state.status, state.error_code = "failed", "TESTS_FAILED"
            state.error_message = "Independent verification failed (TESTS_FAILED)."
            manager._emit(state, "failed", state.error_message, terminal=True)
        else:
            manager._prepare_review(state)
    finally:
        manager._active_exec_task_id = None


def install(dist: str) -> None:
    """Runs only inside the isolated server process."""
    assert os.environ["APP_ENV"] == "test"
    _install_fixture(Path(dist))
    original = app.create_app

    def create(settings, database, **kwargs):
        result = original(settings, database, **kwargs)
        _seed(database)
        return result

    app.create_app = create
    CodingWorkflowManager._run_isolated_execution = _run


def script() -> str:
    from test_browser_chat import _ISOLATED_SERVE

    dist = Path(os.environ.get("UI01_DIST", "frontend/dist/ai-assistant/browser")).resolve()
    assert (dist / "index.html").is_file()
    return _ISOLATED_SERVE.replace(
        '"legacy"',
        '"angular", "--project-root", str(Path.cwd()), "--database-url", "sqlite:///./data/studio.db"',
    ).replace(
        "bind = listener._bind_listener",
        f"sys.path.insert(0,{str(Path(__file__).resolve().parent)!r})\n"
        "from ui01_fixture import install\n"
        f"install({str(dist)!r})\nbind = listener._bind_listener",
    )
