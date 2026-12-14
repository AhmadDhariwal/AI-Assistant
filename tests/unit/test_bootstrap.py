import json
import os
import subprocess
import sys
from base64 import urlsafe_b64encode
from io import StringIO
from pathlib import Path

import pytest

from ai_assistant.bootstrap import bootstrap
from ai_assistant.config import Settings
from ai_assistant.logging_setup import bootstrap_logger

TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")


def test_redaction() -> None:
    output = StringIO()
    with bootstrap_logger("DEBUG", output) as logger:
        logger.info(
            "Authorization: Bearer %s",
            TOKEN,
            extra={"headers": {"Cookie": "secret-session", "X-API-Key": "secret-api-key"}},
        )
        try:
            raise ValueError("secret-query-token")
        except ValueError:
            logger.exception("startup_failed")
    assert [json.loads(line) for line in output.getvalue().splitlines()] == [
        {"event": "redacted", "level": "INFO"},
        {"event": "startup_failed", "level": "ERROR"},
    ]
    assert not logger.handlers


def test_shutdown_runs_on_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "ai_assistant.bootstrap.load_settings",
        lambda: Settings(
            local_api_token=TOKEN,
        ),
    )
    output = StringIO()
    with pytest.raises(KeyboardInterrupt), bootstrap(output):
        raise KeyboardInterrupt
    assert [json.loads(line)["event"] for line in output.getvalue().splitlines()] == [
        "configuration_validated",
        "shutdown",
    ]


@pytest.mark.parametrize(
    ("token", "expected_code", "events"),
    [
        (TOKEN, 0, ["configuration_validated", "shutdown"]),
        (None, 1, ["startup_failed"]),
        ("synthetic-malformed-token", 1, ["startup_failed"]),
    ],
)
def test_package_entry_point(
    tmp_path: Path, token: str | None, expected_code: int, events: list[str]
) -> None:
    environment = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    if token is not None:
        environment["LOCAL_API_TOKEN"] = token
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "ai_assistant"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == expected_code
    assert result.stdout == ""
    assert [json.loads(line)["event"] for line in result.stderr.splitlines()] == events
    assert not list(tmp_path.iterdir())
