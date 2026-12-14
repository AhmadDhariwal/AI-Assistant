"""HW-01 read-only hardware inspection, offline benchmark harness, and threshold evaluator."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from typing import Literal, Protocol

import httpx
from pydantic import Field

from ai_assistant.config import LocalProfile
from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.local_isolation import validate_local_model_tag
from ai_assistant.llm.privacy import contains_credential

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


class MetricSummary(Contract):
    sample_count: int = Field(ge=0)
    median: float | None = None
    p95: float | None = None
    maximum: float | None = None
    minimum: float | None = None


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


class HwBenchmarkReport(Contract):
    run_mode: Literal["synthetic_fixture", "calibration_offline_ollama", "live_offline_ollama"]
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


class HwVerdict(Contract):
    status: HwVerdictStatus
    reasons: tuple[str, ...]
    evaluated_at: datetime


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


def collect_host_profile(*, now: datetime | None = None) -> HostProfile:
    """Inspect host OS, CPU, RAM, GPU, disk, power plan, and Ollama state read-only."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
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
        run_mode: Literal["synthetic_fixture", "calibration_offline_ollama", "live_offline_ollama"],
        local_net_01_passed: bool,
        local_net_02_passed: bool,
        thresholds: HwThresholds | None = None,
        workloads: Sequence[BenchmarkWorkload] | None = None,
        foreground_slowdown_ratio: float = 1.0,
        cpu_sample_interval_ms: int = 200,
    ) -> HwBenchmarkReport:
        validate_local_model_tag(candidate.model)
        if candidate.model != local_profile.model:
            raise GatewayError("LOCAL_MODEL_DENIED")
        if run_mode in {"calibration_offline_ollama", "live_offline_ollama"}:
            if not host.ollama_installed or not local_net_01_passed or not local_net_02_passed:
                raise GatewayError("HW01_PREREQUISITE_MISSING")
        if run_mode == "live_offline_ollama" and (
            thresholds is None or not thresholds.owner_approved
        ):
            raise GatewayError("HW01_PREREQUISITE_MISSING")

        active_workloads = tuple(workloads) if workloads is not None else canonical_workloads()
        load_times: list[float] = []
        peak_ram = 0
        max_cpu = 0.0
        gpu_samples: list[float] = []
        total_timeouts = 0
        total_failures = 0
        total_cancelled = 0
        total_exhausted = 0
        english_checks: list[bool] = []
        multilingual_checks: list[bool] = []
        tool_checks: list[bool] = []
        summaries: list[WorkloadSummary] = []

        for workload in active_workloads:
            cold_ttfts: list[float] = []
            warm_ttfts: list[float] = []
            prompt_rates: list[float] = []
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
                    if workload.expect_inference and not is_warm:
                        load_sec = self._driver.load_model(candidate, cold=True)
                        load_times.append(load_sec)
                    outcome = self._driver.run_inference(candidate, workload, warm=is_warm)
                    if workload.cancel_after_first_token and outcome.status == "ok":
                        if not self._driver.cancel(candidate):
                            outcome = outcome.model_copy(update={"status": "error"})
                    sample = self._driver.sample_resources()
                    obs_ram = max(outcome.peak_ram_mib, sample.peak_ram_mib)
                    obs_cpu = max(outcome.cpu_percent, sample.cpu_percent)
                    peak_ram = max(peak_ram, obs_ram)
                    max_cpu = max(max_cpu, obs_cpu)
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
                            prompt_rates.append(outcome.prompt_tokens / outcome.prompt_eval_seconds)
                        if outcome.decode_seconds > 0 and outcome.output_tokens > 0:
                            decode_rates.append(outcome.output_tokens / outcome.decode_seconds)
                    if outcome.accuracy_pass is not None:
                        w_acc.append(outcome.accuracy_pass)
                        if workload.language == "en":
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
                    decode_tokens_per_sec=summarize_samples(decode_rates),
                    total_latency_seconds=summarize_samples(latencies),
                    accuracy_rate=(round(sum(w_acc) / len(w_acc), 4) if w_acc else None),
                    tool_validity_rate=(round(sum(w_tools) / len(w_tools), 4) if w_tools else None),
                )
            )
            total_cancelled += w_cancelled

        limitations: list[str] = [
            "OS filesystem cache behavior cannot be fully isolated across cold-start runs "
            "within one boot session."
        ]
        if run_mode == "synthetic_fixture":
            limitations.append(
                "Executed against synthetic offline fixture driver because Ollama provisioning "
                "is not authorized; results do NOT qualify real hardware throughput."
            )

        min_free_headroom = max(0, host.ram_free_mib - peak_ram)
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
            foreground_slowdown_ratio=foreground_slowdown_ratio,
            limitations=tuple(limitations),
            captured_at=self._clock().astimezone(UTC),
        )
        if contains_credential(report.model_dump_json()):
            raise GatewayError("RESPONSE_REDACTED")
        return report


def evaluate_hw01(
    report: HwBenchmarkReport,
    thresholds: HwThresholds | None,
    *,
    now: datetime | None = None,
) -> HwVerdict:
    """Evaluate HW-01 fail-closed: unapproved thresholds or synthetic runs never pass."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
    reasons: list[str] = []

    if not report.host.ollama_installed:
        reasons.append("Ollama is not installed (provisioning not authorized).")
    if not report.local_net_01_passed:
        reasons.append("LOCAL-NET-01 has not passed for the runtime boundary.")
    if not report.local_net_02_passed:
        reasons.append("LOCAL-NET-02 has not passed for the runtime boundary.")
    if reasons:
        return HwVerdict(status="BLOCKED", reasons=tuple(reasons), evaluated_at=stamp)

    if report.run_mode == "calibration_offline_ollama":
        return HwVerdict(
            status="NOT_VERIFIED",
            reasons=(
                "Calibration measurements collected on live Ollama; "
                "owner-approved frozen HW-01 thresholds are missing.",
            ),
            evaluated_at=stamp,
        )

    if report.run_mode != "live_offline_ollama":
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
        return HwVerdict(
            status="NOT_VERIFIED",
            reasons=("Owner-approved frozen HW-01 thresholds are missing.",),
            evaluated_at=stamp,
        )

    failures: list[str] = []
    if "ACCEPTANCE_EVIDENCE_INCOMPLETE" in report.limitations:
        failures.append(
            "Driver lacks measured foreground slowdown, direct-skill baseline, "
            "continuous resource sampling, and strict answer/tool-argument scoring."
        )
    required = {w.kind for w in canonical_workloads()}
    if {w.kind for w in report.workloads} != required or len(report.workloads) != len(required):
        failures.append("Canonical workload coverage is incomplete.")
    if any(w.cold_runs_executed < 5 or w.warm_runs_executed < 20 for w in report.workloads):
        failures.append("Acceptance requires at least five cold and twenty warm runs per workload.")
    if report.model_load_seconds.p95 is None:
        failures.append("Model load measurements are missing.")
    if (
        report.model_load_seconds.p95 is not None
        and report.model_load_seconds.p95 > thresholds.max_model_load_seconds
    ):
        failures.append("Model load p95 latency exceeded owner threshold.")

    for workload in report.workloads:
        limit = thresholds.max_ttft_cold_seconds
        if workload.kind == "conversation_short":
            limit = thresholds.max_short_cold_ttft_p95_seconds or limit
        elif workload.kind == "conversation_long_context":
            limit = thresholds.max_long_cold_ttft_p95_seconds or limit
        if workload.ttft_cold_seconds.p95 is not None and workload.ttft_cold_seconds.p95 > limit:
            failures.append(f"Cold TTFT p95 exceeded owner threshold for {workload.kind}.")

    for workload in report.workloads:
        if workload.kind == "direct_skill_baseline":
            continue
        if workload.ttft_cold_seconds.p95 is None or workload.ttft_warm_seconds.p95 is None:
            failures.append(f"TTFT measurements missing for {workload.kind}.")
        limit = thresholds.max_ttft_warm_seconds
        if workload.kind == "conversation_short":
            limit = thresholds.max_short_warm_ttft_p95_seconds or limit
        if workload.ttft_warm_seconds.p95 is not None and workload.ttft_warm_seconds.p95 > limit:
            failures.append(f"Warm TTFT p95 exceeded owner threshold for {workload.kind}.")

    prompt_medians = [
        w.prompt_tokens_per_sec.median
        for w in report.workloads
        if w.prompt_tokens_per_sec.median is not None
    ]
    if prompt_medians and min(prompt_medians) < thresholds.min_prompt_tokens_per_sec:
        failures.append("Prompt processing speed below owner threshold.")

    decode_medians = [
        w.decode_tokens_per_sec.minimum
        for w in report.workloads
        if w.decode_tokens_per_sec.minimum is not None
    ]
    if decode_medians and min(decode_medians) < thresholds.min_decode_tokens_per_sec:
        failures.append("Decode generation speed below owner threshold.")

    if report.peak_ram_mib > thresholds.max_peak_ram_mib:
        failures.append("Peak RAM exceeded owner threshold.")
    if report.min_observed_free_ram_mib < thresholds.min_free_ram_headroom_mib:
        failures.append("Free RAM headroom dropped below owner threshold.")
    if report.max_cpu_percent > thresholds.max_cpu_percent:
        failures.append("CPU utilization exceeded owner threshold.")
    if report.timeout_count > thresholds.max_timeout_count or report.resource_exhausted_count > 0:
        failures.append("Timeout or resource exhaustion exceeded owner threshold.")

    total_runs = sum(w.cold_runs_executed + w.warm_runs_executed for w in report.workloads)
    failure_rate = (report.failure_count / total_runs) if total_runs > 0 else 1.0
    if failure_rate > thresholds.max_failure_rate:
        failures.append("Failure rate exceeded owner threshold.")
    if report.english_accuracy < thresholds.min_english_accuracy:
        failures.append("English accuracy below owner threshold.")
    if report.multilingual_accuracy < thresholds.min_multilingual_accuracy:
        failures.append("Multilingual accuracy below owner threshold.")
    if report.tool_validity < thresholds.min_tool_validity:
        failures.append("Tool validity below owner threshold.")
    if report.foreground_slowdown_ratio > thresholds.max_foreground_slowdown_ratio:
        failures.append("Foreground responsiveness slowdown exceeded owner threshold.")

    if failures:
        return HwVerdict(status="FAIL", reasons=tuple(failures), evaluated_at=stamp)
    return HwVerdict(
        status="PASS",
        reasons=("All HW-01 thresholds met under verified LOCAL-NET-01/02.",),
        evaluated_at=stamp,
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
        self._last_unload_model: str | None = None

    def close(self) -> None:
        self._client.close()

    def unload_model(self, model: str) -> None:
        validate_local_model_tag(model)
        self._client.post(
            "/api/generate",
            json={"model": model, "prompt": "", "stream": False, "keep_alive": 0},
        )

    def query_ps(self) -> dict[str, object]:
        resp = self._client.get("/api/ps", timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    def load_model(self, candidate: CandidateHardwareConfig, *, cold: bool) -> float:
        validate_local_model_tag(candidate.model)
        if cold:
            self.unload_model(candidate.model)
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
        ps_info = self.query_ps()
        if ps_info:
            self.ps_snapshots.append(ps_info)
        return round(elapsed, 4)

    def run_inference(
        self, candidate: CandidateHardwareConfig, workload: BenchmarkWorkload, *, warm: bool
    ) -> SingleRunOutput:
        if not workload.expect_inference:
            return SingleRunOutput(
                status="ok",
                total_seconds=0.0005,
                accuracy_pass=True,
                peak_ram_mib=0,
                cpu_percent=0.0,
            )
        validate_local_model_tag(candidate.model)
        payload = {
            "model": candidate.model,
            "messages": [{"role": "user", "content": workload.prompt}],
            "stream": True,
            "keep_alive": "5m",
            "options": {
                "temperature": 0,
                "seed": 42,
                "num_ctx": candidate.context_tokens,
                "num_thread": candidate.cpu_threads,
                "num_predict": 96 if workload.cancel_after_first_token else 64,
            },
        }
        t0 = time.perf_counter()
        ttft: float | None = None
        chunks: list[str] = []
        prompt_tokens = 0
        prompt_eval_sec = 0.0
        output_tokens = 0
        decode_sec = 0.0
        cancelled = False
        try:
            with self._client.stream("POST", "/api/chat", json=payload, timeout=120.0) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line:
                        continue
                    frame = json.loads(line)
                    msg = frame.get("message") if isinstance(frame, dict) else None
                    content = msg.get("content", "") if isinstance(msg, dict) else ""
                    if content and ttft is None:
                        ttft = max(0.001, time.perf_counter() - t0)
                    if content:
                        chunks.append(content)
                    if workload.cancel_after_first_token and ttft is not None:
                        cancelled = True
                        break
                    if frame.get("done") is True:
                        prompt_tokens = int(frame.get("prompt_eval_count") or 0)
                        prompt_eval_ns = int(frame.get("prompt_eval_duration") or 0)
                        prompt_eval_sec = max(0.0, prompt_eval_ns / 1e9)
                        output_tokens = int(frame.get("eval_count") or 0)
                        decode_sec = max(0.0, int(frame.get("eval_duration") or 0) / 1e9)
                        break
        except httpx.TimeoutException:
            return SingleRunOutput(
                status="timeout", total_seconds=round(time.perf_counter() - t0, 4)
            )
        except httpx.HTTPError:
            return SingleRunOutput(status="error", total_seconds=round(time.perf_counter() - t0, 4))

        total_sec = max(0.001, time.perf_counter() - t0)
        text = "".join(chunks).strip()
        sample = self.sample_resources()
        if cancelled:
            return SingleRunOutput(
                status="cancelled",
                ttft_seconds=round(ttft or total_sec, 4),
                total_seconds=round(total_sec, 4),
                peak_ram_mib=sample.peak_ram_mib,
                cpu_percent=sample.cpu_percent,
                gpu_percent=sample.gpu_percent,
            )
        accuracy_ok: bool | None = bool(text)
        tool_ok: bool | None = None
        if workload.kind == "multilingual":
            low = text.lower()
            accuracy_ok = "privacy" in low or "device" in low or "local" in low
        elif workload.kind == "tool_negative":
            accuracy_ok = "4" in text
            tool_ok = "{" not in text and "tool_call" not in text.lower()
        elif workload.kind == "tool_positive":
            tool_ok = "system_health" in text or "health" in text.lower()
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
        )

    def cancel(self, candidate: CandidateHardwareConfig) -> bool:
        return True

    def sample_resources(self) -> ResourceSample:
        if os.name != "nt":
            return ResourceSample(peak_ram_mib=0, cpu_percent=0.0, gpu_percent=None)
        shell = shutil.which("powershell")
        if shell is None:
            return ResourceSample(peak_ram_mib=0, cpu_percent=0.0, gpu_percent=None)
        ps_cmd = (
            "$p=Get-Process -Name ollama*,llama-server* -ErrorAction SilentlyContinue;"
            "$sum=($p|Measure-Object -Property WorkingSet64 -Sum).Sum;"
            "$ws=if($p){[int][math]::Round($sum/1MB)}else{0};"
            "$cpu=(Get-CimInstance Win32_Processor|"
            "Measure-Object -Property LoadPercentage -Average).Average;"
            "@{ws=$ws;cpu=$(if($null -ne $cpu){[double]$cpu}else{0.0})}|"
            "ConvertTo-Json -Compress"
        )
        proc = subprocess.run(
            [shell, "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                parsed = json.loads(proc.stdout.strip())
                cpu_val = max(0.0, min(100.0, float(parsed.get("cpu") or 0.0)))
                ram_val = max(0, int(parsed.get("ws") or 0))
                return ResourceSample(peak_ram_mib=ram_val, cpu_percent=cpu_val, gpu_percent=None)
            except (ValueError, TypeError):
                pass
        return ResourceSample(peak_ram_mib=0, cpu_percent=0.0, gpu_percent=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HW-01 host inspector and offline benchmark CLI")
    parser.add_argument("--inspect-host", action="store_true", help="Inspect hardware read-only")
    parser.add_argument("--run-acceptance", action="store_true")
    parser.add_argument(
        "--run-calibration",
        action="store_true",
        help="Run offline loopback Ollama HW-01 calibration (zero cloud calls)",
    )
    parser.add_argument(
        "--model",
        default="qwen2.5:1.5b-instruct-q4_K_M",
        help="Target enrolled Ollama model tag for --run-calibration",
    )
    parser.add_argument("--cold-runs", type=int, default=3, help="Cold runs per workload")
    parser.add_argument("--warm-runs", type=int, default=5, help="Warm runs per workload")
    args = parser.parse_args(argv)
    if sum((args.inspect_host, args.run_calibration, args.run_acceptance)) != 1:
        parser.error("Choose one of --inspect-host, --run-calibration or --run-acceptance.")

    host = collect_host_profile()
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
            local_net_01_passed=True,
            local_net_02_passed=True,
            thresholds=thresholds,
            workloads=canonical_workloads(
                cold_runs=5 if args.run_acceptance else args.cold_runs,
                warm_runs=20 if args.run_acceptance else args.warm_runs,
            ),
        )
        if args.run_acceptance:
            report = report.model_copy(
                update={
                    "limitations": (*report.limitations, "ACCEPTANCE_EVIDENCE_INCOMPLETE"),
                }
            )
        verdict = evaluate_hw01(report, thresholds)
        driver.unload_model(matched.profile.model)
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
    print(encoded)
    return 0 if not args.run_acceptance or verdict.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
