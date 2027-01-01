"""End-to-end 7-stage coding-agent workflow engine for P3-04C.

Implements:
1. User request & authorized workspace selection (opaque workspace IDs).
2. Task proposal & live policy/eligibility/budget preview.
3. Single-use expiring R3 execution approval bound to attestation & request digest.
4. Isolated LPAC + WFP + CodexApiBroker execution on a disposable workspace copy.
5. Independent post-execution diff, integrity, credential, and bounded test verification.
6. Readable unified diff & telemetry review (incomplete provider responses never pass).
7. Separate single-use R3 explicit patch application approval with backup & rollback.

All unqualified agents remain strictly blocked. Only the attested, pinned
OpenAI Codex CLI (``vendor/codex/rust-v0.179.0/codex.exe``) can execute.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict

from ai_assistant.api.errors import PublicError
from ai_assistant.api.events import ProgressLog, ProgressStream, ProgressStreams, resync
from ai_assistant.api.idempotency import KeyLocks, request_digest
from ai_assistant.api.schemas import (
    CodingAgentsResponse,
    CodingAgentView,
    CodingApprovalActionRequest,
    CodingApprovalView,
    CodingAttestationView,
    CodingContextFileView,
    CodingFileChangeView,
    CodingPatchApplyRequest,
    CodingPrepareRequest,
    CodingPrepareResponse,
    CodingProgressEventView,
    CodingProposalsResponse,
    CodingTaskCreateRequest,
    CodingTaskDetail,
    CodingTaskSummary,
    CodingTelemetryView,
    CodingVerificationCheckView,
    CodingVerificationView,
    CodingWorkflowStageView,
    CodingWorkspaceView,
)
from ai_assistant.coding import history
from ai_assistant.coding.boundary import (
    IsolatedWorkspaceGuard,
    build_minimal_child_env,
    run_bounded_process,
)
from ai_assistant.coding.broker import (
    CODEX_COMMISSIONED_BROKER_PORT,
    CodexApiBroker,
    CodexBrokerPolicy,
)
from ai_assistant.coding.codex import (
    CODEX_AGENT_ID,
    CODEX_DEFAULT_MODEL,
    build_codex_exec_command,
    parse_codex_jsonl_stream,
)
from ai_assistant.coding.codex_sandbox import (
    CODEX_PINNED_EXE_SHA256,
    CodexLpacSandbox,
    CodexRuntimeAttestation,
    lpac_minimal_env,
    verify_codex_runtime_attestation,
)
from ai_assistant.coding.context import (
    MAX_COMMAND_LINE_UNITS,
    CodingContext,
    build_context,
)
from ai_assistant.coding.context import (
    is_sensitive_filename as _is_sensitive_filename,
)
from ai_assistant.coding.contracts import CodingAgentError
from ai_assistant.coding.discovery import (
    CODEX_PINNED_RELEASE,
    SPEC_BY_ID,
    discover_coding_agents,
)
from ai_assistant.coding.limits import CODEX_RUN_LIMITS
from ai_assistant.coding.verification import compute_proposed_changes, snapshot_workspace
from ai_assistant.config import Settings, valid_live_api_key
from ai_assistant.domain.lifecycle import IdempotencyConflict, IntakeAdmission, TaskIntake
from ai_assistant.domain.tasks import intake
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.profiles import get_reviewed_profile
from ai_assistant.storage.database import Database
from ai_assistant.storage.ledger import OPERATIONAL_CEILING, LedgerRecords
from ai_assistant.storage.ownership import check_directory
from ai_assistant.storage.records import Approval, AuditEntry, Document, Step
from ai_assistant.storage.repositories import Conflict, TaskRecords

CODEX_PROFILE_KEY = "openai-gpt-6-luna-standard-2026-12"
CODEX_UPSTREAM_URL = "https://api.openai.com/v1/responses"
MAX_WORKSPACE_FILES = 256
MAX_WORKSPACE_BYTES = 4 * 1024 * 1024
MAX_STAGED_PATCH_BYTES = 512 * 1024
MAX_TRACKED_TASKS = 64
MAX_PROGRESS_EVENTS = 64
EXEC_APPROVAL_TTL_SECONDS = 300
APPLY_APPROVAL_TTL_SECONDS = 900
SYSTEM_SID = "S-1-5-18"
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
DEVELOPER_INSTRUCTIONS_TOML = (
    'developer_instructions="Use shell=C:\\\\Windows\\\\System32\\\\cmd.exe for exec_command '
    "(Windows PowerShell is unavailable inside LPAC). The message already contains the goal and "
    "the current contents of the project files it names. Change only files marked EDITABLE. Files "
    "marked READ-ONLY are for reference. Apply the fix directly with apply_patch as your first "
    "action. Do not re-read or list files unless something you need is missing. Then finish with "
    "one short message. Do not run tests, python or git: the application verifies the result "
    'independently."'
)

AttestationFn = Callable[..., CodexRuntimeAttestation]

CodingRunStatus = Literal[
    "awaiting_execution_approval",
    "running",
    "ready_for_review",
    "applied",
    "rolled_back",
    "rejected",
    "cancelled",
    "timed_out",
    "failed",
]


@dataclass(frozen=True, slots=True)
class AuthorizedWorkspace:
    workspace_id: str
    name: str
    path: Path
    file_count: int
    has_git: bool
    sample_files: tuple[str, ...]


class CodexEligibility(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_permitted: bool
    os_isolation_verified: bool
    blocked_code: str | None = None
    blocked_reason: str | None = None
    simulated_provider: bool = False
    attestation: CodexRuntimeAttestation | None = None
    stop_active: bool = False
    settled_micro_usd: int = 0
    held_micro_usd: int = 0
    available_micro_usd: int = 0
    rate_id: str | None = None


@dataclass
class _CodingTaskState:
    task_id: UUID
    owner_id: str
    agent_id: str
    display_name: str
    workspace_id: str
    workspace_name: str
    workspace_path: Path
    goal: str
    target_paths: tuple[str, ...]
    verification_profile: Literal["none", "pytest", "unittest"]
    spend_cap_micro_usd: int
    simulated_provider: bool
    status: CodingRunStatus
    created_at: datetime
    updated_at: datetime
    exec_step_id: UUID
    exec_approval_id: UUID
    exec_approval_status: Literal[
        "PENDING", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"
    ]
    exec_approval_fingerprint: str
    exec_approval_expires_at: datetime
    exec_snapshot: dict[str, object]
    expected_original_digests: dict[str, str | None]
    context: CodingContext
    apply_step_id: UUID | None = None
    apply_approval_id: UUID | None = None
    apply_approval_status: (
        Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED", "REVOKED", "CONSUMED"] | None
    ) = None
    apply_approval_fingerprint: str | None = None
    apply_approval_expires_at: datetime | None = None
    apply_snapshot: dict[str, object] | None = None
    patch_digest: str | None = None
    staged_changes: tuple[CodingFileChangeView, ...] = ()
    staged_after_bytes: dict[str, bytes | None] = field(default_factory=dict)
    verification: CodingVerificationView | None = None
    telemetry: CodingTelemetryView | None = None
    summary: str = ""
    error_code: str | None = None
    error_message: str | None = None
    events: list[CodingProgressEventView] = field(default_factory=list)
    log: ProgressLog = field(default_factory=lambda: ProgressLog(MAX_PROGRESS_EVENTS))
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    runner_task: asyncio.Task[None] | None = None
    backup_dir: Path | None = None
    backup_id: str | None = None
    can_rollback: bool = False
    applied_file_digests: dict[str, str | None] = field(default_factory=dict)
    original_backup_digests: dict[str, str | None] = field(default_factory=dict)


def _session_ended() -> PublicError:
    return PublicError(401, "SESSION_ENDED", "The session ended before the request took effect.")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT
    )


def _workspace_id_for(resolved: Path) -> str:
    material = os.path.normcase(str(resolved)).encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:16]


def _normalize_target_paths(raw_paths: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw_path in raw_paths:
        candidate = raw_path.strip().replace("\\", "/")
        parts = candidate.split("/")
        if (
            not candidate
            or candidate.startswith("/")
            or ":" in candidate
            or ".." in parts
            or "." in parts
            or any(not part for part in parts)
            or any(part.startswith(".") and part in {".env", ".git"} for part in parts)
            or any(_is_sensitive_filename(part) for part in parts)
            or any(ord(ch) < 32 or ch in '*?"<>|' for ch in candidate)
        ):
            raise PublicError(
                422,
                "INVALID_TARGET_PATH",
                "Target paths must be safe relative paths inside an isolated workspace.",
            )
        if candidate not in normalized:
            normalized.append(candidate)
    if not normalized:
        raise PublicError(422, "INVALID_TARGET_PATH", "At least one target path is required.")
    return normalized


def list_authorized_workspaces(workspace_root: Path) -> list[AuthorizedWorkspace]:
    """Enumerate immediate non-hidden, non-reparse directories under ``workspace_root``."""
    if not workspace_root.exists() or not workspace_root.is_dir():
        return []
    try:
        check_directory(workspace_root)
    except Exception:
        return []
    items: list[AuthorizedWorkspace] = []
    with os.scandir(workspace_root) as entries:
        for entry in sorted(entries, key=lambda e: e.name.lower()):
            if entry.name.startswith("."):
                continue
            try:
                info = os.lstat(entry.path)
            except OSError:
                continue
            if _is_reparse(info) or not stat.S_ISDIR(info.st_mode):
                continue
            child = Path(entry.path)
            try:
                resolved = child.resolve(strict=True)
                if not resolved.is_relative_to(workspace_root.resolve(strict=True)):
                    continue
            except OSError:
                continue
            sample: list[str] = []
            count = 0
            has_git = (resolved / ".git").exists()
            try:
                for dirpath, dirnames, filenames in os.walk(resolved):
                    dirnames[:] = sorted(
                        d for d in dirnames if not d.startswith(".") and d != "__pycache__"
                    )
                    rel_dir = Path(dirpath).relative_to(resolved)
                    for fname in sorted(filenames):
                        if fname.startswith(".") or _is_sensitive_filename(fname):
                            continue
                        fpath = Path(dirpath) / fname
                        try:
                            finfo = os.lstat(fpath)
                        except OSError:
                            continue
                        if _is_reparse(finfo) or not stat.S_ISREG(finfo.st_mode):
                            continue
                        count += 1
                        if len(sample) < 8:
                            rel_str = (
                                fname if str(rel_dir) == "." else f"{rel_dir.as_posix()}/{fname}"
                            )
                            sample.append(rel_str)
                        if count >= MAX_WORKSPACE_FILES:
                            break
                    if count >= MAX_WORKSPACE_FILES:
                        break
            except OSError:
                continue
            items.append(
                AuthorizedWorkspace(
                    workspace_id=_workspace_id_for(resolved),
                    name=entry.name,
                    path=resolved,
                    file_count=count,
                    has_git=has_git,
                    sample_files=tuple(sample),
                )
            )
    return items


def resolve_authorized_workspace(workspace_root: Path, workspace_id: str) -> AuthorizedWorkspace:
    """Resolve an opaque ``workspace_id`` strictly to an authorized subdirectory."""
    for item in list_authorized_workspaces(workspace_root):
        if hmac.compare_digest(item.workspace_id, workspace_id):
            return item
    raise PublicError(403, "WORKSPACE_DENIED", "Workspace is not in the authorized root.")


def _hash_workspace_files(root: Path, target_paths: tuple[str, ...]) -> dict[str, str | None]:
    guard = IsolatedWorkspaceGuard(root, require_disposable=False)
    digests: dict[str, str | None] = {}
    for rel in target_paths:
        try:
            fp = guard.resolve_member(rel, allow_missing=True)
        except Exception as exc:
            raise PublicError(422, "INVALID_TARGET_PATH", f"Target path rejected: {rel}") from exc
        if fp.exists():
            info = os.lstat(fp)
            if _is_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise PublicError(
                    403,
                    "WORKSPACE_ESCAPE_DETECTED",
                    f"Target path is not a plain single-link file: {rel}",
                )
            digests[rel] = _sha256_file(fp)
        else:
            digests[rel] = None
    return digests


def _build_context(root: Path, goal: str, target_paths: tuple[str, ...]) -> CodingContext:
    """The files as they are now. A file that must not be sent stops the proposal."""
    try:
        return build_context(root, goal, target_paths)
    except CodingAgentError as error:
        raise PublicError(422, error.code, error.message) from None
    except Exception:  # A denied path, or a file locked by another program.
        raise PublicError(
            422, "INVALID_TARGET_PATH", "The approved files could not be read safely."
        ) from None


def _context_views(context: CodingContext | None) -> list[CodingContextFileView]:
    return [CodingContextFileView(**vars(item)) for item in context.files] if context else []


def _copy_to_disposable(src_root: Path, dst_root: Path) -> None:
    """Copy plain non-sensitive files from ``src_root`` into disposable ``dst_root``."""
    dst_root.mkdir(parents=True, exist_ok=True)
    total_files = 0
    total_bytes = 0
    for dirpath, dirnames, filenames in os.walk(src_root):
        dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__", ".agent-tmp"})
        rel_dir = Path(dirpath).relative_to(src_root)
        target_dir = dst_root if str(rel_dir) == "." else dst_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in sorted(filenames):
            if _is_sensitive_filename(fname):
                continue
            src_file = Path(dirpath) / fname
            info = os.lstat(src_file)
            if _is_reparse(info):
                raise RuntimeError(f"Refusing to copy symlink or reparse point: {fname}")
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_nlink > 1:
                raise RuntimeError(f"Refusing to copy hardlinked file: {fname}")
            total_files += 1
            total_bytes += info.st_size
            if total_files > MAX_WORKSPACE_FILES or total_bytes > MAX_WORKSPACE_BYTES:
                raise RuntimeError("Workspace exceeds disposable copy size or file limit.")
            shutil.copyfile(src_file, target_dir / fname)

    git_dir = dst_root / ".git"
    git_dir.mkdir(exist_ok=True)
    git_cfg = git_dir / "config"
    src_git_cfg = src_root / ".git" / "config"
    if src_git_cfg.is_file():
        info = os.lstat(src_git_cfg)
        if not _is_reparse(info) and stat.S_ISREG(info.st_mode):
            shutil.copyfile(src_git_cfg, git_cfg)
        else:
            git_cfg.write_text("[core]\nbare = false\n", encoding="utf-8")
    else:
        git_cfg.write_text("[core]\nbare = false\n", encoding="utf-8")


def _build_direct_luna_catalog(codex_exe: Path) -> dict[str, object]:
    proc = subprocess.run(
        [str(codex_exe), "debug", "models"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=True,
    )
    payload = json.loads(proc.stdout)
    models = payload.get("models", [])
    luna_entry = next(
        (
            dict(item)
            for item in models
            if isinstance(item, dict) and item.get("slug") == CODEX_DEFAULT_MODEL
        ),
        None,
    )
    if luna_entry is None:
        raise RuntimeError(f"{CODEX_DEFAULT_MODEL} missing from Codex built-in model catalog.")
    luna_entry["tool_mode"] = "direct"
    return {"models": [luna_entry]}


async def _run_verification_tests_async(
    disposable_ws: Path,
    profile: Literal["none", "pytest", "unittest"],
    temp_dir: Path,
    *,
    cancel_event: asyncio.Event | None = None,
    timeout_seconds: float | None = None,
) -> tuple[bool | None, int | None, str]:
    if profile == "none":
        return None, None, "Verification test execution skipped (profile=none)."
    env = build_minimal_child_env(temp_dir)
    if profile == "unittest":
        args: tuple[str, ...] = ("-m", "unittest", "discover", "-s", ".", "-p", "test_*.py")
        timeout = 15.0 if timeout_seconds is None else timeout_seconds
    else:
        args = ("-m", "pytest", "-q")
        timeout = 20.0 if timeout_seconds is None else timeout_seconds
    # run_bounded_process attaches NUL stdin on Windows (DEVNULL on POSIX) so a
    # parent --shutdown-on-stdin reader thread can never deadlock child startup,
    # and runs inside a WindowsJob with restrict_children=False (uv's .venv shim
    # spawns the base interpreter) so timeout/cancel/close kill the whole tree.
    outcome = await run_bounded_process(
        Path(sys.executable),
        args,
        cwd=disposable_ws,
        env=env,
        timeout_seconds=timeout,
        max_output_bytes=64 * 1024,
        cancel_event=cancel_event,
        restrict_children=False,
    )
    if outcome.cancelled:
        return False, -1, f"Verification tests ({profile}) cancelled."
    if outcome.timed_out:
        label = int(timeout) if float(timeout).is_integer() else timeout
        return False, -1, f"Verification tests ({profile}) timed out after {label}s."
    stdout = outcome.stdout.decode("utf-8", errors="replace")
    stderr = outcome.stderr.decode("utf-8", errors="replace")
    output = (stdout + "\n" + stderr).strip()
    if len(output) > 4096:
        output = output[-4096:]
    if contains_credential(output):
        output = "[verification output redacted by credential filter]"
    if profile == "unittest" and outcome.exit_code == 0 and "Ran 0 tests" in output:
        return False, outcome.exit_code, output
    return outcome.exit_code == 0, outcome.exit_code, output


def _run_verification_tests(
    disposable_ws: Path,
    profile: Literal["none", "pytest", "unittest"],
    temp_dir: Path,
    *,
    cancel_event: asyncio.Event | None = None,
    timeout_seconds: float | None = None,
) -> tuple[bool | None, int | None, str]:
    return asyncio.run(
        _run_verification_tests_async(
            disposable_ws,
            profile,
            temp_dir,
            cancel_event=cancel_event,
            timeout_seconds=timeout_seconds,
        )
    )


def _fingerprint_doc(doc: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _patch_digest(changes: tuple[CodingFileChangeView, ...]) -> str:
    canonical = [
        {
            "path": c.path,
            "kind": c.kind,
            "before_sha256": c.before_sha256,
            "after_sha256": c.after_sha256,
            "unified_diff": c.unified_diff,
        }
        for c in sorted(changes, key=lambda item: item.path)
    ]
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _apply_disposable_acls(
    *,
    temp_dir: Path,
    disposable_ws: Path,
    codex_home: Path,
    app_sid: str,
    owner_sid: str,
) -> None:
    git_dir = disposable_ws / ".git"
    git_cfg = git_dir / "config"
    for target in (temp_dir, disposable_ws, codex_home):
        subprocess.run(
            ["icacls.exe", str(target), "/grant", f"*{app_sid}:(OI)(CI)M"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
        )
    subprocess.run(
        [
            "icacls.exe",
            str(git_dir),
            "/inheritance:r",
            "/grant:r",
            f"*{owner_sid}:(OI)(CI)F",
            f"*{SYSTEM_SID}:(OI)(CI)F",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            "icacls.exe",
            str(git_cfg),
            "/inheritance:r",
            "/grant:r",
            f"*{owner_sid}:F",
            f"*{SYSTEM_SID}:F",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
    )


def _attestation_view(att: CodexRuntimeAttestation | None) -> CodingAttestationView | None:
    if att is None:
        return None
    return CodingAttestationView(
        eligible=att.eligible,
        executable_sha256=att.executable_sha256,
        enforcer_sha256=att.wfp_enforcer_sha256,
        appcontainer_profile=att.appcontainer_profile,
        appcontainer_sid=att.appcontainer_sid,
        broker_endpoint=att.broker_endpoint,
        wfp_verified=att.wfp_verified,
        wfp_sublayer_weight=att.wfp_sublayer_weight,
        expected_sublayer_weight=att.expected_sublayer_weight,
        wfp_filter_count=att.wfp_filter_count,
        wfp_policy_digest=att.wfp_policy_digest,
        clear_action_right=att.clear_action_right,
        external_preempting_permits=att.external_preempting_permits,
        attested_at=att.attested_at,
        blockers=list(att.blockers),
    )


class CodingWorkflowManager:
    """Cohesive 7-stage backend orchestrator for the commissioned Codex agent."""

    def __init__(
        self,
        *,
        database: Database,
        settings: Settings,
        project_root: Path,
        workspace_root: Path,
        clock: Callable[[], datetime],
        codex_upstream_transport: httpx.BaseTransport | None = None,
        codex_attestation_fn: AttestationFn | None = None,
    ) -> None:
        if codex_upstream_transport is not None and (
            settings.app_env != "test"
            or settings.enable_live_chat
            or settings.enable_live_providers
            or settings.openai_api_key is not None
        ):
            raise ValueError(
                "Simulated Codex upstream transport requires offline app_env='test' mode."
            )
        self._db = database
        self._settings = settings
        self._project_root = project_root
        self._workspace_root = workspace_root
        self._clock = clock
        self._codex_upstream_transport = codex_upstream_transport
        self._attestation_fn: AttestationFn = (
            codex_attestation_fn or verify_codex_runtime_attestation
        )
        self._requests = KeyLocks()
        self._streams = ProgressStreams()
        self._state: OrderedDict[UUID, _CodingTaskState] = OrderedDict()
        self._state_lock = RLock()
        self._exec_lock = asyncio.Lock()
        self._active_exec_task_id: UUID | None = None
        self._backup_root: Path | None = (
            database.path.parent / "coding-backups" if database.path is not None else None
        )
        self._temp_backup_dir: tempfile.TemporaryDirectory[str] | None = None

    def _get_backup_root(self) -> Path:
        if self._backup_root is not None:
            self._backup_root.mkdir(parents=True, exist_ok=True)
            return self._backup_root
        if self._temp_backup_dir is None:
            self._temp_backup_dir = tempfile.TemporaryDirectory(prefix="ai-coding-backups-")
        return Path(self._temp_backup_dir.name)

    def _codex_paths(self) -> tuple[Path, Path]:
        return (
            self._project_root / "vendor" / "codex" / CODEX_PINNED_RELEASE / "codex.exe",
            self._project_root / "vendor" / "codex-policy-enforcer" / "CodexPolicyEnforcer.exe",
        )

    def evaluate_codex_eligibility(self, now: datetime | None = None) -> CodexEligibility:
        """Compute fresh, non-cached execution eligibility from real attestation & policy."""
        ts = now or self._clock()
        month = ts.astimezone(UTC).strftime("%Y-%m")

        def _read_db(conn: sqlite3.Connection) -> tuple[bool, bool, bool, int, int, int]:
            ctrl = TaskRecords(conn).controls()
            bal = LedgerRecords(conn).balance(month)
            return (
                ctrl.stop_latched,
                ctrl.restore_pending,
                ctrl.billing_review_pending,
                bal.settled,
                bal.held,
                bal.available,
            )

        stop_latched, restore_pending, billing_pending, settled, held, available = self._db.read(
            _read_db
        )
        luna = get_reviewed_profile(CODEX_PROFILE_KEY, ts)

        codex_exe, enforcer_exe = self._codex_paths()
        att: CodexRuntimeAttestation | None = None
        if codex_exe.is_file() and enforcer_exe.is_file():
            att = self._attestation_fn(
                repo_root=self._project_root,
                codex_exe=codex_exe,
                enforcer_exe=enforcer_exe,
                broker_port=CODEX_COMMISSIONED_BROKER_PORT,
                expected_codex_sha256=CODEX_PINNED_EXE_SHA256,
            )

        simulated = self._codex_upstream_transport is not None
        live_ready = (
            self._db.path is not None
            and (self._settings.enable_live_chat or self._settings.hybrid_provider("openai"))
            and valid_live_api_key(self._settings.openai_api_key)
        )

        if stop_latched:
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=bool(att and att.eligible),
                blocked_code="STOP_ACTIVE",
                blocked_reason="Durable Emergency Stop is active; coding execution is blocked.",
                simulated_provider=simulated,
                attestation=att,
                stop_active=True,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        if restore_pending or billing_pending:
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=bool(att and att.eligible),
                blocked_code="RECONCILIATION_REQUIRED",
                blocked_reason="Accounting reconciliation is pending before new execution.",
                simulated_provider=simulated,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        if not codex_exe.is_file():
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=False,
                blocked_code="AGENT_NOT_INSTALLED",
                blocked_reason=(
                    f"Pinned Codex CLI {CODEX_PINNED_RELEASE} is not installed under vendor/codex/."
                ),
                simulated_provider=simulated,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        if att is None or not att.eligible:
            detail = ", ".join(att.blockers) if att is not None else "WFP_ENFORCER_MISSING"
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=False,
                blocked_code="AGENT_ISO_UNCOMMISSIONED",
                blocked_reason=(
                    f"Codex runtime attestation failed ({detail}). "
                    "Execution remains blocked until isolation & WFP verify cleanly."
                ),
                simulated_provider=simulated,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        try:
            luna.pricing.effective(luna.destination, ts)
        except Exception:
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=True,
                blocked_code="UNKNOWN_PRICING",
                blocked_reason="Reviewed gpt-6-luna tariff is outside its valid window.",
                simulated_provider=simulated,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        if not simulated and not live_ready:
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=True,
                blocked_code="PROVIDER_UNAVAILABLE",
                blocked_reason=(
                    "Live OpenAI credential or durable ledger mode is not enabled "
                    "in the running server session."
                ),
                simulated_provider=False,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        if available < 1:
            return CodexEligibility(
                execution_permitted=False,
                os_isolation_verified=True,
                blocked_code="BUDGET_DENIED",
                blocked_reason="Monthly operational ceiling reached.",
                simulated_provider=simulated,
                attestation=att,
                settled_micro_usd=settled,
                held_micro_usd=held,
                available_micro_usd=available,
                rate_id=str(luna.pricing.revision.id),
            )
        return CodexEligibility(
            execution_permitted=True,
            os_isolation_verified=True,
            simulated_provider=simulated,
            attestation=att,
            settled_micro_usd=settled,
            held_micro_usd=held,
            available_micro_usd=available,
            rate_id=str(luna.pricing.revision.id),
        )

    def _workflow_stages(
        self,
        elig: CodexEligibility,
        task: _CodingTaskState | None = None,
    ) -> list[CodingWorkflowStageView]:
        if task is not None:
            st = task.status
            if st == "awaiting_execution_approval":
                return [
                    CodingWorkflowStageView(
                        stage_id="user_request",
                        label="User request",
                        status="completed",
                        detail=(
                            f"Workspace {task.workspace_name} · {len(task.target_paths)} target(s)."
                        ),
                    ),
                    CodingWorkflowStageView(
                        stage_id="task_proposal",
                        label="Task proposal",
                        status="completed",
                        detail="Fresh attestation, path guard, and budget validated.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="owner_approval",
                        label="Owner approval",
                        status="active",
                        detail="Single-use R3 execution approval pending your decision.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="isolated_execution",
                        label="Isolated execution",
                        status="pending_commissioning",
                        detail="Awaiting owner approval before launching LPAC + broker.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="independent_verification",
                        label="Independent verification",
                        status="pending_commissioning",
                        detail="Post-run SHA-256 diff and bounded test suite.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="diff_review",
                        label="Diff review",
                        status="pending_commissioning",
                        detail="Inspect unified diff & telemetry before applying.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="explicit_application",
                        label="Explicit application",
                        status="pending_commissioning",
                        detail="Separate R3 apply approval required (backup + rollback).",
                    ),
                ]
            if st == "running":
                return [
                    CodingWorkflowStageView(
                        stage_id="user_request",
                        label="User request",
                        status="completed",
                        detail=f"Workspace {task.workspace_name}.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="task_proposal",
                        label="Task proposal",
                        status="completed",
                        detail="Policy & attestation bound to approval fingerprint.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="owner_approval",
                        label="Owner approval",
                        status="completed",
                        detail="Single-use R3 execution approval consumed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="isolated_execution",
                        label="Isolated execution",
                        status="active",
                        detail="Executing Codex inside enrolled LPAC + WFP + broker.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="independent_verification",
                        label="Independent verification",
                        status="pending_commissioning",
                        detail="Will verify diff, digests, and bounded tests.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="diff_review",
                        label="Diff review",
                        status="pending_commissioning",
                        detail="Awaiting verified patch.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="explicit_application",
                        label="Explicit application",
                        status="pending_commissioning",
                        detail="Separate explicit decision required.",
                    ),
                ]
            if st == "ready_for_review":
                return [
                    CodingWorkflowStageView(
                        stage_id="user_request",
                        label="User request",
                        status="completed",
                        detail=f"Workspace {task.workspace_name}.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="task_proposal",
                        label="Task proposal",
                        status="completed",
                        detail="Policy & attestation verified.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="owner_approval",
                        label="Owner approval",
                        status="completed",
                        detail="Single-use R3 execution approval consumed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="isolated_execution",
                        label="Isolated execution",
                        status="completed",
                        detail="Disposable copy run exited 0 and quiesced cleanly.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="independent_verification",
                        label="Independent verification",
                        status="completed",
                        detail="Diff containment, digests, and tests passed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="diff_review",
                        label="Diff review",
                        status="active",
                        detail="Review untrusted unified diff and telemetry.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="explicit_application",
                        label="Explicit application",
                        status="active",
                        detail="Approve or reject separate R3 patch application.",
                    ),
                ]
            if st in {"applied", "rolled_back"}:
                return [
                    CodingWorkflowStageView(
                        stage_id="user_request",
                        label="User request",
                        status="completed",
                        detail=f"Workspace {task.workspace_name}.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="task_proposal",
                        label="Task proposal",
                        status="completed",
                        detail="Policy & attestation verified.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="owner_approval",
                        label="Owner approval",
                        status="completed",
                        detail="Execution approval consumed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="isolated_execution",
                        label="Isolated execution",
                        status="completed",
                        detail="Isolated Codex run completed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="independent_verification",
                        label="Independent verification",
                        status="completed",
                        detail="Verification passed.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="diff_review",
                        label="Diff review",
                        status="completed",
                        detail="Owner reviewed unified diff.",
                    ),
                    CodingWorkflowStageView(
                        stage_id="explicit_application",
                        label="Explicit application",
                        status="completed",
                        detail=(
                            "Patch applied with backup (rollback available)."
                            if st == "applied"
                            else "Applied patch rolled back to original digests."
                        ),
                    ),
                ]
            return [
                CodingWorkflowStageView(
                    stage_id="user_request",
                    label="User request",
                    status="completed",
                    detail=f"Workspace {task.workspace_name}.",
                ),
                CodingWorkflowStageView(
                    stage_id="task_proposal",
                    label="Task proposal",
                    status="completed",
                    detail="Proposal recorded.",
                ),
                CodingWorkflowStageView(
                    stage_id="owner_approval",
                    label="Owner approval",
                    status="failed" if st == "rejected" else "completed",
                    detail=f"Task status: {st}.",
                ),
                CodingWorkflowStageView(
                    stage_id="isolated_execution",
                    label="Isolated execution",
                    status="failed" if st in {"failed", "timed_out", "cancelled"} else "blocked",
                    detail=task.error_message or f"Task ended with status {st}.",
                ),
                CodingWorkflowStageView(
                    stage_id="independent_verification",
                    label="Independent verification",
                    status=(
                        "failed"
                        if (task.verification is not None and not task.verification.passed)
                        else "pending_commissioning"
                    ),
                    detail=(
                        "Verification failed — patch application denied."
                        if (task.verification is not None and not task.verification.passed)
                        else "Not passed."
                    ),
                ),
                CodingWorkflowStageView(
                    stage_id="diff_review",
                    label="Diff review",
                    status="pending_commissioning",
                    detail="Diagnostic inspection only.",
                ),
                CodingWorkflowStageView(
                    stage_id="explicit_application",
                    label="Explicit application",
                    status="blocked",
                    detail="Patch application unavailable.",
                ),
            ]

        ready = elig.execution_permitted
        return [
            CodingWorkflowStageView(
                stage_id="user_request",
                label="User request",
                status="ready",
                detail="Select authorized workspace, goal, and relative target paths.",
            ),
            CodingWorkflowStageView(
                stage_id="task_proposal",
                label="Task proposal",
                status="ready",
                detail="Fresh policy, attestation, Emergency Stop, and $27/$3 budget check.",
            ),
            CodingWorkflowStageView(
                stage_id="owner_approval",
                label="Owner approval",
                status="ready" if ready else "blocked",
                detail=(
                    "Single-use R3 approval bound to exact binary, WFP digest, and $0.05 cap."
                    if ready
                    else (elig.blocked_reason or "Blocked until commissioning passes.")
                ),
            ),
            CodingWorkflowStageView(
                stage_id="isolated_execution",
                label="Isolated execution",
                status="ready" if ready else "blocked",
                detail=(
                    "Enrolled LPAC + WFP 0xFFFC + CodexApiBroker on disposable copy."
                    if ready
                    else (elig.blocked_reason or "Blocked until AGENT-ISO-01/02 + WFP pass.")
                ),
            ),
            CodingWorkflowStageView(
                stage_id="independent_verification",
                label="Independent verification",
                status="ready" if ready else "pending_commissioning",
                detail="Post-run SHA-256 snapshot diff and bounded unittest/pytest check.",
            ),
            CodingWorkflowStageView(
                stage_id="diff_review",
                label="Diff review",
                status="ready" if ready else "pending_commissioning",
                detail="Inspect untrusted unified diff, digests, and broker telemetry.",
            ),
            CodingWorkflowStageView(
                stage_id="explicit_application",
                label="Explicit application",
                status="ready" if ready else "pending_commissioning",
                detail="Separate R3 apply approval with atomic backup and rollback.",
            ),
        ]

    def list_agents(self) -> CodingAgentsResponse:
        now = self._clock()
        elig = self.evaluate_codex_eligibility(now)
        discoveries = discover_coding_agents(project_root=self._project_root)
        workspaces = [
            CodingWorkspaceView(
                workspace_id=w.workspace_id,
                name=w.name,
                file_count=w.file_count,
                has_git=w.has_git,
                sample_files=list(w.sample_files),
            )
            for w in list_authorized_workspaces(self._workspace_root)
        ]

        views: list[CodingAgentView] = []
        for item in discoveries:
            spec = SPEC_BY_ID.get(item.agent_id)
            exe_name = Path(item.executable_path).name if item.executable_path else None
            untrusted = (
                item.capability_state == "blocked"
                and not item.trust_verified
                and item.executable_path is not None
            )
            is_codex = item.agent_id == CODEX_AGENT_ID
            if is_codex and elig.execution_permitted:
                cap_state: Literal[
                    "not_installed", "detected_untrusted", "blocked", "available"
                ] = "available"
                blocked_reason = (
                    "Commissioned with simulated test provider (offline mode)."
                    if elig.simulated_provider
                    else "Commissioned & attested (WFP + LPAC + broker). Requires R3 approval."
                )
                os_iso = True
                permitted = True
            elif is_codex:
                if item.capability_state == "not_installed":
                    cap_state = "not_installed"
                elif untrusted:
                    cap_state = "detected_untrusted"
                else:
                    cap_state = "blocked"
                blocked_reason = elig.blocked_reason or "Codex execution is currently blocked."
                os_iso = elig.os_isolation_verified
                permitted = False
            else:
                if item.capability_state == "not_installed":
                    cap_state = "not_installed"
                    blocked_reason = (
                        "CLI not installed on this host. Only the attested Codex CLI "
                        "is commissioned in P3-04C."
                    )
                elif untrusted:
                    cap_state = "detected_untrusted"
                    blocked_reason = (
                        f"Detected executable failed trust validation "
                        f"({item.trust_rejection_reason or 'UNTRUSTED'})."
                    )
                else:
                    cap_state = "blocked"
                    blocked_reason = (
                        "Detected on host, but this specialist agent is not commissioned "
                        "for isolated execution."
                    )
                os_iso = False
                permitted = False

            views.append(
                CodingAgentView(
                    agent_id=item.agent_id,
                    display_name=item.display_name,
                    capability_state=cap_state,
                    detected=item.executable_path is not None,
                    executable_name=exe_name,
                    executable_sha256=item.executable_sha256,
                    trust_verified=item.trust_verified,
                    os_isolation_verified=os_iso,
                    execution_permitted=permitted,
                    blocked_reason=blocked_reason,
                    install_hint=spec.install_hint if spec else item.install_hint,
                    official_docs_url=spec.official_docs_url if spec else item.official_docs_url,
                    estimated_download_mb=item.estimated_download_mb,
                    estimated_disk_mb=item.estimated_disk_mb,
                    requires_admin=item.requires_admin,
                )
            )

        att = elig.attestation
        if elig.execution_permitted and att is not None:
            mode_label = "simulated test upstream" if elig.simulated_provider else "live OpenAI"
            isolation_summary = (
                f"Real Codex {CODEX_PINNED_RELEASE} attested & eligible "
                f"(LPAC + WFP sublayer {att.wfp_sublayer_weight}, {att.wfp_filter_count} filters, "
                f"broker-only 127.0.0.1:{CODEX_COMMISSIONED_BROKER_PORT}, {mode_label}). "
                "Single-use R3 approval required per execution and per patch apply."
            )
        else:
            isolation_summary = elig.blocked_reason or (
                "Real coding-agent execution is blocked pending verified runtime attestation."
            )

        return CodingAgentsResponse(
            agents=views,
            real_execution_permitted=elig.execution_permitted,
            isolation_summary=isolation_summary,
            workflow_stages=self._workflow_stages(elig),
            attestation=_attestation_view(att),
            workspaces=workspaces,
        )

    def prepare_task(self, owner: str, body: CodingPrepareRequest) -> CodingPrepareResponse:
        del owner
        spec = SPEC_BY_ID.get(body.agent_id)
        if spec is None:
            raise PublicError(422, "INVALID_INPUT", "Unknown coding agent identifier.")
        goal = body.goal.strip()
        if not goal:
            raise PublicError(422, "INVALID_INPUT", "Coding task goal must not be blank.")
        if contains_credential(goal):
            raise PublicError(
                422, "CREDENTIAL_DATA_DENIED", "Task goal must not contain credentials."
            )
        normalized_paths = _normalize_target_paths(body.target_paths)
        context: CodingContext | None = None
        if body.workspace_id:
            space = resolve_authorized_workspace(self._workspace_root, body.workspace_id)
            context = _build_context(space.path, goal, tuple(normalized_paths))

        elig = self.evaluate_codex_eligibility()
        is_codex = body.agent_id == CODEX_AGENT_ID
        permitted = is_codex and elig.execution_permitted
        if permitted:
            blocked_code: str | None = None
            blocked_reason = (
                "Eligible for single-use R3 execution proposal on a disposable workspace copy."
            )
            status: Literal["ready", "blocked"] = "ready"
        elif not is_codex:
            discoveries = {
                d.agent_id: d for d in discover_coding_agents(project_root=self._project_root)
            }
            agent = discoveries.get(body.agent_id)
            if agent is None or agent.capability_state == "not_installed":
                blocked_code = "AGENT_NOT_INSTALLED"
                blocked_reason = f"{spec.display_name} is not installed on this host."
            else:
                blocked_code = "AGENT_UNCOMMISSIONED"
                blocked_reason = f"{spec.display_name} is not commissioned for isolated execution."
            status = "blocked"
        else:
            blocked_code = elig.blocked_code or "AGENT_ISO_UNCOMMISSIONED"
            blocked_reason = elig.blocked_reason or "Codex execution is blocked."
            status = "blocked"

        tariff = get_reviewed_profile(CODEX_PROFILE_KEY, self._clock()).pricing.tariff
        approval_reqs = [
            f"Pinned {CODEX_PINNED_RELEASE} executable SHA-256 verified under vendor/codex/",
            "Live WFP broker-only egress verification (127.0.0.1:49871, zero preempting permits)",
            "Single-use R3 execution approval bound to workspace, target paths, and spend cap",
            "Separate single-use R3 patch application approval bound to verified patch digest",
        ]
        return CodingPrepareResponse(
            agent_id=spec.agent_id,
            display_name=spec.display_name,
            execution_permitted=permitted,
            status=status,
            blocked_code=blocked_code,
            blocked_reason=blocked_reason,
            normalized_target_paths=normalized_paths,
            context_files=_context_views(context),
            context_tokens=context.tokens if context else 0,
            policy_summary={
                "allow_git_mutations": False,
                "allow_auto_apply": False,
                "allow_shell_interpolation": False,
                "allow_retries": False,
                "allow_fallback": False,
                "disposable_workspace_required": True,
                "broker_required": True,
                "tool_mode": "direct",
                "lpac_shell": "cmd.exe",
                "verification_profile": body.verification_profile,
                "model": CODEX_DEFAULT_MODEL,
                **CODEX_RUN_LIMITS.document(),
                "spend_cap_micro_usd": body.requested_spend_cap_micro_usd,
            },
            budget_preview={
                "requested_spend_cap_micro_usd": body.requested_spend_cap_micro_usd,
                "worst_case_per_request_micro_usd": (
                    CODEX_RUN_LIMITS.worst_case_request_micro_usd(tariff)
                ),
                "worst_case_run_micro_usd": CODEX_RUN_LIMITS.worst_case_micro_usd(tariff),
                "operational_ceiling_micro_usd": OPERATIONAL_CEILING,
                "safety_reserve_micro_usd": 3_000_000,
                "settled_micro_usd": elig.settled_micro_usd,
                "held_micro_usd": elig.held_micro_usd,
                "available_micro_usd": elig.available_micro_usd,
            },
            approval_requirements=approval_reqs,
            proposed_changes=[],
            verification_results=[],
            workflow_stages=self._workflow_stages(elig),
        )

    def proposals(self, owner: str) -> CodingProposalsResponse:
        elig = self.evaluate_codex_eligibility()
        proposal_docs: list[dict[str, object]] = []
        verif_docs: list[dict[str, object]] = []
        for state in reversed(list(self._state.values())):
            if state.owner_id != owner:
                continue
            if state.staged_changes:
                proposal_docs.append(
                    {
                        "task_id": str(state.task_id),
                        "workspace_name": state.workspace_name,
                        "status": state.status,
                        "changed_paths": [c.path for c in state.staged_changes],
                        "patch_digest": state.patch_digest,
                    }
                )
            if state.verification is not None:
                verif_docs.append(
                    {
                        "task_id": str(state.task_id),
                        "passed": state.verification.passed,
                        "unittest_rc": state.verification.test_exit_code,
                        "failure_reasons": state.verification.failure_reasons,
                    }
                )
        reason = (
            "Live proposals reflect verified disposable-copy coding runs in this session."
            if proposal_docs
            else (
                "No coding proposals yet. Submit a task above to begin the 7-stage workflow."
                if elig.execution_permitted
                else (elig.blocked_reason or "Real coding-agent execution is blocked.")
            )
        )
        return CodingProposalsResponse(
            real_execution_permitted=elig.execution_permitted,
            blocked_reason=reason,
            proposals=proposal_docs,
            verification_results=verif_docs,
        )

    @contextmanager
    def request(
        self, owner: str, body: CodingTaskCreateRequest, key: str | None, workflow_id: UUID | None
    ) -> Iterator[CodingTaskDetail | None]:
        """Hold one keyed request. Gives the task that the same request created before."""
        if key is None:
            yield None
            return
        with self._requests.hold((owner, key)):
            known = self._db.read(lambda conn: TaskRecords(conn).task_by_key(owner, key))
            if known is None:
                yield None
                return
            content = self._content(body, workflow_id)
            if known.execution_owner != "coding" or known.metadata.get("request") != content:
                raise IdempotencyConflict("Intake key is bound to a different request.")
            yield self.get_task(owner, known.id)

    @staticmethod
    def _content(body: CodingTaskCreateRequest, workflow_id: UUID | None) -> str:
        return request_digest(body.model_dump(mode="json"), workflow_id and str(workflow_id))

    def create_task(
        self,
        owner: str,
        body: CodingTaskCreateRequest,
        *,
        key: str | None = None,
        workflow_id: UUID | None = None,
        still: Callable[[], bool] = lambda: True,
    ) -> CodingTaskDetail:
        with self.request(owner, body, key, workflow_id) as earlier:
            return earlier or self._create_task(owner, body, key, workflow_id, still)

    def _create_task(
        self,
        owner: str,
        body: CodingTaskCreateRequest,
        key: str | None,
        workflow_id: UUID | None,
        still: Callable[[], bool],
    ) -> CodingTaskDetail:
        if body.agent_id != CODEX_AGENT_ID:
            raise PublicError(
                403,
                "AGENT_BLOCKED",
                "Only the attested OpenAI Codex CLI is permitted for execution in P3-04C.",
            )
        goal = body.goal.strip()
        if not goal:
            raise PublicError(422, "INVALID_INPUT", "Coding task goal must not be blank.")
        if contains_credential(goal):
            raise PublicError(
                422, "CREDENTIAL_DATA_DENIED", "Task goal must not contain credentials."
            )
        target_paths = tuple(_normalize_target_paths(body.target_paths))
        ws = resolve_authorized_workspace(self._workspace_root, body.workspace_id)
        original_digests = _hash_workspace_files(ws.path, target_paths)
        context = _build_context(ws.path, goal, target_paths)

        now = self._clock()
        elig = self.evaluate_codex_eligibility(now)
        if not elig.execution_permitted or elig.attestation is None:
            status_code = 503 if elig.blocked_code == "STOP_ACTIVE" else 403
            if elig.blocked_code == "BUDGET_DENIED":
                status_code = 402
            raise PublicError(
                status_code,
                elig.blocked_code or "AGENT_ISO_UNCOMMISSIONED",
                elig.blocked_reason or "Codex execution is blocked.",
            )
        if body.requested_spend_cap_micro_usd > elig.available_micro_usd:
            raise PublicError(
                402,
                "BUDGET_DENIED",
                "Requested spend cap exceeds available operational budget.",
            )

        att = elig.attestation
        luna = get_reviewed_profile(CODEX_PROFILE_KEY, now)
        exec_step_id = uuid4()
        exec_approval_id = uuid4()
        expires_at = now + timedelta(seconds=EXEC_APPROVAL_TTL_SECONDS)
        snapshot_doc: dict[str, object] = {
            "risk_tier": "R3",
            "stage": "isolated_execution",
            "agent_id": CODEX_AGENT_ID,
            "codex_sha256": att.executable_sha256,
            "enforcer_sha256": att.wfp_enforcer_sha256,
            "appcontainer_sid": att.appcontainer_sid,
            "wfp_policy_digest": att.wfp_policy_digest,
            "wfp_sublayer_weight": att.wfp_sublayer_weight,
            "workspace_id": ws.workspace_id,
            "workspace_name": ws.name,
            "goal_sha256": _sha256_bytes(goal.encode("utf-8")),
            "target_paths": list(target_paths),
            "context_sha256": context.digest,
            "context_files": [vars(item) for item in context.files],
            "context_tokens": context.tokens,
            "developer_instructions_sha256": _sha256_bytes(DEVELOPER_INSTRUCTIONS_TOML.encode()),
            "verification_profile": body.verification_profile,
            "model": luna.destination.model,
            "rate_id": str(luna.pricing.revision.id),
            **CODEX_RUN_LIMITS.document(),
            "spend_cap_micro_usd": body.requested_spend_cap_micro_usd,
            "worst_case_run_micro_usd": CODEX_RUN_LIMITS.worst_case_micro_usd(luna.pricing.tariff),
            "simulated_provider": elig.simulated_provider,
            "allow_retries": False,
            "allow_fallback": False,
            "allow_git_mutations": False,
            "allow_auto_apply": False,
        }
        fingerprint = _fingerprint_doc(snapshot_doc)

        def _persist(conn: sqlite3.Connection) -> _CodingTaskState:
            LedgerRecords(conn).ensure_rate(luna.pricing.revision)
            recs = TaskRecords(conn)
            task, _ = intake(
                recs,
                owner,
                TaskIntake(
                    instruction=(f"P3-04C Codex task ({ws.name}): {goal[:240]}"),
                    idempotency_key=key,
                    metadata={} if key is None else {"request": self._content(body, workflow_id)},
                ),
                IntakeAdmission(deadline=now + timedelta(minutes=20)),
                now,
                execution_owner="coding",
            )
            recs.create_step(
                Step(
                    id=exec_step_id,
                    task_id=task.id,
                    ordinal=1,
                    version=1,
                    tool_id="coding_agent.execute",
                    tool_version="p3-04c",
                    arguments={
                        "agent_id": CODEX_AGENT_ID,
                        "workspace_id": ws.workspace_id,
                        "target_paths": list(target_paths),
                        "model": luna.destination.model,
                        "spend_cap_micro_usd": body.requested_spend_cap_micro_usd,
                    },
                    risk="R3",
                    status="AWAITING_APPROVAL",
                )
            )
            recs.create_approval(
                Approval(
                    id=exec_approval_id,
                    task_id=task.id,
                    step_id=exec_step_id,
                    step_version=1,
                    owner_id=owner,
                    snapshot=cast_doc(snapshot_doc),
                    fingerprint=fingerprint,
                    expires_at=expires_at,
                    status="PENDING",
                )
            )
            recs.append_audit(
                AuditEntry(
                    actor=owner,
                    task_id=task.id,
                    step_id=exec_step_id,
                    event_code="coding_task_proposed",
                    evidence_refs=(str(exec_approval_id), fingerprint, ws.workspace_id),
                    occurred_at=now,
                )
            )

            state = _CodingTaskState(
                task_id=task.id,
                owner_id=owner,
                agent_id=CODEX_AGENT_ID,
                display_name="OpenAI Codex CLI",
                workspace_id=ws.workspace_id,
                workspace_name=ws.name,
                workspace_path=ws.path,
                goal=goal,
                target_paths=target_paths,
                verification_profile=body.verification_profile,
                spend_cap_micro_usd=body.requested_spend_cap_micro_usd,
                simulated_provider=elig.simulated_provider,
                status="awaiting_execution_approval",
                created_at=now,
                updated_at=now,
                exec_step_id=exec_step_id,
                exec_approval_id=exec_approval_id,
                exec_approval_status="PENDING",
                exec_approval_fingerprint=fingerprint,
                exec_approval_expires_at=expires_at,
                exec_snapshot=snapshot_doc,
                expected_original_digests=original_digests,
                context=context,
            )
            # One transaction: a proposal and its key are stored completely or not at all.
            self._emit(
                state,
                "proposal_created",
                "R3 execution proposal created; awaiting approval.",
                connection=conn,
            )
            return state

        if not still():
            raise _session_ended()
        state = self._db.write(_persist)
        with self._state_lock:
            self._state[state.task_id] = state
            while len(self._state) > MAX_TRACKED_TASKS:
                oldest_id, oldest = next(iter(self._state.items()))
                if oldest.status == "running":
                    break
                self._state.pop(oldest_id)
        return self._detail_view(state, elig)

    def recover(self) -> None:
        now = self._clock()

        def reconcile(conn: sqlite3.Connection) -> None:
            records = TaskRecords(conn)
            while rows := conn.execute(
                "SELECT id FROM tasks WHERE execution_owner='coding' AND status IN "
                "('QUEUED','RUNNING','VERIFYING','AWAITING_APPROVAL') LIMIT 32"
            ).fetchall():
                for row in rows:
                    task = records.task(UUID(row[0]))
                    if task:
                        history.interrupt(records, task, now)

        self._db.write(reconcile)

    def busy(self) -> bool:
        return self._exec_lock.locked() or self._active_exec_task_id is not None

    def list_tasks(self, owner: str) -> list[CodingTaskSummary]:
        items: list[CodingTaskSummary] = []
        with self._state_lock:
            live_ids = set(self._state)
            for state in reversed(list(self._state.values())):
                if state.owner_id != owner:
                    continue
                items.append(
                    CodingTaskSummary(
                        task_id=str(state.task_id),
                        agent_id=state.agent_id,
                        workspace_id=state.workspace_id,
                        workspace_name=state.workspace_name,
                        goal=state.goal[:160],
                        status=state.status,
                        simulated_provider=state.simulated_provider,
                        changed_file_count=len(state.staged_changes),
                        verification_passed=(
                            state.verification.passed if state.verification is not None else None
                        ),
                        settled_micro_usd=(
                            state.telemetry.settled_micro_usd if state.telemetry is not None else 0
                        ),
                        created_at=state.created_at.isoformat(),
                        updated_at=state.updated_at.isoformat(),
                    )
                )

        def query(conn: sqlite3.Connection) -> list[CodingTaskSummary]:
            records = TaskRecords(conn)
            rows = conn.execute(
                "SELECT id FROM tasks WHERE execution_owner='coding' AND owner_id=? "
                "ORDER BY updated_at DESC LIMIT ?",
                (owner, MAX_TRACKED_TASKS),
            )
            return [
                history.summary(d)
                for row in rows
                if UUID(row[0]) not in live_ids
                and (d := history.read(records.task(UUID(row[0])), owner))
            ]

        items.extend(self._db.read(query))
        return sorted(items, key=lambda item: item.updated_at, reverse=True)[:MAX_TRACKED_TASKS]

    def get_task(self, owner: str, task_id: UUID) -> CodingTaskDetail:
        with self._state_lock:
            in_memory = task_id in self._state
        if not in_memory:
            restored = self._db.read(
                lambda conn: history.read(TaskRecords(conn).task(task_id), owner)
            )
            if restored:
                return restored
        state = self._require_state(owner, task_id)
        elig = self.evaluate_codex_eligibility()
        return self._detail_view(state, elig)

    def expire_approvals(self, owner: str) -> None:
        """Expire overdue approvals. Reading approvals must never change any other state."""
        now = self._clock()
        live, _ = self._db.read(
            lambda c: TaskRecords(c).owner_approvals(owner, live=True, coding=True)
        )
        for stored in live:
            if now >= stored.expires_at:
                try:
                    self._expire(stored, now)
                except Conflict:
                    continue  # A decision or another reader closed it first.

    def _expire(self, stored: Approval, now: datetime) -> None:
        """Mark an overdue approval as expired and close its task."""
        with self._state_lock:
            state = self._state.get(stored.task_id)

        def expire(conn: sqlite3.Connection) -> None:
            records = TaskRecords(conn)
            records.save_approval(
                stored.model_copy(update={"status": "EXPIRED", "decided_at": now}), stored.status
            )
            if state is not None:
                return
            # The live state was dropped, so close the durable history instead.
            detail = history.read(records.task(stored.task_id), stored.owner_id)
            if detail is None:
                return
            for view in (detail.execution_approval, detail.apply_approval):
                if view is not None and view.approval_id == str(stored.id):
                    view.status = "EXPIRED"
            detail.status = "failed"
            detail.error_code = "APPROVAL_EXPIRED"
            detail.updated_at = now.isoformat()
            history.save(records, detail, now, "expired")

        self._db.write(expire)
        if state is None:
            return
        with self._state_lock:
            if stored.id == state.exec_approval_id:
                label = "Execution"
                state.exec_approval_status = "EXPIRED"
            else:
                label = "Patch"
                state.apply_approval_status = "EXPIRED"
            state.status = "failed"
            state.error_code = "APPROVAL_EXPIRED"
            state.error_message = f"{label} approval expired before decision."
            state.updated_at = now
        self._emit(state, "expired", f"{label} approval expired.", terminal=True)

    async def decide_execution(
        self,
        owner: str,
        task_id: UUID,
        body: CodingApprovalActionRequest,
        *,
        still: Callable[[], bool] | None = None,
    ) -> tuple[CodingTaskDetail, int]:
        """``still`` is given only for the phone. Its slow checks must not block the event loop,
        because the gateway would then miss the core's heartbeat."""
        state = self._require_state(owner, task_id)
        if state.exec_approval_id != body.approval_id:
            raise PublicError(404, "APPROVAL_NOT_FOUND", "Execution approval ID does not match.")

        now = self._clock()
        stored = self._db.read(lambda c: TaskRecords(c).approval(state.exec_approval_id))
        if stored is None:
            raise PublicError(404, "APPROVAL_NOT_FOUND", "Execution approval not found.")
        if stored.status != "PENDING":
            raise PublicError(
                409,
                "APPROVAL_REPLAY_DENIED",
                f"Execution approval was already used or closed (status={stored.status}).",
            )
        if now >= stored.expires_at:
            self._expire(stored, now)
            raise PublicError(410, "APPROVAL_EXPIRED", "Execution approval has expired.")
        if not hmac.compare_digest(stored.fingerprint, body.fingerprint):
            raise PublicError(
                409, "APPROVAL_FINGERPRINT_MISMATCH", "Approval fingerprint does not match."
            )

        if still is not None and not still():
            raise _session_ended()
        if body.decision == "reject":

            def _reject(conn: sqlite3.Connection) -> None:
                recs = TaskRecords(conn)
                recs.save_approval(
                    stored.model_copy(update={"status": "REJECTED", "decided_at": now}), "PENDING"
                )
                recs.append_audit(
                    AuditEntry(
                        actor=owner,
                        task_id=state.task_id,
                        step_id=state.exec_step_id,
                        event_code="coding_execution_rejected",
                        evidence_refs=(str(stored.id),),
                        occurred_at=now,
                    )
                )

            self._db.write(_reject)
            with self._state_lock:
                state.exec_approval_status = "REJECTED"
                state.status = "rejected"
                state.updated_at = now
            self._emit(state, "rejected", "Execution approval rejected by owner.", terminal=True)
            return self._detail_view(state, await self._eligibility(now, still)), 200

        # The owner approved specific limits and contents. If any changed, that approval is void.
        limits = CODEX_RUN_LIMITS.document()
        void: tuple[str, str] | None = None
        if {name: stored.snapshot.get(name) for name in limits} != limits:
            void = "LIMITS_CHANGED", "Run limits"
        elif not self._context_is_current(state, state.workspace_path):
            void = "CONTEXT_CHANGED", "Project files"
        elif not self._price_is_current(state, now):
            void = "PRICE_CHANGED", "The model price"
        if void:
            code, what = void
            self._db.write(
                lambda c: TaskRecords(c).save_approval(
                    stored.model_copy(update={"status": "REVOKED", "decided_at": now}), "PENDING"
                )
            )
            with self._state_lock:
                state.exec_approval_status = "REVOKED"
                state.status = "failed"
                state.error_code = code
                state.error_message = f"{what} changed after this approval was proposed."
                state.updated_at = now
                error_msg = state.error_message
            self._emit(state, "failed", error_msg, terminal=True)
            raise PublicError(409, code, f"{what} changed. Create a new coding proposal.")

        # Fresh eligibility & attestation re-verification immediately prior to consumption!
        elig = await self._eligibility(now, still)
        # The checks took time off the event loop. The approval may have expired (laptop or phone)
        # and a phone sign-in may have ended.
        now = self._clock()
        if now >= stored.expires_at:
            if still is None or still():
                try:
                    self._expire(stored, now)
                except Conflict:
                    pass
            raise PublicError(410, "APPROVAL_EXPIRED", "Execution approval has expired.")
        if still is not None and not still():
            raise _session_ended()
        if not elig.execution_permitted or elig.attestation is None:
            status_code = 503 if elig.blocked_code == "STOP_ACTIVE" else 409
            if elig.blocked_code == "BUDGET_DENIED":
                status_code = 402
            raise PublicError(
                status_code,
                elig.blocked_code or "AGENT_ISO_UNCOMMISSIONED",
                elig.blocked_reason or "Codex execution is no longer eligible.",
            )
        att = elig.attestation
        snap = state.exec_snapshot
        if (
            att.executable_sha256 != snap.get("codex_sha256")
            or att.wfp_enforcer_sha256 != snap.get("enforcer_sha256")
            or att.wfp_policy_digest != snap.get("wfp_policy_digest")
            or att.wfp_sublayer_weight != snap.get("wfp_sublayer_weight")
            or att.appcontainer_sid != snap.get("appcontainer_sid")
        ):
            raise PublicError(
                409,
                "ATTESTATION_DRIFT",
                "Runtime binary, SID, or WFP policy drifted since approval was proposed.",
            )
        if state.spend_cap_micro_usd > elig.available_micro_usd:
            raise PublicError(
                402,
                "BUDGET_DENIED",
                "Monthly operational budget can no longer cover the requested spend cap.",
            )
        if self._exec_lock.locked() or self._active_exec_task_id is not None:
            raise PublicError(
                409,
                "CODING_EXECUTION_BUSY",
                "Another isolated Codex run is currently active on broker port 49871.",
            )

        # Atomically consume approval BEFORE launching any subprocess.
        def _consume(conn: sqlite3.Connection) -> None:
            recs = TaskRecords(conn)
            approved = stored.model_copy(update={"status": "APPROVED", "decided_at": now})
            recs.save_approval(approved, "PENDING")
            recs.append_audit(
                AuditEntry(
                    actor=owner,
                    task_id=state.task_id,
                    step_id=state.exec_step_id,
                    event_code="coding_execution_approved",
                    evidence_refs=(str(stored.id), stored.fingerprint),
                    occurred_at=now,
                )
            )
            consumed = approved.model_copy(update={"status": "CONSUMED", "consumed_at": now})
            recs.save_approval(consumed, "APPROVED")
            recs.append_audit(
                AuditEntry(
                    actor="coding-workflow",
                    task_id=state.task_id,
                    step_id=state.exec_step_id,
                    event_code="coding_execution_consumed",
                    evidence_refs=(str(stored.id), stored.fingerprint),
                    occurred_at=now,
                )
            )

        self._db.write(_consume)
        with self._state_lock:
            state.exec_approval_status = "CONSUMED"
            state.status = "running"
            state.updated_at = now
            self._active_exec_task_id = state.task_id
        self._emit(
            state, "approval_consumed", "Single-use R3 approval consumed; launching sandbox."
        )

        state.runner_task = asyncio.create_task(self._run_isolated_execution(state, att))
        return self._detail_view(state, elig), 202

    async def _eligibility(
        self, now: datetime, still: Callable[[], bool] | None
    ) -> CodexEligibility:
        return await asyncio.to_thread(self.evaluate_codex_eligibility, now)

    @staticmethod
    def _price_is_current(state: _CodingTaskState, now: datetime) -> bool:
        """The owner approved one price revision. A run never uses a different one."""
        revision = get_reviewed_profile(CODEX_PROFILE_KEY, now).pricing.revision
        return state.exec_snapshot.get("rate_id") == str(revision.id)

    @staticmethod
    def _context_is_current(state: _CodingTaskState, root: Path) -> bool:
        """Read every file again. A file that cannot be read now also counts as changed."""
        try:
            digest = _build_context(root, state.goal, state.target_paths).digest
        except PublicError:
            return False
        return (
            hmac.compare_digest(digest, state.context.digest)
            and state.exec_snapshot.get("context_sha256") == digest
        )

    async def _run_isolated_execution(
        self,
        state: _CodingTaskState,
        att: CodexRuntimeAttestation,
    ) -> None:
        async with self._exec_lock:
            codex_exe, _enforcer_exe = self._codex_paths()
            now = self._clock()
            luna = get_reviewed_profile(CODEX_PROFILE_KEY, now)
            app_sid = att.appcontainer_sid or ""
            sandbox: CodexLpacSandbox | None = None
            try:
                with tempfile.TemporaryDirectory(prefix="p304c-codex-") as td:
                    tmp = Path(td)
                    disposable_ws = tmp / "workspace"
                    codex_home = tmp / "codex-home"
                    codex_home.mkdir()
                    last_msg = tmp / "last_message.txt"

                    _copy_to_disposable(state.workspace_path, disposable_ws)
                    # The agent works on this copy, so it must match what the owner approved.
                    if not self._context_is_current(state, disposable_ws):
                        with self._state_lock:
                            state.status = "failed"
                            state.error_code = "CONTEXT_CHANGED"
                            state.error_message = (
                                "Project files changed after approval. Nothing ran."
                            )
                            err_msg = state.error_message
                        self._emit(state, "failed", err_msg, terminal=True)
                        return
                    if not self._price_is_current(state, now):
                        with self._state_lock:
                            state.status = "failed"
                            state.error_code = "PRICE_CHANGED"
                            state.error_message = (
                                "The model price changed after approval. Nothing ran."
                            )
                            err_msg = state.error_message
                        self._emit(state, "failed", err_msg, terminal=True)
                        return
                    git_cfg_path = disposable_ws / ".git" / "config"
                    git_cfg_before = _sha256_file(git_cfg_path)
                    before_snap, before_contents = snapshot_workspace(disposable_ws)

                    catalog_data = await asyncio.to_thread(_build_direct_luna_catalog, codex_exe)
                    cat_file = codex_home / "model_catalog.json"
                    cat_file.write_text(json.dumps(catalog_data), encoding="utf-8")

                    sandbox = CodexLpacSandbox(enrolled=True)
                    await asyncio.to_thread(
                        _apply_disposable_acls,
                        temp_dir=tmp,
                        disposable_ws=disposable_ws,
                        codex_home=codex_home,
                        app_sid=app_sid,
                        owner_sid=sandbox.owner,
                    )
                    self._emit(
                        state,
                        "disposable_copy_created",
                        f"Disposable copy prepared for {state.workspace_name}; .git protected.",
                    )

                    if state.cancel_event.is_set():
                        self._finish_cancelled(state, "Cancelled before broker startup.")
                        return

                    def _api_key_provider() -> str | None:
                        key = self._settings.openai_api_key
                        return key.get_secret_value() if key is not None else None

                    broker_policy = CodexBrokerPolicy(
                        task_id=state.task_id,
                        profile_id=luna.pricing.revision.id,
                        model=luna.destination.model,
                        upstream_url=CODEX_UPSTREAM_URL,
                        **CODEX_RUN_LIMITS.broker_fields(),
                        spend_cap_micro_usd=state.spend_cap_micro_usd,
                        deadline=now + timedelta(seconds=CODEX_RUN_LIMITS.deadline_seconds),
                        allow_live_upstream=(not state.simulated_provider),
                    )
                    with CodexApiBroker(
                        self._db,
                        broker_policy,
                        luna.pricing.tariff,
                        api_key_provider=None if state.simulated_provider else _api_key_provider,
                        upstream_transport=self._codex_upstream_transport,
                        port=CODEX_COMMISSIONED_BROKER_PORT,
                    ) as broker:
                        self._emit(
                            state,
                            "broker_started",
                            f"CodexApiBroker listening on "
                            f"127.0.0.1:{CODEX_COMMISSIONED_BROKER_PORT}.",
                        )
                        env = lpac_minimal_env(tmp)
                        env["CODEX_HOME"] = str(codex_home)
                        env["CODEX_API_KEY"] = broker.ephemeral_token
                        if "OPENAI_API_KEY" in env or "LOCAL_API_TOKEN" in env:
                            raise RuntimeError("Forbidden credential leaked into child env.")

                        base_args = build_codex_exec_command(
                            workspace_dir=disposable_ws,
                            last_message_path=last_msg,
                            model=luna.destination.model,
                            broker_base_url=broker.base_url,
                            max_output_tokens=CODEX_RUN_LIMITS.max_request_output_tokens,
                            instruction=state.context.instruction,
                            external_os_sandbox_verified=True,
                        )
                        split_idx = base_args.index("--")
                        cat_posix = str(cat_file).replace("\\", "/")
                        args = (
                            base_args[:split_idx]
                            + (
                                "-c",
                                f'model_catalog_json="{cat_posix}"',
                                "-c",
                                'model_reasoning_effort="low"',
                                "-c",
                                DEVELOPER_INSTRUCTIONS_TOML,
                            )
                            + base_args[split_idx:]
                        )
                        command = subprocess.list2cmdline([str(codex_exe), *args])
                        if len(command.encode("utf-16-le")) // 2 > MAX_COMMAND_LINE_UNITS:
                            raise RuntimeError("Command line exceeds the Windows limit.")
                        self._emit(
                            state,
                            "codex_started",
                            "Executing real Codex CLI inside enrolled LPAC container.",
                        )
                        outcome = await sandbox.run_async(
                            codex_exe,
                            args,
                            cwd=disposable_ws,
                            env=env,
                            timeout_seconds=float(CODEX_RUN_LIMITS.deadline_seconds),
                            max_output_bytes=512 * 1024,
                            cancel_event=state.cancel_event,
                        )
                        broker_tel = broker.telemetry()

                    self._emit(
                        state,
                        "codex_exited",
                        f"Codex exited ({outcome.exit_code}) in {outcome.duration_ms} ms; "
                        f"quiesced={outcome.process_tree_quiesced}.",
                    )

                    # Stage 5: Independent host-side verification.
                    self._emit(
                        state,
                        "verifying_diff",
                        "Re-hashing disposable workspace and verifying containment.",
                    )
                    parsed = parse_codex_jsonl_stream(outcome.stdout)
                    after_snap, after_contents = snapshot_workspace(disposable_ws)
                    changes, unexpected, escape_detected = compute_proposed_changes(
                        before_snap,
                        after_snap,
                        before_contents=before_contents,
                        after_contents=after_contents,
                        allowed_paths=state.target_paths,
                    )
                    git_cfg_after = _sha256_file(git_cfg_path)
                    git_unchanged = git_cfg_before == git_cfg_after

                    change_views: list[CodingFileChangeView] = []
                    staged_bytes: dict[str, bytes | None] = {}
                    total_staged = 0
                    secret_leak = contains_credential(parsed.final_message)
                    for ch in changes:
                        if contains_credential(ch.unified_diff):
                            secret_leak = True
                        change_views.append(
                            CodingFileChangeView(
                                path=ch.path,
                                kind=ch.kind,
                                before_sha256=ch.before_sha256,
                                after_sha256=ch.after_sha256,
                                unified_diff=(
                                    "[diff redacted by credential filter]"
                                    if contains_credential(ch.unified_diff)
                                    else ch.unified_diff
                                ),
                                added_lines=ch.added_lines,
                                removed_lines=ch.removed_lines,
                            )
                        )
                        if ch.kind == "delete":
                            staged_bytes[ch.path] = None
                        else:
                            raw = (disposable_ws / ch.path).read_bytes()
                            total_staged += len(raw)
                            if total_staged > MAX_STAGED_PATCH_BYTES:
                                raise RuntimeError("Staged patch exceeds 512 KiB limit.")
                            staged_bytes[ch.path] = raw

                    test_passed: bool | None = None
                    test_rc: int | None = None
                    test_output = ""
                    if (
                        not outcome.cancelled
                        and not state.cancel_event.is_set()
                        and not outcome.timed_out
                        and not escape_detected
                        and not unexpected
                        and len(changes) > 0
                    ):
                        self._emit(
                            state,
                            "running_tests",
                            f"Running independent {state.verification_profile} verification.",
                        )
                        test_passed, test_rc, test_output = await _run_verification_tests_async(
                            disposable_ws,
                            state.verification_profile,
                            tmp,
                            cancel_event=state.cancel_event,
                        )

                    checks: list[CodingVerificationCheckView] = []
                    reasons: list[str] = []

                    def _chk(label: str, ok: bool, detail: str, fail_code: str) -> None:
                        checks.append(
                            CodingVerificationCheckView(label=label, passed=ok, detail=detail)
                        )
                        if not ok:
                            reasons.append(fail_code)

                    _chk(
                        "Process exit & quiescence",
                        outcome.exit_code == 0
                        and not outcome.timed_out
                        and not outcome.cancelled
                        and outcome.process_tree_quiesced,
                        f"exit={outcome.exit_code}, quiesced={outcome.process_tree_quiesced}",
                        "CODEX_PROCESS_FAILED",
                    )
                    _chk(
                        "Provider responses complete",
                        broker_tel.incomplete_responses == 0,
                        f"incomplete_responses={broker_tel.incomplete_responses}",
                        "PROVIDER_RESPONSE_INCOMPLETE",
                    )
                    _chk(
                        "Ledger holds settled",
                        broker_tel.uncertain_holds == 0,
                        f"uncertain_holds={broker_tel.uncertain_holds}",
                        "BILLING_UNCERTAIN",
                    )
                    for label, used, allowed, code in (
                        (
                            "Input tokens within run limit",
                            broker_tel.input_tokens,
                            broker_policy.max_actual_input_tokens,
                            "INPUT_USAGE_EXCEEDED",
                        ),
                        (
                            "Output tokens within run limit",
                            broker_tel.output_tokens,
                            broker_policy.max_total_output_tokens,
                            "OUTPUT_USAGE_EXCEEDED",
                        ),
                    ):
                        _chk(
                            label,
                            code not in broker_tel.limit_violations,
                            f"{used:,} of {allowed:,}",
                            code,
                        )
                    _chk(
                        "Workspace containment & .git integrity",
                        not unexpected and not escape_detected and git_unchanged,
                        f"unexpected={len(unexpected)}, escape={escape_detected}, "
                        f"git_ok={git_unchanged}",
                        "WORKSPACE_CONTAINMENT_FAILED",
                    )
                    _chk(
                        "Secret leak check",
                        not secret_leak,
                        "Clean" if not secret_leak else "Credential pattern detected",
                        "SECRET_LEAK_DETECTED",
                    )
                    _chk(
                        "Proposed changes present",
                        len(change_views) > 0,
                        f"{len(change_views)} allowed file change(s)",
                        "NO_CHANGES_PRODUCED",
                    )
                    if state.verification_profile != "none":
                        if test_passed is False and "timed out" in test_output:
                            test_detail = test_output
                        elif test_rc is not None:
                            test_detail = f"exit_code={test_rc}"
                        else:
                            test_detail = "not run"
                        _chk(
                            f"Independent tests ({state.verification_profile})",
                            test_passed is True,
                            test_detail,
                            "TESTS_FAILED",
                        )

                    all_ok = len(reasons) == 0
                    with self._state_lock:
                        state.staged_changes = tuple(change_views)
                        state.staged_after_bytes = staged_bytes
                        state.summary = (
                            "[redacted]"
                            if secret_leak
                            else (parsed.final_message or parsed.error_message or "")
                        )[:1000]
                        state.verification = CodingVerificationView(
                            passed=all_ok,
                            checks=checks,
                            failure_reasons=reasons,
                            unexpected_paths=list(unexpected),
                            escape_detected=escape_detected,
                            git_config_unchanged=git_unchanged,
                            test_profile=state.verification_profile,
                            test_passed=test_passed,
                            test_exit_code=test_rc,
                            test_output_excerpt=test_output[:2048],
                        )
                        state.telemetry = CodingTelemetryView(
                            duration_ms=outcome.duration_ms,
                            exit_code=outcome.exit_code,
                            timed_out=outcome.timed_out,
                            cancelled=outcome.cancelled,
                            process_tree_quiesced=outcome.process_tree_quiesced,
                            thread_id=parsed.thread_id,
                            event_count=parsed.event_count,
                            requests_forwarded=broker_tel.requests_forwarded,
                            requests_denied=broker_tel.requests_denied,
                            incomplete_responses=broker_tel.incomplete_responses,
                            input_tokens=broker_tel.input_tokens,
                            cached_input_tokens=broker_tel.cached_input_tokens,
                            output_tokens=broker_tel.output_tokens,
                            reserved_micro_usd=broker_tel.reserved_micro_usd,
                            settled_micro_usd=broker_tel.settled_micro_usd,
                            uncertain_holds=broker_tel.uncertain_holds,
                            simulated_provider=state.simulated_provider,
                        )
                        state.updated_at = self._clock()

                    if outcome.cancelled or state.cancel_event.is_set():
                        self._finish_cancelled(
                            state, "Execution cancelled and process tree quiesced."
                        )
                        return
                    if outcome.timed_out:
                        with self._state_lock:
                            state.status = "timed_out"
                            state.error_code = "CODEX_TIMEOUT"
                            state.error_message = (
                                f"Execution exceeded {CODEX_RUN_LIMITS.deadline_seconds}s deadline."
                            )
                            err_msg = state.error_message
                        self._emit(state, "timed_out", err_msg, terminal=True)
                        return
                    if not all_ok:
                        with self._state_lock:
                            state.status = "failed"
                            state.error_code = reasons[0]
                            if "TESTS_FAILED" in reasons and test_passed is False:
                                if "timed out" in test_output:
                                    state.error_message = (
                                        f"Independent verification failed ({', '.join(reasons)}): "
                                        f"{test_output}"
                                    )
                                else:
                                    state.error_message = (
                                        f"Independent verification failed ({', '.join(reasons)}): "
                                        f"Verification tests ({state.verification_profile}) failed "
                                        f"(exit_code={test_rc})."
                                    )
                            else:
                                state.error_message = (
                                    f"Independent verification failed ({', '.join(reasons)})."
                                )
                            err_msg = state.error_message
                        self._emit(state, "failed", err_msg, terminal=True)
                        return

                    self._prepare_review(state)
            except asyncio.CancelledError:
                self._finish_cancelled(state, "Execution cancelled.")
            except Exception as error:
                with self._state_lock:
                    state.status = "failed"
                    state.error_code = "CODING_EXECUTION_ERROR"
                    state.error_message = f"Coding execution failed ({type(error).__name__})."
                    state.updated_at = self._clock()
                    err_msg = state.error_message
                self._emit(state, "failed", err_msg, terminal=True)
            finally:
                if sandbox is not None:
                    sandbox.close_profile()
                self._active_exec_task_id = None

    def _prepare_review(self, state: _CodingTaskState) -> None:
        if state.status != "running" or not state.verification or not state.verification.passed:
            raise PublicError(409, "NOT_VERIFIED", "Verification is required.")
        # Stage 7: Create separate single-use R3 apply approval!
        p_digest = _patch_digest(state.staged_changes)
        apply_step_id = uuid4()
        apply_approval_id = uuid4()
        apply_now = self._clock()
        apply_exp = apply_now + timedelta(seconds=APPLY_APPROVAL_TTL_SECONDS)
        apply_snap: dict[str, object] = {
            "risk_tier": "R3",
            "stage": "explicit_application",
            "task_id": str(state.task_id),
            "workspace_id": state.workspace_id,
            "workspace_name": state.workspace_name,
            "patch_digest": p_digest,
            "changed_paths": [c.path for c in state.staged_changes],
            "expected_original_digests": {
                c.path: state.expected_original_digests.get(c.path) for c in state.staged_changes
            },
        }
        apply_fp = _fingerprint_doc(apply_snap)

        def _save_apply_approval(conn: sqlite3.Connection) -> None:
            recs = TaskRecords(conn)
            recs.create_step(
                Step(
                    id=apply_step_id,
                    task_id=state.task_id,
                    ordinal=2,
                    version=1,
                    tool_id="coding_agent.apply_patch",
                    tool_version="p3-04c",
                    arguments={
                        "workspace_id": state.workspace_id,
                        "patch_digest": p_digest,
                        "changed_paths": [c.path for c in state.staged_changes],
                    },
                    risk="R3",
                    status="AWAITING_APPROVAL",
                )
            )
            recs.create_approval(
                Approval(
                    id=apply_approval_id,
                    task_id=state.task_id,
                    step_id=apply_step_id,
                    step_version=1,
                    owner_id=state.owner_id,
                    snapshot=cast_doc(apply_snap),
                    fingerprint=apply_fp,
                    expires_at=apply_exp,
                    status="PENDING",
                )
            )
            recs.append_audit(
                AuditEntry(
                    actor="coding-workflow",
                    task_id=state.task_id,
                    step_id=apply_step_id,
                    event_code="coding_patch_ready_for_review",
                    evidence_refs=(str(apply_approval_id), p_digest),
                    occurred_at=apply_now,
                )
            )

        self._db.write(_save_apply_approval)
        with self._state_lock:
            state.patch_digest = p_digest
            state.apply_step_id = apply_step_id
            state.apply_approval_id = apply_approval_id
            state.apply_approval_status = "PENDING"
            state.apply_approval_fingerprint = apply_fp
            state.apply_approval_expires_at = apply_exp
            state.apply_snapshot = apply_snap
            state.status = "ready_for_review"
            state.updated_at = apply_now
        self._emit(
            state,
            "ready_for_review",
            "Independent verification passed; diff ready for explicit apply decision.",
            terminal=True,
        )

    def _finish_cancelled(self, state: _CodingTaskState, message: str) -> None:
        with self._state_lock:
            state.status = "cancelled"
            state.error_code = "CODING_CANCELLED"
            state.error_message = message
            state.updated_at = self._clock()
        self._emit(state, "cancelled", message, terminal=True)

    async def cancel_task(
        self, owner: str, task_id: UUID, *, still: Callable[[], bool] | None = None
    ) -> CodingTaskDetail:
        state = self._require_state(owner, task_id)
        now = self._clock()
        if still is not None and not still():
            raise _session_ended()
        if state.status == "awaiting_execution_approval":
            stored = self._db.read(lambda c: TaskRecords(c).approval(state.exec_approval_id))
            if stored is not None and stored.status == "PENDING":
                self._db.write(
                    lambda c: TaskRecords(c).save_approval(
                        stored.model_copy(update={"status": "REVOKED", "decided_at": now}),
                        "PENDING",
                    )
                )
            with self._state_lock:
                state.exec_approval_status = "REVOKED"
            self._finish_cancelled(state, "Task cancelled before execution.")
        elif state.status == "running":
            state.cancel_event.set()
            self._emit(state, "cancel_requested", "Cancellation signal sent to sandbox.")
            if state.runner_task is not None and not state.runner_task.done():
                await asyncio.wait_for(asyncio.shield(state.runner_task), timeout=15.0)
        return self._detail_view(state, await self._eligibility(now, still))

    def cancel_all(self) -> None:
        """Immediately signal cancellation for all active runs & revoke pending approvals."""
        now = self._clock()
        with self._state_lock:
            states = tuple(self._state.values())
        for state in states:
            with self._state_lock:
                status = state.status
                exec_id = state.exec_approval_id
                apply_id = state.apply_approval_id
            if status == "running":
                state.cancel_event.set()
                self._emit(state, "emergency_stop", "Emergency Stop signalled.")
            elif status == "awaiting_execution_approval":

                def _load_exec(conn: sqlite3.Connection, aid: UUID = exec_id) -> Approval | None:
                    return TaskRecords(conn).approval(aid)

                stored = self._db.read(_load_exec)
                if stored is not None and stored.status == "PENDING":
                    revoked = stored.model_copy(update={"status": "REVOKED", "decided_at": now})

                    def _save_exec(conn: sqlite3.Connection, rec: Approval = revoked) -> None:
                        TaskRecords(conn).save_approval(rec, "PENDING")

                    self._db.write(_save_exec)
                with self._state_lock:
                    state.exec_approval_status = "REVOKED"
                self._finish_cancelled(state, "Revoked by Emergency Stop.")
            elif status == "ready_for_review" and apply_id is not None:

                def _load_apply(conn: sqlite3.Connection, aid: UUID = apply_id) -> Approval | None:
                    return TaskRecords(conn).approval(aid)

                stored_a = self._db.read(_load_apply)
                if stored_a is not None and stored_a.status == "PENDING":
                    revoked_a = stored_a.model_copy(update={"status": "REVOKED", "decided_at": now})

                    def _save_apply(conn: sqlite3.Connection, rec: Approval = revoked_a) -> None:
                        TaskRecords(conn).save_approval(rec, "PENDING")

                    self._db.write(_save_apply)
                with self._state_lock:
                    state.apply_approval_status = "REVOKED"
                self._finish_cancelled(state, "Review closed. Disposable patch unavailable.")

    def apply_patch(
        self,
        owner: str,
        task_id: UUID,
        body: CodingPatchApplyRequest,
    ) -> CodingTaskDetail:
        state = self._require_state(owner, task_id)
        if state.status != "ready_for_review" or state.apply_approval_id is None:
            raise PublicError(
                409, "PATCH_NOT_READY", "Task does not have a verified patch awaiting application."
            )
        if state.apply_approval_id != body.approval_id:
            raise PublicError(404, "APPROVAL_NOT_FOUND", "Patch approval ID does not match.")

        apply_approval_id = state.apply_approval_id
        now = self._clock()
        stored = self._db.read(lambda c: TaskRecords(c).approval(apply_approval_id))
        if stored is None:
            raise PublicError(404, "APPROVAL_NOT_FOUND", "Patch approval not found.")
        if stored.status != "PENDING":
            raise PublicError(
                409,
                "APPROVAL_REPLAY_DENIED",
                f"Patch approval was already used or closed (status={stored.status}).",
            )
        if now >= stored.expires_at:
            self._expire(stored, now)
            raise PublicError(410, "APPROVAL_EXPIRED", "Patch approval has expired.")
        if not hmac.compare_digest(stored.fingerprint, body.fingerprint):
            raise PublicError(
                409,
                "PATCH_FINGERPRINT_MISMATCH",
                "Patch approval fingerprint does not match the verified patch.",
            )

        if body.decision == "reject":
            self._db.write(
                lambda c: TaskRecords(c).save_approval(
                    stored.model_copy(update={"status": "REJECTED", "decided_at": now}), "PENDING"
                )
            )
            with self._state_lock:
                state.apply_approval_status = "REJECTED"
                state.status = "rejected"
                state.updated_at = now
            self._emit(
                state, "patch_rejected", "Patch application rejected by owner.", terminal=True
            )
            return self._detail_view(state, self.evaluate_codex_eligibility(now))

        if state.verification is None or not state.verification.passed:
            raise PublicError(409, "VERIFICATION_REQUIRED", "Unverified patches cannot be applied.")

        controls = self._db.read(lambda c: TaskRecords(c).controls())
        if controls.stop_latched:
            raise PublicError(503, "STOP_ACTIVE", "Emergency Stop prevents applying patches.")

        ws = resolve_authorized_workspace(self._workspace_root, state.workspace_id)
        guard = IsolatedWorkspaceGuard(ws.path, require_disposable=False)

        # Verify patch integrity BEFORE touching disk.
        if _patch_digest(state.staged_changes) != state.patch_digest:
            raise PublicError(409, "PATCH_TAMPERED", "Staged patch digest mismatch.")
        for ch in state.staged_changes:
            raw = state.staged_after_bytes.get(ch.path)
            if ch.kind == "delete":
                if raw is not None:
                    raise PublicError(409, "PATCH_TAMPERED", "Delete change has unexpected bytes.")
            else:
                if raw is None or _sha256_bytes(raw) != ch.after_sha256:
                    raise PublicError(409, "PATCH_TAMPERED", f"Staged content drift: {ch.path}")

        # Stale / conflict check against original workspace!
        targets: list[tuple[CodingFileChangeView, Path, bytes | None]] = []
        for ch in state.staged_changes:
            dest = guard.resolve_member(ch.path, allow_missing=True)
            expected_before = state.expected_original_digests.get(ch.path)
            if dest.exists():
                info = os.lstat(dest)
                if _is_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise PublicError(
                        403, "WORKSPACE_ESCAPE_DETECTED", f"Destination rejected: {ch.path}"
                    )
                raw_bytes = dest.read_bytes()
                actual_bytes: bytes | None = raw_bytes
                actual_before: str | None = _sha256_bytes(raw_bytes)
            else:
                actual_bytes = None
                actual_before = None
            if actual_before != expected_before:
                raise PublicError(
                    409,
                    "STALE_PATCH_CONFLICT",
                    f"Original file changed since proposal: {ch.path}",
                )
            targets.append((ch, dest, actual_bytes))

        # Atomically consume apply approval before mutating workspace.
        def _consume_apply(conn: sqlite3.Connection) -> None:
            recs = TaskRecords(conn)
            approved = stored.model_copy(update={"status": "APPROVED", "decided_at": now})
            recs.save_approval(approved, "PENDING")
            consumed = approved.model_copy(update={"status": "CONSUMED", "consumed_at": now})
            recs.save_approval(consumed, "APPROVED")
            recs.append_audit(
                AuditEntry(
                    actor=owner,
                    task_id=state.task_id,
                    step_id=state.apply_step_id,
                    event_code="coding_patch_approved_and_consumed",
                    evidence_refs=(str(stored.id), state.patch_digest or ""),
                    occurred_at=now,
                )
            )

        self._db.write(_consume_apply)
        with self._state_lock:
            state.apply_approval_status = "CONSUMED"

        # Save atomic backup for explicit rollback & error recovery.
        backup_id = uuid4().hex
        backup_dir = self._get_backup_root() / backup_id
        backup_dir.mkdir(parents=True, exist_ok=True)
        manifest: list[dict[str, object]] = []
        original_map: dict[str, str | None] = {}
        applied_map: dict[str, str | None] = {}
        for idx, (ch, _dest, orig_bytes) in enumerate(targets):
            entry: dict[str, object] = {
                "path": ch.path,
                "kind": ch.kind,
                "before_sha256": ch.before_sha256,
                "after_sha256": ch.after_sha256,
                "backup_file": None,
            }
            if orig_bytes is not None:
                bname = f"{idx}.bak"
                (backup_dir / bname).write_bytes(orig_bytes)
                entry["backup_file"] = bname
            manifest.append(entry)
            original_map[ch.path] = ch.before_sha256
            applied_map[ch.path] = ch.after_sha256
        (backup_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        written: list[tuple[CodingFileChangeView, Path, bytes | None]] = []
        try:
            for ch, dest, orig_bytes in targets:
                if ch.kind == "delete":
                    if dest.exists():
                        dest.unlink()
                    written.append((ch, dest, orig_bytes))
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    new_bytes = state.staged_after_bytes[ch.path]
                    assert new_bytes is not None
                    tmp_dest = dest.with_name(f".{dest.name}.p304c.tmp")
                    tmp_dest.write_bytes(new_bytes)
                    os.replace(tmp_dest, dest)
                    if _sha256_file(dest) != ch.after_sha256:
                        raise RuntimeError(f"Post-write digest mismatch for {ch.path}")
                    written.append((ch, dest, orig_bytes))
        except Exception as exc:
            # Automatic rollback of partial write.
            for _ch, dest, orig_bytes in reversed(written):
                if orig_bytes is None:
                    if dest.exists():
                        dest.unlink()
                else:
                    dest.write_bytes(orig_bytes)
            with self._state_lock:
                state.status = "failed"
                state.error_code = "PATCH_APPLY_FAILED"
                state.error_message = f"Apply failed and rolled back cleanly: {exc}"
                state.updated_at = self._clock()
                err_msg = state.error_message
            self._emit(state, "apply_failed", "Patch application failed.", terminal=True)
            raise PublicError(500, "PATCH_APPLY_FAILED", err_msg) from exc

        with self._state_lock:
            state.backup_dir = backup_dir
            state.backup_id = backup_id
            state.original_backup_digests = original_map
            state.applied_file_digests = applied_map
            state.can_rollback = True
            state.status = "applied"
            state.updated_at = self._clock()
            applied_at = state.updated_at
        self._db.write(
            lambda c: TaskRecords(c).append_audit(
                AuditEntry(
                    actor=owner,
                    task_id=state.task_id,
                    step_id=state.apply_step_id,
                    event_code="coding_patch_applied",
                    evidence_refs=(backup_id, state.patch_digest or ""),
                    occurred_at=applied_at,
                )
            )
        )
        self._emit(state, "patch_applied", f"Patch applied with backup {backup_id[:8]}.")
        return self._detail_view(state, self.evaluate_codex_eligibility(applied_at))

    def rollback_patch(self, owner: str, task_id: UUID) -> CodingTaskDetail:
        state = self._require_state(owner, task_id)
        if state.status != "applied" or not state.can_rollback or state.backup_dir is None:
            raise PublicError(
                409, "ROLLBACK_UNAVAILABLE", "No applied patch available to roll back."
            )

        manifest_file = state.backup_dir / "manifest.json"
        if not manifest_file.is_file():
            raise PublicError(500, "BACKUP_MISSING", "Patch backup manifest is missing.")
        manifest: list[dict[str, object]] = json.loads(manifest_file.read_text(encoding="utf-8"))

        ws = resolve_authorized_workspace(self._workspace_root, state.workspace_id)
        guard = IsolatedWorkspaceGuard(ws.path, require_disposable=False)

        # Refuse rollback if user subsequently edited any applied file.
        for item in manifest:
            rel = str(item["path"])
            expected_after = item["after_sha256"]
            dest = guard.resolve_member(rel, allow_missing=True)
            actual_after = _sha256_file(dest) if dest.exists() else None
            if actual_after != expected_after:
                raise PublicError(
                    409,
                    "ROLLBACK_CONFLICT",
                    f"File modified after patch apply; refusing unsafe rollback: {rel}",
                )

        for item in manifest:
            rel = str(item["path"])
            dest = guard.resolve_member(rel, allow_missing=True)
            backup_file = item.get("backup_file")
            if backup_file is None:
                if dest.exists():
                    dest.unlink()
            else:
                orig_bytes = (state.backup_dir / str(backup_file)).read_bytes()
                dest.write_bytes(orig_bytes)
                expected_before = item.get("before_sha256")
                if _sha256_file(dest) != expected_before:
                    raise PublicError(
                        500, "ROLLBACK_VERIFY_FAILED", f"Restore digest mismatch for {rel}"
                    )

        now = self._clock()
        with self._state_lock:
            state.can_rollback = False
            state.status = "rolled_back"
            state.updated_at = now
        self._db.write(
            lambda c: TaskRecords(c).append_audit(
                AuditEntry(
                    actor=owner,
                    task_id=state.task_id,
                    step_id=state.apply_step_id,
                    event_code="coding_patch_rolled_back",
                    evidence_refs=(state.backup_id or "",),
                    occurred_at=now,
                )
            )
        )
        self._emit(state, "patch_rolled_back", "Applied patch rolled back to original digests.")
        return self._detail_view(state, self.evaluate_codex_eligibility(now))

    def subscribe_events(
        self,
        owner: str,
        task_id: UUID,
        *,
        active: Callable[[], bool],
        after: int | None = None,
        remote: bool = False,
    ) -> ProgressStream:
        """Refuse a bad request here, before the reply starts. Call it on the event loop."""
        with self._state_lock:
            state = self._state.get(task_id)
        if state is None or state.owner_id != owner:
            self.get_task(owner, task_id)
            raise resync("Reload the coding task.")  # Only its history is left.
        return self._streams.subscribe(state.log, active, after, remote=remote)

    def open_streams(self) -> int:
        return len(self._streams.active())

    async def shutdown(self) -> None:
        self.cancel_all()
        with self._state_lock:
            pending = [
                s.runner_task
                for s in self._state.values()
                if s.runner_task is not None and not s.runner_task.done()
            ]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self._temp_backup_dir is not None:
            self._temp_backup_dir.cleanup()
            self._temp_backup_dir = None

    def _require_state(self, owner: str, task_id: UUID) -> _CodingTaskState:
        with self._state_lock:
            state = self._state.get(task_id)
        if state is None or state.owner_id != owner:
            raise PublicError(404, "NOT_FOUND", "Coding task was not found.")
        return state

    def _emit(
        self,
        state: _CodingTaskState,
        stage: str,
        message: str,
        *,
        terminal: bool = False,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        with self._state_lock:
            ev = CodingProgressEventView(
                timestamp=self._clock().isoformat(),
                stage=stage,
                message=message[:400],
            )
            state.events.append(ev)
            if len(state.events) > MAX_PROGRESS_EVENTS:
                state.events.pop(0)
            state.updated_at = self._clock()
            updated_at = state.updated_at
            detail = self._detail_view(state, None)

        def save(conn: sqlite3.Connection) -> None:
            history.save(TaskRecords(conn), detail, updated_at, stage)

        try:
            if connection is None:
                self._db.write(save)
            else:
                save(connection)
        except BaseException:
            if terminal:
                state.log.end()
            raise
        payload = json.dumps(ev.model_dump(mode="json"), ensure_ascii=True)
        state.log.add("coding_progress", payload, ended=terminal)

    def _detail_view(
        self, state: _CodingTaskState, elig: CodexEligibility | None
    ) -> CodingTaskDetail:
        with self._state_lock:
            exec_approval = CodingApprovalView(
                approval_id=str(state.exec_approval_id),
                stage="isolated_execution",
                status=state.exec_approval_status,
                fingerprint=state.exec_approval_fingerprint,
                expires_at=state.exec_approval_expires_at.isoformat(),
                summary=state.exec_snapshot,
            )
            apply_approval: CodingApprovalView | None = None
            if (
                state.apply_approval_id is not None
                and state.apply_approval_status is not None
                and state.apply_approval_fingerprint is not None
                and state.apply_approval_expires_at is not None
                and state.apply_snapshot is not None
            ):
                apply_approval = CodingApprovalView(
                    approval_id=str(state.apply_approval_id),
                    stage="explicit_application",
                    status=state.apply_approval_status,
                    fingerprint=state.apply_approval_fingerprint,
                    expires_at=state.apply_approval_expires_at.isoformat(),
                    summary=state.apply_snapshot,
                )
            return CodingTaskDetail(
                task_id=str(state.task_id),
                agent_id=state.agent_id,
                display_name=state.display_name,
                workspace_id=state.workspace_id,
                workspace_name=state.workspace_name,
                goal=state.goal,
                target_paths=list(state.target_paths),
                context_files=_context_views(state.context),
                context_tokens=state.context.tokens,
                verification_profile=state.verification_profile,
                spend_cap_micro_usd=state.spend_cap_micro_usd,
                simulated_provider=state.simulated_provider,
                status=state.status,
                created_at=state.created_at.isoformat(),
                updated_at=state.updated_at.isoformat(),
                execution_approval=exec_approval,
                apply_approval=apply_approval,
                patch_digest=state.patch_digest,
                proposed_changes=list(state.staged_changes),
                verification=state.verification,
                telemetry=state.telemetry,
                summary=state.summary,
                error_code=state.error_code,
                error_message=state.error_message,
                can_rollback=state.can_rollback,
                backup_id=state.backup_id,
                events=list(state.events),
                workflow_stages=self._workflow_stages(elig, task=state) if elig else [],
            )


def cast_doc(doc: dict[str, object]) -> Document:
    """Validate JSON-serializability into the strict SQLite ``Document`` mapping type."""
    parsed: Any = json.loads(json.dumps(doc))
    if not isinstance(parsed, dict):
        raise ValueError("Approval snapshot must be a JSON object.")
    return parsed
