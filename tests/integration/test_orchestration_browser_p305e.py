"""Opt-in Chromium acceptance for coordinated workflows on the production Angular bundle.

Provider, search and coding-agent output is synthetic. FastAPI, storage, consent, budget,
approvals, workspace retrieval, patch application and rollback are the real implementations.
"""

import base64
import json
import os
import time
from pathlib import Path

import pytest
import test_browser_chat as chromium
import test_coding_workflow_p304c as pricing
from orchestration_fixture import AUTH_DOC, COMBINED, FIXED, PRICING, proposed
from test_sqlite_storage import protected  # noqa: F401
from test_studio_account import PASSWORD
from test_studio_workflows import Page

PROFILE = "deepseek-flash-nonthinking-2026-12"
FIX = "Inspect my project's pricing discount, propose a fix."


def install(dist: str, mode: str) -> None:
    """Runs only inside the isolated server process."""
    import httpx
    from pydantic import SecretStr
    from test_live_browser_chat import _ChunkStream, _openai_sse_chunks
    from test_research_synthesis import _openai_json_response
    from test_studio_workflows import _install_fixture

    from ai_assistant.api import app

    async def deny_network(*args, **kwargs):
        raise AssertionError("Uninjected network forbidden")

    httpx.AsyncHTTPTransport.handle_async_request = deny_network
    _install_fixture(Path(dist))
    original = app.create_app

    async def reply(request):
        body = json.loads(request.content)
        with Path("provider-requests").open("a", encoding="utf-8") as log:
            log.write(json.dumps(body["messages"]) + "\n")
        # The ledger rejects a repeated provider request identifier.
        unique = f"fixture-{len(Path('provider-requests').read_text().splitlines())}"
        if not body.get("stream"):
            answer = _openai_json_response(
                "PEP 695 adds concise type parameters [src-1].", model="deepseek-flash"
            )
            answer.headers["x-request-id"] = unique
            return answer
        planning = "[Workflow planning request]" in str(body["messages"][-1])
        text = Path("plan-reply").read_text(encoding="utf-8") if planning else "Synthetic hello."
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": unique},
            stream=_ChunkStream(_openai_sse_chunks([text], model="deepseek-flash")),
        )

    def create(settings, database, **kwargs):
        if mode == "cloud":
            settings = settings.model_copy(
                update=dict(
                    default_model_provider="",
                    default_model_name="",
                    enable_live_chat=True,
                    cloud_test_profile=None,
                    deepseek_api_key=SecretStr("sk-synthetic-provider-fixture-0123456789"),
                )
            )
            kwargs["live_transports"] = {"deepseek": httpx.MockTransport(reply)}
        return original(settings, database, **kwargs)

    app.create_app = create


def script(mode: str) -> str:
    dist = Path("frontend/dist/ai-assistant/browser").resolve()
    assert (dist / "index.html").is_file()
    return chromium._ISOLATED_SERVE.replace(
        '"legacy"',
        '"angular", "--project-root", str(Path.cwd()), "--database-url", "sqlite:///./data/studio.db"',
    ).replace(
        "bind = listener._bind_listener",
        f"sys.path.insert(0,{str(Path(__file__).resolve().parent)!r})\n"
        "from test_orchestration_browser_p305e import install\n"
        f"install({str(dist)!r}, {mode!r})\nbind = listener._bind_listener",
    )


class Watched(chromium.Browser):
    """Keeps CSP, console and exception events that the plain helper discards."""

    problems: list[str] = []

    def command(self, method, **params):
        self.sequence += 1
        self.connection.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        while True:
            message = json.loads(self.connection.recv(timeout=10))
            if message.get("id") == self.sequence:
                assert "error" not in message, (method, message)
                return dict(message["result"])
            event, data = message.get("method"), message.get("params", {})
            if event == "Runtime.exceptionThrown":
                self.problems.append(json.dumps(data)[:600])
            elif event == "Runtime.consoleAPICalled" and data["type"] == "error":
                self.problems.append(json.dumps(data["args"])[:600])
            elif event == "Log.entryAdded" and data["entry"]["level"] == "error":
                entry = data["entry"]
                self.problems.append(f"{entry['source']}: {entry['text']} {entry.get('url', '')}")


class Owner(Page):
    def __init__(self, browser, root: Path):
        super().__init__(browser)
        self.root = root
        browser.command("Log.enable")
        browser.command("Runtime.enable")

    def sign_up(self, code: str) -> None:
        self.navigate("/chat")
        self.selector("#owner-password")
        self.press("Create owner")
        self.fill("#ai-pairing-code", code)
        self.fill("#owner-password", PASSWORD)
        self.click("[name=remember]")
        self.click("#ai-pair-submit")
        self.selector("#ai-composer-input")

    def press(self, text: str, scope: str = "document") -> None:
        find = (
            f"[...{scope}.querySelectorAll('button')]"
            f".find(b=>b.textContent.includes({json.dumps(text)}) && !b.disabled)"
        )
        self.wait(f"!!{find}", text)
        self.browser.evaluate(f"{find}.click();true")

    def confirm(self, *texts: str) -> None:
        self.selector("[role=alertdialog]")
        for text in texts:
            self.text("[role=alertdialog]", text)
        self.press("Confirm", "document.querySelector('[role=alertdialog]')")

    def choose(self, selector: str, value: str) -> None:
        self.wait(
            f"[...(document.querySelector('{selector}:not(:disabled)')?.options ?? [])]"
            f".some(o=>o.value==={json.dumps(value)} && !o.disabled)",
            selector + "=" + value,
        )
        self.browser.evaluate(
            f"(()=>{{const e=document.querySelector('{selector}');e.value={json.dumps(value)};"
            "e.dispatchEvent(new Event('change'));})()"
        )

    def sent(self) -> list[list[dict]]:
        log = self.root / "provider-requests"
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    def ask(self, text: str) -> None:
        self.fill("#ai-composer-input", text)
        self.click("#ai-send-btn")
        self.wait("document.querySelector('#ai-composer-input').value===''", "request accepted")

    def replies(self) -> int:
        return self.browser.evaluate("document.querySelectorAll('.ai-chat__msg--assistant').length")

    def state(self, value: str) -> None:
        self.wait(f"document.querySelector('#ai-plan-state')?.textContent==='{value}'", value)

    def steps(self) -> list[str]:
        return self.browser.evaluate(
            "[...document.querySelectorAll('.ai-plan-list > li')]"
            ".map(li=>[...li.querySelector('div').children].map(e=>e.textContent).join(': '))"
        )

    def responsive(self, name: str) -> None:
        for width in (390, 768, 1440):
            self.browser.command(
                "Emulation.setDeviceMetricsOverride",
                width=width,
                height=900,
                deviceScaleFactor=1,
                mobile=width < 1000,
            )
            assert self.browser.evaluate(
                "document.documentElement.scrollWidth<=innerWidth && "
                "document.documentElement.scrollHeight<=innerHeight+1"
            ), (name, width)
            outside = self.browser.evaluate(
                "[...document.querySelectorAll('#ai-plan button, #ai-plan input, #ai-plan select,"
                "#ai-plan textarea')].filter(e=>e.offsetParent).filter(e=>{"
                "const r=e.getBoundingClientRect();"
                "return r.left<0||r.right>innerWidth+1||r.width<8})"
                ".map(e=>e.id||e.textContent.trim())"
            )
            assert not outside, (name, width, outside)
            if folder := os.environ.get("P305E_SCREENSHOTS"):
                self.browser.evaluate(
                    "(document.querySelector('#ai-coding-active-task') ?? "
                    "document.querySelector('#ai-step-review, #ai-plan-editor') ?? "
                    "document.querySelector('#ai-plan')).scrollIntoView({block:'start'});true"
                )
                shot = self.browser.command("Page.captureScreenshot", format="jpeg", quality=55)
                Path(folder, f"{name}-{width}.jpg").write_bytes(base64.b64decode(shot["data"]))
        self.browser.command("Emulation.clearDeviceMetricsOverride")


@pytest.fixture
def studio(protected, monkeypatch):  # noqa: F811
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Requires installed Chrome and isolated Windows fixture")
    root = protected / "fixture"
    root.mkdir()
    pricing._make_demo_workspace(root)
    (root / "workspace/demo-pricing/authentication.md").write_text(AUTH_DOC, encoding="utf-8")
    monkeypatch.setattr(chromium, "Browser", Watched)
    monkeypatch.setattr(Watched, "problems", [])

    def boot(mode: str):
        monkeypatch.setattr(chromium, "_ISOLATED_SERVE", script(mode))
        (root / "fixture-port").unlink(missing_ok=True)
        (root / "chromium/DevToolsActivePort").unlink(missing_ok=True)
        return chromium._browser_fixture(root)

    return root, boot


def test_offline_conversation_health_and_workspace(studio):
    root, boot = studio
    with boot("mock") as (browser, code, _):
        page = Owner(browser, root)
        page.sign_up(code)
        page.ask("Hello there")
        page.wait("document.querySelectorAll('.ai-chat__msg--assistant').length===1", "reply")
        page.ask("And a second message")
        page.wait("document.querySelectorAll('.ai-chat__msg--assistant').length===2", "reply 2")
        page.choose("#ai-mode-select", "action")
        page.ask("Check system health.")
        page.click("#ai-plan-start")
        page.state("completed")
        page.choose("#ai-mode-select", "auto")
        page.ask("Find the authentication implementation in my workspace.")
        page.state("preview")
        page.click("#ai-plan-start")
        page.state("completed")
        page.text("#ai-plan", "authentication.md")
        page.text("#ai-plan", "1 verified source")
        page.responsive("workspace")
        assert page.sent() == []
    assert Watched.problems == []


def _reviewed_model_plan(page: Owner, reply: str, outcome: str) -> None:
    (page.root / "plan-reply").write_text(reply, encoding="utf-8")
    before = len(page.sent())
    page.choose("#ai-planner-select", PROFILE)
    page.click("#ai-planner-review")
    page.selector("[role=alertdialog]")
    assert len(page.sent()) == before
    page.confirm("Maximum reservation $0.001229", "It cannot start any step", COMBINED[:40])
    page.text("#ai-planning-state", outcome)
    page.wait("!document.querySelector('[role=alertdialog]')", "dialog closed")
    assert len(page.sent()) == before + 1


def test_connected_cloud_workflow(studio):
    root, boot = studio
    target = root / "workspace/demo-pricing" / PRICING
    original = target.read_bytes()
    with boot("cloud") as (browser, code, _):
        page = Owner(browser, root)
        page.sign_up(code)
        page.choose("#ai-model-select", PROFILE)
        # Conversation and Auto conversation, then a follow-up that carries history.
        for number, (mode, text) in enumerate(
            (("conversation", "hello"), ("auto", "hello again"), ("auto", "Shorter please")), 1
        ):
            page.choose("#ai-mode-select", mode)
            page.fill("#ai-composer-input", text)
            page.click("#ai-send-btn")
            page.confirm("Maximum reservation", text)
            page.wait(
                f"document.querySelectorAll('.ai-chat__msg--assistant').length==={number} && "
                "!document.querySelector('#ai-mode-select').disabled",
                "saved reply",
            )
            assert page.replies() == number and len(page.sent()) == number
        assert [m["content"] for m in page.sent()[-1] if m["role"] == "user"][0] == "hello"

        # A rejected model proposal keeps the deterministic plan. A valid one replaces it.
        page.ask(COMBINED)
        page.state("preview")
        first = page.steps()
        assert len(first) == 3
        _reviewed_model_plan(page, "Let me run the tests for you.", "rejected")
        assert page.steps() == first
        _reviewed_model_plan(
            page,
            proposed(
                ("retrieve", "pricing discount", ()),
                ("research", "PEP 695 type parameter syntax", ()),
                ("synthesize", "What does PEP 695 introduce?", (0, 1)),
                ("code", "Correct the discount divisor", (0, 1, 2)),
            ),
            "applied",
        )
        assert len(page.steps()) == 4
        page.text("ai-chat", "Raw plan proposal")
        page.text("#ai-plan-advice", "specialist agent")
        page.responsive("plan")
        page.click("#ai-plan-edit")
        page.fill("#ai-plan-step-2", "What syntax does PEP 695 introduce?")
        page.responsive("editor")
        page.click("#ai-plan-save")
        page.text("#ai-plan-reason", "Edited by owner")

        # Workspace, research, synthesis and coding without leaving the chat.
        requests = len(page.sent())
        page.click("#ai-plan-start")
        page.state("waiting")
        page.selector("#ai-step-query")
        page.click("#ai-step-approve")
        page.selector("#ai-step-question")
        page.text("#ai-step-review", "At most $0.001229")
        page.responsive("synthesis")
        assert len(page.sent()) == requests
        page.click("#ai-step-approve")
        page.selector("#ai-step-goal")
        assert len(page.sent()) == requests + 1
        assert "PEP 695 adds" in browser.evaluate("document.querySelector('#ai-step-goal').value")
        page.fill("#ai-step-paths", PRICING)
        page.responsive("coding")
        page.click("#ai-step-approve")
        page.selector("#ai-coding-approve-exec-btn")
        assert not (root / "started").exists()
        page.click("#ai-coding-approve-exec-btn")
        page.text(".ai-diff", "100")
        page.text("#ai-coding-active-task", "PASSED")
        page.responsive("patch")
        assert target.read_bytes() == original
        page.click("#ai-coding-apply-btn")
        page.state("completed")
        assert target.read_bytes() == FIXED.encode()
        assert all(s.endswith(": completed") for s in page.steps())
        page.click("#ai-coding-rollback-btn")
        page.text("#ai-coding-active-task", "ROLLED_BACK")
        assert target.read_bytes() == original
        assert len(page.sent()) == requests + 1

        page.ask("Explain what you changed.")
        page.click("#ai-plan-start")
        page.state("completed")
        page.text("#ai-plan", "modify " + PRICING)
    assert Watched.problems == []


def test_rejection_continuation_stop_and_restart(studio):
    root, boot = studio
    target = root / "workspace/demo-pricing" / PRICING
    original = target.read_bytes()
    with boot("cloud") as (browser, code, _):
        page = Owner(browser, root)
        page.sign_up(code)
        page.ask(FIX)
        page.click("#ai-plan-start")
        page.click("#ai-step-approve")
        page.click("#ai-coding-reject-exec-btn")
        page.state("cancelled")
        assert not (root / "started").exists()

        page.click("#ai-plan-continue")
        page.state("preview")
        page.text("#ai-plan-reason", "needs fresh approval")
        page.click("#ai-plan-start")
        # Files that change after inspection are not handed over as current evidence.
        page.selector("#ai-step-goal")
        target.write_bytes(original + b"\n# discount pricing note\n")
        page.click("#ai-step-approve")
        page.text("ai-workflow-review", "Workspace files changed")
        target.write_bytes(original)
        page.click("#ai-plan-refresh")
        page.selector("#ai-step-goal")
        page.click("#ai-step-approve")
        page.click("#ai-coding-approve-exec-btn")
        page.click("#ai-coding-reject-patch-btn")
        page.state("cancelled")
        assert target.read_bytes() == original

        # The full pages open with the same reviewed input.
        page.ask(FIX)
        page.click("#ai-plan-start")
        page.click("#ai-plan-open")
        page.wait("document.querySelector('#ai-coding-goal-input')?.value.length>20", "prefilled")
        assert PRICING in browser.evaluate("document.querySelector('[name=targetPaths]').value")
        page.navigate("/chat")
        page.state("waiting")
        page.click("#ai-plan-cancel")
        page.state("cancelled")

        page.ask(FIX)
        page.click("#ai-plan-start")
        page.selector("#ai-step-goal")
        page.click('[aria-label="Emergency Stop"]')
        page.selector("#ai-stop-banner")
        page.state("interrupted")
        assert page.sent() == []
    expected = [p for p in Watched.problems if "409" in p and "/coding/tasks" in p]
    assert Watched.problems == expected and len(expected) == 1

    started = time.monotonic()
    Watched.problems.clear()
    with boot("cloud") as (browser, _, _):
        page = Owner(browser, root)
        page.navigate("/chat")
        page.selector('[aria-label="Sign out"]')
        page.selector("#ai-stop-banner")
        page.state("interrupted")
        assert not browser.evaluate("!!document.querySelector('#ai-plan-continue:not(:disabled)')")
        assert page.sent() == []
        print("restart seconds", round(time.monotonic() - started, 1))
    assert Watched.problems == []
