"""Bounded wire framing and mutually authenticated, directional IPC."""

import asyncio
import hashlib
import hmac
import secrets
import struct
from collections.abc import Callable
from typing import Annotated, Literal, Self
from typing import Protocol as TypingProtocol

from pydantic import Field, model_validator

from ai_assistant.desktop.target import Indicator, Snapshot, Target
from ai_assistant.desktop.wire import CleanupFailed, IPCError, WireModel, decode
from ai_assistant.voice.contracts import MAX_PCM, MAX_SPEECH, MAX_TEXT, SECONDS

MAX_FRAME = 65536
VERSION = 1
IO_SECONDS = 2.0
AUTH_SECONDS = 2.0
MAX_IO_SECONDS = 35.0
_ROLE = Literal["core", "agent"]
_HEX = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_UUID_STR = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]

_Operation = Literal[
    "probe",
    "ready",
    "shutdown",
    "closed",
    "fixture_enroll",
    "fixture_enrolled",
    "fixture_observe",
    "fixture_observed",
    "fixture_verify_contract",
    "fixture_contract_verified",
    "fixture_cancel",
    "fixture_cancelled",
    "voice_capture_start",
    "voice_capture_ready",
    "voice_capture_poll",
    "voice_capture_active",
    "voice_capture_finish",
    "voice_transcript_ready",
    "voice_capture_cancel",
    "voice_speak_start",
    "voice_speak_done",
    "voice_speak_stop",
    "voice_cancelled",
    "voice_failed",
]

__all__ = [
    "AgentAudioHandler",
    "BytePipe",
    "Channel",
    "CleanupFailed",
    "FixtureCancelPayload",
    "FixtureContractPayload",
    "FixtureContractVerifiedPayload",
    "FixtureEnrollPayload",
    "FixtureObserver",
    "FixtureObservePayload",
    "FixtureSnapshotPayload",
    "IO_SECONDS",
    "IPCError",
    "MAX_FRAME",
    "MAX_IO_SECONDS",
    "Message",
    "Payload",
    "VERSION",
    "VoiceCaptureStartPayload",
    "VoiceFailedCode",
    "VoiceFailedPayload",
    "VoiceLeasePayload",
    "VoiceSpeakStartPayload",
    "VoiceTranscriptPayload",
    "WireModel",
    "authenticate",
    "decode",
    "read_frame",
    "write_frame",
]

VoiceFailedCode = Literal[
    "device_unavailable",
    "empty_transcript",
    "capture_expired",
    "adapter_error",
    "quarantine",
]


class FixtureEnrollPayload(WireModel):
    window_class: Literal["AIAssistant.P2.Indicator.v1"] = "AIAssistant.P2.Indicator.v1"


class FixtureObservePayload(WireModel):
    target_digest: _SHA256


class FixtureSnapshotPayload(WireModel):
    snapshot: Snapshot
    indicator: Indicator


class FixtureContractPayload(WireModel):
    attempt_id: _UUID_STR
    target_digest: _SHA256
    scope_digest: _SHA256
    approval_fingerprint: _SHA256
    expected: Indicator


class FixtureContractVerifiedPayload(WireModel):
    attempt_id: _UUID_STR
    target_digest: _SHA256
    indicator: Indicator
    native_mutation_enabled: Literal[False] = False


class FixtureCancelPayload(WireModel):
    attempt_id: _UUID_STR


class VoiceCaptureStartPayload(WireModel):
    lease_id: _UUID_STR
    max_seconds: Annotated[int, Field(ge=1, le=SECONDS)] = SECONDS
    max_pcm_bytes: Annotated[int, Field(ge=2, le=MAX_PCM)] = MAX_PCM


class VoiceLeasePayload(WireModel):
    lease_id: _UUID_STR


class VoiceSpeakStartPayload(WireModel):
    lease_id: _UUID_STR
    text: Annotated[str, Field(min_length=1, max_length=MAX_SPEECH, repr=False)]


class VoiceTranscriptPayload(WireModel):
    lease_id: _UUID_STR
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT, repr=False)]


class VoiceFailedPayload(WireModel):
    lease_id: _UUID_STR
    code: VoiceFailedCode


Payload = (
    FixtureEnrollPayload
    | FixtureObservePayload
    | FixtureSnapshotPayload
    | FixtureContractPayload
    | FixtureContractVerifiedPayload
    | FixtureCancelPayload
    | VoiceCaptureStartPayload
    | VoiceLeasePayload
    | VoiceSpeakStartPayload
    | VoiceTranscriptPayload
    | VoiceFailedPayload
)

_OPERATION_RULES: dict[str, tuple[str, type[WireModel] | None]] = {
    "probe": ("core", None),
    "shutdown": ("core", None),
    "ready": ("agent", None),
    "closed": ("agent", None),
    "fixture_enroll": ("core", FixtureEnrollPayload),
    "fixture_enrolled": ("agent", FixtureSnapshotPayload),
    "fixture_observe": ("core", FixtureObservePayload),
    "fixture_observed": ("agent", FixtureSnapshotPayload),
    "fixture_verify_contract": ("core", FixtureContractPayload),
    "fixture_contract_verified": ("agent", FixtureContractVerifiedPayload),
    "fixture_cancel": ("core", FixtureCancelPayload),
    "fixture_cancelled": ("agent", FixtureCancelPayload),
    "voice_capture_start": ("core", VoiceCaptureStartPayload),
    "voice_capture_ready": ("agent", VoiceLeasePayload),
    "voice_capture_poll": ("core", VoiceLeasePayload),
    "voice_capture_active": ("agent", VoiceLeasePayload),
    "voice_capture_finish": ("core", VoiceLeasePayload),
    "voice_transcript_ready": ("agent", VoiceTranscriptPayload),
    "voice_capture_cancel": ("core", VoiceLeasePayload),
    "voice_speak_start": ("core", VoiceSpeakStartPayload),
    "voice_speak_done": ("agent", VoiceLeasePayload),
    "voice_speak_stop": ("core", VoiceLeasePayload),
    "voice_cancelled": ("agent", VoiceLeasePayload),
    "voice_failed": ("agent", VoiceFailedPayload),
}


class BytePipe(TypingProtocol):
    async def read(self, count: int) -> bytes: ...
    async def write(self, data: bytes) -> None: ...
    def close(self) -> None: ...


class FixtureObserver(TypingProtocol):
    """Read-only observer protocol satisfied by ``WindowsIndicatorReader`` and test doubles."""

    def snapshot(self) -> Snapshot: ...
    def read(self, enrollment: Target) -> Indicator: ...


class AgentAudioHandler(TypingProtocol):
    """Per-user agent audio handler; keeps raw PCM inside the worker process."""

    async def start_capture(
        self, lease_id: str, max_seconds: int, max_pcm_bytes: int
    ) -> Literal["ready", "device_unavailable", "adapter_error", "quarantine"]: ...

    async def poll_capture(
        self, lease_id: str
    ) -> Literal[
        "active", "device_unavailable", "capture_expired", "adapter_error", "quarantine"
    ]: ...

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
    ): ...

    async def cancel_capture(self, lease_id: str) -> Literal["cancelled", "quarantine"]: ...
    async def speak(
        self, lease_id: str, text: str
    ) -> Literal["done", "adapter_error", "quarantine"]: ...
    async def stop_speaking(self, lease_id: str) -> Literal["cancelled", "quarantine"]: ...
    async def close(self) -> bool: ...


class Message(WireModel):
    version: Annotated[int, Field(ge=VERSION, le=VERSION)]
    channel: _HEX
    role: _ROLE
    sequence: Annotated[int, Field(ge=1, lt=2**63)]
    operation: _Operation
    payload: Payload | None = None

    @model_validator(mode="before")
    @classmethod
    def resolve_operation_payload(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        op = data.get("operation")
        if not isinstance(op, str) or op not in _OPERATION_RULES:
            return data
        _, payload_type = _OPERATION_RULES[op]
        raw_payload = data.get("payload")
        if payload_type is None or raw_payload is None or isinstance(raw_payload, WireModel):
            return data
        if not isinstance(raw_payload, dict):
            raise ValueError("Invalid IPC payload container.")
        parsed = payload_type.model_validate(raw_payload, strict=True)
        return {**data, "payload": parsed}

    @model_validator(mode="after")
    def validate_operation_contract(self) -> Self:
        expected_role, payload_type = _OPERATION_RULES[self.operation]
        if self.role != expected_role:
            raise ValueError("Invalid IPC operation role.")
        if payload_type is None:
            if self.payload is not None:
                raise ValueError("Unexpected IPC payload.")
        elif type(self.payload) is not payload_type:
            raise ValueError("Mismatched IPC payload.")
        return self


def _effective_timeout(timeout: float | None) -> float:
    resolved = IO_SECONDS if timeout is None else timeout
    if not 0 < resolved <= MAX_IO_SECONDS:
        raise IPCError("Invalid IPC timeout.")
    return resolved


async def read_frame(pipe: BytePipe, *, timeout: float | None = None) -> bytes:
    async with asyncio.timeout(_effective_timeout(timeout)):
        size = struct.unpack("!I", await _read_exactly(pipe, 4))[0]
        if size == 0 or size > MAX_FRAME:
            raise IPCError("Invalid IPC frame length.")
        return await _read_exactly(pipe, size)


async def _read_exactly(pipe: BytePipe, size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        chunk = await pipe.read(size - len(result))
        if not chunk or len(chunk) > size - len(result):
            raise IPCError("IPC frame interrupted.")
        result.extend(chunk)
    return bytes(result)


async def write_frame(pipe: BytePipe, content: bytes, *, timeout: float | None = None) -> None:
    if not 0 < len(content) <= MAX_FRAME:
        raise IPCError("Invalid IPC frame length.")
    async with asyncio.timeout(_effective_timeout(timeout)):
        await pipe.write(struct.pack("!I", len(content)) + content)


def _tag(key: bytes, content: bytes) -> bytes:
    return hmac.digest(key, content, "sha256")


class Channel:
    """Single outstanding exchange per endpoint. Any failure invalidates the channel."""

    def __init__(
        self, pipe: BytePipe, channel: str, role: _ROLE, send_key: bytes, receive_key: bytes
    ) -> None:
        self._pipe = pipe
        self._channel = channel
        self._role = role
        self._send_key = send_key
        self._receive_key = receive_key
        self._sent = self._received = 0
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._pipe.close()

    async def send_message(
        self,
        operation: _Operation,
        payload: Payload | None = None,
        *,
        timeout: float | None = None,
    ) -> None:
        if self._closed:
            raise IPCError("IPC channel closed.")
        try:
            message = Message(
                version=VERSION,
                channel=self._channel,
                role=self._role,
                sequence=self._sent + 1,
                operation=operation,
                payload=payload,
            )
            raw = message.model_dump_json(exclude_none=True).encode()
            await write_frame(self._pipe, _tag(self._send_key, raw) + raw, timeout=timeout)
            self._sent += 1
        except BaseException:
            self.close()
            raise

    async def receive_message(self, *, timeout: float | None = None) -> Message:
        if self._closed:
            raise IPCError("IPC channel closed.")
        try:
            packet = await read_frame(self._pipe, timeout=timeout)
            if len(packet) <= 32:
                raise IPCError("Invalid IPC authentication tag.")
            mac, raw = packet[:32], packet[32:]
            if not hmac.compare_digest(mac, _tag(self._receive_key, raw)):
                raise IPCError("Invalid IPC authentication tag.")
            message = decode(Message, raw)
            if (
                message.channel != self._channel
                or message.role == self._role
                or message.sequence != self._received + 1
            ):
                raise IPCError("Invalid IPC channel, role, or sequence.")
            self._received = message.sequence
            return message
        except BaseException:
            self.close()
            raise

    async def send(self, operation: _Operation) -> None:
        await self.send_message(operation)

    async def receive(self) -> _Operation:
        return (await self.receive_message()).operation


async def authenticate(
    pipe: BytePipe,
    *,
    role: _ROLE,
    secret: bytes,
    binding: bytes,
    recheck_peer: Callable[[], None],
) -> Channel:
    """Bind fresh nonces and directional keys to ordered independently verified identities."""
    try:
        if len(secret) != 32 or not binding:
            raise IPCError("Invalid IPC bootstrap.")
        recheck_peer()
        own_nonce = secrets.token_bytes(32)
        prefix = b"ai-assistant/desktop-ipc/v1\0" + hashlib.sha256(binding).digest()
        async with asyncio.timeout(AUTH_SECONDS):
            if role == "core":
                await write_frame(pipe, own_nonce)
                response = await read_frame(pipe)
                if len(response) != 64:
                    raise IPCError("Invalid IPC handshake.")
                transcript = prefix + own_nonce + response[:32]
                if not hmac.compare_digest(response[32:], _tag(secret, b"agent\0" + transcript)):
                    raise IPCError("Invalid IPC handshake.")
                await write_frame(pipe, _tag(secret, b"core\0" + transcript))
            else:
                core_nonce = await read_frame(pipe)
                if len(core_nonce) != 32:
                    raise IPCError("Invalid IPC handshake.")
                transcript = prefix + core_nonce + own_nonce
                await write_frame(pipe, own_nonce + _tag(secret, b"agent\0" + transcript))
                if not hmac.compare_digest(
                    await read_frame(pipe), _tag(secret, b"core\0" + transcript)
                ):
                    raise IPCError("Invalid IPC handshake.")
        recheck_peer()
        core_key = _tag(secret, b"core-to-agent\0" + transcript)
        agent_key = _tag(secret, b"agent-to-core\0" + transcript)
        channel = _tag(secret, b"channel\0" + transcript)[:16].hex()
        sending, receiving = (core_key, agent_key) if role == "core" else (agent_key, core_key)
        return Channel(pipe, channel, role, sending, receiving)
    except BaseException:
        pipe.close()
        raise
