"""Controlled LPAC evaluation and runtime bridge for the verified DirectWorker binary."""

from __future__ import annotations

import ctypes as c
import json
import os
import shutil
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack, suppress
from ctypes import wintypes as w
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from tempfile import mkdtemp
from threading import Event, RLock
from time import monotonic, sleep

from pydantic import Field

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.direct import ScreeningBuild, Stream, verify_files
from ai_assistant.llm.direct_enrollment import modules
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    ReviewedDirectProfile,
    get_direct_chat_profile,
)
from ai_assistant.llm.runtime_admission import Digest
from ai_assistant.storage.ownership import StorageBoundaryError, _api, check_file
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import LpacUnavailable, WindowsLpac

_MAX_WORKER_BYTES = 64 * 1024 * 1024
_FORBIDDEN_NETWORK_MODULES = frozenset(
    {"ws2_32.dll", "winhttp.dll", "wininet.dll", "dnsapi.dll", "mswsock.dll"}
)


def lpac_minimal_env(work_dir: Path) -> dict[str, str]:
    """Build the minimal sanitized environment required for Windows LPAC CreateProcessW."""
    sysroot = os.environ["SystemRoot"]
    sys32 = Path(sysroot) / "System32"
    drive = Path(sysroot).drive or "C:"
    return {
        "SystemRoot": sysroot,
        "WINDIR": sysroot,
        "SystemDrive": drive,
        "PATH": str(sys32),
        "TEMP": str(work_dir),
        "TMP": str(work_dir),
        "USERPROFILE": str(work_dir),
        "LOCALAPPDATA": str(work_dir),
        "APPDATA": str(work_dir),
        "COMSPEC": str(sys32 / "cmd.exe"),
    }


class _MemoryStatusEx(c.Structure):
    _fields_ = [
        ("length", w.DWORD),
        ("memory_load", w.DWORD),
        ("total_phys", c.c_uint64),
        ("avail_phys", c.c_uint64),
        ("total_page_file", c.c_uint64),
        ("avail_page_file", c.c_uint64),
        ("total_virtual", c.c_uint64),
        ("avail_virtual", c.c_uint64),
        ("avail_extended_virtual", c.c_uint64),
    ]


def system_free_ram_mib() -> float:
    """Return currently available physical RAM in MiB using GlobalMemoryStatusEx."""
    if os.name != "nt":
        return 0.0
    status = _MemoryStatusEx()
    status.length = c.sizeof(_MemoryStatusEx)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    fn = _api(kernel, "GlobalMemoryStatusEx", [c.POINTER(_MemoryStatusEx)], w.BOOL)
    if not fn(c.byref(status)):
        return 0.0
    return round(int(status.avail_phys) / (1024 * 1024), 2)


class DirectOwnerAuthorization(Contract):
    """Explicit owner authorization for controlled LPAC evaluation or direct runtime use."""

    owner: str
    purpose: str
    model_tag: str
    worker_sha256: Digest
    model_sha256: Digest
    issued_at: datetime
    expires_at: datetime
    cloud_fallback: bool = False
    tools_enabled: bool = False

    def verify_valid(self, now: datetime) -> None:
        if (
            self.cloud_fallback
            or self.tools_enabled
            or self.purpose not in {"qualification", "conversation"}
        ):
            raise GatewayError("DIRECT_UNQUALIFIED")
        if self.issued_at.utcoffset() is None or self.expires_at.utcoffset() is None:
            raise GatewayError("DIRECT_EXPIRED")
        if not self.issued_at <= now < self.expires_at:
            raise GatewayError("DIRECT_EXPIRED")


@dataclass(frozen=True, slots=True)
class DirectRunMetrics:
    """Exact host-observed telemetry from one LPAC-contained DirectWorker execution."""

    model_tag: str
    worker_sha256: str
    model_sha256: str
    lpac_sid: str
    loaded_modules: dict[str, str]
    ttft_ms: float
    total_ms: float
    tokens_generated: int
    tokens_per_sec: float
    peak_working_set_mib: float
    cpu_user_ms: float
    cpu_kernel_ms: float
    free_ram_before_mib: float
    free_ram_after_mib: float
    telemetry: WorkerTelemetry | None = None
    peak_commit_mib: float = 0.0


class WorkerTelemetry(Contract):
    model_load_ms: float = Field(gt=0, allow_inf_nan=False)
    prefill_ms: float = Field(gt=0, allow_inf_nan=False)
    decode_ms: float = Field(ge=0, allow_inf_nan=False)
    prompt_tokens: int = Field(gt=0, le=2048, strict=True)
    generated_tokens: int = Field(gt=0, le=512, strict=True)


def parse_worker_telemetry(raw: bytes) -> WorkerTelemetry | None:
    if not raw:
        return None  # Old binaries remain usable for evaluation, never formal qualification.
    if not raw.startswith(b"DWT1 ") or len(raw) > 1024:
        raise GatewayError("DIRECT_TELEMETRY_INVALID")
    try:

        def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate telemetry field")
                result[key] = value
            return result

        return WorkerTelemetry.model_validate(json.loads(raw[5:], object_pairs_hook=unique))
    except (ValueError, UnicodeError) as exc:
        raise GatewayError("DIRECT_TELEMETRY_INVALID") from exc


def verify_direct_worker_binary(worker_path: Path) -> str:
    """Verify DirectWorker.exe PE x64 header, link invariants, and return its SHA-256."""
    if os.name != "nt":
        raise GatewayError("DIRECT_UNQUALIFIED")
    try:
        resolved = worker_path.resolve(strict=True)
        check_file(resolved)
        stat_result = resolved.stat()
        if resolved.is_symlink() or stat_result.st_nlink != 1:
            raise GatewayError("WORKER_ARTIFACT")
        if not 0 < stat_result.st_size <= _MAX_WORKER_BYTES:
            raise GatewayError("WORKER_ARTIFACT")
        with resolved.open("rb") as stream:
            header = stream.read(4096)
            if len(header) < 64 or header[:2] != b"MZ":
                raise GatewayError("WORKER_ARTIFACT")
            pe_offset = int.from_bytes(header[60:64], "little")
            if pe_offset + 6 > len(header):
                raise GatewayError("WORKER_ARTIFACT")
            if header[pe_offset : pe_offset + 4] != b"PE\x00\x00":
                raise GatewayError("WORKER_ARTIFACT")
            machine = int.from_bytes(header[pe_offset + 4 : pe_offset + 6], "little")
            if machine != 0x8664:  # IMAGE_FILE_MACHINE_AMD64
                raise GatewayError("WORKER_ARTIFACT")
            stream.seek(0)
            return file_digest(stream, "sha256").hexdigest()
    except GatewayError:
        raise
    except (OSError, StorageBoundaryError, ValueError):
        raise GatewayError("WORKER_ARTIFACT") from None


def _assert_no_network_modules(loaded: dict[str, str]) -> None:
    for path_str in loaded:
        if Path(path_str).name.casefold() in _FORBIDDEN_NETWORK_MODULES:
            raise GatewayError("DIRECT_MODULE_DRIFT")


def _copy_cancellable(
    source: Path, dest: Path, cancel: Event | None, *, chunk_size: int = 4 * 1024 * 1024
) -> None:
    with source.open("rb") as src, dest.open("wb") as dst:
        while True:
            if cancel is not None and cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            chunk = src.read(chunk_size)
            if not chunk:
                break
            dst.write(chunk)


def _remove_staging_dir(path: Path) -> None:
    for attempt in range(5):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt < 4:
                sleep(0.05)
    shutil.rmtree(path, ignore_errors=True)


class ControlledDirectSession:
    """Isolated Windows LPAC session staging one verified DirectWorker + GGUF model."""

    def __init__(
        self,
        worker_path: Path,
        worker_sha256: str,
        model_tag: str,
        *,
        expected_model_sha256: str | None = None,
        model_store: Path | None = None,
        lpac_factory: Callable[[], WindowsLpac] = WindowsLpac,
        observer: Callable[[int, Path, str], None] | None = None,
    ) -> None:
        self._source_worker = worker_path
        self._lpac_factory = lpac_factory
        self._observer = observer
        self._expected_worker_sha256 = worker_sha256
        self._model_tag = model_tag
        self._expected_model_sha256 = expected_model_sha256
        self._store = model_store or default_model_store()
        self._lock = RLock()
        self._stack = ExitStack()
        self._staging_dir: Path | None = None
        self._boundary: WindowsLpac | None = None
        self._staged_worker: Path | None = None
        self._model_sha256 = ""
        self._manifest_sha256 = ""
        self._opened = False

    @property
    def model_tag(self) -> str:
        return self._model_tag

    @property
    def model_sha256(self) -> str:
        return self._model_sha256

    @property
    def manifest_sha256(self) -> str:
        return self._manifest_sha256

    @property
    def worker_sha256(self) -> str:
        return self._expected_worker_sha256

    def __enter__(self) -> ControlledDirectSession:
        self.open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def open(self, *, cancel: Event | None = None) -> None:
        with self._lock:
            if self._opened:
                return
            if cancel is not None and cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            if os.name != "nt" or self._store is None:
                raise GatewayError("DIRECT_UNQUALIFIED")
            actual_worker_sha = verify_direct_worker_binary(self._source_worker)
            if actual_worker_sha != self._expected_worker_sha256:
                raise GatewayError("WORKER_ARTIFACT")
            if cancel is not None and cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            inv = inspect_inventory(self._store, self._model_tag, hash_blobs=True)
            if cancel is not None and cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            if (
                self._expected_model_sha256 is not None
                and inv.model_sha256 != self._expected_model_sha256
            ):
                raise GatewayError("LOCAL_ARTIFACT_MODIFIED")
            source_gguf = self._store / "blobs" / f"sha256-{inv.model_sha256}"
            check_file(source_gguf)

            try:
                raw_dir = Path(mkdtemp(prefix="direct-lpac-"))
                self._stack.callback(_remove_staging_dir, raw_dir)
                temp_path = raw_dir.resolve(strict=True)
                boundary = self._lpac_factory()
                self._stack.callback(boundary.close_profile)
                boundary.grant_read(temp_path)
                staged_worker = temp_path / "DirectWorker.exe"
                staged_gguf = temp_path / "model.gguf"
                _copy_cancellable(self._source_worker, staged_worker, cancel)
                _copy_cancellable(source_gguf, staged_gguf, cancel)
                if cancel is not None and cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED")
                boundary.grant_read(staged_worker)
                boundary.grant_read(staged_gguf)
                build = ScreeningBuild(
                    actual_worker_sha,
                    inv.model_sha256,
                    datetime.now(UTC),
                    lambda _: None,
                )
                verify_files(temp_path, build)
                if cancel is not None and cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED")

                # Inner ExitStack for file handles so they close before temp_path cleanup.
                pin_stack = ExitStack()
                self._stack.enter_context(pin_stack)
                for p in (temp_path, staged_worker, staged_gguf):
                    pin_stack.enter_context(boundary_files_pin(p))

                self._staging_dir = temp_path
                self._staged_worker = staged_worker
                self._boundary = boundary
                self._model_sha256 = inv.model_sha256
                self._manifest_sha256 = inv.upstream_manifest_sha256
                self._opened = True
            except LpacUnavailable:
                self.close()
                raise GatewayError("DIRECT_UNQUALIFIED") from None
            except Exception:
                self.close()
                raise

    def close(self) -> None:
        with self._lock:
            self._opened = False
            self._boundary = None
            self._staging_dir = None
            self._staged_worker = None
            self._stack.close()

    def run_turn(
        self,
        payload: bytes,
        auth: DirectOwnerAuthorization,
        cancel: Event,
        emit: Callable[[str], None],
        intent: Callable[[str, str], None],
        *,
        max_frames: int = 256,
        timeout: float = 90.0,
        recheck: Callable[[], None] | None = None,
    ) -> DirectRunMetrics:
        """Execute one inference turn inside the staged Windows LPAC boundary."""
        with self._lock:
            if (
                not self._opened
                or self._boundary is None
                or self._staged_worker is None
                or self._staging_dir is None
            ):
                raise GatewayError("DIRECT_UNQUALIFIED")
            now = datetime.now(UTC)
            auth.verify_valid(now)
            if (
                auth.model_tag != self._model_tag
                or auth.worker_sha256 != self._expected_worker_sha256
                or auth.model_sha256 != self._model_sha256
            ):
                raise GatewayError("DIRECT_UNQUALIFIED")
            if cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")

            free_before = system_free_ram_mib()
            t_start = monotonic()
            first_token_time: list[float] = []
            loaded_modules: dict[str, str] = {}
            proc_metrics: dict[str, int] = {}
            active_pid = 0

            def on_piece(chunk: str) -> None:
                if not first_token_time:
                    first_token_time.append(monotonic())
                emit(chunk)

            output = Stream(on_piece, max_frames=max_frames)
            staged_worker = self._staged_worker
            boundary = self._boundary

            def admit(pid: int) -> None:
                nonlocal active_pid
                if recheck is not None:
                    recheck()
                auth.verify_valid(datetime.now(UTC))
                if cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED")
                active_pid = pid
                if self._observer is not None:
                    self._observer(pid, staged_worker, boundary.sid_text)

            def monitor() -> None:
                if recheck is not None:
                    recheck()
                auth.verify_valid(datetime.now(UTC))
                if cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED")

            def ready(pid: int) -> None:
                if pid != active_pid:
                    raise GatewayError("DIRECT_PID")
                monitor()
                loaded = modules(pid, staged_worker)
                _assert_no_network_modules(loaded)
                loaded_modules.update(loaded)
                intent(self._expected_worker_sha256, self._model_sha256)

            try:
                code, _, telemetry, timed_out, overflow = boundary._run_streams(
                    staged_worker,
                    (),
                    self._staging_dir,
                    lpac_minimal_env(self._staging_dir),
                    payload=payload,
                    before_resume=admit,
                    bootstrap=ready,
                    watch=monitor,
                    cancelled=cancel,
                    on_output=output.feed,
                    timeout=timeout,
                    metrics=proc_metrics,
                )
            except LpacUnavailable:
                raise GatewayError("DIRECT_UNQUALIFIED") from None
            except Denied as exc:
                if str(exc) == "LPAC_CLEANUP_UNCONFIRMED":
                    raise GatewayError("DIRECT_CLEANUP_UNCONFIRMED") from None
                if cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED") from None
                raise GatewayError("DIRECT_FAILED") from None
            except UnicodeError:
                if cancel.is_set():
                    raise GatewayError("DIRECT_REVOKED") from None
                raise GatewayError("DIRECT_FAILED") from None
            t_end = monotonic()
            free_after = system_free_ram_mib()
            if timed_out:
                raise GatewayError("DEADLINE_EXCEEDED")
            if cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            if code == 4:
                raise GatewayError("DIRECT_CONTEXT_LIMIT")
            if code or overflow:
                raise GatewayError("DIRECT_FAILED")
            output.finish()

            total_ms = round((t_end - t_start) * 1000.0, 2)
            ttft_ms = round(
                ((first_token_time[0] - t_start) * 1000.0) if first_token_time else total_ms,
                2,
            )
            gen_seconds = max(0.001, t_end - (first_token_time[0] if first_token_time else t_start))
            tokens_generated = output.count
            return DirectRunMetrics(
                model_tag=self._model_tag,
                worker_sha256=self._expected_worker_sha256,
                model_sha256=self._model_sha256,
                lpac_sid=boundary.sid_text,
                loaded_modules=loaded_modules,
                ttft_ms=ttft_ms,
                total_ms=total_ms,
                tokens_generated=tokens_generated,
                tokens_per_sec=round(tokens_generated / gen_seconds, 2),
                peak_working_set_mib=round(
                    proc_metrics.get("peak_working_set_bytes", 0) / (1024 * 1024), 2
                ),
                cpu_user_ms=round(proc_metrics.get("cpu_user_us", 0) / 1000.0, 2),
                cpu_kernel_ms=round(proc_metrics.get("cpu_kernel_us", 0) / 1000.0, 2),
                free_ram_before_mib=free_before,
                free_ram_after_mib=free_after,
                telemetry=parse_worker_telemetry(telemetry),
                peak_commit_mib=proc_metrics.get("peak_pagefile_bytes", 0) / (1024 * 1024),
            )


def boundary_files_pin(path: Path) -> AbstractContextManager[int]:
    from ai_assistant.storage.ownership import WindowsFiles

    return WindowsFiles().pin(path)


class DirectRuntimeBridge:
    """Application-owned lifecycle manager for controlled LPAC DirectWorker execution."""

    def __init__(
        self,
        worker_path: Path,
        *,
        model_store: Path | None = None,
    ) -> None:
        self._worker_path = worker_path.resolve(strict=True)
        self._worker_sha256 = verify_direct_worker_binary(self._worker_path)
        self._store = model_store or default_model_store()
        self._lock = RLock()
        self._session: ControlledDirectSession | None = None
        self._session_model: str | None = None

    @property
    def worker_path(self) -> Path:
        return self._worker_path

    @property
    def worker_sha256(self) -> str:
        return self._worker_sha256

    @property
    def evaluation_only(self) -> bool:
        return True

    def invalidate_session(self, model_tag: str | None = None) -> None:
        with self._lock:
            if model_tag is None or self._session_model == model_tag:
                self._dispose_session()

    def available_profiles(self) -> tuple[ReviewedDirectProfile, ...]:
        """Return direct profiles whose local Ollama GGUF inventory passes checks."""
        if self._store is None:
            return ()
        available: list[ReviewedDirectProfile] = []
        for key in DIRECT_EVAL_PROFILE_KEYS:
            profile = get_direct_chat_profile(key)
            try:
                inv = inspect_inventory(self._store, profile.profile.model, hash_blobs=False)
                if inv.model_sha256 == profile.profile.artifact_sha256:
                    available.append(profile)
            except GatewayError:
                continue
        return tuple(available)

    def _dispose_session(self) -> None:
        session = self._session
        self._session = None
        self._session_model = None
        if session is not None:
            with suppress(OSError):
                session.close()

    def run_turn(
        self,
        profile: ReviewedDirectProfile,
        owner: str,
        payload: bytes,
        cancel: Event,
        emit: Callable[[str], None],
        intent: Callable[[str, str], None],
        *,
        max_frames: int = 256,
        recheck: Callable[[], None] | None = None,
        generation: int = -1,
    ) -> DirectRunMetrics:
        """Execute one authorized turn on a single resident staged session (at most 1 model)."""
        del generation
        with self._lock:
            if cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            if self._session is None or self._session_model != profile.profile.model:
                self._dispose_session()
                session = ControlledDirectSession(
                    self._worker_path,
                    self._worker_sha256,
                    profile.profile.model,
                    expected_model_sha256=profile.profile.artifact_sha256,
                    model_store=self._store,
                )
                session.open(cancel=cancel)
                self._session = session
                self._session_model = profile.profile.model
            now = datetime.now(UTC)
            auth = DirectOwnerAuthorization(
                owner=owner,
                purpose="conversation",
                model_tag=profile.profile.model,
                worker_sha256=self._worker_sha256,
                model_sha256=profile.profile.artifact_sha256,
                issued_at=now,
                expires_at=datetime.fromtimestamp(
                    now.timestamp() + profile.profile.timeout_seconds + 30, tz=UTC
                ),
            )
            assert self._session is not None
            try:
                return self._session.run_turn(
                    payload,
                    auth,
                    cancel,
                    emit,
                    intent,
                    max_frames=max_frames,
                    timeout=float(profile.profile.timeout_seconds),
                    recheck=recheck,
                )
            except BaseException:
                self._dispose_session()
                raise

    def close(self) -> None:
        with self._lock:
            self._dispose_session()
