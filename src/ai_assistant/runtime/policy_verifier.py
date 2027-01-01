"""Standard-user client for the separately commissioned Windows policy verifier."""

import ctypes as c
import os
import subprocess
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from json import loads
from pathlib import Path
from queue import Empty, Queue
from secrets import token_hex
from threading import Thread
from typing import Literal

from pydantic import Field

from ai_assistant.llm.contracts import Contract, GatewayError
from ai_assistant.storage.ownership import WindowsFiles, _api, check_directory, check_file

Action = Literal[
    "direct_screen_manifest",
    "direct_chat_manifest",
    "direct_isolation",
    "ollama",
    "ollama_screening",
    "voice_ready",
    "voice_child",
    "voice_qualification",
]
MAX_REPLY = 16384


class Query(Contract):
    nonce: str
    operation: Action
    subject: str
    digest: str
    process_id: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,9}$")


class Reply(Contract):
    nonce: str
    operation: Action
    subject: str
    digest: str
    process_id: str | int | None = None


class Denial(Reply):
    denied: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$")


def _parse[T: Reply](data: bytes, kind: type[T]) -> T:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate verifier field.")
            result[key] = value
        return result

    text = data.decode("utf-8", "strict")
    loads(text, object_pairs_hook=unique)
    return kind.model_validate_json(text)


def _matches(query: Query, reply: Reply) -> bool:
    if query.process_id is not None and (
        reply.process_id is None or str(reply.process_id) != query.process_id
    ):
        return False
    return (reply.nonce, reply.operation, reply.subject, reply.digest) == (
        query.nonce,
        query.operation,
        query.subject,
        query.digest,
    )


def policy_directory() -> Path:
    if os.name != "nt":
        raise GatewayError("RUNTIME_VERIFIER_UNAVAILABLE")
    folder = _api(
        c.WinDLL("shell32", use_last_error=True),
        "SHGetFolderPathW",
        [w.HWND, c.c_int, w.HANDLE, w.DWORD, w.LPWSTR],
        c.c_long,
    )
    result = c.create_unicode_buffer(260)
    if folder(None, 0x23, None, 0, result) != 0:  # CSIDL_COMMON_APPDATA
        raise GatewayError("RUNTIME_VERIFIER_UNAVAILABLE")
    return Path(result.value) / "AI-Assistant" / "Policy"


@contextmanager
def protected_policy_file(
    name: Literal["direct.json", "PolicyVerifier.exe", "voice-enrollment.json"],
) -> Iterator[Path]:
    root = policy_directory()
    file = root / name
    check_directory(root)
    check_file(file)
    files = WindowsFiles()
    with ExitStack() as stack:
        for path in (root.parent, root, file):
            handle = stack.enter_context(files.pin(path))
            files.verify_protection(handle, administrator_owned=True)
        yield file


def _exchange(executable: Path, query: Query) -> bytes:
    request = query.model_dump_json(exclude_none=True).encode()
    if len(request) > 2048:
        raise GatewayError("RUNTIME_VERIFIER_DENIED")
    result: Queue[bytes] = Queue(maxsize=1)
    environment = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
    with subprocess.Popen(
        [str(executable), "--verify-stdin-v1"],
        cwd=executable.parent,
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        source = process.stdout

        def receive() -> None:
            try:
                result.put(source.read(MAX_REPLY + 1))
            except OSError:
                result.put(b"")

        worker = Thread(target=receive, daemon=True)
        worker.start()
        try:
            process.stdin.write(request)
            process.stdin.close()
            data = result.get(timeout=2)
            if not 0 < len(data) <= MAX_REPLY:
                raise GatewayError("RUNTIME_VERIFIER_DENIED")
            if process.wait(timeout=0.25) != 0:
                denial = _parse(data, Denial)
                raise GatewayError(
                    denial.denied if _matches(query, denial) else "RUNTIME_VERIFIER_DENIED"
                )
            return data
        except (Empty, OSError, subprocess.TimeoutExpired):
            raise GatewayError("RUNTIME_VERIFIER_UNAVAILABLE") from None
        finally:
            if process.poll() is None:
                process.kill()


def verify[T: Reply](
    operation: Action,
    subject: str,
    digest: str,
    response: type[T],
    *,
    process_id: int | None = None,
) -> T:
    """Obtain fresh evidence only from the protected verifier, never from settings."""
    query = Query(
        nonce=token_hex(32),
        operation=operation,
        subject=subject,
        digest=digest,
        process_id=str(process_id) if process_id is not None else None,
    )
    try:
        with protected_policy_file("PolicyVerifier.exe") as executable:
            evidence = _parse(_exchange(executable, query), response)
        if not _matches(query, evidence):
            raise GatewayError("RUNTIME_VERIFIER_DENIED")
        return evidence
    except (OSError, RuntimeError, ValueError):
        raise GatewayError("RUNTIME_VERIFIER_UNAVAILABLE") from None
