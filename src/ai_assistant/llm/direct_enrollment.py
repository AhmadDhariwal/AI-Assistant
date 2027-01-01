"""Authenticate a reviewed build separately from live OS isolation."""

import ctypes as c
from ctypes import wintypes as w
from datetime import datetime
from hashlib import file_digest, sha256
from pathlib import Path
from typing import Literal

from pydantic import Field

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.llm.runtime_admission import Digest
from ai_assistant.runtime.policy_verifier import Reply, protected_policy_file, verify
from ai_assistant.storage.ownership import _api

MODEL = "qwen2.5:1.5b-instruct-q4_K_M"


class Manifest(Contract):
    owner_sha256: Digest | None = None
    stop_generation: int | None = Field(default=None, ge=0, strict=True)
    lpac_sid: str | None = Field(default=None, pattern=r"^S-1-15-2-\d+(-\d+){6}$")
    revision: Literal["4762ad7316dcdec20016ab5985fb46a27902204d"]
    executable: Digest
    weights: Literal["183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4"]
    template: Literal["d5495a1e5db0611132a97e46a65dbb64a642a499421228b9c8b93229097fa9a4"]
    configuration: Literal["Q25-v1/cpu2/ctx2048/greedy128"]
    modules: dict[str, Digest] = Field(min_length=1, max_length=128)
    policy: Digest

    def require_chat_scope(self, owner: str, generation: int, sid: str) -> None:
        if (
            not owner
            or self.owner_sha256 != sha256(owner.encode()).hexdigest()
            or self.stop_generation != generation
            or self.lpac_sid != sid
        ):
            raise GatewayError("DIRECT_SCOPE")


class Signature(Reply):
    expires_at: datetime


class DirectIsolationProof(Reply):
    observed_at: datetime
    expires_at: datetime
    process_id: int
    process_created: int
    app_container_sid: str = Field(pattern=r"^S-1-15-2-\d+(-\d+){6}$")
    capabilities_count: Literal[0] = 0
    no_child_process: Literal[True] = True
    in_job: Literal[True] = True
    handle_count: int = Field(ge=0, le=256)
    zero_sockets: Literal[True] = True
    template_sha256: Digest
    lpac_enforced: Literal[True] = True
    pre_execution_enforced: Literal[True] = True


def enrollment(chat: bool) -> tuple[Manifest, str, datetime]:
    with protected_policy_file("direct.json") as path, path.open("rb") as stream:
        raw = stream.read(16385)
        if len(raw) > 16384:
            raise GatewayError("DIRECT_MANIFEST_LIMIT")
        digest = sha256(raw).hexdigest()
        proof = verify(
            "direct_chat_manifest" if chat else "direct_screen_manifest", MODEL, digest, Signature
        )
        return Manifest.model_validate_json(raw), digest, proof.expires_at


def modules(pid: int, image: Path) -> dict[str, str]:
    kernel = c.WinDLL("kernel32", use_last_error=True)
    process = _api(kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE)(0x410, False, pid)
    if not process:
        raise GatewayError("DIRECT_PROCESS_LOST")
    try:
        handles = (w.HMODULE * 129)()
        needed = w.DWORD()
        enum = _api(
            kernel,
            "K32EnumProcessModules",
            [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)],
            w.BOOL,
        )
        name = _api(
            kernel, "K32GetModuleFileNameExW", [w.HANDLE, w.HMODULE, w.LPWSTR, w.DWORD], w.DWORD
        )
        if not enum(
            process, handles, c.sizeof(handles), c.byref(needed)
        ) or not 0 < needed.value <= c.sizeof(handles):
            raise GatewayError("DIRECT_MODULES")
        result = {}
        for handle in handles[: needed.value // c.sizeof(w.HMODULE)]:
            buf = c.create_unicode_buffer(32768)
            if not 0 < name(process, handle, buf, len(buf)) < len(buf):
                raise GatewayError("DIRECT_MODULES")
            path = Path(buf.value)
            if path == image:
                continue
            if (
                not path.is_absolute()
                or path.drive.startswith("\\\\")
                or path.resolve(strict=True) != path
            ):
                raise GatewayError("DIRECT_MODULE_PATH")
            with path.open("rb") as stream:
                result[str(path).casefold()] = file_digest(stream, "sha256").hexdigest()
        return result
    finally:
        _api(kernel, "CloseHandle", [w.HANDLE], w.BOOL)(process)
