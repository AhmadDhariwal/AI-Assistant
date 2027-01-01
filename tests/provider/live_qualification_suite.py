"""Dedicated opt-in live provider qualification suite (NOT collected by default offline pytest).

Run only outside CI after explicit owner approval of the target provider, model, pricing,
token bounds, request count, deadline, and spending cap:

    $env:AI_ASSISTANT_LIVE_OPT_IN='1'
    $env:AI_ASSISTANT_LIVE_APPROVAL_REF='<owner-approval-uuid>'
    $env:AI_ASSISTANT_LIVE_ENV_FILE='<abs-path-to-.env>'
    $env:AI_ASSISTANT_LIVE_PROJECT_ROOT='<abs-path-to-repo>'
    .\\.venv\\Scripts\\python.exe -I -B -m pytest -q tests/provider/live_qualification_suite.py
"""

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

import pytest

from ai_assistant.config import is_ci_environment, load_live_qualification_settings
from ai_assistant.llm.live_harness import CASES, run_authorized_provider_qualification
from ai_assistant.llm.profiles import DEFAULT_QUALIFICATION_KEYS, get_reviewed_profile
from ai_assistant.storage.database import open_durable_live_ledger


def _require_live_authorization() -> tuple[UUID, Path, Path, str | None]:
    if is_ci_environment():
        pytest.fail("Live provider qualification is permanently disabled in CI.")
    if os.environ.get("AI_ASSISTANT_LIVE_OPT_IN") != "1":
        pytest.fail("Explicit per-run AI_ASSISTANT_LIVE_OPT_IN=1 is required.")
    approval_raw = os.environ.get("AI_ASSISTANT_LIVE_APPROVAL_REF", "").strip()
    env_raw = os.environ.get("AI_ASSISTANT_LIVE_ENV_FILE", "").strip()
    root_raw = os.environ.get("AI_ASSISTANT_LIVE_PROJECT_ROOT", "").strip()
    if not approval_raw or not env_raw or not root_raw:
        pytest.fail(
            "AI_ASSISTANT_LIVE_APPROVAL_REF, AI_ASSISTANT_LIVE_ENV_FILE, and "
            "AI_ASSISTANT_LIVE_PROJECT_ROOT are required."
        )
    provider_filter = os.environ.get("AI_ASSISTANT_LIVE_PROVIDER", "").strip().lower() or None
    return UUID(approval_raw), Path(env_raw), Path(root_raw), provider_filter


@pytest.mark.parametrize("provider", ("openai", "gemini"))
def test_live_provider_qualification(provider: Literal["openai", "gemini"]) -> None:
    approval_ref, env_path, project_root, provider_filter = _require_live_authorization()
    if provider_filter is not None and provider_filter != provider:
        return
    key_override = os.environ.get("AI_ASSISTANT_LIVE_PROFILE_KEY", "").strip()
    profile_key = key_override or DEFAULT_QUALIFICATION_KEYS[provider]
    reviewed = get_reviewed_profile(profile_key, datetime.now(UTC))
    assert reviewed.destination.provider == provider
    settings = load_live_qualification_settings(
        env_path,
        profile=reviewed.qualification_profile,
        database_url="sqlite:///./data/live_qualification.sqlite",
    )
    with open_durable_live_ledger(settings, project_root=project_root) as database:
        results = asyncio.run(
            run_authorized_provider_qualification(
                database,
                settings,
                reviewed,
                approval_ref=approval_ref,
                cases=CASES,
            )
        )
    assert [item.case for item in results] == list(CASES)
    for item in results:
        assert item.status == "PASS", f"{item.provider} {item.case}: {item.reason}"
        assert item.live_attempts
        assert all(attempt.settlement == "SETTLED" for attempt in item.live_attempts)
