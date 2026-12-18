"""Offline kit restoration uses only reviewed, missing bytes."""

from hashlib import sha256
from pathlib import Path

import pytest
from scripts import provision_runtime


def test_restore_only_missing(tmp_path, monkeypatch):
    kit = tmp_path / "kit"
    root = tmp_path / "vendor"
    kit.mkdir()
    content = b"approved"
    monkeypatch.setattr(provision_runtime, "PINS", {"worker": sha256(content).hexdigest()})
    source = kit / "worker"
    source.write_bytes(b"unapproved")
    with pytest.raises(ValueError):
        provision_runtime.provision(root, kit)
    assert not root.exists()
    source.write_bytes(content)
    provision_runtime.provision(root, kit)
    target = root / "worker"
    assert target.read_bytes() == content
    identity = target.stat().st_ino
    provision_runtime.provision(root, None)
    assert target.stat().st_ino == identity
    target.write_bytes(b"changed")
    with pytest.raises(ValueError):
        provision_runtime.provision(root, kit)
    assert target.read_bytes() == b"changed"


def test_verify_candidate_requires_valid_provenance_and_manifest(tmp_path):
    import json

    rel = "direct-worker/DirectWorker.exe"
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    binary = b"reproducible-candidate-bytes"
    target.write_bytes(binary)
    digest = sha256(binary).hexdigest()

    # Without build manifest, candidate must fail closed.
    with pytest.raises(ValueError, match="Missing build manifest"):
        provision_runtime.verify_candidate(tmp_path, rel)

    manifest_path = target.with_name(target.name + ".build-manifest.json")
    manifest_data = {
        "kind": "reproducible_candidate",
        "binary": "DirectWorker.exe",
        "sha256": digest,
        "bytes": len(binary),
        "upstream_source_tree_sha": provision_runtime.CANDIDATE_SPECS[rel][
            "upstream_source_tree_sha"
        ],
        "manifest_embedded": False,
        "dll_imports": ["KERNEL32.dll"],
    }
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    status, verified_sha = provision_runtime.verify_candidate(tmp_path, rel)
    assert status == "LOCAL_CANDIDATE"
    assert verified_sha == digest

    # Hash mismatch or forbidden DLL import must fail closed.
    bad_manifest = {**manifest_data, "dll_imports": ["KERNEL32.dll", "ws2_32.dll"]}
    manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Forbidden DLL"):
        provision_runtime.verify_candidate(tmp_path, rel)

    manifest_path.write_text(json.dumps({**manifest_data, "sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid build manifest"):
        provision_runtime.verify_candidate(tmp_path, rel)


def test_run_preflight_distinguishes_pins_candidates_and_never_reads_env_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import json

    project = tmp_path / "repo"
    vendor = project / "vendor"
    store = tmp_path / "models"
    policy = tmp_path / "policy"
    (project / "vendor" / "direct-worker").mkdir(parents=True)
    (project / "vendor" / "sapi-host-native").mkdir(parents=True)
    (project / "vendor" / "whisper-cpp-v1.8.4-lpac").mkdir(parents=True)
    (project / "vendor" / "whisper-cpp-v1.8.4").mkdir(parents=True)
    store.mkdir()

    # Write a secret marker inside .env and assert preflight never opens or surfaces it.
    (project / ".env").write_text("OPENAI_API_KEY=sk-secret-do-not-read-9999\n", encoding="utf-8")

    # 1. Approved pin vs untrusted local candidate vs missing artifact.
    sapi_bytes = b"approved-sapi"
    sapi_path = vendor / "sapi-host-native" / "SapiHostNative.exe"
    sapi_path.write_bytes(sapi_bytes)
    monkeypatch.setitem(
        provision_runtime.PINS,
        "sapi-host-native/SapiHostNative.exe",
        sha256(sapi_bytes).hexdigest(),
    )

    cand_bytes = b"reproducible-direct-worker"
    cand_path = vendor / "direct-worker" / "DirectWorker.exe"
    cand_path.write_bytes(cand_bytes)
    cand_sha = sha256(cand_bytes).hexdigest()
    cand_path.with_name("DirectWorker.exe.build-manifest.json").write_text(
        json.dumps(
            {
                "kind": "reproducible_candidate",
                "binary": "DirectWorker.exe",
                "sha256": cand_sha,
                "bytes": len(cand_bytes),
                "upstream_source_tree_sha": provision_runtime.CANDIDATE_SPECS[
                    "direct-worker/DirectWorker.exe"
                ]["upstream_source_tree_sha"],
                "manifest_embedded": False,
                "dll_imports": ["KERNEL32.dll"],
            }
        ),
        encoding="utf-8",
    )

    report = provision_runtime.run_preflight(project, store=store, policy_dir=policy)
    serialized = json.dumps(report)
    assert "sk-secret-do-not-read-9999" not in serialized
    assert report["configuration"]["env_file_exists"] is True
    assert report["configuration"]["env_secrets_inspected"] is False
    assert report["artifacts"]["sapi-host-native/SapiHostNative.exe"]["status"] == (
        "TRUSTED_APPROVED_PIN"
    )
    assert report["artifacts"]["sapi-host-native/SapiHostNative.exe"]["production_trusted"] is True
    assert report["artifacts"]["direct-worker/DirectWorker.exe"]["status"] == (
        "LOCAL_CANDIDATE_UNTRUSTED"
    )
    assert report["artifacts"]["direct-worker/DirectWorker.exe"]["production_trusted"] is False
    assert report["artifacts"]["whisper-cpp-v1.8.4-lpac/whisper-cli.exe"]["status"] == "MISSING"
    assert report["providers"]["ollama_legacy"] == "DISABLED_WFP_UNCOMMISSIONED"
    assert report["providers"]["direct_production"] == "HOST_COMMISSIONING_REQUIRED"
    assert report["voice"]["recommended_model"] == "ggml-tiny.en.bin"
