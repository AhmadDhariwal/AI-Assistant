"""A real gateway process answering HTTP. REAL WINDOWS for processes, pipe and port. The service
account, the network block and publishing are SIMULATED."""

import asyncio
import socket
import time
from urllib.parse import quote

import pytest
from remote_fixture import ALL_FIXES, ID, LOGIN, SIGNED, rig

from ai_assistant.api.auth import Principal
from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.identity import Claim, Device
from ai_assistant.remote.permissions import BY_NAME, LAPTOP_CONTROLS, TABLE, Decision

STOP = "/v1/emergency-stop"
KEY_ONLY = {"X-Studio-Signature": "device-key"}


def raw(port: int, content: bytes, wait: float = 8) -> bytes:
    with socket.create_connection(("127.0.0.1", port), wait) as connection:
        connection.sendall(content)
        reply = b""
        while part := connection.recv(4096):
            reply += part
        return reply


async def test_real_stage_one_answers_only_the_status() -> None:
    async with rig() as item:
        await item.on()
        assert await item.http("GET", "/v1/status") == (200, {"connected": True})
        for operation in TABLE:
            expected = "LAPTOP_ONLY" if operation.decision is Decision.LAPTOP else "NOT_ENABLED"
            status, reply = await item.op(operation.name)
            assert (status, reply["error"]["code"]) == (403, expected), operation.name
        status, reply = await item.http("POST", STOP, {}, **KEY_ONLY)
        assert (status, reply["error"]["code"]) == (403, "NOT_ENABLED")
        status, reply = await item.op("system.reset")
        assert (status, reply["error"]["code"]) == (403, "UNKNOWN_OPERATION")
        assert item.calls == []


COMPUTER_ROUTES = [path for _, path in LAPTOP_CONTROLS if path.startswith("/api/v1/computer")]


async def test_real_gateway_refuses_every_computer_route() -> None:
    """ADR-0018: the phone has no name and no path for computer control, even at the last stage."""
    assert len(COMPUTER_ROUTES) == 4
    # No phone operation at all, also none of those that have no route on port 8000.
    assert not [n for n, o in BY_NAME.items() if "computer" in n or "/computer" in o.path]
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        await item.on()
        names = ["computer", "computer.settings", "computer.commands", "computer.result"]
        for method, path in LAPTOP_CONTROLS[-4:]:
            names += [f"{method} {path}", path, path.removeprefix("/api"), path.replace("/", ".")]
        for name in names:
            status, reply = await item.op(quote(name, safe=""))
            # The gateway answers NOT_FOUND for a name it cannot parse, the core UNKNOWN_OPERATION.
            assert (status, reply["error"]["code"]) in (
                (403, "UNKNOWN_OPERATION"),
                (404, "NOT_FOUND"),
            ), name
        for path in COMPUTER_ROUTES:
            url = path.replace("{task_id}", ID)
            for where in (url, url.removeprefix("/api"), "/v1/op" + url.removeprefix("/api/v1")):
                for method in ("GET", "POST"):
                    status, _ = await item.http(method, where, {} if method == "POST" else None)
                    assert status in (403, 404, 405), (method, where, status)
        assert item.calls == []


async def test_real_core_refuses_when_the_gateway_would_allow() -> None:
    """The gateway's copy is raised to Stage 5; the core stays at Stage 1."""
    async with rig(stage=1) as item:
        item.service.options.update(stage=5, fixes=sorted(ALL_FIXES))
        await item.on()
        status, reply = await item.op("chats.list")
        assert (status, reply["error"]["code"]) == (403, "NOT_ENABLED")
        assert item.controller._authority.refused == 1
        assert item.calls == []


async def test_real_http_checks() -> None:
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        await item.on()
        good = PHONE_HOST
        local = f"127.0.0.1:{item.port}"
        for host in (
            "localhost",
            f"localhost:{item.port}",
            "studio.example.ts.net",
            "127.0.0.1",
            local,
            "100.116.244.29",
            good + ":443",
            good + ".",
            good.upper(),
        ):
            status, reply = await item.http("GET", "/v1/status", Host=host)
            assert (status, reply["error"]["code"]) == (400, "INVALID_HOST"), host
        for origin in (
            "null",
            "http://" + good,
            "http://localhost",
            PHONE_ORIGIN + ":443",
            PHONE_ORIGIN + "/",
        ):
            status, reply = await item.http("GET", "/v1/status", Origin=origin)
            assert (status, reply["error"]["code"]) == (403, "ORIGIN_DENIED"), origin
        cases = [
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({"Tailscale-Funnel-Request": "?1"}, 400),
            ({"Forwarded": "for=1.2.3.4"}, 400),
            ({"X-Forwarded-Host": "evil.example"}, 400),
            ({"X-Forwarded-Proto": "http"}, 400),
            ({"Origin": ""}, 403),
            ({"Tailscale-User-Login": "owner x"}, 400),
            ({"Cookie": "__Host-studio-remote=short"}, 400),
            ({"Content-Type": "text/plain"}, 415),
            ({"Idempotency-Key": "a b"}, 422),
        ]
        for headers, expected in cases:
            assert (await item.op("chats.list", **headers))[0] == expected, headers
        # A forged Tailscale identity gives nothing (T05).
        status, _ = await item.http(
            "POST",
            "/v1/op/chats.list",
            {"params": {}, "body": None},
            **{"Tailscale-User-Login": LOGIN, "X-Forwarded-For": "100.64.0.1"},
        )
        assert status == 401
        for path in ("/", "/api/v1/tasks", "/v1/op/chats.list?x=1", "/v1/op/../status", "/v1"):
            assert (await item.http("POST", path, {}, **SIGNED))[0] == 404, path
        for body in (b"[]", b'{"a":1,"a":2}', b"{", b'{"params":{"x":NaN}}', b"\xff"):
            assert (await item.http("POST", "/v1/op/chats.list", body))[0] == 400, body
        for body in ({"url": "http://127.0.0.1:11434"}, {"params": []}, {"body": "x"}):
            assert (await item.http("POST", "/v1/op/chats.list", body))[0] == 422, body
        assert (await item.http("DELETE", "/v1/status"))[0] == 405
        assert (await item.http("POST", "/v1/op/chats.list", b"x" * 32769))[0] == 413
        line = f"GET /v1/status HTTP/1.1\r\nHost: {good}\r\n"
        long = line + "X: " + "y" * 9000 + "\r\n\r\n"
        assert b" 431 " in await asyncio.to_thread(raw, item.port, long.encode())
        twice = line + f"Host: {good}\r\n\r\n"
        assert b" 400 " in await asyncio.to_thread(raw, item.port, twice.encode())
        chunked = (
            f"POST /v1/op/chats.list HTTP/1.1\r\nHost: {good}\r\nOrigin: {PHONE_ORIGIN}\r\n"
            "Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"
        )
        assert b" 400 " in await asyncio.to_thread(raw, item.port, chunked.encode())
        assert item.calls == []


async def test_real_allowed_operations_reach_their_handler_as_remote() -> None:
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        await item.on()
        assert (await item.op("chats.read", params={"conversation_id": ID, "limit": 5}))[0] == 200
        message = {"text": "hi", "expected_revision": 1}
        reply = await item.op("chats.send", params={"conversation_id": ID}, body=message)
        assert reply[0] == 200
        assert item.calls == [
            ("chats.read", None),
            ("chats.send", {**message, "mode": "conversation"}),
        ]
        assert item.principals == [Principal("remote", 1)] * 2
        # A confirmation reaches the core and works once.
        params, body = {"task_id": ID}, {"decision": "approve"}
        item.confirmations.give("once", Claim(Device(1), "coding.approve", None, params, body))
        signed = {"X-Studio-Confirmation": "once"}
        assert (await item.op("coding.approve", params=params, body=body, **signed))[0] == 200
        assert (await item.op("coding.approve", params=params, body=body, **signed))[0] == 403


async def test_real_large_replies_and_streams() -> None:
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        large = b'"' + b"z" * (2 * 1024 * 1024 - 2) + b'"'

        async def big(_, __):
            return large

        async def too_big(_, __):
            return large + b" "

        async def events(_, __):
            async def source():
                for number in range(3):
                    yield f"data: {number}\n\n".encode()
                await asyncio.sleep(30)

            return source()

        item.controller._handlers = item.controller._handlers | {
            "chats.list": big,
            "tasks.list": too_big,
            "coding.events": events,
        }
        await item.on()
        status, reply = await item.op("chats.list")
        assert status == 200 and len(reply) == len(large) - 2
        status, reply = await item.op("tasks.list")
        assert (status, reply["error"]["code"]) == (502, "REPLY_TOO_LARGE")

        def stream() -> tuple[bytes, float]:
            body = b'{"params":{"task_id":"%s"}}' % ID.encode()
            head = (
                f"POST /v1/op/coding.events HTTP/1.1\r\nHost: {PHONE_HOST}\r\n"
                f"Origin: {PHONE_ORIGIN}\r\nContent-Type: application/json\r\n"
                f"Tailscale-User-Login: {LOGIN}\r\n"
                f"Cookie: {SIGNED['Cookie']}\r\nX-Studio-Signature: device-key\r\n"
                f"Content-Length: {len(body)}\r\n\r\n"
            )
            with socket.create_connection(("127.0.0.1", item.port), 10) as connection:
                connection.sendall(head.encode() + body)
                content = b""
                while b"data: 2" not in content:
                    content += connection.recv(4096)
                item.devices.revoke_all()
                started = time.perf_counter()
                while connection.recv(4096):
                    pass
                return content, time.perf_counter() - started

        content, closed_after = await asyncio.to_thread(stream)
        assert b"text/event-stream" in content
        assert closed_after < 2  # ADR: an open stream closes within 2 seconds of revocation.


async def test_real_emergency_stop_while_every_other_limit_is_full() -> None:
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        release = asyncio.Event()

        async def slow(_, __):
            await release.wait()
            return b"{}"

        item.controller._handlers = item.controller._handlers | {"chats.list": slow}
        await item.on()
        # The core's 16 places, the gateway's 16 places and the write limit are all in use.
        for _ in range(10):
            await item.op("chats.rename", params={"conversation_id": ID}, body={})
        assert (await item.op("chats.rename", params={"conversation_id": ID}, body={}))[0] == 429
        waiting = [asyncio.create_task(item.op("chats.list")) for _ in range(16)]
        while len(item.controller._link._open) < 16:
            await asyncio.sleep(0.02)
        assert (await item.op("tasks.list"))[1]["error"]["code"] == "BUSY"
        # Silent connections also hold the spare places. The oldest one gives way.
        silent = [socket.create_connection(("127.0.0.1", item.port)) for _ in range(8)]
        for _ in range(2):  # Repeating it is safe. The session has expired: device key only.
            started = time.perf_counter()
            status, _reply = await item.http("POST", STOP, {}, **KEY_ONLY)
            assert status == 200
            assert time.perf_counter() - started < 1
        assert item.calls[-2:] == [("system.stop", {"action": "activate"})] * 2
        # A reset cannot be sent on this path or as an operation.
        await item.http("POST", STOP, {"action": "reset"}, **KEY_ONLY)
        assert item.calls[-1] == ("system.stop", {"action": "activate"})
        release.set()
        assert {status for status, _ in await asyncio.gather(*waiting)} == {200}
        for connection in silent:
            connection.close()
        # Once the read limit is used up, only Emergency Stop still answers.
        while (await item.op("tasks.list"))[0] == 200:
            pass
        assert (await item.op("tasks.list"))[0] == 429
        assert (await item.http("POST", STOP, {}, **KEY_ONLY))[0] == 200


async def test_real_slow_senders_cannot_hold_the_emergency_stop_places() -> None:
    """Self-review finding: complete headers, then a slow body or a slow end after a refusal."""
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        await item.on()
        head = (
            f"Host: {PHONE_HOST}\r\nOrigin: {PHONE_ORIGIN}\r\n"
            "Content-Type: application/json\r\nContent-Length: 9\r\n\r\n"
        )
        held = [socket.create_connection(("127.0.0.1", item.port)) for _ in range(16)]
        for path in (STOP, "/v1/op/tasks.list"):
            for _ in range(4):
                held.append(socket.create_connection(("127.0.0.1", item.port)))
                held[-1].sendall(f"POST {path} HTTP/1.1\r\n{head}{{".encode())
            await asyncio.sleep(0.1)
            started = time.perf_counter()
            assert (await item.http("POST", STOP, {}, **KEY_ONLY))[0] == 200
            assert time.perf_counter() - started < 1
        for connection in held:
            connection.close()


async def test_real_port_is_exclusive_while_on() -> None:
    async with rig() as item:
        await item.on()
        for option in (None, socket.SO_REUSEADDR):
            with socket.socket() as other:
                if option is not None:
                    other.setsockopt(socket.SOL_SOCKET, option, 1)
                with pytest.raises(OSError):
                    other.bind(("127.0.0.1", item.port))


async def test_real_disconnect_cancels_a_read_but_not_a_write() -> None:
    async with rig(stage=5, fixes=ALL_FIXES) as item:
        ended: list[str] = []

        def handler(name: str):
            async def run(_, __):
                try:
                    await asyncio.sleep(0.6)
                    ended.append(name + " finished")
                except asyncio.CancelledError:
                    ended.append(name + " cancelled")
                    raise
                return b"{}"

            return run

        item.controller._handlers = item.controller._handlers | {
            "chats.list": handler("read"),
            "chats.stop": handler("write"),
        }
        await item.on()
        link = item.controller._link
        for name, params, body in (
            ("chats.list", {}, None),
            ("chats.stop", {"conversation_id": ID}, {}),
        ):
            task = asyncio.create_task(item.op(name, params=params, body=body))
            while not link._open:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            next(iter(link._open.values())).task.cancel()
            assert (await task)[0] == 503
        await asyncio.sleep(0.8)
        assert ended == ["read cancelled", "write finished"]
