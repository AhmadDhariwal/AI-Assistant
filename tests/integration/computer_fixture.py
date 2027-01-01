"""Studio with the simulated Windows adapter. Nothing here opens, locks or suspends anything."""

import struct
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from fastapi.testclient import TestClient
from test_http_chat import BACKEND, BASE, BROWSER, NATIVE, TOKEN, _session

from ai_assistant.api.app import create_app
from ai_assistant.api.services import Services
from ai_assistant.computer import files
from ai_assistant.computer.windows import SimulatedComputer
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database

SITES = [
    {"name": "YouTube", "url": "https://www.youtube.com/"},
    {"name": "Google", "url": "https://www.google.com/"},
]


def program(*, subsystem: int = 2, flags: int = 0x22, extra: bytes = b"") -> bytes:
    """Bytes that look like a Windows program. It has no code and is never started."""
    head = bytearray(b"MZ" + bytes(0x3A) + struct.pack("<I", 0x80) + bytes(0x40))
    pe = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 0, 0, 0, 0, 240, flags)
    optional = bytearray(240)
    struct.pack_into("<H", optional, 68, subsystem)
    return bytes(head) + pe + bytes(optional) + bytes(2048) + extra


def version(name: str) -> bytes:
    return "OriginalFilename".encode("utf-16-le") + bytes(4) + name.encode("utf-16-le") + bytes(2)


class Studio:
    def __init__(self, http: TestClient, services: Services, windows, home: Path, clock) -> None:
        self.http, self.services, self.windows, self.home = http, services, windows, home
        self.clock = clock
        self.browser = _session(http)

    def settings(self, status: int = 200, **changes) -> dict:
        current = self.http.get("/api/v1/computer", headers=self.browser).json()
        body = {
            key: current[key]
            for key in (
                *("revision", "open", "power", "change", "whatsapp"),
                *("sites", "programs", "folders", "people"),
            )
        }
        reply = self.http.post(
            "/api/v1/computer/settings", headers=self.browser, json={**body, **changes}
        )
        assert reply.status_code == status, reply.text
        return reply.json()

    def allow_all(self) -> None:
        self.settings(
            open=True,
            power=True,
            sites=SITES,
            programs=[{"name": "Painter", "path": str(self.home / "apps" / "painter.exe")}],
            folders=[{"name": "Documents", "path": str(self.home / "docs")}],
        )

    def ask(self, text: str, *, key: str | None = None, status: int = 200, headers=None) -> dict:
        reply = self.http.post(
            "/api/v1/computer/commands",
            headers={**(headers or self.browser), "Idempotency-Key": key or str(uuid4())},
            json={"text": text},
        )
        assert reply.status_code == status, reply.text
        return reply.json()

    def look(self, task: str) -> dict:
        reply = self.http.get(f"/api/v1/computer/commands/{task}", headers=self.browser)
        assert reply.status_code == 200, reply.text
        return reply.json()

    def until(self, task: str, *states: str, seconds: float = 40) -> dict:
        limit = monotonic() + seconds
        while (seen := self.look(task))["state"] not in states or (
            seen["state"] == "approval" and not seen["approval_id"]
        ):
            assert monotonic() < limit, seen
            sleep(0.02)
        return seen

    def finish(self, text: str) -> dict:
        begun = self.ask(text)
        assert begun["task_id"], begun
        return self.until(begun["task_id"], "done", "failed", "unclear")

    def approvals(self) -> list[dict]:
        reply = self.http.get("/api/v1/approvals", headers=self.browser)
        return [item for item in reply.json()["items"] if item["status"] == "PENDING"]

    def decide(self, decision: str, status: int = 200) -> None:
        (item,) = self.approvals()
        reply = self.http.post(
            f"/api/v1/approvals/{item['approval_id']}/decision",
            headers=self.browser,
            json={
                "decision": decision,
                "expected_version": item["version"],
                "fingerprint": item["fingerprint"],
            },
        )
        assert reply.status_code == status, reply.text

    def stop(self) -> None:
        reply = self.http.post(
            "/api/v1/system/emergency-stop",
            headers=self.browser,
            json={"action": "activate"},
        )
        assert reply.status_code == 200, reply.text

    def reset(self, status: int = 200) -> None:
        now = self.http.get("/api/v1/system/status", headers=self.browser).json()
        reply = self.http.post(
            "/api/v1/system/emergency-stop",
            headers=self.browser,
            json={"action": "reset", "expected_generation": now["stop_generation"]},
        )
        assert reply.status_code == status, reply.text

    def rows(self, sql: str) -> list[tuple]:
        return self.services._database.read(lambda c: [tuple(r) for r in c.execute(sql)])

    def events(self) -> list[str]:
        return [row[0] for row in self.rows("SELECT event_code FROM audit_events")]


class Clock:
    def __init__(self) -> None:
        self.ahead = timedelta()

    def now(self) -> datetime:
        return datetime.now(UTC) + self.ahead


def home_folder(tmp_path: Path, monkeypatch) -> Path:
    # Test folders are below AppData, which the owner can never add.
    monkeypatch.setattr(files, "_NO_FOLDER", files._NO_FOLDER - {"appdata"})
    home = tmp_path / "home"
    for name in ("docs", "apps", "elsewhere"):
        (home / name).mkdir(parents=True)
    (home / "docs" / "report.pdf").write_bytes(b"%PDF simulated")
    (home / "docs" / "notes.txt").write_text("simulated", encoding="ascii")
    (home / "apps" / "painter.exe").write_bytes(program())
    return home


@contextmanager
def studio(
    tmp_path: Path,
    monkeypatch,
    *,
    windows: SimulatedComputer | None = None,
    database: Database | None = None,
    home: Path | None = None,
    allow: bool = True,
    adapter: bool = True,
    place: Path | None = None,
    **more,
) -> Iterator[Studio]:
    from ai_assistant.api import app as app_module

    built: list[Services] = []

    def services(*args, **kwargs) -> Services:
        built.append(Services(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(app_module, "Services", services)
    home = home or home_folder(tmp_path, monkeypatch)
    windows = windows or SimulatedComputer()
    clock = Clock()
    settings = Settings(
        local_api_token=TOKEN, default_model_provider="mock", app_env="test", ui_frontend="legacy"
    )
    own = Database.open() if database is None else None
    try:
        opened = own.__enter__() if own is not None else database
        app = create_app(
            settings,
            opened,
            clock=clock.now,
            computer=windows if adapter else None,
            computer_settings=(place or tmp_path / "computer-control.json") if adapter else None,
            **more,
        )
        with TestClient(app, base_url=BASE, backend_options=BACKEND) as http:
            made = Studio(http, built[-1], windows, home, clock)
            if allow and adapter:
                made.allow_all()
            yield made
    finally:
        if own is not None:
            own.__exit__(None, None, None)


__all__ = ["BASE", "BROWSER", "NATIVE", "TOKEN", "Clock", "Studio", "program", "studio", "version"]
