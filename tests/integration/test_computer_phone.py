"""ADR-0018: from the phone every computer action is refused, whatever the stage.

REAL here: create_app, the gateway process, the phone's keys and confirmations. SIMULATED: the
phone (software), Tailscale and the Windows adapter.
"""

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from stage5_fixture import Desk, Laptop
from test_http_chat import TOKEN
from test_remote_integration import joined

from ai_assistant.api.schemas import ApprovalDecision
from ai_assistant.api.services import Services
from ai_assistant.computer.contracts import TOOLS
from ai_assistant.computer.windows import SimulatedComputer
from ai_assistant.config import Settings
from ai_assistant.remote.permissions import BY_NAME, TABLE, needs_confirmation
from ai_assistant.storage.database import Database

WORDS = ("open youtube", "lock the laptop", "put the laptop to sleep", "/task computer_lock")
STAGES = (2, 3, 4, 5, 6)


async def tried(desk: Desk, operation: str, body: dict, **params) -> tuple[int, dict]:
    """As far as the phone gets, with its fingerprint where one is needed."""
    token = None
    if needs_confirmation(BY_NAME[operation], body):
        desk.run.fresh_minute()
        status, reply = await desk.phone.confirm(operation, params, body)
        if status != 200:
            return status, reply
        token = str(reply["confirmation"])
    return await desk.ask(operation, body, key=str(uuid4()), token=token, **params)


def rows(services: Services, sql: str) -> list[tuple]:
    return services._database.read(lambda c: [tuple(row) for row in c.execute(sql)])


@pytest.mark.parametrize("stage", STAGES)
async def test_the_phone_can_start_and_approve_nothing(tmp_path, monkeypatch, stage) -> None:
    place = tmp_path / "computer-control.json"
    place.write_text(json.dumps({"open": True, "power": True}), encoding="ascii")
    windows = SimulatedComputer()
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
            computer_settings=place,
        ) as run:
            desk = Desk(run, None, Laptop(run.app, {"Authorization": f"Bearer {TOKEN}"}))
            services = desk.services
            assert services.computer is not None

            # New work with the words, the tool names and perfect arguments.
            for text in (*WORDS, *(tool.name for tool in TOOLS)):
                status, _ = await tried(desk, "tasks.create", {"instruction": text})
                assert (status == 200) is (stage >= 5), (stage, text, status)
            if stage >= 4:
                chat = await desk.open_chat()
                for text in WORDS:
                    await tried(
                        desk,
                        "chats.send",
                        {"text": text, "expected_revision": await desk.revision()},
                        conversation_id=chat,
                    )
                    await asyncio.sleep(0.2)
                body = {
                    "request_id": str(uuid4()),
                    "conversation_id": chat,
                    "objective": "lock the laptop",
                }
                await tried(desk, "workflows.create", body)
                for action in ("computer_lock", "lock"):
                    await tried(
                        desk,
                        "workflows.edit",
                        {"revision": 1, "steps": [{"action": action}]},
                        workflow_id=body["request_id"],
                    )
            await asyncio.sleep(0.5)
            assert rows(services, "SELECT id FROM task_steps WHERE tool_id LIKE 'computer%'") == []

            # The owner asks on the laptop. The phone sees it at most, and cannot approve it.
            begun = services.computer.command("owner", str(uuid4()), "put the laptop to sleep")
            assert begun.task_id is not None
            async with asyncio.timeout(10):
                while (seen := services.computer.view("owner", begun.task_id)).approval_id is None:
                    await asyncio.sleep(0.02)
            waiting = seen.approval_id
            view = services.approvals("owner", "PENDING", None, 10, 0).items[0]
            if stage >= 5:
                listed = await desk.do("approvals.list")
                (item,) = listed["items"]
                assert item["laptop_only"] is True and "arguments" not in item
            status, _ = await tried(
                desk,
                "approvals.decide",
                {
                    "task_id": str(begun.task_id),
                    "decision": "approve",
                    "expected_version": view.version,
                    "fingerprint": view.fingerprint,
                    "review_digest": "a" * 64,
                },
                approval_id=str(waiting),
            )
            assert status != 200
            status, _ = await tried(
                desk,
                "tasks.resume",
                {"action": "retry", "expected_version": 1},
                task_id=str(begun.task_id),
            )
            assert status != 200
            assert services.computer.view("owner", begun.task_id).state == "approval"

            # Even if the phone's decision came through, its sign-in takes the permission away.
            services.controls.decision(
                "owner",
                UUID(str(waiting)),
                ApprovalDecision(
                    decision="approve",
                    expected_version=view.version,
                    fingerprint=view.fingerprint,
                ),
                session="phone:7:8",
            )
            async with asyncio.timeout(10):
                while services.computer.view("owner", begun.task_id).state != "failed":
                    await asyncio.sleep(0.02)
            assert windows.started == 0 and windows.jobs == []


def test_the_phone_has_no_operation_for_the_computer() -> None:
    assert not [item.name for item in TABLE if "computer" in item.name or "computer" in item.path]
