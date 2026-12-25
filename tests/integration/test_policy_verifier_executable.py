"""Exercise the built Windows verifier without installing policy or starting inference."""

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.runtime.policy_verifier import Query, _exchange

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def executable(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if os.name != "nt":
        pytest.skip("The verifier targets Windows x64.")
    output = tmp_path_factory.mktemp("verifier-build")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/build_policy_verifier.py"),
            "--output-dir",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=65,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return output / "PolicyVerifier.exe"


def invoke(executable: Path, *arguments: str, body: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(executable), *arguments], input=body, capture_output=True, timeout=8, check=False
    )


def test_built_verifier_hashes_real_files_and_detects_substitution(executable, tmp_path):
    artifact = tmp_path / "weights.fixture"
    artifact.write_bytes(b"approved")
    original = invoke(executable, "--hash-file-v1", str(artifact))
    assert original.returncode == 0, original.stderr
    assert json.loads(original.stdout) == {
        "length": 8,
        "sha256": sha256(b"approved").hexdigest(),
    }
    artifact.write_bytes(b"replaced")
    substitute = invoke(executable, "--hash-file-v1", str(artifact))
    assert substitute.returncode == 0
    assert json.loads(substitute.stdout)["sha256"] != json.loads(original.stdout)["sha256"]


def test_built_verifier_reports_current_host_and_process(executable):
    host = invoke(executable, "--host-id-v1")
    assert host.returncode == 0
    assert len(json.loads(host.stdout)["host"]) == 64
    process = invoke(executable, "--inspect-process-v1", str(os.getpid()))
    assert process.returncode == 0, process.stderr
    observed = json.loads(process.stdout)
    assert observed["pid"] == os.getpid() and observed["created"] > 0
    assert len(observed["image_sha256"]) == 64


@pytest.mark.parametrize(
    "operation,subject",
    [
        ("ollama", "qwen3:0.6b-q4_K_M"),
        ("ollama_screening", "qwen3:0.6b-q4_K_M"),
    ],
)
def test_built_verifier_and_real_python_client_deny_uncommissioned_scopes(
    executable, operation, subject
):
    query = Query(nonce="a" * 64, operation=operation, subject=subject, digest="b" * 64)
    # Exercise the transport directly. Building a fixture executable in temp confers no trust.
    with pytest.raises(GatewayError, match="EFFECTIVE_ISOLATION_UNPROVEN"):
        _exchange(executable, query)


@pytest.mark.parametrize(
    "operation,subject",
    [
        ("voice_qualification", "voice"),
        ("voice_ready", "voice"),
        ("voice_child", str(ROOT / "vendor" / "whisper-cpp-v1.8.4-lpac" / "whisper-cli.exe")),
        ("direct_screen_manifest", "qwen2.5:1.5b-instruct-q4_K_M"),
        ("direct_chat_manifest", "qwen2.5:1.5b-instruct-q4_K_M"),
        ("direct_isolation", "qwen2.5:1.5b-instruct-q4_K_M"),
    ],
)
def test_standalone_voice_and_direct_bypass_legacy_wfp_and_fail_closed_uncommissioned(
    executable, operation, subject
):
    query = Query(
        nonce="a" * 64,
        operation=operation,
        subject=subject,
        digest="b" * 64,
        process_id=str(os.getpid()) if operation == "direct_isolation" else None,
    )
    with pytest.raises(GatewayError, match="COMMISSIONING_ARTIFACT_MISSING"):
        _exchange(executable, query)


def test_audit_mode_never_returns_an_admission_proof(executable):
    query = dict(nonce="a" * 64, operation="voice_ready", subject="voice", digest="b" * 64)
    result = invoke(executable, "--audit-stdin-v1", body=json.dumps(query).encode())
    assert result.returncode == 1
    response = json.loads(result.stdout)
    assert response["nonce"] == query["nonce"]
    assert response["denied"] in {
        "COMMISSIONING_ARTIFACT_MISSING",
        "OBSERVATION_UNAVAILABLE",
        "EFFECTIVE_ISOLATION_UNPROVEN",
    }


def test_compiled_verifier_sdk_flags_and_unconditional_release_gate(executable, tmp_path):
    # Inspect the actual compiled constants and invoke the release gate without
    # BFE, protected files, owner receipts, or a network-capable fixture.
    source = tmp_path / "ContractProbe.cs"
    source.write_text(
        r"""using System;
using System.Reflection;
class ContractProbe {
    static int Main(string[] args) {
        var assembly = Assembly.Load(System.IO.File.ReadAllBytes(args[0]));
        var flags = BindingFlags.NonPublic | BindingFlags.Static;
        var inspection = assembly.GetType("Assistant.PolicyVerifier.WindowsInspection", true);
        if ((uint)inspection.GetField("FilterPersistent", flags).GetRawConstantValue() != 1)
            return 10;
        if ((uint)inspection.GetField("FilterClearActionRight", flags).GetRawConstantValue() != 8)
            return 11;
        var qualification = assembly.GetType("Assistant.PolicyVerifier.Qualification", true);
        try {
            qualification.GetMethod("RequireCommissionedIsolation", flags).Invoke(null, null);
            return 12;
        } catch (TargetInvocationException failure) {
            return failure.InnerException.Message == "EFFECTIVE_ISOLATION_UNPROVEN" ? 0 : 13;
        }
    }
}""",
        encoding="utf-8",
    )
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    probe = tmp_path / "ContractProbe.exe"
    build = subprocess.run(
        [str(framework / "csc.exe"), "/nologo", "/platform:x64", f"/out:{probe}", str(source)],
        capture_output=True,
        timeout=65,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    result = invoke(probe, str(executable))
    assert result.returncode == 0, result.stdout + result.stderr


def test_built_verifier_rejects_duplicate_fields_and_oversize_stdin(executable):
    malformed = b'{"nonce":"a","nonce":"b","operation":"ollama","subject":"qwen3:a","digest":"x"}'
    for payload, reason in ((malformed, b"QUERY_INVALID"), (b" " * 2049, b"INPUT_LIMIT")):
        result = invoke(executable, "--verify-stdin-v1", body=payload)
        assert result.returncode == 1 and not result.stdout
        assert result.stderr.strip() == reason


def test_built_policy_enforcer_exposes_legacy_gaps_and_refuses_install(tmp_path_factory):
    if os.name != "nt":
        pytest.skip("The policy enforcer targets Windows x64.")
    output = tmp_path_factory.mktemp("enforcer-build")
    build = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/build_policy_enforcer.py"),
            "--output-dir",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=65,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    enforcer = output / "PolicyEnforcer.exe"
    binaries = {name: output / f"{name}.exe" for name in ("ollama", "whisper", "sapi_host")}
    for binary in binaries.values():
        binary.write_bytes(b"MZfixture")
    plan = invoke(
        enforcer,
        "--describe-plan-v1",
        "--ollama",
        str(binaries["ollama"]),
        "--whisper",
        str(binaries["whisper"]),
        "--sapi-host",
        str(binaries["sapi_host"]),
        "--owner-sid",
        "S-1-5-21-1000-2000-3000-1001",
    )
    assert plan.returncode == 0, plan.stderr
    parsed = json.loads(plan.stdout)
    assert parsed["sublayer_weight"] == 65535
    assert parsed["filter_flags"] == 0x1  # PERSISTENT, not BOOTTIME (0x2).
    assert parsed["filter_count"] == 23
    assert sum(1 for f in parsed["filters"] if f["action"] == "permit") == 5
    assert parsed["commissioning_allowed"] is False
    assert parsed["denial"] == "WFP_POLICY_NOT_COMMISSIONABLE"
    # Check the complete six-layer matrix, not just a filter count. These are
    # legacy diagnostics, explicitly unsuitable for installation/admission.
    layers = {
        "c38d57d1-05a7-4c33-904f-7fbceee60e82",
        "4a72393b-319f-44bc-84c3-ba54dcb3b6b4",
        "e1cd9fe7-f4b5-4273-96c0-592e487b8650",
        "a3b42c97-9f04-4672-b87e-cee9c483257f",
        "88bb5dad-76d7-4227-9c71-df0a3ed7be7e",
        "7ac9de24-17dd-4814-b4bd-a9fbc95a321b",
    }
    for subject in ("ollama", "whisper", "sapi_host"):
        blocks = [
            f for f in parsed["filters"] if f["subject"] == subject and f["action"] == "block"
        ]
        assert {f["layer"] for f in blocks} == layers
        assert all(f["binary_path"] == str(binaries[subject]) for f in blocks)
    # A different runner image has no AppId coverage. A loopback connect permit
    # describes a destination port range, with no peer image/identity predicate.
    assert not any(f["binary_path"].endswith("llama-server.exe") for f in parsed["filters"])
    connect_permits = [f for f in parsed["filters"] if f["action"] == "permit" and f["remote_port"]]
    assert len(connect_permits) == 1
    assert (connect_permits[0]["range_low"], connect_permits[0]["range_high"]) == (49152, 65535)
    install = invoke(
        enforcer,
        "--install-policy-v1",
        "--ollama",
        str(binaries["ollama"]),
        "--whisper",
        str(binaries["whisper"]),
        "--sapi-host",
        str(binaries["sapi_host"]),
        "--owner-sid",
        "S-1-5-21-1000-2000-3000-1001",
    )
    assert install.returncode == 1
    assert b"WFP_POLICY_NOT_COMMISSIONABLE" in install.stderr
    # No identities, valid files, or administrator token are needed to reach
    # the release gate; it precedes all BFE access and the old installation path.
    denied = invoke(enforcer, "--install-policy-v1")
    assert denied.returncode == 1
    assert denied.stderr.strip() == b"WFP_POLICY_NOT_COMMISSIONABLE"


def test_built_sapi_host_rejects_invalid_stdin_and_job_restricts_children(tmp_path_factory):
    if os.name != "nt":
        pytest.skip("SapiHost targets Windows x64.")
    import asyncio

    from ai_assistant.runtime.windows_job import WindowsJob

    output = tmp_path_factory.mktemp("sapi-build")
    build = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/build_sapi_host.py"),
            "--output-dir",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=65,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    sapi_host = output / "SapiHost.exe"
    bad = invoke(sapi_host, body=b'{"voice":"bad","output":"bad","text":"hi"}\n')
    assert bad.returncode == 1

    base_python = Path(getattr(sys, "_base_executable", sys.executable)).resolve(strict=True)

    async def spawn_benign() -> int:
        job = WindowsJob(
            base_python,
            ("-I", "-B", "-c", "import sys; sys.exit(0)"),
            output,
            restrict_children=True,
        )
        try:
            return await job.wait()
        finally:
            await job.cleanup()

    async def spawn_restricted() -> int:
        job = WindowsJob(
            base_python,
            (
                "-I",
                "-B",
                "-c",
                (
                    "import subprocess, sys; "
                    "subprocess.run([sys.executable, '-c', 'pass'], check=True)"
                ),
            ),
            output,
            restrict_children=True,
        )
        try:
            return await job.wait()
        finally:
            await job.cleanup()

    assert asyncio.run(spawn_benign()) == 0
    assert asyncio.run(spawn_restricted()) != 0


def test_direct_isolation_verifier_rejects_uncommissioned_host_and_inspects_real_lpac(
    executable: Path, tmp_path: Path
) -> None:
    if os.name != "nt":
        pytest.skip("LPAC verifier targets Windows x64.")
    import shutil
    from threading import Event

    from ai_assistant.llm.direct_eval import lpac_minimal_env
    from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
    from ai_assistant.tools.windows_lpac import WindowsLpac

    # 1. Uncommissioned direct_isolation must fail closed cleanly (not via Ollama WFP gate).
    query = Query(
        nonce="a" * 64,
        operation="direct_isolation",
        subject="qwen2.5:1.5b-instruct-q4_K_M",
        digest="b" * 64,
        process_id=str(os.getpid()),
    )
    with pytest.raises(GatewayError, match="COMMISSIONING_ARTIFACT_MISSING"):
        _exchange(executable, query)

    # 2. Host Python process fails LPAC check with LPAC_TOKEN_MISMATCH.
    non_lpac = invoke(executable, "--inspect-lpac-process-v1", str(os.getpid()), "any")
    assert non_lpac.returncode == 1
    assert non_lpac.stderr.strip() == b"LPAC_TOKEN_MISMATCH"

    # 3. Real LPAC DirectWorker.exe process passes exact OS inspection when suspended/running
    #    and fails on SID mismatch.
    worker_src = ROOT / "vendor" / "direct-worker" / "DirectWorker.exe"
    if not worker_src.is_file():
        pytest.skip("DirectWorker.exe not provisioned on this machine.")

    observed_good: dict[str, object] = {}
    observed_bad_sid_rc: list[int] = []
    boundary = WindowsLpac()
    try:
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(prefix="pv-lpac-") as td:
            staged_dir = Path(td).resolve()
            boundary.grant_read(staged_dir)
            staged_worker = staged_dir / "DirectWorker.exe"
            shutil.copyfile(worker_src, staged_worker)
            boundary.grant_read(staged_worker)

            def check_suspended(pid: int) -> None:
                res = invoke(executable, "--inspect-lpac-process-v1", str(pid), boundary.sid_text)
                assert res.returncode == 0, res.stderr.decode(errors="replace")
                observed_good.update(json.loads(res.stdout))
                bad_sid = "S-1-15-2-1-1-1-1-1-1-1"
                bad_res = invoke(executable, "--inspect-lpac-process-v1", str(pid), bad_sid)
                observed_bad_sid_rc.append(bad_res.returncode)
                assert bad_res.stderr.strip() == b"LPAC_SID_MISMATCH"

            cancel = Event()
            boundary._run_streams(
                staged_worker,
                (),
                staged_dir,
                lpac_minimal_env(staged_dir),
                timeout=5,
                payload=b"BAD0",
                cancelled=cancel,
                before_resume=check_suspended,
            )
    finally:
        boundary.close_profile()

    assert observed_good["lpac_enforced"] is True
    assert observed_good["capabilities_count"] == 0
    assert observed_good["no_child_process"] is True
    assert observed_good["in_job"] is True
    assert observed_good["zero_sockets"] is True
    assert observed_good["elevated"] is False
    assert observed_good["app_container_sid"] == boundary.sid_text
    assert observed_bad_sid_rc == [1]

    # 4. Verify GGUF chat_template digest extraction against real 1.5B store if present.
    store = default_model_store()
    if store is not None:
        try:
            inv = inspect_inventory(store, "qwen2.5:1.5b-instruct-q4_K_M", hash_blobs=False)
            blob = store / "blobs" / f"sha256-{inv.model_sha256}"
            tmpl = invoke(executable, "--gguf-template-v1", str(blob))
            assert tmpl.returncode == 0, tmpl.stderr
            assert (
                json.loads(tmpl.stdout)["template_sha256"]
                == "d5495a1e5db0611132a97e46a65dbb64a642a499421228b9c8b93229097fa9a4"
            )
        except GatewayError:
            pass
