"""Real Git subprocess evidence in disposable repositories; OS isolation stays gated."""

import os
import subprocess
from pathlib import Path

import pytest

from ai_assistant.tools.git_broker import (
    WindowsGitCandidate,
    require_runtime_broker,
    resolve_git_for_windows,
)
from ai_assistant.tools.registry import Denied


def _git_executable() -> Path | None:
    resolved = resolve_git_for_windows() if os.name == "nt" else None
    return resolved[0] if resolved is not None else None


@pytest.fixture
def repository(tmp_path):
    git_exe = _git_executable()
    if os.name != "nt" or git_exe is None or not git_exe.is_file():
        pytest.skip("The enrolled Git for Windows fixture executable is unavailable.")
    root = (tmp_path / "synthetic-repository").resolve()
    root.mkdir()
    environment = {
        "SystemRoot": os.environ["SystemRoot"],
        "GIT_CONFIG_SYSTEM": "NUL",
        "GIT_CONFIG_GLOBAL": "NUL",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "",
    }

    def git(*arguments):
        result = subprocess.run(
            [str(git_exe), "-c", "core.autocrlf=false", *arguments],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        return result

    git("init", "--quiet", "--template=")
    (root / ".git" / "config").write_text(
        "[core]\nrepositoryformatversion = 0\nfilemode = false\nbare = false\n"
        "logallrefupdates = true\nignorecase = true\n",
        encoding="utf-8",
    )
    (root / "tracked.txt").write_bytes(b"before\n")
    git("add", "--", "tracked.txt")
    (root / "tracked.txt").write_bytes(b"after\n")
    (root / "new.txt").write_bytes(b"synthetic\n")
    return root


def test_real_status_and_separately_authorized_diff_preserve_repository(repository, monkeypatch):
    outside = repository.parent / "unexpected-index"
    for key, value in {
        "GIT_INDEX_FILE": str(outside),
        "GIT_DIR": str(repository.parent),
        "GIT_WORK_TREE": str(repository.parent),
        "GIT_EXTERNAL_DIFF": "invalid-sentinel-executable",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.fsmonitor",
        "GIT_CONFIG_VALUE_0": "invalid-sentinel-executable",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(repository.parent),
    }.items():
        monkeypatch.setenv(key, value)
    candidate = WindowsGitCandidate(repository)
    result, before, after = candidate.exercise_fixture("status")
    assert result.returncode == 0 and not result.had_stderr and not result.timed_out
    assert b"new.txt" in result.output and b"tracked.txt" in result.output
    assert before == after and before.files > 3 and before.bytes > 0
    assert not outside.exists()
    with pytest.raises(Denied, match="GIT_OPERATION_DENIED"):
        candidate.exercise_fixture("diff")
    diff, previous, current = candidate.exercise_fixture("diff", authorize_diff=True)
    assert diff.returncode == 0 and diff.output == b"M\ttracked.txt\n"
    assert previous == current == before
    with pytest.raises(Denied, match="GIT_ISOLATION_REQUIRED"):
        require_runtime_broker(candidate)
    assert not candidate.attest_read_only_offline()


@pytest.mark.parametrize(
    "config",
    (
        "[include]\npath=../sentinel\n",
        "[core]\nfsmonitor=invalid-sentinel-executable\n",
        "[diff]\nexternal=invalid-sentinel-executable\n",
        '[filter "sentinel"]\nclean=invalid\n',
        '[remote "fixture"]\nurl=https://invalid.example/\n',
        "[core]\nworktree=../outside\n",
        "[extensions]\npartialClone=fixture\n",
    ),
)
def test_real_broker_rejects_config_before_launch(repository, monkeypatch, config):
    (repository / ".git" / "config").write_text(config, encoding="utf-8")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(Denied, match="GIT_METADATA_DENIED"):
        WindowsGitCandidate(repository).exercise_fixture("status")


@pytest.mark.parametrize(
    "name", ("commondir", "objects/info/alternates", "objects/info/http-alternates")
)
def test_real_broker_rejects_external_metadata(repository, monkeypatch, name):
    location = repository / ".git" / name
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text("../outside", encoding="utf-8")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(Denied, match="GIT_METADATA_DENIED"):
        WindowsGitCandidate(repository).exercise_fixture("status")


def test_real_broker_argument_limits_root_and_resource_bounds(repository):
    candidate = WindowsGitCandidate(repository)
    with pytest.raises(Denied, match="GIT_OPERATION_DENIED"):
        candidate.exercise_fixture("status --porcelain")
    with pytest.raises(Denied, match="GIT_LIMITS_DENIED"):
        candidate.exercise_fixture("status", timeout=0)
    with pytest.raises(Denied, match="ROOT_PATH_DENIED"):
        WindowsGitCandidate(Path("../synthetic-repository"))
    with pytest.raises(Denied):
        WindowsGitCandidate(repository / "missing").exercise_fixture("status")
    tiny, before, after = candidate.exercise_fixture("status", output_bytes=1)
    assert tiny.had_stderr and tiny.output == b"" and before == after
    late, before, after = candidate.exercise_fixture("status", timeout=0.00001)
    assert late.timed_out and before == after
