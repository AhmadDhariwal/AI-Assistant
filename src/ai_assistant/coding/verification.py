"""Independent workspace snapshot, diff generation, and post-execution verification.

Never trusts a coding agent's self-reported success claim. Re-hashes actual workspace
files, detects unexpected mutations and symlink/junction/hardlink escapes, rejects
credential leaks in diffs/summaries, and runs approved bounded verification tests.
"""

from __future__ import annotations

import asyncio
import difflib
import os
import stat
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from hashlib import sha256
from json import dumps
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.coding.boundary import (
    IsolatedWorkspaceGuard,
    build_minimal_child_env,
    run_bounded_process,
    validate_command_spec,
)
from ai_assistant.coding.contracts import (
    MAX_DIFF_CHARS,
    MAX_TEST_EXCERPT_CHARS,
    CodingAgentError,
    CodingTaskRequest,
    CodingTaskResult,
    CodingVerificationResult,
    ProposedFileChange,
)
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.tools.registry import Denied, relative_path

_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_INTERNAL_TEMP_DIR = ".agent-tmp"


class FileFingerprint(BaseModel):
    """Immutable hash and link metadata for a single file inside a workspace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rel_path: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(ge=0)
    nlink: int = Field(ge=1)


class WorkspaceSnapshot(BaseModel):
    """Deterministic pre- or post-execution snapshot of an isolated workspace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_root: str
    workspace_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    repo_revision: str
    files: dict[str, FileFingerprint]
    protected_digests: dict[str, str] = Field(default_factory=dict)
    tree_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def _is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
    )


def _is_protected_rel(rel: str) -> bool:
    try:
        relative_path(rel)
    except Denied:
        return True
    return False


def _hash_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def snapshot_workspace(
    root: Path,
    *,
    repo_revision: str = "untracked",
    guard: IsolatedWorkspaceGuard | None = None,
    max_files: int = 256,
    max_total_bytes: int = 4 * 1024 * 1024,
) -> tuple[WorkspaceSnapshot, dict[str, str]]:
    """Scan workspace safely without following symlinks, junctions, or hardlinks.

    Returns ``(snapshot, utf8_text_contents)`` for reviewable non-protected files.
    Protected files (e.g. ``.git/``, ``.env``, key files) are tracked ONLY by digest
    so unauthorized mutations are detected without exposing their contents.
    """
    ws_guard = guard or IsolatedWorkspaceGuard(root, require_disposable=True)
    ws_root = ws_guard.root
    files: dict[str, FileFingerprint] = {}
    protected_digests: dict[str, str] = {}
    contents: dict[str, str] = {}
    total_bytes = 0
    seen_files = 0

    def _walk(directory: Path, prefix: str, depth: int) -> None:
        nonlocal total_bytes, seen_files
        if depth > 16:
            raise CodingAgentError("WORKSPACE_LIMIT_EXCEEDED", "Directory depth exceeds limit.")
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                name = entry.name
                if depth == 0 and name == _INTERNAL_TEMP_DIR:
                    continue
                rel = f"{prefix}{name}" if prefix else name
                info = os.lstat(entry.path)
                if _is_reparse(info):
                    raise CodingAgentError(
                        "WORKSPACE_ESCAPE_DETECTED",
                        f"Symlink or reparse point detected inside workspace: {rel}",
                    )
                if stat.S_ISDIR(info.st_mode):
                    _walk(Path(entry.path), f"{rel}/", depth + 1)
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise CodingAgentError(
                        "WORKSPACE_ESCAPE_DETECTED",
                        f"Unsupported special file inside workspace: {rel}",
                    )
                if info.st_nlink > 1:
                    raise CodingAgentError(
                        "HARDLINK_ESCAPE_DETECTED",
                        f"Hardlinked file detected inside workspace: {rel}",
                    )
                seen_files += 1
                total_bytes += info.st_size
                if seen_files > max_files or total_bytes > max_total_bytes:
                    raise CodingAgentError(
                        "WORKSPACE_LIMIT_EXCEEDED",
                        "Workspace exceeds file count or total byte limit.",
                    )
                raw = Path(entry.path).read_bytes()
                digest = _hash_bytes(raw)
                if _is_protected_rel(rel):
                    protected_digests[rel] = digest
                    continue
                files[rel] = FileFingerprint(
                    rel_path=rel,
                    sha256=digest,
                    size_bytes=len(raw),
                    nlink=info.st_nlink,
                )
                try:
                    contents[rel] = raw.decode("utf-8")
                except UnicodeDecodeError:
                    contents[rel] = ""

    _walk(ws_root, "", 0)

    tree_payload = dumps(
        {
            "files": {k: v.sha256 for k, v in sorted(files.items())},
            "protected": dict(sorted(protected_digests.items())),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    snapshot = WorkspaceSnapshot(
        workspace_root=str(ws_root),
        workspace_id=ws_guard.workspace_identity(),
        repo_revision=repo_revision,
        files=files,
        protected_digests=protected_digests,
        tree_digest=sha256(tree_payload).hexdigest(),
    )
    return snapshot, contents


def build_unified_diff(
    rel_path: str,
    before_text: str | None,
    after_text: str | None,
) -> tuple[str, int, int]:
    """Generate a bounded unified diff and (added, removed) line counts."""
    old_lines = (before_text or "").splitlines(keepends=True) if before_text is not None else []
    new_lines = (after_text or "").splitlines(keepends=True) if after_text is not None else []
    from_name = f"a/{rel_path}" if before_text is not None else "/dev/null"
    to_name = f"b/{rel_path}" if after_text is not None else "/dev/null"
    diff_lines = list(
        difflib.unified_diff(old_lines, new_lines, fromfile=from_name, tofile=to_name)
    )
    added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
    diff_text = "".join(diff_lines)
    if len(diff_text) > MAX_DIFF_CHARS:
        diff_text = diff_text[: MAX_DIFF_CHARS - 20] + "\n... [diff capped]\n"
    return diff_text, added, removed


def compute_proposed_changes(
    before: WorkspaceSnapshot,
    after: WorkspaceSnapshot,
    *,
    before_contents: Mapping[str, str],
    after_contents: Mapping[str, str],
    allowed_paths: tuple[str, ...],
) -> tuple[tuple[ProposedFileChange, ...], tuple[str, ...], bool]:
    """Compute exact disk changes, detect unexpected/protected mutations, and flag escapes."""
    changes: list[ProposedFileChange] = []
    unexpected: list[str] = []
    escape_detected = False

    # Check any mutation to protected files (.git/*, .env, keys, credentials).
    all_protected = sorted(set(before.protected_digests) | set(after.protected_digests))
    for rel in all_protected:
        if before.protected_digests.get(rel) != after.protected_digests.get(rel):
            unexpected.append(rel)
            escape_detected = True

    allowed_set = set(allowed_paths)
    all_paths = sorted(set(before.files) | set(after.files))
    for rel in all_paths:
        b_fp = before.files.get(rel)
        a_fp = after.files.get(rel)
        if b_fp is not None and a_fp is not None and b_fp.sha256 == a_fp.sha256:
            continue
        if allowed_set and rel not in allowed_set:
            unexpected.append(rel)
            continue
        if b_fp is None and a_fp is not None:
            diff_text, added, removed = build_unified_diff(rel, None, after_contents.get(rel, ""))
            changes.append(
                ProposedFileChange(
                    path=rel,
                    kind="add",
                    before_sha256=None,
                    after_sha256=a_fp.sha256,
                    unified_diff=diff_text,
                    added_lines=added,
                    removed_lines=removed,
                )
            )
        elif b_fp is not None and a_fp is None:
            diff_text, added, removed = build_unified_diff(rel, before_contents.get(rel, ""), None)
            changes.append(
                ProposedFileChange(
                    path=rel,
                    kind="delete",
                    before_sha256=b_fp.sha256,
                    after_sha256=None,
                    unified_diff=diff_text,
                    added_lines=added,
                    removed_lines=removed,
                )
            )
        elif b_fp is not None and a_fp is not None:
            diff_text, added, removed = build_unified_diff(
                rel,
                before_contents.get(rel, ""),
                after_contents.get(rel, ""),
            )
            changes.append(
                ProposedFileChange(
                    path=rel,
                    kind="modify",
                    before_sha256=b_fp.sha256,
                    after_sha256=a_fp.sha256,
                    unified_diff=diff_text,
                    added_lines=added,
                    removed_lines=removed,
                )
            )
    return tuple(changes), tuple(unexpected), escape_detected


def _claims_match_disk(
    claimed: tuple[ProposedFileChange, ...],
    actual: tuple[ProposedFileChange, ...],
) -> bool:
    claimed_map = {(c.path, c.kind, c.before_sha256, c.after_sha256) for c in claimed}
    actual_map = {(c.path, c.kind, c.before_sha256, c.after_sha256) for c in actual}
    return claimed_map == actual_map


async def verify_coding_result(
    *,
    request: CodingTaskRequest,
    agent_result: CodingTaskResult,
    before_snapshot: WorkspaceSnapshot,
    before_contents: Mapping[str, str],
    workspace_root: Path,
    allowed_test_executables: AbstractSet[Path] = frozenset(),
    cancel_event: asyncio.Event | None = None,
) -> CodingVerificationResult:
    """Independently verify actual disk mutations, policy compliance, and test results."""
    # Reject credential leakage in agent summary before accepting any output.
    if contains_credential(agent_result.summary):
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code="SECRET_LEAK_DETECTED",
            change_summary="Agent output contained disallowed credential-like material.",
            agent_claim_matched=False,
        )

    # Re-snapshot workspace directly on disk (catches symlink/junction/hardlink escapes).
    try:
        guard = IsolatedWorkspaceGuard(
            workspace_root,
            require_disposable=request.policy.require_disposable_workspace,
        )
        after_snapshot, after_contents = snapshot_workspace(
            workspace_root,
            repo_revision=request.policy.repo_revision,
            guard=guard,
        )
    except CodingAgentError as error:
        escape = error.code in {"WORKSPACE_ESCAPE_DETECTED", "HARDLINK_ESCAPE_DETECTED"}
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code=error.code,
            escape_detected=escape,
            change_summary=error.message[:400],
            agent_claim_matched=False,
        )

    actual_changes, unexpected_mutations, escape_detected = compute_proposed_changes(
        before_snapshot,
        after_snapshot,
        before_contents=before_contents,
        after_contents=after_contents,
        allowed_paths=request.policy.allowed_paths,
    )

    if escape_detected:
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code="PROTECTED_MUTATION_DETECTED",
            verified_changes=actual_changes,
            unexpected_mutations=unexpected_mutations,
            escape_detected=True,
            change_summary=f"Unauthorized protected mutations: {', '.join(unexpected_mutations)}",
            agent_claim_matched=False,
        )

    if unexpected_mutations:
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code="UNEXPECTED_FILE_MUTATION",
            verified_changes=actual_changes,
            unexpected_mutations=unexpected_mutations,
            escape_detected=False,
            change_summary=(
                f"Unexpected changes outside allowed_paths: {', '.join(unexpected_mutations)}"
            ),
            agent_claim_matched=False,
        )

    for change in actual_changes:
        if contains_credential(change.unified_diff):
            return CodingVerificationResult(
                passed=False,
                verdict="postcondition_failed",
                reason_code="SECRET_LEAK_DETECTED",
                verified_changes=actual_changes,
                change_summary="Detected credential-like material in proposed diff.",
                agent_claim_matched=False,
            )

    claim_matched = _claims_match_disk(agent_result.proposed_changes, actual_changes)

    if agent_result.status != "completed":
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code=agent_result.error_code or f"AGENT_{agent_result.status.upper()}",
            verified_changes=actual_changes,
            agent_claim_matched=claim_matched,
            change_summary=(
                f"Agent execution did not complete cleanly (status={agent_result.status})."
            ),
        )

    if agent_result.telemetry.estimated_cost_microusd > request.policy.cost_limit_microusd:
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code="COST_LIMIT_EXCEEDED",
            verified_changes=actual_changes,
            agent_claim_matched=claim_matched,
            change_summary="Reported cost exceeded approved cost limit.",
        )

    if not claim_matched:
        return CodingVerificationResult(
            passed=False,
            verdict="postcondition_failed",
            reason_code="PROPOSED_CHANGES_MISMATCH",
            verified_changes=actual_changes,
            agent_claim_matched=False,
            change_summary="Agent's declared changes did not match actual disk state.",
        )

    tests_executed = False
    test_exit_code: int | None = None
    test_excerpt = ""
    test_sha256: str | None = None

    if request.verification_command:
        exe_raw, *arg_raw = request.verification_command
        try:
            exe_path, validated_args = validate_command_spec(
                Path(exe_raw),
                arg_raw,
                allowed_executables=allowed_test_executables,
                allow_temp_fixture=True,
            )
        except CodingAgentError as error:
            return CodingVerificationResult(
                passed=False,
                verdict="postcondition_failed",
                reason_code=error.code,
                verified_changes=actual_changes,
                agent_claim_matched=claim_matched,
                change_summary=f"Verification command rejected: {error.code}",
            )

        temp_dir = guard.ensure_temp_dir()
        env = build_minimal_child_env(temp_dir)
        outcome = await run_bounded_process(
            exe_path,
            validated_args,
            cwd=guard.root,
            env=env,
            timeout_seconds=min(request.policy.timeout_seconds, 20),
            max_output_bytes=min(request.policy.max_output_bytes, 16_384),
            cancel_event=cancel_event,
        )
        tests_executed = True
        test_exit_code = outcome.exit_code
        combined = outcome.stdout + (
            b"\n--- stderr ---\n" + outcome.stderr if outcome.stderr else b""
        )
        test_sha256 = sha256(combined).hexdigest()
        decoded = combined.decode("utf-8", errors="replace")
        test_excerpt = decoded[:MAX_TEST_EXCERPT_CHARS]
        if contains_credential(test_excerpt):
            test_excerpt = "[redacted: credential pattern detected]"

        if outcome.timed_out or outcome.cancelled or not outcome.process_tree_quiesced:
            return CodingVerificationResult(
                passed=False,
                verdict="postcondition_failed",
                reason_code="VERIFICATION_CANCELLED"
                if outcome.cancelled
                else "VERIFICATION_TIMEOUT",
                verified_changes=actual_changes,
                tests_executed=True,
                test_exit_code=test_exit_code,
                test_output_excerpt=test_excerpt,
                test_output_sha256=test_sha256,
                agent_claim_matched=claim_matched,
                change_summary="Verification test run did not complete cleanly.",
            )
        if test_exit_code != 0:
            return CodingVerificationResult(
                passed=False,
                verdict="postcondition_failed",
                reason_code="VERIFICATION_TESTS_FAILED",
                verified_changes=actual_changes,
                tests_executed=True,
                test_exit_code=test_exit_code,
                test_output_excerpt=test_excerpt,
                test_output_sha256=test_sha256,
                agent_claim_matched=claim_matched,
                change_summary=(
                    f"Independent verification tests failed (exit_code={test_exit_code})."
                ),
            )

    summary_parts = [f"{len(actual_changes)} verified change(s)"]
    if actual_changes:
        summary_parts.append(
            ", ".join(
                f"{c.kind}:{c.path}(+{c.added_lines}/-{c.removed_lines})" for c in actual_changes
            )
        )
    if tests_executed:
        summary_parts.append(f"tests=pass(exit={test_exit_code})")
    return CodingVerificationResult(
        passed=True,
        verdict="verified",
        reason_code="CODING_TASK_VERIFIED",
        verified_changes=actual_changes,
        unexpected_mutations=(),
        escape_detected=False,
        tests_executed=tests_executed,
        test_exit_code=test_exit_code,
        test_output_excerpt=test_excerpt,
        test_output_sha256=test_sha256,
        change_summary="; ".join(summary_parts)[:4000],
        agent_claim_matched=claim_matched,
    )
