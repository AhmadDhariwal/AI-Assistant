"""Read-only, redacted inspection of local voice capability prerequisites."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

from ai_assistant.config import ConfigurationError, resolve_project_root
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.storage.ownership import StorageBoundaryError, check_directory, check_file
from ai_assistant.voice.whisper import MODELS, RECOMMENDED_MODEL, RELEASE


@dataclass(frozen=True, slots=True)
class VoiceEnvironment:
    """Redacted local voice readiness flags with zero paths, device IDs, or secrets."""

    comtypes_installed: bool
    whisper_installed: bool
    model_installed: bool
    artifacts_enrolled: bool = False
    hardware_qualified: bool = False
    runtime_enabled: bool = False
    sapi_host_installed: bool = False
    tiny_model_installed: bool = False
    recommended_model: str = RECOMMENDED_MODEL


def inspect_voice_environment(
    project_root: Path | None = None, *, runtime_enabled: bool = False
) -> VoiceEnvironment:
    """Inspect installed speech prerequisites without exposing paths or device details."""
    comtypes_installed = find_spec("comtypes") is not None
    whisper_installed = False
    model_installed = False
    tiny_model_installed = False
    sapi_host_installed = False
    artifacts_enrolled = False
    try:
        root = resolve_project_root(project_root)
        vendor_dir = root / "vendor" / f"whisper-cpp-{RELEASE}"
        check_directory(vendor_dir)
        restricted = vendor_dir.with_name(vendor_dir.name + "-lpac")
        executable = vendor_dir / "whisper-cli.exe"
        if restricted.is_dir():
            check_directory(restricted)
            executable = restricted / "whisper-cli.exe"
        if executable.is_file():
            check_file(executable)
            whisper_installed = executable.resolve(strict=True) == executable
        for model_name in sorted(MODELS):
            model = vendor_dir / model_name
            if model.is_file():
                check_file(model)
                if model.resolve(strict=True) == model:
                    model_installed = True
                    if model_name == RECOMMENDED_MODEL:
                        tiny_model_installed = True
        for candidate in (
            root / "vendor" / "sapi-host-native" / "SapiHostNative.exe",
            root / "native" / "sapi-host" / "SapiHost.exe",
        ):
            if candidate.is_file():
                check_file(candidate)
                if candidate.resolve(strict=True) == candidate:
                    sapi_host_installed = True
                    break
    except (ConfigurationError, StorageBoundaryError, OSError):
        pass
    try:
        from ai_assistant.voice.enrollment import load_enrollment

        load_enrollment()
        artifacts_enrolled = True
    except (GatewayError, OSError, RuntimeError, ValueError):
        artifacts_enrolled = False
    return VoiceEnvironment(
        comtypes_installed=comtypes_installed,
        whisper_installed=whisper_installed,
        model_installed=model_installed,
        artifacts_enrolled=artifacts_enrolled,
        hardware_qualified=False,
        runtime_enabled=runtime_enabled,
        sapi_host_installed=sapi_host_installed,
        tiny_model_installed=tiny_model_installed,
        recommended_model=RECOMMENDED_MODEL,
    )
