"""Verify portable Phase 2 runtime, optionally restore missing files from an approved kit."""

import argparse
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


def verify(path: Path, digest: str) -> None:
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Unexpected SHA-256 for {path.name}")


def provision(root: Path, kit: Path | None) -> None:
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
        verify(target, digest)
        print("Verified", name, digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--approved-kit", type=Path)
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
    )
