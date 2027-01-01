"""Start-RemotePhoneTest.ps1 on Windows PowerShell 5.1. Everything is SIMULATED: no Tailscale
setting, service, policy or phone is used."""

import ctypes
import hashlib
import json
import os
import re
import shutil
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


def start(folder: Path, step: str, *more: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*command(folder, step), *more],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


# The closed policy cannot be confirmed: it stays open, or Tailscale had to be turned off.
UNCONFIRMED = ("PolicyBack", "ServeEmpty", "ShieldsOn")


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
            result = start(folder, step)
            if step in UNCONFIRMED:
                (kept,) = folder.glob("run-*")
                assert (folder / "unfinished-dry-run.txt").read_text() == str(kept)
            else:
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


def test_real_windows_powershell_finds_its_own_commands_also_from_powershell_7(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tests/conftest.py removes PSModulePath for the tests. The scripts do it themselves."""
    from test_remote_phone_qual import load, qual

    earlier = load("run_p305e_live_qualification")
    assert "PSModulePath" not in os.environ
    # What PowerShell 7 gives to the programs that it starts: its own form of this module first.
    module = tmp_path / "Microsoft.PowerShell.Utility"
    module.mkdir()
    (module / "Microsoft.PowerShell.Utility.psd1").write_text(
        "@{ ModuleVersion = '7.0.0.0'; PowerShellVersion = '7.0'; CompatiblePSEditions = @('Core')"
        "; FunctionsToExport = @(); CmdletsToExport = @('Get-FileHash') }",
        encoding="ascii",
    )
    monkeypatch.setenv("PSModulePath", str(tmp_path))

    def digest(environment: dict[str, str]) -> str:
        done = subprocess.run(
            [str(SHELL), "-NoProfile", "-Command", f"(Get-FileHash '{SCRIPT}').Hash"],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return done.stdout.strip().lower()

    wanted = hashlib.sha256(SCRIPT.read_bytes()).hexdigest()
    assert digest(dict(os.environ)) != wanted, "This folder is not a problem any more."
    assert digest(qual.powershell_environment()) == wanted
    assert digest(earlier.powershell_environment()) == wanted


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
        "tailscale_removed": False,
    }
    assert found["policy_closed"] is True and found["rollback"] == "not needed"
    assert '{"acls": []}' in text
    assert "100.64.0.1" not in json.dumps(found) and "<phone>" in json.dumps(found)
    evidence = found["test"]["port_evidence"]
    assert "445, 139 and 49871" in evidence and "ping can still work" in evidence
    assert found["live"]["outcome"] == "passed" and found["lifecycle"]["passed"] is True
    assert found["gateway"]["mode"] == "ReinstallAndProbe"


@pytest.mark.parametrize("stage", [2, 3, 4, 5])
def test_sim_the_script_runs_the_stage_that_the_code_has_turned_on(
    tmp_path: Path, runs, stage: int
) -> None:
    done = start(tmp_path, "None", "-SimulatedStage", str(stage))
    found = report(tmp_path)
    assert (done.returncode, found["outcome"]) == (0, PASSED), done.stdout + done.stderr
    assert found["test"]["stage"] == stage
    assert f"This is the phone test of Stage {stage}." in done.stdout
    minutes = 45 if stage == 5 else 25
    assert f"STEP: Stage {stage} test with the phone (about {minutes} minutes)" in done.stdout
    assert ("Your ordinary Studio stays at Stage 4." in done.stdout) is (stage == 5)
    # All protections and their order are the same at every stage, and so are the needed reports.

    def order(calls: list[str]) -> list[str]:
        return list(dict.fromkeys(re.sub(r"-\d{8}-\d{6}", "", line) for line in calls))

    assert order(found["simulated_calls"]) == order(runs("None")[2]["simulated_calls"])
    assert {"live", "lifecycle", "account", "gateway"} <= found.keys()
    assert ("in step F" in found["test"]["port_evidence"]) is (stage == 2)


def ask_address(folder: Path, answers: list[str]) -> list[str]:
    """Get-PhoneAddress itself. The keyboard and the check of the address are SIMULATED."""
    typed = ",".join(f"'{text}'" for text in answers)
    program = f"""
$ErrorActionPreference = 'Stop'
$tree = [Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', [ref]$null, [ref]$null)
foreach ($name in 'Get-PhoneAddress', 'Save-Text') {{
    $found = $tree.Find({{ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }}, $true)
    Invoke-Expression $found.Extent.Text.Replace('[Console]::IsInputRedirected', '$false')
}}
$DryRun = $false; $ResultFolder = '{folder}'; $script:answers = [Collections.Queue]@({typed})
function Say($Text, $Color) {{ "SAID $Text" | Out-Host }}
function Clear-Keys {{ 'KEYS CLEARED' | Out-Host }}
function Read-Host($Text) {{ "ASKED $Text" | Out-Host; return $script:answers.Dequeue() }}
function Invoke-Qual($Arguments) {{ return @{{ code = [int]($Arguments -notlike '*100.*'); text = 'Not a phone.' }} }}
"RESULT $(Get-PhoneAddress)"
"""  # noqa: E501
    done = subprocess.run(
        [str(SHELL), "-NoProfile", "-Command", program],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.splitlines()


def test_sim_the_address_is_asked_once_for_each_answer_and_shows_the_last_one(
    tmp_path: Path,
) -> None:
    lines = ask_address(tmp_path, ["", "abc", "192.168.1.2", "100.64.0.9"])
    asked = [line for line in lines if line.startswith("ASKED")]
    assert len(asked) == 4 and all("For example 100.101.102.103" in line for line in asked)
    # Waiting keys are thrown away before every question, so one key press gives one question.
    assert all(lines[lines.index(line) - 1] == "KEYS CLEARED" for line in asked)
    assert sum("Nothing was typed" in line for line in lines) == 1
    assert lines[-1] == "RESULT 100.64.0.9"
    (first, *_, last) = ask_address(tmp_path, ["100.64.0.10"])[1:]
    assert "Last time it was 100.64.0.9" in first and last == "RESULT 100.64.0.10"


# The short run. The proof itself is tested in test_remote_phone_evidence.py.

EARLIER = "phone-test-20260101-000000.json"


def short(folder: Path, step: str = "None", *more: str, earlier: bool = True):
    if earlier:
        (folder / EARLIER).write_text('{"outcome": "FAILED"}')
    done = start(folder, step, "-Continue", *more)
    (new,) = [path for path in folder.glob("phone-test-*.json") if path.name != EARLIER]
    found = json.loads(new.read_text(encoding="utf-8"))
    (line,) = [line for line in found["simulated_calls"] if '.py" run' in line]
    return done, found, line


def test_sim_short_run_names_the_earlier_result_and_its_hash(tmp_path: Path, runs) -> None:
    done, found, line = short(tmp_path)
    digest = hashlib.sha256((tmp_path / EARLIER).read_bytes()).hexdigest()
    assert (done.returncode, found["outcome"]) == (0, PASSED), done.stdout + done.stderr
    assert "SHORT RUN" in done.stdout and EARLIER in done.stdout and digest in done.stdout
    assert f"--earlier-sha256 {digest}" in line and "--phone <phone>" in line
    assert (found["earlier_run"]["file"], found["earlier_run"]["sha256"]) == (EARLIER, digest)
    # Everything else runs as in a full run, and all four reports are needed.
    full = runs("None")[2]
    assert found["test"]["steps"].keys() == full["test"]["steps"].keys()
    assert {"live", "lifecycle", "account", "gateway"} <= found.keys()
    calls = [line for line in found["simulated_calls"] if '.py" earlier' not in line]
    assert len(calls) == len(full["simulated_calls"])
    assert "earlier_run" not in full


def test_sim_the_short_run_of_stage_5_names_what_was_used_again(tmp_path: Path) -> None:
    done, found, line = short(tmp_path, "None", "-SimulatedStage", "5")
    digest = hashlib.sha256((tmp_path / EARLIER).read_bytes()).hexdigest()
    assert (done.returncode, found["outcome"]) == (0, PASSED), done.stdout + done.stderr
    assert "STEP: Stage 5 test with the phone (about 15 minutes)" in done.stdout
    assert f"--earlier-sha256 {digest}" in line
    assert found["earlier_run"] == {
        "file": EARLIER,
        "sha256": digest,
        "used_again": ["simulated_step"],
    }
    assert "these steps did not run again" in done.stdout and "simulated_step" in done.stdout
    assert "simulated_left_out: NOT RUN AGAIN" in done.stdout
    assert (tmp_path / EARLIER).read_text() == '{"outcome": "FAILED"}'


@pytest.mark.parametrize("how", ["EarlierRefused", "none there", "Stage 3"])
def test_sim_without_a_proof_all_steps_run(tmp_path: Path, how: str) -> None:
    step = how if how == "EarlierRefused" else "None"
    more = ["-SimulatedStage", "3"] if how == "Stage 3" else []
    done, found, line = short(tmp_path, step, *more, earlier=how != "none there")
    assert (done.returncode, found["outcome"]) == (0, PASSED), done.stdout + done.stderr
    assert "The short run is not possible" in done.stdout and "Simulated reason" in done.stdout
    assert "--earlier-sha256" not in line and "earlier_run" not in found


def test_sim_an_earlier_result_that_changes_during_the_run_fails(tmp_path: Path) -> None:
    done, found, _ = short(tmp_path, "EarlierChanged")
    assert (done.returncode, found["outcome"]) == (1, "FAILED")
    assert any("short run does not count" in item for item in found["problems"])


def test_sim_a_short_run_that_nobody_chose_fails(tmp_path: Path) -> None:
    """The live report says that it took two steps from a file, but the script chose none."""
    folder = tmp_path / "run-20260101-000000"
    folder.mkdir()
    state = {
        "steps": {},
        "stopped_at": "",
        "reason": "",
        "codex_before": "simulated digest",
        "databases_before": {"assistant.db": "ok same"},
        "gateway_was_current": False,
        "policy_shown": True,
    }
    (folder / "run.json").write_text(json.dumps(state))
    names = reports(folder, current=False)
    live = {"outcome": "passed", "earlier_run": {"file": EARLIER, "sha256": "a" * 64}}
    (folder / names["live"]).write_text(json.dumps(live))
    done = start(tmp_path, "None", "-Part", "Finish", "-Run", str(folder))
    found = report(tmp_path)
    assert (done.returncode, found["outcome"]) == (1, "FAILED"), done.stdout + done.stderr
    assert "short run does not count" in found["problems"][0]


def test_sim_failed_update_does_not_depend_on_this_laptops_files(tmp_path: Path) -> None:
    """A copy without ``vendor`` and without an installed gateway of its own."""
    scripts = tmp_path / "project/scripts"
    scripts.mkdir(parents=True)
    for name in (SCRIPT.name, "remote_account_probe.py"):
        shutil.copy(SCRIPT.with_name(name), scripts)
    results = tmp_path / "results"
    results.mkdir()
    line = command(results, "Administrator")
    line[line.index(str(SCRIPT))] = str(scripts / SCRIPT.name)
    done = subprocess.run(
        line, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120
    )
    found = report(results)
    assert done.returncode == 1
    assert any("is installed again" in item for item in found["problems"]), found["problems"]
    calls = " ".join(found["simulated_calls"])
    assert calls.index("Remove-RemoteGateway") < calls.index("Install-RemoteGateway")
    assert r"<run>\vendor\remote-gateway" in calls


def test_sim_complete_run_without_a_gateway_update(runs) -> None:
    code, text, found = runs("GatewayCurrent")
    assert (code, found["outcome"], found["problems"]) == (0, PASSED, []), text
    assert found["gateway"]["mode"] == "AdminProbe"
    assert not any("build_remote_gateway" in line for line in found["simulated_calls"])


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
    assert found["policy_closed"] == (
        False if step in UNCONFIRMED else True if '.py" policy' in str(found) else "not opened"
    )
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
        done = start(tmp_path, step)
        assert done.returncode == code, done.stdout + done.stderr
        # Shields Up is off here, so it must never say that connecting Tailscale is safe.
        assert "This is safe now" not in done.stdout
        if step == "Unsafe":
            assert 0 < done.stdout.index("DANGER") < done.stdout.index("PASTE THE CLOSED POLICY")
            assert list(tmp_path.glob("unfinished*")) and list(tmp_path.glob("run-*"))
    assert clean(tmp_path) and "An earlier run was interrupted" in done.stdout


def test_sim_next_run_first_needs_the_closed_policy(tmp_path: Path) -> None:
    """It asks again each time, starts no new test before, and goes on once the policy is closed."""
    first = start(tmp_path, "PolicyBack")
    kept = list(tmp_path.glob("run-*"))
    assert first.returncode == 1 and len(kept) == 1
    # The guard of the first run must not open a second window for a step that was already shown.
    time.sleep(3)
    calls = (kept[0] / "simulated.log").read_text()
    for _ in range(2):
        again = start(tmp_path, "PolicyBack")
        assert again.returncode == 1 and "The new test did not start" in again.stdout
        assert 'paste exactly {"acls": []}' in again.stdout and "acls/file" in again.stdout
        assert "STEP" not in again.stdout and list(tmp_path.glob("run-*")) == kept
        now = (kept[0] / "simulated.log").read_text()
        assert now.startswith(calls) and OPEN not in now[len(calls) :] and '.py" empty' in now
        calls = now
    last = start(tmp_path, "None")
    assert last.returncode == 0, last.stdout + last.stderr
    assert last.stdout.index("closed policy has arrived") < last.stdout.index("STEP: Read-only")
    assert clean(tmp_path)
    # The first result stays. The later end part has its own file and is no pass either.
    (first_file,) = [p for p in tmp_path.glob("*.json") if p.stem.endswith(kept[0].name[4:])]
    (later_file,) = tmp_path.glob("*-end.json")
    (new_file,) = set(tmp_path.glob("*.json")) - {first_file, later_file}
    old, later, new = [json.loads(p.read_text()) for p in (first_file, later_file, new_file)]
    assert (old["policy_closed"], later["policy_closed"]) == (False, True)
    assert [item["outcome"] for item in (old, later, new)] == ["FAILED", "FAILED", PASSED]


def test_sim_a_later_unsafe_end_is_not_called_a_policy_problem(tmp_path: Path) -> None:
    assert start(tmp_path, "PolicyBack").returncode == 1
    (file,) = tmp_path.glob("run-*/simulated.json")
    file.write_text(json.dumps(json.loads(file.read_text()) | {"shields": False}))
    done = start(tmp_path, "Unsafe")
    assert done.returncode == 1 and "DANGER" in done.stdout
    assert "Turn Tailscale off and report this" in done.stdout
    assert "then goes on normally" not in done.stdout


@pytest.mark.parametrize("answers", [True, False])
def test_sim_no_answer_while_unsafe_never_says_that_connecting_is_safe(
    tmp_path: Path, answers: bool
) -> None:
    """Shields Up is off, and Tailscale is disconnected by hand or not."""
    folder = tmp_path / "run-20260101-000000"
    folder.mkdir()
    now = {"shields": False, "serve": False, "gateway": False, "up": answers, "policy": "open"}
    # Without `up`, this counts as turned off. So the check of that is broken here on purpose.
    (folder / "simulated.json").write_text(json.dumps(now | {"checks": 0}))
    script = tmp_path / "copy.ps1"
    text = SCRIPT.read_text(encoding="ascii")
    old = "($reply.text | ConvertFrom-Json).BackendState -eq 'Stopped'"
    assert text.count(old) == 1
    script.write_text(text.replace(old, "$false"), encoding="ascii")
    options = ["-DryRun", "-FailAt", "Unsafe", "-ResultFolder", str(tmp_path)]
    done = subprocess.run(
        [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *options]
        + ["-Part", "Finish", "-Run", str(folder)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "DANGER" in done.stdout and "This is safe now" not in done.stdout
    assert ("Leave it off" in done.stdout) is not answers


@pytest.mark.parametrize("content", ["", "\0" * 60, "C:\\Windows"])
def test_sim_damaged_marker_still_restores_and_goes_on(tmp_path: Path, content: str) -> None:
    marker = tmp_path / "unfinished-dry-run.txt"
    marker.write_text(content)
    done = start(tmp_path, "None")
    assert done.returncode == 0 and clean(tmp_path), done.stdout + done.stderr
    assert done.stdout.index("LAST PART") < done.stdout.index("PASTE THE CLOSED")
    assert done.stdout.index("The earlier run is ended") < done.stdout.index("STEP: Read-only")


def test_sim_removed_tailscale_is_no_dead_end(tmp_path: Path) -> None:
    """The Codex rollback uninstalled it before the closed policy was confirmed."""
    folder = tmp_path / "run-20260101-000000"
    folder.mkdir()
    now = {"shields": True, "serve": False, "gateway": False, "up": False, "policy": "open"}
    (folder / "simulated.json").write_text(json.dumps(now | {"checks": 0, "gone": True}))
    (tmp_path / "unfinished-dry-run.txt").write_text(str(folder))
    done = start(tmp_path, "None")
    assert done.returncode == 0 and clean(tmp_path), done.stdout + done.stderr
    assert "before you install it again" in done.stdout and "DANGER" not in done.stdout


def test_sim_second_window_waits_and_keeps_the_first_result(tmp_path: Path) -> None:
    """The first window holds the lock, finishes the run and removes the marker."""
    folder = tmp_path / "run-20260101-000000"
    marker = tmp_path / "unfinished-dry-run.txt"
    marker.write_text(str(folder))
    name = "Local\\AIAssistantPhoneTest" + "".join(
        c for c in str(tmp_path) if c.isascii() and c.isalnum()
    )
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    lock = ctypes.c_void_p(kernel.CreateMutexW(None, True, name + "End"))
    assert lock.value
    process = subprocess.Popen(
        command(tmp_path, "None"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        assert process.stdout is not None
        lines = []
        while "Waiting for it" not in (line := process.stdout.readline()):
            assert line, lines
            lines.append(line)
        assert not folder.exists()
        marker.unlink()
        kernel.ReleaseMutex(lock)
        text = process.communicate(timeout=90)[0]
    finally:
        process.kill()
        kernel.CloseHandle(lock)
    assert process.returncode == 0, text
    assert "LAST PART" not in text.split("STEP: Read-only")[0]
    assert report(tmp_path)["outcome"] == PASSED and clean(tmp_path)


@pytest.mark.parametrize("step", ["ServeEmpty", "ShieldsOn"])
def test_sim_next_run_asks_to_connect_tailscale_again(tmp_path: Path, step: str) -> None:
    assert start(tmp_path, step).returncode == 1
    done = start(tmp_path, "None")
    assert done.returncode == 0 and clean(tmp_path), done.stdout + done.stderr
    assert "connect it" in done.stdout and "The earlier run is ended" in done.stdout


def test_sim_lost_notes_still_need_the_closed_policy(tmp_path: Path) -> None:
    marker = tmp_path / "unfinished-dry-run.txt"
    marker.write_text(str(tmp_path / "run-20260101-000000"))
    done = start(tmp_path, "PolicyBack")
    assert done.returncode == 1 and marker.exists() and "did not start" in done.stdout
    done = start(tmp_path, "None")
    assert done.returncode == 0 and clean(tmp_path), done.stdout + done.stderr


def reports(folder: Path, current: bool) -> dict[str, str]:
    """Good reports, with the same fields as the real ones."""
    names = {
        "live": "live.json",
        "lifecycle": "owner-lifecycle.json",
        "account": "account-probe.json" if current else "account-probe-option1.json",
        "gateway": "admin-qualification.json" if current else "admin-reinstall-qualification.json",
    }
    good = {
        "live": {"outcome": "passed"},
        "lifecycle": {"passed": True, "checks": {"initial_off": {}}},
        "account": {
            "service_restored_verified": True,
            "check": {"Outcome": "OWNER DECISION NEEDED", "Failures": [], "Decisions": ["DNS"]},
        },
        "gateway": {
            "mode": "AdminProbe" if current else "ReinstallAndProbe",
            "codex_digest_unchanged": True,
            "unrelated_service_drifts": [],
            "service_stopped": True,
            "service_image_restored": True,
            "check_folder_removed": True,
            "probe_exit_code": 2,
            "probe_error": "",
        },
    }
    for kind, content in good.items():
        (folder / names[kind]).write_text(json.dumps(content))
    return names


BAD = {
    "live": {"outcome": "FAILED: simulated"},
    "lifecycle": {"passed": False, "checks": {"initial_off": {}}},
    "account": {
        "service_restored_verified": True,
        "check": {"Outcome": "FAILED", "Failures": ["simulated"], "Decisions": []},
    },
    "gateway": {
        "mode": "ReinstallAndProbe",
        "codex_digest_unchanged": False,
        "unrelated_service_drifts": [],
        "service_stopped": True,
        "service_image_restored": True,
        "check_folder_removed": True,
        "probe_exit_code": 2,
        "probe_error": "",
    },
}


@pytest.mark.parametrize("how", ["missing", "failed", "unreadable", "incomplete"])
@pytest.mark.parametrize("kind", BAD)
def test_sim_end_part_needs_every_report(tmp_path: Path, kind: str, how: str) -> None:
    """The test itself says that every step passed. Only one report is not good."""
    folder = tmp_path / "run-20260101-000000"
    folder.mkdir()
    state = {
        "steps": {},
        "stopped_at": "",
        "reason": "",
        "codex_before": "simulated digest",
        "databases_before": {"assistant.db": "ok same"},
        "gateway_was_current": False,
        "policy_shown": True,
    }
    (folder / "run.json").write_text(json.dumps(state))
    file = folder / reports(folder, current=False)[kind]
    if how == "missing":
        file.unlink()
    else:
        content = {"failed": json.dumps(BAD[kind]), "unreadable": '{"outcome', "incomplete": "{}"}
        file.write_text(content[how])
    done = start(tmp_path, "None", "-Part", "Finish", "-Run", str(folder))
    found = report(tmp_path)
    assert (done.returncode, found["outcome"]) == (1, "FAILED"), done.stdout + done.stderr
    (problem,) = found["problems"]
    word = {"missing": "Missing", "failed": "not a pass", "unreadable": "read"}
    assert file.name in problem and word.get(how, "incomplete") in problem
    assert file.name in done.stdout


def test_sim_report_rules(tmp_path: Path) -> None:
    """Each single wrong field, in both modes, without a whole run."""
    cases: list[tuple[str, dict[str, object]]] = []
    for current in (False, True):
        folder = tmp_path / str(current)
        folder.mkdir()
        good = {
            k: json.loads((folder / v).read_text()) for k, v in reports(folder, current).items()
        }
        cases += [(kind, content) for kind, content in good.items()]
        for kind, changes in {
            "live": [{"outcome": True}, {"outcome": ""}, {"outcome": None}, {"outcome": "Passed"}],
            "lifecycle": [{"passed": "true"}, {"passed": None}, {"checks": {}}],
            "account": [
                {"service_restored_verified": False},
                {"check": {"Outcome": "PASSED", "Failures": [], "Decisions": ["DNS"]}},
                {"check": {"Outcome": "OWNER DECISION NEEDED", "Failures": [], "Decisions": []}},
                {"check": {"Outcome": "INCOMPLETE", "Failures": [], "Decisions": []}},
            ],
            "gateway": [
                {"mode": "ReinstallAndProbe" if current else "AdminProbe"},
                {"service_stopped": False},
                {"service_image_restored": "yes"},
                {"check_folder_removed": None},
                {"unrelated_service_drifts": ["EventLog"]},
                {"probe_exit_code": 1},
                {"probe_exit_code": None},
                {"probe_error": "x"},
            ],
        }.items():
            cases += [(kind, good[kind] | change) for change in changes]
    half = len(cases) // 2
    (tmp_path / "cases.json").write_text(json.dumps([{"k": k, "c": c} for k, c in cases]))
    script = f"""
$ErrorActionPreference = 'Stop'; Set-StrictMode -Version 2
$ast = [Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', [ref]$null, [ref]$null)
$ast.FindAll({{ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }}, $false) |
    ForEach-Object {{ Invoke-Expression $_.Extent.Text }}
$i = 0
foreach ($case in (Read-Json '{tmp_path / "cases.json"}')) {{
    $text = try {{ Test-Report $case.k $case.c ($i -ge {half}) }} catch {{ 'threw' }}
    "[$text]"; $i++
}}"""
    done = subprocess.run(
        [str(SHELL), "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=60
    )
    lines = done.stdout.splitlines()
    assert len(lines) == len(cases), done.stdout + done.stderr
    for number, line in enumerate(lines):
        assert (line == "[]") is (number % half < 4), (cases[number], line)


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
        "gateway_was_current": False,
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
    done = start(tmp_path, "None")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "An earlier run was interrupted" in done.stdout and clean(tmp_path)
    first, second = [json.loads(p.read_text()) for p in sorted(tmp_path.glob("phone-test-*"))]
    assert SHUT in first["simulated_calls"] and OPEN not in first["simulated_calls"]
    assert first["policy_closed"] is True and first["rollback"] == "not needed"
    assert first["restore"]["shields_up"] and second["outcome"] == PASSED


def test_sim_test_options_need_a_dry_run() -> None:
    for options in (
        ["-FailAt", "Live"],
        ["-ResultFolder", "C:\\x"],
        ["-SimulatedStage", "3"],
    ):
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
