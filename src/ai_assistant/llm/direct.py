"""Experimental synthetic screening only. No approved builds or production route."""

import codecs
import os
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from threading import Event

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.screening import load_screening_suite
from ai_assistant.runtime.policy_verifier import policy_directory
from ai_assistant.storage.ownership import WindowsFiles
from ai_assistant.tools.windows_lpac import WindowsLpac

MODEL = "qwen2.5:1.5b-instruct-q4_K_M"
SUITE = "ea9d4782806b57f447aace60f4e0f8906c6f1c9f02e891670c6a05a429e8ddb5"


@dataclass(frozen=True)
class ScreeningBuild:
    executable: str
    weights: str
    expires: datetime
    verify_isolation_and_owner: Callable[[int], None]


# Requires review of exact native build and an independent host verifier.
REVIEWED: tuple[ScreeningBuild, ...] = ()


def encode_case(data: bytes, case_id: str, model: str) -> bytes:
    suite, digest = load_screening_suite(data)
    if model != MODEL or digest != SUITE:
        raise GatewayError("SCREENING_SCOPE")
    for case in suite.cases:
        if case.id == case_id:
            prompt = case.prompt.encode()
            if len(prompt) <= 4000 and b"<|" not in prompt and b"\0" not in prompt:
                return b"Q25A" + len(prompt).to_bytes(4, "little") + prompt
    raise GatewayError("SCREENING_CASE")


class Stream:
    def __init__(self, emit: Callable[[str], None]):
        self.emit = emit
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.buffer = bytearray()
        self.done = False
        self.count = 0

    def feed(self, chunk: bytes) -> None:
        if len(chunk) > 32768:
            raise GatewayError("FRAME_LIMIT")
        self.buffer.extend(chunk)
        while len(self.buffer) >= 4:
            size = int.from_bytes(self.buffer[:4], "little")
            if self.done or size > 128 or (size and self.count >= 128):
                raise GatewayError("FRAME_INVALID")
            if len(self.buffer) < 4 + size:
                return
            piece = bytes(self.buffer[4 : 4 + size])
            del self.buffer[: 4 + size]
            self.done = size == 0
            self.count += int(bool(size))
            text = self.decoder.decode(piece, final=self.done)
            if text:
                self.emit(text)

    def finish(self) -> None:
        if not self.done or self.buffer or not self.count:
            raise GatewayError("STREAM_INCOMPLETE")


def verify_files(root: Path, build: ScreeningBuild) -> None:
    expected = {"DirectWorker.exe": build.executable, "model.gguf": build.weights}
    if {p.name for p in root.iterdir()} != set(expected):
        raise GatewayError("WORKER_INVENTORY")
    for name, digest in expected.items():
        path = root / name
        if path.is_symlink() or path.stat().st_nlink != 1 or not 0 < path.stat().st_size <= 2**31:
            raise GatewayError("WORKER_ARTIFACT")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise GatewayError("WORKER_ARTIFACT")


def screen(
    payload: bytes, cancel: Event, emit: Callable[[str], None], intent: Callable[[str, str], None]
) -> None:
    if len(REVIEWED) != 1 or cancel.is_set():
        raise GatewayError("DIRECT_UNQUALIFIED")
    build = REVIEWED[0]
    root = policy_directory() / "DirectQ25"
    image = root / "DirectWorker.exe"
    files = WindowsFiles()
    output = Stream(emit)
    with ExitStack() as stack:
        for path in (root.parent.parent, root.parent, root, image, root / "model.gguf"):
            handle = stack.enter_context(files.pin(path))
            files.verify_protection(handle, administrator_owned=True)
        verify_files(root, build)
        boundary = WindowsLpac()
        stack.callback(boundary.close_profile)

        def admit(pid: int) -> None:
            build.verify_isolation_and_owner(pid)
            if datetime.now(UTC) >= build.expires or cancel.is_set():
                raise GatewayError("DIRECT_EXPIRED")
            intent(build.executable, build.weights)

        code, _, _, timeout, overflow = boundary._run_streams(
            image,
            (),
            root,
            {"SystemRoot": os.environ["SystemRoot"]},
            payload=payload,
            before_resume=admit,
            cancelled=cancel,
            on_output=output.feed,
            timeout=60,
        )
        if code or timeout or overflow or cancel.is_set():
            raise GatewayError("DIRECT_FAILED")
        output.finish()
