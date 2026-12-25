"""Setup tools (never installed here), the staged runtime, the service wrapper, and remote off.

No test runs a script without -WhatIf, or the network helper in a mode that opens the firewall.
"""

import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ai_assistant.gateway import runner, service
from ai_assistant.gateway.__main__ import main as gateway_main
from ai_assistant.remote import SHARED, controller, host
from ai_assistant.remote.constants import GATEWAY_PORT, SERVICE_NAME, SERVICE_SID
from ai_assistant.remote.winpipe import current_user_sid

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ("Install-RemoteGateway", "Remove-RemoteGateway", "Test-RemoteGatewayAccount")
SHELLS = [name for name in ("powershell", "pwsh") if shutil.which(name)]
PROGRAMS = Path(os.environ["ProgramFiles"])
FOLDERS = ("AI-Assistant Remote Gateway", "AI-Assistant Remote Gateway Check")


def run(*command: object, **options) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(item) for item in command],
        capture_output=True,
        text=True,
        timeout=110,
        stdin=subprocess.DEVNULL,
        **options,
    )


def shell(name: str, script: str) -> subprocess.CompletedProcess[str]:
    return run(name, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-c", script)


@pytest.fixture(scope="module")
def staged(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    output = tmp_path_factory.mktemp("stage") / "remote-gateway"
    result = run(sys.executable, ROOT / "scripts/build_remote_gateway.py", "--output-dir", output)
    assert result.returncode == 0, result.stderr
    return output, result.stdout.split("ManifestSha256 ")[1].strip()


def test_real_both_powershell_versions_are_tested() -> None:
    assert SHELLS == ["powershell", "pwsh"]


@pytest.mark.parametrize("name", SHELLS)
def test_real_script_syntax(name: str) -> None:
    paths = ",".join(f"'{ROOT / 'scripts' / item}.ps1'" for item in SCRIPTS)
    result = shell(
        name,
        f"foreach ($p in {paths}) {{ $e = $null; $null = [Management.Automation.Language.Parser]"
        "::ParseFile($p, [ref]$null, [ref]$e); $e.Count }",
    )
    assert result.stdout.split() == ["0", "0", "0"]
    for item in SCRIPTS:  # PowerShell 5.1 reads a file without a marker as ANSI.
        assert (ROOT / "scripts" / f"{item}.ps1").read_bytes().isascii()


@pytest.mark.parametrize("name", SHELLS)
@pytest.mark.parametrize("script", SCRIPTS)
def test_real_whatif_lists_changes_and_makes_none(name: str, script: str) -> None:
    before = [(PROGRAMS / item).exists() for item in FOLDERS]
    result = run(
        name, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", ROOT / "scripts" / f"{script}.ps1", "-WhatIf",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip().endswith("WhatIf only. Nothing was changed.")
    assert "Set Alias" not in result.stdout
    assert [(PROGRAMS / item).exists() for item in FOLDERS] == before == [False, False]
    assert not host.WindowsService().installed()
    if script == "Install-RemoteGateway":
        for value in (
            SERVICE_SID,
            f"NT SERVICE\\{SERVICE_NAME}",
            "gateway.json",
            "SeChangeNotifyPrivilege",
            f"(A;;LCRPWP;;;{current_user_sid()})",
            "-I -m ai_assistant.gateway",
        ):
            assert value in result.stdout


def test_real_helper_plan_matches_the_scripts(staged: tuple[Path, str]) -> None:
    helper = staged[0] / "RemotePolicyEnforcer.exe"
    assert json.loads(run(helper, "--selftest-v1").stdout) == {"passed": True}
    plan = json.loads(run(helper, "--describe-plan-v1", "--owner-sid", current_user_sid()).stdout)
    assert plan["account"] == SERVICE_SID
    assert int(plan["sublayer_weight"], 16) < 0xFF00
    assert [item["layer"] for item in plan["filters"]] == [
        "ALE_AUTH_CONNECT_V4",
        "ALE_AUTH_CONNECT_V6",
    ]
    assert all(
        item["action"] == "block"
        and item["condition"] == f"ALE_USER_ID O:SYG:SYD:(A;;0x1;;;{SERVICE_SID})"
        for item in plan["filters"]
    )
    install = (ROOT / "scripts/Install-RemoteGateway.ps1").read_text()
    keys = [plan["provider"], plan["sublayer"], *(item["key"] for item in plan["filters"])]
    assert all(key in install for key in keys) and plan["sublayer_weight"] in install
    others = "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in (ROOT / "native").rglob("*.cs")
        if "remote-policy" not in str(path)
    )
    assert not any(key in others for key in keys)
    for wrong in ((), ("--describe-plan-v1",), ("--selftest-v1", "--owner-sid", "S-1-5-18")):
        assert run(helper, *wrong).returncode == 1


def test_real_staged_runtime_is_isolated(staged: tuple[Path, str]) -> None:
    folder = staged[0]
    python = folder / "runtime/python.exe"
    # Hostile settings that would redirect or change a normal Python.
    environment = os.environ | {"PYTHONPATH": str(ROOT / "src"), "PYTHONHOME": "C:\\nowhere"}
    outside = run(python, "-B", "-I", "-m", "ai_assistant.gateway", env=environment, cwd=ROOT)
    assert outside.returncode == 1  # Error 1063: not started by the service manager.
    assert run(python, "-B", "-I", "-m", "ai_assistant.gateway", "--stage", "5").returncode == 2
    code = (
        "import sys, json, h11, ai_assistant.gateway.runner, ai_assistant.gateway.service\n"
        "print(json.dumps([sys.path, sorted(sys.modules)]))"
    )
    result = run(python, "-B", "-I", "-c", code, env=environment, cwd=ROOT)
    paths, modules = json.loads(result.stdout)
    assert all(Path(path).is_relative_to(folder) for path in paths)
    ours = {name for name in modules if name.startswith("ai_assistant.")}
    assert ours <= {
        "ai_assistant.gateway",
        "ai_assistant.remote",
        *(f"ai_assistant.remote.{name}" for name in SHARED),
        *(f"ai_assistant.gateway.{name}" for name in ("client", "probe", "runner", "server")),
        "ai_assistant.gateway.service",
    }
    assert not {"asyncio", "dotenv", "pydantic", "sqlite3", "ssl", "ai_assistant.config"} & set(
        modules
    )
    names = [path.name for path in (folder / "app").rglob("*")] + os.listdir(folder)
    assert not {".env", "config.py", "controller.py", "authority.py"} & set(names)
    assert not (folder / "runtime/DLLs/_ssl.pyd").exists()


def test_sim_setup_functions_in_an_ordinary_folder(
    staged: tuple[Path, str], tmp_path: Path
) -> None:
    """The installer's own functions, run without administrator rights as the current owner."""
    stage, digest = staged
    me = current_user_sid()
    target = tmp_path / "copy"
    script = f"""
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(
    '{ROOT / "scripts/Install-RemoteGateway.ps1"}', [ref]$null, [ref]$null)
$ast.FindAll({{ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }}, $false) |
    ForEach-Object {{ Invoke-Expression $_.Extent.Text }}
$sddl = 'O:{me}D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{me})(A;OICI;0x1200a9;;;{SERVICE_SID})'
New-ProtectedFolder '{target}' $sddl
Get-ChildItem '{stage}' -Force | Copy-Item -Destination '{target}' -Recurse
function Show($label, $problems) {{
    "$label=$(@($problems | Where-Object {{ $_ }}).Count)"
}}
Show clean-files (Get-FileProblem '{target}' '{digest}')
Show clean-folder (Get-FolderProblem '{target}' $sddl)
Show wrong-digest (Get-FileProblem '{target}' ('0' * 64))
Show wrong-permissions (Get-FolderProblem '{target}' ($sddl + '(A;OICI;FA;;;WD)'))
Add-Content '{target}\\app\\ai_assistant\\__init__.py' '# changed'
Set-Content '{target}\\runtime\\version.dll' 'planted'
Remove-Item '{target}\\runtime\\DLLs\\select.pyd'
Show tampered (Get-FileProblem '{target}' '{digest}')
$null = & icacls.exe '{target}\\runtime\\python.exe' /grant '*S-1-1-0:F'
Show opened-file (Get-FolderProblem '{target}' $sddl)
$command = '"C:\\Program Files\\x y\\python.exe" -I -m a'
$quoted = $command.Replace('"', '\\"')
Invoke-Native '{sys.executable}' "-c `"import sys; print(sys.argv[1:])`" binPath= `"$quoted`""
"""
    for name in SHELLS:
        result = shell(name, script)
        assert result.returncode == 0, result.stderr
        lines = result.stdout.splitlines()
        assert lines[:6] == [
            "clean-files=0",
            "clean-folder=0",
            "wrong-digest=1",
            "wrong-permissions=1",
            "tampered=3",
            "opened-file=1",
        ]
        assert "['binPath=', '\"C:\\\\Program Files\\\\x y\\\\python.exe\" -I -m a']" in lines[6]
        shutil.rmtree(target)


def test_sim_removal_order_keeps_the_block_until_the_service_is_gone() -> None:
    install = (ROOT / "scripts/Install-RemoteGateway.ps1").read_text()
    assert install.index("--install-policy-v1") < install.index('"create $name')
    remove = (ROOT / "scripts/Remove-RemoteGateway.ps1").read_text()
    order = [remove.index(text) for text in ("$sc stop", "$sc delete", "--remove-policy-v1")]
    assert order == sorted(order) and order[-1] < remove.rindex("Remove-Item")
    assert f"$accountSid = '{SERVICE_SID}'" in install and f"$name = '{SERVICE_NAME}'" in install


class FakeWindows(service.Native):
    """Plays the service manager: one start with arguments, then a stop request."""

    def __init__(self, *arguments: str) -> None:
        self.arguments = (SERVICE_NAME, *arguments)
        self.states: list[tuple[int, int]] = []
        self.control = None

    def dispatch(self, main) -> bool:
        import ctypes
        from ctypes import wintypes

        values = (wintypes.LPWSTR * len(self.arguments))(*self.arguments)
        main(len(self.arguments), ctypes.cast(values, ctypes.POINTER(wintypes.LPWSTR)))
        return True

    def register(self, control):
        self.control = control
        return 1

    def report(self, handle, status) -> None:
        self.states.append((status.state, status.specific))


def test_sim_service_wrapper() -> None:
    windows = FakeWindows("pipe-name")
    seen: list[str] = []

    class Item:
        def run(self, pipe: str) -> None:
            seen.append(pipe)
            assert windows.control(4, 0, None, None) == 0  # Status question.
            assert windows.control(2, 0, None, None) == 120  # Pause is not supported.
            assert windows.control(1, 0, None, None) == 0

        def stop(self) -> None:
            seen.append("stopped")

    assert service.serve(Item, windows) == 0
    assert seen == ["pipe-name", "stopped"]
    assert windows.states == [(4, 0), (3, 0), (1, 0)]

    # Without exactly one argument, or without setup, it reports a failure and never runs.
    for arguments in ((), ("a", "b")):
        windows = FakeWindows(*arguments)
        service.serve(Item, windows)
        assert windows.states == [(1, 1)]
    windows = FakeWindows("pipe-name")
    service.serve(lambda: runner.Gateway(runner.installed_owner()), windows)
    assert windows.states == [(1, 1)]


def test_sim_owner_file_is_strict(tmp_path: Path) -> None:
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps({"owner_sid": current_user_sid()}))
    assert runner.installed_owner(path) == current_user_sid()
    for text in ("{}", "[]", '{"owner_sid":"S-1-1-0"}', '{"owner_sid":"S-1-5-18"}', "x"):
        path.write_text(text)
        with pytest.raises(RuntimeError):
            runner.installed_owner(path)


def test_sim_production_entry_points_take_no_weakening_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert list(inspect.signature(controller.production).parameters) == ["database"]
    monkeypatch.setattr(sys, "argv", ["gateway", "--port", "1"])
    assert gateway_main() == 2
    for package in ("remote", "gateway"):
        for path in (ROOT / "src/ai_assistant" / package).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"os\.environ|getenv|argparse|get_settings|load_dotenv", text), (
                path
            )


def test_real_remote_off_leaves_nothing_behind() -> None:
    """No service, process, pipe or port on this laptop while remote access is off."""
    assert not host.WindowsService().installed()
    assert host.listeners(GATEWAY_PORT) == []
    assert not [name for name in os.listdir("\\\\.\\pipe\\") if "ai-assistant-remote" in name]
    result = shell(
        "powershell",
        "@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and "
        "$_.CommandLine -like '*-m ai_assistant.gateway*' }).Count",
    )
    assert result.stdout.strip() == "0"
