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
