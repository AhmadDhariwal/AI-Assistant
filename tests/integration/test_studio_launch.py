"""Offline PowerShell routing, clean stop and rollback in an isolated shell."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fixture_process import run_fixture
from test_sqlite_storage import protected  # noqa: F401


def test_managed_mock(protected: Path) -> None:  # noqa: F811
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Requires a local loopback listener")
    shell = shutil.which("powershell.exe")
    assert shell
    root = protected / "Studio fixture"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    for name in ("Studio.ps1", "Read-StudioCommand.ps1"):
        shutil.copyfile(Path("scripts") / name, scripts / name)
    studio = scripts / "Studio.ps1"
    studio.write_text(
        studio.read_text(encoding="utf-8").replace(
            "AI-Assistant-Studio-", "AI-Assistant-Studio-Fixture-" + uuid4().hex + "-"
        ),
        encoding="utf-8",
    )
    source = Path("scripts/Start-LocalAssistant.ps1").read_text(encoding="utf-8")
    source = source.replace(
        r"Join-Path $launcherRoot '.venv\Scripts\python.exe'",
        "'" + sys.executable.replace("'", "''") + "'",
    )
    # As in test_browser_chat, bind port zero and retain the canonical Host header.
    (root / "isolated.py").write_text(
        """
import runpy
from pathlib import Path
from ai_assistant.api import listener

bind = listener._bind_listener
def isolated(host, port):
    sock = bind(host, 0)
    Path("fixture-port").write_text(str(sock.getsockname()[1]), encoding="ascii")
    return sock
listener._bind_listener = isolated
runpy.run_module("ai_assistant.api", run_name="__main__")
""",
        encoding="ascii",
    )
    source = source.replace("'-m', 'ai_assistant.api', $Action", "'isolated.py', $Action")
    source = source.replace(
        "$loopback + 'health'",
        "'http://127.0.0.1:' + [IO.File]::ReadAllText("
        "(Join-Path $launcherRoot 'fixture-port')) + '/health'",
    )
    assert "'isolated.py', $Action" in source and "$loopback + 'health'" not in source
    (scripts / "Start-LocalAssistant.ps1").write_text(source, encoding="utf-8-sig")
    result = run_fixture(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(scripts / "Studio.ps1"),
            "mp",
            "-NoBrowser",
        ],
        cwd=root,
        env={"SystemRoot": os.environ["SystemRoot"], "TEMP": str(root), "TMP": str(root)},
        timeout=60,
        input="stop\n",
    )
    assert result.returncode == 0, result.stderr
    assert "Assistant ready" in result.stdout
    assert "One-use pairing code" not in result.stdout
    assert (root / "data/studio-mock.db").exists()
    assert not (root / "data/assistant.db").exists()


def test_launch(tmp_path: Path) -> None:
    shell = shutil.which("powershell.exe")
    if not shell:
        pytest.skip("Requires Windows PowerShell")
    folder = tmp_path / "checkout with spaces"
    folder.mkdir()
    for name in ("Studio.ps1", "Studio.psm1", "Read-StudioCommand.ps1"):
        shutil.copyfile(Path("scripts") / name, folder / name)
    check = folder / "verify.ps1"
    check.write_text(
        r"""
$ErrorActionPreference = 'Stop'
function hp { 'preserved' }
Import-Module (Join-Path $PSScriptRoot Studio.psm1) -NoClobber
if ((hp) -ne 'preserved') { throw 'conflict' }
ap-help
if ((ap-mp -PlanOnly).Launcher -notlike '*Start-LocalAssistant.ps1') { throw 'fallback' }
$expected = @{lp='Direct';clp='Live';hp='Unified';mp='Local'}
foreach ($mode in $expected.Keys) {
    $result = & .\Studio.ps1 $mode -PlanOnly
    if ($result.Launcher -ne (Join-Path $PSScriptRoot "Start-$($expected[$mode])Assistant.ps1")) {
        throw 'routing'
    }
    if ($mode -eq 'mp' -and $result.Options.DatabaseUrl -ne 'sqlite:///./data/studio-mock.db') {
        throw 'mock isolation'
    }
    if (($mode -eq 'hp') -ne [bool]$result.Options.Hybrid) { throw 'hybrid' }
    if (($mode -eq 'lp') -ne [bool]$result.Options.Production) { throw 'direct' }
}
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = "Local\AI-Assistant-Studio-$sid"
$created = $false
$guard = [Threading.EventWaitHandle]::new($false,'ManualReset',$name,[ref]$created)
if (!$created) { throw 'test requires no active Studio' }
try {
    try { & .\Studio.ps1 mp; throw 'duplicate accepted' }
    catch { if ($_.Exception.Message -notlike 'Studio is already*') { throw } }
    $signal = [Threading.EventWaitHandle]::new($false,'ManualReset',"$name-mp",[ref]$created)
    if (!$created) { throw 'unexpected instance' }
    try {
        ap-stop
        if (!$signal.WaitOne(100)) { throw 'missing stop request' }
    } finally { $signal.Dispose() }
} finally { $guard.Dispose() }
Remove-Module Studio
if ((hp) -ne 'preserved') { throw 'conflict' }
if (Get-Command ap-help -ErrorAction SilentlyContinue) { throw 'rollback' }
""",
        encoding="ascii",
    )
    prefix = "AI-Assistant-Studio-Fixture-" + uuid4().hex + "-"
    for file in (folder / "Studio.ps1", check):
        file.write_text(
            file.read_text(encoding="utf-8").replace("AI-Assistant-Studio-", prefix),
            encoding="utf-8",
        )
    subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-File", str(check)],
        cwd=folder,
        timeout=45,
        check=True,
    )
