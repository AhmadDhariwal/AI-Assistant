"""Stage the remote gateway for setup: own Python, h11, gateway code, phone page and WFP helper.

Writes only to a new output folder; needs no administrator rights or network, and never deletes.
It prints the SHA-256 of the file list. Setup checks that value, then every file, after copying.
"""

from __future__ import annotations

import argparse
import ctypes as c
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai_assistant.gateway.server import load_page  # noqa: E402
from ai_assistant.remote import SHARED  # noqa: E402

OUTPUT = ROOT / "vendor" / "remote-gateway"
PAGE = ROOT / "frontend" / "dist" / "phone" / "browser"
EXTENSIONS = ("_ctypes", "_queue", "_socket", "select", "unicodedata")
LIBRARIES = ("libffi-8.dll",)
# Not needed by the gateway, so not shipped.
SKIPPED = {
    "__pycache__",
    "asyncio",
    "concurrent",
    "ctypes/test",
    "distutils",
    "ensurepip",
    "idlelib",
    "lib2to3",
    "multiprocessing",
    "pydoc_data",
    "site-packages",
    "sqlite3",
    "test",
    "tkinter",
    "turtledemo",
    "unittest",
    "venv",
    "wsgiref",
    "xmlrpc",
}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def locked(name: str) -> tuple[str, str]:
    """Version and wheel hash from uv.lock. Only a locked package can be staged."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    package = next(item for item in lock["package"] if item["name"] == name)
    wheels = [item for item in package["wheels"] if item["url"].endswith("-none-any.whl")]
    if len(wheels) != 1:
        raise SystemExit(f"{name} does not have exactly one universal wheel in uv.lock.")
    return package["version"], wheels[0]["hash"]


def stage_python(target: Path) -> None:
    base = Path(sys.base_prefix)
    target.mkdir()
    for name in ("python.exe", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copyfile(base / name, target / name)
    (target / "DLLs").mkdir()
    for name in (*(f"{item}.pyd" for item in EXTENSIONS), *LIBRARIES):
        shutil.copyfile(base / "DLLs" / name, target / "DLLs" / name)

    def skip(folder: str, names: list[str]) -> set[str]:
        relative = Path(folder).relative_to(base / "Lib").as_posix()
        return {name for name in names if name in SKIPPED or f"{relative}/{name}" in SKIPPED}

    shutil.copytree(base / "Lib", target / "Lib", ignore=skip, copy_function=shutil.copyfile)
    # This file fixes the search path. Python then ignores PYTHON* variables, the registry, the
    # user's folders and site-packages.
    (target / "python312._pth").write_text("Lib\nDLLs\n..\\app\n", encoding="ascii")


def stage_app(target: Path) -> None:
    version, digest = locked("h11")
    requirement = target.parent / "h11.txt"
    requirement.write_text(f"h11=={version} --hash={digest}\n", encoding="ascii")
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is required to stage the locked package.")
    options = "--quiet --offline --no-deps --require-hashes --link-mode copy".split()
    subprocess.run(
        [uv, "pip", "install", *options, "--python", sys.executable]
        + ["--target", str(target), "--requirement", str(requirement)],
        check=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    requirement.unlink()
    (target / ".lock").unlink(missing_ok=True)
    source = ROOT / "src" / "ai_assistant"
    shared = [f"remote/{name}.py" for name in SHARED]
    gateway = [f"gateway/{path.name}" for path in sorted((source / "gateway").glob("*.py"))]
    for name in ("__init__.py", "remote/__init__.py", *shared, *gateway):
        destination = target / "ai_assistant" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, destination)


def stage_page(target: Path) -> None:
    """The production build of the phone page. The gateway serves only these files."""
    target.mkdir()
    for path in sorted(PAGE.iterdir()):
        shutil.copyfile(path, target / path.name)
    load_page(target)  # The gateway's own check of names and size.


def build_helper(target: Path) -> None:
    system = c.create_unicode_buffer(1024)
    if not 0 < c.WinDLL("kernel32").GetWindowsDirectoryW(system, len(system)) < len(system):
        raise SystemExit("Cannot resolve the Windows directory.")
    framework = Path(system.value) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    names = ("mscorlib", "System", "System.Core", "System.Web.Extensions")
    options = "/noconfig /nostdlib /nologo /target:exe /platform:x64 /langversion:5 /optimize+"
    subprocess.run(
        [str(framework / "csc.exe"), *options.split(), "/debug-", "/warnaserror+", f"/out:{target}"]
        + [f"/reference:{framework / name}.dll" for name in names]
        + [str(ROOT / "native" / "remote-policy-enforcer" / "Program.cs")],
        check=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    output = parser.parse_args().output_dir.resolve()
    if os.name != "nt" or sys.version_info[:2] != (3, 12):
        parser.error("Staging needs Windows and Python 3.12.")
    if output.exists():
        parser.error(f"{output} already exists. Remove it yourself, or choose another folder.")
    if not PAGE.is_dir():
        parser.error("Build the phone page first: npm run build in frontend.")
    output.mkdir(parents=True)
    stage_python(output / "runtime")
    stage_app(output / "app")
    stage_page(output / "app" / "ai_assistant" / "gateway" / "web")
    build_helper(output / "RemotePolicyEnforcer.exe")
    files = {
        path.relative_to(output).as_posix(): sha256(path)
        for path in sorted(output.rglob("*"))
        if path.is_file()
    }
    manifest = output / "manifest.json"
    content = {"schema": 1, "python": sys.version.split()[0], "files": files}
    manifest.write_text(json.dumps(content, indent=1) + "\n", encoding="ascii", newline="\n")
    size = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    print(f"{len(files)} files, {size / 1e6:.1f} MB, {output}")
    print(f"ManifestSha256 {sha256(manifest)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
