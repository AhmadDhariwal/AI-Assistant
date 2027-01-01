"""Approved contents reach Codex, and nothing else does (P3-06D).

The provider is a script. These tests prove what is sent and what is enforced. They cannot show
how the real model will behave.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import test_coding_workflow_p304c as pricing
from codex_fake_provider import FakeProvider, finish, patch, shell, texts
from fastapi.testclient import TestClient
from test_codex_limits_p306 import approve, finished, propose, studio, usage

from ai_assistant.api.app import create_app
from ai_assistant.coding import broker as broker_module
from ai_assistant.coding import workflow as workflow_module
from ai_assistant.coding.context import CODEX_BASE_TOKENS
from ai_assistant.coding.limits import CODEX_RUN_LIMITS
from ai_assistant.storage.database import Database

GOAL = "Fix the discount"
OTHER = "OTHER_PROJECT_ONLY = 42"


@contextmanager
def real_codex(
    tmp_path: Path, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, Path, list[int]]]:
    """The commissioned sandbox, broker and codex.exe. Only the provider is replaced."""
    pricing._skip_unless_live_codex_wfp()
    root = pricing._make_demo_workspace(tmp_path)
    other = root / "other-project"
    other.mkdir()
    (other / "test_pricing_calc.py").write_text(f"import pricing_calc\n{OTHER}\n")
    estimates: list[int] = []
    original = broker_module.estimate_codex_openai_input_tokens

    def recorded(*args: object, **options: object) -> int:
        estimates.append(original(*args, **options))  # type: ignore[arg-type]
        return estimates[-1]

    monkeypatch.setattr(broker_module, "estimate_codex_openai_input_tokens", recorded)
    with (
        Database.open() as db,
        TestClient(
            create_app(
                pricing._settings(),
                db,
                workspace_root=root,
                codex_upstream_transport=provider.transport,
            ),
            base_url=pricing.BASE,
        ) as client,
    ):
        yield client, root / "demo-pricing", estimates


def run(client: TestClient) -> dict:
    task = propose(client)
    assert task["workspace_name"] == "demo-pricing"
    response = approve(client, task)
    assert response.status_code == 202, response.text
    return finished(client, task)


def test_real_codex_patches_first_and_finishes_in_two_requests(tmp_path, monkeypatch) -> None:
    provider = FakeProvider(patch(), finish())
    with real_codex(tmp_path, provider, monkeypatch) as (client, folder, estimates):
        source = (folder / "pricing_calc.py").read_text()
        test = (folder / "test_pricing_calc.py").read_text()
        done = run(client)
        assert done["status"] == "ready_for_review", done["error_message"]
        assert done["verification"]["test_passed"] is True
        assert (folder / "pricing_calc.py").read_text() == source  # Not applied yet.
    assert len(provider.bodies) == 2 == done["telemetry"]["requests_forwarded"]
    sent = texts(provider.bodies[0])
    message = next(text for text in sent if text.startswith("GOAL APPROVED BY THE OWNER"))
    assert GOAL in message
    assert f"EDITABLE pricing_calc.py\n{source}END " in message
    assert f"READ-ONLY test_pricing_calc.py\n{test}END " in message
    developer = next(text for text in sent if "cmd.exe for exec_command" in text)
    assert "directly with apply_patch" in developer and "Do not run tests" in developer
    everything = json.dumps(provider.bodies)
    assert OTHER not in everything and "other-project" not in everything
    assert all(e <= CODEX_RUN_LIMITS.max_request_input_tokens for e in estimates)


def test_real_codex_can_use_all_three_requests(tmp_path, monkeypatch) -> None:
    """Room for one look at a file, with a context of about the largest supported size."""
    first = CODEX_BASE_TOKENS + 800
    provider = FakeProvider(
        shell("type test_pricing_calc.py"),
        patch(),
        finish(),
        input_tokens=(first, first + 267, first + 385),
    )
    with real_codex(tmp_path, provider, monkeypatch) as (client, folder, estimates):
        extra = "".join(f"STEP_{i} = {i}\n" for i in range(55))
        (folder / "pricing_calc.py").write_text(pricing._BUGGY_MODULE + extra)
        done = run(client)
        assert 700 <= done["context_tokens"] <= 800
        assert all(item["included"] for item in done["context_files"])
        assert done["status"] == "ready_for_review", done["error_message"]
    assert done["telemetry"]["requests_forwarded"] == 3
    assert done["telemetry"]["requests_denied"] == 0
    # What admission compares with 30,000 before the third request.
    assert 2 * first + 267 + estimates[2] <= CODEX_RUN_LIMITS.max_admitted_input_tokens
    assert done["telemetry"]["input_tokens"] <= CODEX_RUN_LIMITS.max_actual_input_tokens


def test_real_codex_is_denied_a_fourth_request(tmp_path, monkeypatch) -> None:
    look = shell("type pricing_calc.py")
    provider = FakeProvider(look, look, look, patch())
    with real_codex(tmp_path, provider, monkeypatch) as (client, folder, _):
        done = run(client)
        assert (folder / "pricing_calc.py").read_text() == pricing._BUGGY_MODULE
    assert len(provider.bodies) == 3 == done["telemetry"]["requests_forwarded"]
    assert done["telemetry"]["requests_denied"] == 1
    assert done["status"] == "failed" and done["apply_approval"] is None
    assert "NO_CHANGES_PRODUCED" in done["verification"]["failure_reasons"]


def test_real_codex_keeps_crlf_line_endings(tmp_path, monkeypatch) -> None:
    provider = FakeProvider(patch(), finish())
    with real_codex(tmp_path, provider, monkeypatch) as (client, folder, _):
        target = folder / "pricing_calc.py"
        stored = pricing._BUGGY_MODULE.replace("\n", "\r\n").encode()
        target.write_bytes(stored)
        done = run(client)
        assert done["status"] == "ready_for_review", done["error_message"]
        assert target.read_bytes() == stored
        diff = done["proposed_changes"][0]
        assert (diff["added_lines"], diff["removed_lines"]) == (1, 1)
        apply = done["apply_approval"]
        applied = client.post(
            f"/api/v1/coding/tasks/{done['task_id']}/apply",
            headers=pricing.NATIVE,
            json={
                "approval_id": apply["approval_id"],
                "fingerprint": apply["fingerprint"],
                "decision": "apply",
            },
        )
        assert applied.status_code == 200, applied.text
        assert target.read_bytes() == stored.replace(b"// 10\r\n", b"// 100\r\n")
    message = next(t for t in texts(provider.bodies[0]) if t.startswith("GOAL APPROVED"))
    assert "\r" not in message


# --- Approval binding, with a fake sandbox and the real broker ---


def test_owner_sees_the_files_and_the_approval_binds_them(tmp_path, monkeypatch) -> None:
    with studio(tmp_path, monkeypatch, [usage(5_445), usage(5_712)]) as (client, _):
        space = client.get("/api/v1/coding/agents", headers=pricing.NATIVE).json()["workspaces"][0]
        dry = client.post(
            "/api/v1/coding/prepare",
            headers=pricing.NATIVE,
            json={
                "agent_id": "codex",
                "goal": GOAL,
                "target_paths": ["pricing_calc.py"],
                "workspace_id": space["workspace_id"],
            },
        ).json()
        task = propose(client)
        folder = tmp_path / "workspace" / "demo-pricing"
        shown = [(f["path"], f["role"], f["size_bytes"]) for f in task["context_files"]]
        assert shown == [
            ("pricing_calc.py", "editable", (folder / "pricing_calc.py").stat().st_size),
            ("test_pricing_calc.py", "read_only", (folder / "test_pricing_calc.py").stat().st_size),
        ]
        assert dry["context_files"] == task["context_files"]
        assert task["target_paths"] == ["pricing_calc.py"]  # The test was not added.
        summary = task["execution_approval"]["summary"]
        assert len(summary["context_sha256"]) == 64
        assert [f["path"] for f in summary["context_files"]] == [path for path, *_ in shown]
        assert approve(client, task).status_code == 202
        assert finished(client, task)["status"] == "ready_for_review"


@pytest.mark.parametrize("change", ["target", "test", "new test", "removed", "credential"])
def test_a_change_after_the_proposal_voids_the_approval(tmp_path, monkeypatch, change) -> None:
    with studio(tmp_path, monkeypatch, [usage(1)]) as (client, seen):
        task = propose(client)
        folder = tmp_path / "workspace" / "demo-pricing"
        if change == "target":
            (folder / "pricing_calc.py").write_text(pricing._BUGGY_MODULE + "\n")
        elif change == "test":
            (folder / "test_pricing_calc.py").write_text("import pricing_calc\n")
        elif change == "new test":
            (folder / "test_more.py").write_text("import pricing_calc\n")
        elif change == "removed":
            (folder / "pricing_calc.py").unlink()
        else:
            (folder / "pricing_calc.py").write_text('KEY = "sk-' + "a1B2" * 12 + '"\n')
        refused = approve(client, task)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "CONTEXT_CHANGED"
        assert seen == {}  # The broker never started.
        path = f"/api/v1/coding/tasks/{task['task_id']}"
        now = client.get(path, headers=pricing.NATIVE).json()
        assert (now["status"], now["execution_approval"]["status"]) == ("failed", "REVOKED")
        assert approve(client, task).json()["error"]["code"] == "APPROVAL_REPLAY_DENIED"


def test_a_change_between_approval_and_launch_stops_the_run(tmp_path, monkeypatch) -> None:
    copy = workflow_module._copy_to_disposable

    def changed(source: Path, destination: Path) -> None:
        copy(source, destination)
        (destination / "pricing_calc.py").write_text("changed = True\n")

    with studio(tmp_path, monkeypatch, [usage(1)]) as (client, seen):
        monkeypatch.setattr(workflow_module, "_copy_to_disposable", changed)
        done = run(client)
        assert (done["status"], done["error_code"]) == ("failed", "CONTEXT_CHANGED")
        assert seen == {}


def test_a_credential_in_an_approved_file_blocks_the_proposal(tmp_path, monkeypatch) -> None:
    with studio(tmp_path, monkeypatch, []) as (client, _):
        folder = tmp_path / "workspace" / "demo-pricing"
        (folder / "pricing_calc.py").write_text('KEY = "sk-' + "a1B2" * 12 + '"\n')
        space = client.get("/api/v1/coding/agents", headers=pricing.NATIVE).json()["workspaces"][0]
        for path in ("tasks", "prepare"):
            response = client.post(
                f"/api/v1/coding/{path}",
                headers=pricing.NATIVE,
                json={
                    "agent_id": "codex",
                    "workspace_id": space["workspace_id"],
                    "goal": GOAL,
                    "target_paths": ["pricing_calc.py"],
                },
            )
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "CREDENTIAL_DATA_DENIED"
            assert "a1B2" not in response.text
