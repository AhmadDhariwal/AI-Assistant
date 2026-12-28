"""What the disposable test core of remote_phone_qual.py does differently. Never part of Studio.

The phone test needs replies that are slow enough to watch, an answer that is held back while the
owner turns flight mode on, one invented coding task, and a cloud provider that is not real. It is
loaded only in the core process that the phone test starts, with a disposable database.
"""

from __future__ import annotations

import asyncio
import functools
import json
import sys
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

CLOUD_PROFILE = "openai-gpt-6-luna-standard-2026-12"
CLOUD_TEXT = "Simulated cloud reply. Nothing was sent to a provider."
CODING_GOAL = "Invented coding task"
LIVE_NAMES = {"127.0.0.1", "localhost", "::1", None}


def _number(file: Path) -> float:
    try:
        return float(file.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return 0.0


def _slow_replies(folder: Path) -> None:
    from ai_assistant.llm import adapters, gateway

    async def words(messages: Any, info: Any) -> AsyncIterator[str]:
        """One word each half second, for as long as the file ``reply`` says."""
        for number in range(1, max(2, int(_number(folder / "reply") * 2)) + 1):
            yield f"word {number} "
            await asyncio.sleep(0.5)

    adapters._mock_stream = words  # type: ignore[assignment]
    # Studio ends a mock reply after 5 seconds. Here it must still run when the owner presses
    # Emergency Stop, or the test would prove nothing. How fast a stop must work is not changed.
    gateway.OFFLINE_SECONDS = 150


def _held_answer(folder: Path) -> None:
    from ai_assistant.api.services import Services

    real = Services.submit_message

    @functools.wraps(real)
    def submit(*args: Any, **kwargs: Any) -> Any:
        """The message is stored first. Only the answer to the phone comes later."""
        result = real(*args, **kwargs)
        file = folder / "hold"
        seconds = _number(file)
        if seconds:
            file.write_text("0", encoding="ascii")
            time.sleep(seconds)
        return result

    Services.submit_message = submit  # type: ignore[method-assign]


def _coding_task() -> None:
    """A real one needs Codex, and the disposable folder has none."""
    from ai_assistant.api.schemas import CodingTaskDetail, CodingTaskSummary
    from ai_assistant.api.services import Services

    now = datetime.now(UTC).isoformat()
    shared = {
        "task_id": "00000000-0000-4000-8000-00000000c0de",
        "agent_id": "codex",
        "workspace_id": "invented-workspace",
        "workspace_name": "invented",
        "goal": CODING_GOAL,
        "status": "applied",
        "created_at": now,
        "updated_at": now,
    }
    summary = CodingTaskSummary.model_validate(
        {**shared, "changed_file_count": 1, "verification_passed": True, "settled_micro_usd": 0}
    )
    approval = {
        "approval_id": "00000000-0000-4000-8000-00000000c0df",
        "stage": "isolated_execution",
        "status": "APPROVED",
        "fingerprint": "a" * 64,
        "expires_at": now,
    }
    detail = CodingTaskDetail.model_validate(
        {
            **shared,
            "display_name": "Codex",
            "execution_approval": approval,
            "verification": {"passed": True},
            "summary": "Invented result.",
        }
    )
    Services.list_coding_tasks = lambda self, owner: [summary]  # type: ignore[method-assign]
    Services.get_coding_task = lambda self, owner, task_id: detail  # type: ignore[method-assign]


def _stream(text: str) -> bytes:
    shared = {"id": "simulated", "object": "chat.completion.chunk", "created": 1}

    def frame(choices: list[object], **more: object) -> bytes:
        content = {**shared, "model": "gpt-6-luna", "choices": choices, **more}
        return f"data: {json.dumps(content)}\n\n".encode()

    usage = {
        "prompt_tokens": 18,
        "completion_tokens": 9,
        "total_tokens": 27,
        "completion_tokens_details": {"reasoning_tokens": 0},
    }
    delta = {"role": "assistant", "content": text}
    return (
        frame([{"index": 0, "delta": delta, "finish_reason": "stop"}])
        + frame([], usage=usage)
        + b"data: [DONE]\n\n"
    )


def price_clock() -> Callable[[], datetime]:
    """The provider is simulated, so a price review that has ended must not stop the test."""
    from ai_assistant.llm.profiles import get_reviewed_profile

    now = datetime.now(UTC)
    revision = get_reviewed_profile(CLOUD_PROFILE, now).pricing.revision
    back = timedelta()
    if not revision.effective_from <= now < revision.effective_until - timedelta(hours=3):
        back = now - (revision.effective_until - timedelta(hours=12))
    return lambda: datetime.now(UTC) - back


def _simulated_cloud(folder: Path) -> None:
    import ai_assistant.api.app as app

    real = app.create_app

    async def answer(request: httpx.Request) -> httpx.Response:
        with (folder / "cloud-requests.txt").open("a", encoding="ascii") as log:
            log.write("1\n")
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=_stream(CLOUD_TEXT)
        )

    app.create_app = functools.partial(
        real, clock=price_clock(), live_transports={"openai": httpx.MockTransport(answer)}
    )


def only_this_laptop(event: str, args: tuple[Any, ...]) -> None:
    """A second lock: this process cannot look up any other computer's name."""
    if event == "socket.getaddrinfo":
        name = args[0].decode("ascii", "replace") if isinstance(args[0], bytes) else args[0]
        if name not in LIVE_NAMES:
            raise OSError("The test core talks only to this laptop.")


def install(folder: str, *, cloud: bool) -> None:
    sys.addaudithook(only_this_laptop)
    place = Path(folder)
    _slow_replies(place)
    _held_answer(place)
    _coding_task()
    if cloud:
        _simulated_cloud(place)
