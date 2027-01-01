"""Compile production removal orchestration with a fake API; never call BFE."""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def removal_probe(tmp_path_factory):
    if os.name != "nt":
        pytest.skip("Windows .NET Framework compiler required.")
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    executable = tmp_path_factory.mktemp("removal-fake") / "RemovalFake.exe"
    build = subprocess.run(
        [
            str(framework / "csc.exe"),
            "/nologo",
            "/platform:x64",
            "/langversion:5",
            "/warnaserror+",
            "/main:FakeRemoval",
            f"/out:{executable}",
            f"/reference:{framework / 'System.Web.Extensions.dll'}",
            *(str(path) for path in (ROOT / "native/policy-enforcer").glob("*.cs")),
            str(ROOT / "tests/fixtures/wfp_removal_fake.cs"),
        ],
        capture_output=True,
        timeout=65,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    return executable


@pytest.mark.parametrize(
    "scenario,outcome,abort",
    [
        ("Success", "PARTIAL_CLEANUP", False),
        ("Repeat", "PARTIAL_CLEANUP", False),
        ("Open", "REMOVAL_FAILED", False),
        ("Begin", "REMOVAL_FAILED", False),
        ("Timeout", "REMOVAL_FAILED", False),
        ("MissingFilter", "PARTIAL_CLEANUP", False),
        ("WrongMissing", "REMOVAL_FAILED", True),
        ("CreateEnumeration", "REMOVAL_FAILED", True),
        ("Enumerate", "REMOVAL_FAILED", True),
        ("Enumerate+DestroyEnumeration", "REMOVAL_FAILED", True),
        ("DestroyEnumeration", "REMOVAL_FAILED", True),
        ("DeleteFilter", "REMOVAL_FAILED", True),
        ("DeleteSublayer", "REMOVAL_FAILED", True),
        ("DeleteProvider", "REMOVAL_FAILED", True),
        ("Commit", "POLICY_STATE_UNKNOWN", True),
        ("DeleteFilter+Abort", "POLICY_STATE_UNKNOWN", True),
        ("Verify", "POLICY_STATE_UNKNOWN", False),
        ("BeginRead", "POLICY_STATE_UNKNOWN", False),
        ("CommitRead", "POLICY_STATE_UNKNOWN", False),
        ("Verify+AbortRead", "POLICY_STATE_UNKNOWN", False),
        ("Remains", "POLICY_STATE_UNKNOWN", False),
        ("Close", "POLICY_STATE_UNKNOWN", False),
    ],
)
def test_removal_failure_and_cleanup_outcomes(removal_probe, scenario, outcome, abort):
    run = subprocess.run([str(removal_probe), scenario], capture_output=True, timeout=8)
    assert run.returncode == 0, run.stderr
    data = json.loads(run.stdout)
    result, calls = data["result"], data["calls"]
    assert result["outcome"] == outcome
    assert result["engine_acl_restored"] is False
    assert "removed" not in result
    assert ("Abort" in calls) is abort
    assert calls[-1] == ("Open" if scenario == "Open" else "Close")
    if scenario == "DeleteFilter+Abort":
        assert len(result["errors"]) == 2
        assert "FwpmFilterDeleteByKey0:0x00000005" in result["errors"]
        assert "FwpmTransactionAbort0:0x00000005" in result["errors"]
    if scenario == "Timeout":
        assert result["errors"] == ["FwpmTransactionBegin0:0x80320012"]
    if scenario == "Verify+AbortRead":
        assert "Verify:0x00000005" in result["errors"][0]
        assert "FwpmTransactionAbort0(read):0x00000005" in result["errors"][0]
    if scenario in {"Verify", "CommitRead", "Verify+AbortRead"}:
        assert "AbortRead" in calls
    if scenario == "Repeat":
        assert data["again"]["outcome"] == outcome
        assert calls.count("DeleteFilter") == 1
        assert calls.count("Close") == 2
    if scenario == "Enumerate+DestroyEnumeration":
        assert "FwpmFilterEnum0:0x00000005" in result["errors"][0]
        assert "FwpmFilterDestroyEnumHandle0:0x00000005" in result["errors"][0]
    if "Enumerate" in calls:
        assert "DestroyEnumeration" in calls
    if scenario == "Success":
        assert calls == [
            "Open",
            "Begin",
            "CreateEnumeration",
            "Enumerate",
            "DestroyEnumeration",
            "DeleteFilter",
            "DeleteSublayer",
            "DeleteProvider",
            "Commit",
            "BeginRead",
            "Verify",
            "CommitRead",
            "Close",
        ]
        assert result["policy_objects_absent"] is True
