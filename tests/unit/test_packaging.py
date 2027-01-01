"""Packaging smoke tests verifying src-layout package importability."""

import os
import subprocess
import sys
from pathlib import Path

import ai_assistant


def test_package_importable_with_version() -> None:
    """Verify ai_assistant imports cleanly without custom PYTHONPATH."""
    assert isinstance(ai_assistant.__version__, str)
    assert ai_assistant.__version__ == "0.1.0"


def test_bootstrap_modules_import_without_credentials(tmp_path: Path) -> None:
    environment = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import ai_assistant.__main__, ai_assistant.bootstrap, ai_assistant.config",
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert not list(tmp_path.iterdir())
