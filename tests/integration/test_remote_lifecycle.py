"""Turning remote on and off (T15, T16, T17 without a phone). Processes, pipe and port are REAL
WINDOWS; the service manager, publishing, network block and 12-hour clock are SIMULATED."""

import asyncio
import os
import socket
import time

import pytest
from remote_fixture import Rig, rig

from ai_assistant.gateway.probe import network_block, probe
from ai_assistant.remote import host
from ai_assistant.remote.controller import RemoteUnavailable
from ai_assistant.remote.host import WindowsService


def port_free(port: int) -> bool:
    return host.listeners(port) == []


async def test_real_off_at_start_then_on_and_off_in_order() -> None:
    async with rig() as item:
        await item.controller.start()
        assert (await item.controller.status()).state == "off"
        assert item.log == ["clear", "stop"]  # Publishing is cleared before the gateway stops.
        assert item.service.process is None and port_free(item.port)
        item.log.clear()
        await item.controller.turn_on()
        status = await item.controller.status()
        assert (status.state, status.seconds_left) == ("on", 12 * 3600)
        assert item.log == ["clear", "stop", "start", "enable"]
        assert host.listeners(item.port) == [("127.0.0.1", item.service.process.pid)]
        await item.controller.turn_on()  # Pressing On again changes nothing, including the time.
        assert item.service.starts == 1
        item.log.clear()
        await item.controller.turn_off()
        assert item.log == ["disable", "stop"]
        assert item.devices.ended == 1
        assert (await item.controller.status()).state == "off"
        assert item.service.pid() is None and port_free(item.port)
        assert [event for event, _ in item.events] == [
            "remote_start_requested",
            "remote_on",
            "remote_off",
        ]


async def test_real_expiry_with_a_test_clock() -> None:
    async with rig() as item:
        await item.on()
        item.clock.now += 12 * 3600 - 1
        assert (await item.controller.status()).seconds_left == 1
        assert (await item.http("GET", "/v1/status"))[0] == 200
        item.clock.now += 2  # The same as waking up after the end.
        status, _ = await item.http("GET", "/v1/status")
        assert status == 503
        await item.until("off")
        result = await item.controller.status()
        assert "12-hour limit" in result.warning
        assert item.log[-2:] == ["disable", "stop"]
        assert ("remote_expired", 0) in item.events


async def test_real_gateway_crash_disables_publishing_and_never_restarts() -> None:
    async with rig() as item:
        await item.on()
        started = time.perf_counter()
        item.service.process.kill()
        async with asyncio.timeout(5):
            while item.serve.on:
                await asyncio.sleep(0.005)
        assert time.perf_counter() - started < 2
        await item.until("off")
        assert "stopped unexpectedly" in (await item.controller.status()).warning
        await asyncio.sleep(0.5)
        assert item.service.starts == 1 and item.devices.revoked == 0
        await item.controller.turn_on()  # Only the owner can start it again.
        assert (await item.controller.status()).warning is None


async def test_real_port_taken_after_a_crash_revokes_the_phone() -> None:
    async with rig() as item:
        await item.on()
        # Reported as if a program had already taken the port when the crash was noticed.
        item.foreign = [("127.0.0.1", os.getpid())]
        item.service.process.kill()
        await item.until("off")
        assert item.devices.revoked == 1
        assert f"process {os.getpid()}" in (await item.controller.status()).warning
        assert ("remote_port_taken", 0) in item.events


@pytest.mark.parametrize("saved", [True, False])
async def test_real_port_taken_while_remote_starts_revokes_the_phone(saved: bool) -> None:
    """The gateway crashes after publishing began, but before remote counts as on."""
    async with rig() as item:
        enable, revoke = item.serve.enable, item.devices.revoke_all

        def crash(port: int) -> None:
            enable(port)
            item.foreign = [("127.0.0.1", os.getpid())]
            item.service.process.kill()
            until = time.monotonic() + 5
            while not item.controller._link.closed and time.monotonic() < until:
                time.sleep(0.01)

        def fail() -> None:
            revoke()
            raise OSError

        item.serve.enable = crash
        if not saved:
            item.devices.revoke_all = fail
        with pytest.raises(RemoteUnavailable):
            await item.on()
        status = await item.controller.status()
        assert item.devices.revoked == 1 and status.state == "off" and not item.serve.on
        assert f"process {os.getpid()}" in status.warning
        assert ("the phone was revoked" in status.warning) is saved
        assert ("could NOT be revoked" in status.warning) is not saved
        assert ("remote_port_taken", 0) in item.events


async def test_real_core_crash_leaves_the_gateway_refusing_then_stopping() -> None:
    async with rig(hold=1.5) as item:
        await item.on()
        process = item.service.process
        # The same effect as the core process ending: its end of the pipe closes.
        item.controller._lost = lambda reason: None
        item.controller._link._on_lost = lambda reason: None
        item.controller._pipe.close()
        await asyncio.sleep(0.3)
        assert (await item.http("GET", "/v1/status"))[0] == 503
        assert host.listeners(item.port) == [("127.0.0.1", process.pid)]
        assert await asyncio.to_thread(process.wait, 4) == 0
        assert port_free(item.port)


async def test_real_core_hang_makes_the_gateway_refuse_and_keep_the_port() -> None:
    async with rig(hold=0.1) as item:
        await item.on()
        request = asyncio.create_task(asyncio.to_thread(_later, item, 3.2))
        await asyncio.sleep(0.2)
        time.sleep(4.5)  # The core's event loop does nothing.  # noqa: ASYNC251
        assert (await request)[0] == 503
        assert host.listeners(item.port) == [("127.0.0.1", item.service.process.pid)]
        await asyncio.sleep(1)  # A short hang is not a crash: it recovers by itself.
        assert (await item.http("GET", "/v1/status"))[0] == 200


def _later(item: Rig, delay: float):
    time.sleep(delay)
    return item.request("GET", "/v1/status")


async def test_real_silent_gateway_is_turned_off() -> None:
    async with rig() as item:
        await item.on()
        link = item.controller._link
        link.silent_for = lambda: 6.0
        await item.until("off")
        assert "stopped answering" in (await item.controller.status()).warning


async def test_real_publishing_that_cannot_be_disabled_keeps_the_port() -> None:
    async with rig() as item:
        await item.on()
        item.serve.works = False
        await item.controller.turn_off()
        status = await item.controller.status()
        assert status.state == "unavailable" and status.warning is not None
        assert host.listeners(item.port) == [("127.0.0.1", item.service.process.pid)]
        assert (await item.http("GET", "/v1/status"))[0] == 503
        with pytest.raises(RemoteUnavailable):
            await item.controller.turn_on()
        item.serve.works = True
        await item.controller.turn_off()  # Trying again works.
        assert (await item.controller.status()).state == "off"
        assert port_free(item.port)


async def test_real_off_interrupts_a_slow_start() -> None:
    async with rig() as item:
        await item.controller.start()
        item.service.start = lambda name: item.log.append("start")  # Never connects.
        turning_on = asyncio.create_task(item.controller.turn_on())
        await item.until("starting")
        await asyncio.sleep(0.3)
        started = time.perf_counter()
        await item.controller.turn_off()
        assert time.perf_counter() - started < 2
        with pytest.raises(RemoteUnavailable):
            await turning_on
        assert (await item.controller.status()).state == "off"
        assert "enable" not in item.log


async def test_real_missing_network_block_stops_the_start() -> None:
    """No block is installed in Stage 1A, so the real self-test must fail and remote stays off."""
    listener = None
    if port_free(8000):
        listener = socket.create_server(("127.0.0.1", 8000))
    try:
        assert network_block()[0] == "open"
        async with rig(real_probe=True) as item:
            with pytest.raises(RemoteUnavailable, match="NETWORK_BLOCK_MISSING"):
                await item.on()
            status = await item.controller.status()
            assert status.state == "off" and "network block" in status.warning
            assert "enable" not in item.log and item.service.pid() is None
    finally:
        if listener is not None:
            listener.close()


def test_real_closed_port_is_not_proof_of_a_block() -> None:
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        port = spare.getsockname()[1]
    assert probe(socket.AF_INET, "127.0.0.1", port) in ("refused", "error")


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OSError(0, "WSAEACCES", None, 10013), "blocked"),
        (OSError(0, "WSAECONNREFUSED", None, 10061), "refused"),
        (OSError(0, "WSAETIMEDOUT", None, 10060), "error"),
        (TimeoutError("timed out"), "error"),  # Python's own timeout has no Windows code.
        (PermissionError(13, "not from Winsock"), "error"),
        (None, "open"),
    ],
)
async def test_sim_only_a_real_block_code_lets_remote_turn_on(
    monkeypatch: pytest.MonkeyPatch, failure: OSError | None, expected: str
) -> None:
    """Python turns Windows error 10013 into errno 13, so only winerror shows a block."""

    def connect(self: socket.socket, address: object) -> None:
        if failure is not None:
            raise failure

    with monkeypatch.context() as patched:
        patched.setattr(socket.socket, "connect", connect)
        assert network_block() == (expected, expected)
    hello = {"v4": expected, "v6": expected}
    accepted = Rig().controller._probe_ok(hello)
    assert accepted == (expected == "blocked")
    assert not Rig().controller._probe_ok(hello | {"v6": "error"})


def test_real_open_port_is_reported_as_open() -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        assert probe(socket.AF_INET, "127.0.0.1", listener.getsockname()[1]) == "open"


async def test_sim_leftovers_and_failures_keep_remote_unavailable() -> None:
    item = Rig()
    item.serve.works = False
    await item.controller.start()
    assert (await item.controller.status()).state == "unavailable"
    assert "stop" not in item.log  # The gateway is not stopped while publishing may be on.
    item.serve.works = True
    item.service.stop = lambda: False
    await item.controller.start()
    status = await item.controller.status()
    assert status.state == "unavailable" and "did not stop" in status.warning

    def broken() -> bool:
        raise OSError("service manager")

    item.service.installed = broken
    await item.controller.start()
    assert (await item.controller.status()).state == "unavailable"
    with pytest.raises(RemoteUnavailable):
        await item.controller.turn_on()


async def test_sim_setup_is_noticed_without_a_restart() -> None:
    item = Rig()
    item.service.present = False
    await item.controller.start()
    assert (await item.controller.status()).state == "not_installed"
    with pytest.raises(RemoteUnavailable, match="REMOTE_NOT_INSTALLED"):
        await item.controller.turn_on()
    item.service.present = True
    assert (await item.controller.status()).state == "off"


async def test_real_a_database_failure_does_not_prevent_turning_off() -> None:
    async with rig() as item:
        await item.on()

        def failing(event: str, count: int) -> None:
            raise OSError("disk")

        item.controller._audit_write = failing
        await item.controller.turn_off()
        assert (await item.controller.status()).state == "off" and not item.serve.on


def test_real_production_parts_on_this_laptop() -> None:
    """Read-only questions to Windows. They describe the state before setup."""
    service = WindowsService("AIAssistantNoSuchService")
    assert not service.installed() and service.pid() is None and service.stop()
    with pytest.raises(OSError):
        service.start("x")
    running = WindowsService("EventLog")
    assert running.installed() and running.pid()
    assert host.program(os.getpid()).lower().startswith("python")
    assert host.program(4) == "unknown program"
