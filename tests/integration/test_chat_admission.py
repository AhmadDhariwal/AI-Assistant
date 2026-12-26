"""Focused real API contracts for non-authorizing review and exact consent binding."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_direct_chat_app import BASE, _pair_session
from test_live_browser_chat import _ChunkStream, _live_settings, _openai_sse_chunks

from ai_assistant.api.app import create_app
from ai_assistant.llm.profiles import get_live_chat_profile
from ai_assistant.storage.database import Database

PROFILE = "deepseek-flash-nonthinking-2026-12"


def test_review_does_not_authorize_and_digest_binds_content(tmp_path: Path):
    settings = _live_settings(unified_chat=True).model_copy(
        update={"deepseek_api_key": SecretStr("sk-synthetic-review-fixture-0123456789")}
    )
    (tmp_path / "data").mkdir()
    settings = settings.model_copy(update={"database_url": "sqlite:///./data/test.db"})
    requests = []

    async def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_ChunkStream(_openai_sse_chunks(["Synthetic answer."], model="deepseek-flash")),
        )

    with Database.for_settings(settings, project_root=tmp_path) as db:
        with TestClient(
            create_app(settings, db, live_transports={"deepseek": httpx.MockTransport(respond)}),
            base_url=BASE,
        ) as c:
            h = _pair_session(c)
            path = (
                "/api/v1/conversations/"
                + c.post("/api/v1/conversations", json={}, headers=h).json()["id"]
            )
            body = {
                "profile_key": PROFILE,
                "text": "hello",
                "expected_revision": 1,
                "include_history": True,
            }
            r = c.post(path + "/consent/review", json=body, headers=h)
            assert r.status_code == 200, r.text
            review = r.json()
            assert review["messages"] == [{"role": "user", "text": "hello"}]
            assert "consent_id" not in review
            profile = get_live_chat_profile(PROFILE, datetime.now(UTC))
            bound = profile.pricing.tariff.bound(2048, 512)
            assert review["max_reservation_micro_usd"] == bound
            status = c.get("/api/v1/system/status", headers=h).json()
            assert (
                next(p for p in status["live_chat_profiles"] if p["profile_key"] == PROFILE)[
                    "max_reservation_micro_usd"
                ]
                == bound
            )
            no = c.post(
                path + "/messages",
                json={"text": "hello", "expected_revision": 1, "provider_profile": PROFILE},
                headers={**h, "Idempotency-Key": str(uuid4())},
            )
            assert no.status_code == 403 and not requests
            for patch in (
                {"text": "edited"},
                {"include_history": False},
                {"profile_key": "openai-gpt-5-mini-2025-08"},
            ):
                # Use a known available destination for the model substitution check.
                if "profile_key" in patch:
                    patch["profile_key"] = next(
                        p["profile_key"]
                        for p in status["live_chat_profiles"]
                        if p["provider"] == "openai"
                    )
                bad = c.post(
                    path + "/consent",
                    json={
                        **body,
                        **patch,
                        "confirmed": True,
                        "review_digest": review["context_digest"],
                    },
                    headers=h,
                )
                assert bad.status_code == 409, bad.text
            grant = c.post(
                path + "/consent",
                json={**body, "confirmed": True, "review_digest": review["context_digest"]},
                headers=h,
            )
            assert grant.status_code == 201, grant.text
            g = grant.json()
            key = str(uuid4())
            payload = {
                "text": "hello",
                "expected_revision": 1,
                "provider_profile": PROFILE,
                "consent_id": g["consent_id"],
                "consent_digest": g["context_digest"],
            }
            turn = c.post(path + "/messages", json=payload, headers={**h, "Idempotency-Key": key})
            assert turn.status_code == 202, turn.text
            assert "completed" in c.get(turn.json()["events_path"], headers=h).text
            assert len(requests) == 1
            replay = c.post(path + "/messages", json=payload, headers={**h, "Idempotency-Key": key})
            assert replay.status_code == 200 and len(requests) == 1
            rev = c.get(path, headers=h).json()["revision"]
            for include, count in ((True, 3), (False, 1)):
                next_review = c.post(
                    path + "/consent/review",
                    json={
                        **body,
                        "text": "follow up",
                        "expected_revision": rev,
                        "include_history": include,
                    },
                    headers=h,
                )
                assert next_review.status_code == 200, next_review.text
                assert len(next_review.json()["messages"]) == count
            assert len(requests) == 1
