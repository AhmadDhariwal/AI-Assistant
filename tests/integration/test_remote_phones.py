"""Pairing, sign-in, replay, revocation and permissions (T01, T02, T07, T08, T10, T12).

REAL WINDOWS: gateway process, pipe, port, HTTP and files. SIMULATED: the phone, the network,
Tailscale and the 12-hour clock.
"""

import asyncio
import json
import logging
import socket
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from remote_fixture import ALL_FIXES, LOGIN, Clock, rig, sample
from soft_phone import SoftPhone, point
from test_sqlite_storage import protected  # noqa: F401

from ai_assistant.api.accounts import Vault
from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.permissions import TABLE, Decision
from ai_assistant.remote.phones import PairingRefused, Phones, PhoneStoreError
from ai_assistant.remote.webauthn import decode, encode, public_key, signed_text


def code(reply) -> tuple[int, str]:
    status, content = reply
    return status, content["error"]["code"] if "error" in content else ""


def events(item) -> list[str]:
    return [event for event, _ in item.events]


async def test_real_pair_sign_in_use_and_sign_out() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        assert code(await phone.send("remote.sign_in_start", {})) == (409, "NOT_PAIRED")
        number = await phone.present()
        view = (await item.controller.status()).pairing
        assert (view.stage, view.number) == ("compare", number)
        assert (await phone.read("remote.pair_check", pairing=phone.pairing))[1] == {
            "state": "waiting"
        }
        assert code(await phone.send("remote.sign_in_start", {})) == (409, "NOT_PAIRED")
        await item.controller.decide_pairing(number, True)
        assert (await phone.read("remote.pair_check", pairing=phone.pairing))[1] == {
            "state": "paired"
        }
        status, reply = await phone.sign_in()
        assert status == 200
        assert (reply["seconds_left"], reply["idle_seconds_left"]) == (43200, 1800)
        assert item.set_cookie == (
            f"__Host-studio-remote={phone.session}; Path=/; Secure; HttpOnly; SameSite=Strict"
        )
        assert await phone.read() == (200, {"seconds_left": 43200, "idle_seconds_left": 1800})
        assert (await item.controller.status()).phone.signed_in
        assert await phone.act("remote.sign_out", {}) == (200, {"signed_out": True})
        assert item.set_cookie.startswith("__Host-studio-remote=; ")
        assert "Max-Age=0" in item.set_cookie
        assert code(await phone.read()) == (401, "UNAUTHORIZED")
        assert (await phone.sign_in())[0] == 200  # The phone stays paired.
        assert events(item)[2:] == [
            "remote_pairing_started",
            "remote_pairing_completed",
            "remote_sign_in",
            "remote_sign_out",
            "remote_sign_in",
        ]


# Pairing.


async def test_real_wrong_reused_and_expired_codes() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        refused = (403, "PAIRING_REFUSED")
        assert code(await phone.start("A" * 22)) == refused  # No pairing was started.
        first, seconds = await item.controller.start_pairing()
        assert first.startswith(PHONE_ORIGIN + "/#pair=") and seconds == 60
        second, _ = await item.controller.start_pairing()
        assert code(await phone.start(first[-22:])) == refused  # Replaced by the second one.
        assert code(await phone.start("A" * 22)) == refused
        assert (await phone.start(second[-22:]))[0] == 200
        assert code(await phone.start(second[-22:])) == refused  # Works once.
        third, _ = await item.controller.start_pairing()
        item.clock.now += 59.9
        assert (await item.controller.status()).pairing.stage == "code"
        item.clock.now += 0.1
        assert code(await phone.start(third[-22:])) == refused
        assert (await item.controller.status()).pairing is None
        assert (await item.controller.status()).phone is None
        await item.controller.turn_off()
        assert ("remote_pairing_failed", 6) in item.events  # Five refused and one expired.
        with pytest.raises(PairingRefused, match="REMOTE_OFF"):
            await item.controller.start_pairing()


async def test_real_wrong_matching_number_and_refusal() -> None:
    async with rig(stage=2, phones=True, many=True) as item:
        await item.on()
        for answer in ("wrong", "refuse", "late"):
            phone = SoftPhone(item)
            number = await phone.present()
            wrong = f"{(int(number) + 1) % 10**6:06d}"
            if answer == "wrong":
                with pytest.raises(PairingRefused, match="NUMBER_MISMATCH"):
                    await item.controller.decide_pairing(wrong, True)
            elif answer == "refuse":
                await item.controller.decide_pairing(number, False)
            else:
                item.clock.now += 120
            with pytest.raises(PairingRefused, match="NO_PAIRING_WAITING"):
                await item.controller.decide_pairing(number, True)  # No second try.
            reply = await phone.read("remote.pair_check", pairing=phone.pairing)
            assert reply == (200, {"state": "refused"})
            assert (await item.controller.status()).phone is None
            assert code(await phone.send("remote.sign_in_start", {})) == (409, "NOT_PAIRED")


async def test_real_second_phone_is_refused() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        first, second = SoftPhone(item), SoftPhone(item)
        await first.pair()
        with pytest.raises(PairingRefused, match="PHONE_ALREADY_PAIRED"):
            await item.controller.start_pairing()
        assert code(await second.start("A" * 22)) == (403, "PAIRING_REFUSED")
        assert code(await second.sign_in()) == (401, "SIGN_IN_FAILED")
        second.credential, second.passkey = first.credential, first.passkey
        assert code(await second.sign_in()) == (401, "SIGN_IN_FAILED")  # A synced passkey.
        first.uses = second.uses
        assert (await first.sign_in())[0] == 200


@pytest.mark.parametrize(
    "wrong",
    [
        "origin", "type", "cross", "top", "challenge", "rp", "unverified", "absent", "no key",
        "algorithm", "short", "extra", "curve", "device key", "unsigned", "other body", "pairing",
    ],
)  # fmt: skip
async def test_real_wrong_registration_is_refused_and_uses_up_the_code(wrong: str) -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        url, _ = await item.controller.start_pairing()
        _, reply = await phone.start(url[-22:])
        phone.pairing, challenge = reply["pairing"], reply["challenge"]
        client = {
            "origin": {"origin": "https://evil.example"},
            "type": {"type": "webauthn.get"},
            "cross": {"crossOrigin": True},
            "top": {"topOrigin": "https://evil.example"},
            "challenge": {"challenge": encode(b"x" * 32)},
        }.get(wrong, {})
        good = phone.authenticator(new=True)
        data = {
            "rp": phone.authenticator(new=True, rp="evil.example"),
            "unverified": phone.authenticator(new=True, flags=0x01),
            "absent": phone.authenticator(new=True, flags=0x04),
            "no key": phone.authenticator(),
            "algorithm": good.replace(bytes.fromhex("0326"), bytes.fromhex("0327")),
            "short": good[:-1],
            "extra": good + b"\0",
            "curve": good[:-1] + bytes([good[-1] ^ 1]),
        }.get(wrong, good)
        body = phone.finish_body(
            challenge,
            client_data=phone.client_data("webauthn.create", challenge, **client),
            authenticator_data=encode(data),
        )
        if wrong == "pairing":
            body["pairing"] = "00000000-0000-4000-8000-000000000001"
        headers = phone.signed("remote.pair_finish", body, binding="")
        if wrong == "device key":
            other = ec.generate_private_key(ec.SECP256R1())
            headers = phone.signed("remote.pair_finish", body, binding="", key=other)
        elif wrong == "unsigned":
            headers.pop("X-Studio-Signature")
        elif wrong == "other body":
            headers = phone.signed("remote.pair_finish", {**body, "pairing": "x"}, binding="")
        assert code(await phone.finish(body, **headers)) == (403, "PAIRING_REFUSED")
        if wrong != "pairing":
            again = phone.finish_body(challenge)
            assert code(await phone.finish(again)) == (403, "PAIRING_REFUSED")
        assert (await item.controller.status()).phone is None


# Sign-in.


async def test_real_wrong_sign_ins_are_refused_and_each_challenge_works_once() -> None:
    async with rig(stage=2, phones=True, many=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()

        async def attempt(body, **headers) -> tuple[int, str]:
            headers = headers or phone.signed("remote.sign_in", body, binding="")
            return code(await phone.send("remote.sign_in", body, **headers))

        async def next_window() -> None:
            item.controller._authority._windows.clear()  # The rate limit has its own test.

        failed = (401, "SIGN_IN_FAILED")
        stranger = ec.generate_private_key(ec.SECP256R1())
        for change in (
            {"client": {"origin": "https://evil.example"}},
            {"client": {"origin": "http://" + PHONE_HOST}},
            {"client": {"type": "webauthn.create"}},
            {"client": {"crossOrigin": True}},
            {"client": {"challenge": encode(b"x" * 32)}},
            {"rp": "evil.example"},
            {"flags": 0x01},
            {"flags": 0x04},
            {"passkey": stranger},
            {"credential": encode(b"x" * 20)},
            {"signature": encode(b"x" * 70)},
        ):
            await next_window()
            assert await attempt(phone.sign_in_body(await phone.challenge(), **change)) == failed
        await next_window()
        # Expired.
        challenge = await phone.challenge()
        item.clock.now += 60
        assert await attempt(phone.sign_in_body(challenge)) == failed
        # A challenge is used up by a failed try.
        challenge = await phone.challenge()
        assert await attempt(phone.sign_in_body(challenge, passkey=stranger)) == failed
        assert await attempt(phone.sign_in_body(challenge)) == failed
        # The passkey without the device key, and with another one.
        body = phone.sign_in_body(await phone.challenge())
        assert await attempt(body, **{"X-Studio-Counter": "99"}) == failed
        body = phone.sign_in_body(await phone.challenge())
        assert (
            await attempt(body, **phone.signed("remote.sign_in", body, binding="", key=stranger))
            == failed
        )
        # A copied authenticator has an old count.
        await next_window()
        assert (await phone.sign_in())[0] == 200
        phone.uses -= 1
        assert code(await phone.sign_in()) == failed
        # A complete sign-in recorded and sent again.
        phone.uses += 1
        body = phone.sign_in_body(await phone.challenge())
        headers = phone.signed("remote.sign_in", body, binding="")
        assert await attempt(body, **headers) == (200, "")
        assert await attempt(body, **headers) == failed
        await item.controller.turn_off()
        assert ("remote_sign_in_failed", 18) in item.events


async def test_real_wrong_tailscale_user_is_refused_even_with_every_other_proof() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        for login in ("", "other@example.com", LOGIN.upper()):
            headers = phone.signed_in() | {"Tailscale-User-Login": login}
            assert code(await phone.send("remote.session", **headers)) == (
                403,
                "WRONG_TAILNET_USER",
            )


# Sessions, CSRF and replay (T01, T02, T07, T08).


async def test_real_copied_cookie_missing_binding_and_replay() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        nobody = (401, "UNAUTHORIZED")
        cookie = {"Cookie": f"__Host-studio-remote={phone.session}"}
        assert code(await phone.send("remote.session", **cookie)) == nobody
        assert code(await phone.send("remote.session", **cookie | {"X-Studio-Binding": "x"})) == (
            nobody
        )
        # Both halves of the session, but not the device key.
        assert code(await phone.send("remote.sign_out", {}, **phone.signed_in())) == nobody
        assert code(await phone.send("remote.test_stream", **phone.signed_in())) == nobody
        other = ec.generate_private_key(ec.SECP256R1())
        forged = phone.signed("remote.sign_out", {}, key=other)
        assert code(await phone.send("remote.sign_out", {}, **phone.signed_in() | forged)) == nobody
        # A request that another website could make (T07).
        evil = phone.signed_in() | phone.signed("remote.sign_out", {})
        reply = await phone.send("remote.sign_out", {}, **evil | {"Origin": "https://evil.example"})
        assert code(reply) == (403, "ORIGIN_DENIED")
        # Signed for another operation, other content or another session.
        for wrong in (
            phone.signed("remote.test_stream", {}),
            phone.signed("remote.sign_out", {"x": 1}),
            phone.signed("remote.sign_out", {}, binding="b" * 43),
            phone.signed("remote.sign_out", {}, counter=0),
        ):
            reply = await phone.send("remote.sign_out", {}, **phone.signed_in() | wrong)
            assert code(reply) == nobody
        item.controller._authority._windows.clear()
        # Repeated and reordered: the later one arrives first, then neither works again.
        old, new = phone.signed("remote.sign_out", {}), phone.signed("remote.sign_out", {})
        assert (await phone.send("remote.sign_out", {}, **phone.signed_in() | new))[0] == 200
        assert (await phone.sign_in())[0] == 200
        for repeated in (old, new):
            reply = await phone.send("remote.sign_out", {}, **phone.signed_in() | repeated)
            assert code(reply) == nobody
        assert (await phone.read())[0] == 200  # The repeats had no effect.


async def test_real_idle_limit_and_the_end_of_the_period() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        for left in (1200, 600, 1):  # Background refreshes do not extend the session.
            item.clock.now += 600 if left != 1 else 599
            assert (await phone.read())[1]["idle_seconds_left"] == left
        item.clock.now += 1
        assert code(await phone.read()) == (401, "UNAUTHORIZED")
        assert not (await item.controller.status()).phone.signed_in
        # A new sign-in never gets past the 12-hour end.
        item.clock.now += 43200 - 1800 - 100
        _, reply = await phone.sign_in()
        assert (reply["seconds_left"], reply["idle_seconds_left"]) == (100, 100)
        item.clock.now += 100
        assert (await phone.read())[0] == 503
        await item.until("off")
        assert not (await item.controller.status()).phone.signed_in


async def test_real_turning_off_ends_the_session_but_keeps_the_phone() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        await item.controller.turn_off()
        assert (await item.controller.status()).phone is not None
        await item.controller.turn_on()
        assert code(await phone.read()) == (401, "UNAUTHORIZED")
        assert (await phone.sign_in())[0] == 200


# Revocation.


def open_stream(phone: SoftPhone, port: int) -> socket.socket:
    body = b'{"params":{},"body":null}'
    headers = phone.signed_in() | phone.signed("remote.test_stream", None)
    head = "".join(f"{name}: {value}\r\n" for name, value in headers.items())
    connection = socket.create_connection(("127.0.0.1", port), 10)
    connection.sendall(
        f"POST /v1/op/remote.test_stream HTTP/1.1\r\nHost: {PHONE_HOST}\r\nOrigin: {PHONE_ORIGIN}"
        f"\r\nTailscale-User-Login: {LOGIN}\r\nContent-Type: application/json\r\n{head}"
        f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body
    )
    content = b""
    while b'"number": 2' not in content:
        part = connection.recv(4096)
        assert part, content
        content += part
    return connection


def until_closed(connection: socket.socket) -> float:
    started = time.perf_counter()
    with connection:
        while connection.recv(4096):
            pass
    return time.perf_counter() - started


@pytest.mark.parametrize("ending", ["revoke", "off", "expiry", "sign out", "new sign-in"])
async def test_real_open_streams_close_within_two_seconds(ending: str) -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        connection = await asyncio.to_thread(open_stream, phone, item.port)
        assert (await item.controller.status()).streams == 1
        closing = asyncio.create_task(asyncio.to_thread(until_closed, connection))
        if ending == "revoke":
            await item.controller.revoke_phone()
            assert code(await phone.read()) == (401, "UNAUTHORIZED")  # At once.
            assert code(await phone.send("remote.sign_in_start", {})) == (409, "NOT_PAIRED")
        elif ending == "off":
            await item.controller.turn_off()
        elif ending == "expiry":
            item.clock.now += 43200
        elif ending == "sign out":
            assert (await phone.act("remote.sign_out", {}))[0] == 200
        else:
            assert (await phone.sign_in())[0] == 200
        assert await closing < 2


async def test_real_revoked_phone_stays_out_and_can_be_paired_again() -> None:
    async with rig(stage=2, phones=True) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        await item.controller.revoke_phone()
        assert "remote_phone_revoked" in events(item)
        for _ in range(2):
            assert code(await phone.act("remote.sign_out", {})) == (401, "UNAUTHORIZED")
        assert code(await phone.send("remote.sign_in_start", {})) == (409, "NOT_PAIRED")
        again = SoftPhone(item)
        await again.pair()
        assert (await again.sign_in())[0] == 200
        assert code(await phone.act("remote.sign_out", {})) == (401, "UNAUTHORIZED")


# Permissions: all 66 laptop operations stay closed, with a complete and correct session.


@pytest.mark.parametrize("side", ["gateway", "core"])
async def test_real_all_66_operations_are_refused_from_a_signed_in_phone(side: str) -> None:
    async with rig(stage=2, phones=True, many=True) as item:
        if side == "core":  # A gateway that would let everything through.
            item.service.options.update(stage=5, fixes=sorted(ALL_FIXES))
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        assert len(TABLE) == 66
        for operation in TABLE:
            params, body = sample(operation)
            headers = phone.signed_in() | phone.signed(operation.name, body, params=params)
            expected = "LAPTOP_ONLY" if operation.decision is Decision.LAPTOP else "NOT_ENABLED"
            headers["Idempotency-Key"] = "k"
            reply = await phone.send(operation.name, body, params=params, **headers)
            assert code(reply) == (403, expected), operation.name
        for path in ("/v1/emergency-stop", "/api/v1/tasks", "/api/v1/remote/power"):
            status, _ = await item.http("POST", path, {}, **phone.signed_in())
            assert status == (403 if path.startswith("/v1") else 404)
        assert code(await phone.act("remote.confirm", {})) == (403, "NOT_ENABLED")
        assert item.calls == []
        # The gateway refuses laptop-only work itself. The core sees and counts everything else.
        allowed = sum(operation.decision is not Decision.LAPTOP for operation in TABLE)
        refused = item.controller._authority.refused
        assert refused == 0 if side == "gateway" else refused >= allowed


# T12: failed phone sign-ins and the laptop's own sign-in.


async def test_real_100_failed_sign_ins_never_touch_the_laptop_sign_in(
    protected: Path,  # noqa: F811
) -> None:
    database = protected / "fixture.db"
    vault = Vault(database, time.time)
    password = "fixture passphrase for owner"
    try:
        vault.replace(password, "enroll")
        async with rig(stage=2, phones=database) as item:
            await item.on()
            phone = SoftPhone(item)
            await phone.pair()
            await phone.sign_in()
            item.controller._authority._windows.clear()

            async def laptop() -> float:
                started = time.perf_counter()
                await asyncio.to_thread(vault.verify, password)
                return time.perf_counter() - started

            before = min([await laptop() for _ in range(3)])
            codes = []

            async def attack() -> None:
                for _ in range(10):
                    body = {name: "AAAA" for name in phone.sign_in_body("AAAA")}
                    codes.append(code(await phone.send("remote.sign_in", body)))

            attacks = [asyncio.create_task(attack()) for _ in range(10)]
            during = [await laptop() for _ in range(5)]
            await asyncio.gather(*attacks)
            assert len(codes) == 100
            assert codes.count((401, "SIGN_IN_FAILED")) == 9
            assert codes.count((429, "RATE_LIMITED")) == 91
            during.append(await laptop())
            assert max(during) < before + 2  # No lock, no wait and no failed try counted.
            # Nor does it stop the phone that is already signed in.
            assert (await phone.read())[0] == 200
            assert (await phone.act("remote.sign_out", {}))[0] == 200
    finally:
        vault.close()


# Storage.


async def test_real_phone_file_survives_a_restart_and_holds_no_secret(
    protected: Path,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    database = protected / "fixture.db"
    async with rig(stage=2, phones=database) as item:
        await item.on()
        assert not item.phones.path.exists()  # Created only when the owner pairs a phone.
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        secrets = [phone.session, phone.binding]
        recorded = json.dumps(item.events) + caplog.text
    assert {path.name for path in protected.iterdir() if path.is_file()} == {
        "fixture.db.remote.db",
        "fixture.db.remote.db.lock",
    }  # Neither the main database nor the owner vault is created or opened.
    content = (protected / "fixture.db.remote.db").read_bytes()
    for secret in (*secrets, phone.number):
        assert secret.encode() not in content and secret not in recorded
    async with rig(stage=2, phones=database) as item:
        await item.on()
        phone.item = item
        old = phone.signed("remote.sign_in", {}, counter=1)
        body = phone.sign_in_body(await phone.challenge())
        assert code(await phone.send("remote.sign_in", body, **old)) == (401, "SIGN_IN_FAILED")
        assert (await phone.sign_in())[0] == 200
        await item.controller.turn_off()
        await item.controller.revoke_phone()  # Works while remote is off.
    async with rig(stage=2, phones=database) as item:
        await item.controller.start()
        assert (await item.controller.status()).phone is None


async def test_real_damaged_phone_file_keeps_remote_off(protected: Path) -> None:  # noqa: F811
    database = protected / "fixture.db"
    store = Phones(database, lambda *_: None)
    store.start_pairing()
    store.close()
    with sqlite3.connect(store.path) as connection:
        connection.execute("PRAGMA user_version=9")
    connection.close()
    async with rig(stage=2, phones=database) as item:
        with pytest.raises(Exception, match="PHONE_STORE_UNAVAILABLE"):
            await item.on()
        status = await item.controller.status()
        assert status.state == "off" and "cannot be used" in status.warning
        assert "enable" not in item.log


async def test_real_state_and_reason_always_belong_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gateway crashes while Studio is asking for the status."""
    async with rig(stage=2, phones=True) as item:
        await item.on()
        view, waiting, go = item.phones.view, threading.Event(), threading.Event()

        def slow() -> object:
            waiting.set()
            go.wait(10)
            return view()

        monkeypatch.setattr(item.phones, "view", slow)
        asked = asyncio.create_task(item.controller.status())
        await asyncio.to_thread(waiting.wait, 5)
        item.service.process.kill()
        while item.controller._state != "off":
            await asyncio.sleep(0.01)
        go.set()
        status = await asked
        assert status.state == "off" and "stopped unexpectedly" in status.warning


@pytest.mark.parametrize("deletable", [True, False])
async def test_real_a_failed_removal_never_brings_the_phone_back(
    protected: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    deletable: bool,
) -> None:
    """The row cannot be deleted, as on a full disk. Then the file is deleted. If that fails too,
    Studio keeps warning and trying, and remote cannot be turned on."""
    database = protected / "fixture.db"
    async with rig(stage=2, phones=database) as item:
        await item.on()
        phone = SoftPhone(item)
        await phone.pair()
        await phone.sign_in()
        write, unlink = Phones._write, Path.unlink

        def full(self: Phones, statement: str, *values: object) -> int:
            if statement.startswith("DELETE FROM phone"):
                raise PhoneStoreError("Full.")
            return write(self, statement, *values)

        def busy(self: Path, missing_ok: bool = False) -> None:
            raise PermissionError

        monkeypatch.setattr(Phones, "_write", full)
        if not deletable:
            monkeypatch.setattr(Path, "unlink", busy)
            with pytest.raises(PhoneStoreError):
                await item.controller.revoke_phone()
            assert (await phone.read())[0] >= 400  # Out at once all the same.
            for _ in range(2):
                status = await item.controller.status()
                assert status.phone is None and "cannot be used" in status.warning
            await item.controller.turn_off()
            with pytest.raises(Exception, match="PHONE_STORE_UNAVAILABLE"):
                await item.controller.turn_on()
            assert "remote_phone_revoked" not in events(item)
            monkeypatch.setattr(Path, "unlink", unlink)
            assert (await item.controller.status()).phone is None  # This try works.
        else:
            await item.controller.revoke_phone()
        assert events(item).count("remote_phone_revoked") == 1
        assert not item.phones.path.exists()
    monkeypatch.undo()
    async with rig(stage=2, phones=database) as item:
        await item.on()
        assert (await item.controller.status()).phone is None
        await SoftPhone(item).pair()


def test_sim_a_failed_write_still_revokes_in_memory() -> None:
    store = Phones(None, lambda *_: None, clock=Clock())
    store.open(create=True)
    key = point(ec.generate_private_key(ec.SECP256R1()))
    store._write(
        "INSERT INTO phone(credential,passkey,device_key,passkey_count,counter,paired_at)"
        " VALUES(?,?,?,0,0,0)",
        b"x" * 16,
        key,
        key,
    )
    store._connection.execute("PRAGMA query_only=1")
    store._phone = object()
    with pytest.raises(PhoneStoreError):
        store.revoke_all()
    assert store._phone is None


# Encodings.


def test_sim_signed_text_is_the_same_as_in_the_phone_page() -> None:
    """The same example is in frontend/src/phone/phone.component.spec.ts."""
    text = signed_text(
        "remote.sign_in",
        {"b": 1, "a": [True, None]},
        {"text": 'é"\\\n\x01 \u2028😀'},
        None,
        "bind",
        "nonce",
        7,
    ).decode()
    assert text == (
        f'["studio-remote-v1","{PHONE_ORIGIN}","remote.sign_in",{{"a":[true,null],"b":1}},'
        '{"text":"é\\"\\\\\\n\\u0001 \u2028😀"},null,"bind","nonce",7]'
    )
    for value in (1.5, 2**53, float("nan"), "\ud800"):
        with pytest.raises(ValueError):
            signed_text("x", {"a": value}, None, None, "", "", 1)
    with pytest.raises(ValueError):
        signed_text("x", {"é": 1}, None, None, "", "", 1)


@pytest.mark.parametrize("text", ["", "A", "AB", "AA==", "A A", "AA\n", "é", "AAA+", None, 1])
def test_sim_base64url_has_one_spelling(text: object) -> None:
    with pytest.raises(ValueError):
        decode(text)


def test_sim_public_keys_must_be_on_the_curve() -> None:
    good = point(ec.generate_private_key(ec.SECP256R1()))
    assert public_key(good)
    for bad in (good[:-1], b"\x02" + good[1:33], good[:-1] + bytes([good[-1] ^ 1]), bytes(65)):
        with pytest.raises(ValueError):
            public_key(bad)
