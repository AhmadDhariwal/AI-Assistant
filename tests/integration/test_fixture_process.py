"""Regression coverage for fixture pipe ownership and failure cleanup."""

import ctypes as c
import os
import subprocess
import sys
from ctypes import wintypes as w
from pathlib import Path

import pytest
from fixture_process import fixture_process, run_fixture

from ai_assistant.tools.windows_lpac import _api

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows fixture containment")


def test_fixture_communicate_has_owned_input_output_and_eof(tmp_path: Path) -> None:
    result = run_fixture(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import sys; print(sys.stdin.read().upper()); print('diagnostic', file=sys.stderr)",
        ],
        cwd=tmp_path,
        env={"SystemRoot": os.environ["SystemRoot"]},
        input="synthetic",
        timeout=5,
    )
    assert result.returncode == 0
    assert result.stdout == "SYNTHETIC\n" and result.stderr == "diagnostic\n"


def test_fixture_failure_reaps_descendant_after_parent_exit(tmp_path: Path) -> None:
    script = tmp_path / "parent.py"
    script.write_text(
        "import subprocess, sys\nfrom pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-I', '-B', '-c', "
        "'import time; time.sleep(30)'])\n"
        "Path('child-pid').write_text(str(child.pid), encoding='ascii')\n",
        encoding="ascii",
    )
    kernel = c.WinDLL("kernel32", use_last_error=True)
    open_process = _api(kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)
    close = _api(kernel, "CloseHandle", [w.HANDLE], w.BOOL)
    wait = _api(kernel, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
    child_handle = None
    try:
        with (
            pytest.raises(RuntimeError, match="fixture failure"),
            fixture_process(
                [sys.executable, "-I", "-B", str(script)],
                cwd=tmp_path,
                env={"SystemRoot": os.environ["SystemRoot"]},
                stdout=subprocess.PIPE,
            ) as process,
        ):
            assert process.wait(5) == 0
            child_handle = open_process(
                0x100000, False, int((tmp_path / "child-pid").read_text(encoding="ascii"))
            )
            assert child_handle
            # A venv launcher can add a redirector process to the descendant tree.
            assert process.job.active_count() >= 1
            assert wait(child_handle, 0) == 258
            raise RuntimeError("fixture failure")
        assert wait(child_handle, 2000) == 0
    finally:
        if child_handle:
            close(child_handle)
