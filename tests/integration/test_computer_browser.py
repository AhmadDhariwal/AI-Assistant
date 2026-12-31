"""Opt-in: Settings, "Computer control", and the chat line in real Chrome with the strict CSP.

Windows is simulated. No website, program or file is opened, and nothing is locked.
"""

from pathlib import Path

import pytest
import test_browser_chat as chromium
from computer_browser_fixture import script
from computer_fixture import program
from test_orchestration_browser_p305e import Watched
from test_sqlite_storage import protected  # noqa: F401
from test_ui01_browser import Studio, boot, project  # noqa: F401


@pytest.fixture
def root(project: Path, monkeypatch) -> Path:  # noqa: F811
    monkeypatch.setattr(chromium, "_ISOLATED_SERVE", script())
    (project / "docs").mkdir()
    (project / "docs" / "report.pdf").write_bytes(b"%PDF simulated")
    (project / "painter.exe").write_bytes(program())
    return project


def jobs(root: Path) -> list[str]:
    place = root / "jobs"
    return place.read_text(encoding="utf-8").splitlines() if place.exists() else []


def test_settings_and_chat(root: Path) -> None:
    with boot(root) as (browser, code, _):
        page = Studio(browser, root)
        page.sign_up(code)
        browser.evaluate(
            "window.blocked=[];addEventListener('securitypolicyviolation',"
            "e=>blocked.push(e.violatedDirective));true"
        )
        page.click('.ai-sidebar a[href="/settings"]')
        page.text("ai-computer-control", "Off until you turn it on here")
        off = "['open','power'].every(i=>!document.querySelector('#ai-computer-'+i).checked)"
        assert browser.evaluate(off)

        def add(kind: str, name: str, place: str) -> None:
            form = f'[data-list="{kind}"] form'
            page.fill(f"{form} input:first-of-type", name)
            page.fill(f"{form} input:nth-of-type(2)", place)
            page.click(f"{form} button")

        add("programs", "Shell", "C:\\Windows\\System32\\cmd.exe")
        page.text("ai-computer-control [role=alert]", "never allowed")
        add("programs", "Painter", str(root / "painter.exe"))
        page.text('[data-list="programs"]', "painter.exe")
        add("folders", "Documents", str(root / "docs"))
        page.text('[data-list="folders"]', str(root / "docs"))
        for group in ("open", "power"):
            page.click(f"#ai-computer-{group}")
            page.wait(f"document.querySelector('#ai-computer-{group}').checked", group)
        page.text("ai-computer-control ai-badge", "On")
        for theme in ("Light", "Dark"):
            page.theme(theme)
            for width, height in ((1440, 900), (768, 1024), (390, 844)):
                page.size(width, height)
                assert browser.evaluate(
                    "(()=>{const c=document.querySelector('ai-computer-control .ai-card');"
                    "return c.scrollWidth<=c.clientWidth+1&&"
                    "document.documentElement.scrollWidth<=innerWidth})()"
                ), (theme, width)
        page.size(1440, 900)

        page.navigate("/chat")
        page.selector("#ai-composer-input")
        page.wait("!!document.querySelector('.ai-sidebar__chat-item.is-active')", "a chat is open")

        def ask(text: str, answer: str) -> None:
            page.fill("#ai-composer-input", text)
            page.click("#ai-send-btn")
            page.text(".ai-chat__computer", answer)

        ask("open youtube", "Windows accepted it: open YouTube.")
        ask("open painter", "Windows started Painter.")
        ask("open report.pdf", "Windows accepted it: open Documents/report.pdf.")
        ask("unlock the laptop", "I can never unlock the laptop")
        ask("lock the laptop", "The laptop was locked.")
        assert jobs(root) == [
            "url https://www.youtube.com/",
            f"program {root / 'painter.exe'}",
            f"file {root / 'docs' / 'report.pdf'}",
            "lock ",
        ]
        # Another website: the existing approval view with the full address.
        ask("open https://docs.python.org/3/", "Waiting for your approval")
        page.text("[role=dialog]", "https://docs.python.org/3/")
        assert len(jobs(root)) == 4
        page.press("Approve", "document.querySelector('[role=dialog]')")
        page.text(".ai-chat__computer", "Windows accepted it: open https://docs.python.org/3/")
        assert jobs(root)[4:] == ["url https://docs.python.org/3/"]
        assert browser.evaluate("(window.blocked??[]).length") == 0
        policy = browser.evaluate("fetch('/').then(r=>r.headers.get('content-security-policy'))")
        assert "style-src 'self'" in policy and "unsafe-inline" not in policy
        # Chrome itself logs the one refused program. Nothing else may be reported.
        assert all("status of 422" in item for item in Watched.problems), Watched.problems
