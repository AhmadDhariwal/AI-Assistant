# P3-01A & P3-01B Consolidated Acceptance Report

Updated: 2026-12-20 Asia/Karachi (`2026-12-19T22:16Z` UTC).
Branch: `feature/P2` · HEAD: `4ab19ae9b69ce4d1203d4cacd28592c56a372e01`.

> [!NOTE]
> Package numbering correction: An earlier blocked draft reversed P3-01A/P3-01B and
> retained stale launcher status. This report uses the authoritative owner numbering:
> **P3-01A = DeepSeek live qualification** and **P3-01B = Runtime and launcher acceptance**.
> All prior Phase 2 and offline engineering evidence remains preserved.

## 12. Final Acceptance Status (Summary)

| Package | Status | Summary |
| --- | --- | --- |
| **P3-01A — DeepSeek live qualification** | **PASS (Application Ledger Settled)** | `UNKNOWN_PRICING` root cause fixed (`verified_at` UTC conversion bug), DB upgraded v2 → v3 with verified backup, LIVE-01/02/03 all **PASS** on `deepseek-flash` (4/4 requests, 0 retries, thinking disabled, 437 micro-USD settled, 0 holds). Independent provider invoice reconciliation remains open. |
| **P3-01B — Runtime and launcher acceptance** | **PASS** | Port 8000 idle instance shut down gracefully; PowerShell 5 & 7 production launcher tests **2/2 PASSED** (`15.33s`); offline UI smoke **PASS**; zero-spend cloud UI smoke **PASS** (DeepSeek/OpenAI/Gemini selector, consent binding, auth denial, clean shutdown). |
| **P3-01C — Hybrid process & credential boundary** | **NOT STARTED** | Ready for separate architectural review and ADR approval. No P3-01C implementation started. |

---

## 1. Verified Repository Baseline and Git State

- **Branch**: `feature/P2`
- **HEAD**: `4ab19ae9b69ce4d1203d4cacd28592c56a372e01` (matches [BASELINE_SYNC.json](BASELINE_SYNC.json)).
- **Baseline reconciliation note**: All 27 Phase 3 engineering files listed in [VERIFICATION.md](VERIFICATION.md) are **staged in the Git index** (`27` cached index entries). The Git index was **not** modified; no commit, push, merge, or reset was performed.
- **Preserved restrictions**: Frozen Phase 2 code, failed formal Direct evidence and production denial, original thresholds, native enforcement, independent voice gates, and previously consumed OpenAI/Gemini approvals remain untouched.

## 2. DeepSeek Credential Readiness, Migration & `UNKNOWN_PRICING` Root Cause

### Credential readiness (no secret values exposed)
- Protected credential file: `D:\AI-Assistant\.env` (Git-ignored, verified via `git check-ignore -v`).
- NTFS ACLs on both `D:\AI-Assistant` and `D:\AI-Assistant\.env` allow only `BUILTIN\Administrators`, `NT AUTHORITY\SYSTEM`, and `DESKTOP-3COFRHD\Ahmad` (passes `WindowsFiles.verify_protection`).
- `DEEPSEEK_API_KEY`, `OPENAI_API_KEY`, and `GEMINI_API_KEY` pass `valid_live_api_key(...)` via `ai_assistant.config`. No key values were read, printed, logged, or committed.
- Before live qualification: `ENABLE_LIVE_CHAT=false`, `ENABLE_LIVE_PROVIDERS=false`, `ENABLE_LOCAL_INFERENCE=false`, `ALLOW_CLOUD_FALLBACK=false`, `MONTHLY_BUDGET_USD=30`.

### Pre-migration backup and SQLite v2 → v3 migration
- Pre-migration standalone backup: `D:\AI-Assistant\data\backups\pre-migration-0003-2026-12-20.sqlite` (`299,008` bytes, SHA-256 `0b26495f4fab37a51de0d59de050f72f7f2805e271305b89e23860d94bd1a923`, `journal_mode=DELETE`, no sidecars, `integrity_check = ok`, `foreign_key_check = []`, `user_version = 2`).
- Disposable v2 → v3 trial migration passed completely before touching the live database.
- Actual `D:\AI-Assistant\data\assistant.db` upgraded cleanly via `Database.open()` with `0003_deepseek_rates.sql`. All 3 migration checksums verified:
  - `1`: `0001_initial.sql` — `464e22046e35133372909b6a724d5d22f310be2742bdd2ad1a366ac2ff053769`
  - `2`: `0002_conversation_ledger.sql` — `ecc8d7e81b35bd622be49cc5eaa1824f8c69894852c4f3c0bf36be758fa37f42`
  - `3`: `0003_deepseek_rates.sql` — `a600f38deb29646a7b1480908907c29101612429f8aed8907c8281065577f5e3`
- All pre-existing records preserved (`15` conversations, `37` turns, `74` messages, `11` reservations, `11` usage rows, `8` live runs, `161` audit events, `0` approvals, `0` tasks, `0` holds).

### `UNKNOWN_PRICING` root cause and auditable fix
- **Root cause**: A genuine **local-date-to-UTC conversion defect** in `src/ai_assistant/llm/profiles.py`, **not** an intentional future-effective pricing revision.
  - Both `deepseek-flash-nonthinking-2026-12` and `FUTURE_DEEPSEEK_PRO_PROFILE` set `verified_at=datetime(2026, 12, 20, tzinfo=UTC)` (`05:00 Asia/Karachi`), while verification occurred on local date `2026-12-20 Asia/Karachi` (`2026-12-19T21:xxZ` UTC). `effective_from` was already `2026-12-06T00:00:00Z`.
  - Offline tests in `tests/integration/test_deepseek_provider.py` masked this using synthetic clock `NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)`.
  - Migration `0003_deepseek_rates.sql` contains DDL only and was **not** modified.
  - At preflight clock `2026-12-19T22:03:27Z`, `Pricing.effective()` correctly failed closed with `UNKNOWN_PRICING`.
- **Minimal auditable resolution**:
  - Updated `verified_at` in both DeepSeek profiles in `src/ai_assistant/llm/profiles.py` to the authentic UTC verification timestamp `2026-12-19T21:38:00Z` and clarified `source` as `verified 2026-12-19 UTC (2026-12-20 Asia/Karachi)`. `rate_id`, `effective_from`, `effective_until`, tariff rates, and the `UNKNOWN_PRICING` security gate itself were left untouched.
  - Added regression test `test_deepseek_pricing_verified_at_utc_gate()` in `tests/integration/test_deepseek_provider.py` proving admission after `2026-12-19T21:38:00Z` and strict denial (`UNKNOWN_PRICING`) before it.
  - Inside a single atomic transaction on `D:\AI-Assistant\data\assistant.db`, verified the stored DeepSeek row (`6c9a5e10-2d41-4c73-9b14-03d500000101`) had `0` references in `live_test_runs` and `budget_reservations`, replaced it with the corrected revision via `LedgerRecords.ensure_rate()`, and recorded immutable audit event sequence `163` (`rate_revision_verified_at_corrected`).

## 3. DeepSeek Live Qualification Results (P3-01A)

- **Profile**: `deepseek-flash-nonthinking-2026-12` (`deepseek-flash`, endpoint `https://api.deepseek.com`, thinking disabled)
- **Run ID**: `dcbbed09-9145-4f41-8136-7fb950cb88be`
- **Approval UUID (fresh, now consumed)**: `c097ce94-60e4-405d-a0b7-7ef61c51da6c`
- **Scope / Bounds**: max 4 requests, 0 retries, 2,048 input / 512 output tokens per request, 90s deadline, USD 0.01 (`10,000` micro-USD) cap, synthetic public test data only.
- **Wall-clock elapsed**: `6.287s` (`EXIT_CODE=0`).
- **Official pricing check**: Published peak `deepseek-flash` text rates (`$0.30` input/cache miss, `$0.006` cache hit, `$1.20` output per 1M tokens) match the reviewed rate registry.

| Case | Status | Requests | Sanitized Summary |
| --- | --- | ---: | --- |
| **LIVE-01** | **PASS** | 1 | Valid structured `Plan`: `{"steps": ["List the sample colors and sort them alphabetically.", "Return the alphabetized list of sample colors."]}` |
| **LIVE-02** | **PASS** | 2 | Valid tool proposal `fixture_lookup({"key": "sample"})` → application-supplied fixture continuation summarized: `"Synthetic result: blue square."` (no real tool executed) |
| **LIVE-03** | **PASS** | 1 | Short synthetic reply about a digitally generated blue square |

Verified controls: authentication & OpenAI-compatible wire format, exact model selection (`deepseek-flash`), thinking disabled (`reasoning_output_tokens = 0` on all 4 responses), structured output validation, tool proposal validation without unintended execution, native cache-hit normalization (`128` cached tokens on LIVE-02 continuation), zero automatic retries, zero provider fallback, and deadline compliance (`6.29s << 90s`).

## 4. Actual Requests, Token Usage & Expenditure

| Case | Attempt ID | Provider Request ID | In | Cached In | Out | Reasoning | Reserved (μUSD) | Settled (μUSD) | Status |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| LIVE-01 | `e4f400a8-d2f0-4b29-93bb-ee8eda7e38bb` | `cda5c819-c969-43e7-854e-1706b5e23b34` | 301 | 0 | 59 | 0 | 1,229 | 162 | SETTLED |
| LIVE-02 (1) | `455fa86d-bf71-4684-8ea0-f07debaf5b5b` | `74fa0fd3-c543-47db-a2ab-fb3078c06eea` | 285 | 0 | 39 | 0 | 1,229 | 133 | SETTLED |
| LIVE-02 (2) | `1d4e1f1e-2beb-4ad8-8989-623ddb86b93d` | `9692413b-af7f-4938-a35a-fa6144f4a9e0` | 341 | 128 | 28 | 0 | 1,229 | 99 | SETTLED |
| LIVE-03 | `b84c1bd6-44e7-4a84-a521-32393aae21f2` | `511ef972-b68c-4506-a78f-470a2314174a` | 14 | 0 | 32 | 0 | 1,229 | 43 | SETTLED |
| **Total** | **4 attempts** | — | **941** | **128** | **158** | **0** | **4,916** | **437** | **4/4 SETTLED** |

- **Total DeepSeek qualification charge (conservative peak tariff)**: **437 micro-USD (`$0.000437`)** — 4.37% of the `$0.01` run cap.
- **Note on billing reconciliation**: Charges above reflect **application ledger settlement** computed from DeepSeek-reported token/cache usage under conservative peak rates. Because DeepSeek charges 50% off-peak rates outside peak UTC windows, actual invoice cost may be lower. Independent provider invoice/export reconciliation has **not** yet been performed and remains a separate open verification item.

## 5. Budget Reservations, Settlement Status & Ledger Integrity

- **Approval consumed**: `c097ce94-60e4-405d-a0b7-7ef61c51da6c` is now recorded in `live_test_runs` (`id = dcbbed09-9145-4f41-8136-7fb950cb88be`, `request_cap = 4`, `spend_cap = 10000`) and must not be reused.
- **Reservations / Holds**: 4/4 `SETTLED`, `0` `UNCERTAIN`, `0` rows in `budget_month_holds`.
- **December 2026 (`2026-12`) shared ledger balance**:
  - Prior settled: `528` micro-USD (`$0.000528`)
  - New DeepSeek P3-01A settled: `437` micro-USD (`$0.000437`)
  - Updated settled total: **`965` micro-USD (`$0.000965`)**
  - Held: **`0` micro-USD**
  - Remaining available under `$27.00` operational ceiling: **`26,999,035` micro-USD (`$26.999035`)** (`$3.00` protected reserve untouched).
- **Post-run database integrity**: `user_version = 3`, `PRAGMA integrity_check = ok`, `PRAGMA foreign_key_check = []`, `system_control` clear (`stop_latched = 0`, `restore_pending = 0`, `billing_review_pending = 0`), `live_test_runs = 9`, `budget_reservations = 15`, `model_usage = 15`, `conversations = 17` (includes 1 synthetic UI smoke conversation + 1 qualification conversation).
- **Audit trail**: sequence `162` (`live_chat_consent_granted` during zero-spend UI smoke), `163` (`rate_revision_verified_at_corrected`), `164` (`turn_generating`), `165` (`turn_completed`).

## 6. Port 8000 Investigation and Resolution (P3-01B)

- **Listener identified (read-only)**: `127.0.0.1:8000` (`Listen`, 0 established connections) owned by **PID `29372`** (`python.exe`, child of venv shim **PID `32880`**, conhost **PID `11408`**), launched `2026-12-20 01:05:47` as an idle unified-chat `AI-Assistant` instance (`--direct-worker ... --unified-chat --database-url sqlite:///./data/assistant.db --shutdown-on-stdin`).
- **Idle verification**: 0 running `DirectWorker.exe`, 0 non-terminal turns, 0 tasks, 0 approvals, 0 execution attempts.
- **Resolution (owner-approved graceful shutdown)**: Sent `CTRL_C_EVENT` via detached helper. All three processes exited cleanly within timeout; WAL checkpointed and sidecars (`assistant.db-wal`/`-shm`) removed; `assistant.db.lock` released; `127.0.0.1:8000` verified free by socket bind. Zero unrelated processes touched and zero force-termination needed.

## 7. PowerShell 5 and PowerShell 7 Launcher Results (P3-01B)

Command (`P104_RUN_BROWSER_FIXTURE=1`):
```powershell
.\.venv\Scripts\python.exe -m pytest -v tests/integration/test_local_launcher.py::test_real_local_launcher_pairs_and_stops_with_redirected_stdin -o asyncio_default_fixture_loop_scope=function --tb=short --durations=0
```
- `[powershell5]`: **PASSED** (`5.56s` call)
- `[pwsh7]`: **PASSED** (`6.22s` call)
- **Result**: **2 passed in 15.33s**, exit code `0`, `PORT_8000_AFTER=FREE`, zero orphan processes.

## 8. Offline and Cloud Browser UI Verification (P3-01B)

### Offline mode (`scripts/Start-LocalAssistant.ps1 -NoBrowser`)
- Started cleanly (PID `10596`), paired in Playwright (`Offline fixture`, `Connected`).
- Confirmed only console error is `/favicon.ico` returning `403` (expected default-deny static allowlist).
- Confirmed cloud capabilities disabled (`#provider-field` and `#consent-row` hidden).
- Sent synthetic message `"Offline smoke check: confirm streaming"`; received streamed mock reply (`"Response complete."`).
- Closed browser, sent `stop` on stdin → `"Assistant stopped."`, exit code `0`, PID `10596` exited, port `8000` free of listeners.

### Cloud mode (`scripts/Start-LiveAssistant.ps1 -EnvFile D:\AI-Assistant\.env -NoBrowser`, zero paid requests)
- Started cleanly (PID `25424`) with owner-enabled `ENABLE_LIVE_CHAT=true`, paired in Playwright.
- Confirmed provider selector lists all 3 configured profiles: `OpenAI · gpt-6-luna`, `Gemini · gemini-3.5-flash-lite`, and `DeepSeek · deepseek-flash` (`2,048` input / `512` output tokens).
- Verified switching providers updates the label and consent prompt (`Allow sending this message and included conversation context to DeepSeek (deepseek-flash).`), keeps consent unchecked, and keeps `#send` disabled.
- Verified API security & consent gates:
  - Unauthenticated `GET /api/v1/system/status` & `GET /api/v1/conversations` → `401`.
  - `POST /api/v1/conversations/{id}/messages` targeting DeepSeek without consent → `403 CONSENT_REQUIRED`.
  - `POST /api/v1/conversations/{id}/messages` targeting DeepSeek with mismatched/bogus consent → `403 CONSENT_REQUIRED`.
  - `POST /api/v1/conversations/{id}/consent` with `confirmed: false` → `422`.
  - `POST /api/v1/conversations/{id}/consent` with `confirmed: true` → `201` bound to `deepseek` / `deepseek-flash` (no follow-up `/messages` dispatched).
- Verified zero API keys or env-name strings exposed in DOM, `/api/v1/system/status`, or console; `local_chat_enabled = false`, `local_chat_profiles = []`.
- Sent `stop` → `"Live assistant stopped."`, exit code `0`, PID `25424` exited, port `8000` free.
- Verified DB immediately after shutdown: `budget_reservations = 11`, `model_usage = 11`, `budget_month_holds = 0`, `live_test_runs = 8` (**0 paid browser requests**).

## 9. Exact Changed Files

- **Preserved Git index**: All **27 staged Phase 3 files** from the offline delivery remain staged in the index untouched.
- **Unstaged working-tree edits from P3-01A / P3-01B**:
  - `src/ai_assistant/llm/profiles.py` (`verified_at` UTC fix and `source` clarification on DeepSeek profiles)
  - `tests/integration/test_deepseek_provider.py` (added `test_deepseek_pricing_verified_at_utc_gate`)
  - `docs/08_ROADMAP_AND_GATES.md`
  - `docs/phase-3/DEEPSEEK_HANDOFF.md`
  - `docs/phase-3/VERIFICATION.md`
  - `docs/phase-3/P3_01A_01B_ACCEPTANCE.md` (untracked report updated here)
- **Dependencies**: None changed (`pyproject.toml` and `uv.lock` untouched).
- **Local untracked artifacts**: `.playwright-mcp/` created by Playwright MCP during UI smoke; `data/backups/pre-migration-0003-2026-12-20.sqlite` (Git-ignored); `artifacts/p3-01b-c097ce94/` (prior blocked-preflight metadata, Git-ignored).

## 10. Tests Executed and Durations

| Check | Result | Duration |
| --- | --- | ---: |
| `test_real_local_launcher_pairs_and_stops_with_redirected_stdin` (`powershell5`, `pwsh7`) | **2 passed** (`5.56s`, `6.22s` calls) | `15.33s` |
| `tests/integration/test_deepseek_provider.py` + `tests/provider/test_live_provider_integration.py` (post `verified_at` fix) | **50 passed** | `10.76s` |
| `ruff check`, `ruff format --check`, `mypy` on edited files | **All passed** (Ruff clean, 2 formatted, 1 mypy clean) | `~2.85s` |
| `live_harness --execute` (`deepseek-flash-nonthinking-2026-12`, LIVE-01..03) | **3/3 PASS, 4/4 SETTLED** | `6.287s` |
| Prior P3 offline regression (not repeated) | 857 passed, 1 skipped, 2 deselected (the 2 deselected are the 2 launcher tests now **PASS**) | `246.13s` |

Not repeated (per plan): 857-test offline regression suite, formal Direct hardware qualification, model benchmarks, physical voice or real desktop mutation tests.

## 11. Remaining Blockers and Limitations

- **Independent provider billing reconciliation**: Open. Application settlement (`437` micro-USD peak conservative) has not yet been compared against a real DeepSeek account export/invoice.
- **Live browser chat inference**: Not tested with real paid spend under the 4-request harness approval; requires a separate minimal approval if desired.
- **Phase 2 gates unchanged**: Production Direct remains denied (failed formal qualification preserved), independent voice/audio hardware qualification remains pending, real desktop mutation remains gated, and specialist CLI/browser agents remain disabled.
- **Minor cosmetic note**: `/favicon.ico` returns `403` in browser console due to default-deny static allowlist; non-blocking.
- **`DEFAULT_MODEL_PROVIDER`/`DEFAULT_MODEL_NAME` in `.env`**: Observed as `google` / `gemini-3.1-flash-lite` (overridden by live launcher/harness). Owner may clear them for hygiene per `.env.example`.

## 13. Readiness for P3-01C — Hybrid Process and Credential-Boundary Architecture

**Ready for architectural review / ADR drafting (NOT started).**
- Both P3-01A (bounded live DeepSeek provider verification & ledger settlement) and P3-01B (port cleanup, PS5/PS7 launcher verification, offline & zero-spend cloud UI verification) are complete and verified.
- Cloud/local mutual exclusion and per-turn destination-bound consent remain strictly enforced.
- Before implementing P3-01C (simultaneous local and cloud operation), complete a separate owner-approved architectural review and ADR defining the cloud-owning process boundary, typed IPC, shared ledger ownership, cancellation/stop ordering, restart reconciliation, redacted transfer, and proof that local workers never inherit cloud credentials.
