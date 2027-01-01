"""The lock: outside the disposable phone test, Studio works at most at Stage 4 (ADR-0017).

REAL here: production(), the start of Studio in its own process, HTTP, the gateway's code, the
pipe and SQLite. SIMULATED here: the phone (software), Tailscale and the service account. The keys
are invented and no provider is asked.
"""

import ast
import asyncio
import secrets
from pathlib import Path

import pytest
from remote_fixture import sample
from test_remote_phone_qual import Rehearsal, free_ports, qual  # noqa: F401
from test_remote_stage5_joined import LAPTOP_ONLY, OPEN_AT_STAGE_4, OPEN_AT_STAGE_5

from ai_assistant.remote import controller, host
from ai_assistant.remote.constants import ENABLED_STAGE, GATEWAY_PORT
from ai_assistant.remote.permissions import TABLE
from ai_assistant.storage.database import Database

ROOT = Path(__file__).resolve().parents[2]
KEYS = {
    "OPENAI_API_KEY": "sk-simulated-" + "a" * 32,
    "DEEPSEEK_API_KEY": "sk-simulated-" + "b" * 32,
    "GEMINI_API_KEY": "simulated-" + "c" * 32,
    "TAVILY_API_KEY": "tvly-simulated-" + "d" * 32,
}


def stage_of(folder: Path) -> int:
    with Database.open(folder / "studio.db", trusted_root=folder) as database:
        remote = controller.production(database)
        assert remote is not None
        return remote.stage


@pytest.mark.parametrize("keys", [False, True], ids=["without keys", "with invented keys"])
def test_production_is_at_stage_4(tmp_path: Path, monkeypatch, keys: bool) -> None:
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value) if keys else monkeypatch.delenv(name, raising=False)
    # Names that somebody could try. None of them exists.
    for name in ("ENABLED_STAGE", "STAGE_5_LOCKED", "REMOTE_STAGE", "LOCKED_STAGE"):
        monkeypatch.setenv(name, "5" if "STAGE" in name[-5:] else "false")
    assert (ENABLED_STAGE, controller.STAGE_5_LOCKED) == (5, True)
    assert stage_of(tmp_path) == 4
    for enabled, wanted in ((2, 2), (4, 4), (5, 4), (9, 4)):
        monkeypatch.setattr(controller, "ENABLED_STAGE", enabled)
        assert stage_of(tmp_path) == wanted
    # Without the lock, this is another answer. So the test really measures the lock.
    monkeypatch.setattr(controller, "ENABLED_STAGE", 5)
    monkeypatch.setattr(controller, "STAGE_5_LOCKED", False)
    assert stage_of(tmp_path) == 5


def test_only_production_reads_the_lock_and_only_the_start_uses_production() -> None:
    """One place. Nothing in Studio writes the lock or builds another controller."""
    found: dict[str, list[str]] = {}
    for path in (ROOT / "src").rglob("*.py"):
        name = path.relative_to(ROOT / "src/ai_assistant").as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Name | ast.Attribute):
                word = node.id if isinstance(node, ast.Name) else node.attr
                if word in ("STAGE_5_LOCKED", "LOCKED_STAGE"):
                    found.setdefault(word, []).append(f"{name} {type(node.ctx).__name__}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name | ast.Attribute):
                word = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
                if word in ("RemoteController", "production_remote"):
                    found.setdefault(word, []).append(name)
    both = ["remote/controller.py Load", "remote/controller.py Store"]
    assert {word: sorted(places) for word, places in found.items()} == {
        "STAGE_5_LOCKED": both,
        "LOCKED_STAGE": both,
        "RemoteController": ["remote/controller.py"],
        "production_remote": ["api/listener.py"],
    }


class Started(Rehearsal):
    """Studio as it really starts, behind a gateway at Stage 5. Nothing of the phone test's own
    changes is loaded: at Stage 2, the phone test adds none."""

    def __init__(self, place: Path, *, locked: bool) -> None:
        super().__init__(place, stage=2)
        self.patch = (
            f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); import "
            f"rehearsal_core; rehearsal_core.install_production({str(place)!r}, 5, {locked}); "
        )

    async def opened(self) -> tuple[int, set[str], dict[str, str]]:
        """The stage that the phone is told, what is open, and every refusal."""
        await self.do_pair()
        await self.do_sign_in()
        told = (await self.good(self.phone.read()))["stage"]
        opened, refused = set(), {}
        for operation in TABLE:
            if operation.name == "system.stop":
                continue
            params, body = sample(operation)
            key = None if operation.read else "k"
            status, reply = await self.phone.act(
                operation.name, body, params=params, idempotency_key=key
            )
            code = reply["error"]["code"] if status != 200 else ""
            assert code not in ("UNAUTHORIZED", "RATE_LIMITED", "UNKNOWN_OPERATION")
            if code in ("NOT_ENABLED", "LAPTOP_ONLY"):
                refused[operation.name] = code
            else:
                opened.add(operation.name)
        assert (await self.phone.emergency_stop())[0] == 200
        return told, opened | {"system.stop"}, refused


@pytest.mark.parametrize(
    ("keys", "locked"),
    [(False, True), (True, True), (True, False)],
    ids=["without keys", "with invented keys", "without the lock"],
)
def test_the_real_start_of_studio_stays_at_stage_4(
    tmp_path: Path,
    free_ports: None,  # noqa: F811
    keys: bool,
    locked: bool,
) -> None:
    live = Started(tmp_path, locked=locked)
    live.folder, live.token = tmp_path / "project", secrets.token_urlsafe(32)
    live.folder.mkdir()
    qual.life._prepare_temp_project(live.folder)
    given = (
        {"cloud_key": KEYS["OPENAI_API_KEY"], "search_key": KEYS["TAVILY_API_KEY"]} if keys else {}
    )
    try:
        live.start_core(**given)
        live.turn_on()
        told, opened, refused = asyncio.run(live.opened())
        live.post("/power", on=False)
    finally:
        live.close()
    assert host.listeners(8000) == host.listeners(GATEWAY_PORT) == []
    assert {name for name, code in refused.items() if code == "LAPTOP_ONLY"} == LAPTOP_ONLY
    if locked:
        assert (told, opened) == (4, OPEN_AT_STAGE_4)
        assert list(refused.values()).count("NOT_ENABLED") == 28
    else:  # So this test would notice a missing lock.
        assert (told, opened) == (5, OPEN_AT_STAGE_5)
