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
        ("voice_qualification", "voice"),
    ],
)
def test_built_verifier_and_real_python_client_deny_uncommissioned_scopes(
    executable, operation, subject
):
    query = Query(nonce="a" * 64, operation=operation, subject=subject, digest="b" * 64)
    # Exercise the transport directly. Building a fixture executable in temp confers no trust.
    with pytest.raises(
        GatewayError, match="COMMISSIONING_ARTIFACT_MISSING|OBSERVATION_UNAVAILABLE"
    ):
        _exchange(executable, query)


def test_built_verifier_rejects_duplicate_fields_and_oversize_stdin(executable):
    malformed = b'{"nonce":"a","nonce":"b","operation":"ollama","subject":"qwen3:a","digest":"x"}'
    for payload, reason in ((malformed, b"QUERY_INVALID"), (b" " * 2049, b"INPUT_LIMIT")):
        result = invoke(executable, "--verify-stdin-v1", body=payload)
        assert result.returncode == 1 and not result.stdout
        assert result.stderr.strip() == reason
