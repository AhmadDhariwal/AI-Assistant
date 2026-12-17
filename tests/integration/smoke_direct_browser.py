"""Opt-in Chromium acceptance with a disposable profile and real local workers."""

import json
from pathlib import Path

import pytest
import test_browser_chat as browser
from test_live_browser_chat import _pid_running, _prepare_live_root


@pytest.mark.parametrize("first", ["qwen3:0.6b", "qwen2.5:1.5b"])
def test_recovery(tmp_path: Path, monkeypatch, first):
    root, _ = _prepare_live_root(tmp_path)
    args = [
        "--unified-chat",
        "--project-root",
        str(root),
        "--direct-worker",
        str(Path("vendor/direct-worker/DirectWorker.exe").resolve()),
    ]
    observe = """
from ai_assistant.llm import direct_eval
original = direct_eval.modules
def observe(pid, image):
    result = original(pid, image)
    Path('worker-pid').write_text(str(pid))
    return result
direct_eval.modules = observe
"""
    script = browser._ISOLATED_SERVE.replace(
        "runpy.run_module(", observe + f"sys.argv.extend({args!r})\nrunpy.run_module("
    )
    monkeypatch.setattr(browser, "_ISOLATED_SERVE", script)
    other = "qwen2.5:1.5b" if first.startswith("qwen3") else "qwen3:0.6b"
    saved = ""
    for index in range(2):
        run = tmp_path / str(index)
        run.mkdir()
        with browser._browser_fixture(run) as (page, code, _):
            browser._pair_browser(page, code)
            print("paired", first, index, flush=True)

            def wait(expr):
                try:
                    browser._wait(lambda: page.evaluate(expr) or None, expr, timeout=100)
                finally:
                    print(
                        ascii(
                            page.evaluate(
                                "[document.querySelector('#notice').textContent,"
                                "document.querySelector('#transcript').textContent.slice(-130)]"
                            )
                        ),
                        flush=True,
                    )

            if index:
                assert page.evaluate("document.querySelector('#transcript').textContent") == saved
                continue

            def send(model, prompt):
                page.evaluate(
                    f"""(() => {{
                    const p=document.querySelector('#provider');
                    const model={json.dumps(model)};
                    p.value=[...p.options].find(o=>o.textContent.includes(model)&&!o.disabled).value;
                    p.dispatchEvent(new Event('change'));
                    const m=document.querySelector('#message');
                    m.value={json.dumps(prompt)}; m.dispatchEvent(new Event('input'));
                    document.querySelector('#send').click();
                }})()"""
                )

            page.evaluate("""(() => {
              let chunks = 0;
              const observer = new MutationObserver(records => {
                for (const record of records) {
                  if (record.target.matches?.('.assistant p')) chunks++;
                }
                if (chunks >= 3 && !document.querySelector('#stop').hidden) {
                  observer.disconnect();
                  document.querySelector('#stop').click();
                }
              });
              observer.observe(document.querySelector('#transcript'),
                {subtree:true,childList:true});
            })()""")
            send(first, "Write a 1000 word story about a forest and a mountain.")
            wait(
                "document.querySelector('.assistant strong')?.textContent.includes('interrupted') "
                "|| document.querySelector('.copy-response') !== null"
            )
            pid = int((run / "worker-pid").read_text())
            assert not page.evaluate("Boolean(document.querySelector('.copy-response'))")
            wait(
                "document.querySelector('.assistant strong')?.textContent.includes('interrupted') "
                "&& !document.querySelector('#provider').disabled"
            )
            assert not _pid_running(pid)
            for i, (model, prompt) in enumerate(
                [
                    (first, "What is an atom?"),
                    (first, "What is RAM?"),
                    (other, "Explain photosynthesis."),
                ],
                2,
            ):
                send(model, prompt)
                wait(
                    f"document.querySelectorAll('.assistant .copy-response').length==={i - 1} "
                    "&& !document.querySelector('#provider').disabled"
                )
                answer = page.evaluate(
                    "document.querySelector('.assistant:last-child p').textContent"
                )
                print(first, model, ascii(answer[:160]), flush=True)
                assert any(
                    word in answer.lower()
                    for word in (
                        ("nucleus", "matter", "element"),
                        ("memory", "data"),
                        ("light", "plant"),
                    )[i - 2]
                )
            saved = page.evaluate("document.querySelector('#transcript').textContent")
