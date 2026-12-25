"""Fixed Git status protocol for a verified read-only offline Windows broker."""

import re
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Protocol

from ai_assistant.llm.privacy import contains_credential
from ai_assistant.tools.registry import Denied, TextResult, relative_path

_STATUS = ("status", "--porcelain=v1", "--ignore-submodules=all")
_CONFIG = re.compile(
    r"\s*\[core\]\s*\n"
    r"(?:[ \t]*(?:repositoryformatversion[ \t]*=[ \t]*0|filemode[ \t]*=[ \t]*false|"
    r"bare[ \t]*=[ \t]*false|logallrefupdates[ \t]*=[ \t]*true|"
    r"ignorecase[ \t]*=[ \t]*true|symlinks[ \t]*=[ \t]*false)[ \t]*(?:\n|$))+",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class GitPlan:
    command: tuple[str, ...]
    cwd: PureWindowsPath
    environment: tuple[tuple[str, str], ...]
    timeout: int = 3
    output_bytes: int = 32768


@dataclass(frozen=True, slots=True)
class GitObservation:
    """Broker verifies these independently with the scope held through process exit."""

    worktree: PureWindowsPath
    git_dir: PureWindowsPath
    common_dir: PureWindowsPath
    executable: PureWindowsPath
    config: str = field(repr=False)
    state_digest: str
    has_redirects_or_filters: bool


@dataclass(frozen=True, slots=True)
class GitResult:
    returncode: int
    output: bytes = field(repr=False)
    had_stderr: bool
    timed_out: bool
    write_or_network_observed: bool


class OfflineGitBoundary(Protocol):
    """Must enforce filesystem allowlists, offline network and child containment at the OS."""

    def attest_read_only_offline(self) -> bool: ...
    def inspect(self) -> GitObservation: ...
    def run(self, plan: GitPlan) -> GitResult: ...


@dataclass(frozen=True, slots=True)
class GitStatus:
    workspace: PureWindowsPath
    executable: PureWindowsPath
    empty_config: PureWindowsPath
    system_root: PureWindowsPath

    def status(self, boundary: OfflineGitBoundary | None = None) -> TextResult:
        if boundary is None or not boundary.attest_read_only_offline():
            raise Denied("GIT_ISOLATION_REQUIRED")
        if (
            not all(
                path.is_absolute()
                for path in (self.workspace, self.executable, self.empty_config, self.system_root)
            )
            or self.executable.name.lower() != "git.exe"
        ):
            raise Denied("GIT_CONFIGURATION_DENIED")
        worktree = self.workspace / "demo-project"
        metadata = worktree / ".git"
        before = boundary.inspect()
        if (
            before.worktree != worktree
            or before.git_dir != metadata
            or before.common_dir != metadata
            or before.executable != self.executable
            or before.has_redirects_or_filters
            or len(before.config) > 4096
            or not _CONFIG.fullmatch(before.config)
            or not re.fullmatch(r"[0-9a-f]{64}", before.state_digest)
        ):
            raise Denied("GIT_METADATA_DENIED")

        plan = GitPlan(
            command=(
                str(self.executable),
                "--no-pager",
                "--no-optional-locks",
                f"--git-dir={metadata}",
                f"--work-tree={worktree}",
                "-c",
                "core.fsmonitor=false",
                "-c",
                f"core.hooksPath={self.empty_config}",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.attributesFile=NUL",
                *_STATUS,
            ),
            cwd=worktree,
            environment=(
                ("SystemRoot", str(self.system_root)),
                ("GIT_CEILING_DIRECTORIES", str(self.workspace)),
                ("GIT_OPTIONAL_LOCKS", "0"),
                ("GIT_CONFIG_NOSYSTEM", "1"),
                ("GIT_CONFIG_GLOBAL", str(self.empty_config)),
                ("GIT_TERMINAL_PROMPT", "0"),
                ("GIT_ALLOW_PROTOCOL", ""),
            ),
        )
        result = boundary.run(plan)
        if not boundary.attest_read_only_offline() or before != boundary.inspect():
            raise Denied("GIT_POSTCONDITION_FAILED")
        if (
            result.returncode
            or result.had_stderr
            or result.timed_out
            or result.write_or_network_observed
            or len(result.output) > plan.output_bytes
        ):
            raise Denied("GIT_STATUS_FAILED")
        try:
            text = result.output.decode("utf-8")
        except UnicodeDecodeError:
            raise Denied("INVALID_TEXT") from None
        if contains_credential(text) or any(
            ord(char) < 32 and char not in "\r\n\t" for char in text
        ):
            raise Denied("CONTENT_DENIED")
        for line in text.splitlines():
            if not re.fullmatch(r"[ MADRCUT?!]{2} .+", line):
                raise Denied("GIT_STATUS_FORMAT")
            for name in line[3:].split(" -> "):
                relative_path(name.rstrip("/") if line[:2] == "??" else name)
        return TextResult(text=text)
