"""Shared deterministic build flags, environment, and provenance manifest helpers."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

SOURCE_DATE_EPOCH = "1704067200"
ZERO_AR_DATE = "1"
REPRODUCIBLE_LINKER_FLAGS = ("-Wl,--no-insert-timestamp", "-Wl,--build-id=none")


def compute_tree_sha(git_exe: str, source: Path) -> str:
    """Compute canonical Git tree hash of a vendored upstream source directory."""
    with TemporaryDirectory(prefix="src-tree-") as tmp:
        tmp_path = Path(tmp)
        git_dir = tmp_path / "git"
        idx = tmp_path / "index"
        subprocess.run(
            [git_exe, "-c", "core.autocrlf=false", "init", "--bare", str(git_dir)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        env = {
            **os.environ,
            "GIT_DIR": str(git_dir),
            "GIT_WORK_TREE": str(source),
            "GIT_INDEX_FILE": str(idx),
        }
        subprocess.run(
            [git_exe, "-c", "core.autocrlf=false", "add", "--all", "--force"],
            env=env,
            check=True,
            capture_output=True,
            timeout=120,
        )
        return (
            subprocess.check_output([git_exe, "write-tree"], env=env, text=True, timeout=60)
            .strip()
            .lower()
        )


def prefix_map_flags(mappings: list[tuple[Path, str]]) -> list[str]:
    """Return compiler prefix-map flags normalizing both backslash and forward-slash paths."""
    flags: list[str] = []
    seen: set[str] = set()
    for raw_path, alias in mappings:
        candidates: list[str] = []
        for candidate in (raw_path, raw_path.resolve()):
            for text in (str(candidate), candidate.as_posix()):
                if text not in seen:
                    seen.add(text)
                    candidates.append(text)
        for text in candidates:
            flags.append(f"-ffile-prefix-map={text}={alias}")
            flags.append(f"-fdebug-prefix-map={text}={alias}")
            flags.append(f"-fmacro-prefix-map={text}={alias}")
    return flags


def reproducible_build_env(
    base_env: dict[str, str],
    *,
    path_entries: tuple[Path, ...],
    ceiling_dirs: tuple[Path, ...],
) -> dict[str, str]:
    """Construct a deterministic build environment isolated from parent Git discovery."""
    env = dict(base_env)
    joined_path = os.pathsep.join(
        (*[str(entry) for entry in path_entries], base_env.get("PATH", ""))
    )
    env["PATH"] = joined_path
    env["SOURCE_DATE_EPOCH"] = SOURCE_DATE_EPOCH
    env["ZERO_AR_DATE"] = ZERO_AR_DATE
    env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(
        dict.fromkeys(str(p.resolve()) for p in ceiling_dirs)
    )
    env["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "0"
    env["TZ"] = "UTC"
    env["LC_ALL"] = "C"
    return env


def write_build_manifest(binary_path: Path, metadata: dict[str, object]) -> Path:
    """Write canonical JSON build manifest next to an independently built binary."""
    manifest_path = binary_path.with_name(binary_path.name + ".build-manifest.json")
    manifest_path.write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return manifest_path


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
