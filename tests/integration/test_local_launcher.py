"""Windows launcher and process readiness regressions using disposable listeners."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from base64 import urlsafe_b64decode
from pathlib import Path
from queue import Queue
from secrets import token_urlsafe
from threading import Thread
from time import monotonic, sleep

import httpx
import pytest
from fixture_process import FixtureProcess, run_fixture
from pydantic import SecretStr

from ai_assistant.config import validate_owner_token

_ROOT = Path(__file__).resolve().parents[2]
_LAUNCHER = _ROOT / "scripts" / "Start-LocalAssistant.ps1"
_PYTHON = [sys.executable, "-I", "-B"]
_SYNTHETIC_PARENT_VALUE = "synthetic-parent-value-must-not-be-printed"

_START = """
import http.client
import os
import socket
import sys
import time
from pathlib import Path
from time import sleep

port = int(sys.argv[1])
mode = sys.argv[2]
action = sys.argv[3]
if action == "serve":
    from ai_assistant.api import app as api_app
    from ai_assistant.api import listener
    from ai_assistant.api.services import Services

    bind = listener._bind_listener
    listener._bind_listener = lambda host, _: bind(host, port)
    reconcile = Services.reconcile_startup

    def controlled_start(services):
        if mode == "failure":
            raise RuntimeError("synthetic-private-diagnostic")
        if mode == "delayed":
            Path("reconciling").write_text(str(os.getpid()), encoding="ascii")
            while not Path("continue").exists():
                sleep(.05)
        reconcile(services)
    Services.reconcile_startup = controlled_start

    if mode == "clock_expiry":
        orig_create_app = api_app.create_app

        def timed_app(settings, database, **kwargs):
            kwargs["auth_clock"] = lambda: time.time() + (
                61.0 if Path("expire-pairing").exists() else 0.0
            )
            return orig_create_app(settings, database, **kwargs)

        api_app.create_app = timed_app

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
def windows_loopback_opt_in() -> None:
    if os.name != "nt" or os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Windows loopback test requires the opt-in local fixture.")


@pytest.fixture(params=["powershell5", "pwsh7"])
def powershell_shell(request: pytest.FixtureRequest) -> str:
    if os.name != "nt" or os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Windows loopback test requires the opt-in local fixture.")
    if request.param == "powershell5":
        shell = shutil.which("powershell")
        if shell is None:
            pytest.skip("Windows PowerShell 5.1 is unavailable.")
        return shell
    shell = shutil.which("pwsh")
    if shell is None:
        pytest.skip("PowerShell 7.2+ (pwsh) is unavailable on this host.")
    return shell


def _port() -> int:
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


def _pid_running(pid: int) -> bool:
    if os.name != "nt":
        return False
    probe = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return re.search(rf"\b{pid}\b", probe.stdout) is not None


def _replace_required(source: str, old: str, new: str) -> str:
    updated = source.replace(old, new)
    assert updated != source, f"Expected launcher pattern not found: {old!r}"
    return updated


def test_generated_owner_token_round_trip() -> None:
    value = token_urlsafe(32)
    assert len(value) == 43
    assert len(urlsafe_b64decode(value + "=")) == 32
    assert validate_owner_token(SecretStr(value)).get_secret_value() == value
    for invalid in (value + "=", value[:-1], "!" + value[1:]):
        with pytest.raises(ValueError):
            validate_owner_token(SecretStr(invalid))


def test_readiness_waits_for_reconciliation_and_clean_pipe_shutdown(
    tmp_path: Path, windows_loopback_opt_in: None
) -> None:
    port = _port()
    token = token_urlsafe(32)
    environment = _env(tmp_path, LOCAL_API_TOKEN=token, APP_ENV="test", DATABASE_URL=":memory:")
    child = FixtureProcess(
        [*_PYTHON, "-c", _START, str(port), "delayed", "serve", "--shutdown-on-stdin"],
        cwd=tmp_path,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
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
        child.close()


def _test_launcher(
    tmp_path: Path, port: int, mode: str, *, invalid_token: str | None = None
) -> Path:
    """Redirect just the socket transport of the launcher to a disposable ephemeral port."""
    harness = tmp_path / "local-fixture.py"
    harness.write_text(_START, encoding="utf-8")
    script = _LAUNCHER.read_text(encoding="utf-8")
    script = _replace_required(
        script,
        "$python = Join-Path $launcherRoot '.venv\\Scripts\\python.exe'",
        "$python = '" + sys.executable.replace("'", "''") + "'",
    )
    script = _replace_required(
        script,
        "    foreach ($argument in '-I', '-B', '-m', 'ai_assistant.api', $Action) {",
        f"    foreach ($argument in '-I', '-B', '{harness}', '{port}', '{mode}', $Action) {{",
    )
    script = _replace_required(
        script,
        "$launcherRoot = Split-Path -Parent $PSScriptRoot",
        "$launcherRoot = $PSScriptRoot",
    )
    script = _replace_required(
        script,
        "$info.WorkingDirectory = Split-Path -Parent $PSScriptRoot",
        "$info.WorkingDirectory = $PSScriptRoot",
    )
    script = _replace_required(
        script,
        "$loopback = 'http://127.0.0.1:8000/'",
        f"$loopback = 'http://127.0.0.1:{port}/'",
    )
    if invalid_token is not None:
        script = _replace_required(
            script,
            "$ownerToken = New-OwnerToken",
            "$ownerToken = '" + invalid_token.replace("'", "''") + "'",
        )
    fixture = tmp_path / "launcher.ps1"
    fixture.write_text(script, encoding="utf-8")
    return fixture


@pytest.mark.parametrize("mode", ("normal", "failure", "timeout", "occupied"))
def test_powershell_launcher_starts_pairs_and_owns_only_its_child(
    tmp_path: Path, powershell_shell: str, mode: str
) -> None:
    with socket.socket() as occupied:
        port = _port()
        if mode == "occupied":
            occupied.bind(("127.0.0.1", 0))
            port = occupied.getsockname()[1]
            occupied.listen()
        fixture = _test_launcher(tmp_path, port, "delayed" if mode == "timeout" else mode)
        result = run_fixture(
            [
                powershell_shell,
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
            timeout=55,
        )
        assert _SYNTHETIC_PARENT_VALUE not in result.stdout + result.stderr
        assert "synthetic-private-diagnostic" not in result.stdout + result.stderr
        if mode == "normal":
            assert result.returncode == 0, result.stderr
            assert result.stderr == ""
            ready_match = re.search(r"Assistant ready .*server PID ([1-9][0-9]*)", result.stdout)
            assert ready_match is not None
            listener_pid = int(ready_match.group(1))
            codes = re.findall(
                r"One-use pairing code \(60 seconds\): ([A-Za-z0-9_-]{22})", result.stdout
            )
            assert len(codes) == 2 and codes[0] != codes[1]
            assert "Assistant stopped." in result.stdout
            assert all(code not in result.stderr for code in codes)
            assert not _pid_running(listener_pid)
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
            if mode == "timeout" and (tmp_path / "reconciling").exists():
                delayed_pid = int((tmp_path / "reconciling").read_text(encoding="ascii").strip())
                assert not _pid_running(delayed_pid)
            if mode == "occupied":
                assert occupied.getsockname() == ("127.0.0.1", port)
                with socket.socket() as client_sock:
                    client_sock.settimeout(1)
                    client_sock.connect(("127.0.0.1", port))
                    peer, _ = occupied.accept()
                    peer.close()


def test_real_local_launcher_pairs_and_stops_with_redirected_stdin(
    tmp_path: Path, powershell_shell: str
) -> None:
    root = tmp_path / "Checkout With Spaces"
    root.mkdir()
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 8000))
        except OSError:
            pytest.fail("Port 8000 is unavailable to the production launcher fixture.")

    result = run_fixture(
        [
            powershell_shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(_LAUNCHER),
            "-NoBrowser",
            "-ProjectRoot",
            str(root),
            "-DatabaseUrl",
            "sqlite:///./data/fixture.db",
        ],
        cwd=tmp_path,
        env={**os.environ, "LOCAL_API_TOKEN": _SYNTHETIC_PARENT_VALUE},
        input="\npair\nstop\n",
        timeout=50,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("One-use pairing code (60 seconds):") == 2
    assert "Assistant stopped." in result.stdout
    assert (root / "data" / "fixture.db").is_file()
    assert _SYNTHETIC_PARENT_VALUE not in result.stdout + result.stderr


def test_powershell_launcher_rejects_invalid_token_without_leaking(
    tmp_path: Path, powershell_shell: str
) -> None:
    bad_token = "invalid-malformed-owner-token-sentinel"
    fixture = _test_launcher(tmp_path, _port(), "normal", invalid_token=bad_token)
    result = run_fixture(
        [powershell_shell, "-NoProfile", "-File", str(fixture), "-NoBrowser"],
        cwd=tmp_path,
        env=_env(tmp_path),
        timeout=20,
    )
    assert result.returncode == 1
    assert "encoding validation" in result.stderr
    assert "Assistant ready" not in result.stdout
    assert bad_token not in result.stdout + result.stderr


def test_powershell_launcher_pairing_and_expired_renewal_e2e(
    tmp_path: Path, powershell_shell: str
) -> None:
    port = _port()
    fixture = _test_launcher(tmp_path, port, "clock_expiry")
    proc = FixtureProcess(
        [
            powershell_shell,
            "-NoProfile",
            "-File",
            str(fixture),
            "-NoBrowser",
            "-StartupTimeoutSeconds",
            "30",
        ],
        cwd=tmp_path,
        env={**os.environ, "LOCAL_API_TOKEN": _SYNTHETIC_PARENT_VALUE},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    lines: Queue[str] = Queue()

    def _pump_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)

    stdout_thread = Thread(target=_pump_stdout, daemon=True)
    stdout_thread.start()
    listener_pid = 0
    seen_codes: list[str] = []
    try:
        deadline = time.monotonic() + 35
        ready_line = ""
        first_code = ""
        while time.monotonic() < deadline and not (ready_line and first_code):
            assert proc.poll() is None, proc.stderr.read()
            if not lines.empty():
                line = lines.get_nowait()
                if m := re.search(r"server PID ([1-9][0-9]*)", line):
                    listener_pid = int(m.group(1))
                    ready_line = line
                if m := re.search(
                    r"One-use pairing code \(60 seconds\): ([A-Za-z0-9_-]{22})", line
                ):
                    first_code = m.group(1)
                    seen_codes.append(first_code)
            else:
                sleep(0.05)
        assert ready_line and first_code

        origin = f"http://127.0.0.1:{port}"
        browser_headers = {
            "Origin": "http://127.0.0.1:8000",
            "Host": "127.0.0.1:8000",
            "X-Assistant-Client": "local-chat",
            "Sec-Fetch-Site": "same-origin",
        }
        with httpx.Client(trust_env=False, timeout=2) as http:
            health = http.get(origin + "/health", headers={"Host": "127.0.0.1:8000"})
            assert health.status_code == 200 and health.json() == {"status": "ok"}

            # Simulate 61s elapsed so initial pairing code is expired, then verify renewal.
            (tmp_path / "expire-pairing").touch()
            expired_resp = http.post(
                origin + "/api/v1/auth/session",
                headers=browser_headers,
                json={"code": first_code},
            )
            assert expired_resp.status_code == 401

            proc.stdin.write("pair\n")
            proc.stdin.flush()

            renewed_code = ""
            renew_deadline = time.monotonic() + 15
            while time.monotonic() < renew_deadline and not renewed_code:
                assert proc.poll() is None
                if not lines.empty():
                    line = lines.get_nowait()
                    if m := re.search(
                        r"One-use pairing code \(60 seconds\): ([A-Za-z0-9_-]{22})", line
                    ):
                        renewed_code = m.group(1)
                        seen_codes.append(renewed_code)
                else:
                    sleep(0.05)
            assert renewed_code and renewed_code != first_code

            session_resp = http.post(
                origin + "/api/v1/auth/session",
                headers=browser_headers,
                json={"code": renewed_code},
            )
            assert session_resp.status_code == 200, session_resp.text
            session_token = session_resp.json()["token"]
            assert len(session_token) >= 43

            # One-time pairing replay must fail.
            replay_resp = http.post(
                origin + "/api/v1/auth/session",
                headers=browser_headers,
                json={"code": renewed_code},
            )
            assert replay_resp.status_code == 401

            tasks_resp = http.get(
                origin + "/api/v1/tasks",
                headers={**browser_headers, "Authorization": "Bearer " + session_token},
            )
            assert tasks_resp.status_code == 200

        # Invalid/wrong owner token must be rejected by the running server without leaking token.
        wrong_token = token_urlsafe(32)
        wrong_pair = subprocess.run(
            [*_PYTHON, str(tmp_path / "local-fixture.py"), str(port), "clock_expiry", "pair"],
            cwd=tmp_path,
            env=_env(tmp_path, LOCAL_API_TOKEN=wrong_token),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert wrong_pair.returncode == 1
        assert "HTTP 401 UNAUTHORIZED" in wrong_pair.stderr
        assert wrong_token not in wrong_pair.stdout + wrong_pair.stderr

        proc.stdin.write("stop\n")
        proc.stdin.flush()
        proc.stdin.close()
        proc.wait(timeout=15)
        stderr_text = proc.stderr.read()
        # Only the pump owns stdout. Competing reads can lose the shutdown line.
        stdout_thread.join(timeout=5)
        assert not stdout_thread.is_alive()
        remaining_stdout = ""
        while not lines.empty():
            remaining_stdout += lines.get_nowait()
        assert proc.returncode == 0, stderr_text
        assert stderr_text == ""
        assert "Assistant stopped." in remaining_stdout
        assert _SYNTHETIC_PARENT_VALUE not in remaining_stdout + stderr_text
        assert all(c not in stderr_text for c in seen_codes)
        assert session_token not in remaining_stdout + stderr_text
        assert not _pid_running(listener_pid)
        with socket.socket() as probe:
            probe.settimeout(0.5)
            assert probe.connect_ex(("127.0.0.1", port)) != 0
    finally:
        proc.close()


def test_powershell_launcher_default_angular_and_explicit_legacy_rollback(
    tmp_path: Path, powershell_shell: str
) -> None:
    # Build a minimal valid Angular dist inside the disposable launcher root.
    dist = tmp_path / "frontend" / "dist" / "ai-assistant" / "browser"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "main-ABCDEF12.js").write_text("console.log('angular');", encoding="utf-8")
    (dist / "styles-12345678.css").write_text("body { margin: 0; }", encoding="utf-8")
    (dist / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="styles-12345678.css">'
        "</head><body><ai-root></ai-root>"
        '<script type="module" src="main-ABCDEF12.js"></script></body></html>',
        encoding="utf-8",
    )

    for label, extra_args, expected_marker in (
        ("default_angular", [], "<ai-root></ai-root>"),
        ("legacy_rollback", ["-UiFrontend", "legacy"], 'id="pair-form"'),
    ):
        port = _port()
        fixture = _test_launcher(tmp_path, port, "normal")
        proc = FixtureProcess(
            [
                powershell_shell,
                "-NoProfile",
                "-File",
                str(fixture),
                *extra_args,
                "-NoBrowser",
                "-StartupTimeoutSeconds",
                "30",
            ],
            cwd=tmp_path,
            env=_env(tmp_path),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        lines: Queue[str] = Queue()

        def _pump(stdout=proc.stdout, q=lines) -> None:
            for line in stdout:
                q.put(line)

        t = Thread(target=_pump, daemon=True)
        t.start()
        try:
            deadline = time.monotonic() + 35
            ready = False
            while time.monotonic() < deadline and not ready:
                assert proc.poll() is None, proc.stderr.read()
                if not lines.empty():
                    if "Assistant ready" in lines.get_nowait():
                        ready = True
                else:
                    sleep(0.05)
            assert ready, f"{label} did not become ready"

            with httpx.Client(trust_env=False, timeout=3) as http:
                res = http.get(f"http://127.0.0.1:{port}/", headers={"Host": "127.0.0.1:8000"})
                assert res.status_code == 200, label
                assert expected_marker in res.text, f"{label}: missing {expected_marker}"
                assert res.headers.get("cache-control") == "no-store"

            proc.stdin.write("stop\n")
            proc.stdin.flush()
            proc.stdin.close()
            proc.wait(timeout=15)
            t.join(timeout=5)
            assert proc.returncode == 0, f"{label} stderr: {proc.stderr.read()}"
        finally:
            proc.close()
