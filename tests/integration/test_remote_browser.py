"""Pair, sign in, stream and revoke in a real Chrome with both production Angular builds.

REAL here: Chrome, its WebAuthn, WebCrypto and IndexedDB, the core, the pipe and the gateway.
SIMULATED: the phone (a phone-size page with a virtual authenticator), Tailscale (a local HTTPS
proxy that adds the same headers) and the service account. This is never a real-phone result.
"""

import asyncio
import json
import os
import shutil
import ssl
import subprocess
from base64 import b64encode
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from cryptography.x509.oid import NameOID
from remote_fixture import LOGIN, rig
from test_http_chat import TOKEN
from websockets.asyncio.client import connect

from ai_assistant.api.app import create_app
from ai_assistant.config import Settings
from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.storage.database import Database

ROOT = Path(__file__).resolve().parents[2]
STUDIO = ROOT / "frontend/dist/ai-assistant/browser"
PHONE = ROOT / "frontend/dist/phone/browser"
CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
SIZES = ((360, 640), (412, 915), (915, 412))
CHECKS = """(() => {
  const seen = (e) => e.getClientRects().length > 0;
  const buttons = [...document.querySelectorAll('ph-root button')].filter(seen);
  return {
    wide: document.documentElement.scrollWidth > innerWidth,
    small: buttons.filter((b) => b.getBoundingClientRect().height < 44).map((b) => b.textContent),
    unnamed: buttons.filter((b) => !b.textContent.trim()).length,
    headings: document.querySelectorAll('h1').length,
    main: document.querySelectorAll('main').length,
    lang: document.documentElement.lang,
    title: document.title,
    inline: document.querySelectorAll('[style], style').length,
  };
})()"""
# WCAG contrast of all visible text against the nearest painted background.
CONTRAST = """(() => {
  const parse = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return m; };
  const light = ([r, g, b]) => [r, g, b].map((v) => v / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const back = (e) => {
    for (; e; e = e.parentElement) {
      const c = parse(getComputedStyle(e).backgroundColor);
      if (c.length === 3 || c[3] === 1) return c;
    }
    return [255, 255, 255];
  };
  return [...document.querySelectorAll('ph-root *')]
    .filter((e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()))
    .filter((e) => getComputedStyle(e).color.startsWith('rgb') && !e.disabled)
    .map((e) => {
      const [a, b] = [light(parse(getComputedStyle(e).color)), light(back(e))];
      return [(Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), e.textContent.trim()];
    }).filter(([ratio]) => ratio < 4.5);
})()"""


class Page:
    """One Chrome tab. Every console error and policy violation is kept."""

    def __init__(self, socket) -> None:
        self.socket, self.sequence, self.problems = socket, 0, []

    async def command(self, method: str, **params: object) -> dict:
        self.sequence += 1
        await self.socket.send(
            json.dumps({"id": self.sequence, "method": method, "params": params})
        )
        async with asyncio.timeout(15):
            while True:
                message = json.loads(await self.socket.recv())
                self.note(message)
                if message.get("id") == self.sequence:
                    assert "error" not in message, (method, message["error"])
                    return message["result"]

    def note(self, message: dict) -> None:
        params = message.get("params", {})
        if message.get("method") == "Runtime.exceptionThrown":
            self.problems.append(json.dumps(params)[:500])
        if message.get("method") == "Runtime.consoleAPICalled" and params["type"] in (
            "error",
            "warning",
            "assert",
        ):
            self.problems.append(json.dumps(params["args"])[:500])
        if message.get("method") == "Log.entryAdded":
            entry = params["entry"]
            # Chrome's advice to offer RSA as well. Only ES256 is accepted here on purpose.
            if entry["level"] in ("error", "warning") and "pubKeyCredParams" not in entry["text"]:
                self.problems.append(f"{entry['text']} {entry.get('url', '')}")

    async def evaluate(self, expression: str):
        reply = await self.command(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
        )
        assert "exceptionDetails" not in reply, reply
        return reply["result"].get("value")

    async def until(self, expression: str, seconds: float = 15) -> None:
        try:
            async with asyncio.timeout(seconds):
                while not await self.evaluate(expression):
                    await asyncio.sleep(0.05)
        except TimeoutError:
            text = await self.evaluate("document.body.innerText")
            raise AssertionError((expression, text, self.problems)) from None

    async def text(self, wanted: str, seconds: float = 15) -> None:
        await self.until(f"document.body.innerText.includes({json.dumps(wanted)})", seconds)

    async def click(self, text: str) -> None:
        await self.until(
            "(() => { const b = [...document.querySelectorAll('button')]"
            f".find((x) => x.textContent.includes({json.dumps(text)}) && !x.disabled);"
            "b?.click(); return !!b; })()"
        )

    async def fill(self, selector: str, value: str) -> None:
        find = f"document.querySelector({json.dumps(selector)})"
        await self.until(f"!!{find}")
        await self.evaluate(f"{find}.focus()")
        await self.command("Input.insertText", text=value)

    async def size(self, width: int, height: int) -> None:
        await self.command(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=2,
            mobile=True,
        )


def certificate(folder: Path) -> tuple[ssl.SSLContext, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Studio test")])
    now = datetime.now(UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(PHONE_HOST)]), False)
        .sign(key, SHA256())
    )
    both = folder / "test-certificate"
    both.write_bytes(
        key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        + made.public_bytes(Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(both)
    public = key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    return context, b64encode(sha256(public).digest()).decode()


async def imitate_serve(
    folder: Path,
    gateway: int,
    open_now: set | None = None,
    silent: asyncio.Event | None = None,
    gate: Callable[[bytes], Awaitable[None]] | None = None,
):
    """HTTPS in front of the gateway, with the headers that Tailscale Serve sets. ``open_now``
    receives the phone's open connections, so that a test can cut them. After ``silent`` nothing
    answers and nothing fails, as when the laptop sleeps or its firewall drops the packets.
    ``gate`` sees the head of every request and can hold it back."""
    context, pin = certificate(folder)

    async def visit(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if open_now is not None:
            open_now.add(writer)
        try:
            head = (await reader.readuntil(b"\r\n\r\n"))[:-2]
            if silent is not None and silent.is_set():
                await reader.read()  # Until the browser gives up.
                writer.close()
                return
            if gate is not None:
                await gate(head)
            kept = [
                line
                for line in head.split(b"\r\n")
                if not line.lower().startswith((b"x-forwarded-", b"tailscale-", b"connection:"))
            ]
            added = (
                f"X-Forwarded-Host: {PHONE_HOST}\r\nX-Forwarded-Proto: https\r\n"
                f"X-Forwarded-For: 100.64.0.2\r\nTailscale-User-Login: {LOGIN}\r\n"
                "Tailscale-User-Name: Owner\r\nTailscale-Headers-Info: x\r\n\r\n"
            )
            inner, outer = await asyncio.open_connection("127.0.0.1", gateway)
            outer.write(b"\r\n".join(kept) + added.encode())

            async def copy(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
                try:
                    while part := await source.read(65536):
                        target.write(part)
                        await target.drain()
                except OSError:
                    pass
                target.close()

            await asyncio.gather(copy(inner, writer), copy(reader, outer))
        except (OSError, asyncio.IncompleteReadError):
            writer.close()

    server = await asyncio.start_server(visit, "127.0.0.1", 0, ssl=context)
    return server, server.sockets[0].getsockname()[1], pin


@asynccontextmanager
async def chrome(folder: Path, rules: str, pin: str, *flags: str):
    profile = folder / "chrome"
    process = subprocess.Popen(
        [
            str(CHROME),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--disable-extensions",
            "--no-proxy-server",
            f"--host-resolver-rules={rules}",
            f"--ignore-certificate-errors-spki-list={pin}",
            "--remote-debugging-port=0",
            f"--user-data-dir={profile}",
            *flags,
            "about:blank",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(30):
            port_file = profile / "DevToolsActivePort"
            while not port_file.exists() or len(port_file.read_text().splitlines()) < 2:
                await asyncio.sleep(0.05)
        port, path = port_file.read_text().splitlines()[:2]
        async with connect(f"ws://127.0.0.1:{port}{path}", proxy=None, max_size=None) as main:
            browser = Page(main)
            tabs = []

            async def tab() -> Page:
                target = await browser.command("Target.createTarget", url="about:blank")
                address = f"ws://127.0.0.1:{port}/devtools/page/{target['targetId']}"
                page = Page(await connect(address, proxy=None, max_size=None))
                tabs.append(page)
                for domain in ("Page", "Runtime", "Log", "Network"):
                    await page.command(domain + ".enable")
                return page

            try:
                yield tab
            finally:
                for page in tabs:
                    await page.socket.close()
    finally:
        process.kill()
        # Only against hanging. On a busy laptop, Windows needs more than ten seconds to end Chrome.
        process.wait(60)


async def test_real_chrome_pairs_signs_in_streams_and_is_revoked(tmp_path: Path) -> None:
    if os.environ.get("P104_RUN_BROWSER_FIXTURE") != "1" or not CHROME.is_file():
        pytest.skip("Real browser tests are turned on with P104_RUN_BROWSER_FIXTURE=1.")
    assert STUDIO.is_dir() and PHONE.is_dir(), "Run npm run build first."
    page_folder = tmp_path / "web"
    shutil.copytree(PHONE, page_folder)
    settings = Settings(
        app_env="test", default_model_provider="mock", local_api_token=TOKEN, ui_frontend="angular"
    )
    with Database.open() as database:
        async with rig(stage=2, phones=True, web=str(page_folder)) as item:
            links: list[str] = []
            begin = item.phones.start_pairing
            item.phones.start_pairing = lambda: links.append(begin()[0]) or (links[-1], 60)
            app = create_app(settings, database, remote=item.controller, angular_dist_dir=STUDIO)
            core = uvicorn.Server(
                uvicorn.Config(
                    app, "127.0.0.1", 0, log_level="error", ws="none", proxy_headers=False
                )
            )
            serving = asyncio.create_task(core.serve())
            while not core.started:
                await asyncio.sleep(0.05)
            core_port = core.servers[0].sockets[0].getsockname()[1]
            tunnel, tunnel_port, pin = await imitate_serve(tmp_path, item.port)
            rules = (
                f"MAP 127.0.0.1:8000 127.0.0.1:{core_port}, "
                f"MAP {PHONE_HOST}:443 127.0.0.1:{tunnel_port}, MAP * ~NOTFOUND"
            )
            try:
                async with chrome(tmp_path, rules, pin) as tab:
                    await _journey(item, app, links, await tab(), await tab(), await tab())
            finally:
                tunnel.close()
                core.should_exit = True
                await serving


async def _journey(item, app, links, studio: Page, phone: Page, stranger: Page) -> None:
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(
        transport=ASGITransport(app, client=("127.0.0.1", 1)), base_url="http://127.0.0.1:8000"
    ) as http:
        reply = await http.post(
            "/api/v1/auth/pairings", json={}, headers={"Authorization": f"Bearer {TOKEN}"}
        )
    await studio.command("Page.navigate", url="http://127.0.0.1:8000/")
    await studio.click("Create owner")
    await studio.fill("#ai-pairing-code", reply.json()["code"])
    await studio.fill("#owner-password", "fixture passphrase for owner")
    await studio.click("Create owner")
    await studio.until("!!document.querySelector('a[href=\"/settings\"]')")
    await studio.evaluate("document.querySelector('a[href=\"/settings\"]').click()")
    await studio.text("No phone is paired. Turn remote access on to pair one.")
    await studio.click("Turn on for 12 hours")
    await studio.text("Address for your phone: " + PHONE_ORIGIN)
    await studio.text("h 0 min left")

    async def layouts(name: str) -> None:
        for width, height in SIZES:
            await phone.size(width, height)
            for scheme in ("light", "dark"):
                await phone.command(
                    "Emulation.setEmulatedMedia",
                    features=[{"name": "prefers-color-scheme", "value": scheme}],
                )
                await asyncio.sleep(0.25)  # Colour changes are animated.
                assert await phone.evaluate(CONTRAST) == [], (name, scheme)
            assert await phone.evaluate(CHECKS) == {
                "wide": False,
                "small": [],
                "unnamed": 0,
                "headings": 1,
                "main": 1,
                "lang": "en",
                "title": "Studio phone",
                "inline": 0,
            }, name

    await phone.command("WebAuthn.enable")
    await phone.command(
        "WebAuthn.addVirtualAuthenticator",
        options={
            "protocol": "ctap2",
            "transport": "internal",
            "hasUserVerification": True,
            "isUserVerified": True,
            "hasResidentKey": True,
        },
    )
    await phone.size(*SIZES[1])
    await phone.command("Page.navigate", url=PHONE_ORIGIN + "/")
    await phone.text("This phone is not paired")
    await layouts("unpaired")

    # Pair.
    await studio.click("Pair a phone")
    await studio.until("!!document.querySelector('svg.ai-remote-qr path')?.getAttribute('d')")
    assert not await studio.evaluate("document.documentElement.outerHTML.includes('#pair=')")
    await phone.command("Page.navigate", url=links[-1])
    await phone.text("Pair this phone")
    assert await phone.evaluate("location.href") == PHONE_ORIGIN + "/"
    await layouts("ready")
    await phone.command("Page.bringToFront")  # Chrome gives passkeys only to this tab.
    await phone.click("Create passkey")
    await phone.text("Compare the number")
    number = await phone.evaluate("document.querySelector('.ph-number').textContent.trim()")
    await studio.text(number)
    await layouts("compare")
    await studio.click("Yes, pair this phone")
    await studio.text("Not signed in.")
    await phone.text("Use your passkey to sign in.")
    # The laptop refuses it in Stage 2, so the page must not offer it.
    assert await phone.evaluate("document.body.innerText.includes('Emergency Stop')") is False
    await layouts("signed out")

    # Sign in.
    await phone.command("Page.bringToFront")  # Chrome gives passkeys only to this tab.
    await phone.click("Sign in with passkey")
    await phone.text("Time left until remote access ends")
    await layouts("connected")
    await studio.text("Signed in now.")
    assert await phone.evaluate("document.cookie") == ""  # HttpOnly.
    cookies = (await phone.command("Network.getCookies", urls=[PHONE_ORIGIN]))["cookies"]
    assert [
        (c["name"], c["secure"], c["httpOnly"], c["sameSite"], c["path"], c["domain"])
        for c in cookies
    ] == [("__Host-studio-remote", True, True, "Strict", "/", PHONE_HOST)]
    # The private key cannot be read out of the browser.
    assert await phone.evaluate("""(async () => {
      const db = await new Promise((r) => { const o = indexedDB.open('studio-phone');
        o.onsuccess = () => r(o.result); });
      const saved = await new Promise((r) => { const q = db.transaction('device')
        .objectStore('device').get('device'); q.onsuccess = () => r(q.result); });
      db.close();
      const tries = ['pkcs8', 'jwk'].map((f) => crypto.subtle.exportKey(f, saved.key)
        .then(() => 'read', () => 'refused'));
      return [saved.key.extractable, ...await Promise.all(tries)];
    })()""") == [False, "refused", "refused"]
    # A reload keeps the session.
    await phone.command("Page.reload")
    await phone.text("Time left until remote access ends")

    # A copy of the cookie and of the session half, in a page without the device key.
    binding = await phone.evaluate("sessionStorage.getItem('studio-binding')")
    codes = await phone.evaluate(f"""Promise.all([
      ['remote.sign_out', {{}}], ['remote.test_stream', null],
    ].map(([name, body]) => fetch('/v1/op/' + name, {{ method: 'POST',
      headers: {{ 'Content-Type': 'application/json', 'X-Studio-Binding': '{binding}' }},
      body: JSON.stringify({{ params: {{}}, body }}) }}).then((r) => r.status)))""")
    assert codes == [401, 401]
    phone.problems = [p for p in phone.problems if "status of 401" not in p]

    # Another website cannot use the session (T07), and the page cannot be framed.
    await stranger.command("Page.navigate", url="http://127.0.0.1:8000/health")
    await stranger.until("document.readyState === 'complete'")
    assert await stranger.evaluate(
        f"fetch('{PHONE_ORIGIN}/v1/op/remote.sign_out', {{ method: 'POST', body: '{{}}', "
        "mode: 'no-cors', credentials: 'include' }).then((r) => r.type, () => 'blocked')"
    ) in ("blocked", "opaque")

    # Stream, then revoke at the laptop.
    await phone.click("Start test stream")
    await phone.text("Received: 2")
    await studio.text("Open streams: 1")
    await studio.click("Remove phone")
    await phone.text("The session has ended. Sign in again.", 2.5)
    await studio.text("No phone is paired.")
    # The stream that was cut on purpose, and the refusal that follows.
    expected = ("status of 401", "ERR_INCOMPLETE_CHUNKED_ENCODING")
    phone.problems = [p for p in phone.problems if not any(e in p for e in expected)]
    await phone.command("Page.bringToFront")  # Chrome gives passkeys only to this tab.
    await phone.click("Sign in with passkey")
    await phone.text("The laptop has removed this phone.")
    phone.problems = [p for p in phone.problems if "status of 409" not in p]
    await layouts("removed")

    # Off.
    await studio.click("Turn off")
    await studio.text("Turn on for 12 hours")
    assert phone.problems == []
    assert studio.problems == []


async def test_real_page_files_have_fixed_names_and_a_strict_policy() -> None:
    async with rig(stage=2, phones=True) as item:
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

        status, headers, body = await get("/", **{"Sec-Fetch-Site": "none"})
        assert status == 200 and body.startswith(b"<!doctype html>")
        lower = {name.lower(): value for name, value in headers.items()}
        policy = lower["content-security-policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy
        assert "frame-ancestors 'none'" in policy
        assert lower["x-frame-options"] == "DENY" and lower["cache-control"] == "no-store"
        assert (await get("/main-TEST.js"))[1]["Content-Type"].startswith("text/javascript")
        for path in (
            "/index.html",
            "/..%2f..%2fserver.py",
            "/../server.py",
            "//main-TEST.js",
            "/main-TEST.js?x=1",
            "/MAIN-TEST.js",
            "/gateway.json",
            "/C:/Windows/win.ini",
        ):
            assert (await get(path))[0] == 404, path
        assert (await get("/", Host="127.0.0.1"))[0] == 400
        assert (await get("/", **{"Tailscale-Funnel-Request": "?1"}))[0] == 400
        assert (await get("/main-TEST.js", **{"Sec-Fetch-Site": "cross-site"}))[0] == 403
        for _ in range(130):
            status = (await get("/main-TEST.js"))[0]
        assert status == 429
        assert (await item.http("GET", "/v1/status"))[0] == 200  # An own allowance.
