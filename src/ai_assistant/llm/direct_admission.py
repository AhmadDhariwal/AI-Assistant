"""Production runtime admission for administrator-enrolled LPAC DirectWorker execution."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event, RLock
from time import monotonic
from typing import Any, Protocol

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.direct import ScreeningBuild, Stream, verify_files
from ai_assistant.llm.direct_enrollment import (
    MODEL,
    DirectIsolationProof,
    enrollment,
    modules,
)
from ai_assistant.llm.direct_eval import (
    DirectRunMetrics,
    _assert_no_network_modules,
    lpac_minimal_env,
    system_free_ram_mib,
)
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    ReviewedDirectProfile,
    get_direct_chat_profile,
)
from ai_assistant.runtime.policy_verifier import policy_directory, verify
from ai_assistant.storage.ownership import StorageBoundaryError, WindowsFiles
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import LpacUnavailable, WindowsLpac


class DirectRuntime(Protocol):
    """Common interface shared by controlled evaluation and commissioned production runtimes."""

    @property
    def evaluation_only(self) -> bool: ...

    def available_profiles(self) -> tuple[ReviewedDirectProfile, ...]: ...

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
    ) -> DirectRunMetrics: ...

    def close(self) -> None: ...


def verify_not_candidate_manifest(manifest_path: Path) -> None:
    """Reject self-generated reproducible candidate manifests from conferring production trust."""
    if manifest_path.name.endswith(".build-manifest.json"):
        raise GatewayError("CANDIDATE_MANIFEST_NOT_TRUSTED")
    try:
        raw = manifest_path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise GatewayError("DIRECT_UNQUALIFIED") from exc
    if isinstance(data, dict) and data.get("kind") == "reproducible_candidate":
        raise GatewayError("CANDIDATE_MANIFEST_NOT_TRUSTED")


class ProductionDirectRuntime:
    """Commissioned production direct-worker runtime gated by PolicyVerifier and Windows ACLs."""

    def __init__(
        self,
        *,
        enrollment_fn: Callable[[bool], tuple[Any, str, datetime]] = enrollment,
        verify_fn: Callable[..., Any] = verify,
        policy_dir_fn: Callable[[], Path] = policy_directory,
        files_factory: Callable[[], Any] = WindowsFiles,
        lpac_factory: Callable[..., Any] = WindowsLpac,
        modules_fn: Callable[[int, Path], dict[str, str]] = modules,
    ) -> None:
        self._enrollment = enrollment_fn
        self._verify = verify_fn
        self._policy_dir = policy_dir_fn
        self._files_factory = files_factory
        self._lpac_factory = lpac_factory
        self._modules = modules_fn
        self._lock = RLock()

    @property
    def evaluation_only(self) -> bool:
        return False

    def _enrolled_profile(self) -> ReviewedDirectProfile | None:
        for key in DIRECT_EVAL_PROFILE_KEYS:
            candidate = get_direct_chat_profile(key)
            if candidate.profile.model == MODEL:
                return candidate
        return None

    def available_profiles(self) -> tuple[ReviewedDirectProfile, ...]:
        """Return commissioned direct profiles or () when host commissioning is absent."""
        if os.name != "nt":
            return ()
        profile = self._enrolled_profile()
        if profile is None:
            return ()
        try:
            manifest, _, expires_at = self._enrollment(True)
            if expires_at.utcoffset() is None or datetime.now(UTC) >= expires_at:
                return ()
            root = self._policy_dir() / "DirectQ25"
            image = root / "DirectWorker.exe"
            weights = root / "model.gguf"
            files = self._files_factory()
            with ExitStack() as stack:
                for path in (root.parent.parent, root.parent, root, image, weights):
                    handle = stack.enter_context(files.pin(path))
                    files.verify_protection(handle, administrator_owned=True)
                verify_files(
                    root,
                    ScreeningBuild(
                        manifest.executable,
                        manifest.weights,
                        expires_at,
                        lambda _: None,
                    ),
                )
        except (GatewayError, OSError, RuntimeError, StorageBoundaryError, ValueError):
            return ()
        return (profile,)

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
        """Execute one production direct turn under PolicyVerifier direct_isolation enforcement."""
        with self._lock:
            if cancel.is_set():
                raise GatewayError("DIRECT_REVOKED")
            if os.name != "nt":
                raise GatewayError("DIRECT_UNQUALIFIED")
            if profile.profile.model != MODEL or recheck is None or generation < 0:
                raise GatewayError("DIRECT_SCOPE")
            if not (payload.startswith(b"Q25B") or payload.startswith(b"DW1B")):
                raise GatewayError("DIRECT_SCOPE")
            try:
                manifest, digest, expiry = self._enrollment(True)
            except (GatewayError, OSError, RuntimeError, ValueError) as exc:
                raise GatewayError("DIRECT_UNQUALIFIED") from exc
            if expiry.utcoffset() is None or datetime.now(UTC) >= expiry:
                raise GatewayError("DIRECT_EXPIRED")

            root = self._policy_dir() / "DirectQ25"
            image = root / "DirectWorker.exe"
            weights = root / "model.gguf"
            files = self._files_factory()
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
            with ExitStack() as stack:
                try:
                    for path in (root.parent.parent, root.parent, root, image, weights):
                        handle = stack.enter_context(files.pin(path))
                        files.verify_protection(handle, administrator_owned=True)
                    build = ScreeningBuild(
                        manifest.executable, manifest.weights, expiry, lambda _: None
                    )
                    verify_files(root, build)
                    boundary = self._lpac_factory(enrolled="DirectQ25")
                    stack.callback(boundary.close_profile)
                except LpacUnavailable:
                    raise GatewayError("DIRECT_UNQUALIFIED") from None
                except (OSError, StorageBoundaryError, ValueError) as exc:
                    raise GatewayError("DIRECT_UNQUALIFIED") from exc

                def verify_isolation(pid: int) -> None:
                    manifest.require_chat_scope(owner, generation, boundary.sid_text)
                    binding = sha256(
                        f"{digest}/{pid}/{boundary.sid_text}/True/{generation}".encode()
                    ).hexdigest()
                    proof = self._verify(
                        "direct_isolation",
                        MODEL,
                        binding,
                        DirectIsolationProof,
                        process_id=pid,
                    )
                    if proof.process_id != pid or proof.app_container_sid != boundary.sid_text:
                        raise GatewayError("DIRECT_SCOPE")
                    if proof.template_sha256 != manifest.template:
                        raise GatewayError("WORKER_ARTIFACT")
                    if proof.expires_at <= datetime.now(UTC):
                        raise GatewayError("DIRECT_EXPIRED")

                def admit(pid: int) -> None:
                    nonlocal active_pid
                    recheck()
                    active_pid = pid
                    verify_isolation(pid)
                    if datetime.now(UTC) >= expiry or cancel.is_set():
                        raise GatewayError("DIRECT_EXPIRED")

                def monitor() -> None:
                    recheck()
                    if (
                        cancel.is_set()
                        or datetime.now(UTC) >= expiry
                        or self._enrollment(True)[1] != digest
                    ):
                        raise GatewayError("DIRECT_REVOKED")
                    current_modules = self._modules(active_pid, image)
                    if current_modules != manifest.modules:
                        raise GatewayError("DIRECT_MODULE_DRIFT")
                    _assert_no_network_modules(current_modules)
                    if not loaded_modules:
                        loaded_modules.update(current_modules)
                    verify_isolation(active_pid)

                def ready(pid: int) -> None:
                    if pid != active_pid:
                        raise GatewayError("DIRECT_PID")
                    monitor()
                    intent(manifest.executable, manifest.weights)

                try:
                    code, _, _, timed_out, overflow = boundary._run_streams(
                        image,
                        (),
                        root,
                        lpac_minimal_env(root),
                        payload=payload,
                        before_resume=admit,
                        bootstrap=ready,
                        watch=monitor,
                        cancelled=cancel,
                        on_output=output.feed,
                        timeout=float(profile.profile.timeout_seconds),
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
                model_tag=profile.profile.model,
                worker_sha256=manifest.executable,
                model_sha256=manifest.weights,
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
            )

    def close(self) -> None:
        with self._lock:
            return
