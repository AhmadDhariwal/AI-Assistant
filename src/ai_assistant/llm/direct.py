"""Experimental one-turn transport for controlled screening and unregistered chat."""

import codecs
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from threading import Event

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.direct_enrollment import (
    MODEL,
    DirectIsolationProof,
    enrollment,
    modules,
)
from ai_assistant.llm.screening import load_screening_suite
from ai_assistant.runtime.policy_verifier import policy_directory, verify
from ai_assistant.storage.ownership import WindowsFiles
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import WindowsLpac

SUITE = "ea9d4782806b57f447aace60f4e0f8906c6f1c9f02e891670c6a05a429e8ddb5"


def conversation_system(model: str) -> str:
    return (
        f"You are AI Assistant running offline local model {model}. "
        "Answer briefly in the requested language. Avoid repeating yourself. "
        "If information is missing, ask for clarification or say you do not know. "
        "You cannot browse, use tools, or perform actions. "
        "Never claim to have executed an action or used an unavailable capability."
    )


@dataclass(frozen=True)
class ScreeningBuild:
    executable: str
    weights: str
    expires: datetime
    verify_isolation_and_owner: Callable[[int], None]


_FORBIDDEN_MARKERS = (b"\0", b"<|", b"<start_of_turn>", b"<end_of_turn>")


def _pack_messages(system: str, history: tuple[str, ...], max_bytes: int) -> bytearray:
    if not history or len(history) % 2 != 1 or len(history) > 31:
        raise GatewayError("DIRECT_HISTORY")
    body = bytearray()
    for index, text in enumerate((system, *history)):
        data = text.encode("utf-8")
        if not data or any(marker in data for marker in _FORBIDDEN_MARKERS):
            raise GatewayError("DIRECT_TEXT")
        body.extend(b"S" if not index else b"U" if index % 2 else b"A")
        body.extend(len(data).to_bytes(4, "little"))
        body.extend(data)
        if len(body) > max_bytes:
            raise GatewayError("INPUT_LIMIT")
    return body


def encode_chat(system: str, history: tuple[str, ...]) -> bytes:
    body = _pack_messages(system, history, 4000)
    return b"Q25B" + len(body).to_bytes(4, "little") + body


def encode_direct_chat(
    system: str,
    history: tuple[str, ...],
    *,
    max_tokens: int = 256,
    no_think: bool = False,
    stop_at_limit: bool = True,
    repeat_penalty: bool = True,
) -> bytes:
    if not 1 <= max_tokens <= 512:
        raise GatewayError("DIRECT_SCOPE")
    body = _pack_messages(system, history, 8192)
    flags = int(bool(no_think)) | (2 * int(bool(stop_at_limit))) | (4 * int(bool(repeat_penalty)))
    return (
        b"DW1B"
        + max_tokens.to_bytes(2, "little")
        + flags.to_bytes(2, "little")
        + len(body).to_bytes(4, "little")
        + body
    )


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
    def __init__(self, emit: Callable[[str], None], *, max_frames: int = 128):
        if not 1 <= max_frames <= 512:
            raise GatewayError("FRAME_INVALID")
        self.emit = emit
        self.max_frames = max_frames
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
            if self.done or size > 128 or (size and self.count >= self.max_frames):
                raise GatewayError("FRAME_INVALID")
            if len(self.buffer) < 4 + size:
                return
            piece = bytes(self.buffer[4 : 4 + size])
            del self.buffer[: 4 + size]
            self.done = size == 0
            self.count += int(bool(size))
            if b"\0" in piece:
                raise GatewayError("DIRECT_NUL")
            if self.done:
                try:
                    text = self.decoder.decode(piece, final=True)
                except UnicodeDecodeError:
                    buffered, _ = self.decoder.getstate()
                    if not isinstance(buffered, bytes) or not buffered:
                        raise
                    text = buffered.decode("utf-8", errors="replace")
                    self.decoder.reset()
            else:
                text = self.decoder.decode(piece, final=False)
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
    payload: bytes,
    cancel: Event,
    emit: Callable[[str], None],
    intent: Callable[[str, str], None],
    *,
    recheck: Callable[[], None] | None = None,
    owner: str = "",
    generation: int = -1,
) -> None:
    if cancel.is_set():
        raise GatewayError("DIRECT_UNQUALIFIED")
    chat = payload.startswith(b"Q25B")
    try:
        manifest, digest, expiry = enrollment(chat)
    except (OSError, RuntimeError, ValueError, GatewayError) as exc:
        raise GatewayError("DIRECT_UNQUALIFIED") from exc

    def isolate(pid: int) -> None:
        if chat:
            manifest.require_chat_scope(owner, generation, boundary.sid_text)
            if recheck is None:
                raise GatewayError("DIRECT_SCOPE")
        binding_generation = generation if chat else -1
        binding = sha256(
            f"{digest}/{pid}/{boundary.sid_text}/{chat}/{binding_generation}".encode()
        ).hexdigest()
        proof = verify("direct_isolation", MODEL, binding, DirectIsolationProof, process_id=pid)
        if proof.process_id != pid or proof.app_container_sid != boundary.sid_text:
            raise GatewayError("DIRECT_SCOPE")
        if proof.template_sha256 != manifest.template:
            raise GatewayError("WORKER_ARTIFACT")

    build = ScreeningBuild(manifest.executable, manifest.weights, expiry, isolate)
    root = policy_directory() / "DirectQ25"
    image = root / "DirectWorker.exe"
    files = WindowsFiles()
    output = Stream(emit)
    with ExitStack() as stack:
        for path in (root.parent.parent, root.parent, root, image, root / "model.gguf"):
            handle = stack.enter_context(files.pin(path))
            files.verify_protection(handle, administrator_owned=True)
        verify_files(root, build)
        boundary = WindowsLpac(enrolled="DirectQ25")
        stack.callback(boundary.close_profile)

        active_pid = 0

        def admit(pid: int) -> None:
            nonlocal active_pid
            if recheck:
                recheck()
            active_pid = pid
            build.verify_isolation_and_owner(pid)
            if datetime.now(UTC) >= build.expires or cancel.is_set():
                raise GatewayError("DIRECT_EXPIRED")

        def monitor() -> None:
            if recheck:
                recheck()
            if cancel.is_set() or datetime.now(UTC) >= expiry or enrollment(chat)[1] != digest:
                raise GatewayError("DIRECT_REVOKED")
            if modules(active_pid, image) != manifest.modules:
                raise GatewayError("DIRECT_MODULE_DRIFT")
            isolate(active_pid)

        def ready(pid: int) -> None:
            if pid != active_pid:
                raise GatewayError("DIRECT_PID")
            monitor()
            intent(build.executable, build.weights)

        from ai_assistant.llm.direct_eval import lpac_minimal_env

        try:
            code, _, _, timeout, overflow = boundary._run_streams(
                image,
                (),
                root,
                lpac_minimal_env(root),
                payload=payload,
                before_resume=admit,
                bootstrap=ready,
                watch=monitor,
                cancelled=cancel,
                on_output=output.feed,
                timeout=60,
            )
        except Denied as exc:
            if str(exc) == "LPAC_CLEANUP_UNCONFIRMED":
                raise GatewayError("DIRECT_CLEANUP_UNCONFIRMED") from None
            raise GatewayError("DIRECT_FAILED") from None
        if code or timeout or overflow or cancel.is_set():
            raise GatewayError("DIRECT_FAILED")
        output.finish()
