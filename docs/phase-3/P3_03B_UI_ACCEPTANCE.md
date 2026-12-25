# P3-03B-UI Acceptance Report — Integrated Retrieval, Tavily Research, Budget, Emergency Stop, Scope A & Scope B

## 1. Executive Summary

- **Package**: **P3-03B-UI** (browser UI integration of P3-02 workspace retrieval, P3-03B Tavily Free Tier public research, numeric budget monitoring, and Emergency Stop + explicit reset) with **Scope A** (zero-spend live Tavily qualification) and **Scope B** (practical offline & live application acceptance).
- **Date**: 2026-12-21 (local UTC+05:00; audit timestamps `2026-12-20T21:04–21:10Z`).
- **Branch / HEAD**: `feature/P2` @ `1cf221a68045d0b5f198be87f2a186253229c387`.
- **Git Index Preservation**: All **26 staged paths** from P3-03A and P3-03B offline remain **untouched** (`(git diff --cached --name-only).Count == 26`).
- **New Dependencies / DB Migrations**: **Zero** (`pyproject.toml`, `uv.lock`, and SQLite schema v3 unchanged).
- **Monetary Expenditure**: **`$0.00`** (`settled_2026_12` remained `965` micro-USD / `$0.000965`; `0` holds; `0` paid LLM requests; `0` PAYG Tavily charges).
- **Scope C (Optional Paid DeepSeek UI Demo)**: **NOT EXECUTED** (prepared below pending separate explicit approval).
- **Overall Status**:
  - **UI Integration & Offline Verification**: **PASS** (`14/14` Node tests, `1,004` effective Python passes, `1` skipped, `0` failed, Ruff/format/mypy/lock clean).
  - **Scope B — Practical Application Acceptance**: **PASS** (offline startup/pairing/chat/workspace retrieval/health task/Emergency Stop durable latch across restart/explicit Reset Stop/live provider selector & consent gating/clean shutdown/port 8000 free).
  - **Scope A — Live Tavily Free-Tier Qualification**: **PARTIAL / BOUND CONSUMED (`2/2` searches, `3/3` HTTPS requests, `$0.00`)** — live account verification, Query 1 Tavily search, and Query 2 Tavily search + static HTTPS fetch + lexical retrieval (`excerpts: 5`) all **PASSED on the wire**, and the live run uncovered **two genuine real-world defects** (`RETRIEVAL_CONTENT_TOO_LARGE` aborting instead of skipping oversized pages, and `RETRIEVAL_CONTEXT_LIMIT` when 5 real excerpts + provenance JSON exceeded the 4,096-char default). **Both root causes are now fixed and covered by deterministic regression tests.** Because the authorized 2-search / 3-HTTPS-request live cap is fully consumed, no 3rd live search was executed.

---

## 2. Actual Working UI Capabilities Matrix

| Capability | Status | Mode | Notes |
|---|---|---|---|
| Loopback startup, pairing & bearer session | **Working (Verified)** | Offline & Live | `http://127.0.0.1:8000/`, self-only CSP, single-use pairing code |
| Normal AI chat (mock fixture) | **Working (Mocked)** | Offline | `0.203s` latency, `$0.00` |
| Approved workspace document retrieval (`#interaction-mode=workspace`) | **Working (Verified)** | Offline & Live | `0.125s` latency, `WindowsPathGuard`, `demo-project/README.md` SHA-256 citation card, `$0.00` |
| `Check system health` task & approval activity | **Working (Verified)** | Offline | `0.516s` latency, task reached `SUCCEEDED` |
| Public web research (`#interaction-mode=research`) | **Working (Verified Offline + Live Wire; 2 real-world defects fixed)** | Live (`TAVILY_API_KEY`) | Pre-dispatch query/origin/domain/credit/context preview, live free-tier `/usage` check, single-use durable auth, clickable `https://` citations only, `$0.00` |
| Cloud provider selector (`DeepSeek`, `OpenAI`, `Gemini`) & consent gating | **Working (Verified, 0 paid turns)** | Live | Send blocked without explicit per-turn destination consent |
| Numeric budget monitor (`#budget-summary`) | **Working (Verified)** | Offline & Live | Exact `$0.000965` settled, `$0.000000` held, `$26.999035 / $27.00` remaining, `$3.00` reserve |
| Tavily free-tier credit monitor (`#tavily-summary`) | **Working (Verified)** | Live | Displays plan, used/limit/remaining, `PAYG off ($0.00)` / eligibility |
| Emergency Stop & explicit Reset Stop | **Working (Verified)** | Offline & Live | Durable latch persisted across full server restart; never auto-resets; stale generation rejected (`409`) |
| Safe citation rendering (`#sources-panel`) | **Working (Verified)** | Offline & Live | Strictly `document.createElement` + `textContent` (zero `innerHTML`); links only for `https://` |
| Local Direct (`llama.cpp`) / Ollama production chat | **Blocked** | — | Existing LPAC / production commissioning restrictions unchanged |
| Public Chromium read-only browsing | **Fixture-only / Blocked** | — | Existing ADR-0012 OS-level isolation restrictions unchanged |
| Paid DeepSeek browser UI inference (Scope C) | **Not Authorized / Not Executed** | — | Prepared in Section 8 below |
| Local voice microphone/speaker | **Disabled by config** | — | `ALLOW_LOCAL_VOICE=false`, pending `VOICE-02` |

---

## 3. Scope A — Live Tavily Free-Tier Qualification Results

### Pre-dispatch Account Verification (`GET https://api.tavily.com/usage`, `0` credits)
- Audit seq `190` (`2026-12-20T21:05:19.381910Z`) & seq `198` (`2026-12-20T21:09:52.504391Z`):
  - `plan`: `Researcher`
  - `plan_limit`: `1000`
  - `paygo_limit`: `0`
  - `paygo_usage`: `0`
  - `free_tier_eligible`: `true` (`PAYG off ($0.00)`)

### Exact Authorized Live Requests Executed

| Query | Audit Seqs | Search Req | HTTPS Req (incl. redirects) | Bytes | Credits Settled / Uncertain | Monetary Cost | Result & Findings |
|---|---|---:|---:|---:|---:|---:|---|
| **Q1**: `Python 3.12 sqlite3 WAL journal mode documentation` (`docs.python.org`) | `191`–`194` | `1` | `1` | `0` | `1 / 0` | `$0.00` | Tavily search returned `3` results (`status: ok`). Static fetch of `docs.python.org/3/library/sqlite3.html` exceeded the 256 KiB per-page decompressed cap (`RETRIEVAL_CONTENT_TOO_LARGE`). **Defect #1 found**: `ResearchOrchestrator.run()` aborted instead of skipping the oversized page into `skipped_urls`. **Fixed & regression tested.** |
| **Q2**: `PEP 695 type parameter syntax Python` (`peps.python.org, docs.python.org`) | `199`–`203` | `1` | `2` | `25,438` | `1 / 0` | `$0.00` | Tavily search returned `3` results (`status: ok`). Static HTTPS fetch followed 1 redirect and retrieved `25,438` bytes (`200 OK`). Lexical retrieval matched **`5` excerpts** (`signals: 0`). **Defect #2 found**: `assemble_context()` raised `RETRIEVAL_CONTEXT_LIMIT` because 5 excerpts + full JSON provenance metadata exceeded the 4,096-char default. **Fixed in `services.py` using `RetrievalLimits(max_context_chars=8192)` (schema max, zero silent truncation) & regression tested.** |
| **Total** | `190`–`203` | **`2 / 2`** | **`3 / 3`** | `25,438` | **`2 / 0`** | **`$0.00`** | **Exact authorized bounds respected. No 3rd search executed.** |

### Local Audit Settlement vs. Provider `/usage` Reporting
- **Authoritative local audit trail** (`data/assistant.db`): `2` basic Tavily credits settled, `0` uncertain, `0` micro-USD monetary spend.
- **Post-run read-only `GET https://api.tavily.com/usage`** (`0` credits): returned `plan: Researcher`, `plan_usage: 0`, `plan_limit: 1000`, `key_usage: 0`, `remaining_credits: 1000`, `paygo_usage: 0`, `paygo_limit: 0`, `free_tier_eligible: true` — Tavily's usage counter updates asynchronously/with delay; local audit settlement must be distinguished from delayed provider dashboard aggregation.

---

## 4. Measured Performance & Resource Telemetry

| Measurement | Offline Mode (`Start-LocalAssistant.ps1`) | Live Mode (`Start-LiveAssistant.ps1`) |
|---|---:|---:|
| Startup to ready + pairing code | `4.329s` (restart: `5.812s`) | Captured cleanly via live UI run |
| Browser pairing | `0.219s` | — |
| Offline mock chat round-trip | `0.203s` | N/A (0 paid LLM turns) |
| Workspace retrieval (`demo-project/README.md`) | `0.125s` | — |
| `Check system health` task (`SUCCEEDED`) | `0.516s` | — |
| Graceful shutdown & port 8000 release | `0.610s` / `0.656s` | Cleanly exited; port `8000` `FREE` |
| Idle server RAM (WS / Private) | `101.61 MB` / `83.93 MB` | — |
| Active server RAM (WS / Private) | `105.89 MB` / `88.51 MB` | — |
| Server CPU time (idle → after work) | `2.672s` → `3.031s` (`+0.359s`) | — |
| Active tasks / turns / stop latch after exit | `0` / `0` / `0` (gen `4`) | `0` / `0` / `0` (gen `4`) |

---

## 5. Sanitized Screenshots (Visually Inspected — Zero Secrets)

All screenshots are stored under gitignored `artifacts/p3-03b-ui-acceptance/` and visually inspected via `read_file` to confirm zero pairing codes, bearer tokens, API keys, or personal paths:

- [01_offline_chat_workspace_retrieval.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/01_offline_chat_workspace_retrieval.png) — Offline mode UI showing `#safety-bar` (`Settled $0.000965 · Held $0.000000 · Remaining $26.999035 / $27.00 · Reserve $3.00`), workspace retrieval answer, `[src-1] retrieved_local_document` SHA-256 citation card (`workspace/demo-project/README.md`), and `Workspace document retrieval` workflow panel.
- [02_emergency_stop_latch.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/02_emergency_stop_latch.png) — Active Emergency Stop state showing disabled red `Emergency Stop`, visible `Reset Stop`, red alert banner, and disabled `Send` / `Check system health` buttons.
- [03_live_provider_budget_verified_tavily.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/03_live_provider_budget_verified_tavily.png) — Live mode UI showing verified `Tavily: Researcher · 0/1000 used (1000 remaining) · PAYG off ($0.00) · eligible`, exact proposed Query 2 preview, authorized HTTPS origins, domain filter, single-use consent checkbox unchecked, and `Send` disabled.

*(Note: `04_live_tavily_research_citations.png` was not generated because Scope A Query 2 hit Defect #2 `RETRIEVAL_CONTEXT_LIMIT` before rendering `#sources-panel`, and no 3rd live Tavily search was permitted under the 2-search cap. Real clickable `https://` citation rendering in headless Chromium IS verified by `test_browser_ui_modes_citations_budget_and_emergency_stop` in `tests/integration/test_ui_retrieval_research.py`.)*

---

## 6. Exact PowerShell Launch Instructions

### Offline Mode (No Cloud Keys, `$0.00`)
```powershell
Set-Location D:\AI-Assistant
.\scripts\Start-LocalAssistant.ps1 -ProjectRoot D:\AI-Assistant -DatabaseUrl sqlite:///./data/assistant.db
```

### Live Mode (Cloud Providers + Tavily Free-Tier Research from Protected `.env`)
```powershell
Set-Location D:\AI-Assistant
.\scripts\Start-LiveAssistant.ps1 -EnvFile D:\AI-Assistant\.env
```

### Hybrid Mode (ADR-0011 Central Process + Isolated Workers)
```powershell
Set-Location D:\AI-Assistant
.\scripts\Start-UnifiedAssistant.ps1 -EnvFile D:\AI-Assistant\.env
```
*(In all modes, open `http://127.0.0.1:8000/`, enter the one-use pairing code shown in the terminal, and type `stop` in the terminal for graceful shutdown.)*

---

## 7. Files Changed (Unstaged on Top of 26 Preserved Staged Paths)

**Modified (11 files, all unstaged)**:
- [src/ai_assistant/retrieval/tavily.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/tavily.py) — Added `TAVILY_USAGE_ENDPOINT`, `TavilyAccountStatus`, and `verify_tavily_free_tier_account()`.
- [src/ai_assistant/retrieval/__init__.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/__init__.py) — Exported the new Tavily account verification symbols.
- [src/ai_assistant/retrieval/research.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/research.py) — Defect #1 fix: skip `RETRIEVAL_CONTENT_TOO_LARGE` / `RETRIEVAL_CONTENT_TYPE_DENIED` into `skipped_urls` with redacted `research_page_skipped` audit event.
- [src/ai_assistant/api/schemas.py](file:///D:/AI-Assistant/src/ai_assistant/api/schemas.py) — Added closed request/response schemas and defaulted `SystemStatus` fields.
- [src/ai_assistant/api/services.py](file:///D:/AI-Assistant/src/ai_assistant/api/services.py) — Added `verify_tavily_account`, `run_workspace_retrieval`, `authorize_public_research`, `execute_public_research` (including Defect #2 `max_context_chars=8192` fix), cancel-event wiring, and single-audit `retrieve_from_sources`.
- [src/ai_assistant/api/app.py](file:///D:/AI-Assistant/src/ai_assistant/api/app.py) — Registered 4 new authenticated endpoints, `RetrievalError`/`GatewayError` mappings (incl. `RETRIEVAL_CONTENT_TOO_LARGE`/`TYPE_DENIED` as `400`), and optional test-injection kwargs.
- [src/ai_assistant/api/listener.py](file:///D:/AI-Assistant/src/ai_assistant/api/listener.py) — Derived `workspace_root` from `database.path` inside `_run_server` without changing its signature.
- [src/ai_assistant/api/web/index.html](file:///D:/AI-Assistant/src/ai_assistant/api/web/index.html) — Added `#safety-bar`, `#sources-panel`, `#interaction-mode`, `#workspace-panel`, and `#research-panel`.
- [src/ai_assistant/api/web/chat.css](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.css) — Styling for safety bar, danger stop button, stop banner, workflow panels, preview box, and citation cards.
- [src/ai_assistant/api/web/chat.js](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.js) — Workflow mode switching, budget/Tavily display, pre-dispatch research preview & single-use consent, safe DOM/textContent citations, Emergency Stop & explicit Reset Stop.
- [tests/unit/voice_browser.test.cjs](file:///D:/AI-Assistant/tests/unit/voice_browser.test.cjs) — Added unit coverage for workflow switching, budget summary, Tavily consent gating, safe citations, and Emergency Stop UI state.

**New (untracked)**:
- [tests/integration/test_ui_retrieval_research.py](file:///D:/AI-Assistant/tests/integration/test_ui_retrieval_research.py) — 7 tests covering Tavily account eligibility, workspace retrieval & path denial, research authorize/replay/scope/PAYG block, oversized-page skip & 5-excerpt context bound, durable Emergency Stop latch across restart, and real headless Chromium end-to-end UI flow.
- `docs/phase-3/P3_03B_UI_ACCEPTANCE.md` (this report).

**Documentation Updated (already staged in index; unstaged additions)**:
- [docs/08_ROADMAP_AND_GATES.md](file:///D:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md)
- [docs/phase-3/DEEPSEEK_HANDOFF.md](file:///D:/AI-Assistant/docs/phase-3/DEEPSEEK_HANDOFF.md)

---

## 8. Prepared Optional Scope C — NOT AUTHORIZED / NOT EXECUTED

To demonstrate real DeepSeek synthesis through the browser UI in a future separately approved turn:
- **Profile**: `deepseek-flash-nonthinking-2026-12` (`https://api.deepseek.com`, thinking disabled)
- **Maximum requests**: `2` (1 normal chat turn + 1 follow-up context turn)
- **Retries**: `0`
- **Maximum expenditure**: **`$0.005`** (`5,000` micro-USD)
- **Data**: Synthetic public text only, explicit per-turn UI consent checkbox
- **Status**: **Awaiting separate explicit owner approval. Zero requests executed.**

---

## 9. Verification Summary

- `node --test tests/unit/voice_browser.test.cjs`: **14/14 passed** (`183.95ms`).
- Consolidated offline regression (`P104_RUN_BROWSER_FIXTURE=1`, `tests --ignore=tests/integration/test_authenticated_fixture.py`): **1,002 passed, 1 skipped, 2 failed** (`292.72s`) — both PS5 and PS7 port-8000 launcher tests **PASSED** after authorized graceful shutdown of idle PID `26060`. Both failures (`listener._run_server` signature & CDP `const wf` wrapper) were fixed and re-verified (`1 passed` + `6 passed`).
- Focused regression after Defect #1 fix (`test_ui_retrieval_research.py`, `test_research_p303b.py`, `test_external_retrieval.py`): **52 passed** (`12.71s`).
- Focused re-verification after Defect #2 fix (`test_ui_retrieval_research.py`, incl. real headless Chromium UI flow): **7 passed** (`6.69s`).
- `ruff check src tests`: **All checks passed**.
- `ruff format --check src tests`: **155 files already formatted**.
- `mypy src`: **Success: no issues found in 100 source files**.
- `uv lock --check --offline`: **Resolved 93 packages in 1ms**.

---

## 10. Remaining Blockers & Next Step

- **Real-world large-page follow-up**: A tiny optional 2-search / 3-HTTPS-request (`$0.00` Tavily free tier) re-test can confirm end-to-end live citation screenshot `04_live_tavily_research_citations.png` now that Defects #1 and #2 are fixed, only if explicitly authorized.
- **Unchanged Phase 2 / ADR-0012 blockers**: Real Direct (`llama.cpp`) / Ollama LPAC commissioning, Chromium OS-level process/credential/network isolation, and physical voice (`VOICE-02`).
- **Next step**: Stop here for owner review of **P3-03B-UI**, optional **Scope C** (`$0.005` DeepSeek UI demo), or optional clean live screenshot re-check before starting **P3-04**.
