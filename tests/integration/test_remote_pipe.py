"""The gateway pipe on REAL WINDOWS. The client's identity is the owner's own SID, injected by the
tests; the service account itself is tested in Stage 1B."""

import asyncio
import ctypes
import json
import os
import threading
import time

import pytest
from remote_fixture import ALL_FIXES, LOGIN, SESSION, Clock, Rig

from ai_assistant.remote import clock as clocks
from ai_assistant.remote import wire
from ai_assistant.remote.constants import SERVICE_NAME, SERVICE_SID, service_sid
from ai_assistant.remote.controller import RemoteUnavailable
from ai_assistant.remote.winpipe import (
    Pipe,
    PipeError,
    PipeTimeout,
    _check_token_buffer_bounds,
    _query_token_sids,
    current_service_identity,
    current_user_sid,
    new_name,
    resolve_token_identity,
)

ME = current_user_sid()
OTHER = "S-1-5-21-1-2-3-1001"


def pair() -> tuple[Pipe, Pipe]:
    name = new_name()
    server = Pipe.server(name, client_sid=ME)
    client = Pipe.client(name, owner_sid=ME)
    server.connect(1)
    return server, client


def test_real_service_sid_is_the_one_windows_uses() -> None:
    assert service_sid("TrustedInstaller") == (
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
    )
    assert SERVICE_SID == service_sid(SERVICE_NAME.upper())


def test_real_owner_process_cannot_open_the_production_pipe() -> None:
    """Only the service SID is allowed, so even the owner's own programs are refused (T05)."""
    name = new_name()
    server = Pipe.server(name, client_sid=SERVICE_SID)
    try:
        with pytest.raises(PipeError, match="PIPE_UNAVAILABLE"):
            Pipe.client(name, owner_sid=ME)
        assert ctypes.get_last_error() == 5
    finally:
        server.close()


def test_real_client_refuses_a_pipe_with_another_owner() -> None:
    name = new_name()
    server = Pipe.server(name, client_sid=ME)
    try:
        with pytest.raises(PipeError, match="WRONG_PIPE_OWNER"):
            Pipe.client(name, owner_sid=OTHER)
    finally:
        server.close()


def test_real_second_instance_and_second_client_are_refused() -> None:
    name = new_name()
    server = Pipe.server(name, client_sid=ME)
    client = Pipe.client(name, owner_sid=ME)
    try:
        with pytest.raises(PipeError):
            Pipe.server(name, client_sid=ME)
        with pytest.raises(PipeError):
            Pipe.client(name, owner_sid=ME)
    finally:
        client.close()
        server.close()


def test_real_remote_client_is_refused() -> None:
    """The same pipe opened through the network path is refused; the local path works."""
    name = new_name()
    server = Pipe.server(name, client_sid=ME)
    try:
        network = name.replace("\\\\.\\", "\\\\127.0.0.1\\")
        with pytest.raises(OSError):
            open(network, "r+b", buffering=0)
        Pipe.client(name, owner_sid=ME).close()
    finally:
        server.close()


def test_real_client_identity_is_read_through_the_pipe() -> None:
    server, client = pair()
    try:
        assert server.client_pid() == os.getpid()
        client.write(wire.frame(b'{"t":"beat"}', 1))
        assert server.read_frame(1)
        assert server.client_sid() == ME
        assert current_user_sid() == ME  # The thread is itself again.
        assert current_service_identity() == ME
    finally:
        client.close()
        server.close()


def test_real_token_groups_and_restricted_sids_readable_on_pipe_identification_token() -> None:
    """Confirm Windows allows TokenGroups and TokenRestrictedSids on an Identification token."""
    from ctypes import wintypes as w

    from ai_assistant.remote.winpipe import api, close_handle

    server, client = pair()
    try:
        client.write(wire.frame(b'{"t":"beat"}', 1))
        assert server.read_frame(1)
        token = w.HANDLE()
        thread = api("kernel32", "GetCurrentThread", w.HANDLE)()
        become = api("advapi32", "ImpersonateNamedPipeClient", w.BOOL, w.HANDLE)
        open_tok = api(
            "advapi32", "OpenThreadToken", w.BOOL, w.HANDLE, w.DWORD, w.BOOL, ctypes.c_void_p
        )
        revert = api("advapi32", "RevertToSelf", w.BOOL)
        assert become(server._handle)
        try:
            assert open_tok(thread, 8, True, ctypes.byref(token))
        finally:
            assert revert()
        try:
            groups = _query_token_sids(token, 2)
            restricted = _query_token_sids(token, 11)
            assert len(groups) > 0
            assert isinstance(restricted, list)
        finally:
            close_handle(token)
    finally:
        client.close()
        server.close()


def test_sim_resolve_token_identity_enforces_restricted_local_service() -> None:
    local_svc = "S-1-5-19"
    write_restricted = "S-1-5-33"
    other_svc = "S-1-5-80-1-2-3-4-5"
    enabled = 0x00000004
    deny_only = 0x00000010

    # Valid LocalService + SERVICE_SID_TYPE_RESTRICTED.
    assert (
        resolve_token_identity(
            local_svc,
            [(SERVICE_SID, enabled), ("S-1-5-80-0", enabled)],
            [(SERVICE_SID, 0), (write_restricted, 0)],
        )
        == SERVICE_SID
    )
    # Missing S-1-5-33 (unrestricted LocalService) -> denied.
    assert (
        resolve_token_identity(local_svc, [(SERVICE_SID, enabled)], [(SERVICE_SID, 0)]) == local_svc
    )
    # Missing service SID in restricted SIDs -> denied.
    assert (
        resolve_token_identity(local_svc, [(SERVICE_SID, enabled)], [(write_restricted, 0)])
        == local_svc
    )
    # Deny-only service SID in groups -> denied.
    assert (
        resolve_token_identity(
            local_svc,
            [(SERVICE_SID, enabled | deny_only)],
            [(SERVICE_SID, 0), (write_restricted, 0)],
        )
        == local_svc
    )
    # S-1-5-80-0 (ALL SERVICES) only -> denied.
    assert (
        resolve_token_identity(
            local_svc,
            [("S-1-5-80-0", enabled)],
            [("S-1-5-80-0", 0), (write_restricted, 0)],
        )
        == local_svc
    )
    # Two distinct per-service SIDs -> ambiguous -> denied.
    assert (
        resolve_token_identity(
            local_svc,
            [(SERVICE_SID, enabled), (other_svc, enabled)],
            [(SERVICE_SID, 0), (other_svc, 0), (write_restricted, 0)],
        )
        == local_svc
    )
    # Deny-only attribute on TokenRestrictedSids entries -> denied (defense-in-depth, L-02).
    assert (
        resolve_token_identity(
            local_svc,
            [(SERVICE_SID, enabled)],
            [(SERVICE_SID, deny_only), (write_restricted, 0)],
        )
        == local_svc
    )
    assert (
        resolve_token_identity(
            local_svc,
            [(SERVICE_SID, enabled)],
            [(SERVICE_SID, 0), (write_restricted, deny_only)],
        )
        == local_svc
    )
    # Non-LocalService user (owner test / virtual account) returns raw user SID.
    assert resolve_token_identity(ME, [], []) == ME


def test_sim_token_buffer_bounds_rejects_truncation_and_overflow() -> None:
    # 1 entry at offset 8 with stride 16 fits in 24 bytes, not 23.
    _check_token_buffer_bounds(1, 8, 16, 24)
    _check_token_buffer_bounds(0, 8, 16, 8)
    for count, offset, stride, capacity in (
        (1, 8, 16, 23),
        (2, 8, 16, 39),
        (-1, 8, 16, 64),
        (1, -1, 16, 64),
        (1, 8, 0, 64),
        (1, 16, 8, 8),
        (2**31, 8, 16, 1024),
    ):
        with pytest.raises(PipeError, match="IDENTITY_UNAVAILABLE"):
            _check_token_buffer_bounds(count, offset, stride, capacity)


def test_real_partial_frame_times_out_and_close_wakes_a_reader() -> None:
    server, client = pair()
    client.write(b"\x10\x00")
    started = time.perf_counter()
    with pytest.raises(PipeTimeout):
        server.read_frame()
    assert 1.5 < time.perf_counter() - started < 4
    errors: list[str] = []

    def reader() -> None:
        try:
            client.read_frame()
        except PipeError as error:
            errors.append(str(error))

    thread = threading.Thread(target=reader)
    thread.start()
    time.sleep(0.1)
    client.close()
    thread.join(2)
    server.close()
    assert not thread.is_alive() and errors == ["PIPE_CLOSED"]


def test_real_blocked_write_does_not_block_reading() -> None:
    server, client = pair()
    failed: list[str] = []

    def writer() -> None:
        try:
            for _ in range(8):  # More than the pipe holds; nobody reads it.
                server.write(b"x" * wire.MAX_FRAME)
        except PipeError as error:
            failed.append(str(error))

    thread = threading.Thread(target=writer)
    thread.start()
    time.sleep(0.2)
    client.write(wire.frame(b'{"t":"beat"}', 1))
    started = time.perf_counter()
    assert server.read_frame(1)
    assert time.perf_counter() - started < 0.5
    thread.join(5)
    assert failed == ["PIPE_TIMEOUT"]
    client.close()
    server.close()


def test_real_clock_counts_sleep() -> None:
    assert clocks.elapsed() >= clocks.awake() > 0


def test_sim_period_ends_on_either_clock_and_never_grows() -> None:
    asleep, wall = Clock(), Clock()
    period = clocks.Period(100, elapsed=asleep, wall=wall)
    wall.now -= 5000  # Setting the Windows time back gains nothing.
    asleep.now += 60
    assert period.left() == 40
    period.shorten(1000)
    assert period.left() == 40
    period.shorten(10)
    assert period.left() == 10
    asleep.now += 10
    assert period.left() == 0
    forward = clocks.Period(100, elapsed=asleep, wall=wall)
    wall.now += 100
    assert forward.left() == 0


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"[]",
        b'{"s":1,"t":"beat","t":"beat"}',
        b'{"s":1,"t":"beat","x":1}',
        b'{"s":1,"t":"unknown"}',
        b'{"s":true,"t":"beat"}',
        b'{"s":2,"t":"beat"}',
        b'{"t":"beat"}',
        b'{"s":1,"t":["beat"]}',
        b'{"s":1,"t":"cancel","id":0}',
        b'{"s":1,"t":"cancel","id":1.0}',
        b'{"s":1,"t":"cancel","id":NaN}',
        b'{"s":1,"t":"beat"}\xff',
        b"[" * 60000,
        b'{"s":1,"t":"req","id":1,"op":"x","params":{},"body":null,"creds":{"x":"y"},"key":null}',
        b'{"s":1,"t":"req","id":1,"op":"X/..","params":{},"body":null,"creds":{},"key":null}',
    ],
)
def test_sim_malformed_messages_are_refused(content: bytes) -> None:
    with pytest.raises(wire.WireError):
        wire.parse(content, 1, wire.FROM_GATEWAY)


def test_sim_frame_sizes() -> None:
    with pytest.raises(wire.WireError):
        wire.size((wire.MAX_FRAME + 1).to_bytes(4, "little"))
    with pytest.raises(wire.WireError):
        wire.size(b"\0\0\0\0")
    with pytest.raises(wire.TooLarge):
        wire.dumps({"t": "x", "b": "y" * wire.MAX_FRAME})
    with pytest.raises(wire.WireError):
        wire.dumps({"t": "x", "b": float("inf")})
    piece = wire.dumps({"t": "data", "id": wire.MAX_ID, "i": wire.MAX_ID, "b": "A" * 54616})
    assert len(wire.frame(piece, wire.MAX_ID)) <= wire.MAX_FRAME + 4


# A hostile program behind the real pipe, with the core's real link.


class Hostile:
    """A test gateway that sends whatever it wants after a correct greeting."""

    def __init__(self, item: Rig) -> None:
        self.item = item
        self.sequence = 0
        self.pipe: Pipe | None = None
        item.service.fake_pid = os.getpid()
        item.service.start = self.start
        item.service.stop = lambda: True
        item.foreign = [("127.0.0.1", os.getpid())]

    def start(self, name: str) -> None:
        self.pipe = Pipe.client(name, owner_sid=ME)
        self.send(
            {
                "t": "hello",
                "v": wire.VERSION,
                "port": self.item.port,
                "v4": "blocked",
                "v6": "blocked",
            }
        )

    def send(self, message: dict[str, object], sequence: int | None = None) -> None:
        self.sequence += 1
        assert self.pipe is not None
        self.pipe.write(wire.frame(wire.dumps(message), sequence or self.sequence))

    def req(self, identifier: int, op: str, **changes: object) -> None:
        self.send(
            {
                "t": "req",
                "id": identifier,
                "op": op,
                "params": {},
                "body": None,
                "creds": {"session": SESSION, "signature": "device-key", "login": LOGIN},
                "key": None,
                **changes,
            }
        )

    async def answer(self, *kinds: str) -> dict[str, object]:
        assert self.pipe is not None
        async with asyncio.timeout(8):
            while True:
                content = await asyncio.to_thread(self.pipe.read_frame, 5)
                message = json.loads(content)
                if message["t"] in kinds:
                    return message


async def hostile(**options) -> tuple[Rig, Hostile]:
    item = Rig(**options)
    gateway = Hostile(item)
    await item.on()
    return item, gateway


async def test_real_hostile_gateway_cannot_invent_anything() -> None:
    """T11: invented operations, devices and approvals are refused by the core."""
    item, gateway = await hostile(stage=5, fixes=ALL_FIXES)
    task = {"task_id": "00000000-0000-4000-8000-000000000001"}
    attempts = [
        ("system.reset", {}, "UNKNOWN_OPERATION"),
        ("remote.power", {}, "UNKNOWN_OPERATION"),
        ("coding.apply", {"params": task, "body": {}}, "LAPTOP_ONLY"),
        ("system.stop", {"body": {"action": "reset"}}, "LAPTOP_ONLY"),
        ("tasks.list", {"creds": {"session": "x" * 43, "login": LOGIN}}, "UNAUTHORIZED"),
        ("tasks.list", {"creds": {"login": LOGIN}}, "UNAUTHORIZED"),
        ("tasks.list", {"creds": {}}, "WRONG_TAILNET_USER"),
        (
            "coding.approve",
            {
                "params": task,
                "body": {"decision": "approve"},
                "creds": {
                    "session": SESSION,
                    "signature": "device-key",
                    "confirmation": "invented",
                    "login": LOGIN,
                },
            },
            "CONFIRMATION_REQUIRED",
        ),
    ]
    try:
        for number, (name, changes, code) in enumerate(attempts, 1):
            await asyncio.to_thread(gateway.req, number, name, **changes)
            reply = await gateway.answer("fail", "head")
            assert (reply["id"], reply.get("code")) == (number, code)
        assert item.calls == []
    finally:
        await item.controller.shutdown()
    assert ("remote_requests_refused", len(attempts)) in item.events


@pytest.mark.parametrize("attack", ["repeat", "skip", "reuse", "raw", "large", "hello", "flood"])
async def test_real_protocol_attack_closes_the_pipe_and_turns_off(attack: str) -> None:
    item, gateway = await hostile()

    def run() -> None:
        assert gateway.pipe is not None
        if attack == "repeat":
            gateway.send({"t": "beat"}, sequence=1)
        elif attack == "skip":
            gateway.send({"t": "beat"}, sequence=9)
        elif attack == "reuse":
            gateway.req(5, "remote.status")
            gateway.req(5, "remote.status")
        elif attack == "raw":
            gateway.pipe.write(b"\x05\x00\x00\x00{bad}")
        elif attack == "large":
            gateway.pipe.write((2**31).to_bytes(4, "little"))
        elif attack == "hello":
            gateway.send({"t": "hello", "v": 1, "port": 1, "v4": "blocked", "v6": "blocked"})
        else:
            try:
                for _ in range(6000):
                    gateway.send({"t": "beat"})
            except PipeError:
                pass

    try:
        await asyncio.to_thread(run)
        await item.until("off")
        assert not item.serve.on
        assert item.log[-1] == "disable"
        assert item.service.starts == 0  # Never restarted.
    finally:
        await item.controller.shutdown()


async def test_real_wrong_process_or_account_is_refused() -> None:
    for change in ("pid", "sid"):
        item = Rig()
        Hostile(item)
        if change == "pid":
            item.service.fake_pid = os.getppid()
        else:
            # The pipe lets our account in, but the check expects the service's account.
            real = Pipe.client_sid
            Pipe.client_sid = lambda self, real=real: real(self) + "0"
        try:
            with pytest.raises(RemoteUnavailable):
                await item.on()
            status = await item.controller.status()
            assert status.state == "off" and status.warning is not None
            assert "enable" not in item.log
        finally:
            if change == "sid":
                Pipe.client_sid = real
            await item.controller.shutdown()


async def test_real_slow_stream_does_not_delay_emergency_stop() -> None:
    item, gateway = await hostile(stage=5, fixes=ALL_FIXES)

    async def endless(principal, admitted):
        async def events():
            while True:
                yield b"x" * wire.PIECE

        return events()

    item.controller._link._handlers = item.handlers | {"coding.events": endless}
    params = {"task_id": "00000000-0000-4000-8000-000000000001"}
    try:
        for number in (1, 2):
            await asyncio.to_thread(gateway.req, number, "coding.events", params=params)
        await asyncio.to_thread(gateway.req, 3, "coding.events", params=params)
        assert (await gateway.answer("fail"))["code"] == "TOO_MANY_STREAMS"
        await asyncio.sleep(0.3)  # Both streams have used their window and are waiting.
        started = time.perf_counter()
        await asyncio.to_thread(gateway.req, 4, "system.stop", body={"action": "activate"})
        while True:
            reply = await gateway.answer("head", "fail")
            if reply["id"] == 4:
                break
        assert reply["t"] == "head"
        assert time.perf_counter() - started < 1
        assert item.calls == [("system.stop", {"action": "activate"})]
        # Revoking ends both streams within 2 seconds, even though the phone is slow.
        started = time.perf_counter()
        item.devices.revoke_all()
        ended = {(await gateway.answer("fail"))["id"], (await gateway.answer("fail"))["id"]}
        assert ended == {1, 2} and time.perf_counter() - started < 2
    finally:
        await item.controller.shutdown()
