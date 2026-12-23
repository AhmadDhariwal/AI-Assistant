"""Opt-in production Angular chat admission acceptance with fake provider HTTP only."""

import asyncio
import json
import time
from pathlib import Path

import pytest
import test_browser_chat as chromium
from test_sqlite_storage import protected  # noqa: F401
from test_studio_account import PASSWORD
from test_studio_workflows import Page


def install(dist, mode):
    import httpx
    from pydantic import SecretStr
    from test_live_browser_chat import _ChunkStream, _gemini_sse_chunks, _openai_sse_chunks

    from ai_assistant.api import app
    from ai_assistant.config import HybridProfile

    async def deny_network(*args, **kwargs):
        raise AssertionError("Uninjected network forbidden")

    httpx.AsyncHTTPTransport.handle_async_request = deny_network
    from ai_assistant.api.services import Services

    profiles = Services.live_chat_profiles

    def available(self):
        items = profiles(self)
        return (
            [p for p in items if p.provider != "deepseek"]
            if Path("unavailable").exists()
            else items
        )

    Services.live_chat_profiles = available
    record = Services._record_turn_error

    def record_error(self, identifier, status):
        Path("turn-error").write_text(status)
        return record(self, identifier, status)

    Services._record_turn_error = record_error
    original = app.create_app

    def create(settings, database, **kwargs):
        if mode != "mock":
            settings = settings.model_copy(
                update=dict(
                    default_model_provider="",
                    default_model_name="",
                    enable_live_chat=True,
                    enable_unified_chat=mode == "hybrid",
                    cloud_test_profile=None,
                    deepseek_api_key=SecretStr("sk-synthetic-provider-fixture-0123456789"),
                    openai_api_key=SecretStr("sk-synthetic-openai-fixture-0123456789"),
                    gemini_api_key=SecretStr("synthetic-gemini-fixture-0123456789"),
                )
            )
        if mode == "hybrid":
            settings = settings.model_copy(
                update={
                    "enable_live_chat": False,
                    "hybrid_profile": HybridProfile(
                        architecture="central-isolated-workers-v1",
                        providers=("direct", "deepseek", "openai", "gemini"),
                    ),
                }
            )
            from test_direct_chat_app import _FakeDirectBridge

            kwargs["direct_runtime"] = _FakeDirectBridge()

        async def reply(request):
            count = Path("provider-count")
            # Append-only, so a concurrent reader never observes a truncated counter.
            with count.open("ab") as stream:
                stream.write(b".")
            number = str(count.stat().st_size)
            body = json.loads(request.content)
            slow = "slow synthetic" in str(body.get("messages", [{}])[-1]).lower()
            parts = ["Synthetic "] * 100 if slow else ["Synthetic hello."]
            chunks = (
                _gemini_sse_chunks(parts)
                if "google" in request.url.host
                else _openai_sse_chunks(parts, model=body.get("model", "fixture"))
            )

            class Slow(httpx.AsyncByteStream):
                async def __aiter__(self):
                    for frame in chunks:
                        await asyncio.sleep(0.06)
                        yield frame

            return httpx.Response(
                200,
                headers={
                    "content-type": "text/event-stream",
                    "x-request-id": "fixture-" + number,
                    "x-goog-request-id": "fixture-" + number,
                },
                stream=Slow() if slow else _ChunkStream(chunks),
            )

        kwargs.update(
            angular_dist_dir=dist,
            auth_clock=lambda: time.time() + (10 * 86400 if Path("expire").exists() else 0),
            live_transports={
                p: httpx.MockTransport(reply) for p in ("deepseek", "openai", "gemini")
            },
        )
        return original(settings, database, **kwargs)

    app.create_app = create


def script(mode):
    dist = Path("frontend/dist/ai-assistant/browser").resolve()
    return chromium._ISOLATED_SERVE.replace(
        '"legacy"',
        '"angular", "--project-root", str(Path.cwd()), "--database-url", "sqlite:///./data/chat.db"',
    ).replace(
        "bind = listener._bind_listener",
        f"sys.path.insert(0,{str(Path(__file__).resolve().parent)!r})\n"
        "from test_chat_admission_browser import install\n"
        f"install(Path({str(dist)!r}), {mode!r})\nbind = listener._bind_listener",
    )


@pytest.mark.parametrize("mode", ["cloud", "hybrid", "mock"])
def test_submission(protected, monkeypatch, mode):  # noqa: F811
    root = protected
    (root / "data").mkdir()
    monkeypatch.setattr(chromium, "_ISOLATED_SERVE", script(mode))
    original_process = chromium.FixtureProcess

    def process(args, **kwargs):
        if "from ai_assistant.api import listener" in str(args):
            kwargs["stderr"] = root / "listener-error.log"
        return original_process(args, **kwargs)

    monkeypatch.setattr(chromium, "FixtureProcess", process)
    wait = chromium._wait

    def paced(operation, label, *, timeout=15):
        if label in {"isolated listener port", "fixture listener"}:
            timeout = 90
        return wait(operation, label, timeout=timeout)

    monkeypatch.setattr(chromium, "_wait", paced)
    with chromium._browser_fixture(root) as (browser, code, _):
        p = Page(browser)
        p.navigate("/chat")
        p.selector("#owner-password")
        browser.evaluate(
            "[...document.querySelectorAll('button')]"
            ".find(b=>b.textContent.includes('Create owner')).click()"
        )
        p.fill("#ai-pairing-code", code)
        p.fill("#owner-password", PASSWORD)
        p.click("#ai-pair-submit")
        p.selector("#ai-composer-input")

        def select(selector, value):
            p.selector(selector + ":not(:disabled)")
            browser.evaluate(
                f"(()=>{{const e=document.querySelector({json.dumps(selector)});"
                f"e.value={json.dumps(value)};e.dispatchEvent(new Event('change'));}})()"
            )

        def count():
            path = root / "provider-count"
            return path.stat().st_size if path.exists() else 0

        def confirm():
            p.selector("[role=alertdialog]")
            p.text("[role=alertdialog]", "Maximum reservation")
            browser.evaluate(
                "[...document.querySelectorAll('[role=alertdialog] footer button')]"
                ".find(b=>b.textContent.includes('Confirm')).click()"
            )

        def ready():
            p.selector("#ai-mode-select:not(:disabled)")

        if mode != "mock":
            select("#ai-model-select", "deepseek-flash-nonthinking-2026-12")
        for chatmode in ("auto", "conversation", "action"):
            select("#ai-mode-select", chatmode)
            p.fill("#ai-composer-input", "hello")
            before = count()
            assistant_count = browser.evaluate(
                "document.querySelectorAll('.ai-chat__msg--assistant').length"
            )
            p.click("#ai-send-btn")
            if mode != "mock":
                p.selector("[role=alertdialog]")
                assert count() == before
                # Dialog blocks repeated submits without issuing authorization.
                browser.evaluate("document.querySelector('#ai-send-btn')?.click()")
                confirm()
                try:
                    chromium._wait(
                        lambda before=before: count() == before + 1 or None, "one provider request"
                    )
                finally:
                    print(
                        mode,
                        chatmode,
                        browser.evaluate(
                            "({sendDisabled:document.querySelector('#ai-send-btn')?.disabled,"
                            "reviewOpen:!!document.querySelector('[role=alertdialog]')})"
                        ),
                    )
                    if (root / "turn-error").exists():
                        print("sanitized gateway status", (root / "turn-error").read_text())

            ready()
            p.wait(
                "document.querySelectorAll('.ai-chat__msg--assistant').length === "
                f"{assistant_count + 1}",
                "saved reply",
            )
            print(mode, chatmode, "completed provider delta", count() - before)
            p.text("ai-chat", "Synthetic" if mode != "mock" else "hello")
            assert (
                not (root / "provider-count").exists() if mode == "mock" else count() == before + 1
            )

        if mode != "mock":
            # Reject and preserve draft, then edit and review again.
            p.fill("#ai-composer-input", "a greeting to review")
            before = count()
            p.click("#ai-send-btn")
            p.selector("[role=alertdialog]")
            browser.evaluate(
                "[...document.querySelectorAll('[role=alertdialog] footer button')]"
                ".find(b=>b.textContent.includes('Cancel')).click()"
            )
            ready()
            assert count() == before
            assert (
                browser.evaluate("document.querySelector('#ai-composer-input').value")
                == "a greeting to review"
            )
            for provider in ("openai", "gemini"):
                key = browser.evaluate(
                    "[...document.querySelector('#ai-model-select').options]"
                    f".find(o=>o.value.startsWith({json.dumps(provider)})).value"
                )
                select("#ai-model-select", key)
                select("#ai-mode-select", "conversation")
                p.fill("#ai-composer-input", "edited hello")
                if provider == "gemini":
                    browser.evaluate("document.querySelector('#ai-include-history').click()")
                p.click("#ai-send-btn")
                p.selector("[role=alertdialog]")
                p.text("[role=alertdialog]", provider)
                if provider == "gemini":
                    p.text("[role=alertdialog]", "This message only")
                    assert (
                        browser.evaluate(
                            "document.querySelectorAll('[role=alertdialog] details strong').length"
                        )
                        == 1
                    )
                confirm()
                ready()
                assert count() == before + 1
                before = count()

        if mode == "cloud":
            select("#ai-model-select", "deepseek-flash-nonthinking-2026-12")
            select("#ai-mode-select", "conversation")
            p.fill("#ai-composer-input", "slow synthetic response")
            before = count()
            p.click("#ai-send-btn")
            confirm()
            p.text("ai-chat", "Synthetic Synthetic")
            p.click("#ai-stop-generation")
            p.text("ai-chat", "interrupted")
            ready()
            assert count() == before + 1
            p.fill("#ai-composer-input", "hello after stop")
            p.click("#ai-send-btn")
            confirm()
            ready()
            assert count() == before + 2

        if mode != "mock":
            for width in (390, 768):
                browser.command(
                    "Emulation.setDeviceMetricsOverride",
                    width=width,
                    height=850,
                    deviceScaleFactor=1,
                    mobile=True,
                )
                p.fill("#ai-composer-input", "responsive review")
                p.click("#ai-send-btn")
                p.selector("[role=alertdialog]")
                assert browser.evaluate("""(() => {
                    const e=document.querySelector('[role=alertdialog]').getBoundingClientRect();
                    const footer=document.querySelector('[role=alertdialog] footer');
                    const b=footer.getBoundingClientRect();
                    return e.left>=0 && e.right<=innerWidth && b.bottom<=innerHeight;
                })()""")
                browser.evaluate(
                    "[...document.querySelectorAll('[role=alertdialog] footer button')]"
                    ".find(b=>b.textContent.includes('Cancel')).click()"
                )
                ready()
            browser.command("Emulation.clearDeviceMetricsOverride")

        # Health workflow needs explicit plan start but never cloud review.
        select("#ai-mode-select", "action")
        p.fill("#ai-composer-input", "Check system health.")
        before = count()
        p.click("#ai-send-btn")
        p.text("#ai-plan", "Check system health.")
        assert not browser.evaluate("Boolean(document.querySelector('[role=alertdialog]'))")
        p.click("#ai-plan-start")
        p.text("#ai-plan-state", "completed")
        assert count() == before
        # Mobile/tablet layout still exposes the review controls.
        for width in (390, 768):
            browser.command(
                "Emulation.setDeviceMetricsOverride",
                width=width,
                height=850,
                deviceScaleFactor=1,
                mobile=True,
            )
            assert browser.evaluate("document.documentElement.scrollWidth<=innerWidth")
        browser.command("Emulation.clearDeviceMetricsOverride")
        if mode != "mock":
            before = count()
            (root / "unavailable").write_text("unavailable synthetic provider")
            select("#ai-mode-select", "conversation")
            select("#ai-model-select", "deepseek-flash-nonthinking-2026-12")
            p.fill("#ai-composer-input", "hello unavailable")
            p.click("#ai-send-btn")
            p.text("body", "Selected model unavailable")
            ready()
            assert count() == before

        # Emergency Stop stays latched and admits no provider request.
        p.click('[aria-label="Emergency Stop"]')
        p.selector("#ai-stop-banner")
        assert count() == before
        assert browser.evaluate("document.querySelector('#ai-send-btn')?.disabled ?? true")
        (root / "expire").write_text("expire synthetic session")
        p.navigate("/chat")
        p.selector("#owner-password")
        assert count() == before
        print(mode, "health, consent cancel, modes, models, expiry and stop verified")
