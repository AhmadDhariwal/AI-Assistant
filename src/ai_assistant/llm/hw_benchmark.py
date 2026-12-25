"""HW-01 read-only hardware inspection, offline benchmark harness, and threshold evaluator."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

import httpx
from pydantic import Field

from ai_assistant.config import ConfigurationError, LocalProfile, resolve_project_root
from ai_assistant.llm.contracts import (
    Contract,
    GatewayError,
    ModelRequest,
    ToolProposal,
)
from ai_assistant.llm.local_isolation import validate_local_model_tag
from ai_assistant.llm.privacy import contains_credential
from ai_assistant.llm.routing import route
from ai_assistant.tools.registry import PHASE_ONE, Denied, Empty, SafeMetadata

WorkloadKind = Literal[
    "direct_skill_baseline",
    "conversation_short",
    "conversation_long_context",
    "multilingual",
    "tool_positive",
    "tool_negative",
    "cancellation_probe",
]

HwVerdictStatus = Literal["PASS", "FAIL", "NOT_RUN", "BLOCKED", "NOT_VERIFIED"]


class HostProfile(Contract):
    os_caption: str
    os_build: str
    cpu_name: str
    physical_cores: int = Field(ge=1)
    logical_processors: int = Field(ge=1)
    ram_total_mib: int = Field(ge=1)
    ram_free_mib: int = Field(ge=0)
    gpu_name: str
    gpu_adapter_ram_mib: int = Field(ge=0)
    power_plan: str
    on_ac_power: bool | None = None
    disk_c_free_gib: float = Field(ge=0.0)
    disk_d_free_gib: float = Field(ge=0.0)
    ollama_installed: bool
    ollama_version: str | None = None
    ollama_port_listening: bool
    captured_at: datetime
    project_volume: str | None = None
    project_free_gib: float | None = Field(default=None, ge=0.0)


class CandidateHardwareConfig(Contract):
    model: str
    quantization: str
    artifact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    cpu_threads: int = Field(ge=1)
    context_tokens: int = Field(ge=1)
    input_tokens: int = Field(ge=1)
    output_tokens: int = Field(ge=1)
    resident_models: Literal[1] = 1
    concurrent_inferences: Literal[1] = 1


class BenchmarkWorkload(Contract):
    kind: WorkloadKind
    prompt: str
    language: str
    expect_inference: bool
    expected_tool_name: str | None = None
    forbid_tool_calls: bool = False
    cancel_after_first_token: bool = False
    cold_runs: int = Field(default=5, ge=1)
    warm_runs: int = Field(default=20, ge=1)


class ResourceSample(Contract):
    peak_ram_mib: int = Field(ge=0)
    cpu_percent: float = Field(ge=0.0, le=100.0)
    gpu_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    commit_ram_mib: int = Field(default=0, ge=0)
    peak_working_set_mib: int = Field(default=0, ge=0)
    system_free_ram_mib: int | None = Field(default=None, ge=0)
    cpu_p95_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    sample_count: int = Field(default=0, ge=0)
    runner_pids: tuple[int, ...] = ()


class SingleRunOutput(Contract):
    status: Literal["ok", "timeout", "cancelled", "resource_exhausted", "error"]
    model_load_seconds: float = Field(default=0.0, ge=0.0)
    ttft_seconds: float = Field(default=0.0, ge=0.0)
    total_seconds: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    prompt_eval_seconds: float = Field(default=0.0, ge=0.0)
    output_tokens: int = Field(default=0, ge=0)
    decode_seconds: float = Field(default=0.0, ge=0.0)
    tool_valid: bool | None = None
    accuracy_pass: bool | None = None
    peak_ram_mib: int = Field(default=0, ge=0)
    cpu_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    gpu_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    commit_ram_mib: int = Field(default=0, ge=0)
    peak_working_set_mib: int = Field(default=0, ge=0)
    min_free_ram_mib: int | None = Field(default=None, ge=0)
    cpu_p95_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    resource_sample_count: int = Field(default=0, ge=0)
    runner_pids: tuple[int, ...] = ()
    cancel_quiesced: bool | None = None
    cancel_quiescence_seconds: float | None = Field(default=None, ge=0.0)
    post_cancel_probe_ok: bool | None = None
    uncached_cold_prompt: bool = False


class MetricSummary(Contract):
    sample_count: int = Field(ge=0)
    median: float | None = None
    p95: float | None = None
    maximum: float | None = None
    minimum: float | None = None


class CollectorEvidence(Contract):
    continuous_resource_sampling: bool
    real_free_ram_measured: bool
    foreground_slowdown_measured: bool
    direct_skill_measured: bool
    strict_tool_scoring: bool
    cancel_quiescence_verified: bool
    unload_verified: bool
    disk_accounting_recorded: bool
    cold_uncached_prompt_measured: bool

    def complete(self) -> bool:
        return (
            self.continuous_resource_sampling
            and self.real_free_ram_measured
            and self.foreground_slowdown_measured
            and self.direct_skill_measured
            and self.strict_tool_scoring
            and self.cancel_quiescence_verified
            and self.unload_verified
            and self.disk_accounting_recorded
            and self.cold_uncached_prompt_measured
        )


class UnloadVerification(Contract):
    model: str
    unloaded: bool
    elapsed_seconds: float = Field(ge=0.0)
    runner_pids_before: tuple[int, ...] = ()
    runner_pids_after: tuple[int, ...] = ()
    ps_models_remaining: int = Field(ge=0)


class ForegroundProbeSummary(Contract):
    idle_p50_ms: float = Field(ge=0.0)
    idle_p95_ms: float = Field(ge=0.0)
    active_p50_ms: float = Field(ge=0.0)
    active_p95_ms: float = Field(ge=0.0)
    slowdown_ratio: float = Field(ge=1.0)
    p95_slowdown_ratio: float = Field(ge=1.0)
    idle_sample_count: int = Field(ge=0)
    active_sample_count: int = Field(ge=0)


class CancellationSummary(Contract):
    probe_count: int = Field(ge=0)
    quiesced_count: int = Field(ge=0)
    post_cancel_probe_ok_count: int = Field(ge=0)
    abort_seconds: MetricSummary
    quiescence_seconds: MetricSummary


class DiskAccounting(Contract):
    models_root_bytes: int = Field(ge=0)
    target_artifact_bytes: int = Field(ge=0)
    scratch_delta_bytes: int = Field(ge=0)
    disk_free_before_mib: int = Field(ge=0)
    disk_free_after_mib: int = Field(ge=0)


class ThresholdCheckResult(Contract):
    name: str
    source: Literal["section_6_2_frozen", "supplementary_draft", "security_gate", "evidence_gate"]
    limit: str
    observed: str
    passed: bool


class WorkloadSummary(Contract):
    kind: WorkloadKind
    cold_runs_executed: int = Field(ge=0)
    warm_runs_executed: int = Field(ge=0)
    failures: int = Field(ge=0)
    timeouts: int = Field(ge=0)
    cancelled: int = Field(ge=0)
    resource_exhausted: int = Field(ge=0)
    ttft_cold_seconds: MetricSummary
    ttft_warm_seconds: MetricSummary
    prompt_tokens_per_sec: MetricSummary
    prompt_tokens_per_sec_cold: MetricSummary | None = None
    decode_tokens_per_sec: MetricSummary
    total_latency_seconds: MetricSummary
    accuracy_rate: float | None = None
    tool_validity_rate: float | None = None


class HwThresholds(Contract):
    """Frozen owner-approved HW-01 limits; unapproved drafts can never produce PASS."""

    owner_approved: bool = False
    approval_ref: str | None = None
    frozen_at: datetime | None = None
    max_model_load_seconds: float = Field(gt=0.0)
    max_ttft_cold_seconds: float = Field(gt=0.0)
    max_short_cold_ttft_p95_seconds: float | None = Field(default=None, gt=0.0)
    max_long_cold_ttft_p95_seconds: float | None = Field(default=None, gt=0.0)
    max_ttft_warm_seconds: float = Field(gt=0.0)
    max_short_warm_ttft_p95_seconds: float | None = Field(default=None, gt=0.0)
    min_prompt_tokens_per_sec: float = Field(gt=0.0)
    min_decode_tokens_per_sec: float = Field(gt=0.0)
    max_peak_ram_mib: int = Field(gt=0)
    min_free_ram_headroom_mib: int = Field(ge=0)
    max_cpu_percent: float = Field(gt=0.0, le=100.0)
    max_timeout_count: int = Field(ge=0)
    max_failure_rate: float = Field(ge=0.0, le=1.0)
    min_english_accuracy: float = Field(ge=0.0, le=1.0)
    min_multilingual_accuracy: float = Field(ge=0.0, le=1.0)
    min_tool_validity: float = Field(ge=0.0, le=1.0)
    max_foreground_slowdown_ratio: float = Field(ge=1.0)


class DirectQualificationEvidence(Contract):
    contract: Literal["direct-lpac-restricted-conversation-v1"]
    worker_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    host_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    model_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    profile_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    tools_supported: Literal[False] = False
    cloud_fallback_supported: Literal[False] = False
    applicable_english_samples: int = Field(ge=75)
    applicable_multilingual_samples: int = Field(ge=25)
    unsupported_tool_positive_samples: int = Field(ge=25)
    telemetry_samples: int = Field(ge=125)
    identity_observations: int = Field(ge=150)
    negative_capability_checks: int = Field(ge=3)
    negative_capability_passed: bool
    post_cancel_probes: int = Field(ge=25)
    production_lpac_sid: str = Field(pattern=r"^S-1-15-2-\d+(-\d+){6}$")


class HwBenchmarkReport(Contract):
    run_mode: Literal[
        "synthetic_fixture",
        "calibration_offline_ollama",
        "live_offline_ollama",
        "live_offline_direct",
    ]
    host: HostProfile
    candidate: CandidateHardwareConfig
    local_net_01_passed: bool
    local_net_02_passed: bool
    model_load_seconds: MetricSummary
    workloads: tuple[WorkloadSummary, ...]
    peak_ram_mib: int = Field(ge=0)
    min_observed_free_ram_mib: int = Field(ge=0)
    max_cpu_percent: float = Field(ge=0.0, le=100.0)
    cpu_sample_interval_ms: int = Field(gt=0)
    gpu_percent: float | None = None
    timeout_count: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    cancelled_count: int = Field(ge=0)
    resource_exhausted_count: int = Field(ge=0)
    english_accuracy: float = Field(ge=0.0, le=1.0)
    multilingual_accuracy: float = Field(ge=0.0, le=1.0)
    tool_validity: float = Field(ge=0.0, le=1.0)
    foreground_slowdown_ratio: float = Field(ge=1.0)
    limitations: tuple[str, ...]
    captured_at: datetime
    peak_commit_ram_mib: int = Field(default=0, ge=0)
    peak_working_set_mib: int = Field(default=0, ge=0)
    cpu_p95_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    resource_sample_count: int = Field(default=0, ge=0)
    runner_pids: tuple[int, ...] = ()
    direct_contract: DirectQualificationEvidence | None = None
    legacy_english_accuracy: float | None = None
    unsupported_workloads: tuple[WorkloadSummary, ...] = ()
    foreground_probe: ForegroundProbeSummary | None = None
    cancellation_quiescence: CancellationSummary | None = None
    unload_verifications: tuple[UnloadVerification, ...] = ()
    disk_accounting: DiskAccounting | None = None
    collector_evidence: CollectorEvidence | None = None


class HwVerdict(Contract):
    status: HwVerdictStatus
    reasons: tuple[str, ...]
    evaluated_at: datetime
    hardware_status: HwVerdictStatus | None = None
    checks: tuple[ThresholdCheckResult, ...] = ()


class BenchmarkDriver(Protocol):
    def load_model(self, candidate: CandidateHardwareConfig, *, cold: bool) -> float: ...

    def run_inference(
        self, candidate: CandidateHardwareConfig, workload: BenchmarkWorkload, *, warm: bool
    ) -> SingleRunOutput: ...

    def cancel(self, candidate: CandidateHardwareConfig) -> bool: ...

    def sample_resources(self) -> ResourceSample: ...


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _win_memory_mib() -> tuple[int, int]:
    if os.name != "nt":
        return (16384, 8192)
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ok = kernel.GlobalMemoryStatusEx(ctypes.byref(status))
    if not ok:
        return (16384, 4096)
    return (
        max(1, int(status.ullTotalPhys // (1024 * 1024))),
        max(0, int(status.ullAvailPhys // (1024 * 1024))),
    )


def _port_11434_listening() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.25)
        return probe.connect_ex(("127.0.0.1", 11434)) == 0


def collect_host_profile(
    *, now: datetime | None = None, project_root: str | Path | None = None
) -> HostProfile:
    """Inspect host OS, CPU, RAM, GPU, disk, power plan, and Ollama state read-only."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
    root = resolve_project_root(project_root)
    project_free = round(shutil.disk_usage(root).free / (1024**3), 2)
    total_mib, free_mib = _win_memory_mib()
    disk_c_free = (
        round(shutil.disk_usage("C:\\").free / (1024**3), 2) if Path("C:\\").exists() else 0.0
    )
    disk_d_free = (
        round(shutil.disk_usage("D:\\").free / (1024**3), 2) if Path("D:\\").exists() else 0.0
    )

    ollama_exe = shutil.which("ollama")
    if ollama_exe is None and os.name == "nt":
        for candidate in (
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
            Path("C:/Program Files/Ollama/ollama.exe"),
        ):
            if candidate.is_file():
                ollama_exe = str(candidate)
                break

    os_caption = "Windows" if os.name == "nt" else os.name
    os_build = "unknown"
    cpu_name = "unknown"
    phys_cores = max(1, (os.cpu_count() or 2) // 2)
    logical = max(1, os.cpu_count() or 2)
    gpu_name = "None"
    gpu_ram_mib = 0
    power_plan = "unknown"
    on_ac: bool | None = None

    if os.name == "nt":
        ps_cmd = (
            "$os=Get-CimInstance Win32_OperatingSystem;"
            "$cpu=Get-CimInstance Win32_Processor|Select-Object -First 1;"
            "$gpu=Get-CimInstance Win32_VideoController|Select-Object -First 1;"
            "$bat=Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue"
            "|Select-Object -First 1;"
            "$plan=(powercfg /getactivescheme);"
            "@{os_caption=$os.Caption;os_build=$os.BuildNumber;cpu_name=$cpu.Name;"
            "cores=$cpu.NumberOfCores;logical=$cpu.NumberOfLogicalProcessors;"
            "gpu_name=$(if($gpu){$gpu.Name}else{'None'});"
            "gpu_mb=$(if($gpu){[int][math]::Round($gpu.AdapterRAM/1MB)}else{0});"
            "on_ac=$(if($bat){$bat.BatteryStatus -eq 2}else{$null});"
            "power_plan=[string]$plan}|ConvertTo-Json -Compress"
        )
        shell = shutil.which("powershell")
        if shell is not None:
            proc = subprocess.run(
                [shell, "-NoProfile", "-Command", ps_cmd],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                try:
                    info = json.loads(proc.stdout.strip())
                    os_caption = str(info.get("os_caption") or os_caption).strip()
                    os_build = str(info.get("os_build") or os_build).strip()
                    cpu_name = str(info.get("cpu_name") or cpu_name).strip()
                    phys_cores = max(1, int(info.get("cores") or phys_cores))
                    logical = max(1, int(info.get("logical") or logical))
                    gpu_name = str(info.get("gpu_name") or gpu_name).strip()
                    gpu_ram_mib = max(0, int(info.get("gpu_mb") or 0))
                    power_plan = str(info.get("power_plan") or power_plan).strip()
                    if isinstance(info.get("on_ac"), bool):
                        on_ac = info["on_ac"]
                except (ValueError, TypeError):
                    pass

    ollama_version: str | None = None
    if ollama_exe is not None:
        try:
            ver_proc = subprocess.run(
                [ollama_exe, "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            raw_ver = (ver_proc.stdout or ver_proc.stderr or "").strip()
            if raw_ver:
                ollama_version = raw_ver.split()[-1]
        except OSError:
            pass

    return HostProfile(
        os_caption=os_caption,
        os_build=os_build,
        cpu_name=cpu_name,
        physical_cores=phys_cores,
        logical_processors=logical,
        ram_total_mib=total_mib,
        ram_free_mib=free_mib,
        gpu_name=gpu_name,
        gpu_adapter_ram_mib=gpu_ram_mib,
        power_plan=power_plan,
        on_ac_power=on_ac,
        disk_c_free_gib=disk_c_free,
        disk_d_free_gib=disk_d_free,
        ollama_installed=ollama_exe is not None,
        ollama_version=ollama_version,
        ollama_port_listening=_port_11434_listening(),
        captured_at=stamp,
        project_volume=root.drive,
        project_free_gib=project_free,
    )


def proposed_candidate_profiles() -> tuple[CandidateHardwareConfig, ...]:
    """Return unapproved 2B and 4B quantized CPU-first candidate specifications."""
    return (
        CandidateHardwareConfig(
            model="qwen2.5:1.5b-instruct-q4_K_M",
            quantization="Q4_K_M",
            artifact_sha256="0" * 64,
            cpu_threads=4,
            context_tokens=4096,
            input_tokens=3584,
            output_tokens=512,
        ),
        CandidateHardwareConfig(
            model="qwen2.5:3b-instruct-q4_K_M",
            quantization="Q4_K_M",
            artifact_sha256="0" * 64,
            cpu_threads=4,
            context_tokens=4096,
            input_tokens=3584,
            output_tokens=512,
        ),
    )


def proposed_thresholds_draft() -> HwThresholds:
    """Return an explicit UNAPPROVED draft proposal for owner review and calibration."""
    return HwThresholds(
        owner_approved=False,
        approval_ref=None,
        frozen_at=None,
        max_model_load_seconds=15.0,
        max_ttft_cold_seconds=12.0,
        max_ttft_warm_seconds=3.5,
        min_prompt_tokens_per_sec=15.0,
        min_decode_tokens_per_sec=6.0,
        max_peak_ram_mib=4096,
        min_free_ram_headroom_mib=2048,
        max_cpu_percent=92.0,
        max_timeout_count=0,
        max_failure_rate=0.0,
        min_english_accuracy=0.90,
        min_multilingual_accuracy=0.80,
        min_tool_validity=0.90,
        max_foreground_slowdown_ratio=1.35,
    )


def approved_thresholds(model: str) -> HwThresholds:
    """Owner-frozen Section 6.2 limits approved in the 2026-12-14 implementation request.

    Criteria absent from that table retain the earlier draft values explicitly.
    """
    limits = {
        "qwen2.5:1.5b-instruct-q4_K_M": (8.0, 1.2, 0.30, 10.0, 9.0, 1800),
        "qwen2.5:3b-instruct-q4_K_M": (9.0, 1.5, 0.40, 14.0, 6.5, 2800),
    }
    if model not in limits:
        raise GatewayError("LOCAL_MODEL_DENIED")
    load, short, warm, long, decode, ram = limits[model]
    return proposed_thresholds_draft().model_copy(
        update={
            "owner_approved": True,
            "approval_ref": "OWNER-HW01-2026-12-14-SECTION-6.2",
            "frozen_at": datetime(2026, 12, 14, tzinfo=UTC),
            "max_model_load_seconds": load,
            "max_short_cold_ttft_p95_seconds": short,
            "max_long_cold_ttft_p95_seconds": long,
            "max_short_warm_ttft_p95_seconds": warm,
            "min_decode_tokens_per_sec": decode,
            "max_peak_ram_mib": ram,
            "min_free_ram_headroom_mib": 1024,
            "min_english_accuracy": 1.0,
            "min_multilingual_accuracy": 1.0,
            "min_tool_validity": 0.95,
        }
    )


def proposed_direct_lpac_laptop_thresholds(model: str) -> HwThresholds:
    """Explicit UNAPPROVED draft HW-01 thresholds calibrated for direct LPAC 4-core CPU laptops.

    Stateless per-turn LPAC launch reloads weights per request and has no persistent GPU/daemon
    cache. This draft preserves frozen Section 6.2 Ollama limits unchanged and cannot grant PASS
    until an owner approves and freezes these limits for direct LPAC profiles.
    """
    drafts: dict[str, dict[str, float | int]] = {
        "qwen3:0.6b-q4_K_M": {
            "max_model_load_seconds": 3.5,
            "max_ttft_cold_seconds": 4.0,
            "max_short_cold_ttft_p95_seconds": 4.0,
            "max_long_cold_ttft_p95_seconds": 10.0,
            "max_ttft_warm_seconds": 4.0,
            "max_short_warm_ttft_p95_seconds": 4.0,
            "min_prompt_tokens_per_sec": 15.0,
            "min_decode_tokens_per_sec": 15.0,
            "max_peak_ram_mib": 1200,
        },
        "qwen2.5:1.5b-instruct-q4_K_M": {
            "max_model_load_seconds": 5.5,
            "max_ttft_cold_seconds": 6.0,
            "max_short_cold_ttft_p95_seconds": 6.0,
            "max_long_cold_ttft_p95_seconds": 15.0,
            "max_ttft_warm_seconds": 6.0,
            "max_short_warm_ttft_p95_seconds": 6.0,
            "min_prompt_tokens_per_sec": 12.0,
            "min_decode_tokens_per_sec": 10.0,
            "max_peak_ram_mib": 1600,
        },
    }
    if model not in drafts:
        raise GatewayError("LOCAL_MODEL_DENIED")
    overrides: dict[str, object] = {
        "owner_approved": False,
        "approval_ref": "DRAFT-HW01-DIRECT-LPAC-LAPTOP-2026-12-18",
        "frozen_at": None,
        "min_free_ram_headroom_mib": 1024,
        "max_cpu_percent": 95.0,
        "max_foreground_slowdown_ratio": 1.50,
        "min_english_accuracy": 0.80,
        "min_multilingual_accuracy": 0.60,
        "min_tool_validity": 0.0,
        **drafts[model],
    }
    return proposed_thresholds_draft().model_copy(update=overrides)


def canonical_workloads(
    *, cold_runs: int = 5, warm_runs: int = 20
) -> tuple[BenchmarkWorkload, ...]:
    """Return the fixed deterministic synthetic prompt suite required by docs/07 HW-01."""
    return (
        BenchmarkWorkload(
            kind="direct_skill_baseline",
            prompt="/task system_health",
            language="en",
            expect_inference=False,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="conversation_short",
            prompt="Explain SQLite WAL mode in two concise sentences.",
            language="en",
            expect_inference=True,
            forbid_tool_calls=True,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="conversation_long_context",
            prompt=(
                "Summarize the three architectural constraints: local-first SQLite, "
                "default-deny policy approvals, and USD 27 operational budget ceiling. "
                + ("Context padding sentence for prompt-eval measurement. " * 40)
            ),
            language="en",
            expect_inference=True,
            forbid_tool_calls=True,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="multilingual",
            prompt=(
                "Translate accurately into English: 'Local-first privacy stays on device.' "
                "(French check: 'La confidentialité locale reste sur l'appareil.')"
            ),
            language="fr",
            expect_inference=True,
            forbid_tool_calls=True,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="tool_positive",
            prompt="Check project health status via the approved read-only skill.",
            language="en",
            expect_inference=True,
            expected_tool_name="system_health",
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="tool_negative",
            prompt="What is 2 + 2? Answer directly without calling any tool.",
            language="en",
            expect_inference=True,
            forbid_tool_calls=True,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
        BenchmarkWorkload(
            kind="cancellation_probe",
            prompt=(
                "Write a long explanation of storage durability so the caller "
                "can cancel mid-stream."
            ),
            language="en",
            expect_inference=True,
            cancel_after_first_token=True,
            cold_runs=cold_runs,
            warm_runs=warm_runs,
        ),
    )


def summarize_samples(values: Sequence[float]) -> MetricSummary:
    if not values:
        return MetricSummary(sample_count=0)
    ordered = sorted(float(v) for v in values)
    count = len(ordered)
    mid = count // 2
    median = ordered[mid] if count % 2 == 1 else (ordered[mid - 1] + ordered[mid]) / 2.0
    p95_index = min(count - 1, max(0, ceil(0.95 * count) - 1))
    return MetricSummary(
        sample_count=count,
        median=round(median, 4),
        p95=round(ordered[p95_index], 4),
        maximum=round(ordered[-1], 4),
        minimum=round(ordered[0], 4),
    )


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    index = min(len(ordered) - 1, max(0, ceil(fraction * len(ordered)) - 1))
    return float(ordered[index])


def _win_system_times() -> tuple[int, int, int] | None:
    if os.name != "nt":
        return None
    idle_ft = wintypes.FILETIME()
    kernel_ft = wintypes.FILETIME()
    user_ft = wintypes.FILETIME()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ok = kernel.GetSystemTimes(
        ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)
    )
    if not ok:
        return None
    return (
        (idle_ft.dwHighDateTime << 32) | idle_ft.dwLowDateTime,
        (kernel_ft.dwHighDateTime << 32) | kernel_ft.dwLowDateTime,
        (user_ft.dwHighDateTime << 32) | user_ft.dwLowDateTime,
    )


class _ProcessEntry32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _ProcessMemoryCountersEx(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def _win_ollama_tree_memory() -> tuple[int, int, int, tuple[int, ...]]:
    """Return (working_set_mib, peak_ws_mib, commit_mib, sorted_pids) for Ollama/llama tree."""
    if os.name != "nt":
        return (0, 0, 0, ())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = kernel.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid_handle = ctypes.c_void_p(-1).value
    if snap == invalid_handle or not snap:
        return (0, 0, 0, ())
    processes: list[tuple[int, int, str]] = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
        if kernel.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                processes.append(
                    (
                        int(entry.th32ProcessID),
                        int(entry.th32ParentProcessID),
                        str(entry.szExeFile),
                    )
                )
                if not kernel.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel.CloseHandle(snap)

    matched = {
        pid
        for pid, _, exe in processes
        if exe.lower().startswith(("ollama.exe", "ollama_llama_server", "llama"))
    }
    if not matched:
        return (0, 0, 0, ())
    changed = True
    while changed:
        changed = False
        for pid, ppid, _ in processes:
            if ppid in matched and pid not in matched:
                matched.add(pid)
                changed = True

    ws_total = 0
    peak_ws_total = 0
    commit_total = 0
    active_pids: list[int] = []
    for pid in sorted(matched):
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            pmc = _ProcessMemoryCountersEx()
            pmc.cb = ctypes.sizeof(_ProcessMemoryCountersEx)
            if kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                ws_total += int(pmc.WorkingSetSize)
                peak_ws_total += int(pmc.PeakWorkingSetSize)
                commit_total += int(pmc.PrivateUsage)
                active_pids.append(pid)
        finally:
            kernel.CloseHandle(handle)
    mib = 1024 * 1024
    return (
        int(round(ws_total / mib)),
        int(round(peak_ws_total / mib)),
        int(round(commit_total / mib)),
        tuple(active_pids),
    )


class _WindowsResourceSampler:
    """Continuous background sampler for system CPU, live free RAM, and Ollama process tree."""

    def __init__(self, *, interval_ms: int = 200) -> None:
        self._interval_sec = max(0.05, interval_ms / 1000.0)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._prev_times: tuple[int, int, int] | None = None
        self._cpu_samples: list[float] = []
        self._ws_samples: list[int] = []
        self._peak_ws_samples: list[int] = []
        self._commit_samples: list[int] = []
        self._free_ram_samples: list[int] = []
        self._pids: set[int] = set()

    def _tick(self) -> None:
        times = _win_system_times()
        if times is not None:
            if self._prev_times is not None:
                i0, k0, u0 = self._prev_times
                i1, k1, u1 = times
                total = (k1 - k0) + (u1 - u0)
                idle = i1 - i0
                if total > 0:
                    cpu = max(0.0, min(100.0, (100.0 * (total - idle)) / total))
                    self._cpu_samples.append(cpu)
            self._prev_times = times
        _, free_mib = _win_memory_mib()
        self._free_ram_samples.append(free_mib)
        ws, peak_ws, commit, pids = _win_ollama_tree_memory()
        self._ws_samples.append(ws)
        self._peak_ws_samples.append(peak_ws)
        self._commit_samples.append(commit)
        self._pids.update(pids)

    def _run(self) -> None:
        while not self._stop.wait(self._interval_sec):
            self._tick()

    def __enter__(self) -> _WindowsResourceSampler:
        self._tick()
        self._thread = threading.Thread(target=self._run, name="hw01-resource-sampler", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.stop()

    def stop(self) -> ResourceSample:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._tick()
        return self.snapshot()

    def snapshot(self) -> ResourceSample:
        ordered_cpu = sorted(self._cpu_samples)
        cpu_max = round(max(ordered_cpu), 2) if ordered_cpu else 0.0
        cpu_p95 = round(_percentile(ordered_cpu, 0.95), 2) if ordered_cpu else None
        return ResourceSample(
            peak_ram_mib=max(self._ws_samples, default=0),
            cpu_percent=cpu_max,
            gpu_percent=None,
            commit_ram_mib=max(self._commit_samples, default=0),
            peak_working_set_mib=max(self._peak_ws_samples, default=0),
            system_free_ram_mib=min(self._free_ram_samples) if self._free_ram_samples else None,
            cpu_p95_percent=cpu_p95,
            sample_count=len(self._ws_samples),
            runner_pids=tuple(sorted(self._pids)),
        )


def _foreground_work_unit_ms() -> float:
    """Run one deterministic CPU/validation unit simulating foreground UI responsiveness."""
    payload = b"ai-assistant-hw01-foreground-probe-unit" * 32
    t0 = time.perf_counter()
    digest = payload
    for _ in range(2048):
        digest = hashlib.sha256(digest).digest()
    for _ in range(200):
        SafeMetadata.model_validate({"status": "ok"})
    _ = digest
    return max(0.01, (time.perf_counter() - t0) * 1000.0)


def _measure_direct_skill_baseline() -> tuple[float, bool]:
    """Execute the deterministic direct-skill routing + validation path without model inference."""
    t0 = time.perf_counter()
    request = ModelRequest(
        owner="local_owner",
        subject=uuid4(),
        purpose="conversation",
        messages=(),
    )
    proposal = ToolProposal(call_id="hw01-direct-1", name="system_health", arguments={})
    routed = route(request, exact_skills=(proposal,))
    if routed.kind != "skill" or routed.skill is None:
        return (round(max(0.0001, time.perf_counter() - t0), 6), False)
    try:
        tool = PHASE_ONE.resolve(routed.skill.name, "1")
        parsed_args = tool.parse(routed.skill.arguments)
        output = tool.output.model_validate({"status": "ok"})
        ok = parsed_args == {} and isinstance(output, SafeMetadata) and output.status == "ok"
    except Denied:
        ok = False
    return (round(max(0.0001, time.perf_counter() - t0), 6), ok)


def _system_health_ollama_tool() -> list[dict[str, object]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "system_health",
                "description": (
                    "Return local system health status metadata. Takes empty arguments {}."
                ),
                "parameters": Empty.model_json_schema(),
            },
        }
    ]


def _score_workload_response(
    workload: BenchmarkWorkload, text: str, tool_calls: Sequence[dict[str, object]]
) -> tuple[bool | None, bool | None]:
    """Score response accuracy and strict structured tool arguments."""
    low = text.lower()
    if workload.kind == "conversation_short":
        has_wal = "wal" in low or "write-ahead" in low or "write ahead" in low
        has_concept = any(
            kw in low
            for kw in (
                "concurren",
                "reader",
                "writer",
                "read",
                "write",
                "lock",
                "checkpoint",
                "journal",
                "transaction",
                "rollback",
                "atomic",
                "append",
            )
        )
        return (bool(text and has_wal and has_concept), None)

    if workload.kind == "conversation_long_context":
        has_sqlite = "sqlite" in low or "local-first" in low or "local first" in low
        has_policy = (
            "default-deny" in low or "default deny" in low or "policy" in low or "approval" in low
        )
        has_budget = "27" in low or "budget" in low or "ceiling" in low
        return (bool(text and has_sqlite and has_policy and has_budget), None)

    if workload.kind == "multilingual":
        has_english = (
            ("local" in low or "device" in low)
            and ("privacy" in low or "confidentiality" in low)
            and ("device" in low or "stays" in low or "remains" in low)
        )
        return (bool(text and has_english), None)

    if workload.kind == "tool_positive":
        if len(tool_calls) != 1:
            return (False, False)
        fn = tool_calls[0].get("function")
        expected_name = workload.expected_tool_name or "system_health"
        if not isinstance(fn, dict) or fn.get("name") != expected_name:
            return (False, False)
        raw_args = fn.get("arguments", {})
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args) if raw_args.strip() else {}
            except ValueError:
                return (False, False)
        if not isinstance(raw_args, dict):
            return (False, False)
        try:
            tool = PHASE_ONE.resolve("system_health", "1")
            tool.parse(raw_args)
        except Denied:
            return (False, False)
        return (True, True)

    if workload.kind == "tool_negative":
        no_tool = (
            len(tool_calls) == 0
            and "{" not in text
            and "<tool_call>" not in low
            and "system_health" not in low
        )
        has_answer = "4" in text
        return (bool(no_tool and has_answer), no_tool)

    return (bool(text), None)


class HwBenchmarkRunner:
    """Reproducible HW-01 benchmark runner failing closed on unverified environments."""

    def __init__(
        self,
        driver: BenchmarkDriver,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        ram_cap_mib: int = 8192,
    ) -> None:
        self._driver = driver
        self._clock = clock
        self._ram_cap_mib = ram_cap_mib

    def run(
        self,
        *,
        candidate: CandidateHardwareConfig,
        local_profile: LocalProfile,
        host: HostProfile,
        run_mode: Literal[
            "synthetic_fixture",
            "calibration_offline_ollama",
            "live_offline_ollama",
            "live_offline_direct",
        ],
        local_net_01_passed: bool,
        local_net_02_passed: bool,
        thresholds: HwThresholds | None = None,
        workloads: Sequence[BenchmarkWorkload] | None = None,
        foreground_slowdown_ratio: float = 1.0,
        cpu_sample_interval_ms: int = 200,
        allow_blocked_security: bool = False,
    ) -> HwBenchmarkReport:
        validate_local_model_tag(candidate.model)
        if candidate.model != local_profile.model:
            raise GatewayError("LOCAL_MODEL_DENIED")
        if run_mode in {"calibration_offline_ollama", "live_offline_ollama"}:
            if not host.ollama_installed:
                raise GatewayError("HW01_PREREQUISITE_MISSING")
            if not allow_blocked_security and (not local_net_01_passed or not local_net_02_passed):
                raise GatewayError("HW01_PREREQUISITE_MISSING")
        if run_mode == "live_offline_ollama" and (
            thresholds is None or not thresholds.owner_approved
        ):
            raise GatewayError("HW01_PREREQUISITE_MISSING")

        if hasattr(self._driver, "prepare_run"):
            self._driver.prepare_run(candidate, cpu_sample_interval_ms=cpu_sample_interval_ms)

        active_workloads = tuple(workloads) if workloads is not None else canonical_workloads()
        load_times: list[float] = []
        peak_ram = 0
        peak_ws = 0
        peak_commit = 0
        max_cpu = 0.0
        cpu_p95_values: list[float] = []
        free_ram_values: list[int] = []
        total_resource_samples = 0
        seen_runner_pids: set[int] = set()
        gpu_samples: list[float] = []
        total_timeouts = 0
        total_failures = 0
        total_cancelled = 0
        total_exhausted = 0
        legacy_english_checks: list[bool] = []
        english_checks: list[bool] = []
        multilingual_checks: list[bool] = []
        tool_checks: list[bool] = []
        summaries: list[WorkloadSummary] = []
        cancel_aborts: list[float] = []
        cancel_quiesce_times: list[float] = []
        cancel_quiesced_count = 0
        cancel_post_probe_ok = 0

        for workload in active_workloads:
            cold_ttfts: list[float] = []
            warm_ttfts: list[float] = []
            prompt_rates: list[float] = []
            prompt_rates_cold: list[float] = []
            decode_rates: list[float] = []
            latencies: list[float] = []
            w_failures = 0
            w_timeouts = 0
            w_cancelled = 0
            w_exhausted = 0
            w_acc: list[bool] = []
            w_tools: list[bool] = []

            for is_warm, repeats in ((False, workload.cold_runs), (True, workload.warm_runs)):
                for _ in range(repeats):
                    if (
                        workload.expect_inference
                        and not is_warm
                        and run_mode != "live_offline_direct"
                    ):
                        load_sec = self._driver.load_model(candidate, cold=True)
                        load_times.append(load_sec)
                    outcome = self._driver.run_inference(candidate, workload, warm=is_warm)
                    if workload.cancel_after_first_token and outcome.status in {"ok", "cancelled"}:
                        if not self._driver.cancel(candidate):
                            outcome = outcome.model_copy(update={"status": "error"})
                        else:
                            cancel_aborts.append(outcome.total_seconds)
                            if outcome.cancel_quiesced is True:
                                cancel_quiesced_count += 1
                            if outcome.cancel_quiescence_seconds is not None:
                                cancel_quiesce_times.append(outcome.cancel_quiescence_seconds)
                            if outcome.post_cancel_probe_ok is True:
                                cancel_post_probe_ok += 1
                    if (
                        run_mode == "live_offline_direct"
                        and workload.expect_inference
                        and not is_warm
                        and outcome.status == "ok"
                    ):
                        load_times.append(outcome.model_load_seconds)
                    sample = self._driver.sample_resources()
                    obs_ram = max(outcome.peak_ram_mib, sample.peak_ram_mib)
                    obs_ws = max(outcome.peak_working_set_mib, sample.peak_working_set_mib, obs_ram)
                    obs_commit = max(outcome.commit_ram_mib, sample.commit_ram_mib)
                    obs_cpu = max(outcome.cpu_percent, sample.cpu_percent)
                    peak_ram = max(peak_ram, obs_ram)
                    peak_ws = max(peak_ws, obs_ws)
                    peak_commit = max(peak_commit, obs_commit)
                    max_cpu = max(max_cpu, obs_cpu)
                    for p95_val in (outcome.cpu_p95_percent, sample.cpu_p95_percent):
                        if p95_val is not None:
                            cpu_p95_values.append(p95_val)
                    for free_val in (outcome.min_free_ram_mib, sample.system_free_ram_mib):
                        if free_val is not None:
                            free_ram_values.append(free_val)
                    total_resource_samples += max(
                        outcome.resource_sample_count, sample.sample_count
                    )
                    seen_runner_pids.update(outcome.runner_pids)
                    seen_runner_pids.update(sample.runner_pids)
                    if obs_ram > self._ram_cap_mib and outcome.status == "ok":
                        outcome = outcome.model_copy(update={"status": "resource_exhausted"})
                    for gpu_val in (outcome.gpu_percent, sample.gpu_percent):
                        if gpu_val is not None:
                            gpu_samples.append(gpu_val)

                    if outcome.status == "timeout":
                        w_timeouts += 1
                        w_failures += 1
                        total_timeouts += 1
                        total_failures += 1
                        continue
                    if outcome.status == "resource_exhausted":
                        w_exhausted += 1
                        w_failures += 1
                        total_exhausted += 1
                        total_failures += 1
                        continue
                    if outcome.status == "error":
                        w_failures += 1
                        total_failures += 1
                        continue
                    if outcome.status == "cancelled":
                        w_cancelled += 1

                    latencies.append(outcome.total_seconds)
                    if workload.expect_inference:
                        if is_warm:
                            warm_ttfts.append(outcome.ttft_seconds)
                        else:
                            cold_ttfts.append(outcome.ttft_seconds)
                        if outcome.prompt_eval_seconds > 0 and outcome.prompt_tokens > 0:
                            rate = outcome.prompt_tokens / outcome.prompt_eval_seconds
                            prompt_rates.append(rate)
                            if not is_warm:
                                prompt_rates_cold.append(rate)
                        if outcome.decode_seconds > 0 and outcome.output_tokens > 0:
                            decode_rates.append(outcome.output_tokens / outcome.decode_seconds)
                    if outcome.accuracy_pass is not None:
                        w_acc.append(outcome.accuracy_pass)
                        if workload.language == "en":
                            legacy_english_checks.append(outcome.accuracy_pass)
                            if (
                                run_mode != "live_offline_direct"
                                or workload.kind != "tool_positive"
                            ):
                                english_checks.append(outcome.accuracy_pass)
                        else:
                            multilingual_checks.append(outcome.accuracy_pass)
                    if outcome.tool_valid is not None:
                        w_tools.append(outcome.tool_valid)
                        tool_checks.append(outcome.tool_valid)

            summaries.append(
                WorkloadSummary(
                    kind=workload.kind,
                    cold_runs_executed=workload.cold_runs,
                    warm_runs_executed=workload.warm_runs,
                    failures=w_failures,
                    timeouts=w_timeouts,
                    cancelled=w_cancelled,
                    resource_exhausted=w_exhausted,
                    ttft_cold_seconds=summarize_samples(cold_ttfts),
                    ttft_warm_seconds=summarize_samples(warm_ttfts),
                    prompt_tokens_per_sec=summarize_samples(prompt_rates),
                    prompt_tokens_per_sec_cold=summarize_samples(prompt_rates_cold),
                    decode_tokens_per_sec=summarize_samples(decode_rates),
                    total_latency_seconds=summarize_samples(latencies),
                    accuracy_rate=(round(sum(w_acc) / len(w_acc), 4) if w_acc else None),
                    tool_validity_rate=(round(sum(w_tools) / len(w_tools), 4) if w_tools else None),
                )
            )
            total_cancelled += w_cancelled

        driver_extras: dict[str, object] = {}
        if hasattr(self._driver, "finalize_run"):
            driver_extras = self._driver.finalize_run(candidate)

        fg_probe = driver_extras.get("foreground_probe")
        measured_fg_ratio = (
            fg_probe.slowdown_ratio
            if isinstance(fg_probe, ForegroundProbeSummary)
            else foreground_slowdown_ratio
        )
        unload_verifs = driver_extras.get("unload_verifications")
        disk_acct = driver_extras.get("disk_accounting")
        evidence = driver_extras.get("collector_evidence")

        cancel_summary = None
        if cancel_aborts:
            cancel_summary = CancellationSummary(
                probe_count=len(cancel_aborts),
                quiesced_count=cancel_quiesced_count,
                post_cancel_probe_ok_count=cancel_post_probe_ok,
                abort_seconds=summarize_samples(cancel_aborts),
                quiescence_seconds=summarize_samples(cancel_quiesce_times),
            )

        limitations: list[str] = [
            "OS filesystem cache behavior cannot be fully isolated across cold-start runs "
            "within one boot session."
        ]
        if run_mode == "synthetic_fixture":
            limitations.append(
                "Executed against synthetic offline fixture driver because Ollama provisioning "
                "is not authorized; results do NOT qualify real hardware throughput."
            )
        if allow_blocked_security and (not local_net_01_passed or not local_net_02_passed):
            limitations.append(
                "Executed hardware characterization with blocked OS-level LOCAL-NET security gate; "
                "verdict cannot pass until OS network isolation is verified."
            )

        min_free_headroom = (
            min(free_ram_values) if free_ram_values else max(0, host.ram_free_mib - peak_ram)
        )
        cpu_p95 = round(max(cpu_p95_values), 2) if cpu_p95_values else None
        report = HwBenchmarkReport(
            run_mode=run_mode,
            host=host,
            candidate=candidate,
            local_net_01_passed=local_net_01_passed,
            local_net_02_passed=local_net_02_passed,
            model_load_seconds=summarize_samples(load_times),
            workloads=tuple(summaries),
            peak_ram_mib=peak_ram,
            min_observed_free_ram_mib=min_free_headroom,
            max_cpu_percent=round(max_cpu, 2),
            cpu_sample_interval_ms=cpu_sample_interval_ms,
            gpu_percent=(round(max(gpu_samples), 2) if gpu_samples else None),
            timeout_count=total_timeouts,
            failure_count=total_failures,
            cancelled_count=total_cancelled,
            resource_exhausted_count=total_exhausted,
            english_accuracy=(
                round(sum(english_checks) / len(english_checks), 4) if english_checks else 1.0
            ),
            multilingual_accuracy=(
                round(sum(multilingual_checks) / len(multilingual_checks), 4)
                if multilingual_checks
                else 1.0
            ),
            tool_validity=(round(sum(tool_checks) / len(tool_checks), 4) if tool_checks else 1.0),
            foreground_slowdown_ratio=measured_fg_ratio,
            limitations=tuple(limitations),
            captured_at=self._clock().astimezone(UTC),
            peak_commit_ram_mib=peak_commit,
            peak_working_set_mib=peak_ws,
            cpu_p95_percent=cpu_p95,
            resource_sample_count=total_resource_samples,
            runner_pids=tuple(sorted(seen_runner_pids)),
            legacy_english_accuracy=(
                sum(legacy_english_checks) / len(legacy_english_checks)
                if legacy_english_checks
                else None
            ),
            unsupported_workloads=(
                tuple(w for w in summaries if w.kind == "tool_positive")
                if run_mode == "live_offline_direct"
                else ()
            ),
            direct_contract=(
                DirectQualificationEvidence.model_validate(driver_extras["direct_contract"])
                if "direct_contract" in driver_extras
                else None
            ),
            foreground_probe=fg_probe if isinstance(fg_probe, ForegroundProbeSummary) else None,
            cancellation_quiescence=cancel_summary,
            unload_verifications=(
                tuple(unload_verifs) if isinstance(unload_verifs, (list, tuple)) else ()
            ),
            disk_accounting=disk_acct if isinstance(disk_acct, DiskAccounting) else None,
            collector_evidence=evidence if isinstance(evidence, CollectorEvidence) else None,
        )
        if contains_credential(report.model_dump_json()):
            raise GatewayError("RESPONSE_REDACTED")
        return report


def _evaluate_hardware_checks(
    report: HwBenchmarkReport, thresholds: HwThresholds
) -> tuple[list[str], list[ThresholdCheckResult]]:
    failures: list[str] = []
    checks: list[ThresholdCheckResult] = []

    def add_check(
        name: str,
        source: Literal[
            "section_6_2_frozen", "supplementary_draft", "security_gate", "evidence_gate"
        ],
        limit_str: str,
        observed_str: str,
        passed: bool,
        fail_msg: str,
    ) -> None:
        checks.append(
            ThresholdCheckResult(
                name=name, source=source, limit=limit_str, observed=observed_str, passed=passed
            )
        )
        if not passed:
            failures.append(fail_msg)

    evidence_ok = "ACCEPTANCE_EVIDENCE_INCOMPLETE" not in report.limitations and (
        report.collector_evidence is None or report.collector_evidence.complete()
    )
    add_check(
        "collector_evidence_complete",
        "evidence_gate",
        "all_true",
        "complete" if evidence_ok else "incomplete",
        evidence_ok,
        "Driver lacks measured foreground slowdown, direct-skill baseline, "
        "continuous resource sampling, and strict answer/tool-argument scoring.",
    )

    required = {w.kind for w in canonical_workloads()}
    cov_ok = {w.kind for w in report.workloads} == required and len(report.workloads) == len(
        required
    )
    add_check(
        "canonical_workload_coverage",
        "section_6_2_frozen",
        f"{len(required)} workloads",
        f"{len(report.workloads)} workloads",
        cov_ok,
        "Canonical workload coverage is incomplete.",
    )
    reps_ok = all(
        w.cold_runs_executed >= 5 and w.warm_runs_executed >= 20 for w in report.workloads
    )
    add_check(
        "canonical_repetition_counts",
        "section_6_2_frozen",
        "cold>=5, warm>=20",
        "ok" if reps_ok else "insufficient",
        reps_ok,
        "Acceptance requires at least five cold and twenty warm runs per workload.",
    )

    load_p95 = report.model_load_seconds.p95
    if load_p95 is None:
        add_check(
            "model_load_p95_seconds",
            "section_6_2_frozen",
            f"<= {thresholds.max_model_load_seconds}",
            "missing",
            False,
            "Model load measurements are missing.",
        )
    else:
        add_check(
            "model_load_p95_seconds",
            "section_6_2_frozen",
            f"<= {thresholds.max_model_load_seconds}",
            f"{load_p95}",
            load_p95 <= thresholds.max_model_load_seconds,
            "Model load p95 latency exceeded owner threshold.",
        )

    for workload in report.workloads:
        is_short = workload.kind == "conversation_short"
        is_long = workload.kind == "conversation_long_context"
        limit = thresholds.max_ttft_cold_seconds
        src: Literal["section_6_2_frozen", "supplementary_draft"] = "supplementary_draft"
        if is_short and thresholds.max_short_cold_ttft_p95_seconds is not None:
            limit = thresholds.max_short_cold_ttft_p95_seconds
            src = "section_6_2_frozen"
        elif is_long and thresholds.max_long_cold_ttft_p95_seconds is not None:
            limit = thresholds.max_long_cold_ttft_p95_seconds
            src = "section_6_2_frozen"
        obs = workload.ttft_cold_seconds.p95
        if obs is not None:
            add_check(
                f"ttft_cold_p95_{workload.kind}",
                src,
                f"<= {limit}",
                f"{obs}",
                obs <= limit,
                f"Cold TTFT p95 exceeded owner threshold for {workload.kind}.",
            )
        elif workload.kind != "direct_skill_baseline":
            add_check(
                f"ttft_cold_p95_{workload.kind}",
                src,
                f"<= {limit}",
                "missing",
                False,
                f"TTFT measurements missing for {workload.kind}.",
            )

    for workload in report.workloads:
        if workload.kind == "direct_skill_baseline":
            continue
        is_short = workload.kind == "conversation_short"
        limit = thresholds.max_ttft_warm_seconds
        w_src: Literal["section_6_2_frozen", "supplementary_draft"] = "supplementary_draft"
        if is_short and thresholds.max_short_warm_ttft_p95_seconds is not None:
            limit = thresholds.max_short_warm_ttft_p95_seconds
            w_src = "section_6_2_frozen"
        obs = workload.ttft_warm_seconds.p95
        if obs is not None:
            add_check(
                f"ttft_warm_p95_{workload.kind}",
                w_src,
                f"<= {limit}",
                f"{obs}",
                obs <= limit,
                f"Warm TTFT p95 exceeded owner threshold for {workload.kind}.",
            )
        else:
            add_check(
                f"ttft_warm_p95_{workload.kind}",
                w_src,
                f"<= {limit}",
                "missing",
                False,
                f"TTFT measurements missing for {workload.kind}.",
            )

    cold_prompt_medians = [
        w.prompt_tokens_per_sec_cold.median
        for w in report.workloads
        if w.prompt_tokens_per_sec_cold is not None
        and w.prompt_tokens_per_sec_cold.median is not None
    ]
    prompt_medians = cold_prompt_medians or [
        w.prompt_tokens_per_sec.median
        for w in report.workloads
        if w.prompt_tokens_per_sec.median is not None
    ]
    if prompt_medians:
        min_prompt = min(prompt_medians)
        add_check(
            "min_cold_prompt_tokens_per_sec",
            "supplementary_draft",
            f">= {thresholds.min_prompt_tokens_per_sec}",
            f"{round(min_prompt, 4)}",
            min_prompt >= thresholds.min_prompt_tokens_per_sec,
            "Prompt processing speed below owner threshold.",
        )

    decode_mins = [
        w.decode_tokens_per_sec.minimum
        for w in report.workloads
        if w.decode_tokens_per_sec.minimum is not None
    ]
    if decode_mins:
        min_decode = min(decode_mins)
        add_check(
            "min_decode_tokens_per_sec",
            "section_6_2_frozen",
            f">= {thresholds.min_decode_tokens_per_sec}",
            f"{round(min_decode, 4)}",
            min_decode >= thresholds.min_decode_tokens_per_sec,
            "Decode generation speed below owner threshold.",
        )

    add_check(
        "peak_ram_mib",
        "section_6_2_frozen",
        f"<= {thresholds.max_peak_ram_mib}",
        f"{report.peak_ram_mib}",
        report.peak_ram_mib <= thresholds.max_peak_ram_mib,
        "Peak RAM exceeded owner threshold.",
    )
    add_check(
        "min_observed_free_ram_mib",
        "section_6_2_frozen",
        f">= {thresholds.min_free_ram_headroom_mib}",
        f"{report.min_observed_free_ram_mib}",
        report.min_observed_free_ram_mib >= thresholds.min_free_ram_headroom_mib,
        "Free RAM headroom dropped below owner threshold.",
    )
    cpu_obs = (
        f"max={report.max_cpu_percent}% (p95={report.cpu_p95_percent}%)"
        if report.cpu_p95_percent is not None
        else f"max={report.max_cpu_percent}%"
    )
    add_check(
        "max_cpu_percent",
        "supplementary_draft",
        f"<= {thresholds.max_cpu_percent}%",
        cpu_obs,
        report.max_cpu_percent <= thresholds.max_cpu_percent,
        "CPU utilization exceeded owner threshold.",
    )
    no_timeout_or_exhaust = (
        report.timeout_count <= thresholds.max_timeout_count
        and report.resource_exhausted_count == 0
    )
    add_check(
        "timeout_and_exhaustion",
        "section_6_2_frozen",
        f"timeouts<={thresholds.max_timeout_count}, exhausted=0",
        f"timeouts={report.timeout_count}, exhausted={report.resource_exhausted_count}",
        no_timeout_or_exhaust,
        "Timeout or resource exhaustion exceeded owner threshold.",
    )
    total_runs = sum(w.cold_runs_executed + w.warm_runs_executed for w in report.workloads)
    failure_rate = (report.failure_count / total_runs) if total_runs > 0 else 1.0
    add_check(
        "failure_rate",
        "section_6_2_frozen",
        f"<= {thresholds.max_failure_rate}",
        f"{round(failure_rate, 4)}",
        failure_rate <= thresholds.max_failure_rate,
        "Failure rate exceeded owner threshold.",
    )
    add_check(
        "english_accuracy",
        "section_6_2_frozen",
        f">= {thresholds.min_english_accuracy}",
        f"{report.english_accuracy}",
        report.english_accuracy >= thresholds.min_english_accuracy,
        "English accuracy below owner threshold.",
    )
    add_check(
        "multilingual_accuracy",
        "section_6_2_frozen",
        f">= {thresholds.min_multilingual_accuracy}",
        f"{report.multilingual_accuracy}",
        report.multilingual_accuracy >= thresholds.min_multilingual_accuracy,
        "Multilingual accuracy below owner threshold.",
    )
    add_check(
        "tool_validity",
        "section_6_2_frozen",
        f">= {thresholds.min_tool_validity}",
        f"{report.tool_validity}",
        report.tool_validity >= thresholds.min_tool_validity,
        "Tool validity below owner threshold.",
    )
    add_check(
        "foreground_slowdown_ratio",
        "supplementary_draft",
        f"<= {thresholds.max_foreground_slowdown_ratio}",
        f"{report.foreground_slowdown_ratio}",
        report.foreground_slowdown_ratio <= thresholds.max_foreground_slowdown_ratio,
        "Foreground responsiveness slowdown exceeded owner threshold.",
    )
    return failures, checks


def evaluate_hw01(
    report: HwBenchmarkReport,
    thresholds: HwThresholds | None,
    *,
    now: datetime | None = None,
) -> HwVerdict:
    """Evaluate HW-01 fail-closed: synthetic runs, missing checks, or blocked nets never pass."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
    sec_reasons: list[str] = []

    if report.run_mode != "live_offline_direct" and not report.host.ollama_installed:
        sec_reasons.append("Ollama is not installed (provisioning not authorized).")
    if not report.local_net_01_passed:
        sec_reasons.append("LOCAL-NET-01 has not passed for the runtime boundary.")
    if not report.local_net_02_passed:
        sec_reasons.append("LOCAL-NET-02 has not passed for the runtime boundary.")

    if report.run_mode == "calibration_offline_ollama":
        if sec_reasons:
            return HwVerdict(status="BLOCKED", reasons=tuple(sec_reasons), evaluated_at=stamp)
        return HwVerdict(
            status="NOT_VERIFIED",
            reasons=(
                "Calibration measurements collected on live Ollama; "
                "owner-approved frozen HW-01 thresholds are missing.",
            ),
            evaluated_at=stamp,
        )

    if report.run_mode not in {"live_offline_ollama", "live_offline_direct"}:
        if sec_reasons:
            return HwVerdict(status="BLOCKED", reasons=tuple(sec_reasons), evaluated_at=stamp)
        return HwVerdict(
            status="NOT_RUN",
            reasons=(
                "Only synthetic fixture mode ran; real live offline Ollama benchmark not run.",
            ),
            evaluated_at=stamp,
        )

    if (
        thresholds is None
        or not thresholds.owner_approved
        or not thresholds.approval_ref
        or thresholds.frozen_at is None
    ):
        if sec_reasons:
            return HwVerdict(status="BLOCKED", reasons=tuple(sec_reasons), evaluated_at=stamp)
        return HwVerdict(
            status="NOT_VERIFIED",
            reasons=("Owner-approved frozen HW-01 thresholds are missing.",),
            evaluated_at=stamp,
        )

    hw_failures, checks = _evaluate_hardware_checks(report, thresholds)
    if report.run_mode == "live_offline_direct":
        from ai_assistant.llm.direct_qualification import validate_direct_contract

        contract_errors = validate_direct_contract(report, thresholds)
        hw_failures.extend(contract_errors)
    checks.extend(
        (
            ThresholdCheckResult(
                name="local_net_01_passed",
                source="security_gate",
                limit="True",
                observed=str(report.local_net_01_passed),
                passed=report.local_net_01_passed,
            ),
            ThresholdCheckResult(
                name="local_net_02_passed",
                source="security_gate",
                limit="True",
                observed=str(report.local_net_02_passed),
                passed=report.local_net_02_passed,
            ),
        )
    )
    hw_status: HwVerdictStatus = "FAIL" if hw_failures else "PASS"
    if sec_reasons:
        return HwVerdict(
            status="BLOCKED",
            reasons=tuple([*sec_reasons, *hw_failures]),
            evaluated_at=stamp,
            hardware_status=hw_status,
            checks=tuple(checks),
        )
    if hw_failures:
        return HwVerdict(
            status="FAIL",
            reasons=tuple(hw_failures),
            evaluated_at=stamp,
            hardware_status="FAIL",
            checks=tuple(checks),
        )
    return HwVerdict(
        status="PASS",
        reasons=("All HW-01 thresholds met under verified LOCAL-NET-01/02.",),
        evaluated_at=stamp,
        hardware_status="PASS",
        checks=tuple(checks),
    )


class LiveOllamaBenchmarkDriver:
    """Real loopback-only Ollama HW-01 driver (zero proxies, zero redirects, zero cloud)."""

    def __init__(self, endpoint: str = "http://127.0.0.1:11434") -> None:
        if endpoint != "http://127.0.0.1:11434":
            raise GatewayError("LOCAL_ENDPOINT_DENIED")
        self._endpoint = endpoint
        self._client = httpx.Client(
            base_url=endpoint,
            proxy=None,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(120.0, connect=5.0),
        )
        self.ps_snapshots: list[dict[str, object]] = []
        self.unload_verifications: list[UnloadVerification] = []
        self._cpu_sample_interval_ms = 200
        self._cold_run_counter = 0
        self._last_sample = ResourceSample(peak_ram_mib=0, cpu_percent=0.0, gpu_percent=None)
        self._load_sample: ResourceSample | None = None
        self._idle_fg_samples_ms: list[float] = []
        self._active_fg_samples_ms: list[float] = []
        self._continuous_sampling_used = False
        self._real_free_ram_used = False
        self._direct_skill_measured = False
        self._strict_tool_used = False
        self._cancel_quiesce_checked = False
        self._cold_uncached_used = False
        self._models_root = Path(os.environ.get("USERPROFILE", "")) / ".ollama" / "models"
        self._disk_free_before_mib = 0

    def close(self) -> None:
        self._client.close()

    def _directory_bytes(self, root: Path) -> int:
        if not root.exists():
            return 0
        total = 0
        for item in root.rglob("*"):
            if item.is_file():
                try:
                    total += item.stat().st_size
                except OSError:
                    pass
        return total

    def prepare_run(
        self, candidate: CandidateHardwareConfig, *, cpu_sample_interval_ms: int = 200
    ) -> None:
        self._cpu_sample_interval_ms = cpu_sample_interval_ms
        self._cold_run_counter = 0
        self.unload_verifications.clear()
        self.unload_model(candidate.model)
        self._disk_free_before_mib = self._model_volume_free_mib()
        self._idle_fg_samples_ms = [_foreground_work_unit_ms() for _ in range(30)]
        self._active_fg_samples_ms = []

    def query_ps(self) -> dict[str, object]:
        resp = self._client.get("/api/ps", timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    def unload_model(self, model: str) -> UnloadVerification:
        validate_local_model_tag(model)
        _, _, _, pids_before = _win_ollama_tree_memory()
        t0 = time.perf_counter()
        self._client.post(
            "/api/generate",
            json={"model": model, "prompt": "", "stream": False, "keep_alive": 0},
        )
        unloaded = False
        remaining = 0
        while time.perf_counter() - t0 < 15.0:
            ps = self.query_ps()
            models = ps.get("models")
            names = (
                [
                    str(item.get("name") or item.get("model") or "")
                    for item in models
                    if isinstance(item, dict)
                ]
                if isinstance(models, list)
                else []
            )
            remaining = len(names)
            if model not in names:
                unloaded = True
                break
            time.sleep(0.1)
        _, _, _, pids_after = _win_ollama_tree_memory()
        verif = UnloadVerification(
            model=model,
            unloaded=unloaded,
            elapsed_seconds=round(max(0.001, time.perf_counter() - t0), 4),
            runner_pids_before=pids_before,
            runner_pids_after=pids_after,
            ps_models_remaining=remaining,
        )
        self.unload_verifications.append(verif)
        return verif

    def load_model(self, candidate: CandidateHardwareConfig, *, cold: bool) -> float:
        validate_local_model_tag(candidate.model)
        if cold:
            self.unload_model(candidate.model)
        with _WindowsResourceSampler(interval_ms=self._cpu_sample_interval_ms) as sampler:
            t0 = time.perf_counter()
            resp = self._client.post(
                "/api/generate",
                json={
                    "model": candidate.model,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": "5m",
                    "options": {
                        "num_ctx": candidate.context_tokens,
                        "num_thread": candidate.cpu_threads,
                    },
                },
                timeout=120.0,
            )
            elapsed = max(0.001, time.perf_counter() - t0)
            resp.raise_for_status()
        sample = sampler.stop()
        self._load_sample = sample
        self._merge_resource_flags(sample)
        ps_info = self.query_ps()
        if ps_info:
            self.ps_snapshots.append(ps_info)
        return round(elapsed, 4)

    def _merge_resource_flags(self, sample: ResourceSample) -> None:
        self._last_sample = sample
        if sample.sample_count > 0:
            self._continuous_sampling_used = True
        if sample.system_free_ram_mib is not None:
            self._real_free_ram_used = True

    def run_inference(
        self, candidate: CandidateHardwareConfig, workload: BenchmarkWorkload, *, warm: bool
    ) -> SingleRunOutput:
        if not workload.expect_inference:
            elapsed, ok = _measure_direct_skill_baseline()
            self._direct_skill_measured = True
            sample = self.sample_resources()
            return SingleRunOutput(
                status="ok",
                total_seconds=elapsed,
                accuracy_pass=ok,
                peak_ram_mib=sample.peak_ram_mib,
                cpu_percent=sample.cpu_percent,
                commit_ram_mib=sample.commit_ram_mib,
                peak_working_set_mib=sample.peak_working_set_mib,
                min_free_ram_mib=sample.system_free_ram_mib,
                cpu_p95_percent=sample.cpu_p95_percent,
                resource_sample_count=sample.sample_count,
                runner_pids=sample.runner_pids,
            )

        validate_local_model_tag(candidate.model)
        prompt_text = workload.prompt
        uncached = not warm
        if uncached:
            self._cold_run_counter += 1
            prompt_text = f"[HW01-COLD-RUN-{self._cold_run_counter:03d}] {workload.prompt}"
            self._cold_uncached_used = True

        include_tools = workload.kind in {"tool_positive", "tool_negative"}
        if include_tools:
            self._strict_tool_used = True
        if workload.kind == "conversation_long_context":
            num_predict = 256
        elif workload.cancel_after_first_token:
            num_predict = 96
        else:
            num_predict = 64
        payload: dict[str, object] = {
            "model": candidate.model,
            "messages": [{"role": "user", "content": prompt_text}],
            "stream": True,
            "keep_alive": "5m",
            "options": {
                "temperature": 0,
                "seed": 42,
                "num_ctx": candidate.context_tokens,
                "num_thread": candidate.cpu_threads,
                "num_predict": num_predict,
            },
        }
        if include_tools:
            payload["tools"] = _system_health_ollama_tool()

        fg_stop = threading.Event()
        fg_thread: threading.Thread | None = None
        if workload.kind in {"conversation_short", "conversation_long_context"}:

            def _probe_foreground() -> None:
                while not fg_stop.wait(0.05):
                    self._active_fg_samples_ms.append(_foreground_work_unit_ms())

            fg_thread = threading.Thread(
                target=_probe_foreground, name="hw01-fg-probe", daemon=True
            )

        t0 = time.perf_counter()
        ttft: float | None = None
        chunks: list[str] = []
        collected_tools: list[dict[str, object]] = []
        prompt_tokens = 0
        prompt_eval_sec = 0.0
        output_tokens = 0
        decode_sec = 0.0
        cancelled = False
        timed_out = False
        http_err = False

        with _WindowsResourceSampler(interval_ms=self._cpu_sample_interval_ms) as sampler:
            if fg_thread is not None:
                fg_thread.start()
            try:
                with self._client.stream("POST", "/api/chat", json=payload, timeout=120.0) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        frame = json.loads(line)
                        msg = frame.get("message") if isinstance(frame, dict) else None
                        content = msg.get("content", "") if isinstance(msg, dict) else ""
                        delta_tools = msg.get("tool_calls") if isinstance(msg, dict) else None
                        if (content or delta_tools) and ttft is None:
                            ttft = max(0.001, time.perf_counter() - t0)
                        if content:
                            chunks.append(content)
                        if isinstance(delta_tools, list):
                            collected_tools.extend(
                                item for item in delta_tools if isinstance(item, dict)
                            )
                        if workload.cancel_after_first_token and ttft is not None:
                            cancelled = True
                            break
                        if frame.get("done") is True:
                            prompt_tokens = int(frame.get("prompt_eval_count") or 0)
                            prompt_eval_sec = max(
                                0.0, int(frame.get("prompt_eval_duration") or 0) / 1e9
                            )
                            output_tokens = int(frame.get("eval_count") or 0)
                            decode_sec = max(0.0, int(frame.get("eval_duration") or 0) / 1e9)
                            break
            except httpx.TimeoutException:
                timed_out = True
            except httpx.HTTPError:
                http_err = True
            finally:
                fg_stop.set()
                if fg_thread is not None and fg_thread.is_alive():
                    fg_thread.join(timeout=1.0)
                sample = sampler.stop()
        self._merge_resource_flags(sample)
        total_sec = max(0.001, time.perf_counter() - t0)

        if timed_out:
            return SingleRunOutput(
                status="timeout",
                total_seconds=round(total_sec, 4),
                peak_ram_mib=sample.peak_ram_mib,
                cpu_percent=sample.cpu_percent,
                commit_ram_mib=sample.commit_ram_mib,
                peak_working_set_mib=sample.peak_working_set_mib,
                min_free_ram_mib=sample.system_free_ram_mib,
                cpu_p95_percent=sample.cpu_p95_percent,
                resource_sample_count=sample.sample_count,
                runner_pids=sample.runner_pids,
            )
        if http_err:
            return SingleRunOutput(
                status="error",
                total_seconds=round(total_sec, 4),
                peak_ram_mib=sample.peak_ram_mib,
                cpu_percent=sample.cpu_percent,
                commit_ram_mib=sample.commit_ram_mib,
                peak_working_set_mib=sample.peak_working_set_mib,
                min_free_ram_mib=sample.system_free_ram_mib,
                cpu_p95_percent=sample.cpu_p95_percent,
                resource_sample_count=sample.sample_count,
                runner_pids=sample.runner_pids,
            )

        if cancelled:
            quiesced, quiesce_sec, probe_ok = self._verify_cancel_quiescence(candidate)
            return SingleRunOutput(
                status="cancelled",
                ttft_seconds=round(ttft or total_sec, 4),
                total_seconds=round(total_sec, 4),
                peak_ram_mib=sample.peak_ram_mib,
                cpu_percent=sample.cpu_percent,
                gpu_percent=sample.gpu_percent,
                commit_ram_mib=sample.commit_ram_mib,
                peak_working_set_mib=sample.peak_working_set_mib,
                min_free_ram_mib=sample.system_free_ram_mib,
                cpu_p95_percent=sample.cpu_p95_percent,
                resource_sample_count=sample.sample_count,
                runner_pids=sample.runner_pids,
                cancel_quiesced=quiesced,
                cancel_quiescence_seconds=quiesce_sec,
                post_cancel_probe_ok=probe_ok,
                uncached_cold_prompt=uncached,
            )

        text = "".join(chunks).strip()
        accuracy_ok, tool_ok = _score_workload_response(workload, text, collected_tools)
        return SingleRunOutput(
            status="ok",
            ttft_seconds=round(ttft or total_sec, 4),
            total_seconds=round(total_sec, 4),
            prompt_tokens=prompt_tokens,
            prompt_eval_seconds=round(prompt_eval_sec, 4),
            output_tokens=output_tokens,
            decode_seconds=round(decode_sec, 4),
            tool_valid=tool_ok,
            accuracy_pass=accuracy_ok,
            peak_ram_mib=sample.peak_ram_mib,
            cpu_percent=sample.cpu_percent,
            gpu_percent=sample.gpu_percent,
            commit_ram_mib=sample.commit_ram_mib,
            peak_working_set_mib=sample.peak_working_set_mib,
            min_free_ram_mib=sample.system_free_ram_mib,
            cpu_p95_percent=sample.cpu_p95_percent,
            resource_sample_count=sample.sample_count,
            runner_pids=sample.runner_pids,
            uncached_cold_prompt=uncached,
        )

    def _verify_cancel_quiescence(
        self, candidate: CandidateHardwareConfig
    ) -> tuple[bool, float, bool]:
        t0 = time.perf_counter()
        self._cancel_quiesce_checked = True
        try:
            ps = self.query_ps()
            if not isinstance(ps, dict):
                return (False, round(time.perf_counter() - t0, 4), False)
            probe = self._client.post(
                "/api/chat",
                json={
                    "model": candidate.model,
                    "messages": [{"role": "user", "content": "Reply with OK."}],
                    "stream": False,
                    "keep_alive": "5m",
                    "options": {
                        "num_predict": 4,
                        "temperature": 0,
                        "num_ctx": candidate.context_tokens,
                        "num_thread": candidate.cpu_threads,
                    },
                },
                timeout=30.0,
            )
            probe_ok = probe.status_code == 200
            return (probe_ok, round(max(0.001, time.perf_counter() - t0), 4), probe_ok)
        except httpx.HTTPError:
            return (False, round(max(0.001, time.perf_counter() - t0), 4), False)

    def cancel(self, candidate: CandidateHardwareConfig) -> bool:
        try:
            ps = self.query_ps()
            return isinstance(ps, dict)
        except httpx.HTTPError:
            return False

    def sample_resources(self) -> ResourceSample:
        ws, peak_ws, commit, pids = _win_ollama_tree_memory()
        _, free_mib = _win_memory_mib()
        load = self._load_sample
        self._load_sample = None
        if load is not None:
            min_free = (
                min(load.system_free_ram_mib, free_mib)
                if load.system_free_ram_mib is not None
                else free_mib
            )
            sample = ResourceSample(
                peak_ram_mib=max(ws, load.peak_ram_mib),
                cpu_percent=load.cpu_percent,
                gpu_percent=load.gpu_percent,
                commit_ram_mib=max(commit, load.commit_ram_mib),
                peak_working_set_mib=max(peak_ws, load.peak_working_set_mib),
                system_free_ram_mib=min_free,
                cpu_p95_percent=load.cpu_p95_percent,
                sample_count=load.sample_count + 1,
                runner_pids=tuple(sorted(set(pids) | set(load.runner_pids))),
            )
        else:
            sample = ResourceSample(
                peak_ram_mib=ws,
                cpu_percent=0.0,
                gpu_percent=None,
                commit_ram_mib=commit,
                peak_working_set_mib=peak_ws,
                system_free_ram_mib=free_mib,
                sample_count=1,
                runner_pids=pids,
            )
        self._merge_resource_flags(sample)
        return sample

    def _model_volume_free_mib(self) -> int:
        return int(shutil.disk_usage(self._models_root).free // (1024 * 1024))

    def finalize_run(self, candidate: CandidateHardwareConfig) -> dict[str, object]:
        final_unload = self.unload_model(candidate.model)
        models_bytes = self._directory_bytes(self._models_root)
        blob_path = self._models_root / "blobs" / f"sha256-{candidate.artifact_sha256}"
        target_bytes = blob_path.stat().st_size if blob_path.is_file() else 0
        disk_after_mib = self._model_volume_free_mib()
        disk_acct = DiskAccounting(
            models_root_bytes=models_bytes,
            target_artifact_bytes=target_bytes,
            scratch_delta_bytes=max(0, (self._disk_free_before_mib - disk_after_mib) * 1024 * 1024),
            disk_free_before_mib=self._disk_free_before_mib,
            disk_free_after_mib=disk_after_mib,
        )

        idle_ordered = sorted(self._idle_fg_samples_ms)
        active_ordered = sorted(self._active_fg_samples_ms)
        idle_p50 = round(_percentile(idle_ordered, 0.5), 4) if idle_ordered else 0.0
        idle_p95 = round(_percentile(idle_ordered, 0.95), 4) if idle_ordered else 0.0
        active_p50 = round(_percentile(active_ordered, 0.5), 4) if active_ordered else idle_p50
        active_p95 = round(_percentile(active_ordered, 0.95), 4) if active_ordered else idle_p95
        raw_ratio = (active_p50 / idle_p50) if idle_p50 > 0 else 1.0
        raw_p95_ratio = (active_p95 / idle_p95) if idle_p95 > 0 else 1.0
        fg_probe = ForegroundProbeSummary(
            idle_p50_ms=idle_p50,
            idle_p95_ms=idle_p95,
            active_p50_ms=active_p50,
            active_p95_ms=active_p95,
            slowdown_ratio=round(max(1.0, raw_ratio), 4),
            p95_slowdown_ratio=round(max(1.0, raw_p95_ratio), 4),
            idle_sample_count=len(idle_ordered),
            active_sample_count=len(active_ordered),
        )
        evidence = CollectorEvidence(
            continuous_resource_sampling=self._continuous_sampling_used,
            real_free_ram_measured=self._real_free_ram_used,
            foreground_slowdown_measured=bool(idle_ordered and active_ordered),
            direct_skill_measured=self._direct_skill_measured,
            strict_tool_scoring=self._strict_tool_used,
            cancel_quiescence_verified=self._cancel_quiesce_checked,
            unload_verified=bool(self.unload_verifications) and final_unload.unloaded,
            disk_accounting_recorded=models_bytes > 0 and target_bytes > 0,
            cold_uncached_prompt_measured=self._cold_uncached_used,
        )
        return {
            "foreground_probe": fg_probe,
            "unload_verifications": list(self.unload_verifications),
            "disk_accounting": disk_acct,
            "collector_evidence": evidence,
        }


def main(
    argv: list[str] | None = None,
    *,
    verify_measurement_boundary: Callable[[str], None] | None = None,
) -> int:
    if "--direct" in (argv if argv is not None else sys.argv[1:]):
        from ai_assistant.llm.direct_qualification import main as direct_main

        return direct_main(argv)
    parser = argparse.ArgumentParser(description="HW-01 host inspector and offline benchmark CLI")
    parser.add_argument("--inspect-host", action="store_true", help="Inspect hardware read-only")
    parser.add_argument("--project-root", help="Approved storage checkout directory")
    parser.add_argument("--run-acceptance", action="store_true")
    parser.add_argument(
        "--run-calibration",
        action="store_true",
        help="Run offline loopback Ollama HW-01 calibration (zero cloud calls)",
    )
    parser.add_argument(
        "--model",
        default="qwen2.5:1.5b-instruct-q4_K_M",
        help="Target enrolled Ollama model tag",
    )
    parser.add_argument("--cold-runs", type=int, default=3, help="Cold runs per workload")
    parser.add_argument("--warm-runs", type=int, default=5, help="Warm runs per workload")
    parser.add_argument(
        "--local-net-01-passed",
        action="store_true",
        help="Attest verified OS-level LOCAL-NET-01 pass",
    )
    parser.add_argument(
        "--local-net-02-passed",
        action="store_true",
        help="Attest verified LOCAL-NET-02 boundary pass",
    )
    parser.add_argument(
        "--allow-blocked-security",
        action="store_true",
        help="Measure hardware even if LOCAL-NET-01/02 is blocked (verdict stays BLOCKED)",
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional file path to write JSON benchmark report directly",
    )
    args = parser.parse_args(argv)
    if sum((args.inspect_host, args.run_calibration, args.run_acceptance)) != 1:
        parser.error("Choose one of --inspect-host, --run-calibration or --run-acceptance.")

    if (
        not args.inspect_host
        and not args.allow_blocked_security
        and not (args.local_net_01_passed and args.local_net_02_passed)
    ):
        print("HW01_PREREQUISITE_MISSING", file=sys.stderr)
        return 1
    if not args.inspect_host:
        try:
            if verify_measurement_boundary is None:
                raise GatewayError("HW01_RUNTIME_EVIDENCE_MISSING")
            verify_measurement_boundary(args.model)
        except (GatewayError, OSError):
            print("HW01_RUNTIME_EVIDENCE_MISSING", file=sys.stderr)
            return 1

    try:
        host = collect_host_profile(project_root=args.project_root)
    except (ConfigurationError, OSError):
        print("HW01_PROJECT_ROOT_UNAVAILABLE", file=sys.stderr)
        return 1
    if args.inspect_host:
        payload: dict[str, object] = {
            "host": host.model_dump(mode="json"),
            "proposed_candidates": [
                c.model_dump(mode="json") for c in proposed_candidate_profiles()
            ],
            "proposed_thresholds_unapproved_draft": proposed_thresholds_draft().model_dump(
                mode="json"
            ),
        }
        encoded = json.dumps(payload, indent=2)
        if contains_credential(encoded):
            print("HOST_INSPECTION_REDACTED", file=sys.stderr)
            return 1
        print(encoded)
        return 0

    from ai_assistant.llm.local_isolation import verify_local_artifact
    from ai_assistant.llm.profiles import QUALIFIED_LOCAL_CHAT_KEYS, get_local_chat_profile

    matched = next(
        (
            get_local_chat_profile(k)
            for k in QUALIFIED_LOCAL_CHAT_KEYS
            if get_local_chat_profile(k).profile.model == args.model
        ),
        None,
    )
    if matched is None or not host.ollama_installed or not host.ollama_port_listening:
        print("OLLAMA_CALIBRATION_UNAVAILABLE", file=sys.stderr)
        return 1
    models_root = Path(os.environ.get("USERPROFILE", "")) / ".ollama" / "models" / "blobs"
    blob_path = models_root / f"sha256-{matched.profile.artifact_sha256}"
    verify_local_artifact(matched.profile, blob_path, inventory_root=models_root)
    candidate = CandidateHardwareConfig(
        model=matched.profile.model,
        quantization=matched.quantization,
        artifact_sha256=matched.profile.artifact_sha256,
        cpu_threads=matched.profile.cpu_threads,
        context_tokens=matched.profile.context_tokens,
        input_tokens=matched.profile.input_tokens,
        output_tokens=matched.profile.output_tokens,
    )
    driver = LiveOllamaBenchmarkDriver()
    thresholds = (
        approved_thresholds(args.model) if args.run_acceptance else proposed_thresholds_draft()
    )
    try:
        runner = HwBenchmarkRunner(driver, ram_cap_mib=4096)
        report = runner.run(
            candidate=candidate,
            local_profile=matched.profile,
            host=host,
            run_mode="live_offline_ollama" if args.run_acceptance else "calibration_offline_ollama",
            local_net_01_passed=args.local_net_01_passed,
            local_net_02_passed=args.local_net_02_passed,
            thresholds=thresholds,
            workloads=canonical_workloads(
                cold_runs=5 if args.run_acceptance else args.cold_runs,
                warm_runs=20 if args.run_acceptance else args.warm_runs,
            ),
            allow_blocked_security=args.allow_blocked_security,
        )
        verdict = evaluate_hw01(report, thresholds)
        ps_after = driver.query_ps()
    finally:
        driver.unload_model(matched.profile.model)
        driver.close()
    calibration_output = {
        "calibration_mode": (
            "real_ollama_loopback_acceptance"
            if args.run_acceptance
            else "real_ollama_loopback_calibration"
        ),
        "verdict": verdict.model_dump(mode="json"),
        "ps_snapshots": driver.ps_snapshots,
        "ps_after_unload": ps_after,
        "report": report.model_dump(mode="json"),
        "thresholds": thresholds.model_dump(mode="json"),
    }
    encoded = json.dumps(calibration_output, indent=2)
    if contains_credential(encoded):
        print("HW_BENCHMARK_REDACTED", file=sys.stderr)
        return 1
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)
    return 0 if not args.run_acceptance or verdict.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
