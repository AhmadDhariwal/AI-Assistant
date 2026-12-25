"""Real Git process candidate for disposable acceptance fixtures.

Runtime use still requires a separately verified OS containment broker. This
candidate deliberately cannot attest that arbitrary host reads or network are denied.
"""

import ctypes as c
import os
import stat
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from hashlib import sha256
from io import BufferedReader
from pathlib import Path, PureWindowsPath
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from typing import Literal

from ai_assistant.storage.ownership import _api
from ai_assistant.tools.git_status import _CONFIG, GitPlan, GitResult
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_path import WindowsPathGuard, _Opened


def _candidate_git_roots(*, disposable_fixture: bool) -> tuple[Path, ...]:
    if os.name != "nt":
        return ()
    roots: list[Path] = []
    folder = _api(
        c.WinDLL("shell32", use_last_error=True),
        "SHGetFolderPathW",
        [w.HWND, c.c_int, w.HANDLE, w.DWORD, w.LPWSTR],
        c.c_long,
    )
    for identifier in (0x26, 0x2A):  # Program Files and Program Files (x86)
        value = c.create_unicode_buffer(260)
        if folder(None, identifier, None, 0, value) == 0:
            roots.append(Path(value.value) / "Git")
    if disposable_fixture:
        value = c.create_unicode_buffer(260)
        if folder(None, 0x1C, None, 0, value) == 0:  # Local AppData
            roots.append(Path(value.value) / "Programs" / "Git")
        # An app sandbox can redirect Local AppData while the installed Git
        # remains in the standard installer directory of the Windows profile.
        if folder(None, 0x28, None, 0, value) == 0:  # User profile
            roots.append(Path(value.value) / "AppData" / "Local" / "Programs" / "Git")
    return tuple(dict.fromkeys(roots))


def _verified_git_layout(root: Path) -> tuple[Path, Path] | None:
    try:
        root_stat = os.lstat(root)
        if (root_stat.st_file_attributes & 0x400) or not stat.S_ISDIR(root_stat.st_mode):
            return None
        resolved_root = root.resolve(strict=True)
        if resolved_root != root:
            return None
        cmd_exe = root / "cmd" / "git.exe"
        mingw_bin = root / "mingw64" / "bin"
        mingw_exe = mingw_bin / "git.exe"
        for node, expect_dir in (
            (root / "cmd", True),
            (cmd_exe, False),
            (root / "mingw64", True),
            (mingw_bin, True),
            (mingw_exe, False),
        ):
            info = os.lstat(node)
            if info.st_file_attributes & 0x400:
                return None
            if expect_dir and not stat.S_ISDIR(info.st_mode):
                return None
            if not expect_dir and not stat.S_ISREG(info.st_mode):
                return None
        resolved_cmd = cmd_exe.resolve(strict=True)
        resolved_mingw = mingw_bin.resolve(strict=True)
        if not resolved_cmd.is_relative_to(resolved_root) or not resolved_mingw.is_relative_to(
            resolved_root
        ):
            return None
        return resolved_cmd, resolved_mingw
    except OSError:
        return None


def resolve_git_for_windows(*, disposable_fixture: bool = False) -> tuple[Path, Path] | None:
    """Resolve installed Git; per-user discovery is scoped to disposable fixtures."""
    for root in _candidate_git_roots(disposable_fixture=disposable_fixture):
        found = _verified_git_layout(root)
        if found is not None:
            return found
    return None


def trusted_git_executable(*, disposable_fixture: bool = False) -> Path:
    """Return the verified local Git executable or fail closed."""
    resolved = resolve_git_for_windows(disposable_fixture=disposable_fixture)
    if resolved is None:
        raise Denied("GIT_UNAVAILABLE")
    return resolved[0]


_DIFF = ("diff", "--name-status", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", "--")
_FORBIDDEN = {
    "commondir",
    "gitdir",
    "alternates",
    "http-alternates",
    "shallow",
    ".gitmodules",
    ".gitattributes",
    ".gitconfig",
    ".env",
}


class _Basic(c.Structure):
    _fields_ = [
        ("created", c.c_int64),
        ("accessed", c.c_int64),
        ("written", c.c_int64),
        ("changed", c.c_int64),
        ("attributes", c.c_uint32),
    ]


@dataclass(frozen=True)
class RepositoryEvidence:
    digest: str
    files: int
    bytes: int


class WindowsGitCandidate:
    """Pin an enrolled disposable tree during a real bounded subprocess operation."""

    def __init__(self, fixture_root: Path, *, disposable_fixture: bool = False) -> None:
        if os.name != "nt":
            raise Denied("WINDOWS_REQUIRED")
        self.root = fixture_root
        self.guard = WindowsPathGuard()
        self.pinned = self.guard.inspect_root_for_enrollment(fixture_root)
        self._executable = trusted_git_executable(disposable_fixture=disposable_fixture)
        self.executable_digest = sha256(self._executable.read_bytes()).hexdigest()

    def attest_read_only_offline(self) -> bool:
        # No trusted OS network/host-filesystem boundary has been enrolled.
        return False

    @contextmanager
    def _pinned_tree(self) -> Iterator[dict[str, _Opened]]:
        with ExitStack() as stack:
            root = stack.enter_context(self.guard._root(self.root, self.pinned))
            found: dict[str, _Opened] = {}
            total = 0

            def walk(directory: _Opened, prefix: str, depth: int) -> None:
                nonlocal total
                if depth > 16:
                    raise Denied("GIT_TREE_LIMIT")
                for name, attributes in self.guard._names(directory.handle):
                    if name in {".", ".."}:
                        continue
                    if name in _FORBIDDEN or name.endswith((".lock", ".promisor")):
                        raise Denied("GIT_METADATA_DENIED")
                    if (
                        attributes & 0x400
                        or "/" in name
                        or "\\" in name
                        or ":" in name
                        or name.endswith((".", " "))
                        or name.startswith(" ")
                    ):
                        raise Denied("GIT_METADATA_DENIED")
                    child = stack.enter_context(
                        self.guard._child(directory, name, bool(attributes & 0x10))
                    )
                    key = prefix + name
                    found[key] = child
                    total += child.length if not child.directory else 0
                    if len(found) > 512 or total > 2 * 1024 * 1024:
                        raise Denied("GIT_TREE_LIMIT")
                    if child.directory:
                        walk(child, key + "/", depth + 1)

            walk(root, "", 0)
            for required in (".git", ".git/objects", ".git/refs"):
                if required not in found or not found[required].directory:
                    raise Denied("GIT_METADATA_DENIED")
            config = found.get(".git/config")
            if config is None or config.directory:
                raise Denied("GIT_METADATA_DENIED")
            try:
                text = self._bytes(config).decode("utf-8").replace("\r\n", "\n")
            except UnicodeError:
                raise Denied("GIT_METADATA_DENIED") from None
            if not _CONFIG.fullmatch(text) or len(text) > 4096:
                raise Denied("GIT_METADATA_DENIED")
            yield found

    def _bytes(self, file: _Opened) -> bytes:
        if not 0 <= file.length <= 2 * 1024 * 1024:
            raise Denied("GIT_TREE_LIMIT")
        kernel = c.WinDLL("kernel32", use_last_error=True)
        rewind = _api(
            kernel, "SetFilePointerEx", [c.c_void_p, c.c_int64, c.c_void_p, c.c_uint32], c.c_int
        )
        if not rewind(file.handle, 0, None, 0):
            raise Denied("GIT_METADATA_DENIED")
        size = c.c_uint32()
        data = c.create_string_buffer(file.length + 1)
        if not self.guard._read(file.handle, data, len(data), c.byref(size), None):
            raise Denied("GIT_METADATA_DENIED")
        if size.value != file.length or self.guard._inspect(file.handle) != file:
            raise Denied("GIT_METADATA_DENIED")
        return data.raw[: size.value]

    def _evidence(self, tree: dict[str, _Opened]) -> RepositoryEvidence:
        digest = sha256()
        size = 0
        for name, opened in sorted(tree.items()):
            digest.update(name.encode("utf-8"))
            digest.update(opened.identity.fingerprint().encode("ascii"))
            metadata = _Basic()
            self.guard._info(opened.handle, 0, metadata)
            digest.update(
                str(
                    (
                        metadata.created,
                        metadata.written,
                        metadata.changed,
                        metadata.attributes,
                    )
                ).encode("ascii")
            )
            if not opened.directory:
                body = self._bytes(opened)
                digest.update(body)
                size += len(body)
        return RepositoryEvidence(digest.hexdigest(), len(tree), size)

    def exercise_fixture(
        self,
        operation: Literal["status", "diff"],
        *,
        authorize_diff: bool = False,
        timeout: float = 3,
        output_bytes: int = 32768,
    ) -> tuple[GitResult, RepositoryEvidence, RepositoryEvidence]:
        """Acceptance probe only. Its result never supplies OS isolation evidence."""
        if operation not in {"status", "diff"} or (operation == "diff" and not authorize_diff):
            raise Denied("GIT_OPERATION_DENIED")
        if not 0 < timeout <= 3 or not 0 < output_bytes <= 32768:
            raise Denied("GIT_LIMITS_DENIED")
        if sha256(self._executable.read_bytes()).hexdigest() != self.executable_digest:
            raise Denied("GIT_EXECUTABLE_CHANGED")
        # Require a fixture root under the OS temp directory, never the approved workspace.
        import tempfile

        if not self.root.is_relative_to(Path(tempfile.gettempdir()).resolve()):
            raise Denied("GIT_FIXTURE_ROOT_REQUIRED")
        with self._pinned_tree() as tree:
            before = self._evidence(tree)
            metadata = self.root / ".git"
            command = (
                str(self._executable),
                "--no-pager",
                "--no-optional-locks",
                f"--git-dir={metadata}",
                f"--work-tree={self.root}",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-c",
                "core.hooksPath=NUL",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.attributesFile=NUL",
                "-c",
                "diff.external=",
                "-c",
                "protocol.allow=never",
                *(
                    ("status", "--porcelain=v1", "--ignore-submodules=all")
                    if operation == "status"
                    else _DIFF
                ),
            )
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "GIT_CEILING_DIRECTORIES": str(self.root.parent),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": "NUL",
                "GIT_CONFIG_GLOBAL": "NUL",
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ALLOW_PROTOCOL": "",
            }
            plan = GitPlan(command, PureWindowsPath(self.root), tuple(environment.items()))
            result = self._run_plan(plan, timeout, output_bytes)
        with self._pinned_tree() as tree:
            after = self._evidence(tree)
        if before != after:
            raise Denied("GIT_POSTCONDITION_FAILED")
        return result, before, after

    def _run_plan(self, plan: GitPlan, timeout: float, cap: int) -> GitResult:
        return _bounded_process(plan, timeout, cap)


def _bounded_process(plan: GitPlan, timeout: float, cap: int) -> GitResult:
    """Enforce time and aggregate output limits without unbounded communicate buffers."""
    process = subprocess.Popen(
        list(plan.command),
        cwd=plan.cwd,
        env=dict(plan.environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert process.stdout is not None and process.stderr is not None
    packets: Queue[tuple[bool, bytes | None]] = Queue(maxsize=16)

    def collect(pipe: BufferedReader, is_error: bool) -> None:
        try:
            while block := pipe.read(4096):
                packets.put((is_error, block))
        finally:
            packets.put((is_error, None))
            pipe.close()

    threads = [
        Thread(target=collect, args=(process.stdout, False), daemon=True),
        Thread(target=collect, args=(process.stderr, True), daemon=True),
    ]
    for thread in threads:
        thread.start()
    output = bytearray()
    used, ended = 0, 0
    had_stderr = timed_out = overflow = False
    deadline = monotonic() + timeout
    try:
        while ended < 2:
            if monotonic() >= deadline:
                timed_out = True
                break
            try:
                is_error, data = packets.get(timeout=min(0.05, max(0.001, deadline - monotonic())))
            except Empty:
                continue
            if data is None:
                ended += 1
                continue
            used += len(data)
            if used > cap:
                overflow = True
                break
            if is_error:
                had_stderr = True
            else:
                output.extend(data)
    finally:
        if process.poll() is None and (overflow or timed_out):
            process.kill()
        try:
            process.wait(timeout=max(0.1, deadline - monotonic()))
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait(timeout=2)
        # Drain the bounded queue so pipe threads cannot remain blocked in put().
        while any(thread.is_alive() for thread in threads):
            try:
                packets.get(timeout=0.05)
            except Empty:
                pass
        for thread in threads:
            thread.join(timeout=1)
    return GitResult(
        process.returncode,
        b"" if overflow else bytes(output),
        had_stderr or overflow,
        timed_out,
        False,
    )


def require_runtime_broker(candidate: WindowsGitCandidate) -> None:
    """Use the existing production gate. A fixture process can never satisfy it."""
    if not candidate.attest_read_only_offline():
        raise Denied("GIT_ISOLATION_REQUIRED")
