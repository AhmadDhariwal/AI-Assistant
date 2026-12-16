"""Build the reviewed offline worker using MSVC x64 or portable LLVM-MinGW UCRT x64."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

_EXPECTED_TREE_SHA = "e0e292716bb9ca7f2c1feeb48c64a97f1784403a"
_FORBIDDEN_IMPORTS = {
    "ws2_32.dll",
    "winhttp.dll",
    "wininet.dll",
    "dnsapi.dll",
    "mswsock.dll",
    "libc++.dll",
    "libwinpthread-1.dll",
}


def _find_vendor_tool(vendor: Path, pattern: str, rel_exe: Path) -> Path | None:
    if not vendor.is_dir():
        return None
    for candidate in sorted(vendor.glob(pattern)):
        exe = candidate / rel_exe
        if exe.is_file():
            return exe
    return None


def _compute_tree_sha(git_exe: str, source: Path) -> str:
    with TemporaryDirectory(prefix="llama-tree-") as tmp:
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


def _parse_llvm_objdump_imports(output: str) -> tuple[str, list[str]]:
    arch = "unknown"
    imports: list[str] = []
    for line in output.splitlines():
        if "file format" in line:
            arch = line.strip()
        m = re.match(r"^\s*DLL Name:\s*(.+)$", line)
        if m:
            imports.append(m.group(1).strip())
    return arch, imports


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--toolchain", choices=["auto", "msvc", "llvm-mingw"], default="auto")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    vendor = root / "vendor"
    git_exe = shutil.which("git")
    if not git_exe:
        parser.error("git is required to verify source provenance.")

    use_msvc = args.toolchain == "msvc" or (
        args.toolchain == "auto"
        and bool(shutil.which("cl") and shutil.which("dumpbin"))
        and os.getenv("VSCMD_ARG_TGT_ARCH") == "x64"
        and bool(os.getenv("WindowsSDKVersion"))
    )

    source = args.source.resolve(strict=True)
    cmake_extra: list[str] = []
    if not (source / ".git").exists():
        tree_sha = _compute_tree_sha(git_exe, source)
        if tree_sha != _EXPECTED_TREE_SHA:
            parser.error(f"Source tree SHA mismatch: {tree_sha} != {_EXPECTED_TREE_SHA}")
        cmake_extra.append(f"-DLLAMA_SOURCE_TREE_SHA={tree_sha}")

    cache = root / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    build = Path(mkdtemp(prefix="direct-", dir=cache))

    if use_msvc:
        cmake_exe = shutil.which("cmake")
        if not cmake_exe or not shutil.which("cl") or not shutil.which("dumpbin"):
            parser.error("Requires VS 2022 x64 developer environment and SDK.")
        subprocess.run(
            [
                cmake_exe,
                "-S",
                str(root / "native/direct-worker"),
                "-B",
                str(build),
                "-G",
                "Visual Studio 17 2022",
                "-A",
                "x64",
                "-T",
                "v143",
                f"-DLLAMA_SOURCE={source}",
                *cmake_extra,
            ],
            check=True,
            timeout=300,
        )
        subprocess.run(
            [cmake_exe, "--build", str(build), "--config", "Release", "--target", "DirectWorker"],
            check=True,
            timeout=3600,
        )
        built_image = build / "Release/DirectWorker.exe"
        imports_text = subprocess.check_output(
            ["dumpbin", "/dependents", str(built_image)], text=True, timeout=30
        )
        compiler_info = f"MSVC {os.environ['VCToolsVersion']}"
        sdk_info = os.environ["WindowsSDKVersion"]
        pe_arch = "x64"
        dlls = re.findall(r"^\s+([A-Za-z0-9_.-]+\.dll)\s*$", imports_text, flags=re.MULTILINE)
    else:
        cmake_path = (
            Path(shutil.which("cmake") or "")
            if shutil.which("cmake")
            else _find_vendor_tool(vendor, "cmake-*", Path("bin/cmake.exe"))
        )
        ninja_path = (
            Path(shutil.which("ninja") or "")
            if shutil.which("ninja")
            else _find_vendor_tool(vendor, "ninja-*", Path("ninja.exe"))
        )
        clang_path = (
            Path(shutil.which("clang++") or "")
            if shutil.which("clang++")
            else _find_vendor_tool(
                vendor, "llvm-mingw-*", Path("bin/x86_64-w64-mingw32-clang++.exe")
            )
        )
        if not cmake_path or not ninja_path or not clang_path:
            parser.error(
                "Requires MSVC x64 or portable CMake + Ninja + LLVM-MinGW UCRT x64 in vendor/."
            )
        llvm_bin = clang_path.parent
        c_compiler = llvm_bin / "x86_64-w64-mingw32-clang.exe"
        objdump = llvm_bin / "llvm-objdump.exe"
        tool_paths = os.pathsep.join(
            (str(llvm_bin), str(ninja_path.parent), os.environ.get("PATH", ""))
        )
        build_env = {**os.environ, "PATH": tool_paths}
        subprocess.run(
            [
                str(cmake_path),
                "-S",
                str(root / "native/direct-worker"),
                "-B",
                str(build),
                "-G",
                "Ninja",
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DCMAKE_MAKE_PROGRAM={ninja_path}",
                f"-DCMAKE_C_COMPILER={c_compiler}",
                f"-DCMAKE_CXX_COMPILER={clang_path}",
                f"-DLLAMA_SOURCE={source}",
                *cmake_extra,
            ],
            env=build_env,
            check=True,
            timeout=300,
        )
        subprocess.run(
            [str(cmake_path), "--build", str(build), "--target", "DirectWorker"],
            env=build_env,
            check=True,
            timeout=3600,
        )
        built_image = build / "DirectWorker.exe"
        imports_text = subprocess.check_output(
            [str(objdump), "-p", str(built_image)], env=build_env, text=True, timeout=30
        )
        pe_arch, dlls = _parse_llvm_objdump_imports(imports_text)
        compiler_info = subprocess.check_output(
            [str(clang_path), "--version"], env=build_env, text=True, timeout=15
        ).splitlines()[0]
        sdk_info = f"llvm-mingw-ucrt ({llvm_bin.parent.name})"

    if any(dll.casefold() in _FORBIDDEN_IMPORTS for dll in dlls):
        raise RuntimeError(f"Forbidden network DLL import detected: {dlls}")

    final_image = built_image
    if args.output_dir is not None:
        out_dir = args.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        final_image = out_dir / "DirectWorker.exe"
        shutil.copy2(built_image, final_image)

    print(
        json.dumps(
            dict(
                image=str(final_image),
                sha256=hashlib.sha256(final_image.read_bytes()).hexdigest(),
                bytes=final_image.stat().st_size,
                pe_arch=pe_arch,
                sdk=sdk_info,
                compiler=compiler_info,
                dll_imports=dlls,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
