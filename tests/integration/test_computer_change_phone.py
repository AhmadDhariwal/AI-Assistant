"""From the phone no file is ever changed and no chat is opened, at every stage where it can start
or approve work.

REAL here: create_app, the gateway process, the phone's keys and confirmations, and the files in a
temporary folder. SIMULATED: the phone (software), Tailscale and the Windows adapter.
"""

import asyncio
from uuid import UUID, uuid4

import pytest
from computer_change_fixture import folders, tree
from stage5_fixture import Desk, Laptop
from test_computer_phone import rows, tried
from test_http_chat import TOKEN
from test_remote_integration import joined

from ai_assistant.api.schemas import ApprovalDecision
from ai_assistant.computer.settings import NamedPath, Person, SettingsChange
from ai_assistant.computer.windows import SimulatedComputer
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database

WORDS = (
    "move report.pdf to Archive",
    "rename report.pdf to b.pdf",
    "create folder 2027 in Work",
    "copy report.pdf to Archive",
    "undo",
    "/task computer_copy",
    "/task computer_undo",
    "/task computer_move",
    "whatsapp Sara: hi",
    "/task computer_whatsapp",
)


@pytest.mark.parametrize(
    ("stage", "asked"),
    [
        *((stage, WORDS[0]) for stage in (4, 5, 6)),
        (5, "whatsapp Sara: hi"),
        (6, "whatsapp Sara: hi"),
    ],
)
async def test_the_phone_changes_no_file_and_approves_no_change(
    tmp_path, monkeypatch, stage, asked
):
    windows = SimulatedComputer()
    home = folders(tmp_path, monkeypatch)
    before = tree(home)
    (tmp_path / "data").mkdir()
    settings = Settings(
        local_api_token=TOKEN, default_model_provider="mock", app_env="test", ui_frontend="legacy"
    )
    with Database.open() as database:
        async with joined(
            monkeypatch,
            database,
            settings,
            stage=stage,
            computer=windows,
            computer_settings=tmp_path / "data" / "computer-control.json",
        ) as run:
            desk = Desk(run, None, Laptop(run.app, {"Authorization": f"Bearer {TOKEN}"}))
            computer = desk.services.computer
            assert computer is not None
            names = {"Work": "work", "Archive": "archive"}
            places = [
                NamedPath(name=name, path=str(home / path), change=True)
                for name, path in names.items()
            ]
            computer.save_settings(
                "owner",
                SettingsChange(
                    revision=0,
                    open=False,
                    power=False,
                    change=True,
                    whatsapp=True,
                    people=[Person(name="Sara", number="+447700900123")],
                    sites=[],
                    programs=[],
                    folders=places,
                ),
            )
            chat = await desk.open_chat()
            for text in WORDS:
                await tried(desk, "tasks.create", {"instruction": text})
                body = {"text": text, "expected_revision": await desk.revision()}
                await tried(desk, "chats.send", body, conversation_id=chat)
                await asyncio.sleep(0.2)
            await asyncio.sleep(0.5)
            steps = "SELECT id FROM task_steps WHERE tool_id LIKE 'computer%'"
            assert rows(desk.services, steps) == [] and tree(home) == before

            # The owner asks on the laptop. The phone cannot approve it.
            begun = computer.command("owner", str(uuid4()), asked)
            assert begun.task_id is not None, begun
            async with asyncio.timeout(10):
                while (seen := computer.view("owner", begun.task_id)).approval_id is None:
                    await asyncio.sleep(0.02)
            view = desk.services.approvals("owner", "PENDING", None, 10, 0).items[0]
            if stage >= 5:
                (item,) = (await desk.do("approvals.list"))["items"]
                assert item["laptop_only"] is True and "arguments" not in item
            decision = {
                "decision": "approve",
                "expected_version": view.version,
                "fingerprint": view.fingerprint,
            }
            status, _ = await tried(
                desk,
                "approvals.decide",
                {**decision, "task_id": str(begun.task_id), "review_digest": "a" * 64},
                approval_id=str(seen.approval_id),
            )
            assert status != 200
            assert computer.view("owner", begun.task_id).state == "approval"

            # Even if the phone's decision came through, its sign-in takes the permission away.
            desk.services.controls.decision(
                "owner",
                UUID(str(seen.approval_id)),
                ApprovalDecision(**decision),
                session="phone:7:8",
            )
            async with asyncio.timeout(10):
                while computer.view("owner", begun.task_id).state != "failed":
                    await asyncio.sleep(0.02)
            assert tree(home) == before and windows.started == 0
