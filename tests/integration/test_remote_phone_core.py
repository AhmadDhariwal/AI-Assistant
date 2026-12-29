"""The Stage 5 simulation of the phone test works only in its own disposable folder. Offline."""

import ast
import asyncio
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_remote_phone_qual import ROOT, qual

from ai_assistant.remote import controller

core = __import__("remote_phone_core")
ENV = "ENABLE_LIVE_CHAT=true\nOPENAI_API_KEY=sk-simulated-1\nTAVILY_API_KEY=tvly-simulated-1\n"


@pytest.fixture
def place(monkeypatch):
    for name in core.REAL_KEYS:
        monkeypatch.delenv(name, raising=False)
    old = Path.cwd()
    with tempfile.TemporaryDirectory(prefix=core.FOLDER_PREFIX) as temp:
        folder = Path(temp).resolve()
        (folder / "simulated.env").write_text(ENV, encoding="ascii")
        os.chdir(folder)
        try:
            yield folder
        finally:
            os.chdir(old)


def test_the_simulation_accepts_only_the_disposable_folder(place: Path, monkeypatch) -> None:
    core.must_be_disposable(place)
    for text in (
        ENV.replace("sk-simulated-1", "invented-but-other"),
        ENV.replace("tvly-simulated-1", ""),
        ENV + "GEMINI_API_KEY=invented\n",
        ENV.replace("TAVILY_API_KEY", "OTHER"),
    ):
        (place / "simulated.env").write_text(text, encoding="ascii")
        with pytest.raises(SystemExit, match="disposable"):
            core.must_be_disposable(place)
    (place / "simulated.env").write_text(ENV, encoding="ascii")
    for name in core.REAL_KEYS:
        monkeypatch.setenv(name, "invented")
        with pytest.raises(SystemExit):
            core.must_be_disposable(place)
        monkeypatch.delenv(name)
    os.chdir(place.parent)
    with pytest.raises(SystemExit):
        core.must_be_disposable(place)
    os.chdir(place)


@pytest.mark.parametrize("name", ["studio", core.FOLDER_PREFIX + "x"])
def test_the_simulation_refuses_every_other_folder(place: Path, name: str) -> None:
    folder = place / name  # The second one has the right name, but not in the right place.
    folder.mkdir()
    (folder / "simulated.env").write_text(ENV, encoding="ascii")
    os.chdir(folder)
    with pytest.raises(SystemExit):
        core.must_be_disposable(folder)


def test_the_lock_opens_for_one_start_and_only_for_the_disposable_database(
    place: Path, monkeypatch
) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(
        controller, "production", lambda database: seen.append(controller.STAGE_5_LOCKED)
    )
    core._open_the_lock(place, {})
    controller.production(SimpleNamespace(path=place / "data/qual.db"))
    assert seen == [False] and controller.STAGE_5_LOCKED is True
    for path in (ROOT / "data/assistant.db", place.parent / "other.db", None):
        with pytest.raises(RuntimeError, match="disposable"):
            controller.production(SimpleNamespace(path=path))
    assert seen == [False] and controller.STAGE_5_LOCKED is True


def test_an_invalid_price_is_said_before_anything_starts() -> None:
    assert core.price_problem(datetime(2026, 12, 29, 12, tzinfo=UTC)) == ""
    for moment in (datetime(2030, 1, 1, tzinfo=UTC), datetime(2020, 1, 1, tzinfo=UTC)):
        assert "not valid today" in core.price_problem(moment)


def test_the_check_before_the_test_names_an_invalid_price(monkeypatch) -> None:
    monkeypatch.setattr(qual, "price_problem", lambda: "The price is not valid.")
    for name in ("codex_digest", "service_problem", "tailscale_problem", "policy_open"):
        monkeypatch.setattr(qual, name, lambda *_: "")
    for stage, named in ((4, False), (5, True)):
        monkeypatch.setattr(qual, "ENABLED_STAGE", stage)
        assert ("The price is not valid." in qual.preflight(None)["problems"]) is named


def test_no_connection_to_another_computer() -> None:
    for name in ("api.openai.com", "api.tavily.com", b"peps.python.org", "93.184.216.34"):
        with pytest.raises(OSError):
            core.only_this_laptop("socket.getaddrinfo", (name, 443))
        with pytest.raises(OSError):
            core.only_this_laptop("socket.gethostbyname", (name,))
    core.only_this_laptop("socket.getaddrinfo", ("127.0.0.1", 8000))
    for event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        with pytest.raises(OSError):
            core.no_other_address(event, (None, ("93.184.216.34", 443)))
        core.no_other_address(event, (None, ("127.0.0.1", 8000)))


async def test_asyncio_does_not_connect_to_a_number_either(monkeypatch) -> None:
    from asyncio import windows_events

    kind = windows_events.IocpProactor
    for name in ("connect", "sendto"):
        monkeypatch.setattr(kind, name, getattr(kind, name))  # Taken back after the test.
    core._no_other_address_in_asyncio()
    with pytest.raises(OSError, match="only to this laptop"):
        async with asyncio.timeout(5):
            await asyncio.open_connection("93.184.216.34", 443)
    server = await asyncio.start_server(lambda _, out: out.close(), "127.0.0.1", 0)
    async with server:
        _, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
        writer.close()


def test_studio_does_not_know_the_simulation_and_the_scripts_do_not_use_the_tests() -> None:
    for file in (ROOT / "src").rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        for word in ("remote_phone_core", "remote_phone_qual", core.FOLDER_PREFIX, "-simulated-"):
            assert word not in text, (file, word)
    tests = {path.stem for path in (ROOT / "tests").rglob("*.py")} | {"tests"}
    for name in ("remote_phone_core", "remote_phone_qual", "remote_lifecycle_qual"):
        tree = ast.parse((ROOT / f"scripts/{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found = {item.name.partition(".")[0] for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                found = {(node.module or "").partition(".")[0]}
            else:
                continue
            assert not found & tests, (name, found)
