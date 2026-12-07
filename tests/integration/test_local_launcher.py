"""Windows launcher and process readiness regressions using disposable listeners."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from base64 import urlsafe_b64decode
from pathlib import Path
from queue import Queue
from secrets import token_urlsafe
from threading import Thread
from time import monotonic, sleep

import httpx
import pytest
from pydantic import SecretStr

from ai_assistant.config import validate_owner_token

_ROOT = Path(__file__).resolve().parents[2]
_LAUNCHER = _ROOT / "scripts" / "Start-LocalAssistant.ps1"
_PYTHON = [sys.executable, "-I", "-B"]
_SYNTHETIC_PARENT_VALUE = "synthetic-parent-value-must-not-be-printed"

_START = """
import http.client
import socket
import sys
from pathlib import Path
from time import sleep

port = int(sys.argv[1])
mode = sys.argv[2]
action = sys.argv[3]
if action == "serve":
    from ai_assistant.api import listener
    from ai_assistant.api.services import Services

    bind = listener._bind_listener
    listener._bind_listener = lambda host, _: bind(host, port)
    reconcile = Services.reconcile_startup

    def controlled_start(services):
        if mode == "failure":
            raise RuntimeError("synthetic-private-diagnostic")
        if mode == "delayed":
            Path("reconciling").touch()
            while not Path("continue").exists():
                sleep(.05)
        reconcile(services)
    Services.reconcile_startup = controlled_start

from ai_assistant.api import __main__ as cli

if action == "pair":
    def connection(host, *, timeout):
        client = http.client.HTTPConnection(host, timeout=timeout)

        def connect(_, *args):
            return socket.create_connection(("127.0.0.1", port), *args)
        client._create_connection = connect
        return client
    cli.HTTPConnection = connection

sys.argv[1:] = sys.argv[3:]
raise SystemExit(cli.main())
"""


@pytest.fixture
def windows_processes():
    if os.name != "nt" or os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Windows loopback test requires the opt-in local fixture.")
    shell = shutil.which("pwsh")
    if shell is None:
        pytest.skip("PowerShell 7 is unavailable.")
    return shell


def _port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _env(tmp_path: Path, **values: str) -> dict[str, str]:
    return {
        "SystemRoot": os.environ["SystemRoot"],
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        **values,
    }


def test_generated_owner_token_round_trip():
    value = token_urlsafe(32)
    assert len(value) == 43
    assert len(urlsafe_b64decode(value + "=")) == 32
    assert validate_owner_token(SecretStr(value)).get_secret_value() == value
    for invalid in (value + "=", value[:-1], "!" + value[1:]):
        with pytest.raises(ValueError):
            validate_owner_token(SecretStr(invalid))


def test_readiness_waits_for_reconciliation_and_clean_pipe_shutdown(tmp_path, windows_processes):
    port = _port()
    token = token_urlsafe(32)
    environment = _env(tmp_path, LOCAL_API_TOKEN=token, APP_ENV="test", DATABASE_URL=":memory:")
    child = subprocess.Popen(
        [*_PYTHON, "-c", _START, str(port), "delayed", "serve", "--shutdown-on-stdin"],
        cwd=tmp_path,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert child.stdout is not None
    output = child.stdout
    first_line: Queue[str] = Queue()
    Thread(target=lambda: first_line.put(output.readline()), daemon=True).start()
    try:
        expire = monotonic() + 35
        while not (tmp_path / "reconciling").exists():
            assert child.poll() is None and monotonic() < expire
            sleep(0.05)
        with socket.socket() as probe:
            probe.settimeout(0.5)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
        assert first_line.empty()
        (tmp_path / "continue").touch()
        origin = f"http://127.0.0.1:{port}"
        with httpx.Client(trust_env=False, timeout=1) as http:
            while True:
                try:
                    health = http.get(origin + "/health", headers={"Host": "127.0.0.1:8000"})
                except httpx.TransportError:
                    assert child.poll() is None and monotonic() < expire
                    sleep(0.05)
                    continue
                assert health.status_code == 200 and health.json() == {"status": "ok"}
                break
        ready = first_line.get(timeout=5)
        stdout, stderr = child.communicate(input="", timeout=15)
        assert child.returncode == 0
        assert re.fullmatch(r"server_ready [1-9][0-9]*", ready.strip())
        assert token not in ready + stdout + stderr
        assert "startup_complete" not in stderr
        assert [json.loads(line)["event"] for line in stderr.splitlines()] == [
            "configuration_validated",
            "shutdown",
        ]
    finally:
        if child.poll() is None:
            (tmp_path / "continue").touch()
            child.kill()
            child.wait(timeout=10)


def _test_launcher(tmp_path, port, mode):
    """Redirect just the socket transport of the launcher to a disposable ephemeral port."""
    harness = tmp_path / "local-fixture.py"
    harness.write_text(_START, encoding="utf-8")
    script = _LAUNCHER.read_text(encoding="utf-8")
    script = script.replace(
        "$python = Join-Path $launcherRoot '.venv\\Scripts\\python.exe'",
        "$python = '" + sys.executable.replace("'", "''") + "'",
    )
    script = script.replace(
        "    foreach ($argument in '-I', '-B', '-m', 'ai_assistant.api', $Action) {",
        f"    foreach ($argument in '-I', '-B', '{harness}', '{port}', '{mode}', $Action) {{",
    )
    script = script.replace(
        "$launcherRoot = Split-Path -Parent $PSScriptRoot", "$launcherRoot = $PSScriptRoot"
    )
    script = script.replace(
        "$loopback = 'http://127.0.0.1:8000/'", f"$loopback = 'http://127.0.0.1:{port}/'"
    )
    fixture = tmp_path / "launcher.ps1"
    fixture.write_text(script, encoding="utf-8")
    return fixture


@pytest.mark.parametrize("mode", ("normal", "failure", "timeout", "occupied"))
def test_powershell_launcher_starts_pairs_and_owns_only_its_child(
    tmp_path, windows_processes, mode
):
    with socket.socket() as occupied:
        port = _port()
        if mode == "occupied":
            occupied.bind(("127.0.0.1", 0))
            port = occupied.getsockname()[1]
            occupied.listen()
        fixture = _test_launcher(tmp_path, port, "delayed" if mode == "timeout" else mode)
        result = subprocess.run(
            [
                windows_processes,
                "-NoProfile",
                "-File",
                str(fixture),
                "-NoBrowser",
                "-StartupTimeoutSeconds",
                "2" if mode == "timeout" else "30",
            ],
            cwd=tmp_path,
            env={
                **os.environ,
                "LOCAL_API_TOKEN": _SYNTHETIC_PARENT_VALUE,
                "DATABASE_URL": "synthetic-invalid-settings-must-not-be-inherited",
            },
            input="pair\nstop\n" if mode == "normal" else "",
            capture_output=True,
            text=True,
            timeout=55,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert _SYNTHETIC_PARENT_VALUE not in result.stdout + result.stderr
        assert "synthetic-private-diagnostic" not in result.stdout + result.stderr
        if mode == "normal":
            assert result.returncode == 0, result.stderr
            assert re.search(r"Assistant ready .*server PID [1-9][0-9]*", result.stdout)
            codes = re.findall(
                r"One-use pairing code \(60 seconds\): ([A-Za-z0-9_-]{22})", result.stdout
            )
            assert len(codes) == 2 and codes[0] != codes[1]
            assert "Assistant stopped." in result.stdout
            assert all(code not in result.stderr for code in codes)
            with socket.socket() as probe:
                probe.settimeout(0.5)
                assert probe.connect_ex(("127.0.0.1", port)) != 0
        else:
            assert result.returncode == 1
            assert (
                "Assistant ready" not in result.stdout
                and "One-use pairing code" not in result.stdout
            )
            expected = {
                "failure": "exited or failed before it was ready",
                "timeout": "Timed out waiting",
                "occupied": "occupied or unavailable",
            }
            assert expected[mode] in result.stderr
            if mode == "occupied":
                assert occupied.getsockname() == ("127.0.0.1", port)
