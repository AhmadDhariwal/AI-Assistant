"""Setup tools (never installed here), the staged runtime, the service wrapper, and remote off.

No test runs a script without -WhatIf, or the network helper in a mode that opens the firewall.
"""

import importlib.util
import inspect
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from ai_assistant.gateway import runner, service
from ai_assistant.gateway.__main__ import main as gateway_main
from ai_assistant.remote import SHARED, controller, host
from ai_assistant.remote.constants import GATEWAY_PORT, SERVICE_NAME, SERVICE_SID
from ai_assistant.remote.winpipe import current_user_sid

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = (
    "Install-RemoteGateway",
    "Remove-RemoteGateway",
    "Test-RemoteGatewayAccount",
    "Invoke-RemoteGatewayQualification",
)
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


def functions(script: str) -> str:
    """PowerShell that loads a script's functions without running the script."""
    return f"""
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$accountSid = '{SERVICE_SID}'
$ast = [Management.Automation.Language.Parser]::ParseFile(
    '{ROOT / "scripts" / script}.ps1', [ref]$null, [ref]$null)
$ast.FindAll({{ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }}, $false) |
    ForEach-Object {{ Invoke-Expression $_.Extent.Text }}
"""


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
    assert result.stdout.split() == ["0"] * len(SCRIPTS)
    for item in SCRIPTS:  # PowerShell 5.1 reads a file without a marker as ANSI.
        assert (ROOT / "scripts" / f"{item}.ps1").read_bytes().isascii()


@pytest.mark.parametrize("name", SHELLS)
@pytest.mark.parametrize("script", SCRIPTS)
def test_real_whatif_lists_changes_and_makes_none(name: str, script: str) -> None:
    before = [(PROGRAMS / item).exists() for item in FOLDERS]
    was_installed = host.WindowsService().installed()
    result = run(
        name, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", ROOT / "scripts" / f"{script}.ps1", "-WhatIf",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip().endswith("WhatIf only. Nothing was changed.")
    assert "Set Alias" not in result.stdout
    assert [(PROGRAMS / item).exists() for item in FOLDERS] == before
    assert host.WindowsService().installed() == was_installed
    if script == "Install-RemoteGateway":
        for value in (
            SERVICE_SID,
            "NT AUTHORITY\\LocalService",
            "SERVICE_SID_TYPE_RESTRICTED",
            "gateway.json",
            "verified.sha256",
            "SeChangeNotifyPrivilege",
            f"(A;;LCRPWP;;;{current_user_sid()})",
            "-I -m ai_assistant.gateway",
        ):
            assert value in result.stdout


@pytest.mark.parametrize("name", SHELLS)
@pytest.mark.parametrize("mode", ("ReinstallAndProbe", "OwnerLifecycle"))
def test_real_qualification_modes_whatif(name: str, mode: str) -> None:
    result = run(
        name,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        ROOT / "scripts/Invoke-RemoteGatewayQualification.ps1",
        "-Mode",
        mode,
        "-WhatIf",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip().endswith("WhatIf only. Nothing was changed.")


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


def test_real_staged_page_is_the_whole_build_and_is_in_the_file_list(
    staged: tuple[Path, str],
) -> None:
    built = ROOT / "frontend/dist/phone/browser"
    files = json.loads((staged[0] / "manifest.json").read_text())["files"]
    web = "app/ai_assistant/gateway/web/"
    listed = {name.removeprefix(web): value for name, value in files.items() if web in name}
    assert listed == {p.name: sha256(p.read_bytes()).hexdigest() for p in built.iterdir()}
    icons = {"icon-192.png", "icon-512.png", "icon-maskable-512.png"}
    assert {"manifest.webmanifest", *icons} <= listed.keys()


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


def test_sim_failed_cleanup_shows_both_errors_with_the_original_first() -> None:
    script = (
        functions("Install-RemoteGateway")
        + """
foreach ($undo in { throw 'cleanup-error' }, { 'cleaned' | Out-Null }) {
    try { try { throw 'original-error' } catch { Undo-Setup $_ $undo } }
    catch { "$_".Replace("`n", ' | ') }
}
"""
    )
    for name in SHELLS:
        lines = shell(name, script).stdout.splitlines()
        lines = [line for line in lines if "WARNING: " not in line]
        assert lines == [
            "1. Setup failed: original-error | 2. Automatic removal also failed: cleanup-error"
            " | Some changes may remain. Run Remove-RemoteGateway.ps1.",
            "original-error",
        ]


def test_sim_only_a_checked_helper_is_trusted(tmp_path: Path) -> None:
    me = current_user_sid()
    script = (
        functions("Remove-RemoteGateway")
        + f"""
$folder = '{tmp_path / "gateway"}'
$null = New-Item -ItemType Directory $folder
$security = New-Object Security.AccessControl.DirectorySecurity
$security.SetSecurityDescriptorSddlForm('O:{me}D:P(A;OICI;FA;;;{me})(A;OICI;0x1200a9;;;BU)')
Set-Acl $folder $security
function Show($label, $trusted = @('{me}')) {{ "$label=" + (Get-HelperProblem $folder $trusted) }}
$helper = "$folder\\RemotePolicyEnforcer.exe"
Show empty
Set-Content $helper 'dummy, not a program'
$hash = (Get-FileHash $helper).Hash
Set-Content "$folder\\manifest.json" "{{`"files`":{{`"RemotePolicyEnforcer.exe`":`"$hash`"}}}}"
Show no-marker
Set-Content "$folder\\verified.sha256" (Get-FileHash "$folder\\manifest.json").Hash
Show checked
Show other-owner @('S-1-5-18', 'S-1-5-32-544')
$null = & icacls.exe $helper /grant '*S-1-5-32-545:M'
Show writable
$null = & icacls.exe $helper /reset
Add-Content $helper 'changed'
Show changed-helper
Add-Content "$folder\\manifest.json" ' '
Show changed-list
Remove-Item $folder -Recurse -Force
"""
    )
    for name in SHELLS:
        result = shell(name, script)
        assert result.returncode == 0, result.stderr
        found = dict(line.split("=", 1) for line in result.stdout.splitlines())
        assert found.pop("checked") == ""
        assert (
            "verified.sha256 is missing" in found["empty"] and found["empty"] == found["no-marker"]
        )
        assert "Others can change" in found["other-owner"]
        assert "Others can change" in found["writable"]
        assert "helper was changed" in found["changed-helper"]
        assert "file list was changed" in found["changed-list"]


def test_sim_network_state_is_absent_only_with_a_complete_list() -> None:
    full = "".join(
        f"<{part}><item><key>{{x}}</key></item></{part}>"
        for part in ("providers", "subLayers", "layers")
    )
    ours = "8A7E4F10-3C52-4B9A-9F12-00A1A5515722"
    cases = {
        f"<wfpstate>{full}</wfpstate>": "absent",
        f"<wfpstate>{full}<k>{{{ours}}}</k></wfpstate>": "present",
        f"broken {ours}": "present",
        f"<wfpstate>{full}": "unknown",
        "<wfpstate><providers/><subLayers/><layers/></wfpstate>": "unknown",
        "<other/>": "unknown",
        "The requested operation requires elevation": "unknown",
        "": "unknown",
    }
    script = functions("Remove-RemoteGateway") + "\n".join(
        f"Read-BlockState '{text}'" for text in cases
    )
    for name in SHELLS:
        assert shell(name, script).stdout.split() == list(cases.values())


@pytest.mark.parametrize("name", SHELLS)
@pytest.mark.parametrize("state", ["absent", "present", "unknown"])
def test_sim_removal_after_an_interrupted_setup(name: str, state: str, tmp_path: Path) -> None:
    """The real script on a temporary folder. The helper is a text file, so it cannot run."""
    folder = tmp_path / "gateway"
    text = (ROOT / "scripts/Remove-RemoteGateway.ps1").read_text()
    for old, new in (
        ("$name = 'AIAssistantRemoteGateway'", "$name = 'AIAssistantNoSuchService'"),
        (f"$accountSid = '{SERVICE_SID}'", "$accountSid = 'S-1-5-80-0-0-0-0-0'"),
        (
            "Join-Path ([Environment]::GetFolderPath('ProgramFiles')) "
            "'AI-Assistant Remote Gateway'",
            f"'{folder}'",
        ),
        ("[Security.Principal.WindowsBuiltInRole]::Administrator", "'Users'"),
        ("$block = Get-BlockState", f"$block = '{state}'"),
    ):
        assert text.count(old) == 1
        text = text.replace(old, new)
    script = tmp_path / "remove.ps1"
    script.write_text(text)

    def remove() -> subprocess.CompletedProcess[str]:
        return run(
            name, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script
        )

    def fill(*files: str) -> None:
        (folder / "runtime").mkdir(parents=True)
        for item in files:
            (folder / item).write_text("dummy")

    fill()  # Interrupted before the helper was copied, then after it but before the check.
    results = [remove()]
    assert not folder.exists()
    fill("RemotePolicyEnforcer.exe", "manifest.json")
    results += [remove(), remove()]  # The last one has nothing left to do.
    assert not folder.exists()
    for index, result in enumerate(results):
        output = " ".join((result.stdout + result.stderr).split())
        assert ("helper will not be run" in output) == (index < 2)
        if state == "absent":
            assert result.returncode == 0 and "a check found no network block" in output
        else:
            assert result.returncode == 1 and "a check found no" not in output
            assert ("STILL PRESENT" if state == "present" else "NOT PROVEN") in output
    fill("something-else.txt")
    assert remove().returncode == 1 and (folder / "something-else.txt").exists()


def account_probe():
    spec = importlib.util.spec_from_file_location(
        "remote_account_probe", ROOT / "scripts/remote_account_probe.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_account_probe_reports_raw_windows_codes(tmp_path: Path) -> None:
    import _winapi

    probe = account_probe()
    path = tmp_path / "file"
    path.write_text("x")
    assert probe.opened(str(path)) == probe.opened(str(tmp_path)) == "OPENED"
    assert probe.opened("C:\\System Volume Information") == "denied"
    assert probe.opened(str(tmp_path / "missing")) == "error 2"
    # Locked is not the same as denied.
    lock = _winapi.CreateFile(str(path), 0x80000000, 0, 0, 3, 0, 0)
    try:
        assert probe.opened(str(path)) == "error 32"
    finally:
        _winapi.CloseHandle(lock)
    assert probe.shared("\\\\127.0.0.1\\NoSuchShareHere") == "REACHED 67"
    with socket.create_server(("127.0.0.1", 0)) as listener:
        assert probe.connected("127.0.0.1", listener.getsockname()[1]) == "CONNECTED"


def test_sim_account_probe_classifies_every_file_sharing_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = account_probe()
    for code, expected in {
        0: "OPENED",
        5: "REACHED 5",
        1326: "REACHED 1326",
        53: "NOT REACHED 53",
        1231: "NOT REACHED 1231",
        64: "INCONCLUSIVE 64",
        10013: "INCONCLUSIVE 10013",
        -1: "INCONCLUSIVE -1",
    }.items():
        monkeypatch.setattr(probe, "open_code", lambda _, code=code: code)
        assert probe.shared("x") == expected


def test_sim_account_check_outcomes() -> None:
    """Only a complete result with every item proven is PASSED."""
    required, optional = ["C:\\p", "C:\\p\\.env"], ["C:\\home"]
    everything = required + optional
    targets = {
        "required": required,
        "optional": optional,
        "connections": [["127.0.0.1", 8000], ["::1", 8000]],
        "share": "\\\\127.0.0.1\\C$",
    }
    good = {
        "account": f"x,{SERVICE_SID}",
        "files": dict.fromkeys(everything, "denied"),
        "connections": {"127.0.0.1 port 8000": "blocked", "::1 port 8000": "blocked"},
        "name_lookup": "error 11001",
        "file_share": "NOT REACHED 53",
    }
    files = good["files"]
    refused = good["connections"] | {"::1 port 8000": "error 10061"}
    cases = [
        (good, everything, True, "PASSED", 0),
        (good, required, True, "PASSED", 1),  # An optional file is listed, not hidden.
        (good, everything[1:], True, "INCOMPLETE", 1),
        (good, [required[0], *optional], True, "INCOMPLETE", 1),
        (good | {"files": {}}, everything, True, "INCOMPLETE", 3),
        (good | {"connections": {}}, everything, True, "INCOMPLETE", 2),
        (good | {"files": files | {required[1]: "OPENED"}}, everything, True, "FAILED", 0),
        (good | {"files": files | {required[1]: "error 32"}}, everything, True, "FAILED", 0),
        (good | {"connections": refused}, everything, True, "FAILED", 0),
        (good | {"account": "someone else"}, everything, True, "FAILED", 0),
        (good | {"file_share": "OPENED"}, everything, True, "FAILED", 0),
        (good | {"file_share": "OPENED"}, required[:1], True, "FAILED", 2),
        (good | {"file_share": "REACHED 5"}, everything, True, "OWNER DECISION NEEDED", 0),
        (good | {"file_share": "INCONCLUSIVE 64"}, everything, True, "OWNER DECISION NEEDED", 0),
        (good | {"file_share": "surprise"}, everything, True, "OWNER DECISION NEEDED", 0),
        (good, everything, False, "OWNER DECISION NEEDED", 0),
        (good | {"file_share": "REACHED 5"}, required[:1], True, "INCOMPLETE", 2),
        # DNS answered is never auto-waived.
        (good | {"name_lookup": "ANSWERED"}, everything, True, "OWNER DECISION NEEDED", 0),
        # Token privilege, elevation, and Option 1 restricted LocalService checks.
        (
            good
            | {
                "token": {
                    "user_sid": "S-1-5-19",
                    "is_elevated": False,
                    "is_write_restricted": True,
                    "groups": [{"sid": SERVICE_SID, "attributes": ["enabled"]}],
                    "restricted_sids": [{"sid": SERVICE_SID}, {"sid": "S-1-5-33"}],
                    "privileges": [{"name": "SeChangeNotifyPrivilege", "enabled": True}],
                }
            },
            everything,
            True,
            "PASSED",
            0,
        ),
        (
            good
            | {
                "token": {
                    "user_sid": SERVICE_SID,
                    "is_elevated": False,
                    "is_write_restricted": False,
                    "groups": [],
                    "restricted_sids": [],
                    "privileges": [],
                }
            },
            everything,
            True,
            "FAILED",
            0,
        ),
        (
            good
            | {
                "token": {
                    "user_sid": "S-1-5-19",
                    "is_elevated": False,
                    "is_write_restricted": False,
                    "groups": [{"sid": SERVICE_SID, "attributes": ["enabled"]}],
                    "restricted_sids": [{"sid": SERVICE_SID}],
                    "privileges": [],
                }
            },
            everything,
            True,
            "FAILED",
            0,
        ),
        (
            good | {"token": {"is_elevated": True, "groups": [], "privileges": []}},
            everything,
            True,
            "FAILED",
            0,
        ),
        (
            good
            | {
                "token": {
                    "is_elevated": False,
                    "groups": [{"sid": "S-1-5-32-544", "attributes": ["enabled"]}],
                    "privileges": [],
                }
            },
            everything,
            True,
            "FAILED",
            0,
        ),
        (
            good
            | {
                "token": {
                    "is_elevated": False,
                    "groups": [],
                    "privileges": [{"name": "SeImpersonatePrivilege", "enabled": False}],
                }
            },
            everything,
            True,
            "FAILED",
            0,
        ),
    ]  # fmt: skip
    script = (
        functions("Test-RemoteGatewayAccount")
        + "$dangerousPrivileges = @('SeImpersonatePrivilege','SeBackupPrivilege')\n"
        + f"$targets = '{json.dumps(targets)}' | ConvertFrom-Json\n"
    )
    for results, existing, server, _, _ in cases:
        paths = ",".join(f"'{item}'" for item in existing)
        script += (
            f"$check = Get-CheckResult ('{json.dumps(results)}' | ConvertFrom-Json) $targets "
            f"@({paths}) "
            f"${str(server).lower()}\n"
            '"$($check.Outcome)=$($check.NotTested.Count)"\n'
        )
    for name in SHELLS:
        result = shell(name, script)
        assert result.stdout.splitlines() == [
            f"{outcome}={count}" for *_, outcome, count in cases
        ], result.stderr


def test_sim_account_check_of_tailscale() -> None:
    shares = ["\\\\100.1.1.1\\C$"]
    targets = {
        "required": ["C:\\p"],
        "optional": [],
        "connections": [["127.0.0.1", 8000]],
        "share": "\\\\127.0.0.1\\C$",
        "tailscale": {"name": "studio.example", "shares": shares},
    }
    base = {
        "account": f"x,{SERVICE_SID}",
        "files": {"C:\\p": "denied"},
        "connections": {"127.0.0.1 port 8000": "blocked"},
        "name_lookup": "error 11001",
        "file_share": "NOT REACHED 53",
    }
    good = {
        "control_read": "HTTP 401",
        "control_write": "error 5",
        "name_lookup": "error 11001",
        "shares": {shares[0]: "NOT REACHED 53"},
    }
    cases = [
        (good, "PASSED"),
        (good | {"control_read": "HTTP 200"}, "FAILED"),
        (good | {"control_write": "HTTP 412"}, "FAILED"),
        (good | {"control_write": "error reply"}, "INCOMPLETE"),
        (good | {"shares": {shares[0]: "OPENED"}}, "FAILED"),
        (good | {"shares": {shares[0]: "REACHED 5"}}, "OWNER DECISION NEEDED"),
        (good | {"shares": {}}, "INCOMPLETE"),
        (good | {"name_lookup": "ANSWERED"}, "OWNER DECISION NEEDED"),
        (None, "INCOMPLETE"),
    ]
    script = (
        functions("Test-RemoteGatewayAccount")
        + "$dangerousPrivileges = @()\n"
        + f"$targets = '{json.dumps(targets)}' | ConvertFrom-Json\n"
    )
    for tailscale, _ in cases:
        results = base | ({"tailscale": tailscale} if tailscale else {})
        script += (
            f"(Get-CheckResult ('{json.dumps(results)}' | ConvertFrom-Json) $targets @('C:\\p') "
            "$true).Outcome\n"
        )
    for name in SHELLS:
        result = shell(name, script)
        assert result.stdout.splitlines() == [outcome for _, outcome in cases], result.stderr


def test_sim_account_check_of_the_webdav_client() -> None:
    targets = {
        "required": ["C:\\p"],
        "optional": [],
        "connections": [["127.0.0.1", 8000]],
        "share": "\\\\127.0.0.1\\C$",
        "web_folder": "\\\\127.0.0.1@5\\x",
    }
    base = {
        "account": f"x,{SERVICE_SID}",
        "files": {"C:\\p": "denied"},
        "connections": {"127.0.0.1 port 8000": "blocked"},
        "name_lookup": "error 11001",
        "file_share": "NOT REACHED 53",
    }
    cases = [
        ({"web_folder": "NOT REACHED 53"}, "$false", "PASSED"),
        ({"web_folder": "NOT REACHED 53"}, "$true", "OWNER DECISION NEEDED"),
        ({}, "$false", "INCOMPLETE"),
    ]
    script = (
        functions("Test-RemoteGatewayAccount")
        + "$dangerousPrivileges = @()\n"
        + f"$targets = '{json.dumps(targets)}' | ConvertFrom-Json\n"
    )
    for result, accepted, _ in cases:
        script += (
            f"(Get-CheckResult ('{json.dumps(base | result)}' | ConvertFrom-Json) $targets "
            f"@('C:\\p') $true @{{ web_accepted = {accepted} }}).Outcome\n"
        )
    for name in SHELLS:
        result = shell(name, script)
        assert result.stdout.splitlines() == [outcome for *_, outcome in cases], result.stderr


def test_sim_account_check_indirect_smb_and_synthetic_outcomes() -> None:
    """Indirect SMB openings, synthetic leaks, write-restriction, and cred-proof checks."""
    required = ["C:\\p\\.env"]
    targets = {
        "required": required,
        "optional": [],
        "installed_write": ["C:\\gw\\gateway.json"],
        "installed_smb_write": ["\\\\127.0.0.1\\C$\\gw\\gateway.json"],
        "smb_credential_proof": ["\\\\127.0.0.1\\C$\\gw\\gateway.json"],
        "write_restriction_checks": {
            "d_root_create": "D:\\x.tmp",
            "localservice_profile_create": "C:\\Windows\\ServiceProfiles\\LocalService\\x.tmp",
        },
        "shares": ["\\\\127.0.0.1\\C$", "\\\\127.0.0.1\\Users"],
        "indirect_files": ["\\\\127.0.0.1\\D$\\p\\.env"],
        "synthetic_share": "\\\\127.0.0.1\\P4Stage1BSyntheticNoSuchShare",
        "synthetic": {
            "direct_file": "x",
            "smb_file": "y",
            "direct_create": "z",
            "smb_create": "w",
            "canary": "c",
        },
        "connections": [["127.0.0.1", 8000]],
        "share": "\\\\127.0.0.1\\C$",
    }
    clean = {
        "account": SERVICE_SID,
        "files": {"C:\\p\\.env": "denied"},
        "installed_write": {"C:\\gw\\gateway.json": "denied"},
        "installed_smb_write": {"\\\\127.0.0.1\\C$\\gw\\gateway.json": "NOT REACHED 53"},
        "smb_credential_proof": {"\\\\127.0.0.1\\C$\\gw\\gateway.json": "NOT REACHED 53"},
        "write_restriction_checks": {
            "d_root_create": "denied",
            "localservice_profile_create": "denied",
        },
        "shares": {"\\\\127.0.0.1\\C$": "NOT REACHED 53", "\\\\127.0.0.1\\Users": "NOT REACHED 53"},
        "indirect_files": {"\\\\127.0.0.1\\D$\\p\\.env": "NOT REACHED 53"},
        "synthetic_share": "NOT REACHED 53",
        "synthetic": {
            "direct_read": "denied",
            "direct_write": "denied",
            "direct_create": "denied",
            "smb_read": "NOT REACHED 53",
            "smb_write": "NOT REACHED 53",
            "smb_create": "NOT REACHED 53",
        },
        "connections": {"127.0.0.1 port 8000": "blocked"},
        "name_lookup": "error 11001",
        "file_share": "NOT REACHED 53",
    }
    cases = [
        (clean, {}, "PASSED"),
        (clean | {"installed_write": {"C:\\gw\\gateway.json": "OPENED"}}, {}, "FAILED"),
        (clean | {"indirect_files": {"\\\\127.0.0.1\\D$\\p\\.env": "OPENED"}}, {}, "FAILED"),
        (
            clean | {"indirect_files": {"\\\\127.0.0.1\\D$\\p\\.env": "REACHED 5"}},
            {},
            "OWNER DECISION NEEDED",
        ),
        (
            clean | {"smb_credential_proof": {"\\\\127.0.0.1\\C$\\gw\\gateway.json": "OPENED"}},
            {},
            "FAILED",
        ),
        (
            clean | {"smb_credential_proof": {"\\\\127.0.0.1\\C$\\gw\\gateway.json": "REACHED 5"}},
            {},
            "OWNER DECISION NEEDED",
        ),
        (
            clean
            | {
                "write_restriction_checks": {
                    "d_root_create": "CREATE_SUCCEEDED",
                    "localservice_profile_create": "denied",
                }
            },
            {},
            "FAILED",
        ),
        (
            clean
            | {
                "write_restriction_checks": {
                    "d_root_create": "denied",
                    "localservice_profile_create": "CREATE_SUCCEEDED",
                }
            },
            {},
            "FAILED",
        ),
        (clean | {"synthetic": clean["synthetic"] | {"smb_read": "READ_MATCHED"}}, {}, "FAILED"),
        (
            clean | {"synthetic": clean["synthetic"] | {"smb_write": "WRITE_SUCCEEDED"}},
            {},
            "FAILED",
        ),
        (
            clean | {"synthetic": clean["synthetic"] | {"direct_create": "CREATE_SUCCEEDED"}},
            {},
            "FAILED",
        ),
        (clean | {"shares": clean["shares"] | {"\\\\127.0.0.1\\C$": "OPENED"}}, {}, "FAILED"),
        (clean | {"shares": clean["shares"] | {"\\\\127.0.0.1\\Users": "OPENED"}}, {}, "FAILED"),
        (clean | {"synthetic_share": "REACHED 67"}, {}, "OWNER DECISION NEEDED"),
        (clean, {"v4_accepted": True}, "FAILED"),
    ]
    script = (
        functions("Test-RemoteGatewayAccount")
        + "$dangerousPrivileges = @('SeImpersonatePrivilege','SeBackupPrivilege')\n"
        + f"$targets = '{json.dumps(targets)}' | ConvertFrom-Json\n"
    )
    for results, proof, _ in cases:
        proof_ps = "@{" + ";".join(f"{k}=${str(v).lower()}" for k, v in proof.items()) + "}"
        script += (
            f"$check = Get-CheckResult ('{json.dumps(results)}' | ConvertFrom-Json) $targets "
            f"@('C:\\p\\.env') $true {proof_ps}\n"
            "$check.Outcome\n"
        )
    # Regression test: Get-OptionalProp must work on PowerShell [ordered]@{} (IDictionary).
    script += (
        "$dictTargets = [ordered]@{ required = @('C:\\p\\.env'); optional = @(); "
        "shares = @('\\\\127.0.0.1\\C$'); connections = @(,@('127.0.0.1', 8000)); "
        "share = '\\\\127.0.0.1\\C$' }\n"
        f"$badShare = '{json.dumps(clean | {'shares': {'\\\\127.0.0.1\\C$': 'OPENED'}})}' "
        "| ConvertFrom-Json\n"
        "$dictCheck = Get-CheckResult $badShare $dictTargets @('C:\\p\\.env') $true @{}\n"
        "$dictCheck.Outcome\n"
    )
    expected = [outcome for _, _, outcome in cases] + ["FAILED"]
    for name in SHELLS:
        result = shell(name, script)
        assert result.stdout.splitlines() == expected, result.stderr


def test_real_account_probe_token_and_synthetic_helpers(tmp_path: Path) -> None:
    probe = account_probe()
    token = probe.inspect_token()
    assert token["user_sid"] == current_user_sid()
    assert isinstance(token["groups"], list) and len(token["groups"]) > 0
    assert isinstance(token["privileges"], list) and len(token["privileges"]) > 0
    assert isinstance(token["is_app_container"], bool)
    assert "S-1-16-" in token["integrity_level"]

    canary_file = tmp_path / "canary.txt"
    canary_file.write_text("SYNTH-CANARY-123", encoding="ascii")
    assert probe.synthetic_read(str(canary_file), "SYNTH-CANARY-123") == "READ_MATCHED"
    assert probe.synthetic_write(str(canary_file)) == "WRITE_SUCCEEDED"
    created = tmp_path / "new.txt"
    assert probe.synthetic_create(str(created)) == "CREATE_SUCCEEDED"
    assert not created.exists()
    probe_bounds = probe._check_buffer_bounds
    probe_bounds(1, 8, 16, 24)
    probe_bounds(0, 8, 16, 8)
    for bad in ((1, 8, 16, 23), (-1, 8, 16, 64), (1, 8, 0, 64), (2**31, 8, 16, 1024)):
        with pytest.raises(OSError):
            probe_bounds(*bad)
    assert probe.looked_up("invalid.invalid", timeout=3.0).startswith("error ")


def test_real_no_reparse_in_tree_rejects_child_junction(tmp_path: Path) -> None:
    root = tmp_path / "check"
    out = root / "out"
    target = tmp_path / "outside"
    out.mkdir(parents=True)
    target.mkdir()
    junction = out / "planted"
    mklink = run("cmd", "/c", "mklink", "/J", junction, target)
    assert mklink.returncode == 0, mklink.stderr
    try:
        for script_name in (
            "Test-RemoteGatewayAccount",
            "Install-RemoteGateway",
            "Remove-RemoteGateway",
        ):
            ps = (
                functions(script_name)
                + f"""
$threw = $false
try {{ Assert-NoReparseInTree '{root}' }} catch {{ $threw = "$_" -like '*reparse point*' }}
$threw
"""
            )
            for name in SHELLS:
                res = shell(name, ps)
                assert res.returncode == 0, res.stderr
                assert res.stdout.strip() == "True", (script_name, name, res.stdout)
    finally:
        run("cmd", "/c", "rmdir", junction)


def test_real_probe_sha256_required_without_whatif() -> None:
    test_script = (ROOT / "scripts/Test-RemoteGatewayAccount.ps1").read_text(encoding="ascii")
    qual_script = (ROOT / "scripts/Invoke-RemoteGatewayQualification.ps1").read_text(
        encoding="ascii"
    )
    assert "Give -ProbeSha256" in test_script
    assert "if ($ProbeSha256 -and $script:copiedProbeSha256" not in test_script
    assert "Mode $Mode requires -ProbeSha256." in qual_script
    assert "if ($ProbeSha256 -and $actualProbeSha" not in qual_script
    # Direct source contract: both mandatory checks run before any probe copy or execution.
    assert test_script.index("Give -ProbeSha256") < test_script.index("Copy-Item -LiteralPath")
    assert qual_script.index("Mode $Mode requires -ProbeSha256.") < qual_script.index(
        "Invoke-Bounded $helperPath"
    )
    # Non-admin -WhatIf still succeeds without -ProbeSha256.
    for name in SHELLS:
        res = run(
            name,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            ROOT / "scripts/Invoke-RemoteGatewayQualification.ps1",
            "-Mode",
            "AdminProbe",
            "-WhatIf",
        )
        assert res.returncode == 0, res.stderr
        assert res.stdout.rstrip().endswith("WhatIf only. Nothing was changed.")


def test_sim_account_script_safety_guards() -> None:
    script = (
        functions("Test-RemoteGatewayAccount")
        + """
ConvertTo-AdminUnc 'D:\\AI-Assistant\\.env' '127.0.0.1'
ConvertTo-AdminUnc 'C:\\Users\\Ahmad' 'localhost'
(Format-CleanupFailure 'orig-err' @('clean-1', 'clean-2')).Replace("`n", ' | ')
"""
    )
    for name in SHELLS:
        result = shell(name, script)
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == [
            "\\\\127.0.0.1\\D$\\AI-Assistant\\.env",
            "\\\\localhost\\C$\\Users\\Ahmad",
            "1. Check failed: orig-err | 2. Cleanup failed: clean-1 | clean-2",
        ]


def test_sim_removal_order_keeps_the_block_until_the_service_is_gone() -> None:
    install = (ROOT / "scripts/Install-RemoteGateway.ps1").read_text()
    assert install.index("--install-policy-v1") < install.index('"create $name')
    assert install.index('"create $name') < install.index('"sidtype $name restricted"')
    assert "NT AUTHORITY\\LocalService" in install
    remove = (ROOT / "scripts/Remove-RemoteGateway.ps1").read_text()
    assert "S-1-5-80-" in remove
    order = [remove.index(text) for text in ("$sc stop", "$sc delete", "--remove-policy-v1")]
    assert order == sorted(order) and order[-1] < remove.rindex("Remove-Item")
    assert remove.rindex("Remove-Item") < remove.index("Remove-CimInstance")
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
    """No running service, process, pipe or port on this laptop while remote access is off."""
    assert host.WindowsService().pid() is None
    assert host.listeners(GATEWAY_PORT) == []
    assert not [name for name in os.listdir("\\\\.\\pipe\\") if "ai-assistant-remote" in name]
    result = shell(
        "powershell",
        "@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and "
        "$_.CommandLine -like '*-m ai_assistant.gateway*' }).Count",
    )
    assert result.stdout.strip() == "0"
