"""Build PolicyVerifier.exe with the Windows .NET Framework x64 compiler."""

import argparse
import ctypes as c
import hashlib
import os
import subprocess
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    options = parser.parse_args()
    if os.name != "nt":
        parser.error("The verifier build requires Windows and .NET Framework 4.8.")
    system = c.create_unicode_buffer(1024)
    if not 0 < c.WinDLL("kernel32").GetWindowsDirectoryW(system, len(system)) < len(system):
        parser.error("Cannot resolve the Windows directory.")
    framework = Path(system.value) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    compiler = framework / "csc.exe"
    libraries = tuple(
        framework / f"{name}.dll"
        for name in (
            "mscorlib",
            "System",
            "System.Core",
            "System.Management",
            "System.Security",
            "System.Web.Extensions",
        )
    )
    if not all(path.is_file() for path in (compiler, *libraries)):
        parser.error("The .NET Framework x64 compiler and reference files are unavailable.")
    checkout = Path(__file__).resolve().parents[1]
    sources = sorted((checkout / "native" / "policy-verifier").glob("*.cs"))
    output = (
        options.output_dir or (checkout / ".pytest_cache" / "policy-verifier-build")
    ).resolve()
    output.mkdir(parents=True, exist_ok=True)
    executable = output / "PolicyVerifier.exe"
    result = subprocess.run(
        [
            str(compiler),
            "/noconfig",
            "/nostdlib",
            "/nologo",
            "/target:exe",
            "/platform:x64",
            "/langversion:5",
            "/optimize+",
            "/debug-",
            "/warnaserror+",
            f"/out:{executable}",
            *(f"/reference:{path}" for path in libraries),
            *(str(source) for source in sources),
        ],
        cwd=checkout,
        check=False,
        timeout=60,
    )
    if result.returncode != 0:
        return result.returncode
    with executable.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(f"{digest}  {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
