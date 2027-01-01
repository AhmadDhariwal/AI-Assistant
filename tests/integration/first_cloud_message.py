"""One simulated provider message in a fresh process, while a heartbeat like the core's runs.

It prints the longest gap between two heartbeats, from the moment remote access would be "on".
Run with ``python -I first_cloud_message.py <src> <provider> <empty folder> [cold | <seconds>]``.
``cold`` leaves the loading out, to show the problem. With a number, the owner turns remote access
on this long before the first message, while the loading is still running. Nothing leaves the
computer.
"""

import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

sys.path[:0] = [sys.argv[1], str(Path(__file__).parent)]


def chat_events(model: str) -> list[dict[str, object]]:
    head = {"id": "c-1", "object": "chat.completion.chunk", "created": 1, "model": model}
    return [
        {
            **head,
            "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": "Hello"}},
            ],
        },
        {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            **head,
            "choices": [],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        },
    ]


def responses_events(model: str) -> list[dict[str, object]]:
    done = {
        "id": "r-1",
        "object": "response",
        "created_at": 1,
        "model": model,
        "status": "completed",
        "output": [
            {
                "id": "m-1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Hello", "annotations": []}],
            }
        ],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }
    return [
        {
            "type": "response.created",
            "sequence_number": 0,
            "response": {**done, "status": "in_progress", "output": [], "usage": None},
        },
        {
            "type": "response.output_text.delta",
            "sequence_number": 1,
            "item_id": "m-1",
            "output_index": 0,
            "content_index": 0,
            "delta": "Hello",
            "logprobs": [],
        },
        {"type": "response.completed", "sequence_number": 2, "response": done},
    ]


def gemini_events(model: str) -> list[dict[str, object]]:
    return [
        {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": "Hello"}]},
                    "finishReason": "STOP",
                    "index": 0,
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 1,
                "candidatesTokenCount": 1,
                "totalTokenCount": 2,
            },
            "modelVersion": model,
        }
    ]


NAMES = ("openai", "google.genai", "pydantic_ai.models.google", "pydantic_ai.models.openai")


def loaded() -> bool:
    return all(name in sys.modules for name in NAMES)


async def turn(kind: str, answer: Any, turn_on: float | None = None) -> str:
    """A complete, consented chat turn through the core's own chat service."""
    from test_live_browser_chat import _live_settings, _prepare_live_root

    from ai_assistant.api.schemas import ChatConsentRequest, MessageRequest
    from ai_assistant.api.services import Services
    from ai_assistant.llm.adapters import load_provider_modules
    from ai_assistant.storage.database import Database

    root, path = _prepare_live_root(Path(sys.argv[3]))
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    settings = _live_settings(enable_live_chat=True).model_copy(
        update={"deepseek_api_key": SecretStr("sk-" + "d" * 40)}
    )
    with Database.open(path, trusted_root=root) as database:
        services = Services(
            database,
            settings,
            clock=lambda: now,
            live_transports={kind: httpx.MockTransport(answer)},
        )
        services.reconcile_startup()
        chat = services.create_chat("owner", "First")
        profile = next(
            item.profile_key for item in services.live_chat_profiles() if item.provider == kind
        )
        wanted = {"text": "Hi", "expected_revision": 1, "include_history": True}
        consent = services.request_live_consent(
            "owner",
            chat.id,
            ChatConsentRequest(profile_key=profile, confirmed=True, **wanted),
            session="phone:1:1",
        )
        body = MessageRequest(
            provider_profile=profile,
            consent_id=consent.consent_id,
            consent_digest=consent.context_digest,
            **wanted,
        )
        sent, _ = await asyncio.to_thread(
            services.submit_message, "owner", chat.id, "k", body, session="phone:1:1"
        )
        heart = asyncio.create_task(beat())
        await asyncio.sleep(0.05)

        async def delta(fragment: str) -> None:
            pass

        turning_on = asyncio.create_task(
            asyncio.sleep(0) if turn_on is None else asyncio.to_thread(load_provider_modules)
        )
        await asyncio.sleep(turn_on or 0)
        await services.schedule_turn("owner", chat.id, sent, body, delta)
        await turning_on
        await stop_heart(heart)
        return services.conversation("owner", chat.id, 0, 10).messages[-1].content


async def exchange(kind: str, answer: Any) -> str:
    """The two interfaces that no enrolled cloud chat model uses now."""
    from pydantic_ai.messages import ModelRequest, TextPart, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters

    from ai_assistant.llm import adapters
    from ai_assistant.llm.contracts import Destination

    destination = (
        Destination(provider="ollama", model="qwen3:4b")
        if kind == "ollama"
        else Destination(provider="openai", model="gpt-6.1-terra")
    )
    assert kind == "ollama" or adapters._uses_openai_responses(destination)
    heart = asyncio.create_task(beat())
    await asyncio.sleep(0.05)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        async with adapters._model(destination, client) as made:
            async with made.request_stream(
                [ModelRequest(parts=[UserPromptPart("Hi")])],
                adapters._model_settings(destination, 64),
                ModelRequestParameters(),
            ) as reply:
                async for _ in reply:
                    pass
                parts = reply.get().parts
    await stop_heart(heart)
    return "".join(part.content for part in parts if isinstance(part, TextPart))


BEATS: list[float] = []
BEFORE: set[str] = set()


async def beat() -> None:
    BEFORE.update(sys.modules)
    while True:
        BEATS.append(time.perf_counter())
        await asyncio.sleep(0.02)


async def stop_heart(heart: asyncio.Task[None]) -> None:
    await asyncio.sleep(0.1)
    heart.cancel()
    BEATS.append(time.perf_counter())


async def main(kind: str) -> None:
    import anyio._backends._asyncio  # noqa: F401  # As in a started Studio, like the next one.

    import ai_assistant
    import ai_assistant.api.app  # noqa: F401
    from ai_assistant.llm import adapters

    events = {"openai_responses": responses_events, "gemini": gemini_events}.get(kind, chat_events)

    def answer(request: httpx.Request) -> httpx.Response:
        model = "model" if kind == "gemini" else json.loads(request.content)["model"]
        lines = [f"data: {json.dumps(event)}\n\n" for event in events(model)]
        if events is chat_events:
            lines.append("data: [DONE]\n\n")
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode()
        )

    before = any(name in sys.modules for name in NAMES)
    started = time.perf_counter()
    turn_on = next((float(item) for item in sys.argv[4:] if item != "cold"), None)
    if "cold" not in sys.argv and turn_on is None:
        # As the controller does it: on another thread, before remote access is on.
        await asyncio.to_thread(adapters.load_provider_modules)
    loading, after = time.perf_counter() - started, loaded()
    # A short warm-up of the loop itself, so that only the message is measured.
    await asyncio.sleep(0.1)
    if kind in ("ollama", "openai_responses"):
        text = await exchange(kind, answer)
    else:
        text = await turn(kind, answer, turn_on)
    late = sorted(
        name
        for name in set(sys.modules) - BEFORE
        if name.split(".")[0] in ("genai_prices", "google", "jiter", "openai", "pydantic_ai")
    )
    gaps = [b - a for a, b in zip(BEATS, BEATS[1:], strict=False)]
    print(
        json.dumps(
            {
                "gap": round(max(gaps), 3),
                "late": late,
                "loading": round(loading, 2),
                "loaded_before": before,
                "loaded_after_on": after,
                "reply": text,
                "source": ai_assistant.__file__,
            }
        )
    )


asyncio.run(main(sys.argv[2]))
