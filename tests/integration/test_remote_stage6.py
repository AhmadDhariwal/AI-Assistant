"""Stage 6: the phone page as an installable app.

REAL here: the gateway code, the production phone build, Chrome with its service worker, manifest
reader, installability check, app installation, passkey, Cache Storage and IndexedDB.
SIMULATED: the phone (a phone-size page with a virtual authenticator), Tailscale (a local HTTPS
proxy) and the service account. Chrome on Android builds a WebAPK; that is never tested here.
"""

import asyncio
import json
import os
import re
import shutil
import struct
import winreg
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from remote_fixture import rig
from test_remote_browser import CHROME, PHONE, Page, chrome, imitate_serve
from test_remote_stage3_4 import make_settings
from test_remote_stage3_4_browser import _check_layouts, _pair_and_sign_in
from websockets.asyncio.client import connect

from ai_assistant.api import transport
from ai_assistant.api.auth import OwnerAuth
from ai_assistant.api.coordinator import Coordinator
from ai_assistant.api.events import EventHub
from ai_assistant.api.services import Services
from ai_assistant.api.workflow_store import WorkflowStore
from ai_assistant.gateway import server
from ai_assistant.gateway.server import load_page
from ai_assistant.remote.chatting import chatting_handlers
from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.reading import reading_handlers
from ai_assistant.storage.database import Database

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "frontend/src/phone"
ICONS = {"icon-192.png": 192, "icon-512.png": 512, "icon-maskable-512.png": 512}
NEW = ("manifest.webmanifest", *ICONS)
MANIFEST = "/manifest.webmanifest"


def small_page(folder: Path) -> Path:
    """The real new files with a small page, so that no build is needed."""
    folder.mkdir()
    for name in (*NEW, "sw.js", "index.html"):
        shutil.copyfile(SOURCE / name, folder / name)
    shutil.copyfile(SOURCE.parent / "favicon.svg", folder / "favicon.svg")
    (folder / "main-AAAA1111.js").write_text("// test", encoding="ascii")
    return folder


# The files themselves.


def test_real_manifest_asks_for_nothing_more_than_an_installable_page() -> None:
    manifest = json.loads((SOURCE / "manifest.webmanifest").read_text(encoding="utf-8"))
    icons = manifest.pop("icons")
    colors = manifest.pop("background_color"), manifest.pop("theme_color")
    # No shortcuts, share target, file or protocol handlers, and no address or owner's name.
    assert manifest == {
        "id": "/",
        "start_url": "/",
        "scope": "/",
        "name": "Studio phone",
        "short_name": "Studio",
        "display": "standalone",
    }
    tokens = (SOURCE.parent / "styles/_tokens.scss").read_text(encoding="utf-8")
    canvas = re.findall(r"--bg-canvas: (#[0-9a-f]{6});", tokens)
    assert colors == (canvas[1], canvas[1])  # The light page. Dark is first in that file.
    assert [(i["src"], i["sizes"], i["type"], i["purpose"]) for i in icons] == [
        (f"/{name}", f"{size}x{size}", "image/png", "maskable" if "mask" in name else "any")
        for name, size in ICONS.items()
    ]


@pytest.mark.parametrize("name", ICONS)
def test_real_icons_are_plain_png_files(name: str) -> None:
    data = (SOURCE / name).read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", data[16:24]) == (ICONS[name], ICONS[name])
    kinds, at = set(), 8
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at : at + 8])
        kinds.add(kind)
        at += length + 12
    assert not kinds & {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"}  # Nothing about its maker.


# The gateway.


def test_real_only_the_exact_new_names_are_page_files(tmp_path: Path) -> None:
    page = load_page(small_page(tmp_path / "web"))
    assert {path: page[path][0] for path in (MANIFEST, *(f"/{name}" for name in ICONS))} == {
        MANIFEST: "application/manifest+json",
        **{f"/{name}": "image/png" for name in ICONS},
    }
    for number, wrong in enumerate(
        (
            "manifest.json",
            "other.webmanifest",
            "Manifest.webmanifest",
            "manifest.webmanifest.js",
            "icon-193.png",
            "icon-192.PNG",
            "icon-192.svg",
            "icon-192.png.bak",
            "logo.png",
            "photo.jpg",
        )
    ):
        folder = small_page(tmp_path / f"wrong-{number}")
        (folder / wrong).rename(folder / "gone") if (folder / wrong).exists() else None
        if (folder / "gone").exists():  # Windows does not separate Icon-192 from icon-192.
            (folder / "gone").rename(folder / wrong)
        else:
            (folder / wrong).write_text("x", encoding="ascii")
        with pytest.raises(RuntimeError, match="Unexpected file"):
            load_page(folder)
    folder = small_page(tmp_path / "with-folder")
    (folder / "icons").mkdir()
    with pytest.raises(RuntimeError, match="Unexpected file"):
        load_page(folder)


def test_real_policy_differs_from_port_8000_only_by_the_manifest() -> None:
    laptop = transport._SECURITY_HEADERS[b"content-security-policy"].decode()
    assert "manifest-src" not in laptop
    assert dict(server._HEADERS)["Content-Security-Policy"] == laptop + "; manifest-src 'self'"


def test_real_saved_shell_lists_the_new_files_and_follows_their_content(tmp_path: Path) -> None:
    folder = small_page(tmp_path / "web")

    def shell() -> tuple[list[str], str]:
        script = load_page(folder)["/sw.js"][1].decode()
        listed, version = (
            re.search(r"FILES = (\[.*?\]);", script),
            re.search(r"VERSION = '(\w{16})'", script),
        )
        assert listed and version
        return json.loads(listed[1]), version[1]

    files, first = shell()
    assert files == sorted(["/", "/favicon.svg", "/main-AAAA1111.js", *(f"/{n}" for n in NEW)])
    for name in NEW:
        (folder / name).write_bytes((folder / name).read_bytes() + b"\n")
        _, version = shell()
        assert version != first, name
        first = version


async def test_real_gateway_serves_the_new_files_and_refuses_everything_else(
    tmp_path: Path,
) -> None:
    folder = small_page(tmp_path / "web")
    async with rig(stage=2, phones=True, web=str(folder)) as item:
        await item.on()

        async def get(path: str, **headers: str) -> tuple[int, dict[str, str], bytes]:
            reader, writer = await asyncio.open_connection("127.0.0.1", item.port)
            lines = {"Host": PHONE_HOST, **headers}
            head = "".join(f"{name}: {value}\r\n" for name, value in lines.items())
            writer.write(f"GET {path} HTTP/1.1\r\n{head}\r\n".encode())
            content = await reader.read()
            writer.close()
            first, _, body = content.partition(b"\r\n\r\n")
            status, *rest = first.decode().split("\r\n")
            return int(status.split()[1]), dict(line.split(": ", 1) for line in rest), body

        for name in NEW:
            status, headers, body = await get(f"/{name}")
            assert (status, body) == (200, (folder / name).read_bytes()), name
            media = "image/png" if name.endswith("png") else "application/manifest+json"
            assert headers["Content-Type"] == media
            assert headers["Cache-Control"] == "no-store"
            assert headers["X-Content-Type-Options"] == "nosniff"
        for path in (
            "/manifest.json",
            "/Manifest.webmanifest",
            "/manifest.webmanifest?x=1",
            "/manifest.webmanifest/",
            "//manifest.webmanifest",
            "/icon-193.png",
            "/icon-192.PNG",
            "/icon-192.png.bak",
            "/icon-192.png%00.js",
            "/x/../icon-192.png",
            "/../web/icon-192.png",
            "/..%2ficon-192.png",
            "/..\\icon-192.png",
            "/favicon.ico",
        ):
            assert (await get(path))[0] == 404, path
        for name in NEW:
            assert (await get(f"/{name}", **{"Sec-Fetch-Site": "cross-site"}))[0] == 403
            assert (await get(f"/{name}", Host="127.0.0.1"))[0] == 400
        # What was read at the start is served. A file that changes later has no effect.
        before = (folder / "icon-192.png").read_bytes()
        (folder / "icon-192.png").write_bytes(b"changed")
        assert (await get("/icon-192.png"))[2] == before


# Real Chrome.

EVERYTHING_STORED = """(async () => {
  const text = (v) => JSON.stringify(v, (k, x) => x instanceof CryptoKey ? '[key]'
    : x instanceof ArrayBuffer || ArrayBuffer.isView(x) ? [...new Uint8Array(x.buffer || x)] : x);
  const caches_ = {};
  for (const name of await caches.keys()) {
    const cache = await caches.open(name);
    caches_[name] = {};
    for (const r of await cache.keys())
      caches_[name][new URL(r.url).pathname] = await (await cache.match(r)).text();
  }
  const databases = {};
  for (const { name } of await indexedDB.databases()) {
    const db = await new Promise((ok) => {
      const o = indexedDB.open(name); o.onsuccess = () => ok(o.result); });
    for (const store of db.objectStoreNames) {
      databases[name + '/' + store] = await new Promise((ok) => {
        const g = db.transaction(store).objectStore(store).getAll();
        g.onsuccess = () => ok(text(g.result)); });
    }
    db.close();
  }
  return { caches: caches_, databases, local: text({ ...localStorage }),
    session: text({ ...sessionStorage }), cookies: document.cookie, address: location.href };
})()"""


def needs_chrome() -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file():
        pytest.skip("Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.")
    assert PHONE.is_dir(), "Run npm run build first."


def shell_of(folder: Path) -> dict[str, str]:
    """What the page must have saved: every page file except the worker itself."""
    page = load_page(folder)
    return {
        path: data.decode("utf-8", "replace")
        for path, (_, data) in page.items()
        if path != "/sw.js"
    }


def marked(folder: Path, version: int) -> None:
    """Make a build of its own: every file shows its version, and hashed names change."""
    for old in [*folder.glob("main-*.js"), *folder.glob("styles-*.css")]:
        old.unlink()
    index = (PHONE / "index.html").read_text(encoding="utf-8")
    for built, mark in (
        (next(PHONE.glob("main-*.js")), f"\n;window.__version={version};"),
        (next(PHONE.glob("styles-*.css")), f"\n:root{{--version:{version}}}"),
    ):
        name = f"{built.name.split('-')[0]}-VERSION{version}{built.suffix}"
        text = built.read_text(encoding="utf-8") + mark
        (folder / name).write_text(text, encoding="utf-8")
        index = index.replace(built.name, name)
    (folder / "index.html").write_text(index, encoding="utf-8")
    manifest = json.loads((PHONE / "manifest.webmanifest").read_text(encoding="utf-8"))
    manifest["name"] = f"Version {version}"
    (folder / "manifest.webmanifest").write_text(json.dumps(manifest), encoding="utf-8")
    icon = (PHONE / "favicon.svg").read_text(encoding="utf-8")
    (folder / "favicon.svg").write_text(f"{icon}<!-- {version} -->", encoding="utf-8")
    for name in ICONS:  # Readers of PNG files ignore what follows the image.
        (folder / name).write_bytes((PHONE / name).read_bytes() + str(version).encode())


@asynccontextmanager
async def studio(tmp_path: Path, folder: Path, *flags: str, **serve):
    """The core with one private chat, the gateway with ``folder``, and Chrome."""
    import openai  # noqa: F401  (A slow first import would stop the pipe's heartbeat.)
    import pydantic_ai.models.openai  # noqa: F401

    with Database.open() as database:
        settings = make_settings()
        services, hub = Services(database, settings), EventHub()
        store = WorkflowStore(database, lambda: datetime.now(UTC))
        coordinator = Coordinator(store, services, OwnerAuth(settings))
        services.create_chat("owner", "PRIVATE-TITLE")
        fixes = frozenset({"C1", "C3", "C4"})
        async with rig(stage=4, fixes=fixes, phones=True, many=True, web=str(folder)) as item:
            item.controller.attach(reading_handlers(services, coordinator, hub=hub))
            item.controller.attach(chatting_handlers(services, hub))
            await item.on()
            tunnel, port, pin = await imitate_serve(tmp_path, item.port, **serve)
            rules = f"MAP {PHONE_HOST}:443 127.0.0.1:{port}, MAP * ~NOTFOUND"
            try:
                async with chrome(tmp_path, rules, pin, *flags) as tab:
                    yield item, tab
            finally:
                tunnel.close()


async def only_page_files(phone: Page, folder: Path, session: list[str]) -> str:
    """T06: the phone has stored the page's own files, its pairing, and nothing else. Returns
    everything except the page files, so that a test can look for its own words in it."""
    stored = await phone.evaluate(EVERYTHING_STORED)
    (saved,) = stored["caches"].values()  # One cache, with exactly the page's files.
    assert saved == shell_of(folder)
    assert not any(path.startswith("/v1/") for path in saved)
    assert list(stored["databases"]) == ["studio-phone/device"]
    assert stored["local"] == "{}" and stored["cookies"] == ""
    assert list(json.loads(stored["session"])) == session
    assert stored["address"] == PHONE_ORIGIN + "/"
    return json.dumps({**stored, "caches": 0})


async def press_back(phone: Page) -> None:
    """Back on Android is a close request. In Chrome for the desktop, the Escape key makes one."""
    await phone.command("Page.bringToFront")
    for kind in ("rawKeyDown", "keyUp"):
        await phone.command(
            "Input.dispatchKeyEvent",
            type=kind,
            key="Escape",
            code="Escape",
            windowsVirtualKeyCode=27,
        )


async def worker_ready(phone: Page) -> None:
    await phone.until(
        "(async () => !!navigator.serviceWorker.controller && "
        "(await navigator.serviceWorker.getRegistration())?.active?.state === 'activated')()"
    )


async def test_real_chrome_can_install_the_page_and_stores_no_chat(tmp_path: Path) -> None:
    needs_chrome()
    folder = tmp_path / "web"
    shutil.copytree(PHONE, folder)
    heads: list[bytes] = []

    async def note(head: bytes) -> None:
        heads.append(head)

    async with studio(tmp_path, folder, gate=note) as (item, tab):
        phone = await tab()
        await _pair_and_sign_in(item, phone)
        await worker_ready(phone)

        read = await phone.command("Page.getAppManifest")
        assert read["url"] == PHONE_ORIGIN + MANIFEST and read["errors"] == []
        assert json.loads(read["data"]) == json.loads((folder / NEW[0]).read_text())
        found = await phone.command("Page.getInstallabilityErrors")
        assert found["installabilityErrors"] == []
        asked = [head for head in heads if b"GET /icon-" in head or b"GET /manifest" in head]
        assert asked and not any(b"/icon-" in h and b"\r\ncookie:" in h.lower() for h in asked)

        # Use it: read a chat, write in it, get an answer, look at every list.
        await phone.click("PRIVATE-TITLE")
        await phone.fill("#ph-draft", "PRIVATE-QUESTION")
        await phone.click("Send")
        await phone.until(
            "document.querySelectorAll('.ph-msg').length >= 2"
            " && !document.body.innerText.includes('Stop reply')"
        )
        answer = await phone.evaluate("[...document.querySelectorAll('.ph-md')].at(-1).innerText")
        assert answer
        await phone.fill("#ph-draft", "PRIVATE-DRAFT")
        for name in ("Tasks", "Coding", "Flows", "Status", "Chats"):
            await phone.click(name)
        assert any(b" /v1/op/chats.read " in head for head in heads)

        async def nothing_private(session: list[str]) -> None:
            rest = await only_page_files(phone, folder, session)
            assert "PRIVATE" not in rest and answer not in rest

        await nothing_private(["studio-binding"])
        await phone.click("Sign out")
        await phone.text("Sign in with passkey")
        await nothing_private([])
        assert "PRIVATE" not in await phone.evaluate("document.documentElement.outerHTML")
        assert phone.problems == []


async def test_real_chrome_update_never_mixes_two_versions(tmp_path: Path) -> None:
    needs_chrome()
    folder = tmp_path / "web"
    shutil.copytree(PHONE, folder)
    marked(folder, 1)
    go, asked, awake = asyncio.Event(), asyncio.Event(), asyncio.Event()
    go.set()
    awake.set()

    async def hold(head: bytes) -> None:
        if head.startswith(b"GET /sw.js "):
            asked.set()
            await go.wait()
        if head.startswith(b"GET / "):
            await awake.wait()

    silent = asyncio.Event()
    async with studio(tmp_path, folder, gate=hold, silent=silent) as (item, tab):

        async def versions(page: Page) -> dict[str, object]:
            """The version of every part that this page is made of."""
            await page.until("window.__version && document.readyState === 'complete'")
            manifest = json.loads((await page.command("Page.getAppManifest"))["data"])
            return {
                "script": await page.evaluate("window.__version"),
                "style": await page.evaluate(
                    "+getComputedStyle(document.documentElement).getPropertyValue('--version')"
                ),
                "manifest": int(manifest["name"].split()[1]),
                "favicon": await page.evaluate(
                    "fetch('/favicon.svg').then((r) => r.text())"
                    ".then((t) => +t.match(/<!-- (\\d) -->/)[1])"
                ),
                "icon": await page.evaluate(
                    "fetch('/icon-192.png').then((r) => r.text()).then((t) => +t.at(-1))"
                ),
            }

        def all_of(version: int) -> dict[str, object]:
            return dict.fromkeys(("script", "style", "manifest", "favicon", "icon"), version)

        async def saved(page: Page) -> dict[str, dict[str, str]]:
            return (await page.evaluate(EVERYTHING_STORED))["caches"]

        phone = await tab()
        await _pair_and_sign_in(item, phone)
        await worker_ready(phone)
        assert await versions(phone) == all_of(1)
        assert list((await saved(phone)).values()) == [shell_of(folder)]

        # The laptop gets a new version while the app stays open. The new worker is held back, so
        # that the old one is still in charge when the new page is opened.
        await item.controller.turn_off()
        marked(folder, 2)
        await item.on()
        assert await phone.evaluate("window.__version") == 1  # The open page is left alone.
        go.clear()
        asked.clear()

        # The laptop is slow only for the page itself, so the saved page of version 1 opens. Its
        # manifest and icons must then be the saved ones too, although the laptop answers again.
        awake.clear()
        slow = await tab()
        await slow.command("Page.navigate", url=PHONE_ORIGIN + "/")
        assert await versions(slow) == all_of(1)
        awake.set()

        second = await tab()
        await second.command("Page.navigate", url=PHONE_ORIGIN + "/")
        assert await versions(second) == all_of(2)
        async with asyncio.timeout(15):
            await asked.wait()

        # The new worker takes over. Nothing of the old version is left.
        go.set()
        wanted = shell_of(folder)
        async with asyncio.timeout(20):
            while list((await saved(second)).values()) != [wanted]:
                await asyncio.sleep(0.1)
        assert await phone.evaluate("window.__version") == 1
        for page in (second, phone):
            await page.command("Page.reload")
            await page.until("window.__version === 2")
            assert await versions(page) == all_of(2)

        # Without the laptop, the saved page is version 2 in every part.
        silent.set()
        await second.command("Page.reload")
        await second.text("Laptop offline", 25)
        assert await second.evaluate("window.__version") == 2
        assert await versions(second) == all_of(2)


async def test_real_chrome_standalone_layout_keyboard_and_back(tmp_path: Path) -> None:
    needs_chrome()
    folder = tmp_path / "web"
    shutil.copytree(PHONE, folder)
    async with studio(tmp_path, folder) as (item, tab):
        phone = await tab()
        await _pair_and_sign_in(item, phone)
        # Without viewport-fit=cover, Chrome keeps the page out of the notch and the bars.
        view = await phone.evaluate("document.querySelector('meta[name=viewport]').content")
        assert "viewport-fit" not in view

        # The page is dark on a dark phone, and the status bar has the color of the page.
        colors = {}
        for scheme in ("light", "dark"):
            await phone.command(
                "Emulation.setEmulatedMedia",
                features=[{"name": "prefers-color-scheme", "value": scheme}],
            )
            colors[scheme] = await phone.evaluate(
                "(() => { const rgb = (c) => { const e = document.createElement('i');"
                " document.body.append(e); e.style.color = c;"
                " const v = getComputedStyle(e).color; e.remove(); return v; };"
                " return [getComputedStyle(document.body).backgroundColor,"
                " rgb([...document.querySelectorAll('meta[name=theme-color]')]"
                " .find((m) => matchMedia(m.media).matches)?.content)]; })()"
            )
        assert colors == {
            "light": ["rgb(238, 242, 250)"] * 2,
            "dark": ["rgb(12, 16, 27)"] * 2,
        }
        await _check_layouts(phone, "chats")
        await phone.click("PRIVATE-TITLE")
        await phone.text("Revision")
        await _check_layouts(phone, "chat")

        # Keyboard open: about half of a small screen is left.
        await phone.size(360, 320)
        await phone.fill("#ph-draft", "Hello")
        for part in ("#ph-draft", ".ph-composer .ai-btn--primary"):
            assert await phone.evaluate(
                f"(() => {{ const e = document.querySelector({json.dumps(part)});"
                " e.scrollIntoView({ block: 'nearest' }); const r = e.getBoundingClientRect();"
                " return r.top >= 0 && r.bottom <= visualViewport.height"
                " && e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + 8)); })()"
            ), part
        assert await phone.evaluate(
            "[...document.querySelectorAll('ph-root *')]"
            ".every((e) => !['fixed', 'sticky'].includes(getComputedStyle(e).position))"
        )
        await phone.size(412, 915)

        # Back leaves the open chat, as "Back to chats" does.
        await press_back(phone)
        await phone.until("!document.querySelector('#ph-draft')", 5)
        await phone.text("PRIVATE-TITLE")
        await phone.click("PRIVATE-TITLE")
        await phone.until("document.querySelector('#ph-draft')?.value === 'Hello'")
        assert phone.problems == []


def windows_traces() -> set[str]:
    """Everything that Chrome can add to Windows for an installed app."""
    roaming, home = Path(os.environ["APPDATA"]), Path(os.environ["USERPROFILE"])
    found = {
        str(path)
        for place in (
            roaming / "Microsoft/Windows/Start Menu/Programs",
            roaming / "Microsoft/Internet Explorer/Quick Launch",
        )
        for path in place.rglob("*.lnk")
    }
    found |= {str(path) for path in (home / "Desktop").glob("*.lnk")}
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    ) as key:
        found |= {winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])}
    return found


async def test_real_chrome_installs_opens_updates_and_removes_the_app(tmp_path: Path) -> None:
    if os.environ.get("STAGE6_INSTALL") != "1":
        pytest.skip("Adds the app to the Start menu for a moment. Turn on with STAGE6_INSTALL=1.")
    needs_chrome()
    folder = tmp_path / "web"
    shutil.copytree(PHONE, folder)
    marked(folder, 1)
    before, app = windows_traces(), PHONE_ORIGIN + "/"
    async with studio(tmp_path, folder, "--enable-devtools-pwa-handler") as (item, tab):
        phone = await tab()
        await _pair_and_sign_in(item, phone)
        await worker_ready(phone)

        async def opened() -> Page:
            async def pages() -> dict[str, str]:
                found = (await phone.command("Target.getTargets"))["targetInfos"]
                return {t["targetId"]: t["url"] for t in found if t["type"] == "page"}

            known = await pages()
            await phone.command("PWA.launch", manifestId=app)
            async with asyncio.timeout(15):
                while not (
                    new := {k for k, url in (await pages()).items() if url == app} - {*known}
                ):
                    await asyncio.sleep(0.1)
            port = (tmp_path / "chrome/DevToolsActivePort").read_text().split()[0]
            address = f"ws://127.0.0.1:{port}/devtools/page/{new.pop()}"
            window = Page(await connect(address, proxy=None, max_size=None))
            for domain in ("Page", "Runtime", "Log"):
                await window.command(domain + ".enable")
            # The app uses the pairing of the browser, with a sign-in of its own.
            await window.text("Sign in with passkey")
            assert await window.evaluate("matchMedia('(display-mode: standalone)').matches")
            assert window.problems == []
            return window

        try:
            await phone.command("PWA.install", manifestId=app, installUrlOrBundleUrl=app)
            await phone.command("PWA.getOsAppState", manifestId=app)
            await phone.command(
                "PWA.changeAppUserSettings", manifestId=app, displayMode="standalone"
            )
            async with asyncio.timeout(20):
                while not (added := windows_traces() - before):
                    await asyncio.sleep(0.2)
            print("Added to Windows:", sorted(added))
            window = await opened()
            assert await window.evaluate("window.__version") == 1
            await window.socket.close()

            await item.controller.turn_off()
            marked(folder, 2)
            await item.on()
            window = await opened()
            assert await window.evaluate("window.__version") == 2
            manifest = (await window.command("Page.getAppManifest"))["data"]
            assert json.loads(manifest)["name"] == "Version 2"
            await window.socket.close()
        finally:
            try:
                await phone.command("PWA.uninstall", manifestId=app)
            finally:  # Also after a failure, so that nothing stays behind unseen.
                for _ in range(100):
                    if not (left := windows_traces() - before):
                        break
                    await asyncio.sleep(0.2)
                print("Left in Windows, remove by hand:", sorted(left))
        with pytest.raises(AssertionError, match="Unknown web-app"):
            await phone.command("PWA.getOsAppState", manifestId=app)
        assert windows_traces() == before
        # The browser page still works, and the phone is still paired.
        await phone.command("Page.navigate", url=app)
        await phone.text("Sign in with passkey")
