"""Build native C++ SapiHostNative.exe using portable LLVM-MinGW UCRT x64."""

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
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )
except ImportError:
    from _native_repro import (
        REPRODUCIBLE_LINKER_FLAGS,
        SOURCE_DATE_EPOCH,
        prefix_map_flags,
        reproducible_build_env,
        sha256_file,
        write_build_manifest,
    )

_FORBIDDEN_IMPORTS = {
    "ws2_32.dll",
    "wsock32.dll",
    "winhttp.dll",
    "wininet.dll",
    "dnsapi.dll",
    "iphlpapi.dll",
    "mswsock.dll",
    "libc++.dll",
    "libwinpthread-1.dll",
}


def parse_llvm_objdump_imports(output: str) -> tuple[str, list[str]]:
    arch = "unknown"
    imports: list[str] = []
    for line in output.splitlines():
        if "file format" in line:
            arch = line.strip()
        m = re.match(r"^\s*DLL Name:\s*(.+)$", line)
        if m:
            imports.append(m.group(1).strip())
    return arch, imports


def audit_sapi_host_binary(image: Path, imports_output: str) -> tuple[str, list[str]]:
    arch, dlls = parse_llvm_objdump_imports(imports_output)
    bad = [dll for dll in dlls if dll.casefold() in _FORBIDDEN_IMPORTS]
    if bad:
        raise RuntimeError(f"Forbidden DLL imports in SapiHostNative.exe: {bad}")
    raw = image.read_bytes()
    if b"urn:schemas-microsoft-com:asm" in raw:
        raise RuntimeError("Unexpected Win32 SxS manifest found in SapiHostNative.exe.")
    return arch, dlls


def _find_clang(vendor: Path) -> Path | None:
    if not vendor.is_dir():
        return None
    for candidate in sorted(vendor.glob("llvm-mingw-*")):
        exe = candidate / "bin" / "x86_64-w64-mingw32-clang++.exe"
        if exe.is_file():
            return exe
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    if os.name != "nt":
        parser.error("SapiHostNative targets Windows x64.")
    root = Path(__file__).resolve().parents[1]
    vendor = root / "vendor"
    clangxx = _find_clang(vendor)
    if not clangxx:
        parser.error("Requires portable LLVM-MinGW UCRT x64 in vendor/.")
    llvm_bin = clangxx.parent
    llvm_root = llvm_bin.parent
    objdump = llvm_bin / "llvm-objdump.exe"
    source = (root / "native" / "sapi-host-cpp" / "main.cpp").resolve(strict=True)
    source_sha = sha256_file(source)

    cache = root / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    build = Path(mkdtemp(prefix="sapi-native-", dir=cache))
    built_image = build / "SapiHostNative.exe"
    env = reproducible_build_env(
        os.environ,
        path_entries=(llvm_bin,),
        ceiling_dirs=(vendor, root),
    )
    repro_flags = prefix_map_flags(
        [
            (source.parent, "/src/sapi-host-cpp"),
            (build, "/build"),
            (llvm_root, "/toolchain"),
            (root, "/repo"),
        ]
    )
    try:
        subprocess.run(
            [
                str(clangxx),
                "-std=c++20",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-static",
                *repro_flags,
                *REPRODUCIBLE_LINKER_FLAGS,
                str(source),
                "-o",
                str(built_image),
                "-lole32",
                "-loleaut32",
                "-luuid",
                "-lsapi",
                "-ladvapi32",
            ],
            env=env,
            check=True,
            timeout=120,
        )
        imports_text = subprocess.check_output(
            [str(objdump), "-p", str(built_image)], env=env, text=True, timeout=30
        )
        pe_arch, dlls = audit_sapi_host_binary(built_image, imports_text)
        compiler_info = subprocess.check_output(
            [str(clangxx), "--version"], env=env, text=True, timeout=15
        ).splitlines()[0]

        final_image = built_image
        if args.output_dir is not None:
            out_dir = args.output_dir.resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            final_image = out_dir / "SapiHostNative.exe"
            shutil.copy2(built_image, final_image)

        metadata: dict[str, object] = {
            "kind": "reproducible_candidate",
            "binary": "SapiHostNative.exe",
            "image": str(final_image),
            "sha256": sha256_file(final_image),
            "bytes": final_image.stat().st_size,
            "pe_arch": pe_arch,
            "sdk": f"llvm-mingw-ucrt ({llvm_root.name})",
            "compiler": compiler_info,
            "wrapper_source_sha256": source_sha,
            "source_date_epoch": SOURCE_DATE_EPOCH,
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
