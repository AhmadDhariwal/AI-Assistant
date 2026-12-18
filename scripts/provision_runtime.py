"""Verify portable Phase 2 runtime, optionally restore missing files or run full preflight."""

import argparse
import json
import os
import shutil
import sys
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    RECOMMENDED_DIRECT_SHORTLIST,
    get_direct_chat_profile,
)
from ai_assistant.voice.whisper import RECOMMENDED_MODEL as RECOMMENDED_VOICE_MODEL

PINS = {
    "direct-worker/DirectWorker.exe": (
        "c01d39ac9ef8e265b9f0a74bd5084c10f6607adf68598ae26423aff9dad8d5c0"
    ),
    "sapi-host-native/SapiHostNative.exe": (
        "0d5ec0676f7767c112dfeea7756af7ba664c3dec7be6b6c43b7aa71c5469a190"
    ),
    "whisper-cpp-v1.8.4-lpac/whisper-cli.exe": (
        "c559b7fd19b4f30e29e83dfeee1dfa885ad93f2f05b662160fffae615fd7b4ad"
    ),
    "whisper-cpp-v1.8.4/ggml-base.en.bin": (
        "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"
    ),
    "whisper-cpp-v1.8.4/ggml-tiny.en.bin": (
        "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f"
    ),
}

CANDIDATE_SPECS: dict[str, dict[str, object]] = {
    "direct-worker/DirectWorker.exe": {
        "binary": "DirectWorker.exe",
        "upstream_source_tree_sha": "e0e292716bb9ca7f2c1feeb48c64a97f1784403a",
        "forbidden_dlls": {"ws2_32.dll", "winhttp.dll", "wininet.dll", "dnsapi.dll", "mswsock.dll"},
    },
    "sapi-host-native/SapiHostNative.exe": {
        "binary": "SapiHostNative.exe",
        "upstream_source_tree_sha": None,
        "forbidden_dlls": {
            "ws2_32.dll",
            "wsock32.dll",
            "winhttp.dll",
            "wininet.dll",
            "dnsapi.dll",
            "iphlpapi.dll",
            "mswsock.dll",
        },
    },
    "whisper-cpp-v1.8.4-lpac/whisper-cli.exe": {
        "binary": "whisper-cli.exe",
        "upstream_source_tree_sha": "90d87778f13c6b203e83d5a46485d5555aa433f4",
        "forbidden_dlls": {
            "ws2_32.dll",
            "wsock32.dll",
            "winhttp.dll",
            "wininet.dll",
            "dnsapi.dll",
            "iphlpapi.dll",
            "mswsock.dll",
            "secur32.dll",
            "crypt32.dll",
            "schannel.dll",
            "vcomp140.dll",
        },
    },
}


def verify(path: Path, digest: str) -> None:
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Unexpected SHA-256 for {path.name}")


def verify_candidate(root: Path, rel: str) -> tuple[str, str]:
    """Verify an independently built local executable against its build manifest and provenance."""
    spec = CANDIDATE_SPECS[rel]
    target = root / rel
    if not target.is_file() or target.resolve(strict=True) != target:
        raise ValueError(f"Missing or redirected candidate {rel}")
    with target.open("rb") as stream:
        actual_sha = file_digest(stream, "sha256").hexdigest()
    if actual_sha == PINS.get(rel):
        return "APPROVED_PIN", actual_sha
    manifest_path = target.with_name(target.name + ".build-manifest.json")
    if (
        not manifest_path.is_file()
        or manifest_path.is_symlink()
        or manifest_path.resolve(strict=True) != manifest_path
        or manifest_path.stat().st_size > 65536
    ):
        raise ValueError(f"Missing build manifest for unapproved candidate {rel}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("kind") != "reproducible_candidate"
        or manifest.get("binary") != spec["binary"]
        or manifest.get("sha256") != actual_sha
        or manifest.get("bytes") != target.stat().st_size
        or manifest.get("manifest_embedded") is not False
    ):
        raise ValueError(f"Invalid build manifest for {rel}")
    expected_tree = spec["upstream_source_tree_sha"]
    if expected_tree is not None and manifest.get("upstream_source_tree_sha") != expected_tree:
        raise ValueError(f"Unexpected upstream source tree SHA in {manifest_path.name}")
    imports = manifest.get("dll_imports")
    if not isinstance(imports, list) or not all(isinstance(d, str) for d in imports):
        raise ValueError(f"Missing dll_imports in {manifest_path.name}")
    forbidden = spec["forbidden_dlls"]
    assert isinstance(forbidden, set)
    if any(dll.casefold() in forbidden for dll in imports):
        raise ValueError(f"Forbidden DLL import listed in {manifest_path.name}")
    return "LOCAL_CANDIDATE", actual_sha


def provision(root: Path, kit: Path | None, *, verify_candidates: bool = False) -> None:
    for name, digest in PINS.items():
        target = root / name
        if target.resolve() != target:
            raise ValueError("Redirected destination")
        if not target.exists() and kit is not None:
            source = kit / name
            if source.resolve(strict=True) != source:
                raise ValueError("Redirected source")
            verify(source, digest)
            target.parent.mkdir(exist_ok=True, parents=True)
            print("Restoring", name)
            with TemporaryDirectory(dir=target.parent) as staging:
                staged = Path(staging) / target.name
                with source.open("rb") as src, staged.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
                verify(staged, digest)
                staged.rename(target)  # Windows refuses an existing destination.
        if verify_candidates and name in CANDIDATE_TARGETS_KEYS:
            status, sha = verify_candidate(root, name)
            if status == "APPROVED_PIN":
                print("Verified approved binary", name, sha)
            else:
                print(
                    "Verified LOCAL CANDIDATE (owner enrollment required before production trust)",
                    name,
                    sha,
                )
        else:
            verify(target, digest)
            print("Verified", name, digest)


CANDIDATE_TARGETS_KEYS = frozenset(CANDIDATE_SPECS)


def _find_csc() -> str | None:
    win = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    csc = Path(win) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    return str(csc) if csc.is_file() else None


def _default_policy_dir() -> Path:
    common = os.environ.get("ProgramData") or os.environ.get("ALLUSERSPROFILE") or r"C:\ProgramData"
    return Path(common) / "AI-Assistant" / "Policy"


def run_preflight(
    project_root: Path,
    *,
    store: Path | None = None,
    policy_dir: Path | None = None,
) -> dict[str, Any]:
    """Read-only Phase 2 dependency, artifact, enrollment, provider, and voice preflight.

    Never opens or prints `.env` secret contents and never mutates host files or WFP policy.
    """
    vendor = project_root / "vendor"
    resolved_store = default_model_store() if store is None else store
    resolved_policy = _default_policy_dir() if policy_dir is None else policy_dir

    try:
        comtypes_ver: str | None = pkg_version("comtypes")
    except PackageNotFoundError:
        comtypes_ver = None

    dependencies: dict[str, Any] = {
        "python_version": ".".join(str(p) for p in sys.version_info[:3]),
        "uv_available": bool(shutil.which("uv")),
        "pwsh_available": bool(shutil.which("pwsh")),
        "powershell_5_1_available": bool(shutil.which("powershell")),
        "comtypes_version": comtypes_ver,
        "comtypes_pinned_1_5_0": comtypes_ver == "1.5.0",
        "pywin32_available": find_spec("win32com") is not None,
        "dotnet_csc_available": _find_csc() is not None,
        "llvm_mingw_available": any(vendor.glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe")),
        "cmake_available": any(vendor.glob("cmake-*/bin/cmake.exe")),
        "ninja_available": any(vendor.glob("ninja-*/ninja.exe")),
        "llama_cpp_source_available": (vendor / "llama.cpp-b6000").is_dir(),
        "whisper_cpp_source_available": (vendor / "whisper.cpp-v1.8.4-src").is_dir(),
    }

    artifacts: dict[str, Any] = {}
    for rel, pin in PINS.items():
        target = vendor / rel
        if not target.is_file():
            artifacts[rel] = {"status": "MISSING", "sha256": None, "production_trusted": False}
            continue
        with target.open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        if actual == pin:
            artifacts[rel] = {
                "status": "TRUSTED_APPROVED_PIN",
                "sha256": actual,
                "production_trusted": True,
            }
        elif rel in CANDIDATE_TARGETS_KEYS:
            try:
                _, cand_sha = verify_candidate(vendor, rel)
                artifacts[rel] = {
                    "status": "LOCAL_CANDIDATE_UNTRUSTED",
                    "sha256": cand_sha,
                    "production_trusted": False,
                }
            except ValueError as exc:
                artifacts[rel] = {
                    "status": "HASH_MISMATCH",
                    "sha256": actual,
                    "production_trusted": False,
                    "detail": str(exc),
                }
        else:
            artifacts[rel] = {
                "status": "HASH_MISMATCH",
                "sha256": actual,
                "production_trusted": False,
            }

    models: dict[str, Any] = {}
    for key in DIRECT_EVAL_PROFILE_KEYS:
        prof = get_direct_chat_profile(key).profile
        if resolved_store is None or not resolved_store.is_dir():
            models[prof.model] = {"status": "MISSING", "sha256": None}
            continue
        try:
            inv = inspect_inventory(resolved_store, prof.model, hash_blobs=False)
            blob_status = (
                "VERIFIED" if inv.model_sha256 == prof.artifact_sha256 else "HASH_MISMATCH"
            )
            models[prof.model] = {
                "status": blob_status,
                "sha256": inv.model_sha256,
                "recommended_shortlist": prof.model in RECOMMENDED_DIRECT_SHORTLIST,
            }
        except GatewayError:
            models[prof.model] = {"status": "MISSING", "sha256": None}

    evidence_dir = resolved_policy / "evidence"
    evidence_files = (
        sorted(p.name for p in evidence_dir.glob("*.json")) if evidence_dir.is_dir() else []
    )
    enrollment: dict[str, Any] = {
        "policy_dir_exists": resolved_policy.is_dir(),
        "policy_verifier_installed": (resolved_policy / "PolicyVerifier.exe").is_file(),
        "owner_cert_installed": (resolved_policy / "owner.cer").is_file(),
        "direct_manifest_installed": (resolved_policy / "direct.json").is_file(),
        "direct_worker_enrolled": (resolved_policy / "DirectQ25" / "DirectWorker.exe").is_file()
        and (resolved_policy / "DirectQ25" / "model.gguf").is_file(),
        "voice_enrollment_installed": (resolved_policy / "voice-enrollment.json").is_file(),
        "evidence_files_present": evidence_files,
        "legacy_wfp_policy_installed": False,
    }

    # Check only existence of .env (never read or inspect secret values).
    configuration: dict[str, Any] = {
        "env_file_exists": (project_root / ".env").is_file(),
        "env_secrets_inspected": False,
        "process_app_env": os.environ.get("APP_ENV", "default"),
        "process_enable_live_chat": os.environ.get("ENABLE_LIVE_CHAT", "false"),
        "process_allow_local_voice": os.environ.get("ALLOW_LOCAL_VOICE", "false"),
    }

    direct_eval_ready = artifacts.get("direct-worker/DirectWorker.exe", {}).get("status") in {
        "TRUSTED_APPROVED_PIN",
        "LOCAL_CANDIDATE_UNTRUSTED",
    } and any(models.get(m, {}).get("status") == "VERIFIED" for m in RECOMMENDED_DIRECT_SHORTLIST)
    direct_prod_ready = (
        artifacts.get("direct-worker/DirectWorker.exe", {}).get("status") == "TRUSTED_APPROVED_PIN"
        and enrollment["policy_verifier_installed"]
        and enrollment["owner_cert_installed"]
        and enrollment["direct_manifest_installed"]
        and enrollment["direct_worker_enrolled"]
    )
    providers: dict[str, str] = {
        "mock": "READY",
        "direct_evaluation": "READY" if direct_eval_ready else "MISSING_ARTIFACTS_OR_MODELS",
        "direct_production": "READY" if direct_prod_ready else "HOST_COMMISSIONING_REQUIRED",
        "ollama_legacy": "DISABLED_WFP_UNCOMMISSIONED",
        "cloud": "CONFIGURED_REQUIRES_EXPLICIT_CONSENT"
        if configuration["env_file_exists"]
        else "DISABLED_MISSING_ENV",
    }

    whisper_ready = artifacts.get("whisper-cpp-v1.8.4-lpac/whisper-cli.exe", {}).get("status") in {
        "TRUSTED_APPROVED_PIN",
        "LOCAL_CANDIDATE_UNTRUSTED",
    }
    tiny_ready = (
        artifacts.get("whisper-cpp-v1.8.4/ggml-tiny.en.bin", {}).get("status")
        == "TRUSTED_APPROVED_PIN"
    )
    base_ready = (
        artifacts.get("whisper-cpp-v1.8.4/ggml-base.en.bin", {}).get("status")
        == "TRUSTED_APPROVED_PIN"
    )
    sapi_ready = artifacts.get("sapi-host-native/SapiHostNative.exe", {}).get("status") in {
        "TRUSTED_APPROVED_PIN",
        "LOCAL_CANDIDATE_UNTRUSTED",
    }
    voice: dict[str, Any] = {
        "recommended_model": RECOMMENDED_VOICE_MODEL,
        "comtypes_ready": dependencies["comtypes_pinned_1_5_0"],
        "whisper_lpac_ready": whisper_ready,
        "tiny_model_ready": tiny_ready,
        "base_model_ready": base_ready,
        "sapi_host_ready": sapi_ready,
        "enrolled": bool(enrollment["voice_enrollment_installed"]),
        "input_ready_production": bool(
            dependencies["comtypes_pinned_1_5_0"]
            and whisper_ready
            and tiny_ready
            and enrollment["voice_enrollment_installed"]
            and enrollment["policy_verifier_installed"]
        ),
        "playback_ready_production": bool(
            sapi_ready
            and enrollment["voice_enrollment_installed"]
            and enrollment["policy_verifier_installed"]
        ),
    }

    next_steps: list[str] = []
    if not dependencies["comtypes_pinned_1_5_0"]:
        next_steps.append("Run: uv sync --locked --offline --extra desktop-uia --extra voice-win")
    for rel, info in artifacts.items():
        if info["status"] == "MISSING":
            next_steps.append(f"Restore {rel} using --approved-kit or portable source build.")
        elif info["status"] == "LOCAL_CANDIDATE_UNTRUSTED":
            next_steps.append(
                f"Candidate {rel} requires owner CMS enrollment in %ProgramData% "
                "(build manifest grants zero trust)."
            )
    for model_name, info in models.items():
        if info["status"] != "VERIFIED":
            next_steps.append(f"Verify/pull local model {model_name} via approved provisioning.")
    if not direct_prod_ready:
        next_steps.append(
            "Run personal-host commissioning: scripts/Commission-PersonalLaptop.ps1 "
            "-Mode Stage -> owner sign -> Install"
        )
    if not voice["enrolled"]:
        next_steps.append(
            f"Enroll {RECOMMENDED_VOICE_MODEL} voice-enrollment.json and complete "
            "physical VOICE-02 on personal host."
        )
    if not configuration["env_file_exists"]:
        next_steps.append(
            "Optional cloud / Unified online mode: configure .env (never commit to Git)."
        )

    return {
        "dependencies": dependencies,
        "artifacts": artifacts,
        "models": models,
        "enrollment": enrollment,
        "configuration": configuration,
        "providers": providers,
        "voice": voice,
        "next_steps": next_steps,
    }


def _print_preflight(report: dict[str, Any]) -> None:
    print("=== Phase 2 Provisioning & Readiness Preflight ===")
    deps = report["dependencies"]
    print(
        f"Dependencies: python={deps['python_version']} comtypes={deps['comtypes_version']} "
        f"uv={deps['uv_available']} csc={deps['dotnet_csc_available']} "
        f"llvm_mingw={deps['llvm_mingw_available']}"
    )
    print("Artifacts:")
    for rel, info in report["artifacts"].items():
        print(f"  - {rel}: {info['status']} ({info['sha256'] or 'none'})")
    print("Models:")
    for name, info in report["models"].items():
        tag = " [shortlist]" if info.get("recommended_shortlist") else ""
        print(f"  - {name}{tag}: {info['status']}")
    enr = report["enrollment"]
    print(
        f"Protected Enrollment: dir={enr['policy_dir_exists']} "
        f"verifier={enr['policy_verifier_installed']} "
        f"cert={enr['owner_cert_installed']} direct={enr['direct_manifest_installed']} "
        f"voice={enr['voice_enrollment_installed']} legacy_wfp={enr['legacy_wfp_policy_installed']}"
    )
    cfg = report["configuration"]
    print(
        f"Configuration: env_file_exists={cfg['env_file_exists']} "
        f"secrets_inspected={cfg['env_secrets_inspected']}"
    )
    print("Providers:", ", ".join(f"{k}={v}" for k, v in report["providers"].items()))
    v = report["voice"]
    print(
        f"Voice (recommended={v['recommended_model']}): whisper={v['whisper_lpac_ready']} "
        f"tiny={v['tiny_model_ready']} base={v['base_model_ready']} sapi={v['sapi_host_ready']} "
        f"enrolled={v['enrolled']} input_prod={v['input_ready_production']} "
        f"playback_prod={v['playback_ready_production']}"
    )
    if report["next_steps"]:
        print("Next steps:")
        for step in report["next_steps"]:
            print(f"  * {step}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--approved-kit", type=Path)
    parser.add_argument(
        "--verify-candidates",
        action="store_true",
        help=(
            "Verify independently built local binaries via build-manifest provenance "
            "without trusting them as approved production pins."
        ),
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="Run read-only dependency, artifact, enrollment, provider, and voice preflight.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output for --preflight.",
    )
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[1]
    if args.preflight:
        report = run_preflight(project_root)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_preflight(report)
        raise SystemExit(0)
    store = default_model_store()
    if not store:
        parser.error("Existing model store unavailable.")
    for key in DIRECT_EVAL_PROFILE_KEYS:
        profile = get_direct_chat_profile(key).profile
        inventory = inspect_inventory(store, profile.model, hash_blobs=True)
        if inventory.model_sha256 != profile.artifact_sha256:
            parser.error(f"Unexpected weights for {key}")
        print("Verified", key, inventory.model_sha256)
    provision(
        project_root / "vendor",
        args.approved_kit.resolve(strict=True) if args.approved_kit else None,
        verify_candidates=args.verify_candidates,
    )
