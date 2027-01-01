"""Opt-in: Settings, "Computer control", and the chat line in real Chrome with the strict CSP.

Chrome gets a new temporary profile. Windows is simulated: no website, program, file or WhatsApp is
opened, and nothing is locked. Only the changes of files are real, in pytest's temporary folder.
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


def test_changes_and_messages(root: Path) -> None:
    """Part 2. The files are outside of Studio's own folder, where nothing is ever changed."""
    home = root.parent / "mine"
    for name in ("work", "archive", "shown"):
        (home / name).mkdir(parents=True)
    (home / "work" / "report.pdf").write_bytes(b"%PDF original")
    (home / "work" / "taken.pdf").write_bytes(b"%PDF new")
    (home / "archive" / "taken.pdf").write_bytes(b"%PDF old")
    with boot(root) as (browser, code, _):
        page = Studio(browser, root)
        page.sign_up(code)
        browser.evaluate(
            "window.blocked=[];addEventListener('securitypolicyviolation',"
            "e=>blocked.push(e.violatedDirective));true"
        )
        boxes = "[...document.querySelectorAll('ai-computer-control input[type=checkbox]')]"

        def settings() -> None:
            page.click('.ai-sidebar a[href="/settings"]')
            page.text("ai-computer-control", "Studio never sends")

        def add(kind: str, name: str, place: str) -> None:
            form = f'[data-list="{kind}"] form'
            page.fill(f"{form} input:first-of-type", name)
            page.fill(f"{form} input:nth-of-type(2)", place)
            page.click(f"{form} button")

        def turn(selector: str) -> None:
            page.click(selector)
            page.wait(
                f"(e=>e.checked&&!e.disabled)(document.querySelector('{selector}'))", selector
            )

        def chat() -> None:
            page.click('.ai-sidebar a[href="/chat"]')
            page.selector("#ai-composer-input")
            page.wait("!!document.querySelector('.ai-sidebar__chat-item.is-active')", "a chat")

        def ask(text: str, answer: str) -> None:
            page.fill("#ai-composer-input", text)
            page.click("#ai-send-btn")
            page.text(".ai-chat__computer", answer)

        def review(*shown: str) -> None:
            for text in shown:
                page.text("[role=dialog] [data-change]", text)

        def decide(button: str, answer: str) -> None:
            page.selector("[role=dialog] footer")
            page.press(button, "document.querySelector('[role=dialog]')")
            page.text(".ai-chat__computer", answer)
            page.wait("!document.querySelector('[role=dialog]')", "dialog closed")

        # Everything is off. The four switches, the ticks and the people are saved one by one.
        settings()
        assert browser.evaluate(f"{boxes}.length===4&&{boxes}.every(b=>!b.checked)")
        for name in ("work", "archive", "shown"):
            add("folders", name.title(), str(home / name))
            page.text('[data-list="folders"]', str(home / name))
        assert browser.evaluate(f"{boxes}.length===7&&{boxes}.every(b=>!b.checked)")
        add("people", "Sara", "07700 900123")
        page.text("ai-computer-control [role=alert]", "country code")
        add("people", "Sara", "+44 7700 900123")
        page.text('[data-list="people"]', "+447700900123")
        turn("#ai-computer-change")

        chat()
        ask("move report.pdf to Archive", 'no tick "May be changed"')
        ask("whatsapp Sara: hi", "WhatsApp is switched off")

        settings()
        turn('[data-change="Work"]')
        turn('[data-change="Archive"]')
        for group in ("whatsapp", "open", "power"):
            turn(f"#ai-computer-{group}")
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
        # What was saved is still there after a reload of the page.
        page.navigate("/settings")
        page.text('[data-list="people"]', "+447700900123")
        on = browser.evaluate(f"{boxes}.map(b=>[b.id||b.dataset.change,b.checked])")
        assert dict(on) == {
            **{f"ai-computer-{name}": True for name in ("open", "power", "change", "whatsapp")},
            **{"Work": True, "Archive": True, "Shown": False},
        }

        # Copy and undo: real files in the temporary folder.
        chat()
        source, copy = home / "work" / "report.pdf", home / "archive" / "report.pdf"
        ask("copy report.pdf to Archive", "Waiting for your approval")
        review("copy, never replace", str(source), str(copy))
        assert not copy.exists()
        decide("Reject", "You rejected it")
        assert not copy.exists()
        ask("copy report.pdf to Archive", "Waiting for your approval")
        review(str(copy))
        decide("Approve", "A copy of Work/report.pdf is now in Archive.")
        assert copy.read_bytes() == source.read_bytes() == b"%PDF original"
        ask("undo", "I delete nothing")
        ask("rename Work/report.pdf to final.pdf", "Waiting for your approval")
        decide("Approve", "Work/report.pdf is now called final.pdf.")
        ask("undo", "Waiting for your approval")
        review("undo the last rename, never replace", str(home / "work" / "final.pdf"))
        decide("Approve", "Undone: Work/final.pdf is Work/report.pdf again.")
        assert source.read_bytes() == b"%PDF original"

        # Refusals.
        ask("undo", "There is no second try")
        ask("copy Work/taken.pdf to Archive", "I never replace it")
        assert (home / "archive" / "taken.pdf").read_bytes() == b"%PDF old"
        ask("copy Work/report.pdf to Shown", 'no tick "May be changed"')
        ask("delete report.pdf", "not available yet")
        ask("whatsapp Ali: hi", "only to a person from your list")
        ask("whatsapp +447700900123: hi", "never to a typed number")
        ask("whatsapp Sara: my password: hunter2", "looks like a password")
        assert jobs(root) == [] and browser.evaluate("!document.querySelector('[role=dialog]')")

        # WhatsApp: the complete message first, then one link in the list of the simulated Windows.
        text = "50% off  & more? #1 + گا"
        ask(f"whatsapp Sara: {text}", "Waiting for your approval")
        review("never send", "Sara", "+447700900123")
        rows = "[...document.querySelectorAll('[role=dialog] [data-change] .ai-kv__v')]"
        assert browser.evaluate(f"{rows}.at(-1).innerText") == text
        page.size(390, 844)
        assert browser.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.size(1440, 900)
        assert jobs(root) == []
        decide("Reject", "You rejected it")
        assert jobs(root) == []
        ask(f"whatsapp Sara: {text}", "Waiting for your approval")
        decide("Approve", "Windows accepted it: open the chat with Sara.")
        assert jobs(root) == [
            "chat whatsapp://send?phone=447700900123"
            "&text=50%25%20off%20%20%26%20more%3F%20%231%20%2B%20%DA%AF%D8%A7"
        ]
        assert browser.evaluate("(window.blocked??[]).length") == 0
        assert Watched.problems == []
