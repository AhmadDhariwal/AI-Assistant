"""Authenticated per-user audio bridge over the supervised desktop IPC boundary.

Raw audio stays inside the agent's memory (WASAPI -> in-memory PCM -> in-memory WAV piped to
``whisper-cli.exe`` stdin) and never traverses control frames or touches disk. Only bounded
lifecycle commands and sanitized transcript/speech text cross IPC.
"""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Literal
from uuid import UUID

from ai_assistant.desktop.protocol import (
    IO_SECONDS,
    MAX_IO_SECONDS,
    CleanupFailed,
    IPCError,
    Message,
    VoiceCaptureStartPayload,
    VoiceFailedCode,
    VoiceFailedPayload,
    VoiceLeasePayload,
    VoiceSpeakStartPayload,
    VoiceTranscriptPayload,
)
from ai_assistant.desktop.supervisor import DesktopSupervisor
from ai_assistant.voice.contracts import (
    PCM,
    Capture,
    Playback,
    Transcriber,
    VoiceError,
    VoiceQuarantine,
    speech_text,
    transcript,
)


def _failure_code(error: BaseException) -> VoiceFailedCode:
    if isinstance(error, VoiceQuarantine):
        return "quarantine"
    if isinstance(error, TimeoutError):
        return "capture_expired"
    if isinstance(error, VoiceError):
        text = str(error)
        if text == "Capture expired.":
            return "capture_expired"
        if text == "No speech recognized.":
            return "empty_transcript"
        if "endpoint" in text.lower() or "microphone" in text.lower() or "device" in text.lower():
            return "device_unavailable"
        return "adapter_error"
    return "adapter_error"


def _raise_failed(payload: VoiceFailedPayload) -> None:
    if payload.code == "quarantine":
        raise VoiceQuarantine("Voice adapter cleanup unconfirmed.")
    raise VoiceError(f"Voice adapter failed: {payload.code}.")


class LocalAgentAudioHandler:
    """Agent-side audio controller keeping capture and STT strictly in-process."""

    def __init__(
        self,
        capture: Capture,
        transcriber: Transcriber,
        playback: Playback,
        recheck: Callable[[], None],
    ) -> None:
        self._capture = capture
        self._transcriber = transcriber
        self._playback = playback
        self._recheck = recheck
        self._lease_id: str | None = None
        self._finished: asyncio.Event | None = None
        self._capture_task: asyncio.Task[PCM] | None = None
        self._speak_task: asyncio.Task[None] | None = None
        self._quarantined = False

    async def start_capture(
        self, lease_id: str, max_seconds: int, max_pcm_bytes: int
    ) -> Literal["ready", "device_unavailable", "adapter_error", "quarantine"]:
        del max_seconds, max_pcm_bytes  # Runtime limits remain frozen in voice.contracts.
        if self._quarantined:
            return "quarantine"
        if self._capture_task is not None or self._speak_task is not None:
            return "adapter_error"
        self._recheck()
        finished = asyncio.Event()
        ready = asyncio.Event()

        def on_ready() -> None:
            ready.set()

        task = asyncio.create_task(
            self._capture.capture(finished, on_ready),
            name="agent-voice-capture",
        )
        self._lease_id = lease_id
        self._finished = finished
        self._capture_task = task

        ready_wait = asyncio.create_task(ready.wait())
        try:
            async with asyncio.timeout(IO_SECONDS):
                done, _ = await asyncio.wait(
                    {ready_wait, task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
        except TimeoutError:
            await self.cancel_capture(lease_id)
            return "quarantine" if self._quarantined else "device_unavailable"
        finally:
            if not ready_wait.done():
                ready_wait.cancel()
                await asyncio.gather(ready_wait, return_exceptions=True)

        if ready.is_set() and not task.done():
            return "ready"
        code = await self._consume_capture_failure(task)
        return "quarantine" if code == "quarantine" else "device_unavailable"

    async def poll_capture(
        self, lease_id: str
    ) -> Literal["active", "device_unavailable", "capture_expired", "adapter_error", "quarantine"]:
        if self._quarantined:
            return "quarantine"
        if self._lease_id != lease_id or self._capture_task is None:
            return "adapter_error"
        self._recheck()
        if not self._capture_task.done():
            return "active"
        code = await self._consume_capture_failure(self._capture_task)
        return code if code != "empty_transcript" else "adapter_error"

    async def finish_and_transcribe(
        self, lease_id: str
    ) -> (
        tuple[Literal["ok"], str]
        | tuple[
            Literal["failed"],
            Literal[
                "device_unavailable",
                "empty_transcript",
                "capture_expired",
                "adapter_error",
                "quarantine",
            ],
        ]
    ):
        if self._quarantined:
            return "failed", "quarantine"
        task = self._capture_task
        finished = self._finished
        if self._lease_id != lease_id or task is None or finished is None:
            return "failed", "adapter_error"
        audio: PCM | None = None
        try:
            finished.set()
            audio = await task
            self._recheck()
            text = transcript(await self._transcriber.transcribe(audio))
            return "ok", text
        except BaseException as exc:
            if isinstance(exc, IPCError):
                raise
            if isinstance(exc, VoiceQuarantine):
                self._quarantined = True
            return "failed", _failure_code(exc)
        finally:
            if audio is not None:
                del audio
            self._capture_task = None
            self._finished = None
            self._lease_id = None

    async def cancel_capture(self, lease_id: str) -> Literal["cancelled", "quarantine"]:
        if self._lease_id != lease_id and self._capture_task is None:
            return "quarantine" if self._quarantined else "cancelled"
        ok = await self._stop_task(self._capture_task)
        self._capture_task = None
        self._finished = None
        self._lease_id = None
        return "cancelled" if ok and not self._quarantined else "quarantine"

    async def speak(
        self, lease_id: str, text: str
    ) -> Literal["done", "adapter_error", "quarantine"]:
        if self._quarantined:
            return "quarantine"
        if self._capture_task is not None or self._speak_task is not None:
            return "adapter_error"
        self._recheck()
        self._lease_id = lease_id
        task = asyncio.create_task(
            self._playback.speak(speech_text(text)), name="agent-voice-speak"
        )
        self._speak_task = task
        try:
            await task
            self._recheck()
            return "done"
        except VoiceQuarantine:
            self._quarantined = True
            return "quarantine"
        except Exception as exc:
            if isinstance(exc, IPCError):
                raise
            return "adapter_error"
        finally:
            self._speak_task = None
            self._lease_id = None

    async def stop_speaking(self, lease_id: str) -> Literal["cancelled", "quarantine"]:
        if self._lease_id != lease_id and self._speak_task is None:
            return "quarantine" if self._quarantined else "cancelled"
        ok = await self._stop_task(self._speak_task)
        self._speak_task = None
        self._lease_id = None
        return "cancelled" if ok and not self._quarantined else "quarantine"

    async def close(self) -> bool:
        capture_ok = await self._stop_task(self._capture_task)
        speak_ok = await self._stop_task(self._speak_task)
        self._capture_task = None
        self._finished = None
        self._speak_task = None
        self._lease_id = None
        close_fn = getattr(self._transcriber, "close", None)
        if callable(close_fn):
            close_fn()
        return capture_ok and speak_ok and not self._quarantined

    async def _stop_task(self, task: asyncio.Task[PCM] | asyncio.Task[None] | None) -> bool:
        if task is None:
            return not self._quarantined
        if not task.done():
            task.cancel()
        results = await asyncio.gather(task, return_exceptions=True)
        for item in results:
            if isinstance(item, VoiceQuarantine):
                self._quarantined = True
                return False
        return not self._quarantined

    async def _consume_capture_failure(self, task: asyncio.Task[PCM]) -> VoiceFailedCode:
        try:
            await task
        except BaseException as exc:
            if isinstance(exc, VoiceQuarantine):
                self._quarantined = True
            return _failure_code(exc)
        finally:
            self._capture_task = None
            self._finished = None
            self._lease_id = None
        return "adapter_error"


class AgentAudioBridge:
    """Core-side voice backend communicating strictly over ``DesktopSupervisor`` IPC."""

    def __init__(
        self,
        supervisor: DesktopSupervisor,
        *,
        offline_test_only: bool = True,
        poll_interval: float = 0.05,
        enrollment_digest: str | None = None,
    ) -> None:
        self._supervisor = supervisor
        self.offline_test_only = offline_test_only
        self._poll_interval = poll_interval
        self._enrollment_digest = enrollment_digest
        if not offline_test_only and enrollment_digest is None:
            raise VoiceError("Native voice enrollment is required.")

    async def capture_and_transcribe(
        self,
        lease_id: UUID,
        finished: asyncio.Event,
        ready: Callable[[], None],
        admit_transcription: Callable[[], AbstractContextManager[None]],
    ) -> str:
        lease_str = str(lease_id)
        try:
            async with self._supervisor.open_session(
                intent_event="voice_bridge_capture_intent",
                quiesced_event="voice_bridge_capture_quiesced",
                failed_event="voice_bridge_capture_failed",
                session_timeout=60.0,
                voice_enrollment=self._enrollment_digest,
            ) as session:
                await session.channel.send_message(
                    "voice_capture_start", VoiceCaptureStartPayload(lease_id=lease_str)
                )
                reply = await session.channel.receive_message()
                self._expect_lease(reply, "voice_capture_ready", lease_str)
                ready()

                while not finished.is_set():
                    session.recheck()
                    try:
                        await asyncio.wait_for(finished.wait(), timeout=self._poll_interval)
                        break
                    except TimeoutError:
                        session.recheck()
                        await session.channel.send_message(
                            "voice_capture_poll", VoiceLeasePayload(lease_id=lease_str)
                        )
                        poll_reply = await session.channel.receive_message()
                        self._expect_lease(poll_reply, "voice_capture_active", lease_str)

                with admit_transcription():
                    session.recheck()
                    await session.channel.send_message(
                        "voice_capture_finish", VoiceLeasePayload(lease_id=lease_str)
                    )
                    done_reply = await session.channel.receive_message(timeout=MAX_IO_SECONDS)

                if done_reply.operation == "voice_failed" and isinstance(
                    done_reply.payload, VoiceFailedPayload
                ):
                    _raise_failed(done_reply.payload)
                if (
                    done_reply.operation != "voice_transcript_ready"
                    or not isinstance(done_reply.payload, VoiceTranscriptPayload)
                    or done_reply.payload.lease_id != lease_str
                ):
                    raise VoiceError("Invalid transcript reply from agent.")
                text = transcript(done_reply.payload.text)
                session.recheck()
                await session.channel.send_message("shutdown")
                closed = await session.channel.receive_message()
                if closed.operation != "closed":
                    raise VoiceError("Agent shutdown unconfirmed.")
                return text
        except CleanupFailed as exc:
            raise VoiceQuarantine("Voice bridge cleanup could not be verified.") from exc
        except (IPCError, OSError, TimeoutError) as exc:
            raise VoiceError("Voice bridge unavailable.") from exc

    async def speak_lease(self, lease_id: UUID, text: str) -> None:
        lease_str = str(lease_id)
        try:
            async with self._supervisor.open_session(
                intent_event="voice_bridge_speak_intent",
                quiesced_event="voice_bridge_speak_quiesced",
                failed_event="voice_bridge_speak_failed",
                session_timeout=40.0,
                voice_enrollment=self._enrollment_digest,
            ) as session:
                await session.channel.send_message(
                    "voice_speak_start",
                    VoiceSpeakStartPayload(lease_id=lease_str, text=speech_text(text)),
                )
                reply = await session.channel.receive_message(timeout=MAX_IO_SECONDS)
                self._expect_lease(reply, "voice_speak_done", lease_str)
                session.recheck()
                await session.channel.send_message("shutdown")
                closed = await session.channel.receive_message()
                if closed.operation != "closed":
                    raise VoiceError("Agent shutdown unconfirmed.")
        except CleanupFailed as exc:
            raise VoiceQuarantine("Voice playback cleanup could not be verified.") from exc
        except (IPCError, OSError, TimeoutError) as exc:
            raise VoiceError("Voice playback bridge unavailable.") from exc

    @staticmethod
    def _expect_lease(message: Message, expected_op: str, lease_str: str) -> None:
        if message.operation == "voice_failed" and isinstance(message.payload, VoiceFailedPayload):
            if message.payload.lease_id != lease_str:
                raise VoiceError("Mismatched voice lease error.")
            _raise_failed(message.payload)
        if (
            message.operation != expected_op
            or not isinstance(message.payload, VoiceLeasePayload)
            or message.payload.lease_id != lease_str
        ):
            raise VoiceError("Unexpected voice bridge response.")
