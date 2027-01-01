"""Offline owner account acceptance."""

from pathlib import Path

import pytest
import test_browser_chat as chromium
from test_http_chat import BROWSER, _code, client  # noqa: F401
from test_sqlite_storage import protected  # noqa: F401

from ai_assistant.api.accounts import Vault
from ai_assistant.api.errors import PublicError

ROOT = "/api/v1/account/"
PASSWORD = "fixture passphrase for owner"


def test_restart(protected: Path):  # noqa: F811
    path = protected / "fixture.db"
    now = 0
    vault = Vault(path, lambda: now)
    try:
        vault.replace(PASSWORD, "enroll")
        token, _ = vault.issue("binding", True)
        device = vault.authenticate(token, "binding", True)
        normal, _ = vault.issue("other", False)
        for step in (25000, 50000, 75000):
            now = step
            vault.authenticate(normal, "other", False)
        now = 86400
        with pytest.raises(PublicError):
            vault.authenticate(normal, "other", True)
    finally:
        vault.close()
    reopened = Vault(path, lambda: now)
    try:
        reopened.verify(PASSWORD)
        assert reopened.authenticate(token, "binding", True) == device
        reopened.revoke(device)
        assert not reopened.active(device)
    finally:
        reopened.close()
    assert not path.exists()


def test_account(client):  # noqa: F811
    http, clock = client
    # httpx sends Secure cookies over HTTPS; Chromium tests actual HTTP loopback.
    http.base_url = "https://127.0.0.1:8000"

    def post(action, headers=BROWSER, **body):
        return http.post(ROOT + action, headers=headers, json=body)

    def session(response):
        assert response.status_code == 200
        return {**BROWSER, "X-Studio-CSRF": response.json()["csrf"]}

    def devices(headers):
        return http.get(ROOT + "devices", headers=headers)

    code = _code(http)
    assert (
        post(
            "enroll", {**BROWSER, "Origin": "http://localhost:4200"}, password=PASSWORD, code=code
        ).status_code
        == 403
    )
    first = session(post("enroll", password=PASSWORD, code=code))
    assert devices(BROWSER).status_code == 401
    assert devices(first).status_code == 200
    assert post("activity", first).status_code == 200
    assert post("revoke", {**first, "Sec-Fetch-Site": "same-site"}, device=None).status_code == 403
    assert post("revoke", BROWSER, device=None).status_code == 401
    assert post("enroll", password=PASSWORD, code=_code(http)).status_code == 403
    assert post("password", first, current="incorrect", password=PASSWORD).status_code == 403
    clock.seconds += 301
    assert post("recover", password=PASSWORD, code=code).status_code == 401
    for _ in range(5):
        assert post("login", password=PASSWORD + "x").status_code == 401
    assert post("login", password=PASSWORD).status_code == 429
    clock.seconds += 301
    second = session(post("login", password=PASSWORD, remember=True))
    assert devices(first).status_code == 401
    entries = devices(second).json()
    assert len(entries) == 2
    assert post("revoke", second, device=entries[-1]["id"]).status_code == 200
    assert len(devices(second).json()) == 1
    clock.seconds += 604800
    assert devices(second).status_code == 401
    third = session(post("login", password=PASSWORD))
    clock.seconds += 28800
    assert devices(third).status_code == 401
    fourth = session(post("recover", password=PASSWORD + "new", code=_code(http)))
    assert post("password", fourth, current=PASSWORD + "new", password=PASSWORD).status_code == 200
    assert devices(fourth).status_code == 401
    last = session(post("login", password=PASSWORD))
    assert post("revoke", last, device=None).status_code == 200
    assert devices(last).status_code == 401
    signed = session(post("login", password=PASSWORD))
    assert http.post("/api/v1/auth/session/revoke", headers=signed, json={}).status_code == 204
    assert devices(signed).status_code == 401


def test_studio_chromium(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = Path("frontend/dist/ai-assistant/browser").resolve()
    script = chromium._ISOLATED_SERVE.replace('"legacy"', '"angular"').replace(
        "bind = listener._bind_listener",
        f"""
from ai_assistant.api import app
original=app.create_app
def studio(*args, **kwargs):
    kwargs["angular_dist_dir"]=Path({str(dist)!r})
    return original(*args, **kwargs)
app.create_app=studio
bind = listener._bind_listener""",
    )
    monkeypatch.setattr(chromium, "_ISOLATED_SERVE", script)
    with chromium._browser_fixture(tmp_path) as (browser, code, _):

        def wait(selector):
            chromium._wait(
                lambda: browser.evaluate(f"!!document.querySelector('{selector}')") or None,
                selector,
            )

        def fill(selector, value):
            wait(selector)
            browser.evaluate(f"document.querySelector('{selector}').focus(); true")
            browser.insert_text(value)

        def click(selector):
            wait(selector)
            browser.evaluate(f"document.querySelector('{selector}').click(); true")

        out = '[aria-label="Sign out"]'
        browser.command("Page.navigate", url=chromium.BASE)
        wait("#owner-password")
        browser.evaluate(
            "[...document.querySelectorAll('button')]"
            ".find(b=>b.textContent.includes('Create owner')).click();true"
        )
        fill("#ai-pairing-code", code)
        fill("#owner-password", PASSWORD)
        click("[name=remember]")
        click("#ai-pair-submit")
        wait(out)
        browser.command("Page.navigate", url=chromium.BASE + "/settings")
        wait("ai-account")
        click(out)
        fill("#owner-password", PASSWORD)
        click("#ai-pair-submit")
        wait(out)
        assert not browser.evaluate("document.cookie.includes('__Host-studio')")
        click(out)
        wait("#owner-password")
