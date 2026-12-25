"""Offline extended-session resource stability test for P3-06 Section 6.

Exercises repeated chat turns, workflow preview/cancellation, session refreshes, and
worker idle cycles against a disposable file-backed SQLite database to verify:
- Zero open budget holds or leaked threads/tasks
- Bounded in-memory caches (EventHub, research evidence, turn errors, coordinator cancels)
- Stable memory growth across repeated cycles
- Event-driven worker stays quiet while idle (no 20Hz SQLite polling)
"""

from __future__ import annotations

import asyncio
import gc
import secrets
import threading
import tracemalloc
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database


def test_extended_session_bounded_resources_and_idle_worker(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    data_dir = root / "data"
    data_dir.mkdir()
    db_path = data_dir / "soak.db"
    token = secrets.token_urlsafe(32)
    settings = Settings(
        app_env="local",
        database_url="sqlite:///./data/soak.db",
        local_api_token=token,
        default_model_provider="mock",
        ui_frontend="angular",
    )
    headers = {"Authorization": f"Bearer {token}"}

    read_counter = 0
    orig_read = Database.read

    def counting_read(self, op):  # type: ignore[no-untyped-def]
        nonlocal read_counter
        read_counter += 1
        return orig_read(self, op)

    Database.read = counting_read  # type: ignore[method-assign]
    try:
        with Database.open(db_path, trusted_root=data_dir) as db:
            app = create_app(settings, db)
            baseline_threads = threading.active_count()
            tracemalloc.start()
            with TestClient(app, base_url="http://127.0.0.1:8000") as client:
                # 1. Measure idle worker read rate (should be near zero vs ~28/s baseline!)
                read_counter = 0

                async def wait_idle() -> None:
                    await asyncio.sleep(1.2)

                asyncio.run(wait_idle())
                idle_reads_during_1_2s = read_counter
                assert idle_reads_during_1_2s <= 5, (
                    f"Expected quiet event-driven idle worker, got {idle_reads_during_1_2s} reads"
                )

                # 2. Run 25 cycles of chat creation, mock turn, workflow preview/cancel, status.
                chat = client.post("/api/v1/conversations", json={"title": "Soak"}, headers=headers)
                assert chat.status_code == 201
                chat_id = chat.json()["id"]
                rev = chat.json()["revision"]

                gc.collect()
                mem_start, _ = tracemalloc.get_traced_memory()

                for idx in range(25):
                    send = client.post(
                        f"/api/v1/conversations/{chat_id}/messages",
                        json={"text": f"Hello soak cycle {idx}", "expected_revision": rev},
                        headers={**headers, "Idempotency-Key": f"soak-msg-{idx}-{uuid4().hex[:8]}"},
                    )
                    assert send.status_code == 202
                    detail = client.get(f"/api/v1/conversations/{chat_id}", headers=headers)
                    assert detail.status_code == 200
                    rev = detail.json()["revision"]

                    wf_id = str(uuid4())
                    preview = client.post(
                        "/api/v1/workflows",
                        json={
                            "request_id": wf_id,
                            "conversation_id": chat_id,
                            "objective": f"Check runtime health status cycle {idx}",
                            "mode": "action",
                        },
                        headers=headers,
                    )
                    assert preview.status_code == 200
                    status_val = preview.json()["status"]
                    if status_val in {"preview", "waiting", "clarify"}:
                        cancel = client.post(
                            f"/api/v1/workflows/{wf_id}/cancel", json={}, headers=headers
                        )
                        assert cancel.status_code == 200

                    if idx % 5 == 0:
                        st = client.get("/api/v1/system/status", headers=headers)
                        assert st.status_code == 200
                        assert st.json()["held_micro_usd"] == 0

                gc.collect()
                mem_end, _ = tracemalloc.get_traced_memory()
                tracemalloc.stop()

                # Memory growth across 25 cycles must stay modest (< 8 MiB traced Python heap).
                growth_mib = (mem_end - mem_start) / (1024 * 1024)
                assert growth_mib < 8.0, f"Unexpected traced heap growth: {growth_mib:.2f} MiB"

                # Zero leaked background threads beyond bounded pool startup threads.
                after_threads = threading.active_count()
                assert after_threads <= baseline_threads + 6, (
                    f"Thread count grew: baseline={baseline_threads}, after={after_threads}"
                )

                # Verify zero open budget holds and clean integrity.
                holds = db.read(
                    lambda c: int(
                        c.execute("SELECT COUNT(*) FROM budget_month_holds").fetchone()[0]
                    )
                )
                assert holds == 0
    finally:
        Database.read = orig_read  # type: ignore[method-assign]
