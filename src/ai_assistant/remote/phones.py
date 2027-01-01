"""The one paired phone: pairing, sign-in, session and revocation.

It has its own file, lock and counters. The owner vault and its password limit are never used, so
nothing the phone sends can slow or block sign-in at the laptop. Sessions stay in memory.
"""

import asyncio
import json
import re
import sqlite3
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import randbelow, token_urlsafe
from threading import RLock
from time import time
from typing import Literal
from uuid import uuid4

from ai_assistant.api.auth import Principal
from ai_assistant.remote.authority import Admitted
from ai_assistant.remote.clock import elapsed
from ai_assistant.remote.constants import (
    CODE_SECONDS,
    DONE_FIXES,
    ENABLED_STAGE,
    IDLE_SECONDS,
    PHONE_ORIGIN,
)
from ai_assistant.remote.identity import Call, Device
from ai_assistant.remote.link import CookieReply, Handler, Reply
from ai_assistant.remote.permissions import Refused
from ai_assistant.remote.webauthn import (
    Credential,
    assertion,
    challenge_of,
    decode,
    device_signed,
    encode,
    public_key,
    registration,
    signed_text,
)
from ai_assistant.storage.ownership import StorageBoundaryError, check_file, own_database

CREATE_SECONDS = 120  # From using the code to finishing the passkey.
COMPARE_SECONDS = 120  # From showing the number to the owner's answer.
CHALLENGE_SECONDS = 60
MAX_CHALLENGES = 8
STREAM_SECONDS = 15 * 60
# Always the same, so that pairing again replaces the old passkey in the phone's password manager.
_USER_ID = encode(sha256(b"studio-owner").digest()[:16])
_SCHEMA = """
CREATE TABLE phone(id INTEGER PRIMARY KEY AUTOINCREMENT, credential BLOB NOT NULL,
    passkey BLOB NOT NULL, device_key BLOB NOT NULL, passkey_count INTEGER NOT NULL,
    counter INTEGER NOT NULL, paired_at REAL NOT NULL, signed_in_at REAL);
CREATE TABLE failures(event TEXT PRIMARY KEY, count INTEGER NOT NULL, last REAL NOT NULL);
PRAGMA user_version = 1;
"""

type Stage = Literal["code", "creating", "compare", "paired", "refused"]


class PhoneStoreError(Exception):
    """The phone file cannot be used. No phone can sign in until it can."""


class PairingRefused(Exception):
    """A fixed reason for the laptop."""


@dataclass
class _Phone:
    id: int
    credential: Credential = field(repr=False)
    device_key: bytes = field(repr=False)
    counter: int
    paired_at: float
    signed_in_at: float | None


@dataclass
class _Pairing:
    code: bytes = field(repr=False)
    expires: float
    id: str = field(default_factory=lambda: str(uuid4()))
    stage: Stage = "code"
    challenge: str = field(default="", repr=False)
    device_key: bytes = field(default=b"", repr=False)
    credential: Credential | None = field(default=None, repr=False)
    number: str = ""
    counter: int = 0


@dataclass
class _Session:
    serial: int
    verifier: bytes = field(repr=False)
    idle_end: float


@dataclass(frozen=True, slots=True)
class PhoneView:
    paired_at: float
    signed_in_at: float | None
    signed_in: bool


@dataclass(frozen=True, slots=True)
class PairingView:
    stage: Stage
    seconds_left: int
    number: str | None


def _digest(value: str) -> bytes:
    return sha256(value.encode()).digest()


def _fields(body: dict[str, object] | None, *names: str) -> list[str]:
    """Exactly these text fields."""
    if body is None or body.keys() != set(names):
        raise Refused(422, "INVALID_INPUT")
    values = [body[name] for name in names]
    if not all(isinstance(value, str) and len(value) <= 8192 for value in values):
        raise Refused(422, "INVALID_INPUT")
    return [str(value) for value in values]


class Phones:
    def __init__(
        self,
        database: Path | None,
        audit: Callable[[str, int], None],
        *,
        clock: Callable[[], float] = elapsed,
        wall: Callable[[], float] = time,
    ) -> None:
        self.path = None if database is None else database.with_name(database.name + ".remote.db")
        self._audit, self._clock, self._wall = audit, clock, wall
        self._lock = RLock()
        self._resources = ExitStack()
        self._connection: sqlite3.Connection | None = None
        self._phone: _Phone | None = None
        self._unsaved = False  # A removal that is not in the file yet.
        self._pairing: _Pairing | None = None
        self._challenges: OrderedDict[str, float] = OrderedDict()
        self._session: _Session | None = None
        self._serial = 0
        self._on_session_end: list[Callable[[], None]] = []
        self._threads = ThreadPoolExecutor(2, "remote-phone")

    def on_session_end(self, callback: Callable[[], None]) -> None:
        """Register a listener invoked when sign-out, rotation, revocation, or off occurs."""
        with self._lock:
            self._on_session_end.append(callback)

    def _notify_session_end(self) -> None:
        with self._lock:
            callbacks = tuple(self._on_session_end)
        for callback in callbacks:
            callback()

    # Storage.

    def open(self, *, create: bool = False) -> None:
        """Load the phone. Without ``create``, a missing file simply means that none is paired."""
        with self._lock:
            if self._unsaved:
                self._remove()
            if self._connection is not None:
                return
            if self.path is not None and not create and not self.path.exists():
                return
            try:
                with ExitStack() as stack:
                    target = ":memory:"
                    if self.path is not None:
                        files = stack.enter_context(own_database(self.path, self.path.parent))
                        handle = stack.enter_context(files.pin(self.path, writable=True))
                        check_file(self.path)
                        files.verify_protection(handle)
                        target = str(self.path)
                    db = sqlite3.connect(target, check_same_thread=False)
                    stack.callback(db.close)
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if version == 0:
                        db.executescript("BEGIN IMMEDIATE;" + _SCHEMA + "COMMIT;")
                    elif version != 1:
                        raise PhoneStoreError("Unknown version.")
                    rows = db.execute(
                        "SELECT id,credential,passkey,passkey_count,device_key,counter,paired_at,"
                        "signed_in_at FROM phone"
                    ).fetchall()
                    if len(rows) > 1:
                        raise PhoneStoreError("More than one phone.")
                    for row in rows:
                        public_key(row[2])
                        public_key(row[4])
                        self._phone = _Phone(row[0], Credential(row[1], row[2], row[3]), *row[4:])
                    self._resources = stack.pop_all()
                    self._connection = db
            except (OSError, sqlite3.Error, StorageBoundaryError, ValueError, TypeError) as error:
                raise PhoneStoreError("The phone file cannot be opened.") from error

    def close(self) -> None:
        with self._lock:
            self._end_sessions()
            self._resources.close()
            self._connection = None
            self._phone = None
        self._notify_session_end()
        self._threads.shutdown(wait=False, cancel_futures=True)

    def _write(self, statement: str, *values: object) -> int:
        """One committed change. Returns how many rows it changed."""
        self.open(create=True)
        assert self._connection is not None
        try:
            with self._connection:
                return self._connection.execute(statement, values).rowcount
        except sqlite3.Error as error:
            raise PhoneStoreError("The phone file cannot be written.") from error

    def _failed(self, event: str) -> None:
        """Counted in one row per kind, so that repeated attempts cannot fill the disk."""
        self._write(
            "INSERT INTO failures VALUES(?,1,?) ON CONFLICT(event) DO UPDATE SET "
            "count=count+1,last=excluded.last",
            event,
            self._wall(),
        )

    # Laptop.

    def view(self) -> PhoneView | None:
        with self._lock:
            self.open()
            phone = self._phone
            if phone is None:
                return None
            return PhoneView(phone.paired_at, phone.signed_in_at, self._live() is not None)

    def pairing(self) -> PairingView | None:
        with self._lock:
            pairing = self._current()
            if pairing is None or pairing.stage in ("paired", "refused"):
                return None
            number = pairing.number if pairing.stage == "compare" else None
            return PairingView(pairing.stage, int(pairing.expires - self._clock()), number)

    def start_pairing(self) -> tuple[str, int]:
        """Return the page address with the one-time code. Any earlier code stops working."""
        with self._lock:
            self.open(create=True)
            if self._phone is not None:
                raise PairingRefused("PHONE_ALREADY_PAIRED")
            code = token_urlsafe(16)
            self._pairing = _Pairing(_digest(code), self._clock() + CODE_SECONDS)
        self._audit("remote_pairing_started", 0)
        # After "#", so the code is never sent in a request line.
        return f"{PHONE_ORIGIN}/#pair={code}", CODE_SECONDS

    def decide_pairing(self, number: str, accept: bool) -> None:
        """The owner's answer. Any answer but the right number cancels the pairing."""
        with self._lock:
            pairing = self._current()
            if pairing is None or pairing.stage != "compare" or pairing.credential is None:
                raise PairingRefused("NO_PAIRING_WAITING")
            matches = compare_digest(number.encode(), pairing.number.encode())
            pairing.expires = self._clock() + COMPARE_SECONDS  # How long the phone can ask.
            if not accept or not matches or self._phone is not None:
                pairing.stage = "refused"
                self._failed("remote_pairing_failed")
                if accept:
                    raise PairingRefused("NUMBER_MISMATCH")
                return
            credential, now = pairing.credential, self._wall()
            self._write(
                "INSERT INTO phone(credential,passkey,device_key,passkey_count,counter,paired_at)"
                " VALUES(?,?,?,?,?,?)",
                credential.id,
                credential.key,
                pairing.device_key,
                credential.count,
                pairing.counter,
                now,
            )
            assert self._connection is not None
            identifier = self._connection.execute("SELECT max(id) FROM phone").fetchone()[0]
            self._phone = _Phone(
                identifier, credential, pairing.device_key, pairing.counter, now, None
            )
            pairing.stage = "paired"
        self._audit("remote_pairing_completed", 0)

    def _current(self) -> _Pairing | None:
        pairing = self._pairing
        if pairing is not None and self._clock() >= pairing.expires:
            if pairing.stage not in ("paired", "refused"):
                self._failed("remote_pairing_failed")
            pairing = self._pairing = None
        return pairing

    # Devices, used by the core for every request.

    def _live(self) -> _Session | None:
        if self._session is not None and self._clock() >= self._session.idle_end:
            self._session = None
        return self._session

    def authenticate(self, call: Call, *, stop_only: bool, signed: bool) -> Device | None:
        given = call.credentials
        with self._lock:
            phone, session = self._phone, self._live()
            if phone is None:
                return None
            serial = 0
            if not stop_only:
                secret = given.get("session", "") + given.get("binding", "")
                if session is None or not compare_digest(_digest(secret), session.verifier):
                    return None
                serial = session.serial
            if not signed:
                return Device(phone.id, serial)
            try:
                counter = self._signed(
                    phone.device_key,
                    call.operation,
                    call.params,
                    call.body,
                    call.key,
                    given,
                    "" if stop_only else given.get("binding", ""),
                )
            except ValueError:
                return None
            if not self._use_counter(phone, counter):
                return None
            if session is not None and not stop_only:
                session.idle_end = self._clock() + IDLE_SECONDS
            return Device(phone.id, serial)

    @staticmethod
    def _signed(
        key: bytes,
        operation: str,
        params: dict[str, object],
        body: dict[str, object] | None,
        idempotency: str | None,
        given: Mapping[str, str],
        binding: str,
    ) -> int:
        """Check the device key's signature and return its counter."""
        counter, nonce = given.get("counter", ""), given.get("nonce", "")
        if not re.fullmatch(r"[1-9][0-9]{0,14}", counter) or len(decode(nonce)) != 16:
            raise ValueError("Unsigned.")
        text = signed_text(operation, params, body, idempotency, binding, nonce, int(counter))
        device_signed(key, given.get("signature"), text)
        return int(counter)

    def _use_counter(self, phone: _Phone, counter: int) -> bool:
        """Repeated, reordered and old requests all have a counter that did not rise."""
        if counter <= phone.counter or not self._write(
            "UPDATE phone SET counter=? WHERE id=? AND counter<?", counter, phone.id, counter
        ):
            return False
        phone.counter = counter
        return True

    def active(self, device: Device) -> bool:
        with self._lock:
            if self._phone is None or self._phone.id != device.id:
                return False
            session = self._live()
            return device.session == 0 or (session is not None and session.serial == device.session)

    def _end_sessions(self) -> None:
        self._session = None
        self._challenges.clear()
        self._pairing = None

    def end_sessions(self) -> None:
        with self._lock:
            self._end_sessions()
        self._notify_session_end()

    def flush(self) -> None:
        with self._lock:
            self.open()
            if self._connection is None:
                return
            counts = self._connection.execute("SELECT event,count FROM failures").fetchall()
            if counts:
                self._write("DELETE FROM failures")
        for event, count in counts:
            self._audit(event, count)

    def revoke_all(self) -> None:
        """Takes effect in memory first, so it works even if the file cannot be changed.

        Until the file is changed too, nothing else works, so the owner keeps seeing a warning.
        """
        with self._lock:
            self._phone = None
            self._end_sessions()
            self._unsaved = True
            self.open()
        self._notify_session_end()

    def _remove(self) -> None:
        """Delete the phone's row or, if that fails, for example on a full disk, the whole file."""
        try:
            self._unsaved = False
            self.open()
            known = self._connection is not None and self._write("DELETE FROM phone") > 0
        except PhoneStoreError as error:
            self._unsaved = True
            self._resources.close()
            self._connection = None
            if self.path is None:
                raise
            try:
                for suffix in ("-journal", ""):
                    self.path.with_name(self.path.name + suffix).unlink(missing_ok=True)
            except OSError:
                raise error from None
            known, self._unsaved = True, False
        finally:
            self._phone = None
        if known:
            self._audit("remote_phone_revoked", 0)

    # The phone's own operations. All input is untrusted.

    def _begin(self, body: dict[str, object] | None) -> dict[str, object]:
        code, device_key = _fields(body, "code", "device_key")
        with self._lock:
            pairing = self._current()
            try:
                if (
                    pairing is None
                    or pairing.stage != "code"
                    or self._phone is not None
                    or not compare_digest(_digest(code), pairing.code)
                ):
                    raise ValueError("Wrong code.")
                key = decode(device_key)
                public_key(key)
            except ValueError:
                self._failed("remote_pairing_failed")
                raise Refused(403, "PAIRING_REFUSED") from None
            pairing.stage = "creating"
            pairing.device_key, pairing.challenge = key, token_urlsafe(32)
            pairing.expires = self._clock() + CREATE_SECONDS
            return {"pairing": pairing.id, "challenge": pairing.challenge, "user": _USER_ID}

    def _finish(
        self, body: dict[str, object] | None, given: Mapping[str, str]
    ) -> dict[str, object]:
        identifier, client_data, authenticator = _fields(
            body, "pairing", "client_data", "authenticator_data"
        )
        with self._lock:
            pairing = self._current()
            if pairing is None or pairing.stage != "creating" or pairing.id != identifier:
                self._failed("remote_pairing_failed")
                raise Refused(403, "PAIRING_REFUSED")
            # One try only: the code and the challenge are used up either way.
            pairing.stage = "refused"
            try:
                pairing.counter = self._signed(
                    pairing.device_key, "remote.pair_finish", {}, body, None, given, ""
                )
                challenge = challenge_of(decode(client_data), "webauthn.create")
                if not compare_digest(challenge.encode(), pairing.challenge.encode()):
                    raise ValueError("Wrong challenge.")
                pairing.credential = registration(decode(authenticator))
            except ValueError:
                self._failed("remote_pairing_failed")
                raise Refused(403, "PAIRING_REFUSED") from None
            pairing.stage = "compare"
            pairing.number = f"{randbelow(10**6):06d}"
            pairing.expires = self._clock() + COMPARE_SECONDS
            return {"number": pairing.number, "seconds_left": COMPARE_SECONDS}

    def _check(self, params: dict[str, object]) -> dict[str, object]:
        with self._lock:
            pairing = self._current()
            if pairing is None or pairing.id != params.get("pairing"):
                return {"state": "refused"}
            stage = pairing.stage
            return {"state": stage if stage in ("paired", "refused") else "waiting"}

    def _challenge(self, body: dict[str, object] | None) -> dict[str, object]:
        _fields(body)
        with self._lock:
            if self._phone is None:
                raise Refused(409, "NOT_PAIRED")
            challenge = token_urlsafe(32)
            self._challenges[challenge] = self._clock() + CHALLENGE_SECONDS
            while len(self._challenges) > MAX_CHALLENGES:
                self._challenges.popitem(last=False)
            return {"challenge": challenge}

    def verify_passkey(
        self,
        device: Device,
        credential: str,
        client_data: bytes,
        authenticator_data: bytes,
        signature: bytes,
    ) -> None:
        """Verify a fresh WebAuthn assertion for the active session and persist its counter."""
        with self._lock:
            phone = self._phone
            if phone is None or phone.id != device.id or not self.active(device):
                raise ValueError("Session is not active.")
            if not compare_digest(decode(credential), phone.credential.id):
                raise ValueError("Unknown passkey.")
            count = assertion(phone.credential, authenticator_data, client_data, signature)
            self._write("UPDATE phone SET passkey_count=? WHERE id=?", count, phone.id)
            phone.credential = Credential(phone.credential.id, phone.credential.key, count)

    def record_failure(self, event: str) -> None:
        """Count a failed remote check without writing one audit row per attempt."""
        with self._lock:
            if self._connection is not None:
                self._failed(event)

    def _sign_in(
        self,
        body: dict[str, object] | None,
        given: Mapping[str, str],
        left: float,
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
    ) -> CookieReply:
        credential, client_data, authenticator, signature = _fields(
            body, "credential", "client_data", "authenticator_data", "signature"
        )
        with self._lock:
            phone = self._phone
            try:
                if phone is None:
                    raise ValueError("No phone.")
                raw = decode(client_data)
                # Used up here, whether or not the rest is right.
                expires = self._challenges.pop(challenge_of(raw, "webauthn.get"), None)
                if expires is None or self._clock() >= expires:
                    raise ValueError("Unknown challenge.")
                if not compare_digest(decode(credential), phone.credential.id):
                    raise ValueError("Unknown passkey.")
                # The device key also finds a passkey that was synced to another device.
                counter = self._signed(
                    phone.device_key, "remote.sign_in", {}, body, None, given, ""
                )
                count = assertion(phone.credential, decode(authenticator), raw, decode(signature))
                if not self._use_counter(phone, counter):
                    raise ValueError("Repeated request.")
            except ValueError:
                self._failed("remote_sign_in_failed")
                raise Refused(401, "SIGN_IN_FAILED") from None
            now = self._wall()
            self._write(
                "UPDATE phone SET passkey_count=?,signed_in_at=? WHERE id=?", count, now, phone.id
            )
            phone.credential = Credential(phone.credential.id, phone.credential.key, count)
            phone.signed_in_at = now
            token, binding = token_urlsafe(32), token_urlsafe(32)
            self._serial += 1
            self._session = _Session(
                self._serial, _digest(token + binding), self._clock() + IDLE_SECONDS
            )
        self._notify_session_end()
        self._audit("remote_sign_in", 0)
        content = {"binding": binding, **self._times(left, stage=stage, fixes=fixes)}
        return CookieReply(json.dumps(content).encode(), token)

    def _times(
        self,
        left: float,
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
    ) -> dict[str, object]:
        with self._lock:
            session = self._live()
            idle = 0.0 if session is None else session.idle_end - self._clock()
        result: dict[str, object] = {
            "seconds_left": int(left),
            "idle_seconds_left": int(min(idle, left)),
        }
        if stage >= 3:
            result["stage"] = stage
            result["chat_write"] = stage >= 4
            result["chat_create"] = stage >= 4 and "C4" in fixes
            result["chat_cloud"] = stage >= 4 and "C3" in fixes
        return result

    def _sign_out(self) -> CookieReply:
        with self._lock:
            self._session = None
        self._notify_session_end()
        self._audit("remote_sign_out", 0)
        return CookieReply(b'{"signed_out":true}', "")

    async def _stream(self, left: Callable[[], float]) -> AsyncIterator[bytes]:
        """Synthetic: a number and the time left, once a second."""
        for number in range(1, STREAM_SECONDS + 1):
            content = json.dumps({"number": number, "seconds_left": int(left())})
            yield f"data: {content}\n\n".encode()
            await asyncio.sleep(1)

    def handlers(
        self,
        left: Callable[[], float],
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
    ) -> dict[str, Handler]:
        def on_thread(
            action: Callable[[Admitted], CookieReply | dict[str, object]],
        ) -> Handler:
            async def handle(_: Principal, admitted: Admitted) -> Reply:
                try:
                    reply = await asyncio.get_running_loop().run_in_executor(
                        self._threads, partial(action, admitted)
                    )
                except PhoneStoreError:
                    raise Refused(503, "PHONE_STORE_UNAVAILABLE") from None
                return reply if isinstance(reply, CookieReply) else json.dumps(reply).encode()

            return handle

        async def stream(_: Principal, __: Admitted) -> Reply:
            return self._stream(left)

        return {
            "remote.pair_start": on_thread(lambda item: self._begin(item.body)),
            "remote.pair_finish": on_thread(lambda item: self._finish(item.body, item.credentials)),
            "remote.pair_check": on_thread(lambda item: self._check(item.params)),
            "remote.sign_in_start": on_thread(lambda item: self._challenge(item.body)),
            "remote.sign_in": on_thread(
                lambda item: self._sign_in(
                    item.body, item.credentials, left(), stage=stage, fixes=fixes
                )
            ),
            "remote.sign_out": on_thread(lambda _: self._sign_out()),
            "remote.session": on_thread(lambda _: self._times(left(), stage=stage, fixes=fixes)),
            "remote.test_stream": stream,
        }
