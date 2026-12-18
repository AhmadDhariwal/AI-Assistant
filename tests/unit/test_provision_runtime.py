"""Offline kit restoration uses only reviewed, missing bytes."""

from hashlib import sha256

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
