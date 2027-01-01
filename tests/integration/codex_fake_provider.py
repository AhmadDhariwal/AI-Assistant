"""A scripted Responses API for offline runs of the real codex.exe. No network, no spend."""

import json
from collections.abc import Sequence
from typing import Any

import httpx
from test_coding_workflow_p304c import _sse_response

FIX = (
    "*** Begin Patch\n*** Update File: pricing_calc.py\n@@\n"
    "-    discount = (price_cents * discount_pct) // 10\n"
    "+    discount = (price_cents * discount_pct) // 100\n*** End Patch\n"
)


def patch(text: str = FIX) -> dict[str, Any]:
    return {"type": "custom_tool_call", "name": "apply_patch", "input": text}


def shell(command: str) -> dict[str, Any]:
    arguments = {"cmd": command, "shell": "C:\\Windows\\System32\\cmd.exe"}
    return {
        "type": "function_call",
        "name": "exec_command",
        "arguments": json.dumps(arguments),
    }


def finish(text: str = "Fixed the divisor.") -> dict[str, Any]:
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


class FakeProvider:
    """Answers each request with the next action and keeps what it received."""

    def __init__(self, *actions: dict[str, Any], input_tokens: Sequence[int] = (5_700,)) -> None:
        self.actions = actions
        self.input_tokens = input_tokens
        self.bodies: list[dict[str, Any]] = []
        self.transport = httpx.MockTransport(self._reply)

    def _reply(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        number = len(self.bodies)
        item = {**self.actions[number - 1], "id": f"item_{number}", "status": "completed"}
        if item["type"] != "message":
            item["call_id"] = f"call_{number}"
        used = self.input_tokens[min(number, len(self.input_tokens)) - 1]
        return _sse_response(
            [
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {
                    "type": "response.completed",
                    "response": {
                        "id": f"resp_{number}",
                        "status": "completed",
                        "output": [item],
                        "usage": {
                            "input_tokens": used,
                            "output_tokens": 60,
                            "total_tokens": used + 60,
                        },
                    },
                },
            ],
            req_id=f"req_{number}",
        )


def texts(body: dict[str, Any]) -> list[str]:
    """Every user and developer text of one request."""
    return [
        part["text"]
        for item in body["input"]
        if item.get("type") == "message"
        for part in item["content"]
        if "text" in part
    ]
