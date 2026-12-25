"""Opt-in synthetic conversation traces through Unified and the installed LPAC worker."""

from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_direct_chat_app import BASE, TOKEN, _pair_session

from ai_assistant.api.app import create_app
from ai_assistant.config import load_live_chat_settings
from ai_assistant.llm.direct_eval import DirectRuntimeBridge
from ai_assistant.storage.database import Database

REPRO = [
    "What is GPT Astra?",
    "Tell me what we discussed earlier in a previous chat.",
    "What is GPT Astra?",
    "This is a general question.",
    "I am talking about something else. Can you tell me what an atom is?",
]
BASIC = [
    "What is an atom?",
    "What is the difference between RAM and SSD?",
    "What was my first question?",
    "Remember the codename Silver Falcon.",
    "What is the codename?",
    "Now explain photosynthesis.",
    "What is the codename?",
    "Why is the sky blue?",
]


@pytest.mark.parametrize(
    "model,prompts",
    [
        ("qwen3:", REPRO),
        ("qwen2.5:1.5", REPRO),
        ("qwen3:", ["Write a long story about a forest.", "What is an atom?"]),
        ("qwen3:", BASIC),
        ("qwen2.5:1.5", BASIC),
    ],
    ids=["repro3", "repro25", "stop", "basic3", "basic25"],
)
def test_conversations(tmp_path: Path, monkeypatch, model, prompts):
    (tmp_path / "data").mkdir()
    env = tmp_path / ".env"
    env.write_text("ENABLE_LIVE_CHAT=false\n")
    settings = load_live_chat_settings(
        env, local_api_token=TOKEN, unified_chat=True, database_url="sqlite:///./data/test.db"
    )
    bridge = DirectRuntimeBridge(Path("vendor/direct-worker/DirectWorker.exe"))
    profiles = bridge.available_profiles()
    original = bridge.run_turn
    ready = Event()

    def trace(profile, owner, payload, cancel, emit, intent, **kw):
        pos = 12
        roles = []
        while pos < len(payload):
            n = int.from_bytes(payload[pos + 1 : pos + 5], "little")
            roles.append((chr(payload[pos]), payload[pos + 5 : pos + 5 + n].decode()))
            pos += 5 + n
        assert roles[-1] == ("U", prompt)
        print("WIRE", payload[:12].hex(), ascii(roles), flush=True)
        pieces = []

        def record(chunk):
            emit(chunk)
            pieces.append(chunk)
            if len(pieces) == 3:
                ready.set()

        return original(profile, owner, payload, cancel, record, intent, **kw)

    monkeypatch.setattr(bridge, "run_turn", trace)
    with Database.for_settings(settings, project_root=tmp_path) as db:
        with TestClient(create_app(settings, db, direct_runtime=bridge), base_url=BASE) as client:
            headers = _pair_session(client)
            root = "/api/v1/conversations"
            path = root + "/" + client.post(root, json={}, headers=headers).json()["id"]
            profile = next(p for p in profiles if p.profile.model.startswith(model))
            for prompt in prompts:
                ready.clear()
                revision = client.get(path, headers=headers).json()["revision"]
                r = client.post(
                    path + "/messages",
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={
                        "text": prompt,
                        "provider_profile": profile.key,
                        "expected_revision": revision,
                    },
                )
                assert r.status_code == 202, r.text
                turn = r.json()
                if prompt.startswith("Write"):
                    assert ready.wait(90)
                    assert (
                        client.post(
                            path + "/stop", headers=headers, json={"turn_id": turn["turn_id"]}
                        ).status_code
                        == 202
                    )
                events = client.get(turn["events_path"], headers=headers).text
                last = client.get(path, headers=headers).json()["messages"][-1]
                assert last["role"] == "assistant", events[-160:]
                if prompt.startswith("Write"):
                    assert last["disposition"] == "interrupted" and "interrupted" in events
                else:
                    assert last["disposition"] == "complete" and "completed" in events
                    assert last["model"] == profile.profile.model
                    assert "event: error" not in events
                print(
                    "RESULT",
                    model,
                    turn["turn_id"],
                    prompt,
                    last["role"],
                    ascii(last["content"][:350]),
                    ascii(events[-135:]),
                    flush=True,
                )
