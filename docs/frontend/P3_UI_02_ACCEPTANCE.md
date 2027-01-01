# P3-UI-02 Acceptance Report — AI Assistant Studio v2 Integration & Final Offline Verification

## 1. Executive Summary & Reconciled Git Baseline

- **Package**: **P3-UI-02** — Coordinated Angular 21 Studio v2 integration into FastAPI, portable frontend provisioning, missing backend contracts, standard launcher verification, Ollama fixture root-cause fix, and final offline verification.
- **Date**: `2026-12-21`
- **Branch / HEAD**: `feature/P2` @ `3903d15e40985e7de48589c15a8efb78abbd181a` (`Work on the phase P3`)
- **Git Index Preservation**: All pre-existing staged and unstaged owner changes were preserved (`0` commits, `0` pushes, `0` merges, `0` resets).
- **Monetary Spend & Live Credits**: **`$0.00`** spent; **`0`** paid LLM requests; **`0`** Tavily credits consumed; **`0`** real coding-agent executions.
- **SQLite Ledger (`D:\AI-Assistant\data\assistant.db`)**: Unchanged — schema **v3**, `PRAGMA quick_check = ok`, `2026-12` settled spend **`1,570` µUSD (`$0.001570`)** across `18` `SETTLED` reservations, **`0`** open holds (`budget_month_holds = []`), **`0`** active turns, **`0`** active tasks (`1` `SUCCEEDED`), **`0`** pending approvals, `system_control = (1, 0, 4, None, 196, 197, 0, 0)`.
- **Port `8000` / Process Hygiene**: **Free** (zero `Listen` sockets; zero `ai_assistant.api` processes).
- **Dependencies / Migrations**: **Zero** new Python dependencies (`uv lock --check --offline`: `93` packages); **zero** DB migrations.
- **Default Frontend Flag**: Remains **`UI_FRONTEND=legacy`** with both `legacy` and `angular` selectable until owner approves production cutover.
- **Overall Disposition**: **`PASS — Offline Ready`** (**stopped at Angular production cutover and real Codex commissioning authorization checkpoint**).

---

## 2. Controlled Shutdown Audit (Port `8000`)

Before running standard launcher verification, the running instance on port `8000` was freshly audited:

- **Previous PID `31072`**: Already exited before this pass began.
- **Freshly identified listener**: `127.0.0.1:8000` (`Listen`) held by PID `23368` (`cpython-3.12\python.exe`), child of `.venv\Scripts\python.exe` PID `37128` (started `2026-12-21 19:43:50`), grandparent IDE PowerShell Editor Services `pwsh.exe` PID `11728` (**never touched**).
- **Command line verified**: `ai_assistant.api serve --live-chat --env-file D:\AI-Assistant\.env --project-root D:\AI-Assistant --database-url sqlite:///./data/assistant.db --ui-frontend legacy --shutdown-on-stdin`.
- **Read-only SQLite idle verification**: `user_version = 3`, `0` non-settled reservations, `0` `budget_month_holds`, `model_usage = [('2026-12', 18, 1570)]`, `0` active turns, `0` active tasks, `0` pending approvals, `system_control = (1, 0, 4, None, 196, 197, 0, 0)`.
- **Graceful shutdown**: Sent `CTRL_BREAK_EVENT` (`1`) via an isolated detached helper (`AttachConsole(23368)` → `GenerateConsoleCtrlEvent(1, 0)`). Both PID `23368` and PID `37128` exited gracefully with **zero force-termination**.
- **Post-shutdown verification**: Port `8000` and `4200` free; zero `ai_assistant.api` / `ng serve` / `vite` processes; IDE `pwsh.exe` PID `11728` remained alive and unaffected; `PRAGMA quick_check = ok`; `assistant.db-wal` `0` bytes; spend unchanged at `1,570` µUSD.

---

## 3. Angular Studio v2 Implementation & Backend API Parity

### Studio v2 UI Refinements
- Updated Stitch design system (`assets/11062135196413489836`, `AI Assistant Studio v2`) and saved reference captures under `docs/frontend/assets/stitch/v2/{01-chat-v2,02-research-v2}.png`; updated [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md) and [STITCH_EXPORT_INVENTORY.md](STITCH_EXPORT_INVENTORY.md).
- Editorial centered `780 px` chat canvas, welcome hero, floating `.ai-composer-card`, compact microphone control, grouped left navigation, sidebar footer `Light | Dark | System` switch, calm `Emergency Stop` pill, conversation `Rename` control, and **right inspector collapsed by default** (`rightPanelOpen: false`).
- Replaced runtime-style-injecting `@angular/cdk/dialog` and `A11yModule` with CSP-pure [ui-dialog.service.ts](file:///d:/AI-Assistant/frontend/src/app/shared/services/ui-dialog.service.ts) (external CSS classes only, focus entry on open, `Tab`/`Shift+Tab` focus trap, `Escape` and backdrop dismissal, focus restoration on close) + 4 Vitest specs. Eliminated all 5 `style-src 'self'` CSP violations and cut initial bundle size by ~`50 kB` raw vs P3-UI-01 (`460.79 kB` → **`410.72 kB`**).
- **Toast overlap fix**: Anchored `.ai-toast-stack` in [_primitives.scss](file:///d:/AI-Assistant/frontend/src/styles/_primitives.scss) at `top: calc(var(--topbar-height) + var(--space-2))` so notifications never cover the bottom composer or `#ai-send-btn`.

### New Authenticated Backend Endpoints Implemented (`Owner` Required)

| Endpoint | Purpose & Guardrails |
| --- | --- |
| `PATCH /api/v1/conversations/{conversation_id}` | `ConversationRepository.rename()` with owner check and optimistic `expected_revision` conflict detection. |
| `GET /api/v1/coding/agents` | Real portable discovery via `discover_coding_agents()`. Always returns `execution_permitted = false`. |
| `POST /api/v1/coding/prepare` | Dry-run coding task policy preview: rejects path traversal, `.env`, `.git`, and credentials; reflects Emergency Stop and `$27/$3` ledger preview; always returns `status = "blocked"` and `execution_permitted = false`. |
| `GET /api/v1/coding/proposals` | Truthfully returns empty proposals list with `blocked` state (no fake proposals outside explicit fixture preview). |
| `GET /api/v1/system/environment` | Live `HardwareProfile`, `HardwareRecommendation`, read-only `core` + `frontend` `SetupPlan`, and `ui_frontend_configured` / `ui_frontend_active` / `angular_build_available` / `angular_fallback_active`. |

---

## 4. FastAPI Static Integration, Portable Provisioning & Standard Launcher Verification

### Static Serving & Security Controls
- `src/ai_assistant/config.py`, `src/ai_assistant/bootstrap.py`, `src/ai_assistant/api/__main__.py`, `src/ai_assistant/api/listener.py`: Added `ui_frontend: Literal["legacy", "angular"] = "legacy"` and `--ui-frontend legacy|angular`.
- `src/ai_assistant/api/app.py` & `src/ai_assistant/api/transport.py`:
  - Strict `_validate_angular_dist()` checking symlink/reparse points, regular files, canonical root containment, and asset references in `index.html`.
  - Automatic safe fallback to legacy UI with structured warning log if the Angular build is missing or incomplete.
  - Explicit SPA routes registered; `/{asset_name}` registered last — unknown `/api/v1/*` paths never fall back to `index.html`.
  - `Cache-Control: public, max-age=31536000, immutable` applied **only** to `200` content-hashed `.js`/`.css` assets; `no-store` enforced everywhere else.
  - Strict CSP preserved untouched (`default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`).
- All 5 launchers updated with `[ValidateSet('legacy', 'angular')] [string] $UiFrontend = 'legacy'`:
  - `scripts/Start-LocalAssistant.ps1`
  - `scripts/Start-LiveAssistant.ps1`
  - `scripts/Start-UnifiedAssistant.ps1`
  - `scripts/Start-OllamaAssistant.ps1`
  - `scripts/Start-DirectAssistant.ps1`

### Portable Provisioning (`Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,frontend`)
Verified read-only on host:
- Host: `Windows build=26300 arch=amd64 | 8 logical cores | 16190 MiB RAM | 75024 MiB free on D:\` (`local_eval_capable`).
- Node.js `v24.19.0` (`[skip_compatible]`) and npm `11.17.0` (`[skip_compatible]`) reused; **no global `@angular/cli` required**.
- `frontend-lockfile-audit`: `lockfileVersion=3`, integrity hashes verified; 5 lifecycle scripts detected and bypassed via `--ignore-scripts` (`@parcel/watcher`, `esbuild`, `fsevents`, `lmdb`, `msgpackr-extract`).
- `frontend-deps` and `frontend-build`: `[skip_compatible]`.
- `Elevation required: False`, `Est. download: 0 MB`, `Est. disk: 1 MB`. Core/legacy remains usable without Node.js.

### Sequential Standard Launcher Smoke Results (No Persistent Node.js Server)
Verified zero listeners on port `4200` and zero `ng serve` / `vite` processes running.

1. **`.\scripts\Start-LocalAssistant.ps1 -UiFrontend angular -NoBrowser` — PASS** (server PID `4436`, graceful shutdown `rc = 0`, `"Assistant stopped."`, port `8000` free):
   - HTTP: `GET /health` `200` (`{"status":"ok"}`); `GET /` `200` (`<ai-root>`, `Cache-Control: no-store`, strict CSP); `main-E27XZ3JQ.js` & `styles-PPYLPTKG.css` `200` (`immutable` cache); unauthenticated `/api/v1/system/environment`, `/%2e%2e/pyproject.toml`, and `/api/v1/nonexistent` all returned `401` JSON without `<ai-root>`.
   - Real headless Chromium on `http://127.0.0.1:8000/`: paired cleanly, `localStorage = ["ai_assistant_ui_prefs_v1"]`, `sessionStorage = []`, right panel collapsed by default.
   - `UiDialogService` keyboard verification: `focus_inside_open = true`, **`4/4 Tab` + `2/2 Shift+Tab` remained trapped inside `.ai-dialog`**, **`Escape` closed dialog and restored focus to `aria-label="New conversation"`**.
   - Conversation create & rename (`PEP 695 Launcher Verify`): toast geometry measured `top = 64.04 px`, `bottom = 124.04 px` (topbar `bottom = 56 px`; composer `top = 747.73 px`; `#ai-send-btn` `top = 814.73 px`) — **`623 px` clearance above composer, zero overlap with Send button**.
   - Offline mock reply persisted across conversation switch; `/workspace` retrieval controls rendered; `/research` consent checkboxes started unchecked; `/tasks` route rendered and action button triggered *(full `SUCCEEDED` task lifecycle is covered by the consolidated Python regression and P3-UI-01 Chromium E2E)*; `/approvals` rendered; `/coding` showed `OpenAI Codex CLI` as `BLOCKED` and dry-run prepare returned `"Real execution remains blocked"`; `/settings` showed `Active UI: angular`, live hardware info, and `$27.00 · $3 res` budget pill; Emergency Stop (`#ai-stop-banner[role="alert"]`) and explicit Reset Stop verified; deep-route reload `/coding` returned pairing gate cleanly.
   - **`0` CSP violations**, **`0` console errors**.
2. **`.\scripts\Start-LocalAssistant.ps1 -UiFrontend legacy -NoBrowser` — PASS** (server PID `25688`, graceful shutdown `rc = 0`, `"Assistant stopped."`, port `8000` free):
   - HTTP: `GET /` `200` (`#pair-form`, no `<ai-root>`, `no-store`, strict CSP); `/assets/chat.js` & `/assets/chat.css` `200`.
   - Real headless Chromium: `#pair-form[data-ready="true"]` and enabled `#code` confirmed; paired cleanly; sent offline mock message and rendered `"Offline fixture reply"`.
   - **`0` CSP violations**, **`0` console errors** *(filtering only browser auto-request `/favicon.ico`, since legacy HTML omits `<link rel="icon">`)*.

---

## 5. Ollama Browser Fixture Startup Health Timeout — Root-Cause Analysis & Fix

- **Failing test in P3-04B**: `tests/integration/test_local_ollama_chat.py::test_local_ollama_real_chromium_select_switch_stop_and_recovery[True]` (transient `/health` timeout under full-regression CPU/IO contention; isolated rerun alone did not establish causality).
- **Root cause identified in `_LOCAL_BROWSER_SERVE`**:
  1. The fixture called `sock.bind(("127.0.0.1", 0))` and immediately wrote `fixture-port` non-atomically **before** `Database.open()`, `create_app()`, `sock.listen()`, and `uvicorn.Server.startup()` (including lifespan `reconcile_startup()`) completed.
  2. Under full-regression CPU/IO load, the parent polled a bound-but-not-yet-listening TCP port, causing Windows SYN retry stalls against `httpx.Client(timeout=2)`.
  3. `stderr=subprocess.DEVNULL` and `_wait()` ignoring `server.poll() is not None` masked startup errors until the full `30s` deadline expired.
- **Deterministic fix in [test_local_ollama_chat.py](file:///d:/AI-Assistant/tests/integration/test_local_ollama_chat.py)**:
  - Subclassed `uvicorn.Server` as `_ReadyServer` (matching `ai_assistant.api.listener._Server`) to atomically write `fixture-port.tmp` → `fixture-port` **only after** `await super().startup(sockets=sockets)` succeeds (`self.started and not self.should_exit`).
  - Captured stderr to `tmp_path / "server-stderr.log"` (closed cleanly in `finally:`) and made `_ready_port()` / `_health_ready()` fail fast with stderr tail if `server.poll() is not None`.
- **Verification**:
  - Focused: `[False]` and `[True]` **`2 passed in 21.01s`**.
  - Consolidated offline Python regression: both `[False]` and `[True]` **PASSED** inside **`1,047 passed, 1 skipped, 0 failed`**.

---

## 6. Formatting & Frozen Phase 2 Evidence Reconciliation

- **9 staged formatted files** (checked against pre-format commit `2b92d9d~1` stripping `\s+`): **`9/9` strictly whitespace-only**:
  - `native/direct-worker/isolation_probe.cpp`
  - `native/policy-enforcer/Program.cs`, `native/policy-enforcer/Removal.cs`
  - `native/policy-verifier/DirectQualification.cs`, `native/policy-verifier/Qualification.cs`, `native/policy-verifier/WindowsInspection.cs`
  - `native/sapi-host/Program.cs`
  - `src/ai_assistant/api/web/chat.css`
  - `tests/fixtures/wfp_removal_fake.cs`
- **`docs/phase-3/BASELINE_SYNC.json`** (`20` entries, `verified_head = 4ab19ae9b69ce4d1203d4cacd28592c56a372e01`): **`5` mismatches** — **zero** edits made to frozen hashes or manifests:
  - **3 whitespace-only vs `verified_head`**:
    - `native/direct-worker/isolation_probe.cpp`: frozen `ce38020446d7` (`1446 B`) → current `0a2e5ab8e794` (`2164 B`)
    - `native/policy-verifier/DirectQualification.cs`: frozen `97a79dbb086c` (`7348 B`) → current `a621d611720a` (`7819 B`)
    - `native/policy-verifier/Qualification.cs`: frozen `ca6556be1a60` (`34209 B`) → current `b034844c706d` (`34219 B`)
  - **2 legitimate Phase 3 code changes since `verified_head`**:
    - `src/ai_assistant/llm/gateway.py`: frozen `415daee9f7d3` (`55497 B`) → current `97ed7ab7a15d` (`59080 B`)
    - `tests/integration/test_direct_chat_app.py`: frozen `24506763c5bf` (`35017 B`) → current `0f0c5e632292` (`35248 B`)
- **Native compilation verification** (compiled into disposable `.pytest_cache/p3-ui-02-native-check/` and deleted; `vendor/` untouched; `native/` and `scripts/build_*.py` unchanged since audit):
  - `scripts/build_direct_isolation_probe.py`: exit `0`, SHA-256 `3da167648f29f0bad5080ddec514c9b3838419d39d0843b04d19ea3271daedbe`
  - `scripts/build_policy_verifier.py`: exit `0`, SHA-256 `a948b1b2d6e50d9a41b152b38f250d0218f2443323340e5166f9a2e1d6b11fde`
  - `scripts/build_policy_enforcer.py`: exit `0`, SHA-256 `443ba17bd11b7ed638b6e07bdc7d05589a1cf78e35d17cdcc5d86a0434aaf5ae`
  - `scripts/build_sapi_host.py`: exit `0`, SHA-256 `01747f9fedfc95a296ef8d0cd94f15295a45aef87ad46f18afcc04863e7e195f`
  - `scripts/build_sapi_host_native.py`: exit `0`, SHA-256 `454260ac2f793308faf87a0c04e8b2eb6bc2b2ab2ba15aead1a7553001359789` (`790,016 B`)
  - `tests/integration/test_wfp_removal.py` (compiles and exercises `tests/fixtures/wfp_removal_fake.cs` with `Removal.cs`): **`22/22 passed`** (also passed inside consolidated regression).
- **Phase 2 hardware disposition**: Unchanged — no unauthorized Phase 2 hardware requalification was performed.

---

## 7. Exact Consolidated Verification Results & Durations

| Check / Command | Exact Result | Duration |
| --- | --- | --- |
| First consolidated offline Python regression (`task-1047`) | **`1,046 passed, 1 skipped, 1 failed`** *(caught stale `_run_server` monkeypatch signature in `test_direct_listener_mode_does_not_require_or_enable_ollama` after adding `angular_dist_dir`)* | `367.75s` |
| Fix + focused `test_direct_listener_mode_does_not_require_or_enable_ollama` | **`1 passed, 11 deselected`** (asserts `ui_frontend == "legacy"` & portable `angular_dist_dir`) | `2.92s` |
| **Final consolidated offline Python regression (`task-1075`)** (`$env:P104_RUN_BROWSER_FIXTURE='1'; pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py`) | **`1,047 passed, 1 skipped, 0 failed`** (exit `0`) | **`341.01s`** |
| `.\.venv\Scripts\python.exe -m ruff check src tests` | **`All checks passed!`** (exit `0`) | `< 5s` |
| `.\.venv\Scripts\python.exe -m ruff format --check src tests` | **`171 files already formatted`** (exit `0`) | `< 5s` |
| `.\.venv\Scripts\python.exe -m mypy src` | **`Success: no issues found in 111 source files`** (exit `0`) | `< 5s` |
| `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache` | **`Resolved 93 packages`** (exit `0`) | `2 ms` |
| `node --test tests/unit/voice_browser.test.cjs` | **`17/17 passed`** (exit `0`) | `191.45 ms` |
| `.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,frontend` | **Exit `0`** (`local_eval_capable`, `0 MB` download, `Elevation required: False`, `lockfileVersion=3` verified) | `< 10s` |
| Inline style scan (`frontend/src/app/**/*.ts`) | **`INLINE_STYLE_HITS=0`** | `< 1s` |
| Angular `npm run typecheck` *(reused — zero `frontend/` changes since)* | **Exit `0`** | included in `34s` |
| Angular `npm test` (Vitest) *(reused — zero `frontend/` changes since)* | **`12/12` files, `23/23` tests passed** (incl. `ui-dialog.service.spec.ts` `4/4`, `255 ms`) | `7.85s` |
| Angular `npm run build` (prod) *(reused — zero `frontend/` changes since)* | **Exit `0`, `0` warnings — `410.72 kB` raw / `106.12 kB` transfer** | `7.11s` |
| Launcher smoke: `Start-LocalAssistant.ps1 -UiFrontend angular -NoBrowser` | **PASS** (`0` CSP, `0` console errors, dialog a11y + toast clear, shutdown `rc = 0`) | `~14s` |
| Launcher smoke: `Start-LocalAssistant.ps1 -UiFrontend legacy -NoBrowser` | **PASS** (`0` CSP, `0` console errors, pairing + mock reply, shutdown `rc = 0`) | `~8s` |
| Native compilation (all 5 `scripts/build_*.py` targets; reused — unchanged) | **All `5/5` exit `0`** (SHA-256 hashes recorded in Section 6) | `20s` |

---

## 8. Performance Metrics & Visual Verification

| Metric | Target Limit | Measured (P3-UI-02 Studio v2) |
| --- | --- | --- |
| Initial JS + CSS (raw) | `≤ 500 kB` warn / `650 kB` err | **`410.72 kB`** (`-50.07 kB` vs P3-UI-01 `460.79 kB`) |
| Initial JS + CSS (transfer) | `≤ 180 kB` | **`106.12 kB`** (`-13.19 kB` vs P3-UI-01 `119.31 kB`) |
| `DOMContentLoaded` (real launcher loopback) | `≤ 1,000 ms` | **`348 ms`** |
| `loadEventEnd` (real launcher loopback) | `≤ 1,500 ms` | **`369 ms`** |
| JS Heap (active workspace) | `≤ 64 MB` | **`6.6 MB`** |
| Horizontal overflow (`1440` / `768` / `390`) | `0 px` | **`0 px` / `0 px` / `0 px`** |
| Toast clearance above composer / `#ai-send-btn` | No overlap | **`623.7 px`** (toast bottom `124.04 px`, composer top `747.73 px`) |

### Sanitized Screenshots (`docs/frontend/assets/screenshots/p3-ui-02/`)
- [01-pairing-desktop.png](assets/screenshots/p3-ui-02/01-pairing-desktop.png)
- [02-chat-welcome-light-desktop.png](assets/screenshots/p3-ui-02/02-chat-welcome-light-desktop.png)
- [03-chat-conversation-light-desktop.png](assets/screenshots/p3-ui-02/03-chat-conversation-light-desktop.png) *(refreshed against live `Start-LocalAssistant.ps1 -UiFrontend angular` after toast top-right fix)*
- [04-chat-dark-desktop.png](assets/screenshots/p3-ui-02/04-chat-dark-desktop.png)
- [05-research-desktop.png](assets/screenshots/p3-ui-02/05-research-desktop.png)
- [06-coding-discovery-dryrun-desktop.png](assets/screenshots/p3-ui-02/06-coding-discovery-dryrun-desktop.png)
- [07-settings-environment-desktop.png](assets/screenshots/p3-ui-02/07-settings-environment-desktop.png)
- [08-chat-tablet-768.png](assets/screenshots/p3-ui-02/08-chat-tablet-768.png)
- [09-chat-mobile-390.png](assets/screenshots/p3-ui-02/09-chat-mobile-390.png)

*Minor cosmetic note*: On a brand-new 1-message conversation, the ephemeral top-right toast (`Conversation renamed.`) briefly sits near the right edge of the first user bubble until dismissed or auto-expired. The bottom composer and Send button remain 100% unobstructed.

---

## 9. Security & Accessibility Findings

- **Strict CSP**: `0` violations across both launchers and all Angular routes (`style-src 'self'`, `base-uri 'none'`, `frame-ancestors 'none'`, `INLINE_STYLE_HITS = 0`).
- **Accessible dialogs (`UiDialogService`)**: Verified both in Vitest (`4/4`) and live Chromium — focus moves into dialog on open, `4/4 Tab` and `2/2 Shift+Tab` remain trapped inside `.ai-dialog`, `Escape` dismisses and restores focus to opener (`New conversation`).
- **Token hygiene**: Bearer token lives exclusively in memory (`localStorage = ["ai_assistant_ui_prefs_v1"]`, `sessionStorage = []`).
- **Route & traversal isolation**: Unknown `/api/v1/*` routes and `/%2e%2e/pyproject.toml` never return `<ai-root>` HTML; `/api/*` auth remains strictly enforced (`401` JSON).
- **Governance preserved**: `$27.00` operational ceiling, `$3.00` protected reserve, single-use approvals, durable Emergency Stop + explicit Reset Stop, separate unchecked cloud/research/synthesis consents, zero automatic paid fallback, ADR-0013 blocked real coding agents.

---

## 10. Changed Files, Dependencies & Remaining Limitations

- **Dependencies**:
  - **Python**: `0` added (`93` packages verified offline via `uv lock --check --offline`).
  - **Frontend**: `0` added in P3-UI-02. *(Note: `@angular/cdk` remains listed in `frontend/package.json` / `package-lock.json` from P3-UI-01 but is unused at runtime after the CSP-pure `UiDialogService` replacement — safe candidate for optional cleanup after cutover.)*
- **Key Files Reconciled / Updated**:
  - Backend: `src/ai_assistant/config.py`, `bootstrap.py`, `api/{__main__,app,listener,schemas,services,transport}.py`, `storage/conversations.py`, `runtime/provisioning.py`.
  - Scripts: `scripts/Setup-AIAssistant.ps1`, `scripts/Start-{Local,Live,Unified,Ollama,Direct}Assistant.ps1`.
  - Frontend: `frontend/src/app/{core,layout,shared,features}/*`, `frontend/src/styles/{_tokens,_layout,_primitives,_features}.scss`, `ui-dialog.service.{ts,spec.ts}`.
  - Tests: `tests/integration/test_angular_integration.py`, `test_portability_provisioning.py`, `test_local_ollama_chat.py` (fixed `_ReadyServer` health race + stale `_run_server` monkeypatch signature).
  - Docs: `docs/frontend/{DESIGN_SYSTEM,STITCH_EXPORT_INVENTORY,P3_UI_02_ACCEPTANCE}.md`, `docs/frontend/assets/{stitch/v2,screenshots/p3-ui-02}/*`, `docs/08_ROADMAP_AND_GATES.md`.
- **Remaining Limitations**:
  1. Real `codex.exe` execution remains **`BLOCKED`** (not installed; elevated per-SID WFP rules & MSI PowerShell 7 unconfigured).
  2. Production Direct llama.cpp, Ollama LPAC commissioning, Chromium OS-level isolation, and physical voice (`VOICE-02`) remain gated per Phase 2 / ADR-0011 / ADR-0012.
  3. Legacy HTML lacks `<link rel="icon">`, causing Chrome to issue an automatic `/favicon.ico` request that `Transport` denies with `403` (harmless, cosmetic).
  4. Ephemeral top-right toast may briefly overlap the first user bubble on a 1-message chat until dismissed or auto-expired.
  5. `@angular/cdk` remains in `frontend/package.json` as an unused runtime dependency pending optional cleanup.

---

## 11. Exact Launch Commands, Production Cutover & Rollback Procedure

### Launch Commands (Legacy Remains Default)
```powershell
# Offline mock mode (Angular Studio v2 / Legacy default)
.\scripts\Start-LocalAssistant.ps1 -UiFrontend angular
.\scripts\Start-LocalAssistant.ps1 -UiFrontend legacy

# Live cloud + Tavily mode (from verified .env; ENABLE_LIVE_CHAT=true required for paid turns)
.\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env" -UiFrontend angular
.\scripts\Start-LiveAssistant.ps1 -EnvFile "$PWD\.env" -UiFrontend legacy

# Unified / Hybrid mode
.\scripts\Start-UnifiedAssistant.ps1 -EnvFile "$PWD\.env" -UiFrontend angular
.\scripts\Start-OllamaAssistant.ps1 -UiFrontend angular
.\scripts\Start-DirectAssistant.ps1 -UiFrontend angular
```

### Reversible Production Cutover Procedure *(Execute ONLY After Owner Approval)*
1. Confirm `frontend/dist/ai-assistant/browser/` is built from the accepted commit (`npm ci --ignore-scripts && npm run build`).
2. Change default `ui_frontend` from `"legacy"` to `"angular"` in `src/ai_assistant/config.py` and `[string] $UiFrontend = 'legacy'` → `'angular'` in the 5 `scripts/Start-*Assistant.ps1` launchers.
3. Keep `src/ai_assistant/api/web/` intact throughout a burn-in window (automatic safe fallback remains active if the Angular build is missing/corrupt).
4. Re-run `test_angular_integration.py`, `test_local_ollama_chat.py`, and both launcher smoke tests.

### Instant Rollback Procedure
- Pass `-UiFrontend legacy` to any launcher **or** set `UI_FRONTEND=legacy` — zero build, database migration, or source rollback required.

---

## 12. Read-Only Host Codex Commissioning Plan *(NOT EXECUTED — Separate Owner Authorization Required)*

> [!CAUTION]
> **Zero** host mutations, software installs, privilege elevations, WFP/Firewall edits, or real Codex executions were performed under P3-UI-02. Every item below requires explicit separate owner approval.

| Area | Commissioning Requirement & Read-Only Host Plan |
| --- | --- |
| **Pinned release & integrity** | Use the official standalone Windows x64 binary (`codex-x86_64-pc-windows-msvc` from pinned `openai/codex` release tag) verified against its published **SHA-256** checksum before placement. **Do not** use unpinned `irm ... \| iex` scripts. |
| **PowerShell 7 prerequisite** | Current host `pwsh` is the Microsoft Store package (`WindowsApps\pwsh.exe`). Codex's elevated Windows sandbox requires the system **MSI PowerShell 7** (`C:\Program Files\PowerShell\7\pwsh.exe`) to avoid Store AppContainer `CreateProcessAsUserW` failures. |
| **Expected disk/download footprint** | Codex CLI: ~`400 MB` download / ~`550 MB` disk. MSI PowerShell 7: ~`110 MB` download / ~`270 MB` disk. Total: ~`510 MB` download / ~`820 MB` disk. *(Host currently has `75,024 MiB` free on `D:\`.)* |
| **OS isolation & child containment** | **Critical distinction**: Zero-capability LPAC probe success (`CodingBoundaryProbe.exe` `AGENT-ISO-01`/`02`) **is NOT equivalent to real `codex.exe` containment**, because zero-cap LPAC blocks Winsock (`10107`) and child spawns (`367`). Any future `AgentIsolationAttestation` must bind the **exact `codex.exe` SHA-256**, process/sandbox config, isolated `CODEX_HOME`, and effective WFP/Firewall rule snapshot. |
| **`CodexApiBroker` connectivity (no bypass)** | `codex.exe` must connect **exclusively** to `http://127.0.0.1:<broker_port>/v1/responses` using an ephemeral single-run random bearer token in `CODEX_API_KEY`. **`OPENAI_API_KEY`** remains strictly inside the central process (`CodexApiBroker`), preserving hard `max_requests`, `max_output_tokens`, `$0.05` (`50,000` µUSD) cap, `$27.00`/`$3.00` SQLite ledger, and durable Emergency Stop. Direct `codex.exe` → `api.openai.com` access bypassing the broker is **prohibited**. |
| **Administrator privileges scope** | Required **only** for: (a) installing MSI PowerShell 7 (`Program Files`), (b) `codex sandbox setup --elevated --current-user`, and (c) installing narrowly scoped per-AppContainer-SID WFP rules + `CheckNetIsolation LoopbackExempt`. |
| **Narrow, reversible network rules** | Create dedicated named WFP provider/sublayer rules (deterministic GUIDs) scoped **strictly** to the Codex AppContainer SID permitting TCP outbound **only** to `127.0.0.1:<broker_port>` (block all other loopback ports, RFC1918, link-local metadata `169.254.169.254`, and public Internet). |
| **Validation & rollback** | **Validate**: Re-run `AGENT-ISO-01`/`02` probes against the real installed `codex.exe`, verify broker-only egress and zero direct `api.openai.com` reachability, then run the single bounded disposable `create_qualification_workspace()` task (`pricing_calc.py`, `<= $0.05`, single-use `R3` approval). **Rollback**: Remove named WFP provider/sublayer GUIDs, remove `CheckNetIsolation` exemption, uninstall Codex/MSI PS7 if requested, and verify `discover_coding_agents()` returns `not_installed` / `blocked`. |
