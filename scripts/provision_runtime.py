"""Verify portable Phase 2 runtime, optionally restore missing files from an approved kit."""

import argparse
import json
import shutil
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import DIRECT_EVAL_PROFILE_KEYS, get_direct_chat_profile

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
    args = parser.parse_args()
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
        Path(__file__).resolve().parents[1] / "vendor",
        args.approved_kit.resolve(strict=True) if args.approved_kit else None,
        verify_candidates=args.verify_candidates,
    )
