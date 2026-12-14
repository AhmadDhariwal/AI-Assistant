"""Bounded wire framing and mutually authenticated, directional IPC."""

import asyncio
import hashlib
import hmac
import json
import secrets
import struct
from collections.abc import Callable
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_FRAME = 65536
VERSION = 1
IO_SECONDS = 2.0
_ROLE = Literal["core", "agent"]
_Operation = Literal["probe", "ready", "shutdown", "closed"]
_HEX = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class IPCError(RuntimeError):
    """An intentionally redacted channel failure."""


class BytePipe(Protocol):
    async def read(self, count: int) -> bytes: ...
    async def write(self, data: bytes) -> None: ...
    def close(self) -> None: ...


class WireModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


class Message(WireModel):
    version: Annotated[int, Field(ge=VERSION, le=VERSION)]
    channel: _HEX
    role: _ROLE
    sequence: Annotated[int, Field(ge=1, lt=2**63)]
    operation: _Operation


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in items:
        if key in value:
            raise ValueError("Duplicate key.")
        value[key] = item
    return value


def decode[T: BaseModel](kind: type[T], content: bytes) -> T:
    try:
        data = json.loads(content.decode("utf-8"), object_pairs_hook=_unique)
        return kind.model_validate(data, strict=True)
    except (ValueError, ValidationError, RecursionError):
        raise IPCError("Invalid IPC message.") from None


async def read_frame(pipe: BytePipe) -> bytes:
    async with asyncio.timeout(IO_SECONDS):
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


async def write_frame(pipe: BytePipe, content: bytes) -> None:
    if not 0 < len(content) <= MAX_FRAME:
        raise IPCError("Invalid IPC frame length.")
    async with asyncio.timeout(IO_SECONDS):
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

    async def send(self, operation: _Operation) -> None:
        if self._closed:
            raise IPCError("IPC channel closed.")
        try:
            message = Message(
                version=VERSION,
                channel=self._channel,
                role=self._role,
                sequence=self._sent + 1,
                operation=operation,
            )
            raw = message.model_dump_json().encode()
            await write_frame(self._pipe, _tag(self._send_key, raw) + raw)
            self._sent += 1
        except BaseException:
            self.close()
            raise

    async def receive(self) -> _Operation:
        if self._closed:
            raise IPCError("IPC channel closed.")
        try:
            packet = await read_frame(self._pipe)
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
            return message.operation
        except BaseException:
            self.close()
            raise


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
        async with asyncio.timeout(IO_SECONDS):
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
