"""Opt-in Chromium check: a toast never covers a control, including a disabled Send button."""

import base64
import os
from pathlib import Path

import pytest
from test_orchestration_browser_p305e import Owner, Watched, protected, studio  # noqa: F401

COVERED = """
(() => {
  const toast = document.querySelector('.ai-toast').getBoundingClientRect();
  const fields = 'input,select,textarea,button,a[href],[role=button]';
  return [...document.querySelectorAll(fields)]
    .filter(e => e.offsetParent && !e.closest('.ai-toast-stack'))
    .map(e => {
      const r = e.getBoundingClientRect();
      const w = Math.min(r.right, toast.right) - Math.max(r.left, toast.left);
      const h = Math.min(r.bottom, toast.bottom) - Math.max(r.top, toast.top);
      return [e.id || e.textContent.trim(), w > 0 && h > 0 ? Math.round(w * h) : 0];
    })
    .filter(([, area]) => area > 0);
})()
"""
VIEWPORTS = [(1440, 900), (768, 1024), (390, 844)]


@pytest.mark.parametrize("path", ["/research", "/chat"])
def test_toast_does_not_cover_controls(studio, path):  # noqa: F811
    root, boot = studio
    found = {}
    with boot("mock") as (browser, code, _):
        page = Owner(browser, root)
        page.sign_up(code)
        for width, height in VIEWPORTS:
            browser.command(
                "Emulation.setDeviceMetricsOverride",
                width=width,
                height=height,
                deviceScaleFactor=1,
                mobile=width < 1000,
            )
            # The verification result is a real toast. Routing inside the app keeps it on screen.
            page.navigate("/research")
            page.click("#ai-verify-tavily-btn")
            page.selector(".ai-toast")
            if path == "/chat":
                browser.evaluate("document.querySelector('a[href=\"/chat\"]').click();true")
                page.selector("#ai-composer-input")
            # Finish the entrance animation so geometry and screenshots are settled.
            browser.evaluate(
                "Promise.all(document.querySelector('.ai-toast').getAnimations()"
                ".map(a => a.finished)).then(() => true)"
            )
            found[width] = browser.evaluate(COVERED)
            assert browser.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            if folder := os.environ.get("P306_SCREENSHOTS"):
                shot = browser.command("Page.captureScreenshot", format="png")
                Path(folder, f"{width}-{path[1:]}-toast.png").write_bytes(
                    base64.b64decode(shot["data"])
                )
    assert found == {width: [] for width, _ in VIEWPORTS}
    assert Watched.problems == []


def test_a_click_is_never_lost_when_a_button_is_disabled_between_calls(studio):  # noqa: F811
    """Angular creates a button enabled and may disable it at its first update, 28 ms later.

    A helper that checks in one browser call and clicks in the next can click a disabled button,
    which does nothing. That was the cause of the intermittent failure of the test above.
    """
    root, boot = studio
    with boot("mock") as (browser, _, _):
        page = Owner(browser, root)
        browser.evaluate(
            "document.body.innerHTML='<button id=flicker>Flicker</button>';"
            "window.clicks=0;const b=document.querySelector('#flicker');"
            "b.onclick=()=>window.clicks++;setInterval(()=>{b.disabled=!b.disabled},3);true"
        )
        for _ in range(20):
            page.click("#flicker")
        assert browser.evaluate("window.clicks") == 20
        for _ in range(20):
            page.press("Flicker")
        assert browser.evaluate("window.clicks") == 40
