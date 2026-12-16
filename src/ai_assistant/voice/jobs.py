"""Bounded Windows Job Object runner for fixed, enrolled speech adapters."""

import asyncio
import os
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO, Protocol

from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.voice.contracts import MAX_PCM, VoiceError, VoiceQuarantine

MAX_OUTPUT = 16384


class SpeechRunner(Protocol):
    async def run(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        data: bytes,
        *,
        seconds: float,
        keep_input: bool = False,
        failure_marker: bytes = b"",
    ) -> bytes: ...


class WindowsSpeechRunner:
    """A separately enrolled offline OS boundary must admit each child launch."""

    def __init__(
        self,
        require_offline: Callable[[Path], None],
        *,
        restrict_children: bool = False,
    ) -> None:
        self._require_offline = require_offline
        self._restrict_children = restrict_children

    async def run(
        self,
        executable: Path,
        arguments: tuple[str, ...],
        data: bytes,
        *,
        seconds: float,
        keep_input: bool = False,
        failure_marker: bytes = b"",
    ) -> bytes:
        if os.name != "nt" or not 0 < len(data) <= MAX_PCM + 64 or not 0 < seconds <= 30:
            raise VoiceError("Speech process parameters unavailable.")
        import msvcrt

        with ExitStack() as parent, ExitStack() as child:
            in_read, in_write = os.pipe()
            child.callback(os.close, in_read)
            writer = parent.enter_context(os.fdopen(in_write, "wb", buffering=0))
            out_read, out_write = os.pipe()
            child.callback(os.close, out_write)
            reader = parent.enter_context(os.fdopen(out_read, "rb", buffering=0))
            stderr_reader: BinaryIO | None = None
            if failure_marker:
                err_read, err_write = os.pipe()
                child.callback(os.close, err_write)
                stderr_reader = parent.enter_context(os.fdopen(err_read, "rb", buffering=0))
            else:
                err_write = child.enter_context(open(os.devnull, "wb")).fileno()
            handles = tuple(msvcrt.get_osfhandle(fd) for fd in (in_read, out_write, err_write))
            for handle in handles:
                os.set_handle_inheritable(handle, True)

            self._require_offline(executable)
            job = WindowsJob(
                executable,
                arguments,
                executable.parent,
                streams=(handles[0], handles[1], handles[2]),
                restrict_children=self._restrict_children,
            )
            child.close()

            def send() -> None:
                remaining = memoryview(data)
                try:
                    while remaining:
                        sent = writer.write(remaining)
                        if not sent:
                            raise VoiceError("Speech process input closed.")
                        remaining = remaining[sent:]
                finally:
                    if not keep_input:
                        writer.close()

            def receive(stream: BinaryIO) -> bytes:
                collected = bytearray()
                while len(collected) <= MAX_OUTPUT:
                    chunk = stream.read(min(4096, MAX_OUTPUT + 1 - len(collected)))
                    if not chunk:
                        return bytes(collected)
                    collected.extend(chunk)
                raise VoiceError("Speech process output exceeded its cap.")

            async def receive_diagnostics() -> bytes:
                if stderr_reader is None:
                    return b""
                return await asyncio.to_thread(receive, stderr_reader)

            sender = asyncio.create_task(asyncio.to_thread(send))
            receiver = asyncio.create_task(asyncio.to_thread(receive, reader))
            diagnostics = asyncio.create_task(receive_diagnostics())
            exit_status = asyncio.create_task(job.wait())
            pending = asyncio.gather(sender, receiver, diagnostics, exit_status)
            try:
                async with asyncio.timeout(seconds):
                    _, output, stderr, status = await asyncio.shield(pending)
                if status != 0 or (failure_marker and failure_marker in stderr):
                    raise VoiceError("Speech process failed.")
                return output
            finally:
                if not exit_status.done():
                    # Stop polling the process handle before cleanup closes it.
                    exit_status.cancel()
                    await asyncio.gather(exit_status, return_exceptions=True)
                close_input = writer.close if keep_input and sender.done() else None
                cleanup = asyncio.create_task(job.cleanup(close_input))
                try:
                    try:
                        quiet = await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        quiet = await cleanup
                except OSError:
                    quiet = False
                joined = asyncio.gather(
                    sender, receiver, diagnostics, exit_status, pending, return_exceptions=True
                )
                try:
                    async with asyncio.timeout(1):
                        await asyncio.shield(joined)
                except TimeoutError:
                    quiet = False
                if not quiet:
                    raise VoiceQuarantine("Speech child cleanup unconfirmed.")
