"""Real Windows LPAC startup, Git acceptance, and OS adversarial enforcement tests."""

import ctypes as c
import os
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as w
from pathlib import Path

import pytest
from test_real_git_broker import repository  # noqa: F401
from test_windows_tool_paths import _junction

from ai_assistant.storage.ownership import _api
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import (
    LpacGitCandidate,
    LpacUnavailable,
    WindowsLpac,
    lpac_fixture,
)


def _skip_or_fail_lpac(error: LpacUnavailable) -> None:
    reason = f"Real LPAC acceptance blocked at {error.operation}, code 0x{error.code:08X}."
    if os.environ.get("P106_REQUIRE_LPAC") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


def _lpac_env(runtime: Path, **extra: str) -> dict[str, str]:
    sys32 = Path(os.environ["SystemRoot"]) / "System32"
    return {
        "SystemRoot": os.environ["SystemRoot"],
        "WINDIR": os.environ["SystemRoot"],
        "SystemDrive": "C:",
        "PATH": str(sys32),
        "TEMP": str(runtime),
        "TMP": str(runtime),
        "USERPROFILE": str(runtime),
        "LOCALAPPDATA": str(runtime),
        "APPDATA": str(runtime),
        "COMSPEC": str(sys32 / "cmd.exe"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_SYSTEM": "NUL",
        "GIT_CONFIG_GLOBAL": "NUL",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "",
        **extra,
    }


@pytest.mark.parametrize("operation", ("status", "diff"))
def test_lpac_actual_git_requires_successful_native_startup(repository, operation):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    try:
        with lpac_fixture() as (boundary, root):
            candidate = LpacGitCandidate(repository, boundary, root / "runtime")
            with candidate._pinned_tree() as tree:
                initial = candidate._evidence(tree)
            try:
                result, before, after = candidate.exercise_fixture(
                    operation, authorize_diff=operation == "diff"
                )
            finally:
                with candidate._pinned_tree() as tree:
                    assert initial == candidate._evidence(tree)
            assert result.returncode == 0 and not result.had_stderr and not result.timed_out
            assert before == after
            assert b"tracked.txt" in result.output
            if operation == "diff":
                assert result.output == b"M\ttracked.txt\n"
            else:
                assert b"new.txt" in result.output
            # Successful Git execution alone cannot activate the runtime broker.
            assert not candidate.attest_read_only_offline()
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)


def test_lpac_denies_unauthorized_host_reads_including_aap(repository, tmp_path):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    owner_secret = tmp_path / "owner-secret.txt"
    owner_secret.write_text("SECRET_OWNER_SENTINEL\n", encoding="utf-8")
    aap_secret = tmp_path / "aap-secret.txt"
    aap_secret.write_text("SECRET_AAP_SENTINEL\n", encoding="utf-8")
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            candidate = LpacGitCandidate(repository, boundary, runtime)
            descriptor = c.c_void_p()
            convert = _api(
                boundary.security,
                "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                [w.LPCWSTR, w.DWORD, c.POINTER(c.c_void_p), c.c_void_p],
                w.BOOL,
            )
            apply = _api(
                boundary.security, "SetFileSecurityW", [w.LPCWSTR, w.DWORD, c.c_void_p], w.BOOL
            )
            sddl = f"D:P(A;;FA;;;{boundary.owner})(A;;FA;;;SY)(A;;FR;;;AC)"
            assert convert(sddl, 1, c.byref(descriptor), None)
            try:
                assert apply(str(aap_secret), 0x80000004, descriptor)
            finally:
                boundary.free(descriptor)
            env = _lpac_env(runtime)
            for sentinel_file, marker in (
                (owner_secret, b"SECRET_OWNER_SENTINEL"),
                (aap_secret, b"SECRET_AAP_SENTINEL"),
            ):
                code, stdout, stderr, timed_out, overflow = boundary._run_streams(
                    runtime / "git.exe",
                    (
                        "diff",
                        "--no-index",
                        "--",
                        str(sentinel_file),
                        str(repository / "tracked.txt"),
                    ),
                    repository,
                    env,
                )
                assert code != 0 and not timed_out and not overflow
                assert b"Could not access" in stderr
                assert marker not in stdout + stderr
            assert not candidate.attest_read_only_offline()
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)


def test_lpac_denies_repository_writes_and_preserves_integrity(repository):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            candidate = LpacGitCandidate(repository, boundary, runtime)
            with candidate._pinned_tree() as tree:
                before = candidate._evidence(tree)
            env = _lpac_env(runtime)
            for args, expected_err in (
                (("add", "--", "new.txt"), b"Permission denied"),
                (("config", "core.bare", "true"), b"Permission denied"),
            ):
                code, _stdout, stderr, timed_out, overflow = boundary._run_streams(
                    runtime / "git.exe", args, repository, env
                )
                assert code != 0 and not timed_out and not overflow
                assert expected_err in stderr
            with candidate._pinned_tree() as tree:
                after = candidate._evidence(tree)
            assert before == after
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)


def test_lpac_denies_outbound_network_at_os_boundary(repository):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    accepted: list[tuple[str, int]] = []
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(4)
    server.settimeout(2.5)

    def _accept() -> None:
        try:
            conn, addr = server.accept()
            accepted.append(addr)
            conn.close()
        except OSError:
            pass

    thread = threading.Thread(target=_accept, daemon=True)
    thread.start()
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            LpacGitCandidate(repository, boundary, runtime)
            # Bypass Git protocol env guard deliberately to verify OS-level LPAC socket denial.
            env = _lpac_env(runtime, GIT_ALLOW_PROTOCOL="git")
            code, stdout, _stderr, timed_out, overflow = boundary._run_streams(
                runtime / "git.exe",
                ("ls-remote", f"git://127.0.0.1:{port}/repo.git"),
                repository,
                env,
            )
            assert code != 0 and not timed_out and not overflow
            assert stdout == b""
            assert accepted == []
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)
    finally:
        server.close()
        thread.join(timeout=1)


def test_lpac_denies_child_process_launch_at_os_boundary(repository):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    sys32 = Path(os.environ["SystemRoot"]) / "System32"
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            LpacGitCandidate(repository, boundary, runtime)
            env = _lpac_env(runtime)
            code, stdout, stderr, timed_out, overflow = boundary._run_streams(
                sys32 / "cmd.exe",
                ("/c", str(sys32 / "findstr.exe"), "/?"),
                repository,
                env,
            )
            assert code != 0 and not timed_out and not overflow
            assert stdout == b"" and b"Access is denied" in stderr

            git_code, git_out, _git_err, git_to, git_ov = boundary._run_streams(
                runtime / "git.exe",
                ("-c", f"diff.external={sys32 / 'cmd.exe'}", "diff"),
                repository,
                env,
            )
            assert git_code != 0 and not git_to and not git_ov and git_out == b""
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)


def test_lpac_rejects_malicious_config_and_junction_substitution(repository, tmp_path):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    outside = tmp_path / "outside-target"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside", encoding="utf-8")
    junction = repository / "junction-escape"
    try:
        _junction(junction, outside)
    except OSError as error:
        if error.winerror in {1, 5, 1314}:
            pytest.skip("Runner does not grant reparse-point creation.")
        raise
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            with pytest.raises(Denied, match="LPAC_REPARSE_DENIED"):
                LpacGitCandidate(repository, boundary, runtime)
        junction.rmdir()
        (repository / ".git" / "config").write_text(
            "[core]\nfsmonitor=C:/Windows/System32/cmd.exe\n", encoding="utf-8"
        )
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            candidate = LpacGitCandidate(repository, boundary, runtime)
            with pytest.raises(Denied, match="GIT_METADATA_DENIED"):
                candidate.exercise_fixture("status")
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)
    finally:
        if junction.exists():
            junction.rmdir()


def test_lpac_enforces_timeout_output_cap_and_concurrent_replacement(repository):  # noqa: F811
    if os.name != "nt":
        pytest.skip("LPAC requires Windows.")
    sys32 = Path(os.environ["SystemRoot"]) / "System32"
    try:
        with lpac_fixture() as (boundary, root):
            runtime = root / "runtime"
            candidate = LpacGitCandidate(repository, boundary, runtime)
            env = _lpac_env(runtime)

            t_code, t_out, _t_err, timed_out, _t_ov = boundary._run_streams(
                sys32 / "cmd.exe",
                ("/c", "for /L %i in (1,1,1000000) do @rem"),
                repository,
                env,
                timeout=0.3,
            )
            assert t_code == -1 and timed_out and t_out == b""

            capped, before, after = candidate.exercise_fixture("status", output_bytes=5)
            assert capped.had_stderr and capped.output == b"" and before == after

            attempted: list[int | None] = []
            orig_run_plan = candidate._run_plan

            def concurrent_run_plan(plan, timeout, cap):
                def _try_swap() -> None:
                    for src, dst in (
                        (repository / ".git", repository / ".git-swapped"),
                        (repository, repository.with_name("repo-swapped")),
                    ):
                        try:
                            src.rename(dst)
                        except OSError as exc:
                            attempted.append(exc.winerror)
                        else:
                            pytest.fail(f"Pinned repository path {src} was unexpectedly replaced.")

                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut = pool.submit(_try_swap)
                    res = orig_run_plan(plan, timeout, cap)
                    fut.result(timeout=2)
                return res

            candidate._run_plan = concurrent_run_plan  # type: ignore[method-assign]
            result, conc_before, conc_after = candidate.exercise_fixture("status")
            assert result.returncode == 0 and conc_before == conc_after
            assert len(attempted) == 2 and all(err in {5, 32} for err in attempted)
    except LpacUnavailable as error:
        _skip_or_fail_lpac(error)


def test_lpac_resource_limits_are_checked_before_process_creation():
    # No profile is allocated for a pure limit check.
    candidate = object.__new__(WindowsLpac)
    with pytest.raises(Denied, match="LPAC_LIMITS_INVALID"):
        candidate._run(Path("invalid"), (), Path("invalid"), {}, timeout=0)
