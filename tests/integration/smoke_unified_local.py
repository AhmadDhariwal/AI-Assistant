"""Explicitly selected, local-only Phase 2 smoke check."""

import json
from _winapi import CloseHandle, OpenProcess, WaitForSingleObject
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_direct_chat_app import BASE, TOKEN, _pair_session

from ai_assistant.api.app import create_app
from ai_assistant.config import load_live_chat_settings
from ai_assistant.llm import direct_eval
from ai_assistant.llm.direct_eval import DirectRuntimeBridge
from ai_assistant.storage.database import Database


def test_real_unified(tmp_path: Path, monkeypatch):
    ready = Event()
    handles = []
    original = direct_eval.modules

    def observe(pid, image):
        result = original(pid, image)
        handles.append(OpenProcess(0x00100000, False, pid))
        ready.set()
        return result

    monkeypatch.setattr(direct_eval, "modules", observe)
    (tmp_path / "data").mkdir()
    env = tmp_path / ".env"
    env.write_text("ENABLE_LIVE_CHAT=false\n")
    settings = load_live_chat_settings(
        env,
        local_api_token=TOKEN,
        unified_chat=True,
        database_url="sqlite:///./data/test.db",
    )
    bridge = DirectRuntimeBridge(Path("vendor/direct-worker/DirectWorker.exe"))
    profiles = bridge.available_profiles()
    assert len(profiles) == 5
    with Database.for_settings(settings, project_root=tmp_path) as db:
        with TestClient(create_app(settings, db, direct_runtime=bridge), base_url=BASE) as client:
            headers = _pair_session(client)
            status = client.get("/api/v1/system/status", headers=headers).json()
            assert status["explicit_model_selection"] and not status["live_chat_enabled"]
            assert len(status["local_chat_profiles"]) == 5
            root = "/api/v1/conversations"
            path = root + "/" + client.post(root, json={}, headers=headers).json()["id"]
            for model, prompt in [
                ("qwen3:0.6b", "Say hello to café visitors."),
                ("qwen2.5:1.5b", "Now greet them in Spanish."),
                ("qwen2.5:1.5b", "Write a long story about a café."),
            ]:
                profile = next(p for p in profiles if p.profile.model.startswith(model))
                revision = client.get(path, headers=headers).json()["revision"]
                ready.clear()
                result = client.post(
                    path + "/messages",
                    headers={**headers, "Idempotency-Key": str(uuid4())},
                    json={
                        "text": prompt,
                        "provider_profile": profile.key,
                        "expected_revision": revision,
                    },
                )
                assert result.status_code == 202, result.text
                turn = result.json()
                if prompt.startswith("Write"):
                    assert ready.wait(90)
                    assert (
                        client.post(
                            path + "/stop", headers=headers, json={"turn_id": turn["turn_id"]}
                        ).status_code
                        == 202
                    )
                    assert WaitForSingleObject(handles[-1], 10000) == 0
                    break
                chunks = []
                event = ""
                for line in client.get(turn["events_path"], headers=headers).iter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        assert event != "error", line
                        if event == "text_delta":
                            chunks.append(json.loads(line[6:])["text"])
                messages = client.get(path, headers=headers).json()["messages"]
                assert messages[-2]["content"] == prompt
                assert chunks and messages[-1]["content"] == "".join(chunks)
                assert messages[-1]["model"] == profile.profile.model
                print(model, len(chunks), ascii("".join(chunks)[:100]))
    assert len(handles) == 3
    for handle in handles:
        assert WaitForSingleObject(handle, 0) == 0
        CloseHandle(handle)


@pytest.mark.parametrize("launcher", ["Direct", "Unified"])
def test_local_launcher(tmp_path: Path, launcher: str):
    import os
    import shutil
    import subprocess

    import httpx
    from fixture_process import FixtureProcess
    from test_direct_chat_app import BROWSER
    from test_live_browser_chat import _prepare_live_root

    root, _ = _prepare_live_root(tmp_path)
    assert not (root / ".env").exists()
    shell = shutil.which("pwsh")
    assert shell
    proc = FixtureProcess(
        [
            shell,
            "-NoProfile",
            "-File",
            str(Path(f"scripts/Start-{launcher}Assistant.ps1").resolve()),
            "-ProjectRoot",
            str(root),
            "-WorkerPath",
            str(Path("vendor/direct-worker/DirectWorker.exe").resolve()),
            "-NoBrowser",
            *(["-Offline"] if launcher == "Unified" else []),
            "-StartupTimeoutSeconds",
            "60",
        ],
        cwd=root,
        env={
            key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE")
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdout and proc.stdin and proc.stderr
        for line in proc.stdout:
            if line.startswith("One-use pairing code"):
                code = line.strip().split()[-1]
                break
        else:
            raise RuntimeError(proc.stderr.read())
        with httpx.Client(base_url=BASE, headers=BROWSER, trust_env=False, timeout=120) as client:
            session = client.post("/api/v1/auth/session", json={"code": code})
            client.headers["Authorization"] = "Bearer " + session.json()["token"]
            status = client.get("/api/v1/system/status").json()
            assert not status["live_chat_enabled"]
            assert status["explicit_model_selection"] is (launcher == "Unified")
            assert len(status["local_chat_profiles"]) == 5
            key = next(
                p["profile_key"]
                for p in status["local_chat_profiles"]
                if p["model"].startswith("qwen3:0.6b")
            )
            path = "/api/v1/conversations"
            path += "/" + client.post(path, json={}).json()["id"]
            turn = client.post(
                path + "/messages",
                headers={"Idempotency-Key": str(uuid4())},
                json={
                    "text": "Greet the café team briefly.",
                    "provider_profile": key,
                    "expected_revision": 1,
                },
            )
            assert turn.status_code == 202
            with client.stream("GET", turn.json()["events_path"]) as response:
                events = [line for line in response.iter_lines() if line.startswith("event: ")]
            assert "event: text_delta" in events and "event: done" in events
            saved = client.get(path).json()["messages"][-1]
            assert saved["provider"] == "direct" and saved["content"]
            print("Launcher SSE", len(events), ascii(saved["content"][:100]))
    finally:
        if proc.poll() is None:
            proc.stdin.write("stop\n")
            proc.stdin.flush()
            proc.wait(timeout=20)
        proc.close()
        assert proc.returncode == 0

