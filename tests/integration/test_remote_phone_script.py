"""Start-RemotePhoneTest.ps1 on Windows PowerShell 5.1. Everything is SIMULATED: no Tailscale
setting, service, policy or phone is used."""

import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows only")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/Start-RemotePhoneTest.ps1"
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
SHELL = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
OPEN = "tailscale set --shields-up=false"
PASSED = "DRY RUN PASSED, OWNER DECISIONS NEEDED"
SHUT = "tailscale set --shields-up=true"


def command(folder: Path, step: str) -> list[str]:
    options = ["-DryRun", "-FailAt", step, "-ResultFolder", str(folder)]
    return [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *options]


def report(folder: Path) -> dict[str, object]:
    files = list(folder.glob("phone-test-*.json"))
    assert len(files) == 1
    return json.loads(files[0].read_text(encoding="utf-8"))


def clean(folder: Path) -> bool:
    return not list(folder.glob("unfinished*")) and not list(folder.glob("run-*"))


def until(condition, seconds: float = 40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := condition():
            return found
        time.sleep(0.1)
    raise AssertionError("Timed out")


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory):
    done: dict[str, tuple[int, str, dict[str, object] | None]] = {}

    def run(step: str):
        if step not in done:
            folder = tmp_path_factory.mktemp(step)
            result = subprocess.run(
                command(folder, step),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=120,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            assert clean(folder), step
            found = report(folder) if step != "Preflight" else None
            assert found is not None or not list(folder.iterdir())
            done[step] = (result.returncode, result.stdout + result.stderr, found)
        return done[step]

    return run


@pytest.mark.parametrize("shell", ["powershell.exe", "pwsh.exe"])
def test_sim_script_parses_and_is_plain_ascii(shell: str) -> None:
    SCRIPT.read_bytes().decode("ascii")
    check = (
        "$e=$null; $null=[Management.Automation.Language.Parser]::ParseFile("
        f"'{SCRIPT}',[ref]$null,[ref]$e); $e.Count; $PSVersionTable.PSVersion.Major"
    )
    program = str(SHELL) if shell == "powershell.exe" else shell
    try:
        done = subprocess.run(
            [program, "-NoProfile", "-Command", check], capture_output=True, text=True, timeout=60
        )
    except FileNotFoundError:
        pytest.skip("PowerShell 7 is not installed.")
    assert done.stdout.split()[0] == "0", done.stdout + done.stderr
    assert done.stdout.split()[1] in ("5", "7", "8")


def test_sim_complete_run_keeps_the_order(runs) -> None:
    code, text, found = runs("None")
    assert (code, found["outcome"], found["problems"]) == (0, PASSED, []), text
    assert found["owner_decisions"] == ["Simulated decision."] and "Simulated decision." in text
    calls = found["simulated_calls"]
    order = [
        "preflight",
        "-Mode ReinstallAndProbe",
        "-Mode OwnerLifecycle",
        '.py" policy',
        '.py" delivered',
        OPEN,
        '.py" run',
        "sc query",
        "serve status --json",
        SHUT,
        '.py" empty',
    ]
    places = [next(i for i, line in enumerate(calls) if part in line) for part in order]
    assert places == sorted(places), calls
    # Shields Up goes off once, directly after a check of the policy.
    assert [line for line in calls if "shields-up=false" in line] == [OPEN]
    assert "delivered" in calls[calls.index(OPEN) - 1]
    assert "preflight" in calls[-1]
    assert not any("--bg" in line or "funnel" in line for line in calls)
    assert found["restore"] == {
        "gateway_stopped": True,
        "serve_empty": True,
        "shields_up": True,
        "tailscale_turned_off": False,
    }
    assert found["policy_closed"] is True and found["rollback"] == "not needed"
    assert '{"acls": []}' in text
    assert "100.64.0.1" not in json.dumps(found) and "<phone>" in json.dumps(found)


# The step where it fails, whether Shields Up was opened, and a part of the reported problem.
FAILURES = {
    "Build": ("gateway", False, "could not be prepared"),
    "Administrator": ("gateway", False, "is installed again"),
    "Lifecycle": ("lifecycle", False, "Stage 1 checks failed"),
    "Phone": ("policy", False, "No phone address"),
    "Policy": ("policy", False, "was not confirmed"),
    "PolicyChanged": ("shields", False, "The policy changed"),
    "ShieldsOff": ("shields", True, "could not be turned off"),
    "ShieldsOffUnclear": ("shields", True, "could not be turned off"),
    "Live": ("live", True, "did not pass"),
    "GatewayStop": ("", True, "did not stop"),
    "ServeEmpty": ("", True, "could not be confirmed empty"),
    "ShieldsOn": ("", True, "could not be turned on"),
    "PolicyBack": ("", True, "closed policy was not confirmed"),
    "CodexAfter": ("", True, "attestation changed"),
    "CodexUnknown": ("", True, "could not be checked"),
    "Rollback": ("", True, "removal is not complete"),
    "Databases": ("", True, "database file changed"),
}


@pytest.mark.parametrize("step", FAILURES)
def test_sim_failure_at_every_step_restores_everything(runs, step: str) -> None:
    stopped_at, opened, problem = FAILURES[step]
    code, text, found = runs(step)
    assert (code, found["outcome"]) == (1, "FAILED"), text
    assert found["test"]["stopped_at"] == stopped_at
    assert any(problem in item for item in found["problems"]), found["problems"]
    calls, restored = found["simulated_calls"], found["restore"]
    assert (OPEN in calls) is opened
    if opened:
        assert SHUT in calls[calls.index(OPEN) :] or step == "ShieldsOff"
    safe = restored["serve_empty"] and restored["shields_up"]
    assert safe is (step not in ("ServeEmpty", "ShieldsOn"))
    assert restored["tailscale_turned_off"] is not safe
    assert restored["gateway_stopped"] is (step != "GatewayStop")
    assert ("PASTE THE CLOSED POLICY NOW" in text) is any('.py" policy' in line for line in calls)
    changed = step in ("CodexAfter", "Rollback")
    removed = [i for i, line in enumerate(calls) if "msiexec /x" in line]
    assert (found["rollback"] != "not needed") is changed
    if changed:
        assert calls.index(SHUT) < min(removed, default=len(calls))
        assert found["rollback"] == ("FAILED" if step == "Rollback" else "done")
    else:
        assert not removed


def test_sim_failed_check_changes_nothing(runs) -> None:
    code, text, _ = runs("Preflight")
    assert code == 1 and "Nothing was changed" in text and "Simulated problem" in text
    assert "STEP: Update" not in text and "LAST PART" not in text


@pytest.fixture
def holding(tmp_path: Path):
    """A run that waits in the live test, in its own hidden console."""
    folder = tmp_path
    # A test runner in the background ignores Ctrl+C, and its programs would inherit that.
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
    process = subprocess.Popen(
        command(folder, "Hold"), creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup
    )

    def live() -> bool:
        logs = list(folder.glob("run-*/simulated.log"))
        return bool(logs) and '.py" run' in logs[0].read_text()

    try:
        until(live)
        time.sleep(1)
        yield process
    finally:
        process.kill()
        process.wait(10)


def restored(folder: Path) -> dict[str, object]:
    found = until(lambda: list(folder.glob("phone-test-*.json")) and clean(folder)) and report(
        folder
    )
    calls = found["simulated_calls"]
    assert calls.index(OPEN) < calls.index("tailscale serve reset") < calls.index(SHUT)
    assert found["restore"]["serve_empty"] and found["restore"]["shields_up"]
    assert found["restore"]["gateway_stopped"] and found["policy_closed"] is True
    assert found["test"]["stopped_at"] == "live" and found["outcome"] == "FAILED"
    return found


def test_sim_ctrl_c_restores_everything(tmp_path: Path, holding) -> None:
    # A real Ctrl+C in the script's own console. It is pressed again while everything is restored.
    press = (
        "import ctypes, sys, time; k = ctypes.windll.kernel32; k.FreeConsole(); "
        "assert k.AttachConsole(int(sys.argv[1])); k.SetConsoleCtrlHandler(None, True); "
        "assert k.GenerateConsoleCtrlEvent(0, 0); time.sleep(0.5)"
    )
    done = subprocess.run([sys.executable, "-c", press, str(holding.pid)], timeout=20)
    assert done.returncode == 0
    restored(tmp_path)
    holding.wait(30)


def test_sim_closed_window_is_restored_by_the_guard(tmp_path: Path, holding) -> None:
    holding.kill()
    holding.wait(10)
    restored(tmp_path)


def test_sim_danger_is_shown_first_and_the_next_run_repairs_it(tmp_path: Path) -> None:
    """Shields Up stays off and Tailscale cannot be turned off either."""
    for step, code in (("Unsafe", 1), ("None", 0)):
        done = subprocess.run(
            command(tmp_path, step),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert done.returncode == code, done.stdout + done.stderr
        if step == "Unsafe":
            assert 0 < done.stdout.index("DANGER") < done.stdout.index("PASTE THE CLOSED POLICY")
            assert list(tmp_path.glob("unfinished*")) and list(tmp_path.glob("run-*"))
    assert clean(tmp_path) and "An earlier run was interrupted" in done.stdout


@pytest.mark.parametrize("damaged", [False, True])
def test_sim_next_run_finishes_an_interrupted_one(tmp_path: Path, damaged: bool) -> None:
    """As after a power cut: neither the test nor its guard is running any more."""
    folder = tmp_path / "run-20260101-000000"
    folder.mkdir()
    state = {
        "steps": {},
        "stopped_at": "live",
        "reason": "Interrupted.",
        "codex_before": "simulated digest",
        "databases_before": {"assistant.db": "ok same"},
        "policy_shown": True,
    }
    (folder / "run.json").write_text("\0" * 200 if damaged else json.dumps(state))
    open_now = {
        "shields": False,
        "serve": True,
        "gateway": False,
        "up": True,
        "policy": "open",
        "checks": 0,
    }
    (folder / "simulated.json").write_text(json.dumps(open_now))
    (tmp_path / "unfinished-dry-run.txt").write_text(str(folder))
    done = subprocess.run(
        command(tmp_path, "None"),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "An earlier run was interrupted" in done.stdout and clean(tmp_path)
    first, second = [json.loads(p.read_text()) for p in sorted(tmp_path.glob("phone-test-*"))]
    assert SHUT in first["simulated_calls"] and OPEN not in first["simulated_calls"]
    assert first["policy_closed"] is True and first["rollback"] == "not needed"
    assert first["restore"]["shields_up"] and second["outcome"] == PASSED


def test_sim_test_options_need_a_dry_run() -> None:
    for options in (["-FailAt", "Live"], ["-ResultFolder", "C:\\x"]):
        done = subprocess.run(
            [
                str(SHELL),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(SCRIPT),
                *options,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert done.returncode == 1 and "needs" in done.stderr
