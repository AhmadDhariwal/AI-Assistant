"""Opt-in Chromium acceptance for UI-01: sidebar chats, chat deletion and the Coding page."""

import json
import os
from pathlib import Path

import pytest
import test_browser_chat as chromium
import test_coding_workflow_p304c as pricing
from test_orchestration_browser_p305e import Owner, Watched
from test_sqlite_storage import protected  # noqa: F401
from test_studio_workflows import FIXED, PRICING
from ui01_fixture import script

SIZES = ((1227, 565), (1440, 900), (1920, 1080), (768, 1024), (390, 844))
GOAL = (
    "Fix the pricing calculation error in pricing_calc.py so that a fifteen percent discount on "
    "1000 cents returns 850 and not a negative amount, then run the independent tests"
)
# Rows that are completely inside the scrolling area, in document order.
VISIBLE = """(()=>{const a=document.querySelector('.ai-sidebar__scroll');a.scrollTop=0;
const v=a.getBoundingClientRect();return [...a.querySelectorAll('.ai-sidebar__chat')].filter(r=>{
const b=r.getBoundingClientRect();return b.top>=v.top-.5&&b.bottom<=v.bottom+.5}).length})()"""
SIDEBAR = """(()=>{const bad=[],q=s=>document.querySelector(s),a=q('.ai-sidebar__scroll');
const box=e=>e.getBoundingClientRect(),v=box(a),top=box(q('.ai-sidebar__cta')),
foot=box(q('.ai-sidebar__footer'));
if(box(q('.ai-sidebar__brand')).top<0||foot.bottom>innerHeight+.5)bad.push('fixed parts hidden');
if(top.bottom>v.top+.5||v.bottom>foot.top+.5)bad.push('scroll area overlaps');
if(a.scrollWidth>a.clientWidth)bad.push('sidebar scrolls sideways');
for(const e of a.querySelectorAll('*'))
if(/auto|scroll/.test(getComputedStyle(e).overflowY))bad.push('second scroller');
const rows=[...a.querySelectorAll('.ai-sidebar__chat')];
rows.slice(1).forEach((r,i)=>{if(box(r).top<box(rows[i]).bottom)bad.push('rows overlap')});
for(const r of rows){const t=r.querySelector('.ai-sidebar__chat-title'),
b=r.querySelector('.ai-sidebar__chat-delete');
if(t.getClientRects().length!==1||box(t).height>30)bad.push('wrapped title');
if(box(t).right>box(b).left+.5)bad.push('title under delete');
if(t.scrollWidth>t.clientWidth&&t.closest('button').title!==t.textContent)bad.push('no full title')}
return bad})()"""
# Cards, badges and buttons of the Coding page stay inside their parent and the page.
OVERFLOW = """(()=>{const bad=[],m=document.querySelector('#ai-main-workspace');
if(document.documentElement.scrollWidth>innerWidth||m.scrollWidth>m.clientWidth)bad.push('page');
for(const e of m.querySelectorAll('.ai-card,.ai-check,.ai-kv,.ai-file-tree__item,'+
'.ai-stepper__step,.ai-source-card'))
if(e.scrollWidth>e.clientWidth+1)bad.push(e.className+' '+e.textContent.trim().slice(0,40));
for(const e of m.querySelectorAll('ai-badge,.ai-btn')){const r=e.getBoundingClientRect(),
p=e.closest('.ai-check,.ai-file-tree__item,.ai-kv,.ai-card')?.getBoundingClientRect();
if(p&&r.width&&(r.right>p.right+.5||r.left<p.left-.5))bad.push('outside '+e.textContent.trim())}
return bad})()"""


class Studio(Owner):
    def size(self, width: int, height: int) -> None:
        self.browser.command(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=1,
            mobile=width < 1000,
        )
        self.wait(f"innerWidth==={width}", "size")

    def theme(self, name: str) -> None:
        self.browser.evaluate(
            "[...document.querySelectorAll('.ai-theme-switch__btn')]"
            f".find(b=>b.textContent.trim()==='{name}').click();true"
        )
        self.wait(f"document.documentElement.dataset.theme==='{name.lower()}'", name)

    def rows(self, selector: str) -> list[int]:
        """How many elements share each visual row."""
        return self.browser.evaluate(
            "(()=>{const n={};for(const e of document.querySelectorAll("
            f"{json.dumps(selector)}))n[Math.round(e.getBoundingClientRect().top)]=(n[Math.round("
            "e.getBoundingClientRect().top)]??0)+1;return Object.entries(n)"
            ".sort((a,b)=>a[0]-b[0]).map(x=>x[1])})()"
        )

    def key(self, key: str, code: int, modifiers: int = 0) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            self.browser.command(
                "Input.dispatchKeyEvent",
                type=kind,
                key=key,
                code=key,
                windowsVirtualKeyCode=code,
                modifiers=modifiers,
            )

    def focused(self) -> str:
        return self.browser.evaluate(
            "document.activeElement.ariaLabel||document.activeElement.textContent.trim()"
        )

    def chats(self) -> list[str]:
        return self.browser.evaluate(
            "[...document.querySelectorAll('.ai-sidebar__chat-title')].map(e=>e.textContent)"
        )

    def open_chat(self) -> str:
        return self.browser.evaluate(
            "document.querySelector('.ai-sidebar__chat-item.is-active')?.textContent.trim()"
        )

    def bin(self, chat: str) -> None:
        self.click(f'.ai-sidebar__chat-delete[aria-label^="Delete chat {chat}"]')
        self.text("[role=alertdialog]", chat)
        self.wait("document.activeElement.textContent.trim()==='Cancel'", "Cancel focused")


@pytest.fixture
def project(protected, monkeypatch):  # noqa: F811
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1":
        pytest.skip("Requires installed Chrome and isolated Windows fixture")
    root = protected / "fixture"
    root.mkdir()
    pricing._make_demo_workspace(root)
    monkeypatch.setattr(chromium, "Browser", Watched)
    monkeypatch.setattr(chromium, "_ISOLATED_SERVE", script())
    monkeypatch.setattr(Watched, "problems", [])
    return root


def boot(root: Path):
    (root / "fixture-port").unlink(missing_ok=True)
    (root / "chromium/DevToolsActivePort").unlink(missing_ok=True)
    return chromium._browser_fixture(root)


def test_sidebar_and_chat_deletion(project: Path) -> None:
    with boot(project) as (browser, code, _):
        page = Studio(browser, project)
        page.sign_up(code)
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===30", "30 chats")
        counts = {}
        for theme in ("Light", "Dark"):
            for width, height in SIZES:
                page.size(width, height)
                if width < 768:
                    page.click('[aria-label="Open navigation menu"]')
                    page.selector('.ai-sidebar__footer [aria-label="Sign out"]')
                page.theme(theme)
                counts[width, height] = browser.evaluate(VISIBLE)
                assert browser.evaluate(SIDEBAR) == [], (theme, width)
                assert browser.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth"
                    "&&(()=>{const l=document.querySelector('.ai-topbar__left');"
                    "return l.scrollWidth<=l.clientWidth})()"
                ), (theme, width)
                if width < 768:
                    # Touch: every delete button is shown and large enough.
                    assert browser.evaluate(
                        "[...document.querySelectorAll('.ai-sidebar__chat-delete')].every(b=>"
                        "getComputedStyle(b).opacity==='1'&&b.offsetWidth>=40&&b.offsetHeight>=40)"
                    )
                    page.key("Escape", 27)
                    page.wait("!document.querySelector('.is-mobile-open')", "drawer closed")
        print("CHATS WITHOUT SCROLLING", counts)
        assert counts[1227, 565] >= 3 and counts[1440, 900] >= 8 and counts[1920, 1080] >= 8

        # Keyboard: filter shortcut, then Tab from the chat to its own delete button.
        page.size(1227, 565)
        page.key("k", 75, modifiers=2)
        page.wait("document.activeElement.type==='search'", "filter focused")
        browser.insert_text("Chat 03")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===1", "filtered")
        browser.evaluate("document.querySelector('.ai-sidebar__chat-item').focus();true")
        page.key("Tab", 9)
        assert page.focused() == "Delete chat Chat 03"
        assert browser.evaluate("getComputedStyle(document.activeElement).opacity") == "1"
        browser.press_enter()
        page.text("[role=alertdialog]", "Chat 03")
        for text in ("permanently removed", "Costs, audit records", "existing backups"):
            page.text("[role=alertdialog]", text)
        page.wait("document.activeElement.textContent.trim()==='Cancel'", "Cancel focused")
        browser.press_enter()
        page.wait("!document.querySelector('[role=alertdialog]')", "cancelled")
        assert page.focused() == "Delete chat Chat 03", "focus returns to the button"
        page.click('[aria-label="Clear conversation filter"]')
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===30", "filter cleared")

        # Collapsed rail and back.
        page.key("b", 66, modifiers=2)
        page.wait("!document.querySelector('.ai-sidebar__history').offsetParent", "rail")
        page.key("b", 66, modifiers=2)
        page.wait("!!document.querySelector('.ai-sidebar__history').offsetParent", "sidebar")

        # Another chat stays open. Deleting the open chat moves to the next one.
        assert page.open_chat() == "Chat 01"
        page.bin("Chat 03")
        page.press("Delete chat", "document.querySelector('[role=alertdialog]')")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===29", "deleted")
        assert page.open_chat() == "Chat 01" and "Chat 03" not in page.chats()
        page.click("#ai-delete-chat-btn")
        page.text("[role=alertdialog]", "Chat 01")
        page.press("Delete chat", "document.querySelector('[role=alertdialog]')")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===28", "deleted")
        page.wait(
            "document.querySelector('.ai-sidebar__chat-item.is-active')"
            "?.textContent.includes('Chat 02')",
            "next chat",
        )

        # The last chat is scrolled into view when it opens.
        browser.evaluate("[...document.querySelectorAll('.ai-sidebar__chat-item')].at(-1).click()")
        page.wait(
            "(()=>{const a=document.querySelector('.ai-sidebar__scroll').getBoundingClientRect(),"
            "r=document.querySelector('.ai-sidebar__chat.is-active').getBoundingClientRect();"
            "return r.top>=a.top-1&&r.bottom<=a.bottom+1&&document.querySelector("
            "'.ai-topbar__title').textContent.includes('Chat 30')})()",
            "open chat in view",
        )
        assert Watched.problems == []

        # A second tab deletes Chat 05 with the same owner session.
        status = browser.evaluate(
            """(async()=>{const h={'Content-Type':'application/json',
            'X-Assistant-Client':'local-chat',
            'X-Studio-CSRF':localStorage.getItem('studio.csrf')},root='/api/v1/conversations';
            const call=(p,b)=>fetch(root+p,{method:'POST',headers:h,body:JSON.stringify(b)});
            const list=await (await fetch(root+'?limit=50',{headers:h})).json();
            const id=list.items.find(c=>c.title==='Chat 05').id;
            const review=await (await call('/'+id+'/deletion/review',{})).json();
            const body={approval_id:review.approval_id,expected_revision:review.revision};
            const first=(await call('/'+id+'/deletion',body)).status;
            return [first,(await call('/'+id+'/deletion',body)).status]})()"""
        )
        assert status == [204, 404]
        browser.evaluate(
            "[...document.querySelectorAll('.ai-sidebar__chat-item')]"
            ".find(b=>b.textContent.trim()==='Chat 05').click();true"
        )
        page.text("ai-toast-container", "deleted in another tab")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===27", "list updated")
        assert "Chat 05" not in page.chats() and page.open_chat()
        # The browser itself logs the two expected 404 answers. Nothing else may be reported.
        assert all("status of 404" in p for p in Watched.problems), Watched.problems

    Watched.problems.clear()
    with boot(project) as (browser, _, _):
        page = Studio(browser, project)
        page.navigate("/chat")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===27", "after restart")
        assert not {"Chat 01", "Chat 03", "Chat 05"} & set(page.chats())
        assert Watched.problems == []


def test_load_more_and_coding_page(project: Path) -> None:
    (project / "chats").write_text("60")
    target = project / "workspace/demo-pricing" / PRICING
    original = target.read_bytes()
    with boot(project) as (browser, code, _):
        page = Studio(browser, project)
        page.sign_up(code)
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===50", "first page")
        page.text(".ai-sidebar__more", "Load more (10 older)")
        page.click(".ai-sidebar__more")
        page.wait("document.querySelectorAll('.ai-sidebar__chat').length===60", "all chats")
        assert not browser.evaluate("!!document.querySelector('.ai-sidebar__more')")
        assert len(set(page.chats())) == 60

        page.proposal(GOAL + " with failing tests")
        page.click("#ai-coding-approve-exec-btn")
        page.text("#ai-coding-active-task", "FAILED")
        page.selector(".ai-check")
        assert (
            browser.evaluate("document.querySelector('.ai-check').textContent").count("FAIL") == 1
        )
        page.proposal(GOAL)
        page.click("#ai-coding-approve-exec-btn")
        page.text(".ai-diff", "100")
        page.selector("#ai-coding-apply-btn")
        for theme in ("Light", "Dark"):
            page.theme(theme)
            for width, height in SIZES:
                page.size(width, height)
                assert browser.evaluate(OVERFLOW) == [], (theme, width)
                checks, stages = page.rows(".ai-check"), page.rows(".ai-pipeline > .ai-kv")
                steps = page.rows(".ai-stepper__step")
                if width == 390:
                    assert set(checks) == set(stages) == set(steps) == {1}
                else:
                    assert 1 not in stages, stages
                    assert max(checks) <= 5 and max(steps) > 1
                if width >= 1227:
                    assert max(checks) >= 3
                if width >= 1440:
                    assert stages == [7]
        page.size(1440, 900)
        labels = browser.evaluate(
            "[...document.querySelectorAll('.ai-stepper__label')].map(e=>e.textContent)"
        )
        assert "Tests running" in labels and not any("_" in label for label in labels)
        # The verification section is below both areas and spans their width.
        assert browser.evaluate(
            "(()=>{const c=[...document.querySelector('.ai-coding-workbench').children]"
            ".map(e=>e.getBoundingClientRect());return c.length===3&&c[1].width>c[0].width&&"
            "c[2].top>=Math.max(c[0].bottom,c[1].bottom)&&Math.abs(c[2].width-(c[1].right-c[0].left))<1})()"
        )

        page.click("#ai-coding-apply-btn")
        page.text("[role=alertdialog]", "demo-pricing")
        page.text("[role=alertdialog]", PRICING)
        page.wait("document.activeElement.textContent.trim()==='Cancel'", "Cancel focused")
        browser.press_enter()
        page.wait("!document.querySelector('[role=alertdialog]')", "cancelled")
        assert target.read_bytes() == original
        page.apply()
        page.selector("#ai-coding-rollback-btn")
        assert target.read_bytes() == FIXED.encode()
        assert Watched.problems == []

    with boot(project) as (browser, _, _):
        page = Studio(browser, project)
        page.navigate("/coding")
        page.click(".ai-coding-history")
        page.text(".ai-diff-note", "The diff is not kept after a restart.")
        assert not browser.evaluate("!!document.querySelector('.ai-diff')")
        assert GOAL in browser.evaluate(
            "document.querySelector('#ai-coding-active-task').textContent"
        )
        for width, height in SIZES:
            page.size(width, height)
            assert browser.evaluate(OVERFLOW) == [], width
            assert browser.evaluate(
                "[...document.querySelectorAll('.ai-coding-history__goal')]"
                ".every(e=>e.getBoundingClientRect().height<30)"
            )
        texts = browser.evaluate(
            "[...document.querySelectorAll('.ai-stepper__step')].map(e=>[...e.children]"
            ".map(c=>c.textContent.trim()))"
        )
        assert all(len(set(t)) == len(t) for t in texts), texts
        assert Watched.problems == []
