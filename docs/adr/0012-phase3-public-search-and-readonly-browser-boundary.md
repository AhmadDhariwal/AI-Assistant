# ADR-0012: Public search, pinned-IP HTTP retrieval, and fixture-only read-only Chromium boundary

Status: **Accepted**, owner authorization 2026-12-21, P3-03A.
Supersedes: nothing. Extends [ADR-0011](0011-hardened-central-hybrid.md) and the P3-02
offline retrieval boundary without changing Phase 2 production restrictions, database
schema (v3), or locked dependencies.

## 1. Context

P3-02 delivered offline workspace text and synthetic/public fixture retrieval with
`ExternalRetrievalGate` failing closed (`RETRIEVAL_EXTERNAL_DISABLED`) for all four
external research adapters (`public_search`, `public_browser`, `authenticated_site`,
`chatgpt_browser`), while `Settings.allow_browser_automation` remained unconditionally
blocked.

P3-03A authorizes provider-neutral public search and read-only browser adapter
contracts, offline deterministic implementations, and bounded verification — with
**real external network dispatch disabled**, **zero new dependencies**, **zero database
migrations**, and **zero paid API calls**.

### Technology assessment

| Option | Complexity | Reliability | Dependencies | Isolation & attack surface | Footprint (i5-8365U / 16 GB) | Cost | Windows | Decision |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Documented search APIs (`SearchAdapter`) | Low | High (structured JSON, no scraping or CAPTCHA conflicts) | 0 new (`httpx` + `pydantic` locked) | High (minimal query only, no cookies/sessions; snippets untrusted) | < 5 MB | `$0` in P3-03A (`MockSearchAdapter`) | Native | **Adopt** as provider-neutral contract |
| Controlled HTTP retrieval (`httpx` + `httpcore` + stdlib `html.parser`) | Low-moderate | High for static public docs/HTML/text; no SPA JS | 0 new (`httpx 0.29.0` locked) | Highest (no JS engine, no renderer, pinned IP, zero cookies/downloads) | ~1–5 MB, ms | `$0` | Native | **Adopt** as primary read-only public fetcher |
| Existing Chromium CDP infrastructure (anonymous pipes + `WindowsJob`) | Moderate | High for JS-rendered pages | 0 new (`websockets 17.4` locked; installed Chrome) | Supplementary controls only (see Section 4) | ~150–300 MB on demand, 1 session / 1 page | `$0` | Verified on host | **Adopt as fixture-only** pending OS isolation |
| Playwright browser automation | Moderate-high | High for multi-step interactive web apps | Adds `playwright` + Node driver + ~250–400 MB binaries | Requires same interception plus Node process tree | Higher (Node driver + browser + disk) | `$0` license, extra supply-chain/RAM/disk | Extra driver | **Defer** until interactive workflows require an ADR |

## 2. Decision

Adopt a **tiered, provider-neutral, zero-new-dependency external retrieval boundary**:

1. **Provider-neutral `SearchAdapter` protocol** with `MockSearchAdapter` (deterministic
   in-memory fixtures) and `DisabledPublicSearchAdapter` (fails closed). No paid search
   provider is selected or enabled in P3-03A.
2. **Primary read-only content retrieval (`GuardedHttpFetcher` /
   `HttpReadOnlyBrowserAdapter`)** using locked `httpx` / `httpcore` and Python 3.12
   stdlib `html.parser`, enforcing connection-time IP pinning and bounded streaming
   decompression. Real public dispatch remains hard-disabled in P3-03A.
3. **Isolated read-only Chromium CDP adapter (`IsolatedChromiumReadOnlyAdapter`)**
   reusing installed Chromium over anonymous OS pipes (`--remote-debugging-io-pipes` +
   `--remote-debugging-pipe`, zero TCP debugging port) and `WindowsJob`
   (`KILL_ON_JOB_CLOSE`). **Retained strictly as fixture-only** in P3-03A.
4. **Defer Playwright** until a future phase justifies the Node driver, separate
   browser binary distribution, and lockfile changes under a dedicated ADR.
5. **Preserve existing gates**: `ExternalRetrievalGate.validate_and_deny()` remains
   `RETRIEVAL_EXTERNAL_DISABLED`, and `Settings.allow_browser_automation` remains
   `False` and blocked.

## 3. HTTP network admission boundary

Real public HTTP admission (`PublicNetworkPolicy`) enforces all of the following:

- **Explicit owner intent and authorization**: non-expired UTC-aware `expires_at`,
  `explicit_intent=True`, `egress_approved=True`, exact allowed origin allowlist, and
  `allow_real_public_dispatch=False` in P3-03A (hard kill-switch returning
  `RETRIEVAL_EXTERNAL_DISABLED` when no offline mock transport is supplied).
- **Read-only methods only**: `GET` and `HEAD`; all mutating methods are denied.
- **Scheme and URL hygiene**: `https` only by default (`http` only if explicitly
  permitted on a public policy); denies `file:`, `data:`, `javascript:`, `chrome:`,
  `chrome-extension:`, `ftp:`, `ws:`, `wss:`, `blob:`, `about:`, `view-source:`,
  embedded userinfo (`user:pass@`), backslashes, whitespace/control chars, non-ASCII
  obfuscation, and disallowed ports (default `{443}`, or `{80, 443}` when `http` is
  explicitly enabled).
- **SSRF and DNS validation**: rejects local/internal DNS suffixes (`localhost`,
  `*.localhost`, `*.local`, `*.internal`, `*.home.arpa`, `*.lan`, `*.localdomain`) and
  resolves hostnames through an injectable resolver. Every resolved address must be
  strictly globally routable; denies IPv4/IPv6 loopback (`127.0.0.0/8`, `::1`), RFC1918
  private (`10/8`, `172.16/12`, `192.168/16`), link-local and cloud metadata
  (`169.254.0.0/16`, `fe80::/10`), CGNAT (`100.64.0.0/10`), IPv6 ULA (`fc00::/7`),
  unspecified (`0.0.0.0/8`, `::`), multicast, broadcast, documentation/benchmark/reserved
  ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`, `198.18.0.0/15`,
  `240.0.0.0/4`, `2001:db8::/32`), and unwrapped `ipv4_mapped` (`::ffff:0:0/96`),
  `sixtofour` (`2002::/16`), and `teredo` (`2001::/32`) embeddings.
- **Connection-time IP pinning without secondary DNS**: `PinnedIpNetworkBackend`
  connects the TCP socket directly to the validated `pinned_ip` without calling
  `socket.getaddrinfo` or `socket.create_connection`, while `httpcore` preserves the
  logical hostname for TLS SNI (`server_hostname`) and certificate hostname verification
  (`CERT_REQUIRED`, `check_hostname=True`).
- **Redirects, headers, and credentials**: `follow_redirects=False` always; manual
  hop-by-hop redirect loop capped at `max_redirects <= 3` (hard cap `5`), re-validating
  every `Location` against scheme, origin allowlist, DNS, and IP policy. `trust_env=False`
  ignores system proxy variables. Strips/rejects `Authorization`, `Cookie`,
  `Proxy-Authorization`, `X-Api-Key`, and configured secret values.
- **Content type, download, size, decompression, and time bounds**: allows only
  `text/html`, `application/xhtml+xml`, `text/plain`, and `text/markdown`; rejects
  `Content-Disposition: attachment` and unknown/stacked `Content-Encoding`. Bounds wire
  (`max_transferred_bytes`), incremental decompressed (`max_decompressed_bytes` via
  streaming `zlib` `max_length` aborting zip bombs immediately), aggregate bytes
  (`max_aggregate_bytes`), aggregate request count (`max_requests`), whole-operation
  monotonic deadline (`<= 15s`), and retries (`max_retries=0`).

## 4. Chromium read-only boundary (fixture-only)

`IsolatedChromiumReadOnlyAdapter` applies defense-in-depth controls:

- Anonymous CDP OS pipes (`--remote-debugging-io-pipes` + `--remote-debugging-pipe`)
  with explicit `WindowsJob` handle inheritance — **no TCP DevTools port** and no
  `DevToolsActivePort` file.
- Ephemeral fresh `--user-data-dir` temp directory outside any owner Chrome profile,
  deleted after complete job termination.
- Minimal secret-free child environment (`SystemRoot`, `TEMP`, `TMP` only — no API keys,
  `LOCAL_API_TOKEN`, or proxy variables).
- `WindowsJob` with `KILL_ON_JOB_CLOSE` (no breakaway) containing the entire Chromium
  process tree, verified empty (`active_count() == 0`) on close, timeout, cancellation,
  or Emergency Stop.
- **Network lockdown & Chrome 159 `ws://` finding**: empirical verification on
  Chrome 159.0.8154.108 confirmed that `Network.setBlockedURLs` (both `urls` and
  `urlPatterns`) returned success yet did **not** block `ws://` loopback handshakes
  when `--host-resolver-rules` excluded `127.0.0.1`, and browser-level `Fetch.enable`
  did not pause `ws://` handshakes. The adapter therefore enforces **three independent
  layers**:
  1. `--host-resolver-rules=MAP * ~NOTFOUND`, `--proxy-server=http://proxy.invalid:9`,
     and `--proxy-bypass-list=<-loopback>` so Chromium itself cannot resolve DNS or open
     direct loopback/internet/WebSocket TCP connections (verified: zero sink hits even
     without CSP).
  2. Browser-level `Fetch.enable` brokering every allowed main-document request through
     Python's `GuardedHttpFetcher` and fulfilling it via `Fetch.fulfillRequest` with a
     strict read-only CSP header (`connect-src 'none'; frame-src 'none'; worker-src
     'none'; object-src 'none'; form-action 'none'; base-uri 'none'`), while failing all
     disallowed requests and non-document subresources (`Fetch.failRequest`).
  3. `Browser.setDownloadBehavior(behavior="deny")`, `Network.setBlockedURLs(["ws://*",
     "wss://*"])` on primary page and iframes, and `Target.setAutoAttach` closing newly
     created popups, service workers, shared workers, and web workers.
- **No arbitrary JavaScript evaluation (`Runtime.evaluate` is never called)**; rendered
  DOM is extracted via `DOM.getDocument` + `DOM.getOuterHTML` and parsed deterministically
  in Python within strict byte/char caps. Login, form submission, input/clicks, purchases,
  downloads, uploads, authenticated sessions, and third-party mutations are disabled.

**Critical limitation (honest boundary statement):** CDP interception, ephemeral
profiles, stripped environments, `--host-resolver-rules`, and Windows Job Objects are
**supplementary controls, not comprehensive OS isolation**. They do not prevent a
compromised Chromium renderer/browser process from issuing raw OS sockets outside CDP,
reading files accessible to the owner account, or probing same-user processes.
Accordingly, `IsolatedChromiumReadOnlyAdapter` is **strictly fixture-only in P3-03A**:
it accepts only `FixtureLoopbackPolicy` and fails closed (`RETRIEVAL_EXTERNAL_DISABLED`)
if given `PublicNetworkPolicy`.

### Missing OS isolation requirements for P3-03B (before real public Chromium use)

1. Unprivileged OS containment (LPAC/AppContainer or disposable VM) blocking access to
   owner Chrome profiles, credential files, `.env`, local databases, and parent process
   memory/handles.
2. OS-enforced egress control (identity-scoped WFP or virtual-network egress broker)
   blocking loopback (`127.0.0.1:8000`, `127.0.0.1:11434`, unrelated local listeners),
   LAN/RFC1918, link-local metadata (`169.254.169.254`), IPv6 private ranges, and
   unapproved external destinations for the browser and all descendant processes.
3. Explicit owner approval of a bounded P3-03B live qualification scope (origins,
   request/byte/time limits, and optional search provider selection/budget).

## 5. Structurally isolated `FixtureLoopbackPolicy`

`FixtureLoopbackPolicy` is a **distinct concrete contract type** (not a flag on or
subclass of `PublicNetworkPolicy`). It:

- Permits only explicitly registered ephemeral test port(s) (`1024..65535`),
  unconditionally forbidding port `8000` (assistant API) and port `11434` (Ollama).
- Permits only `127.0.0.1` IPv4 resolution (never invokes real DNS for fixture hosts).
- Cannot be accepted by real public retrieval adapters or `ExternalRetrievalGate`.
- Blocks redirects and subresources to unlisted loopback listeners, protected ports,
  private/metadata IPs, non-HTTP schemes, and real internet hosts.

## 6. Integration with P3-02 retrieval, trust, and citations

- External results enter `src/ai_assistant/retrieval/` strictly as `authority="data_only"`
  under `TrustLabel.EXTERNAL_PUBLIC_SEARCH` and `TrustLabel.EXTERNAL_PUBLIC_BROWSER`.
- Search rankings and snippets always carry `verified_fact=False` and are never treated
  as verified factual evidence.
- `SourceIdentity` and `SourceCitation` carry `source_url` and UTC `retrieved_at`
  alongside `content_sha256` and `excerpt_sha256`.
- `verify_reply_citations()` rejects replies referencing fabricated `[src-N]` IDs not
  present in the verified `RetrievalBundle` (`RETRIEVAL_PROVENANCE_INVALID`).
- All P3-02 prompt-injection defenses (escaped `<retrieved_data>` JSON envelope,
  advisory injection-signal tagging, `tools=()`, owner/server-only routing, proposal and
  secret rejection), shared single-slot `ExecutionGate`, Emergency Stop ordering, and
  destination-bound cloud egress `Grant` requirements remain unchanged.

## 7. Consequences and residual risks

- **Positive**: zero new dependencies, zero DB migrations, deterministic offline testing
  covering IP pinning, TLS SNI/certificate verification, zip-bomb aborts, fixture
  isolation, multi-target CDP interception, and fabricated citations.
- **Residual risks**: public web content and search snippets remain untrusted and may
  contain misleading or adversarial text; client-side JS inside Chromium runs in
  Chromium's renderer sandbox; authenticated sites and ChatGPT browser sessions remain
  out of scope and disabled.
