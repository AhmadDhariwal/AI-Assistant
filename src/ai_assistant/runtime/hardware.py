"""Lightweight read-only hardware capability detection and profile recommendations.

Hardware detection informs recommended operating modes and resource bounds only.
It NEVER grants runtime commissioning, bypasses LPAC/Direct thresholds, or modifies the host.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import DIRECT_EVAL_PROFILE_KEYS, get_direct_chat_profile
from ai_assistant.retrieval.browser_adapter import discover_chromium_browser

AccelerationKind = Literal["none", "cuda", "vulkan", "directml", "igpu"]
HardwareTier = Literal[
    "unsupported",
    "cloud_lightweight",
    "local_eval_capable",
    "local_standard_capable",
]


class GpuInfo(BaseModel):
    """Observed graphics adapter metadata (read-only, best-effort)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=256)
    vendor: str = Field(default="unknown", max_length=64)
    acceleration: AccelerationKind = "none"
    vram_mib: int | None = Field(default=None, ge=0)


class HardwareProfile(BaseModel):
    """Read-only snapshot of host OS, CPU, memory, disk, GPU, and optional runtimes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    os_name: str
    os_version: str
    windows_build: int | None = None
    supported_os: bool
    architecture: str
    supported_arch: bool
    cpu_logical_cores: int = Field(ge=1)
    cpu_physical_cores: int | None = Field(default=None, ge=1)
    total_ram_mib: int = Field(ge=0)
    available_ram_mib: int = Field(ge=0)
    disk_drive: str
    disk_free_mib: int = Field(ge=0)
    disk_total_mib: int = Field(ge=0)
    is_admin: bool = False
    gpus: tuple[GpuInfo, ...] = ()
    has_discrete_gpu: bool = False
    installed_local_models: tuple[str, ...] = ()
    optional_runtimes: dict[str, bool] = Field(default_factory=dict)


class HardwareRecommendation(BaseModel):
    """Advisory operating profile derived from observed hardware (never commissions)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tier: HardwareTier
    recommended_mode: str
    recommended_cpu_threads: int = Field(ge=1)
    recommended_memory_mib: int = Field(ge=0)
    eligible_model_classes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    commissioning_required: Literal[True] = True


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _windows_memory_mib() -> tuple[int, int]:
    if os.name != "nt":
        return 0, 0
    try:
        stat = _MemoryStatusEx()
        stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
        ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        if not ok:
            return 0, 0
        return int(stat.ullTotalPhys // (1024 * 1024)), int(stat.ullAvailPhys // (1024 * 1024))
    except (AttributeError, OSError):
        return 0, 0


def available_memory_mib() -> tuple[int, int]:
    """Return current total and available physical memory for this computer."""
    return _windows_memory_mib()


def _is_windows_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _windows_build() -> int | None:
    if os.name != "nt":
        return None
    try:
        return int(sys.getwindowsversion().build)
    except (AttributeError, OSError, ValueError):
        return None


def _classify_gpu(name: str, vram_bytes: int | None) -> GpuInfo:
    lower = name.lower()
    vram_mib = int(vram_bytes // (1024 * 1024)) if vram_bytes and vram_bytes > 0 else None
    if "nvidia" in lower:
        return GpuInfo(name=name[:256], vendor="nvidia", acceleration="cuda", vram_mib=vram_mib)
    if "amd" in lower or "radeon" in lower:
        discrete = not any(tag in lower for tag in ("vega ", "radeon(tm) graphics", "igpu"))
        accel: AccelerationKind = "vulkan" if discrete else "igpu"
        return GpuInfo(name=name[:256], vendor="amd", acceleration=accel, vram_mib=vram_mib)
    if "intel" in lower:
        if "arc" in lower:
            return GpuInfo(
                name=name[:256], vendor="intel", acceleration="directml", vram_mib=vram_mib
            )
        return GpuInfo(name=name[:256], vendor="intel", acceleration="igpu", vram_mib=vram_mib)
    return GpuInfo(name=name[:256], vendor="unknown", acceleration="none", vram_mib=vram_mib)


def _detect_gpus_windows() -> tuple[GpuInfo, ...]:
    """Best-effort read-only GPU query using fixed PowerShell CIM call; fails closed to ()."""
    if os.name != "nt":
        return ()
    system_root = os.environ.get("SystemRoot") or r"C:\Windows"
    ps_exe = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not ps_exe.is_file():
        return ()
    try:
        result = subprocess.run(
            [
                str(ps_exe),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue "
                "| Select-Object Name,AdapterRAM | ConvertTo-Json -Compress",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = result.stdout.strip()
        if result.returncode != 0 or not raw:
            return ()
        parsed = json.loads(raw)
        rows = parsed if isinstance(parsed, list) else [parsed]
        gpus: list[GpuInfo] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("Name") or "").strip()
            if not name:
                continue
            vram_raw = row.get("AdapterRAM")
            vram_int = (
                int(vram_raw) if isinstance(vram_raw, (int, float)) and vram_raw > 0 else None
            )
            gpus.append(_classify_gpu(name, vram_int))
        return tuple(gpus)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ()


def _detect_installed_models() -> tuple[str, ...]:
    store = default_model_store()
    if store is None or not store.is_dir():
        return ()
    found: list[str] = []
    for key in DIRECT_EVAL_PROFILE_KEYS:
        model = get_direct_chat_profile(key).profile.model
        try:
            inspect_inventory(store, model, hash_blobs=False)
            found.append(model)
        except GatewayError:
            continue
    return tuple(found)


def _detect_optional_runtimes(project_root: Path) -> dict[str, bool]:
    vendor = project_root / "vendor"
    return {
        "chromium": discover_chromium_browser() is not None,
        "ollama_cli": bool(shutil.which("ollama")),
        "direct_worker": (vendor / "direct-worker" / "DirectWorker.exe").is_file(),
        "whisper_lpac": (vendor / "whisper-cpp-v1.8.4-lpac" / "whisper-cli.exe").is_file(),
        "sapi_host_native": (vendor / "sapi-host-native" / "SapiHostNative.exe").is_file(),
        "git": bool(shutil.which("git")),
        "uv": bool(shutil.which("uv")),
        "powershell_5_1": bool(shutil.which("powershell")),
        "powershell_7": bool(shutil.which("pwsh")),
    }


def detect_hardware(
    project_root: Path | None = None,
    *,
    probe: Callable[[Path], HardwareProfile] | None = None,
) -> HardwareProfile:
    """Collect a read-only HardwareProfile for the active checkout directory."""
    root = project_root or Path(__file__).resolve().parents[3]
    if probe is not None:
        return probe(root)

    win_build = _windows_build()
    os_name = platform.system()
    os_version = platform.version()
    arch = (platform.machine() or "unknown").lower()
    supported_os = os_name == "Windows" and (win_build is not None and win_build >= 22000)
    supported_arch = arch in {"amd64", "x86_64"}
    logical = max(1, os.cpu_count() or 1)
    total_ram_mib, avail_ram_mib = _windows_memory_mib()
    target = root if root.exists() else Path(root.anchor or ".")
    try:
        usage = shutil.disk_usage(target)
        disk_total_mib = int(usage.total // (1024 * 1024))
        disk_free_mib = int(usage.free // (1024 * 1024))
    except OSError:
        disk_total_mib = 0
        disk_free_mib = 0
    gpus = _detect_gpus_windows()
    has_discrete = any(
        gpu.acceleration in {"cuda", "vulkan", "directml"} and (gpu.vram_mib or 0) >= 2048
        for gpu in gpus
    )
    return HardwareProfile(
        os_name=os_name,
        os_version=os_version,
        windows_build=win_build,
        supported_os=supported_os,
        architecture=arch,
        supported_arch=supported_arch,
        cpu_logical_cores=logical,
        cpu_physical_cores=None,
        total_ram_mib=total_ram_mib,
        available_ram_mib=avail_ram_mib,
        disk_drive=str(root.anchor or str(root)),
        disk_free_mib=disk_free_mib,
        disk_total_mib=disk_total_mib,
        is_admin=_is_windows_admin(),
        gpus=gpus,
        has_discrete_gpu=has_discrete,
        installed_local_models=_detect_installed_models(),
        optional_runtimes=_detect_optional_runtimes(root),
    )


def recommend_profile(hw: HardwareProfile) -> HardwareRecommendation:
    """Derive a conservative, non-commissioning operating recommendation from hardware."""
    notes: list[str] = [
        "Hardware detection is advisory only; formal runtime commissioning and security gates "
        "remain unchanged."
    ]
    if not hw.supported_os or not hw.supported_arch:
        return HardwareRecommendation(
            tier="unsupported",
            recommended_mode="unsupported",
            recommended_cpu_threads=1,
            recommended_memory_mib=0,
            eligible_model_classes=("none",),
            notes=(
                *notes,
                f"Initial supported target is Windows 11 x64 (detected {hw.os_name} "
                f"build={hw.windows_build}, arch={hw.architecture}).",
            ),
        )

    threads = max(1, min(8, hw.cpu_logical_cores // 2 if hw.cpu_logical_cores >= 4 else 1))
    strong_gpu = any(
        gpu.acceleration in {"cuda", "vulkan", "directml"} and (gpu.vram_mib or 0) >= 6144
        for gpu in hw.gpus
    )
    if hw.total_ram_mib < 8192 or hw.cpu_logical_cores < 4:
        notes.append(
            "RAM or CPU cores are below local-LLM evaluation guidelines; "
            "use cloud chat, mock mode, workspace retrieval, and Tavily free-tier research."
        )
        return HardwareRecommendation(
            tier="cloud_lightweight",
            recommended_mode="offline_or_cloud_lightweight",
            recommended_cpu_threads=threads,
            recommended_memory_mib=min(1024, max(256, hw.total_ram_mib // 4)),
            eligible_model_classes=("cloud_only", "mock"),
            notes=tuple(notes),
        )

    if hw.total_ram_mib >= 24576 or strong_gpu:
        notes.append(
            "Hardware meets guidelines for larger 3B-7B local models once independently "
            "qualified, isolated, and enrolled."
        )
        return HardwareRecommendation(
            tier="local_standard_capable",
            recommended_mode="cloud_plus_local_when_commissioned",
            recommended_cpu_threads=threads,
            recommended_memory_mib=min(6144, max(2048, hw.total_ram_mib // 3)),
            eligible_model_classes=("cloud", "local_0.6b_1.5b_eval", "local_3b_7b_when_qualified"),
            notes=tuple(notes),
        )

    notes.append(
        "CPU/RAM profile suits cloud chat, retrieval, Tavily research, and optional "
        "0.6B-1.5B local evaluation only (production Direct remains blocked pending commissioning)."
    )
    if not hw.has_discrete_gpu:
        notes.append("No discrete GPU detected; keep local inference CPU-bounded and serialized.")
    return HardwareRecommendation(
        tier="local_eval_capable",
        recommended_mode="cloud_plus_lightweight_local_eval_when_commissioned",
        recommended_cpu_threads=threads,
        recommended_memory_mib=min(2048, max(1024, hw.total_ram_mib // 6)),
        eligible_model_classes=("cloud", "local_0.6b_1.5b_eval"),
        notes=tuple(notes),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only hardware capability detection")
    parser.add_argument("--project-root", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    hw = detect_hardware(args.project_root)
    rec = recommend_profile(hw)
    payload = {
        "hardware": hw.model_dump(mode="json"),
        "recommendation": rec.model_dump(mode="json"),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        supported = hw.supported_os and hw.supported_arch
        print(
            f"OS: {hw.os_name} (build {hw.windows_build}, "
            f"arch {hw.architecture}, supported={supported})"
        )
        print(
            f"CPU: {hw.cpu_logical_cores} logical cores | "
            f"RAM: {hw.total_ram_mib} MiB total / {hw.available_ram_mib} MiB free"
        )
        print(
            f"Disk ({hw.disk_drive}): {hw.disk_free_mib} MiB free / {hw.disk_total_mib} MiB total"
        )
        gpu_text = ", ".join(f"{g.name} [{g.acceleration}]" for g in hw.gpus) or "none detected"
        print(f"GPUs: {gpu_text}")
        print(
            f"Tier: {rec.tier} -> {rec.recommended_mode} "
            f"(threads={rec.recommended_cpu_threads}, mem={rec.recommended_memory_mib} MiB)"
        )
        print(f"Commissioning required: {rec.commissioning_required}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
