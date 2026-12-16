"""Build static, manifest-free whisper-cli.exe v1.8.4 for zero-capability Windows LPAC."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

_WHISPER_TAG = "v1.8.4"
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
    c_compiler = llvm_bin / "x86_64-w64-mingw32-clang.exe"
    objdump = llvm_bin / "llvm-objdump.exe"
    tool_paths = os.pathsep.join(
        (str(llvm_bin), str(ninja_path.parent), os.environ.get("PATH", ""))
    )
    build_env = {**os.environ, "PATH": tool_paths}

    cache = root / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    build = Path(mkdtemp(prefix="whisper-lpac-build-", dir=cache))

    cxx_flags = "-include new -include algorithm -include cstdlib -O3"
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
            f"-DCMAKE_MAKE_PROGRAM={ninja_path}",
            f"-DCMAKE_C_COMPILER={c_compiler}",
            f"-DCMAKE_CXX_COMPILER={clang_path}",
            f"-DCMAKE_CXX_FLAGS={cxx_flags}",
            "-DCMAKE_EXE_LINKER_FLAGS=-static",
            "-DBUILD_SHARED_LIBS=OFF",
            "-DGGML_OPENMP=OFF",
            "-DGGML_NATIVE=OFF",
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

    final_image = built_image
    if args.output_dir is not None:
        out_dir = args.output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        final_image = out_dir / "whisper-cli.exe"
        shutil.copy2(built_image, final_image)

    print(
        json.dumps(
            {
                "release": _WHISPER_TAG,
                "image": str(final_image),
                "sha256": hashlib.sha256(final_image.read_bytes()).hexdigest(),
                "bytes": final_image.stat().st_size,
                "pe_arch": pe_arch,
                "compiler": compiler_info,
                "manifest_embedded": False,
                "dll_imports": dlls,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
