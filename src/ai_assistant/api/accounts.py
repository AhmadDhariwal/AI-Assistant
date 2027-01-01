"""Single-owner vault. Only digests cross the SQLite boundary."""

import sqlite3
from collections.abc import Callable
from contextlib import ExitStack
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import RLock

from ai_assistant.api.errors import forbidden, rate_limited, unauthorized
from ai_assistant.storage.ownership import check_file, own_database

COOKIE = "__Host-studio"
DAY = 86400


def digest(value: str) -> bytes:
    return sha256(value.encode()).digest()


def derive(password: str, salt: bytes) -> bytes:
    return pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


class Vault:
    def __init__(self, path: Path | None, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.path = path
        self.resources = ExitStack()
        self.lock = RLock()
        self.connection: sqlite3.Connection | None = None

    def close(self) -> None:
        with self.lock:
            self.resources.close()
            self.connection = None

    @property
    def db(self) -> sqlite3.Connection:
        if self.connection is None:
            with ExitStack() as stack:
                target = ":memory:"
                if self.path:
                    path = self.path.with_name(self.path.name + ".owner.db")
                    files = stack.enter_context(own_database(path, path.parent))
                    handle = stack.enter_context(files.pin(path, writable=True))
                    check_file(path)
                    files.verify_protection(handle)
                    target = str(path)
                db = sqlite3.connect(target, check_same_thread=False)
                stack.callback(db.close)
                db.executescript("""
                CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY CHECK(id=1),
                    salt BLOB, verifier BLOB);
                CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    verifier BLOB UNIQUE, created REAL, idle REAL, expires REAL, remembered INT);
                CREATE TABLE IF NOT EXISTS audit(at REAL,event TEXT,device INTEGER);
                CREATE INDEX IF NOT EXISTS attempts ON audit(event,at);
                """)
                self.resources = stack.pop_all()
                self.connection = db
        return self.connection

    def audit(self, event: str, device: int = 0) -> None:
        self.db.execute("INSERT INTO audit VALUES(?,?,?)", (self.clock(), event, device))
        self.db.commit()

    def verify(self, password: str) -> None:
        cutoff = self.clock() - 300
        count = self.db.execute(
            "SELECT count(*) FROM audit WHERE event='failure' AND at>?", (cutoff,)
        ).fetchone()[0]
        if count >= 5:
            self.audit("throttled")
            raise rate_limited(300)
        row = self.db.execute("SELECT salt,verifier FROM owner").fetchone()
        candidate = derive(password, row[0] if row else bytes(16))
        if not row or not compare_digest(candidate, row[1]):
            self.audit("failure")
            raise unauthorized()

    def replace(self, password: str, event: str) -> None:
        salt = token_bytes(16)
        verifier = derive(password, salt)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO owner VALUES(1,?,?)", (salt, verifier))
            self.db.execute("DELETE FROM devices")
            self.audit(event)

    def issue(self, binding: str, remember: bool) -> tuple[str, float]:
        now = self.clock()
        token = token_urlsafe(32)
        expires = now + (7 if remember else 1) * DAY
        with self.db:
            self.prune()
            row = self.db.execute(
                "INSERT INTO devices(verifier,created,idle,expires,remembered) VALUES(?,?,?,?,?)",
                (
                    digest(token + binding),
                    now,
                    expires if remember else now + 28800,
                    expires,
                    remember,
                ),
            )
            self.audit("login", row.lastrowid or 0)
        return token, expires

    def prune(self) -> None:
        now = self.clock()
        self.db.execute(
            "INSERT INTO audit SELECT ?, 'expired',id FROM devices WHERE min(idle,expires)<=?",
            (now, now),
        )
        self.db.execute("DELETE FROM devices WHERE min(idle,expires)<=?", (now,))

    def authenticate(self, token: str, binding: str, passive: bool) -> int:
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT id,idle,expires,remembered FROM devices WHERE verifier=?",
                (digest(token + binding),),
            ).fetchone()
            if not row or min(row[1], row[2]) <= self.clock():
                self.prune()
                self.audit("invalid_session")
                raise unauthorized()
            if not passive and not row[3]:
                self.db.execute(
                    "UPDATE devices SET idle=? WHERE id=?", (self.clock() + 28800, row[0])
                )
            return int(row[0])

    def active(self, device: int) -> bool:
        with self.lock:
            return (
                self.db.execute(
                    "SELECT 1 FROM devices WHERE id=? AND min(idle,expires)>?",
                    (device, self.clock()),
                ).fetchone()
                is not None
            )

    def revoke(self, device: int | None) -> None:
        with self.lock, self.db:
            if device is None:
                self.db.execute("DELETE FROM devices")
            elif not self.db.execute("DELETE FROM devices WHERE id=?", (device,)).rowcount:
                raise forbidden()
            self.audit("revoke_all" if device is None else "revoke", device or 0)

    def devices(self, current: int) -> list[dict[str, object]]:
        with self.lock, self.db:
            self.prune()
            return [
                dict(
                    id=i,
                    created=start,
                    expires=min(idle, end),
                    remembered=bool(saved),
                    current=i == current,
                )
                for i, start, idle, end, saved in self.db.execute(
                    "SELECT id,created,idle,expires,remembered FROM devices ORDER BY id DESC"
                )
            ]
