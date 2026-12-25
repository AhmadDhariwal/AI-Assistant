"""Build static, manifest-free whisper-cli.exe v1.8.4 for zero-capability Windows LPAC."""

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
        REPRODUCIBLE_LINKER_FLAGS,
        SOURCE_DATE_EPOCH,
        compute_tree_sha,
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )
except ImportError:
    from _native_repro import (
        REPRODUCIBLE_LINKER_FLAGS,
        SOURCE_DATE_EPOCH,
        compute_tree_sha,
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )

_WHISPER_TAG = "v1.8.4"
_EXPECTED_TREE_SHA = "90d87778f13c6b203e83d5a46485d5555aa433f4"
_EXPECTED_FORBIDDEN_IMPORTS = {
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
    "libc++.dll",
    "libwinpthread-1.dll",
    "whisper.dll",
    "ggml.dll",
    "ggml-base.dll",
    "ggml-cpu.dll",
}


def _find_vendor_tool(vendor: Path, pattern: str, rel_exe: Path) -> Path | None:
    if not vendor.is_dir():
        return None
    for candidate in sorted(vendor.glob(pattern)):
        exe = candidate / rel_exe
        if exe.is_file():
            return exe
    return None


def parse_llvm_objdump_imports(output: str) -> tuple[str, list[str]]:
    arch = "unknown"
    imports: list[str] = []
    for line in output.splitlines():
        if "file format" in line:
            arch = line.strip()
        match = re.match(r"^\s*DLL Name:\s*(.+)$", line)
        if match:
            imports.append(match.group(1).strip())
    return arch, imports


def audit_lpac_whisper_binary(image: Path, imports_output: str) -> tuple[str, list[str]]:
    arch, dlls = parse_llvm_objdump_imports(imports_output)
    bad = [dll for dll in dlls if dll.casefold() in _EXPECTED_FORBIDDEN_IMPORTS]
    if bad:
        raise RuntimeError(f"Forbidden DLL imports in static LPAC whisper-cli.exe: {bad}")
    raw = image.read_bytes()
    if b"urn:schemas-microsoft-com:asm" in raw:
        raise RuntimeError("Unexpected embedded Win32 SxS manifest found in LPAC whisper-cli.exe.")
    return arch, dlls


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    vendor = root / "vendor"
    source = args.source.resolve(strict=True)
    cmake_root = source / "CMakeLists.txt"
    cli_src = source / "examples" / "cli" / "cli.cpp"
    if not cmake_root.is_file() or not cli_src.is_file():
        parser.error("whisper.cpp v1.8.4 source directory is incomplete.")
    if "VERSION 1.8.4" not in cmake_root.read_text(encoding="utf-8", errors="ignore"):
        parser.error(f"Expected whisper.cpp {_WHISPER_TAG} source in {source}.")

    cmake_path = _find_vendor_tool(vendor, "cmake-*", Path("bin/cmake.exe"))
    ninja_path = _find_vendor_tool(vendor, "ninja-*", Path("ninja.exe"))
    clang_path = _find_vendor_tool(
        vendor, "llvm-mingw-*", Path("bin/x86_64-w64-mingw32-clang++.exe")
    )
    if not cmake_path or not ninja_path or not clang_path:
        parser.error("Requires portable CMake + Ninja + LLVM-MinGW UCRT x64 in vendor/.")

    llvm_bin = clang_path.parent
    llvm_root = llvm_bin.parent
    c_compiler = llvm_bin / "x86_64-w64-mingw32-clang.exe"
    objdump = llvm_bin / "llvm-objdump.exe"
    git_exe = shutil.which("git")
    if not git_exe:
        parser.error("git is required to verify source provenance.")
    if not (source / ".git").exists():
        tree_sha = compute_tree_sha(git_exe, source)
        if tree_sha != _EXPECTED_TREE_SHA:
            parser.error(f"Source tree SHA mismatch: {tree_sha} != {_EXPECTED_TREE_SHA}")
    else:
        tree_sha = _EXPECTED_TREE_SHA

    build_env = reproducible_build_env(
        os.environ,
        path_entries=(llvm_bin, ninja_path.parent),
        ceiling_dirs=(vendor, source.parent),
    )

    cache = root / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    build = Path(mkdtemp(prefix="whisper-lpac-build-", dir=cache))
    repro_flags = prefix_map_flags(
        [
            (source, "/src/whisper.cpp"),
            (build, "/build"),
            (llvm_root, "/toolchain"),
            (root, "/repo"),
        ]
    )
    c_flags = " ".join(["-O3", "-DNDEBUG", *repro_flags])
    cxx_flags = " ".join(
        ["-include new", "-include algorithm", "-include cstdlib", "-O3", "-DNDEBUG", *repro_flags]
    )
    linker_flags = " ".join(["-static", *REPRODUCIBLE_LINKER_FLAGS])

    try:
        subprocess.run(
            [
                str(cmake_path),
                "-S",
                str(source),
                "-B",
                str(build),
                "-G",
                "Ninja",
                "-DCMAKE_BUILD_TYPE=Release",
                "-DCMAKE_DISABLE_FIND_PACKAGE_Git=TRUE",
                f"-DCMAKE_MAKE_PROGRAM={ninja_path}",
                f"-DCMAKE_C_COMPILER={c_compiler}",
                f"-DCMAKE_CXX_COMPILER={clang_path}",
                f"-DCMAKE_C_FLAGS={c_flags}",
                f"-DCMAKE_CXX_FLAGS={cxx_flags}",
                f"-DCMAKE_EXE_LINKER_FLAGS={linker_flags}",
                "-DBUILD_SHARED_LIBS=OFF",
                "-DGGML_OPENMP=OFF",
                "-DGGML_NATIVE=OFF",
                "-DGGML_SSE42=ON",
                "-DGGML_AVX=ON",
                "-DGGML_AVX2=ON",
                "-DGGML_FMA=ON",
                "-DGGML_F16C=ON",
                "-DWHISPER_BUILD_EXAMPLES=ON",
                "-DWHISPER_BUILD_TESTS=OFF",
                "-DWHISPER_BUILD_SERVER=OFF",
                "-DWHISPER_SDL2=OFF",
                "-DWHISPER_CURL=OFF",
            ],
            env=build_env,
            check=True,
            timeout=300,
        )
        subprocess.run(
            [str(cmake_path), "--build", str(build), "--target", "whisper-cli"],
            env=build_env,
            check=True,
            timeout=1800,
        )
        built_image = build / "bin" / "whisper-cli.exe"
        if not built_image.is_file():
            raise FileNotFoundError(f"Expected built executable at {built_image}")
        imports_text = subprocess.check_output(
            [str(objdump), "-p", str(built_image)], env=build_env, text=True, timeout=30
        )
        pe_arch, dlls = audit_lpac_whisper_binary(built_image, imports_text)
        compiler_info = subprocess.check_output(
            [str(clang_path), "--version"], env=build_env, text=True, timeout=15
        ).splitlines()[0]
        cmake_version = subprocess.check_output(
            [str(cmake_path), "--version"], env=build_env, text=True, timeout=15
        ).splitlines()[0]
        ninja_version = subprocess.check_output(
            [str(ninja_path), "--version"], env=build_env, text=True, timeout=15
        ).strip()

        final_image = built_image
        if args.output_dir is not None:
            out_dir = args.output_dir.resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            final_image = out_dir / "whisper-cli.exe"
            shutil.copy2(built_image, final_image)

        metadata: dict[str, object] = {
            "kind": "reproducible_candidate",
            "binary": "whisper-cli.exe",
            "release": _WHISPER_TAG,
            "image": str(final_image),
            "sha256": sha256_file(final_image),
            "bytes": final_image.stat().st_size,
            "pe_arch": pe_arch,
            "sdk": f"llvm-mingw-ucrt ({llvm_root.name})",
            "compiler": compiler_info,
            "cmake": cmake_version,
            "ninja": ninja_version,
            "upstream_source_tree_sha": tree_sha,
            "source_date_epoch": SOURCE_DATE_EPOCH,
            "cpu_baseline": "x86-64/AVX2/FMA/F16C",
            "reproducible_flags": [*repro_flags, *REPRODUCIBLE_LINKER_FLAGS],
            "manifest_embedded": False,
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
