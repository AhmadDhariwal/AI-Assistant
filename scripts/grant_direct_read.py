"""Personal-host commissioning only. Grant the reviewed DirectQ25 SID access to two files."""

import argparse
import ctypes as c
import subprocess
from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from ai_assistant.llm.direct import ScreeningBuild, verify_files
from ai_assistant.llm.direct_enrollment import Manifest
from ai_assistant.runtime.policy_verifier import policy_directory, protected_policy_file
from ai_assistant.storage.ownership import WindowsFiles
from ai_assistant.tools.windows_lpac import WindowsLpac


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--reviewed-manifest-sha256", required=True)
    args = parser.parse_args()
    with protected_policy_file("direct.json") as path, path.open("rb") as stream:
        raw = stream.read(16385)
        if len(raw) > 16384 or sha256(raw).hexdigest() != args.reviewed_manifest_sha256:
            parser.error("Review the exact staged manifest before commissioning")
        manifest = Manifest.model_validate_json(raw)
    root = policy_directory() / "DirectQ25"
    files = WindowsFiles()
    with ExitStack() as stack:
        for path in (
            root.parent.parent,
            root.parent,
            root,
            root / "DirectWorker.exe",
            root / "model.gguf",
        ):
            handle = stack.enter_context(files.pin(path))
            files.verify_protection(handle, administrator_owned=True)

        def no_launch(pid: int) -> None:
            raise PermissionError

        build = ScreeningBuild(manifest.executable, manifest.weights, datetime.now(UTC), no_launch)
        verify_files(root, build)
        boundary = WindowsLpac(enrolled="DirectQ25")
        stack.callback(boundary.close_profile)
        system = c.create_unicode_buffer(32768)
        if not 0 < c.WinDLL("kernel32").GetSystemDirectoryW(system, len(system)) < len(system):
            raise OSError("System directory unavailable")
        tool = Path(system.value) / "icacls.exe"
        for path, rights in (
            (root, "(RX)"),
            (root / "DirectWorker.exe", "(RX)"),
            (root / "model.gguf", "(R)"),
        ):
            print("Reviewed grant", path.name, rights, flush=True)
            if args.apply:
                subprocess.run(
                    [str(tool), str(path), "/grant:r", f"*{boundary.sid_text}:{rights}"],
                    check=True,
                    timeout=10,
                    capture_output=True,
                )
                subprocess.run(
                    [str(tool), str(path), "/verify"], check=True, timeout=10, capture_output=True
                )
                print("Applied", path.name, flush=True)
        verify_files(root, build)


if __name__ == "__main__":
    main()
