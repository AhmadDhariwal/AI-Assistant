"""One armed invocation per disposable fixture. Stop and the local effect serialize."""

from collections.abc import Callable
from hashlib import sha256
from hmac import compare_digest
from hmac import digest as hmac_digest
from json import dumps
from multiprocessing import get_context, parent_process
from os import getpid
from secrets import token_bytes, token_hex
from threading import Lock
from time import monotonic_ns
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field

from ai_assistant.desktop.ipc import WindowsPipe
from ai_assistant.desktop.protocol import (
    IO_SECONDS,
    IPCError,
    WireModel,
    decode,
    read_frame,
    write_frame,
)
from ai_assistant.desktop.wire import CleanupFailed

if TYPE_CHECKING:
    from ai_assistant.desktop.interlock import LaunchGrant


class FixturePermit:
    def __init__(self, instance: str, expires_ns: int, *, grant: "LaunchGrant | None" = None):
        context = get_context("spawn")
        self._lock = context.Lock()
        self._instance = instance
        self._issuer = getpid()
        self._expires = expires_ns
        self._grant = grant
        self._token = token_bytes(32)
        self._expected = self._authenticator(self._token)
        # Only shared through spawn inheritance. No discoverable token or named endpoint.
        self._claimed = context.Event()
        self._closed = context.Event()

    def _authenticator(self, token: bytes) -> bytes:
        grant = self._grant
        scope = [str(self._issuer), self._instance, str(self._expires), "fixture.set_indicator_on"]
        if grant is not None:
            scope.extend(
                [
                    str(grant.task),
                    str(grant.attempt),
                    str(grant.channel),
                    grant.fingerprint,
                    grant.target_digest,
                    grant.expires.isoformat(),
                    str(grant.generation),
                ]
            )
        return sha256(token + dumps(scope, separators=(",", ":")).encode()).digest()

    def stop(self) -> None:
        if not self._lock.acquire(timeout=0.5):
            raise TimeoutError("Fixture stop unconfirmed")
        try:
            self._closed.set()
        finally:
            self._lock.release()

    def claim(self) -> bytes:
        with self._lock:
            if getpid() != self._issuer:
                raise PermissionError
            if self._closed.is_set() or self._claimed.is_set() or monotonic_ns() >= self._expires:
                raise PermissionError
            self._claimed.set()
            token, self._token = self._token, b""
            return token

    def consume(self, token: bytes, instance: str, set_on: Callable[[], bool]) -> bool:
        # Only the fixture's synchronous local state write belongs under this lock.
        with self._lock:
            if self._closed.is_set() or not self._claimed.is_set():
                return False
            self._closed.set()
            parent = parent_process()
            if (
                instance != self._instance
                or len(token) != 32
                or not compare_digest(self._expected, self._authenticator(token))
                or (
                    getpid() != self._issuer
                    and (parent is None or parent.pid != self._issuer or not parent.is_alive())
                )
                or monotonic_ns() >= self._expires
            ):
                return False
            return set_on()


_PERMIT_ACTION: Literal["fixture.set_indicator_on"] = "fixture.set_indicator_on"
_HEX32 = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
_HEX64 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_UUID_STR = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]


class AuthenticatedFixturePermit(WireModel):
    """Single-use MAC-authenticated permit bound to one Win32 Indicator Fixture instance."""

    permit_id: _HEX32
    task_id: _UUID_STR
    attempt_id: _UUID_STR
    action: Literal["fixture.set_indicator_on"] = _PERMIT_ACTION
    fixture_pid: Annotated[int, Field(gt=0)]
    fixture_created: Annotated[int, Field(gt=0)]
    fixture_hwnd: Annotated[int, Field(gt=0)]
    fixture_instance: _HEX32
    stop_generation: Annotated[int, Field(ge=0)]
    issued_at_ns: Annotated[int, Field(ge=0)]
    expires_at_ns: Annotated[int, Field(gt=0)]
    mac: _HEX64


def _permit_canonical_bytes(permit: AuthenticatedFixturePermit) -> bytes:
    payload = {
        "action": permit.action,
        "attempt_id": permit.attempt_id,
        "expires_at_ns": permit.expires_at_ns,
        "fixture_created": permit.fixture_created,
        "fixture_hwnd": permit.fixture_hwnd,
        "fixture_instance": permit.fixture_instance,
        "fixture_pid": permit.fixture_pid,
        "issued_at_ns": permit.issued_at_ns,
        "permit_id": permit.permit_id,
        "stop_generation": permit.stop_generation,
        "task_id": permit.task_id,
    }
    return b"ai-assistant/fixture-permit/v1\0" + dumps(
        payload, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def sign_fixture_permit(
    *,
    permit_id: str | None = None,
    task_id: str,
    attempt_id: str,
    fixture_pid: int,
    fixture_created: int,
    fixture_hwnd: int,
    fixture_instance: str,
    stop_generation: int,
    issued_at_ns: int,
    expires_at_ns: int,
    secret: bytes,
    action: Literal["fixture.set_indicator_on"] = _PERMIT_ACTION,
) -> AuthenticatedFixturePermit:
    """Create and HMAC-SHA-256 sign a permit bound to the exact target instance."""
    if len(secret) != 32:
        raise IPCError("Invalid fixture permit signing secret.")
    draft = AuthenticatedFixturePermit(
        permit_id=permit_id or token_hex(16),
        task_id=task_id,
        attempt_id=attempt_id,
        action=action,
        fixture_pid=fixture_pid,
        fixture_created=fixture_created,
        fixture_hwnd=fixture_hwnd,
        fixture_instance=fixture_instance,
        stop_generation=stop_generation,
        issued_at_ns=issued_at_ns,
        expires_at_ns=expires_at_ns,
        mac="0" * 64,
    )
    signature = hmac_digest(secret, _permit_canonical_bytes(draft), "sha256").hex()
    return draft.model_copy(update={"mac": signature})


def verify_fixture_permit(permit: AuthenticatedFixturePermit, secret: bytes) -> bool:
    """Verify HMAC-SHA-256 signature over canonical permit fields."""
    if len(secret) != 32:
        return False
    expected = hmac_digest(secret, _permit_canonical_bytes(permit), "sha256").hex()
    return compare_digest(permit.mac, expected)


class FixturePermitGate:
    """Serializes permit arming, revocation, expiry, single-use check, and Win32 mutation."""

    def __init__(
        self,
        *,
        secret: bytes,
        pid: int,
        created: int,
        hwnd: int,
        instance: str,
        clock: Callable[[], int] = monotonic_ns,
    ) -> None:
        if len(secret) != 32 or pid <= 0 or created <= 0 or hwnd <= 0:
            raise IPCError("Invalid fixture permit gate identity.")
        self._secret = secret
        self._pid = pid
        self._created = created
        self._hwnd = hwnd
        self._instance = instance
        self._clock = clock
        self._lock = Lock()
        self._armed: dict[str, AuthenticatedFixturePermit] = {}
        self._consumed: set[str] = set()
        self._revoked_permanent = False
        self._min_generation = 0

    @property
    def permanently_revoked(self) -> bool:
        with self._lock:
            return self._revoked_permanent

    def _matches_identity(self, permit: AuthenticatedFixturePermit, action: str) -> bool:
        return (
            permit.action == action
            and permit.fixture_pid == self._pid
            and permit.fixture_created == self._created
            and permit.fixture_hwnd == self._hwnd
            and permit.fixture_instance == self._instance
        )

    def arm(self, permit: AuthenticatedFixturePermit, now_ns: int | None = None) -> bool:
        """Validate signature, binding, stop generation, and expiry; arm one unused permit."""
        now = self._clock() if now_ns is None else now_ns
        with self._lock:
            if self._revoked_permanent:
                return False
            if (
                permit.permit_id in self._consumed
                or permit.permit_id in self._armed
                or not verify_fixture_permit(permit, self._secret)
                or not self._matches_identity(permit, _PERMIT_ACTION)
                or permit.stop_generation < self._min_generation
                or now >= permit.expires_at_ns
                or permit.expires_at_ns <= permit.issued_at_ns
            ):
                return False
            self._armed[permit.permit_id] = permit
            return True

    def revoke(
        self,
        *,
        min_generation: int | None = None,
        permanent: bool = False,
        permit_id: str | None = None,
    ) -> int:
        """Revoke armed permits matching the scope, stop generation, or permanent disconnect."""
        with self._lock:
            if permanent:
                self._revoked_permanent = True
                dropped = len(self._armed)
                self._armed.clear()
                return dropped
            if min_generation is not None and min_generation > self._min_generation:
                self._min_generation = min_generation
            to_drop = [
                pid
                for pid, item in self._armed.items()
                if (permit_id is not None and pid == permit_id)
                or item.stop_generation < self._min_generation
            ]
            for pid in to_drop:
                self._armed.pop(pid, None)
            return len(to_drop)

    def consume_and_mutate(
        self,
        permit_id: str,
        action: str,
        mutate: Callable[[], bool],
        now_ns: int | None = None,
    ) -> bool:
        """Atomically verify armed permit, enforce single-use, and execute synchronous mutation."""
        now = self._clock() if now_ns is None else now_ns
        with self._lock:
            if self._revoked_permanent:
                return False
            permit = self._armed.pop(permit_id, None)
            if permit is None or permit_id in self._consumed:
                return False
            self._consumed.add(permit_id)
            if (
                not verify_fixture_permit(permit, self._secret)
                or not self._matches_identity(permit, action)
                or permit.stop_generation < self._min_generation
                or now >= permit.expires_at_ns
            ):
                return False
            return bool(mutate())


FixtureEnvelopeKind = Literal[
    "ready",
    "deliver",
    "deliver_ack",
    "revoke",
    "revoke_ack",
    "invoke",
    "invoke_result",
    "shutdown",
]


class FixturePermitEnvelope(WireModel):
    version: Literal[1] = 1
    channel: _HEX32
    role: Literal["core", "fixture"]
    sequence: Annotated[int, Field(ge=1)]
    kind: FixtureEnvelopeKind
    body: dict[str, Any]


def _frame_tag(key: bytes, data: bytes) -> bytes:
    return hmac_digest(key, data, "sha256")


class FixturePermitChannel:
    """Mutually authenticated, peer-PID-pinned named pipe channel for fixture permits."""

    def __init__(
        self,
        pipe: WindowsPipe,
        channel: str,
        role: Literal["core", "fixture"],
        send_key: bytes,
        receive_key: bytes,
    ) -> None:
        self._pipe = pipe
        self._channel = channel
        self._role: Literal["core", "fixture"] = role
        self._send_key = send_key
        self._receive_key = receive_key
        self._sent = 0
        self._received = 0
        self._closed = False

    @classmethod
    async def accept_and_authenticate(
        cls,
        pipe: WindowsPipe,
        *,
        secret: bytes,
        expected_pid: int | None = None,
        verify_peer: Callable[[int], None] | None = None,
        binding: bytes,
        connect_timeout: float = 5.0,
    ) -> "FixturePermitChannel":
        try:
            await pipe.connect(timeout=connect_timeout)
            return await cls._handshake(
                pipe,
                role="core",
                is_server=True,
                secret=secret,
                expected_pid=expected_pid,
                verify_peer=verify_peer,
                binding=binding,
            )
        except BaseException:
            pipe.close()
            raise

    @classmethod
    async def connect_and_authenticate(
        cls,
        pipe_name: str,
        *,
        secret: bytes,
        expected_pid: int,
        binding: bytes,
    ) -> "FixturePermitChannel":
        pipe = WindowsPipe.client(pipe_name)
        try:
            return await cls._handshake(
                pipe,
                role="fixture",
                is_server=False,
                secret=secret,
                expected_pid=expected_pid,
                verify_peer=None,
                binding=binding,
            )
        except BaseException:
            pipe.close()
            raise

    @classmethod
    async def _handshake(
        cls,
        pipe: WindowsPipe,
        *,
        role: Literal["core", "fixture"],
        is_server: bool,
        secret: bytes,
        expected_pid: int | None,
        verify_peer: Callable[[int], None] | None,
        binding: bytes,
    ) -> "FixturePermitChannel":
        if len(secret) != 32 or (expected_pid is None and verify_peer is None) or not binding:
            raise IPCError("Invalid fixture channel bootstrap.")
        if expected_pid is not None and expected_pid <= 0:
            raise IPCError("Invalid fixture channel peer PID.")

        def check_peer() -> None:
            actual = pipe.peer_pid(server=is_server)
            if expected_pid is not None and actual != expected_pid:
                raise IPCError("Fixture pipe peer PID mismatch.")
            if verify_peer is not None:
                verify_peer(actual)

        check_peer()
        own_nonce = token_bytes(32)
        prefix = b"ai-assistant/fixture-channel/v1\0" + sha256(binding).digest()
        if role == "core":
            await write_frame(pipe, own_nonce, timeout=IO_SECONDS)
            response = await read_frame(pipe, timeout=IO_SECONDS)
            if len(response) != 64:
                raise IPCError("Invalid fixture handshake.")
            transcript = prefix + own_nonce + response[:32]
            if not compare_digest(response[32:], _frame_tag(secret, b"fixture\0" + transcript)):
                raise IPCError("Invalid fixture handshake MAC.")
            await write_frame(pipe, _frame_tag(secret, b"core\0" + transcript), timeout=IO_SECONDS)
        else:
            core_nonce = await read_frame(pipe, timeout=IO_SECONDS)
            if len(core_nonce) != 32:
                raise IPCError("Invalid fixture handshake.")
            transcript = prefix + core_nonce + own_nonce
            await write_frame(
                pipe,
                own_nonce + _frame_tag(secret, b"fixture\0" + transcript),
                timeout=IO_SECONDS,
            )
            ack = await read_frame(pipe, timeout=IO_SECONDS)
            if not compare_digest(ack, _frame_tag(secret, b"core\0" + transcript)):
                raise IPCError("Invalid fixture handshake MAC.")
        check_peer()
        core_key = _frame_tag(secret, b"fixture-core-to-agent\0" + transcript)
        fixture_key = _frame_tag(secret, b"fixture-agent-to-core\0" + transcript)
        channel = _frame_tag(secret, b"fixture-channel\0" + transcript)[:16].hex()
        send_key, recv_key = (core_key, fixture_key) if role == "core" else (fixture_key, core_key)
        return cls(pipe, channel, role, send_key, recv_key)

    async def send(
        self, kind: FixtureEnvelopeKind, body: dict[str, Any], *, timeout: float | None = None
    ) -> None:
        if self._closed:
            raise IPCError("Fixture permit channel closed.")
        try:
            env = FixturePermitEnvelope(
                channel=self._channel,
                role=self._role,
                sequence=self._sent + 1,
                kind=kind,
                body=body,
            )
            raw = env.model_dump_json().encode("utf-8")
            await write_frame(self._pipe, _frame_tag(self._send_key, raw) + raw, timeout=timeout)
            self._sent += 1
        except BaseException:
            self.close()
            raise

    async def receive(self, *, timeout: float | None = None) -> FixturePermitEnvelope:
        if self._closed:
            raise IPCError("Fixture permit channel closed.")
        try:
            packet = await read_frame(self._pipe, timeout=timeout)
            if len(packet) <= 32:
                raise IPCError("Invalid fixture envelope MAC.")
            mac, raw = packet[:32], packet[32:]
            if not compare_digest(mac, _frame_tag(self._receive_key, raw)):
                raise IPCError("Invalid fixture envelope MAC.")
            env = decode(FixturePermitEnvelope, raw)
            if (
                env.channel != self._channel
                or env.role == self._role
                or env.sequence != self._received + 1
            ):
                raise IPCError("Invalid fixture envelope channel, role, or sequence.")
            self._received = env.sequence
            return env
        except BaseException:
            self.close()
            raise

    async def deliver(self, permit: AuthenticatedFixturePermit) -> bool:
        await self.send("deliver", {"permit": permit.model_dump(mode="json")})
        reply = await self.receive()
        if reply.kind != "deliver_ack":
            raise IPCError("Unexpected fixture deliver reply.")
        return bool(reply.body.get("accepted") is True)

    async def revoke(
        self,
        stop_generation: int,
        reason: str,
        *,
        permit_id: str | None = None,
        permanent: bool = False,
    ) -> int:
        body: dict[str, Any] = {
            "stop_generation": stop_generation,
            "reason": reason,
            "permanent": permanent,
        }
        if permit_id is not None:
            body["permit_id"] = permit_id
        await self.send("revoke", body)
        reply = await self.receive()
        if reply.kind != "revoke_ack":
            raise IPCError("Unexpected fixture revoke reply.")
        dropped = reply.body.get("revoked", 0)
        return int(dropped) if isinstance(dropped, int) else 0

    async def invoke(self, permit_id: str) -> bool:
        await self.send("invoke", {"permit_id": permit_id})
        reply = await self.receive()
        if reply.kind != "invoke_result":
            raise IPCError("Unexpected fixture invoke reply.")
        return bool(reply.body.get("mutated") is True)

    async def shutdown(self) -> None:
        if self._closed:
            return
        try:
            await self.send("shutdown", {})
        except IPCError:
            pass
        finally:
            self.close()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._pipe.close()

    def close_and_verify(self) -> None:
        try:
            self.close()
        except OSError as exc:
            raise CleanupFailed("Fixture permit channel close failed.") from exc
