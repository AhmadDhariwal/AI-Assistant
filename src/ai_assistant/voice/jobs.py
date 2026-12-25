"""Bounded Windows Job Object runner for fixed, enrolled speech adapters."""

import asyncio
import os
import shutil
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from tempfile import mkdtemp
from threading import Event, RLock
from typing import BinaryIO, Protocol

from ai_assistant.llm.direct_eval import lpac_minimal_env
from ai_assistant.runtime.windows_job import WindowsJob
from ai_assistant.tools.registry import Denied
from ai_assistant.tools.windows_lpac import LpacUnavailable, WindowsLpac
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


def _find_model_arg(arguments: tuple[str, ...]) -> tuple[int, Path] | None:
    for idx in range(len(arguments) - 1):
        if arguments[idx] == "-m":
            return idx + 1, Path(arguments[idx + 1])
    return None


class WindowsLpacSpeechRunner:
    """Zero-capability Windows LPAC runner for static whisper-cli.exe without network access."""

    def __init__(self, require_offline: Callable[[Path], None]) -> None:
        self._require_offline = require_offline
        self._lock = RLock()
        self._stack = ExitStack()
        self._boundary: WindowsLpac | None = None
        self._staged_dir: Path | None = None
        self._source_exe: Path | None = None
        self._staged_exe: Path | None = None
        self._source_model: Path | None = None
        self._staged_model: Path | None = None

    def _ensure_staged(
        self, executable: Path, model: Path | None
    ) -> tuple[WindowsLpac, Path, Path, Path | None]:
        with self._lock:
            if (
                self._boundary is not None
                and self._staged_dir is not None
                and self._staged_exe is not None
                and self._source_exe == executable
                and self._source_model == model
            ):
                return (self._boundary, self._staged_dir, self._staged_exe, self._staged_model)
            self.close()
            raw_dir = Path(mkdtemp(prefix="whisper-lpac-"))
            self._stack.callback(shutil.rmtree, raw_dir, ignore_errors=True)
            staged = raw_dir.resolve(strict=True)
            boundary = WindowsLpac()
            self._stack.callback(boundary.close_profile)
            boundary.grant_read(staged)
            staged_exe = staged / executable.name
            shutil.copyfile(executable, staged_exe)
            boundary.grant_read(staged_exe)
            staged_model: Path | None = None
            if model is not None:
                staged_model = staged / model.name
                shutil.copyfile(model, staged_model)
                boundary.grant_read(staged_model)
            self._boundary = boundary
            self._staged_dir = staged
            self._source_exe = executable
            self._staged_exe = staged_exe
            self._source_model = model
            self._staged_model = staged_model
            return (boundary, staged, staged_exe, staged_model)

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
        del keep_input
        if os.name != "nt" or not 0 < len(data) <= MAX_PCM + 64 or not 0 < seconds <= 30:
            raise VoiceError("Speech process parameters unavailable.")
        self._require_offline(executable)
        model_info = _find_model_arg(arguments)
        model_path = model_info[1] if model_info is not None else None
        try:
            boundary, staged_dir, staged_exe, staged_model = await asyncio.to_thread(
                self._ensure_staged, executable, model_path
            )
        except LpacUnavailable:
            raise VoiceError("Windows LPAC speech isolation unavailable.") from None
        except OSError:
            self.close()
            raise VoiceError("Speech artifact unavailable.") from None

        run_args = list(arguments)
        if model_info is not None and staged_model is not None:
            run_args[model_info[0]] = str(staged_model)

        cancel = Event()
        env = lpac_minimal_env(staged_dir)

        def admit(pid: int) -> None:
            if pid <= 0:
                raise VoiceError("Speech child identity unavailable.")
            self._require_offline(executable)

        worker = asyncio.create_task(
            asyncio.to_thread(
                boundary._run_streams,
                staged_exe,
                tuple(run_args),
                staged_dir,
                env,
                timeout=seconds,
                cap=MAX_OUTPUT,
                payload=data,
                cancelled=cancel,
                before_resume=admit,
            )
        )
        try:
            code, stdout, stderr, timed_out, overflow = await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancel.set()
            try:
                await asyncio.shield(worker)
            except Denied as exc:
                if str(exc) == "LPAC_CLEANUP_UNCONFIRMED":
                    raise VoiceQuarantine("Speech child cleanup unconfirmed.") from None
                if str(exc) != "LPAC_CANCELLED":
                    raise VoiceError("Speech cancellation failed.") from None
            raise asyncio.CancelledError from None
        except LpacUnavailable:
            raise VoiceError("Windows LPAC speech isolation unavailable.") from None
        except Denied as exc:
            if str(exc) == "LPAC_CLEANUP_UNCONFIRMED":
                raise VoiceQuarantine("Speech child cleanup unconfirmed.") from None
            raise VoiceError("Speech process failed.") from None

        if timed_out or overflow or code != 0 or (failure_marker and failure_marker in stderr):
            raise VoiceError("Speech process failed.")
        return stdout

    def close(self) -> None:
        with self._lock:
            self._boundary = None
            self._staged_dir = None
            self._source_exe = None
            self._staged_exe = None
            self._source_model = None
            self._staged_model = None
            with suppress(OSError):
                self._stack.close()
