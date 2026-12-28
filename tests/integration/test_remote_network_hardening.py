"""Set-RemoteNetworkHardening.ps1 with SIMULATED Windows commands only. No service, firewall rule,
network adapter or folder of Windows is changed here."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows only")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/Set-RemoteNetworkHardening.ps1"
SHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
    "System32/WindowsPowerShell/v1.0/powershell.exe"
)
DIGEST = "6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377"
START = "# ----- Start. The tests replace everything below this line. -----"
RULES = ["AIAssistant-Block-SMB-TCP445-Out", "AIAssistant-Block-SMB-TCP139-Out"]

BEFORE = {
    "start": "Manual",
    "delayed": False,
    "running": True,
    "rules": {"Somebody-Else": {"port": "445"}},
    "bindings": {
        "Tailscale/ms_server": True,
        "Tailscale/ms_msclient": True,
        "Tailscale/ms_tcpip": True,
        "Wi-Fi/ms_server": True,
        "Wi-Fi/ms_msclient": True,
    },
    "adapter": "Tailscale Tunnel",
    "tailscale": True,
    "digests": [],
    "fail": "",
    "drives": [],
    "printers": [],
}
AFTER = BEFORE | {
    "start": "Disabled",
    "running": False,
    "bindings": BEFORE["bindings"] | {"Tailscale/ms_server": False, "Tailscale/ms_msclient": False},
}

# Every command that reads or changes Windows.
FAKES = Path(__file__).with_name("hardening_fakes.ps1").read_text(encoding="ascii")


class Laptop:
    def __init__(self, folder: Path, **changes: object) -> None:
        self.folder, self.saved = folder, folder / "saved"
        self.state = json.loads(json.dumps(BEFORE | changes))
        self.log: list[str] = []
        self.text = ""

    def run(self, action: str, **changes: object) -> int:
        (self.folder / "sim.json").write_text(json.dumps(self.state | changes))
        body = SCRIPT.read_text(encoding="ascii").split(START)[0]
        lines = [f"${name}File = '{self.folder / name}.json'" for name in ("sim", "out")]
        lines += [f"$folder = '{self.saved}'", FAKES.replace("ACTION", f"Invoke-{action}")]
        file = self.folder / "simulated.ps1"
        file.write_text(body + "\n".join(lines), encoding="ascii")
        done = subprocess.run(
            [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(file)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.text = done.stdout + done.stderr
        found = json.loads((self.folder / "out.json").read_text())
        (self.folder / "out.json").unlink()
        self.state, self.log = found["sim"] | {"digests": []}, found["log"]
        (code,) = found["code"]
        return int(code)

    def is_before(self) -> bool:
        return self.state == BEFORE and not self.saved.exists()


def rules_removed(state: dict[str, object]) -> dict[str, object]:
    kept = {name: rule for name, rule in state["rules"].items() if name not in RULES}
    return state | {"rules": kept}


@pytest.fixture
def laptop(tmp_path: Path) -> Laptop:
    return Laptop(tmp_path)


def test_sim_every_changing_command_is_simulated() -> None:
    """Also when somebody runs the tests as administrator, nothing real can change."""
    text = SCRIPT.read_bytes().decode("ascii")
    body = "\n".join(line.split("#")[0] for line in text.splitlines())
    used = set(re.findall(r"\b(?:New|Set|Remove|Enable|Disable|Start|Stop|Restart)-\w+", body))
    own = {
        "Set-StrictMode",
        "New-Object",
        "New-Item",  # The saved folder.
        "Remove-Item",
        "Set-Setting",
        "Remove-Saved",
        "Start-Sleep",
        "Set-RemoteNetworkHardening",
    }
    faked = {name for name in used if f"function {name}" in FAKES}
    assert used - own == faked, used - own - faked
    assert "ipconfig" not in body and "DnsClient" not in body and "Restart-" not in body


def test_sim_check_changes_nothing(tmp_path: Path) -> None:
    drives = [
        r"\\nas\photos",
        r"\\192.168.1.5\data",
        r"\\100.64.0.9\x",
        r"\\8.8.8.8\x",
        r"\\x.file.core.windows.net\share",
        r"\\site@SSL\DavWWWRoot\docs",
        r"\\files.example.com\x",
    ]
    laptop = Laptop(
        tmp_path, drives=drives, printers=["Microsoft Print to PDF", r"\\home-pc\inkjet"]
    )
    before = laptop.state
    assert laptop.run("Check") == 0, laptop.text
    assert laptop.log == [] and laptop.state == before and not laptop.saved.exists()
    assert laptop.text.count("- Network drive ") == 7
    for path, word in zip(
        drives,
        ("keeps", "keeps", "Tailscale", "internet", "Azure", "WebDAV", "CHECK"),
        strict=True,
    ):
        (line,) = [line for line in laptop.text.splitlines() if path + ":" in line]
        assert word in line
    assert "inkjet: keeps" in laptop.text and "PDF" not in laptop.text
    assert "adapter was not found" not in laptop.text and "makes its adapter new" in laptop.text
    assert laptop.text.count("-Apply makes it") == 6 and "as expected" in laptop.text


def test_sim_apply_twice_and_undo_twice(laptop: Laptop) -> None:
    assert laptop.run("Apply") == 0, laptop.text
    assert laptop.log[0] == "save folder"
    assert rules_removed(laptop.state) == AFTER
    for name, port in zip(RULES, ("445", "139"), strict=True):
        rule = laptop.state["rules"][name]
        assert (rule["port"], rule["protocol"], rule["action"]) == (port, "TCP", "Block")
        assert (rule["direction"], rule["enabled"], rule["profile"]) == ("Outbound", "True", "Any")
    saved = (laptop.saved / "before.json").read_text()
    done = laptop.state
    assert laptop.run("Apply") == 0 and laptop.log == [] and laptop.state == done
    assert (laptop.saved / "before.json").read_text() == saved
    assert laptop.run("Undo") == 0, laptop.text
    assert laptop.is_before()
    assert laptop.run("Undo") == 0 and laptop.log == [] and "nothing to undo" in laptop.text
    # Nothing else was ever touched.
    assert laptop.state["bindings"]["Wi-Fi/ms_server"] is True


@pytest.mark.parametrize(
    "before",
    [
        {"start": "Auto", "delayed": True},
        {"start": "Auto", "running": False},
        {"start": "Disabled", "running": False},
        {"start": "missing", "running": False},
        {"bindings": BEFORE["bindings"] | {"Tailscale/ms_server": False}},
    ],
)
def test_sim_undo_puts_back_exactly_what_was_there(tmp_path: Path, before: dict) -> None:
    laptop = Laptop(tmp_path, **before)
    first = laptop.state
    assert laptop.run("Apply") == 0, laptop.text
    assert laptop.state["running"] is False and len(laptop.state["rules"]) == 3
    assert laptop.run("Undo") == 0, laptop.text
    assert laptop.state == first and not laptop.saved.exists()


STEPS = [
    "sc config*",
    "stop WebClient",
    "new rule *445*",
    "new rule *139*",
    "disable *ms_server",
    "disable *ms_msclient",
]


@pytest.mark.parametrize("step", STEPS)
def test_sim_a_failed_step_undoes_the_steps_before(laptop: Laptop, step: str) -> None:
    fail = "sc config*disabled" if step == "sc config*" else step
    assert laptop.run("Apply", fail=fail) == 1
    assert laptop.is_before(), laptop.text
    assert "Everything is as before" in laptop.text and "DONE" not in laptop.text


def test_sim_a_failed_second_run_goes_back_to_the_state_before_it(laptop: Laptop) -> None:
    """Tailscale made its adapter new, so the settings are on again. The first saved state stays."""
    assert laptop.run("Apply") == 0
    saved = (laptop.saved / "before.json").read_text()
    laptop.state["bindings"]["Tailscale/ms_server"] = True
    laptop.state["bindings"]["Tailscale/ms_msclient"] = True
    middle = json.loads(json.dumps(laptop.state))
    assert laptop.run("Apply", fail="disable *ms_msclient") == 1
    assert laptop.state == middle and (laptop.saved / "before.json").read_text() == saved
    assert laptop.run("Apply") == 0 and laptop.log == [
        "disable Tailscale/ms_server",
        "disable Tailscale/ms_msclient",
    ]
    assert laptop.run("Undo") == 0 and laptop.is_before()


def test_sim_a_changed_codex_digest_undoes_everything(laptop: Laptop) -> None:
    for changed in ("0" * 64, "not eligible", "could not be checked"):
        assert laptop.run("Apply", digests=[DIGEST, changed]) == 1
        assert laptop.is_before() and "Codex attestation changed" in laptop.text
        assert "Codex attestation now: as expected" in laptop.text
        # Wrong before the first change: nothing is done at all.
        assert laptop.run("Apply", digests=[changed]) == 1
        assert laptop.log == [] and laptop.is_before() and "Nothing was changed" in laptop.text


@pytest.mark.parametrize("fail", ["save folder", "untrusted folder"])
def test_sim_without_a_saved_state_nothing_changes(laptop: Laptop, fail: str) -> None:
    assert laptop.run("Apply", fail=fail) == 1
    assert (
        laptop.log == ["save folder"] and "could not be saved. Nothing was changed" in laptop.text
    )
    assert laptop.state == BEFORE and not (laptop.saved / "before.json").exists()


def test_sim_unclear_states_stop_before_the_first_change(tmp_path: Path) -> None:
    ours = {"port": "445", "enabled": "False", "direction": "Outbound", "action": "Block"}
    ours |= {"profile": "Any", "protocol": "TCP", "addresses": ["1.1.1.1"]}
    for number, (changes, word) in enumerate(
        (
            ({"adapter": ""}, "Start Tailscale first"),
            ({"adapter": "Another Tunnel"}, "Start Tailscale first"),
            ({"rules": {RULES[0]: ours}}, "has other content"),
            ({"fail": "read rules"}, "Access denied"),
        )
    ):
        folder = tmp_path / str(number)
        folder.mkdir()
        laptop = Laptop(folder, **changes)
        assert laptop.run("Apply") == 1 and word in laptop.text, laptop.text
        assert laptop.log == [] and not laptop.saved.exists()


def test_sim_undo_that_fails_can_be_repeated(laptop: Laptop) -> None:
    assert laptop.run("Apply") == 0
    assert laptop.run("Undo", adapter="") == 1
    # The other settings are back, and the saved state is still there.
    assert laptop.state["start"] == "Manual" and laptop.state["running"] is True
    assert (laptop.saved / "before.json").exists() and "Run -Undo again" in laptop.text
    laptop.state["adapter"] = "Tailscale Tunnel"
    assert laptop.run("Undo") == 0 and laptop.is_before()


def test_sim_undo_after_tailscale_was_uninstalled(laptop: Laptop) -> None:
    assert laptop.run("Apply") == 0
    assert laptop.run("Undo", adapter="", tailscale=False) == 0, laptop.text
    assert laptop.state["start"] == "Manual" and set(laptop.state["rules"]) == {"Somebody-Else"}
    assert "Tailscale is not installed" in laptop.text and not laptop.saved.exists()


def test_sim_rollback_that_fails_keeps_the_saved_state(laptop: Laptop) -> None:
    """One rule cannot be removed again. The rest is put back, and -Undo can finish it later."""
    assert laptop.run("Apply", digests=[DIGEST, "0" * 64], fail="remove rule *445*") == 1
    assert "could not be put back" in laptop.text and "with -Undo" in laptop.text
    assert laptop.state["running"] is True and set(laptop.state["rules"]) == {
        "Somebody-Else",
        RULES[0],
    }
    assert (laptop.saved / "before.json").exists()
    assert laptop.run("Undo") == 0 and laptop.is_before()


def test_sim_a_damaged_saved_state_is_not_used(laptop: Laptop) -> None:
    laptop.saved.mkdir()
    for damaged in ("{}", "x", json.dumps({"webclient_start": "Boot"})):
        (laptop.saved / "before.json").write_text(damaged)
        for action in ("Apply", "Undo"):
            assert laptop.run(action) == 1 and laptop.log == [], laptop.text
    assert laptop.state == BEFORE


def test_real_a_folder_that_anybody_can_change_is_not_trusted(tmp_path: Path) -> None:
    """The real permission check, on a folder of this test. It only reads."""
    body = SCRIPT.read_text(encoding="ascii").split(START)[0]
    file = tmp_path / "check.ps1"
    file.write_text(body + f"\nAssert-Protected '{tmp_path}' $folderSddl\n'trusted'", "ascii")
    done = subprocess.run(
        [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(file)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "are not the expected ones" in done.stderr and "trusted" not in done.stdout


@pytest.mark.parametrize("switch", ["-Apply", "-Undo"])
def test_real_changes_need_an_administrator_window(switch: str) -> None:
    import ctypes

    if ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("This test must never run with administrator rights.")
    done = subprocess.run(
        [str(SHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), switch],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1 and "as administrator" in done.stdout


@pytest.mark.parametrize("shell", [str(SHELL), "pwsh.exe"])
def test_real_script_parses(shell: str) -> None:
    check = (
        "$e=$null; $null=[Management.Automation.Language.Parser]::ParseFile("
        f"'{SCRIPT}',[ref]$null,[ref]$e); $e.Count"
    )
    try:
        done = subprocess.run(
            [shell, "-NoProfile", "-Command", check], capture_output=True, text=True, timeout=60
        )
    except FileNotFoundError:
        pytest.skip("PowerShell 7 is not installed.")
    assert done.stdout.strip() == "0", done.stdout + done.stderr
