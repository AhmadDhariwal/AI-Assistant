"""Supervised per-user desktop and audio agent.

Real child processes started via ``main()`` expose readiness probes only unless and until
a separately qualified adapter is explicitly composed; no native UIA mutation route exists.
"""

import asyncio
import os
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from ai_assistant.desktop.ipc import WindowsPipe
from ai_assistant.desktop.protocol import (
    IO_SECONDS,
    MAX_IO_SECONDS,
    AgentAudioHandler,
    BytePipe,
    FixtureCancelPayload,
    FixtureContractPayload,
    FixtureContractVerifiedPayload,
    FixtureEnrollPayload,
    FixtureObservePayload,
    FixtureObserver,
    FixtureSnapshotPayload,
    IPCError,
    VoiceCaptureStartPayload,
    VoiceFailedPayload,
    VoiceLeasePayload,
    VoiceSpeakStartPayload,
    VoiceTranscriptPayload,
    authenticate,
    decode,
)
from ai_assistant.desktop.session import WindowsIdentity, validate_pair
from ai_assistant.desktop.supervisor import Bootstrap, entry_digest
from ai_assistant.desktop.target import Target, inspect_target, require_target
from ai_assistant.llm.contracts import GatewayError
from ai_assistant.tools.policy import digest
from ai_assistant.voice.contracts import VoiceError


async def run_agent(
    pipe: BytePipe,
    secret: bytes,
    binding: bytes,
    recheck: Callable[[], None],
    *,
    fixture_observer: FixtureObserver | None = None,
    audio_handler: AgentAudioHandler | None = None,
) -> None:
    """Serve one mutually authenticated IPC session until shutdown or peer/session fault."""
    channel = await authenticate(
        pipe, role="agent", secret=secret, binding=binding, recheck_peer=recheck
    )
    enrolled: tuple[Target, str] | None = None
    voice_lease_active = False
    try:
        while True:
            receive_timeout = MAX_IO_SECONDS if voice_lease_active else IO_SECONDS
            message = await channel.receive_message(timeout=receive_timeout)
            recheck()
            op = message.operation
            payload = message.payload

            if op == "shutdown":
                if audio_handler is not None and not await audio_handler.close():
                    raise IPCError("Agent audio cleanup unconfirmed.")
                await channel.send_message("closed")
                return

            if op == "probe":
                await channel.send_message("ready")
                continue

            if op == "fixture_enroll":
                if fixture_observer is None or not isinstance(payload, FixtureEnrollPayload):
                    raise IPCError("Desktop fixture observation is disabled.")
                snap = fixture_observer.snapshot()
                target = inspect_target(snap)
                indicator = fixture_observer.read(target)
                recheck()
                enrolled = (target, digest(target.model_dump(mode="json")))
                await channel.send_message(
                    "fixture_enrolled",
                    FixtureSnapshotPayload(snapshot=snap, indicator=indicator),
                )
                continue

            if op == "fixture_observe":
                if fixture_observer is None or not isinstance(payload, FixtureObservePayload):
                    raise IPCError("Desktop fixture observation rejected.")
                snap = fixture_observer.snapshot()
                if enrolled is not None:
                    target, expected_digest = enrolled
                    require_target(target, snap)
                else:
                    target = inspect_target(snap)
                    expected_digest = digest(target.model_dump(mode="json"))
                if payload.target_digest != expected_digest:
                    raise IPCError("Desktop fixture observation rejected.")
                indicator = fixture_observer.read(target)
                recheck()
                await channel.send_message(
                    "fixture_observed",
                    FixtureSnapshotPayload(snapshot=snap, indicator=indicator),
                )
                continue

            if op == "fixture_verify_contract":
                if fixture_observer is None or not isinstance(payload, FixtureContractPayload):
                    raise IPCError("Desktop fixture contract rejected.")
                snap = fixture_observer.snapshot()
                if enrolled is not None:
                    target, target_digest = enrolled
                    require_target(target, snap)
                else:
                    target = inspect_target(snap)
                    target_digest = digest(target.model_dump(mode="json"))
                if payload.target_digest != target_digest:
                    raise IPCError("Desktop fixture contract rejected.")
                indicator = fixture_observer.read(target)
                if indicator != payload.expected:
                    raise IPCError("Desktop fixture precondition mismatch.")
                recheck()
                await channel.send_message(
                    "fixture_contract_verified",
                    FixtureContractVerifiedPayload(
                        attempt_id=payload.attempt_id,
                        target_digest=target_digest,
                        indicator=indicator,
                        native_mutation_enabled=False,
                    ),
                )
                continue

            if op == "fixture_cancel":
                if not isinstance(payload, FixtureCancelPayload):
                    raise IPCError("Invalid fixture cancellation payload.")
                await channel.send_message(
                    "fixture_cancelled", FixtureCancelPayload(attempt_id=payload.attempt_id)
                )
                continue

            if audio_handler is None:
                raise IPCError("Local voice bridge is disabled.")

            if op == "voice_capture_start":
                if not isinstance(payload, VoiceCaptureStartPayload):
                    raise IPCError("Invalid voice start payload.")
                status = await audio_handler.start_capture(
                    payload.lease_id, payload.max_seconds, payload.max_pcm_bytes
                )
                recheck()
                if status == "ready":
                    voice_lease_active = True
                    await channel.send_message(
                        "voice_capture_ready", VoiceLeasePayload(lease_id=payload.lease_id)
                    )
                else:
                    await channel.send_message(
                        "voice_failed", VoiceFailedPayload(lease_id=payload.lease_id, code=status)
                    )
                continue

            if op == "voice_capture_poll":
                if not isinstance(payload, VoiceLeasePayload):
                    raise IPCError("Invalid voice poll payload.")
                poll_status = await audio_handler.poll_capture(payload.lease_id)
                recheck()
                if poll_status == "active":
                    await channel.send_message(
                        "voice_capture_active", VoiceLeasePayload(lease_id=payload.lease_id)
                    )
                else:
                    voice_lease_active = False
                    await channel.send_message(
                        "voice_failed",
                        VoiceFailedPayload(lease_id=payload.lease_id, code=poll_status),
                    )
                continue

            if op == "voice_capture_finish":
                if not isinstance(payload, VoiceLeasePayload):
                    raise IPCError("Invalid voice finish payload.")
                voice_lease_active = False
                finish_result = await audio_handler.finish_and_transcribe(payload.lease_id)
                recheck()
                if finish_result[0] == "ok":
                    await channel.send_message(
                        "voice_transcript_ready",
                        VoiceTranscriptPayload(lease_id=payload.lease_id, text=finish_result[1]),
                        timeout=IO_SECONDS,
                    )
                else:
                    await channel.send_message(
                        "voice_failed",
                        VoiceFailedPayload(lease_id=payload.lease_id, code=finish_result[1]),
                    )
                continue

            if op == "voice_capture_cancel":
                if not isinstance(payload, VoiceLeasePayload):
                    raise IPCError("Invalid voice cancel payload.")
                voice_lease_active = False
                cancel_status = await audio_handler.cancel_capture(payload.lease_id)
                if cancel_status == "cancelled":
                    await channel.send_message(
                        "voice_cancelled", VoiceLeasePayload(lease_id=payload.lease_id)
                    )
                else:
                    await channel.send_message(
                        "voice_failed",
                        VoiceFailedPayload(lease_id=payload.lease_id, code="quarantine"),
                    )
                continue

            if op == "voice_speak_start":
                if not isinstance(payload, VoiceSpeakStartPayload):
                    raise IPCError("Invalid voice speak payload.")
                speak_status = await audio_handler.speak(payload.lease_id, payload.text)
                recheck()
                if speak_status == "done":
                    await channel.send_message(
                        "voice_speak_done", VoiceLeasePayload(lease_id=payload.lease_id)
                    )
                else:
                    await channel.send_message(
                        "voice_failed",
                        VoiceFailedPayload(lease_id=payload.lease_id, code=speak_status),
                    )
                continue

            if op == "voice_speak_stop":
                if not isinstance(payload, VoiceLeasePayload):
                    raise IPCError("Invalid voice stop-speak payload.")
                stop_status = await audio_handler.stop_speaking(payload.lease_id)
                if stop_status == "cancelled":
                    await channel.send_message(
                        "voice_cancelled", VoiceLeasePayload(lease_id=payload.lease_id)
                    )
                else:
                    await channel.send_message(
                        "voice_failed",
                        VoiceFailedPayload(lease_id=payload.lease_id, code="quarantine"),
                    )
                continue

            raise IPCError("Unexpected agent request.")
    finally:
        if audio_handler is not None:
            await audio_handler.close()
        channel.close()


def main() -> int:
    if os.name != "nt" or len(sys.argv) != 1 or sys.stdin.isatty():
        return 1
    try:
        with ExitStack() as stack:
            raw = sys.stdin.buffer.read(1025)
            sys.stdin.close()
            if len(raw) > 1024:
                return 1
            bootstrap = decode(Bootstrap, raw)
            entry = entry_digest(Path(__file__))
            if entry != bootstrap.entry_digest:
                raise IPCError("Installed agent entry point changed.")
            native = WindowsIdentity()
            own = native.pin(os.getpid())
            stack.callback(own.close)
            agent = own.identity()
            core = native.pin(bootstrap.core.pid)
            stack.callback(core.close)
            binding = validate_pair(bootstrap.core, agent) + entry.encode("ascii")
            if core.identity() != bootstrap.core:
                raise IPCError("Agent bootstrap peer was replaced.")
            native.require_console(agent.session)
            pipe = WindowsPipe.client(bootstrap.name)
            stack.callback(pipe.close)

            def recheck() -> None:
                if (
                    pipe.peer_pid(server=False) != bootstrap.core.pid
                    or core.identity() != bootstrap.core
                    or own.identity() != agent
                ):
                    raise IPCError("Pipe peer was replaced.")
                native.require_console(agent.session)

            audio_handler = None
            if bootstrap.voice_enrollment is not None:
                from ai_assistant.voice.enrollment import agent_audio

                audio_handler = agent_audio(bootstrap.voice_enrollment, recheck)
                binding += b"/voice/" + bootstrap.voice_enrollment.encode("ascii")
            asyncio.run(
                run_agent(
                    pipe,
                    bytes.fromhex(bootstrap.secret_hex),
                    binding,
                    recheck,
                    audio_handler=audio_handler,
                )
            )
    except (IPCError, GatewayError, VoiceError, OSError, TimeoutError, ValueError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
