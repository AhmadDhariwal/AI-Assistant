# P3-03B — Tavily Integration, Live Research Authorization & Research Orchestrator (Offline Acceptance)

Date: 2026-12-21. Branch: `feature/P2` · HEAD: `1cf221a68045d0b5f198be87f2a186253229c387`.
Scope: **P3-03B offline implementation and deterministic verification only — paused at the
live qualification checkpoint.** Zero new dependencies (no Tavily SDK), zero schema
migrations (schema v3), zero paid API requests, zero live external network dispatch, and
zero `.env` or Git index modifications.

**Final disposition: PASS for P3-03B offline engineering & verification (paused for
owner confirmation and `TAVILY_API_KEY` setup before live qualification).**

---

## 1. Reconciled Repository Baseline

- **Branch / HEAD**: `feature/P2` @ `1cf221a68045d0b5f198be87f2a186253229c387` (`Work on the phase P3`, committing the 12 P3-02 paths).
- **Git index preserved**: All **14 staged P3-03A paths** remain untouched in the Git index.
- **Previous baseline**: `988 passed, 1 skipped`, ADR-0012 accepted, zero new deps, zero migrations, `$30` monthly budget (`$27` operational / `$3` protected reserve).

---

## 2. Search Provider Selection

**Approved primary provider: Tavily Search API (Researcher Free Tier).**

- **Allowance & billing**: `1,000` free credits/month recurring (resets 1st of month; `basic` search = `1` credit), **no credit card required**, hard stop at limit (`$0.00` spend risk).
- **Endpoint**: pinned in code to `https://api.tavily.com/search` (`POST`).
- **Locked basic-only parameters**: `search_depth="basic"`, `topic="general"`, `auto_parameters=False`, `include_answer=False`, `include_raw_content=False`, `include_images=False`, `include_image_descriptions=False`, optional `include_domains`. Prevents dynamic 2-credit depth escalation and keeps static HTML extraction under our pinned-IP `GuardedHttpFetcher`.
- **Alternatives evaluated & rejected/deferred**: Brave Search API (mandatory card + default no-storage terms), Exa (secondary neural option), Serper.dev (unofficial SERP proxy, `$50` min pack), Google Custom Search JSON API (closed Jan 20, 2026; sunset Jan 1, 2027), Bing Web Search API (retired Aug 11, 2025).

---

## 3. Delivered Modules & Security Controls

| File | Summary |
| --- | --- |
| `src/ai_assistant/retrieval/admission.py` | `BoundSearchQuery`, `LiveResearchAuthorization` (`max_search_spend_micro_usd: Literal[0] = 0`, canonical HTTPS origins, exact query/domain/result/credit/byte/deadline binding, `binding_digest()`), `LiveResearchCreditSummary` (credits tracked separately from monetary `0`), sealed `AdmittedLiveResearchLease` (module-private `_LEASE_SEAL`), `register_live_research_authorization()`, and atomic serialized `consume_live_research_authorization()` over append-only `audit_events`. |
| `src/ai_assistant/retrieval/tavily.py` | `TavilySearchAdapter` implementing `SearchAdapter` over locked `httpx` + `PinnedIpHttpTransport`, basic-only payload, strict response validation (`_TavilyWireResponse`), safe public HTTPS hit filtering, secret scrubbing (`TAVILY_API_KEY` included), fail-closed handling for `401`/`403` (`RETRIEVAL_AUTH_FAILED`), `429`/`434` (`RETRIEVAL_QUOTA_OR_RATE_LIMITED`), `400`/`422` (`RETRIEVAL_QUERY_INVALID`), `3xx` (`RETRIEVAL_REDIRECT_DENIED`), `5xx`/timeouts (`credits_uncertain=1`, `0` retries), and `usage.credits > 1` (`RETRIEVAL_CREDIT_ESCALATION`). |
| `src/ai_assistant/retrieval/research.py` | 8-step `ResearchOrchestrator`, `ResearchRequest`, `ResearchResult`, and `build_p303b_qualification_authorization()`. Deterministic owner-authorized origin filtering (`skipped_urls`), shared budget/deadline/cancel/Emergency Stop controls, `SearchRetrievalSource` + `BrowserRetrievalSource` integration into `RetrievalOrchestrator` (`data_only`, zero tools, exact cloud `Grant` enforcement, `verify_reply_safety()`, `verify_reply_citations()`). |
| `src/ai_assistant/retrieval/network.py` | Exported `read_bounded_body`; added optional `live_lease: AdmittedLiveResearchLease | None = None` to `GuardedHttpFetcher.fetch()`. **Default `RETRIEVAL_EXTERNAL_DISABLED` preserved** whenever `live_lease is None` without a mock transport. Every redirect hop consumes from `live_lease.claim_https_request()` and stays inside `live_lease.authorization.allowed_origins`. |
| `src/ai_assistant/retrieval/browser_adapter.py` | Passed optional `live_lease` through `HttpReadOnlyBrowserAdapter.navigate()`. `IsolatedChromiumReadOnlyAdapter` remains strictly **fixture-only**. |
| `src/ai_assistant/config.py` | Added optional redacted `tavily_api_key`, `valid_tavily_api_key()`, `tavily_credential()`, `load_live_research_settings()`; registered `tavily_api_key` in `_OPTIONAL_EMPTY_FIELDS`, `protected_credentials()`, CI/desktop-probe/local-inference rejections, and cleared to `None` in `load_local_ollama_settings()` and `load_local_direct_settings()`. |
| `src/ai_assistant/llm/{privacy,adapters,local_isolation}.py`, `src/ai_assistant/api/{app,services}.py`, `.env.example` | Added `tvly-` detection to credential & rolling-stream scanners, `"TAVILY_API_KEY"` to `_SECRET_ENV_KEYS`, voice/indicator fixture rejections, and commented `# TAVILY_API_KEY=` documentation in `.env.example`. |
| `tests/integration/test_research_p303b.py` | 10 deterministic offline tests covering credential isolation, Tavily basic-only contract, error/credit-escalation handling, durable single-use auth + concurrent replay race + forgery/tamper/CI/stop checks, narrow live HTTPS lease admission, 8-step `ResearchOrchestrator`, prompt injection, cloud egress denial, cancellation, Chromium fixture-only guard, and P3-03B qualification dry run. |

---

## 4. Verification Results & Durations

| Check | Result | Duration |
| --- | --- | ---: |
| Focused P3-03B + P3-03A + P3-02 (`test_research_p303b.py`, `test_external_retrieval.py`, `test_retrieval.py`, `P104_RUN_BROWSER_FIXTURE=1`) | **79 passed** (`10` new + `35` P3-03A + `34` P3-02) | `9.12s` |
| Ruff check (`src tests`) | **All checks passed!** | — |
| Ruff format (`src tests`) | **154 files already formatted** | — |
| Mypy (`src`) | **Success: no issues found in 100 source files** | — |
| Offline dependency lock (`uv lock --check --offline`) | **Resolved 93 packages** | `1ms` |
| `git diff --check` | **exit 0** (existing LF/CRLF notices only) | — |
| Consolidated offline regression (`P104_RUN_BROWSER_FIXTURE=1`, excluding `test_authenticated_fixture.py`) | **996 passed, 1 skipped, 2 failed** *(only external port-8000 contention)* | `283.28s` (`4m43s`) |

**Environment observation on the 2 failures** (not code regressions):
- `tests/integration/test_local_launcher.py::test_real_local_launcher_pairs_and_stops_with_redirected_stdin[powershell5]` and `[pwsh7]` failed at `probe.bind(("127.0.0.1", 8000))` (`WinError 10048`).
- Read-only check confirmed `python.exe` PID `40180` (started `2026-12-21 01:32:08`) is currently listening on `127.0.0.1:8000`. It was **not** terminated.
- Every other test in the 998-test suite (`988 + 10 = 998`) passed, including `test_powershell_launcher_pairing_and_expired_renewal_e2e[powershell5/pwsh7]`, all browser chat tests, all P3-02/P3-03A/P3-03B tests, and all storage/ledger/security tests.

---

## 5. Chromium Disposition & OS-Isolation Requirements

- `IsolatedChromiumReadOnlyAdapter` stays strictly **fixture-only** (`FixtureLoopbackPolicy` only; `PublicNetworkPolicy` -> `RETRIEVAL_EXTERNAL_DISABLED`).
- Missing requirements before enabling real public Chromium browsing (unchanged from ADR-0012):
  1. Unprivileged OS containment (zero-network-capability Windows LPAC/AppContainer or disposable VM; fallback least-privilege account + WFP if Chrome's internal sandbox conflicts with nested LPAC) blocking owner Chrome profiles, `.env`/credentials, `data/assistant.db`, and parent process handles/memory.
  2. OS-enforced egress denial for loopback (`8000`, `11434`, unlisted listeners), LAN/RFC1918, `169.254.169.254`, IPv6 private ranges, and unapproved destinations across all descendant processes.

---

## 6. Live Qualification Checkpoint (Awaiting Owner Approval)

### Secure local `TAVILY_API_KEY` setup (do NOT paste the key in chat)
1. Ensure your Tavily account is on the **Researcher Free Tier** (`1,000` credits/mo, no credit card, pay-as-you-go disabled, auto top-ups disabled).
2. In your local trusted editor (no screen sharing/recording), add this line to `D:\AI-Assistant\.env`:
   ```text
   TAVILY_API_KEY=tvly-your-actual-key-here
   ```
3. Confirm `.env` remains owner-ACL restricted and Git-ignored. Do not modify `ALLOW_BROWSER_AUTOMATION=false`.

### Exact pending bounded live qualification scope
- **Provider & endpoint**: Tavily Search API (`POST https://api.tavily.com/search`, `search_depth="basic"`, `auto_parameters=False`, `include_answer=False`, `include_raw_content=False`, `include_images=False`).
- **Queries (synthetic public docs only, max 2 searches / 2 credits)**:
  1. `"Python 3.12 sqlite3 WAL journal mode documentation"` (`allowed_domains=("docs.python.org",)`, `max_results=3`)
  2. `"PEP 695 type parameter syntax Python"` (`allowed_domains=("peps.python.org", "docs.python.org")`, `max_results=3`)
- **Static HTTPS fetches**: max **3 requests total including redirects**, exact approved origins `("https://docs.python.org", "https://peps.python.org")`, `256 KiB` wire / `256 KiB` decompressed / `512 KiB` aggregate caps.
- **Retries / fallback / deadline**: `0` retries, `0` fallback, `60s` max overall deadline.
- **Cost & runtime restrictions**: **`$0.00` monetary expenditure**, **0 paid LLM inference** (`mock` only), **0 Chromium browsing**, fresh single-use UUID v4 `LiveResearchAuthorization` registered and consumed atomically in `data/assistant.db`.

**Paused here.** Waiting for explicit owner confirmation to execute the live qualification after `TAVILY_API_KEY` is configured locally.
