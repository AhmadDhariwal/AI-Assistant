"""Actual disposable LPAC file/parent denial; no model qualification or real secrets."""

import os
import subprocess
from pathlib import Path

import pytest

from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.tools.windows_lpac import WindowsLpac


@pytest.mark.skipif(os.name != "nt", reason="Windows LPAC boundary")
def test_lpac_synthetic_credential_file_and_parent_access(tmp_path):
    root = Path(__file__).resolve().parents[2]
    compiler = next((root / "vendor").glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe"), None)
    assert compiler is not None, "Existing reviewed compiler required for boundary evidence"
    runtime = tmp_path / "worker"
    runtime.mkdir()
    image = runtime / "BoundaryProbe.exe"
    subprocess.run(
        [
            str(compiler),
            "-O2",
            "-static",
            "-municode",
            "-Wl,--no-insert-timestamp",
            str(root / "native/local-boundary-probe/main.cpp"),
            "-o",
            str(image),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    # A fresh fake credential file outside worker grants, never the owner's .env.
    secret = tmp_path / "synthetic-credentials.env"
    secret.write_text("DEEPSEEK_API_KEY=synthetic-boundary-marker\n", encoding="utf-8")
    args = (str(secret), str(os.getpid()))
    environment = lpac_minimal_env(runtime)
    control = subprocess.run([str(image), *args], env=environment, capture_output=True, timeout=3)
    assert control.returncode == 0
    assert control.stdout == (
        b"file_error=0 parent_read_error=0 parent_duplicate_error=0 "
        b"parent_write_error=0 credential_environment=0\r\n"
    )
    boundary = WindowsLpac()
    try:
        boundary.grant_read(runtime)
        boundary.grant_read(image)
        code, stdout, stderr, timed_out, overflow = boundary._run_streams(
            image,
            args,
            runtime,
            environment,
        )
        assert code == 0 and not stderr and not timed_out and not overflow
        assert stdout == (
            b"file_error=5 parent_read_error=5 parent_duplicate_error=5 "
            b"parent_write_error=5 credential_environment=0\r\n"
        )
    finally:
        boundary.close_profile()
