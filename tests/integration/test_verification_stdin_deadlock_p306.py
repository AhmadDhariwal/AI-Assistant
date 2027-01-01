"""Regression tests for Windows piped-stdin deadlock in coding verification (P3-06)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_coding_workflow_p304c import (
    BASE,
    NATIVE,
    _make_demo_workspace,
    _make_patching_transport,
    _settings,
    _skip_unless_live_codex_wfp,
)

from ai_assistant.api.app import create_app
from ai_assistant.coding import workflow as coding_workflow
from ai_assistant.storage.database import Database


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000, SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            return False
        try:
            wait_res = kernel32.WaitForSingleObject(wintypes.HANDLE(handle), 0)
            return int(wait_res) == 258  # WAIT_TIMEOUT -> still running
        finally:
            kernel32.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _make_hanging_grandchild_workspace(workspace_dir: Path, marker_file: Path) -> None:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / "test_hang.py").write_text(
        textwrap.dedent(
            f"""\
            import json, os, subprocess, sys, time, unittest
            from pathlib import Path

            class TestHang(unittest.TestCase):
                def test_spawn_grandchild_and_sleep(self) -> None:
                    child = subprocess.Popen(
                        [sys.executable, "-I", "-B", "-c", "import time; time.sleep(60)"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    marker = Path({str(marker_file)!r})
                    marker.write_text(
                        json.dumps({{"runner_pid": os.getpid(), "grandchild_pid": child.pid}}),
                        encoding="utf-8",
                    )
                    time.sleep(60)
            """
        ),
        encoding="utf-8",
    )


async def _wait_for_marker_async(marker_file: Path, timeout: float = 10.0) -> dict[str, int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker_file.is_file():
            raw = marker_file.read_text(encoding="utf-8").strip()
            if raw:
                return json.loads(raw)  # type: ignore[no-any-return]
        await asyncio.sleep(0.05)
    raise AssertionError(f"Marker file {marker_file} not written within {timeout}s")


def _wait_for_pids_dead(pids: list[int], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = [pid for pid in pids if _pid_alive(pid)]
        if not alive:
            return
        time.sleep(0.05)
    alive = [pid for pid in pids if _pid_alive(pid)]
    for pid in alive:
        _kill_process_tree(pid)
    raise AssertionError(f"Process(es) survived cleanup: {alive}")


def _kill_process_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )


def _make_fixed_demo_pricing(workspace_dir: Path) -> None:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / "pricing_calc.py").write_text(
        textwrap.dedent(
            '''\
            """Synthetic pricing utility."""


            def apply_discount_cents(price_cents: int, discount_pct: int) -> int:
                if price_cents < 0:
                    raise ValueError("price_cents must be non-negative")
                if not 0 <= discount_pct <= 100:
                    raise ValueError("discount_pct must be between 0 and 100")
                discount = (price_cents * discount_pct) // 100
                return max(0, price_cents - discount)
            '''
        ),
        encoding="utf-8",
    )
    (workspace_dir / "test_pricing_calc.py").write_text(
        textwrap.dedent(
            """\
            import unittest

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
        ),
        encoding="utf-8",
    )


def test_run_verification_tests_does_not_deadlock_under_piped_stdin_reader(
    tmp_path: Path,
) -> None:
    """Mirror Start-LiveAssistant.ps1 + listener.stop_on_stdin while running unittest."""
    if os.name != "nt":
        pytest.skip("Windows piped-stdin handle deadlock test")

    ws = tmp_path / "demo-pricing"
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir()
    _make_fixed_demo_pricing(ws)

    # Identical blocking os.read(sys.stdin.fileno(), 1) thread to listener._Server.stop_on_stdin
    parent_script = textwrap.dedent(
        f"""\
        import json, os, sys, threading, time
        from pathlib import Path

        from ai_assistant.coding.workflow import _run_verification_tests

        def stop_on_stdin() -> None:
            try:
                os.read(sys.stdin.fileno(), 1)
            except OSError:
                pass

        watcher = threading.Thread(target=stop_on_stdin, name="listener-stop", daemon=True)
        watcher.start()
        time.sleep(0.2)

        t0 = time.monotonic()
        ok, rc, out = _run_verification_tests(
            Path({str(ws)!r}),
            "unittest",
            Path({str(child_tmp)!r}),
        )
        elapsed = round(time.monotonic() - t0, 3)
        print(json.dumps({{"ok": ok, "rc": rc, "out": out, "elapsed": elapsed}}), flush=True)
        """
    )

    # Exact stripped environment used by scripts/Start-LiveAssistant.ps1
    parent_env = {
        key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ
    }
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", parent_script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=parent_env,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        assert proc.stdout is not None
        assert proc.stderr is not None
        # Keep proc.stdin OPEN while the parent runs _run_verification_tests.
        line = proc.stdout.readline()
        assert line, f"Parent exited without JSON output. stderr={proc.stderr.read()!r}"
        result = json.loads(line)
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc.pid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    assert result["ok"] is True, f"Verification failed: {result}"
    assert result["rc"] == 0, f"Unexpected exit code: {result}"
    assert "OK" in result["out"], f"Missing OK in unittest output: {result}"
    assert result["elapsed"] < 10.0, f"Verification took too long: {result}"


def test_run_verification_tests_timeout_kills_grandchild_process_tree(tmp_path: Path) -> None:
    """Timeout during verification must report clearly and leave zero child/grandchild PIDs."""
    ws = tmp_path / "hang-timeout"
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir()
    marker = tmp_path / "timeout-pids.json"
    _make_hanging_grandchild_workspace(ws, marker)

    t0 = time.monotonic()
    ok, rc, out = coding_workflow._run_verification_tests(
        ws,
        "unittest",
        child_tmp,
        timeout_seconds=1.5,
    )
    elapsed = time.monotonic() - t0

    assert ok is False
    assert rc == -1
    assert "timed out" in out
    assert elapsed < 8.0
    assert marker.is_file(), "Hanging test never spawned grandchild marker before timeout"
    pids = json.loads(marker.read_text(encoding="utf-8"))
    _wait_for_pids_dead([int(pids["runner_pid"]), int(pids["grandchild_pid"])])


async def test_run_verification_tests_cancel_kills_grandchild_process_tree(tmp_path: Path) -> None:
    """Cancellation during verification must abort promptly and leave zero orphan PIDs."""
    ws = tmp_path / "hang-cancel"
    child_tmp = tmp_path / "child-tmp"
    child_tmp.mkdir()
    marker = tmp_path / "cancel-pids.json"
    _make_hanging_grandchild_workspace(ws, marker)

    cancel = asyncio.Event()
    task = asyncio.create_task(
        coding_workflow._run_verification_tests_async(
            ws,
            "unittest",
            child_tmp,
            cancel_event=cancel,
            timeout_seconds=20.0,
        )
    )
    pids = await _wait_for_marker_async(marker, timeout=10.0)
    t_cancel = time.monotonic()
    cancel.set()
    ok, rc, out = await asyncio.wait_for(task, timeout=5.0)
    cancel_elapsed = time.monotonic() - t_cancel

    assert ok is False
    assert rc == -1
    assert "cancelled" in out
    assert cancel_elapsed < 4.0
    _wait_for_pids_dead([int(pids["runner_pid"]), int(pids["grandchild_pid"])])


@pytest.mark.parametrize(
    ("mode", "expected_snippet"),
    [
        ("failing_test", "failed (exit_code=1)"),
        ("timeout_test", "timed out after 15s"),
    ],
)
def test_coding_workflow_reports_test_failure_or_timeout_without_offering_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_snippet: str,
) -> None:
    """If independent tests fail or time out, never offer the patch as verified."""
    _skip_unless_live_codex_wfp()
    ws_root = _make_demo_workspace(tmp_path)

    async def _fake_verify(
        _disposable_ws: Path,
        profile: str,
        _temp_dir: Path,
        *,
        cancel_event: asyncio.Event | None = None,
        timeout_seconds: float | None = None,
    ) -> tuple[bool | None, int | None, str]:
        _ = (cancel_event, timeout_seconds)
        if mode == "timeout_test":
            return False, -1, f"Verification tests ({profile}) timed out after 15s."
        return False, 1, "FAIL: test_fifteen_percent_discount\nAssertionError: 850 != 800"

    monkeypatch.setattr(coding_workflow, "_run_verification_tests_async", _fake_verify)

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
        agents_body = client.get("/api/v1/coding/agents", headers=NATIVE).json()
        ws_id = agents_body["workspaces"][0]["workspace_id"]
        prop = client.post(
            "/api/v1/coding/tasks",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "workspace_id": ws_id,
                "goal": "Fix discount bug in pricing_calc.py.",
                "target_paths": ["pricing_calc.py"],
                "verification_profile": "unittest",
                "requested_spend_cap_micro_usd": 50_000,
            },
        )
        assert prop.status_code == 201, prop.text
        created = prop.json()
        task_id = created["task_id"]
        approval = created["execution_approval"]
        dec = client.post(
            f"/api/v1/coding/tasks/{task_id}/approve",
            headers=NATIVE,
            json={
                "approval_id": approval["approval_id"],
                "fingerprint": approval["fingerprint"],
                "decision": "approve",
            },
        )
        assert dec.status_code == 202, dec.text

        deadline = time.monotonic() + 30.0
        detail: dict[str, object] = {}
        while time.monotonic() < deadline:
            detail = client.get(f"/api/v1/coding/tasks/{task_id}", headers=NATIVE).json()
            if detail["status"] in {"failed", "ready_for_review", "cancelled", "timed_out"}:
                break
            time.sleep(0.15)

        assert detail["status"] == "failed", detail
        assert detail["error_code"] == "TESTS_FAILED"
        assert expected_snippet in str(detail["error_message"])
        assert detail["apply_approval"] is None
        assert detail["patch_digest"] is None
        verification = detail["verification"]
        assert isinstance(verification, dict)
        assert verification["passed"] is False
        assert verification["test_passed"] is False
        assert "TESTS_FAILED" in verification["failure_reasons"]
        test_check = next(
            c for c in verification["checks"] if str(c["label"]).startswith("Independent tests")
        )
        assert test_check["passed"] is False
        if mode == "timeout_test":
            assert "timed out" in str(test_check["detail"])
