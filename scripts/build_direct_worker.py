"""Build the reviewed offline worker using MSVC x64 or portable LLVM-MinGW UCRT x64."""

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

try:
    from scripts._native_repro import (
        SOURCE_DATE_EPOCH,
        compute_tree_sha,
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )
except ImportError:
    from _native_repro import (
        SOURCE_DATE_EPOCH,
        compute_tree_sha,
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )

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
    wrapper_source = (root / "native" / "direct-worker" / "main.cpp").resolve(strict=True)
    wrapper_sha = sha256_file(wrapper_source)
    cmake_extra: list[str] = []
    if not (source / ".git").exists():
        tree_sha = compute_tree_sha(git_exe, source)
        if tree_sha != _EXPECTED_TREE_SHA:
            parser.error(f"Source tree SHA mismatch: {tree_sha} != {_EXPECTED_TREE_SHA}")
        cmake_extra.append(f"-DLLAMA_SOURCE_TREE_SHA={tree_sha}")
    else:
        tree_sha = _EXPECTED_TREE_SHA

    cache = root / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    build = Path(mkdtemp(prefix="direct-", dir=cache))
    repro_flags: list[str] = []
    cmake_version = "unknown"
    ninja_version = "unknown"

    try:
        if use_msvc:
            cmake_exe = shutil.which("cmake")
            if not cmake_exe or not shutil.which("cl") or not shutil.which("dumpbin"):
                parser.error("Requires VS 2022 x64 developer environment and SDK.")
            repro_flags = ["/experimental:deterministic"]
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
                    f"-DDIRECT_REPRO_FLAGS={' '.join(repro_flags)}",
                    *cmake_extra,
                ],
                check=True,
                timeout=300,
            )
            subprocess.run(
                [
                    cmake_exe,
                    "--build",
                    str(build),
                    "--config",
                    "Release",
                    "--target",
                    "DirectWorker",
                ],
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
            cmake_path = _find_vendor_tool(vendor, "cmake-*", Path("bin/cmake.exe")) or (
                Path(shutil.which("cmake") or "") if shutil.which("cmake") else None
            )
            ninja_path = _find_vendor_tool(vendor, "ninja-*", Path("ninja.exe")) or (
                Path(shutil.which("ninja") or "") if shutil.which("ninja") else None
            )
            clang_path = _find_vendor_tool(
                vendor, "llvm-mingw-*", Path("bin/x86_64-w64-mingw32-clang++.exe")
            ) or (Path(shutil.which("clang++") or "") if shutil.which("clang++") else None)
            if not cmake_path or not ninja_path or not clang_path:
                parser.error(
                    "Requires MSVC x64 or portable CMake + Ninja + LLVM-MinGW UCRT x64 in vendor/."
                )
            llvm_bin = clang_path.parent
            llvm_root = llvm_bin.parent
            c_compiler = llvm_bin / "x86_64-w64-mingw32-clang.exe"
            objdump = llvm_bin / "llvm-objdump.exe"
            build_env = reproducible_build_env(
                os.environ,
                path_entries=(llvm_bin, ninja_path.parent),
                ceiling_dirs=(vendor, source.parent),
            )
            repro_flags = prefix_map_flags(
                [
                    (source, "/src/llama.cpp"),
                    (root / "native" / "direct-worker", "/src/direct-worker"),
                    (build, "/build"),
                    (llvm_root, "/toolchain"),
                    (root, "/repo"),
                ]
            )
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
                    f"-DDIRECT_REPRO_FLAGS={' '.join(repro_flags)}",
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
            cmake_version = subprocess.check_output(
                [str(cmake_path), "--version"], env=build_env, text=True, timeout=15
            ).splitlines()[0]
            ninja_version = subprocess.check_output(
                [str(ninja_path), "--version"], env=build_env, text=True, timeout=15
            ).strip()
            sdk_info = f"llvm-mingw-ucrt ({llvm_root.name})"

        if any(dll.casefold() in _FORBIDDEN_IMPORTS for dll in dlls):
            raise RuntimeError(f"Forbidden network DLL import detected: {dlls}")

        final_image = built_image
        if args.output_dir is not None:
            out_dir = args.output_dir.resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            final_image = out_dir / "DirectWorker.exe"
            shutil.copy2(built_image, final_image)

        metadata: dict[str, object] = {
            "kind": "reproducible_candidate",
            "binary": "DirectWorker.exe",
            "image": str(final_image),
            "sha256": sha256_file(final_image),
            "bytes": final_image.stat().st_size,
            "pe_arch": pe_arch,
            "sdk": sdk_info,
            "compiler": compiler_info,
            "cmake": cmake_version,
            "ninja": ninja_version,
            "upstream_source_tree_sha": tree_sha,
            "wrapper_source_sha256": wrapper_sha,
            "source_date_epoch": SOURCE_DATE_EPOCH,
            "reproducible_flags": repro_flags,
            "manifest_embedded": b"urn:schemas-microsoft-com:asm" in final_image.read_bytes(),
            "dll_imports": dlls,
        }
        manifest_path = write_build_manifest(final_image, metadata)
        metadata["manifest"] = str(manifest_path)
        print(json.dumps(metadata, indent=2))
    finally:
        if args.output_dir is not None:
            shutil.rmtree(build, ignore_errors=True)


if __name__ == "__main__":
    main()
