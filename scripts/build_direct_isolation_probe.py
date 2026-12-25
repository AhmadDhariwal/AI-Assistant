"""Build the fixed qualification-only loopback probe, never an inference worker."""

import argparse
import subprocess
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    compiler = next((root / "vendor").glob("llvm-mingw-*/bin/x86_64-w64-mingw32-clang++.exe"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(compiler),
            "-O2",
            "-static",
            "-Wl,--no-insert-timestamp",
            "-Wl,--build-id=none",
            str(root / "native/direct-worker/isolation_probe.cpp"),
            "-lws2_32",
            "-o",
            str(args.output),
        ],
        check=True,
        timeout=90,
    )


if __name__ == "__main__":
    main()
