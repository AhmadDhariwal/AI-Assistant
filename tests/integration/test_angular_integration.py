"""Focused integration tests for Angular static serving and P3-UI-02 backend contracts."""

from __future__ import annotations

from base64 import urlsafe_b64encode
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_assistant.api.app import create_app
from ai_assistant.api.transport import ANGULAR_SPA_ROUTES
from ai_assistant.config import Settings
from ai_assistant.storage.database import Database

BASE = "http://127.0.0.1:8000"
TOKEN = urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
NATIVE = {"Authorization": "Bearer " + TOKEN}


def _make_dist(root: Path, *, complete: bool = True) -> Path:
    dist = root / "browser"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "main-ABCDEF12.js").write_text("console.log('angular');", encoding="utf-8")
    if complete:
        (dist / "styles-12345678.css").write_text("body { margin: 0; }", encoding="utf-8")
    (dist / "favicon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', "utf-8")
    fonts_dir = dist / "fonts"
    fonts_dir.mkdir(exist_ok=True)
    (fonts_dir / "manrope-latin.woff2").write_bytes(b"wOF2fakefont")
    (dist / "index.html").write_text(
        '<!doctype html><html lang="en"><head>'
        '<link rel="icon" type="image/svg+xml" href="favicon.svg">'
        '<link rel="stylesheet" href="styles-12345678.css">'
        "</head><body><app-root></app-root>"
        '<script type="module" src="main-ABCDEF12.js"></script></body></html>',
        encoding="utf-8",
    )
    return dist


def _settings(*, ui_frontend: str | None = None) -> Settings:
    extra = {} if ui_frontend is None else {"ui_frontend": ui_frontend}
    return Settings(
        app_env="test",
        database_url="sqlite:///:memory:",
        default_model_provider="mock",
        local_api_token=TOKEN,  # type: ignore[arg-type]
        **extra,  # type: ignore[arg-type]
    )


def test_default_angular_explicit_legacy_and_fallback_when_dist_missing_or_incomplete(
    tmp_path: Path,
) -> None:
    # Default is angular: with valid dist it serves Angular without fallback
    dist = _make_dist(tmp_path / "default-ok", complete=True)
    with (
        Database.open() as db,
        TestClient(create_app(_settings(), db, angular_dist_dir=dist), base_url=BASE) as client,
    ):
        res = client.get("/")
        assert res.status_code == 200
        assert "<app-root></app-root>" in res.text
        assert res.headers["cache-control"] == "no-store"
        env = client.get("/api/v1/system/environment", headers=NATIVE)
        assert env.status_code == 200
        body = env.json()
        assert body["ui_frontend_configured"] == "angular"
        assert body["ui_frontend_active"] == "angular"
        assert body["angular_build_available"] is True
        assert body["angular_fallback_active"] is False

    # Explicit legacy rollback works even when valid Angular dist exists
    with (
        Database.open() as db,
        TestClient(
            create_app(_settings(ui_frontend="legacy"), db, angular_dist_dir=dist),
            base_url=BASE,
        ) as client,
    ):
        res = client.get("/")
        assert res.status_code == 200
        assert "pair-form" in res.text
        assert res.headers["cache-control"] == "no-store"
        assert client.get("/assets/chat.js").status_code == 200
        env = client.get("/api/v1/system/environment", headers=NATIVE)
        assert env.status_code == 200
        body = env.json()
        assert body["ui_frontend_configured"] == "legacy"
        assert body["ui_frontend_active"] == "legacy"
        assert body["angular_fallback_active"] is False

    # Default (angular) with missing build -> falls back safely to legacy
    with (
        Database.open() as db,
        TestClient(
            create_app(
                _settings(),
                db,
                angular_dist_dir=tmp_path / "missing",
            ),
            base_url=BASE,
        ) as client,
    ):
        res = client.get("/")
        assert res.status_code == 200
        assert "pair-form" in res.text
        env = client.get("/api/v1/system/environment", headers=NATIVE)
        assert env.status_code == 200
        body = env.json()
        assert body["ui_frontend_configured"] == "angular"
        assert body["ui_frontend_active"] == "legacy"
        assert body["angular_build_available"] is False
        assert body["angular_fallback_active"] is True

    # Default (angular) with incomplete build (missing referenced CSS) -> falls back to legacy
    incomplete = _make_dist(tmp_path / "incomplete", complete=False)
    with (
        Database.open() as db,
        TestClient(
            create_app(_settings(), db, angular_dist_dir=incomplete),
            base_url=BASE,
        ) as client,
    ):
        res = client.get("/")
        assert res.status_code == 200
        assert "pair-form" in res.text


def test_angular_static_serving_spa_routes_caching_csp_and_traversal_rejection(
    tmp_path: Path,
) -> None:
    dist = _make_dist(tmp_path / "ok", complete=True)
    with (
        Database.open() as db,
        TestClient(
            create_app(_settings(ui_frontend="angular"), db, angular_dist_dir=dist),
            base_url=BASE,
        ) as client,
    ):
        # Root and all explicit SPA routes return Angular index.html with strict CSP & no-store
        for route in ("/", *sorted(ANGULAR_SPA_ROUTES)):
            resp = client.get(route)
            assert resp.status_code == 200, route
            assert "<app-root></app-root>" in resp.text
            assert resp.headers["cache-control"] == "no-store"
            csp = resp.headers["content-security-policy"]
            assert "style-src 'self'" in csp
            assert "font-src 'self'" in csp
            assert "base-uri 'none'" in csp

        # Content-hashed JS/CSS get immutable cache and proper MIME types
        js = client.get("/main-ABCDEF12.js")
        assert js.status_code == 200
        assert "javascript" in js.headers["content-type"]
        assert js.headers["cache-control"] == "public, max-age=31536000, immutable"

        css = client.get("/styles-12345678.css")
        assert css.status_code == 200
        assert "text/css" in css.headers["content-type"]
        assert css.headers["cache-control"] == "public, max-age=31536000, immutable"

        # favicon.svg served with no-store
        fav = client.get("/favicon.svg")
        assert fav.status_code == 200
        assert "image/svg+xml" in fav.headers["content-type"]
        assert fav.headers["cache-control"] == "no-store"

        # Self-hosted .woff2 fonts served with immutable cache and proper MIME type
        font = client.get("/fonts/manrope-latin.woff2")
        assert font.status_code == 200
        assert "font/woff2" in font.headers["content-type"]
        assert font.headers["cache-control"] == "public, max-age=31536000, immutable"

        # Invalid or traversal font paths rejected
        for bad_font in ("/fonts/../secret.woff2", "/fonts/evil.js", "/fonts/UPPER.woff2"):
            bad_font_resp = client.get(bad_font, headers=NATIVE)
            assert bad_font_resp.status_code in {400, 404}, bad_font
            assert "<app-root>" not in bad_font_resp.text

        # Unknown /api/v1/* routes NEVER fall back to index.html
        missing_api = client.get("/api/v1/does-not-exist", headers=NATIVE)
        assert missing_api.status_code == 404
        assert "application/json" in missing_api.headers["content-type"]
        assert "<app-root>" not in missing_api.text

        # Traversal attempts rejected
        for bad in ("/../secret.js", "/%2e%2e/secret.js", "/sub/main-ABCDEF12.js"):
            bad_resp = client.get(bad, headers=NATIVE)
            assert bad_resp.status_code in {400, 404}, bad
            assert "<app-root>" not in bad_resp.text


def test_new_authenticated_contracts_auth_rename_coding_and_environment(tmp_path: Path) -> None:
    dist = _make_dist(tmp_path / "ok", complete=True)
    with (
        Database.open() as db,
        TestClient(
            create_app(_settings(ui_frontend="angular"), db, angular_dist_dir=dist),
            base_url=BASE,
        ) as client,
    ):
        # All 5 new endpoints require authentication
        conv_id = uuid4()
        assert (
            client.patch(
                f"/api/v1/conversations/{conv_id}", json={"title": "x", "expected_revision": 1}
            ).status_code
            == 401
        )
        assert client.get("/api/v1/coding/agents").status_code == 401
        assert (
            client.post(
                "/api/v1/coding/prepare",
                json={"agent_id": "codex", "goal": "x", "target_paths": ["a.py"]},
            ).status_code
            == 401
        )
        assert client.get("/api/v1/coding/proposals").status_code == 401
        assert client.get("/api/v1/system/environment").status_code == 401

        # Conversation rename happy path + validation + stale revision + not found
        created = client.post("/api/v1/conversations", headers=NATIVE, json={"title": "Initial"})
        assert created.status_code == 201
        chat = created.json()
        renamed = client.patch(
            f"/api/v1/conversations/{chat['id']}",
            headers=NATIVE,
            json={"title": "  Renamed Title  ", "expected_revision": chat["revision"]},
        )
        assert renamed.status_code == 200
        updated = renamed.json()
        assert updated["title"] == "Renamed Title"
        assert updated["revision"] == chat["revision"] + 1

        # Blank title rejected
        blank = client.patch(
            f"/api/v1/conversations/{chat['id']}",
            headers=NATIVE,
            json={"title": "   ", "expected_revision": updated["revision"]},
        )
        assert blank.status_code == 422

        # Stale revision rejected
        stale = client.patch(
            f"/api/v1/conversations/{chat['id']}",
            headers=NATIVE,
            json={"title": "Stale", "expected_revision": chat["revision"]},
        )
        assert stale.status_code == 409

        # Unknown conversation rejected
        not_found = client.patch(
            f"/api/v1/conversations/{uuid4()}",
            headers=NATIVE,
            json={"title": "Missing", "expected_revision": 1},
        )
        assert not_found.status_code == 404

        # Coding agents discovery always returns execution_permitted=False
        agents = client.get("/api/v1/coding/agents", headers=NATIVE)
        assert agents.status_code == 200
        agents_body = agents.json()
        assert agents_body["real_execution_permitted"] is False
        assert any(a["agent_id"] == "codex" for a in agents_body["agents"])
        assert all(a["execution_permitted"] is False for a in agents_body["agents"])
        stages = agents_body["workflow_stages"]
        assert [s["stage_id"] for s in stages] == [
            "user_request",
            "task_proposal",
            "owner_approval",
            "isolated_execution",
            "independent_verification",
            "diff_review",
            "explicit_application",
        ]
        stage_map = {s["stage_id"]: s["status"] for s in stages}
        assert stage_map["isolated_execution"] == "blocked"

        # Coding prepare dry-run returns truthful blocked response & budget preview
        prep = client.post(
            "/api/v1/coding/prepare",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "goal": "Fix rounding bug in pricing_calc.py",
                "target_paths": ["pricing_calc.py"],
                "verification_profile": "unittest",
                "requested_spend_cap_micro_usd": 50_000,
            },
        )
        assert prep.status_code == 200
        prep_body = prep.json()
        assert prep_body["execution_permitted"] is False
        assert prep_body["status"] == "blocked"
        ps = prep_body["policy_summary"]
        assert ps["max_requests"] == 3  # Owner-approved run limit (was 4 before P3-06).
        assert ps["max_input_tokens"] == 24576
        assert ps["max_output_tokens"] == 1024
        assert ps["max_admitted_input_tokens"] == 30_000
        assert ps["max_actual_input_tokens"] == 20_000
        assert ps["max_total_output_tokens"] == 1_000
        assert ps["timeout_seconds"] == 60
        assert ps["allow_retries"] is False
        assert ps["allow_fallback"] is False
        assert prep_body["budget_preview"]["operational_ceiling_micro_usd"] == 27_000_000
        assert prep_body["budget_preview"]["safety_reserve_micro_usd"] == 3_000_000
        assert len(prep_body["workflow_stages"]) == 7

        # Traversal & .env target paths rejected
        for bad_path in ("../secret.py", ".env", "C:/Windows/win.ini", ".git/config"):
            bad_prep = client.post(
                "/api/v1/coding/prepare",
                headers=NATIVE,
                json={"agent_id": "codex", "goal": "Edit", "target_paths": [bad_path]},
            )
            assert bad_prep.status_code == 422, bad_path

        # Credential in goal rejected
        cred_prep = client.post(
            "/api/v1/coding/prepare",
            headers=NATIVE,
            json={
                "agent_id": "codex",
                "goal": "Use key sk-" + "a" * 48,
                "target_paths": ["app.py"],
            },
        )
        assert cred_prep.status_code == 422

        # Proposals truthfully empty and blocked
        props = client.get("/api/v1/coding/proposals", headers=NATIVE)
        assert props.status_code == 200
        assert props.json()["real_execution_permitted"] is False
        assert props.json()["proposals"] == []

        # Environment info reports live frontend status & hardware recommendation
        env = client.get("/api/v1/system/environment", headers=NATIVE)
        assert env.status_code == 200
        env_body = env.json()
        assert env_body["ui_frontend_configured"] == "angular"
        assert env_body["ui_frontend_active"] == "angular"
        assert env_body["angular_build_available"] is True
        assert env_body["recommendation"]["commissioning_required"] is True
        assert env_body["hardware"]["cpu_logical_cores"] >= 1
