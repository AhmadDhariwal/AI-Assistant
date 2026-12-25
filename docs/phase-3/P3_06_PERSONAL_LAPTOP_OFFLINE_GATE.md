# P3-06: Personal Laptop Sync and Offline Gate Report (No Live Calls)

- **Date**: `2026-12-24` (`2026-12-24T16:55–17:23Z` UTC)
- **Host / Path**: Commissioned personal laptop `DESKTOP-3COFRHD`, `D:\AI-Assistant`
- **Branch**: `feature/P2`
- **Live calls / spend**: **NONE** (`$0.00`, `0` provider/Tavily/OpenAI calls, `0` Codex live runs, Items B & C not executed)
- **Source / DB / Vault / Commissioning edits**: **NONE** (only `git fetch`, `git merge --ff-only`, one SQLite backup, Angular production build, and this new report file)

---

## 1. Git Sync Summary (HEAD Before / After & Commits Received)

| Item | Value |
| --- | --- |
| HEAD before | `452f6890ecb54d960388a924308eb5452771f1fd` |
| `origin/feature/P2` (fetched) | `e21a85359c00d65da99cb6170909ff294740ac96` (matches requested TARGET) |
| Local-only commits | `0` |
| Untracked files / collisions | `0` / `0` |
| Sync command | `git merge --ff-only origin/feature/P2` (`rc=0`) |
| HEAD after | `e21a85359c00d65da99cb6170909ff294740ac96` |
| Tracked working tree after | Clean (`git diff --stat` empty) |

**Commits received (3):**
1. `66938d5` — `Complete P3-06 offline acceptance and final review fixes`
2. `eb38171` — `Fix the Phase 3 final architectures`
3. `e21a853` — `Fix the file system`

---

## 2. Verification Summary Table

| Check | Result | Evidence |
| --- | --- | --- |
| Stage 1: Host, path, branch, clean tree, fetch | **PASS** | `DESKTOP-3COFRHD`, `D:\AI-Assistant`, `feature/P2`, `origin/feature/P2 == TARGET`, `0` local-only commits, `0` collisions |
| Stage 1: App stopped & ports `8000` / `49871` free | **PASS** | `ap-status`: no managed Studio instance; `Get-NetTCPConnection` / `netstat`: no listeners on `8000` or `49871` |
| Stage 1: SQLite backup & read-only DB check | **PASS** | Standalone backup `data\backups\pre-p306-sync-2026-12-24.sqlite` (`417,792` B, `v5`, `integrity=ok`, `fk=0`, `26` `SETTLED`, `3,934` µUSD, `0` holds) |
| Stage 1: Owner vault check | **PASS** | `data\assistant.db.owner.db` absent (not created) |
| Stage 2: Fast-forward sync to TARGET | **PASS** | `HEAD == e21a85359c00d65da99cb6170909ff294740ac96`, tracked files clean |
| Stage 3.1: `verify_codex_runtime_attestation` | **PASS** | `eligible=true`, `blockers=[]`, `rust-v0.179.0`, WFP weight `65532`, `7` filters, digest matches expected |
| Stage 3.2: `tiktoken` offline cache check | **PASS** | Both cache files present in `%TEMP%\data-gym-cache` with exact SHA-256; all 3 encodings load offline; synthetic `27,667` B payload estimates `9,789` tokens (`<= 24,576`) |
| Stage 3.3: Reviewed model profiles valid dates | **PASS** | Both `openai-gpt-6-luna-standard-2026-12` and `deepseek-flash-nonthinking-2026-12` valid until `2027-01-01T00:00:00+00:00` (`175.06` h remaining) |
| Stage 3.4: Windows SDK & MSVC tools | **PASS** | Windows Kits `10.0.22621.0` & `10.0.26100.0`; VS 2022 Community `17.14.36414.22`, MSVC `14.44.35207` (`cl.exe` present) |
| Stage 3.5: `ap-doctor` (booleans only) | **PASS** | `healthy=True`; cloud mode (`ap-clp`) configured (`live_chat=True`), DeepSeek configured, Tavily configured, OpenAI configured; optional `ap-hp` unset (`WARN`) |
| Stage 4.1: `uv lock --check --offline` | **PASS** | `Resolved 93 packages in 114ms` (`rc=0`) |
| Stage 4.1: `ruff check src tests` | **PASS** | `All checks passed!` (`rc=0`) |
| Stage 4.1: `ruff format --check src tests` | **PASS** | `202 files already formatted` (`rc=0`) |
| Stage 4.1: `mypy` | **PASS** | `Success: no issues found in 126 source files` (`rc=0`) |
| Stage 4.2: Frontend lock match (no `npm ci`) | **PASS** | `572` lock / `467` installed, `0` missing non-optional, `0` extra, `0` version diffs (`105` optional packages omitted) |
| Stage 4.2: Frontend `typecheck` | **PASS** | Exit `0` |
| Stage 4.2: Frontend `test` (`--watch=false`) | **PASS** | `41` files passed, **`79/79` tests passed** in `9.33s` (`rc=0`) |
| Stage 4.2: Frontend production `build` | **PASS** | Initial `474.24 kB` (`117.92 kB` transfer), `styles` `72.79 kB`, `0` warnings, `7.975s` (`rc=0`) |
| Stage 4.3: Full single-process pytest (`-rs`, `P104_RUN_BROWSER_FIXTURE=1`) | **FAIL** | **`1,327` passed, `1` failed, `1` skipped** (`1,329` collected, `715.13s`). Single failure: stale assertion `1000 == 1024` in `test_codex_p304b.py:1302` |
| Stage 4.4: Mock-mode Chromium UI inspection (`7` routes × `4` viewports) | **PASS** *(minor note)* | `28/28` checks: `0` CSP violations, `0` console/log errors, `0` doc/`<main>` horizontal overflows, `0` top bar overlaps (`12 px` gap). Noted `/settings` `Appearance` tab past `vw` at `768 px` (see Section 4 note) |
| Stage 4.5: 5-minute idle backend (no browser) | **PASS** | Real backend PID `33876`: **`0.396%` CPU** (down from `10.07%`), **`106.48 MiB`** avg WS, **`89.93 MiB`** avg private, **`0.0333` SQLite reads/s** (`10` reads / `300s`) |
| Stage 4.6: Post-gate DB, vault, ports & Git check | **PASS** | `assistant.db` byte-for-byte identical; vault still absent; ports `8000`/`49871` free; tracked files clean |
| Item B live qualification | **NOT RUN** | Requires separate owner approval |
| Item C live qualification | **NOT RUN** | Requires separate owner approval (and fixing stale test assertion first) |

---

## 3. Commissioning Checks (Read-Only)

### 3.1 Codex Runtime Attestation (`verify_codex_runtime_attestation`)
`Commission-CodexIsolation.ps1` was **not** executed in any mode.

| Field | Value |
| --- | --- |
| `eligible` | **`true`** |
| `blockers` | `[]` |
| `executable_path` | `D:\AI-Assistant\vendor\codex\rust-v0.179.0\codex.exe` (`rust-v0.179.0`) |
| `executable_sha256` | `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` |
| `wfp_enforcer_sha256` | `dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21` |
| `appcontainer_profile` | `AI.Assistant.Codex` |
| `appcontainer_sid` | `S-1-15-2-1405569583-1531935076-1299559478-3473468300-3642505175-1553942093-2534101855` |
| `broker_endpoint` | `http://127.0.0.1:49871/v1` |
| `wfp_verified` | **`true`** |
| `wfp_sublayer_weight` / expected | **`65532`** / `65532` |
| `wfp_filter_count` | **`7`** |
| `wfp_policy_digest` | `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377` |
| `wfp_policy_digest_expected` | `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377` |
| `clear_action_right` | `false` |
| `external_preempting_permits` | `0` |
| `phase2_provider_present` / `phase2_sublayer_present` | `false` / `false` |
| `attested_at` | `2026-12-24T16:56:03.649554+00:00` |

### 3.2 Token Counter (`tiktoken`) Offline Cache Check
Checked **before** importing/calling `tiktoken`. `TIKTOKEN_CACHE_DIR` and `DATA_GYM_CACHE_DIR` are unset; default cache directory `%TEMP%\data-gym-cache` (`C:\Users\Ahmad\AppData\Local\Temp\data-gym-cache`) contains both verified files:

| Encoding | Cache file key | Size (B) | SHA-256 Match |
| --- | --- | ---: | --- |
| `cl100k_base` | `9b5ad71b2ce5302211f9c61530b329a4922fc6a4` | `1,681,126` | **PASS** (`223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7`) |
| `o200k_base` / `o200k_harmony` | `fb374d419588a4632f3f557e76b4b70aebbca790` | `3,613,922` | **PASS** (`446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d`) |

After confirming both hashes, `_tiktoken_encodings()` loaded all 3 encodings offline (`o200k_base`, `o200k_harmony`, `cl100k_base`). On a synthetic `27,667`-byte JSON payload, `estimate_codex_openai_input_tokens` returned **`9,789`** tokens (well below the `24,576` limit), whereas the fallback wire-byte estimate would be `27,923` (`> 24,576`).

### 3.3 Reviewed Model Profiles & Unified Codex Limits
Checked at `2026-12-24T16:56:06.337444+00:00`:

| Profile Key | Valid Now | Effective From | Effective Until | Remaining |
| --- | --- | --- | --- | ---: |
| `openai-gpt-6-luna-standard-2026-12` | **PASS** | `2026-12-06T00:00:00+00:00` | `2027-01-01T00:00:00+00:00` | `175.06` h |
| `deepseek-flash-nonthinking-2026-12` | **PASS** | `2026-12-06T00:00:00+00:00` | `2027-01-01T00:00:00+00:00` | `175.06` h |

`CODEX_RUN_LIMITS`: `max_requests=3`, `max_request_input_tokens=24576`, `max_request_output_tokens=1024`, `max_admitted_input_tokens=30000`, `max_actual_input_tokens=20000`, `max_total_output_tokens=1000`, `deadline_seconds=60`, `spend_cap_micro_usd=50000`.

### 3.4 Windows SDK & MSVC Tools
- Windows Kits `10\Include` & `10\Lib`: `10.0.22621.0`, `10.0.26100.0`
- Windows Kits `10\bin`: `10.0.14393.0`, `10.0.15063.0`, `10.0.16299.0`, `10.0.17134.0`, `10.0.22621.0`, `10.0.26100.0`
- Visual Studio 2022 Community `17.14.36414.22` (`C:\Program Files\Microsoft Visual Studio\2022\Community`)
- MSVC toolset `14.44.35207`: `cl.exe` **present** (`VC\Tools\MSVC\14.44.35207\bin\Hostx64\x64\cl.exe`)

### 3.5 `ap-doctor` Readiness (No Secret Values Printed)
- `healthy`: `True` (`rc=0`)
- Cloud mode (`ap-clp`): **configured** (`live_chat=True`, valid)
- DeepSeek: **configured** (valid syntax)
- Tavily: **configured** (valid syntax)
- OpenAI: **configured** (valid syntax)
- Optional hybrid mode (`ap-hp`): **not configured** (`WARN`, `HYBRID_PROFILE` unset; does not affect `ap-clp`)
- Schema check: `assistant.db` at current schema `v5` (`quick_check=ok`)
- Port `8000`: free

---

## 4. Test Totals, Failures, Skips & UI Inspection

### 4.1 Full Single-Process pytest Suite
Executed once in one process (no parallel shards, live dispatch and credential env vars removed, `P104_RUN_BROWSER_FIXTURE=1`, `-rs`). *(Initial launch with `-I` stopped at collection on `from scripts import provision_runtime` in `tests/unit/test_provision_runtime.py`; run without `-I` using `-B` collected all `1,329` items cleanly.)*

- **Totals**: **`1,329` collected — `1,327` passed, `1` failed, `1` skipped, `0` errors** (`715.13s` / `11m55s`)

#### Every Failure (`1`)
1. **`tests/integration/test_codex_p304b.py::test_real_codex_offline_pricing_calc_qualification_end_to_end`** — **FAILED** (`0.616s`)
   - Exact error: `AssertionError: assert 1000 == 1024` at `tests/integration/test_codex_p304b.py:1302` (`assert body.get("max_output_tokens") == 1_024`), causing the mock upstream to throw inside the broker request handler and `codex.exe` to exit `1` (`stream disconnected before completion: error sending request`).
   - **Root cause (read-only diagnosis; no source/test edited)**: Commit `eb38171` added `CODEX_RUN_LIMITS.max_total_output_tokens = 1_000` (`src/ai_assistant/coding/limits.py`) and updated `CodexBrokerPolicy.max_total_output_tokens` (`src/ai_assistant/coding/broker.py:149-154`) to default to `1_000` with `le=1_000`. In `broker.py:501`, the broker correctly clamps forwarded `max_output_tokens` to `min(payload.get(output_key) or policy.max_output_tokens, remaining)` = `1000`. The test constructs `CodexBrokerPolicy(..., max_output_tokens=1_024)` without changing `max_total_output_tokens` and still asserts the old P3-04B value `1_024`. Because this test was skipped on the uncommissioned company laptop, commit `eb38171` missed updating the stale assertion.

#### Every Skip (`1`)
1. **`tests/integration/test_real_git_broker.py::test_default_git_candidate_fails_closed_without_system_git`** — **SKIPPED** (`0.200s`): `System Git for Windows is installed in Program Files.`
   *(All `5` symlink tests in `tests/integration/test_windows_tool_paths.py` **passed** here — `0` symlink skips.)*

#### All 13 Codex / SDK Tests Previously Skipped on Company Laptop
All 13 ran here (`0` skipped):

| # | Test | Result | Time (s) |
| ---: | --- | --- | ---: |
| 1 | `test_codex_p304b.py::test_real_pinned_codex_project_local_discovery_block_and_offline_compat` | **PASSED** | `4.325` |
| 2 | `test_codex_p304b.py::test_real_codex_lpac_agent_iso_01_filesystem_process_and_cleanup` | **PASSED** | `6.223` |
| 3 | `test_codex_p304b.py::test_real_codex_offline_pricing_calc_qualification_end_to_end` | **FAILED** | `0.616` |
| 4 | `test_codex_p304b.py::test_codex_policy_enforcer_plan_and_script_ast` | **PASSED** | `3.782` |
| 5 | `test_codex_p304b.py::test_codex_runtime_attestation_deterministic_states` | **PASSED** | `9.757` |
| 6 | `test_codex_p304b.py::test_codex_runtime_attestation_live_host_os` | **PASSED** | `2.226` |
| 7 | `test_codex_p304b.py::test_codex_policy_enforcer_windows_sdk_abi_parity` | **PASSED** | `4.833` |
| 8 | `test_coding_workflow_p304c.py::test_p304c_real_codex_seven_stage_workflow_apply_and_rollback` | **PASSED** | `10.661` |
| 9 | `test_coding_workflow_p304c.py::test_p304c_incomplete_provider_response_refused_as_success` | **PASSED** | `6.269` |
| 10 | `test_coding_workflow_p304c.py::test_p304c_stale_patch_and_rollback_conflicts` | **PASSED** | `7.108` |
| 11 | `test_coding_workflow_p304c.py::test_p304c_attestation_drift_cancel_and_emergency_stop` | **PASSED** | `1.112` |
| 12 | `test_coding_workflow_p304c.py::test_p304c_budget_exhaustion_denied` | **PASSED** | `1.060` |
| 13 | `test_coding_workflow_p304c.py::test_p304c_cancel_active_running_codex_execution` | **PASSED** | `6.252` |

#### Status of the 4 Earlier Company-Laptop Failures
All 4 **passed** on the first try:
- `test_hw01_benchmark.py::test_host_profile_collection_and_canonical_workloads_are_readonly_and_complete`: **PASSED** (`2.646s`)
- `test_hw01_benchmark.py::test_hw01_inspect_cli_outputs_clean_json`: **PASSED** (`2.615s`)
- `test_policy_verifier_executable.py::test_standalone_voice_and_direct_bypass_legacy_wfp_and_fail_closed_uncommissioned[voice_ready-voice]`: **PASSED** (`0.149s`)
- `test_chat_admission_browser.py::test_submission[hybrid]`: **PASSED** (`12.309s`)

### 4.2 Mock-Mode Headless Chromium UI Inspection
Served freshly built `frontend/dist/ai-assistant/browser` in mock mode against a disposable owner-ACL SQLite DB under `%TEMP%` (deleted afterwards). Checked `/chat`, `/research`, `/tasks`, `/coding`, `/approvals`, `/workspace`, `/settings` at `1440×900`, `768×1024`, `390×844`, and `360×800` (`28` checks total):
- CSP violations: **`0`**
- Console / runtime / log errors: **`0`**
- Document or `<main>` horizontal overflow (`scrollWidth > innerWidth`): **`0`**
- Top bar geometry (`<header>`): `overflowX = 0`, `overlaps = []`, `12 px` gap between `.ai-topbar__left` and `.ai-topbar__right` at all 4 widths (height `56 px` desktop/tablet, `57 px` mobile). The known `360–767 px` visual top bar spacing note was left untouched (no fixes made).
- Minor note: on `/settings` at `tablet-768` (`768×1024`), the `Appearance` tab button sits at `left: 772, right: 879` (past `vw = 768`, without causing document horizontal overflow). Closed off-canvas mobile drawer items report `left < 0` as expected when collapsed.

---

## 5. Database, Backup, Budget & Owner Vault Before vs. After

| Metric | Before Sync (Stage 1) | Standalone Backup (`pre-p306-sync-2026-12-24.sqlite`) | After Gate (Stage 4.6) |
| --- | --- | --- | --- |
| File size (bytes) | `417,792` | `417,792` | `417,792` |
| SHA-256 | `85cf108f93ea682eb1d1c6b65b4e5d30d57b38fc9ee2af6c73ba7a9df72a2ed9` | `c5a5c4ca98f01dce1e83ad2ff8915680536d8d3c560769b26b800c37023aa16e` *(standalone `DELETE` journal mode)* | `85cf108f93ea682eb1d1c6b65b4e5d30d57b38fc9ee2af6c73ba7a9df72a2ed9` *(identical)* |
| Sidecars (`-wal` / `-shm`) | `0` / `32,768` | None (standalone) | `0` / `32,768` |
| `PRAGMA user_version` | `5` | `5` | `5` |
| `PRAGMA integrity_check` | `['ok']` | `['ok']` | `['ok']` |
| `PRAGMA foreign_key_check` | `[]` | `[]` | `[]` |
| Reservations by status | `SETTLED: 26` (`max_sum: 49,998`) | `SETTLED: 26` (`max_sum: 49,998`) | `SETTLED: 26` (`max_sum: 49,998`) |
| `2026-12` settled total | **`3,934` µUSD** (`26` rows) | **`3,934` µUSD** (`26` rows) | **`3,934` µUSD** (`26` rows) |
| Active reservations / holds | `0` / `0` | `0` / `0` | `0` / `0` |
| Emergency Stop (`system_control`) | `stop_latched=0`, `generation=4`, `stop_audit_sequence=196`, `reset_audit_sequence=197`, `restore_pending=0`, `billing_review_pending=0` | Identical | Identical |
| Owner vault (`assistant.db.owner.db`) | Absent | N/A | Absent |

Zero drift against the previous personal-laptop record (`26` reservations, `3,934` µUSD, `0` holds).

---

## 6. Five-Minute Idle Performance (No Browser)

Measured in mock mode against a disposable owner-ACL SQLite DB under `%TEMP%` with `0` HTTP requests during the `300.0s` window (`1` startup `/health` check excluded, `10.0s` warmup prior to window). Note: on Windows with `uv`, `.venv\Scripts\python.exe` spawns a launcher shim (`PID 6020`); the first attempt sampled the shim (`5.14 MiB` WS, `0.0%` CPU) and was repeated directly against the **real backend Python interpreter (`PID 33876`)** reported below:

| Metric | Previous Personal-Laptop Record (`30s`) | TARGET (`300.0s`, no browser) |
| --- | ---: | ---: |
| Backend CPU (% of 1 logical core) | `10.07%` | **`0.396%`** (`1.1875s` / `300.0s` — **`25.4×` lower**) |
| Working Set (min / avg / max / peak MiB) | `136.38` avg / `136.39` peak | `106.28` / **`106.48`** / `106.61` / **`107.11`** |
| Private memory (min / avg / max MiB) | `115.23` avg | `89.76` / **`89.93`** / `90.02` |
| SQLite reads in `300s` / reads per second | Not measured here | **`10`** / **`0.0333 reads/s`** (exact 30s idle fallback heartbeat) |
| SQLite writes in `300s` / writes per second | — | `0` / `0.0000 writes/s` |
| Startup to `READY` / graceful shutdown | `10.273s` / `1.49s` | `9.781s` / `0.656s` (`rc=0`) |
| HTTP requests during idle window | — | `0` |

---

## 7. Separate Readiness Decisions (Live Testing Requires Owner Approval)

### Item B — Live Connected Research & Grounded Synthesis: **`READY`**
- Synced cleanly to `e21a853`; `deepseek-flash-nonthinking-2026-12` profile is valid until `2027-01-01T00:00:00Z` (`175.06 h` left).
- `ap-doctor` confirms `ap-clp` cloud mode, DeepSeek, and Tavily are configured (`healthy=True`).
- Static checks (`uv lock`, `ruff`, `mypy`), Angular (`typecheck`, `79/79` tests, prod build `474.24 kB`), all research/synthesis/evidence/orchestration/browser pytest tests, UI inspection (`0` CSP / `0` console errors), 5-min idle performance (`0.396%` CPU, `0.0333` reads/s), and DB/vault integrity all passed.
- The single pytest failure is isolated to a stale P3-04B Codex unit/integration test assertion and does not affect Item B.
- **Separate explicit owner approval is required before running Item B live.**

### Item C — Live Connected Codex Coding Orchestration: **`NOT READY`**
- All host commissioning prerequisites **passed**: `verify_codex_runtime_attestation` `eligible=true` (`rust-v0.179.0`, enforcer hash verified, WFP weight `65532`, `7` filters, digest matches expected, `blockers=[]`), `tiktoken` cache SHA-256 verified offline (3 encodings loaded; `9,789 <= 24,576`), `openai-gpt-6-luna-standard-2026-12` valid until `2027-01-01T00:00:00Z`, Windows SDK `10.0.26100.0` + MSVC `14.44.35207` present, OpenAI configured, all `6/6` `test_coding_workflow_p304c.py` tests passed, and all `37/37` `test_codex_limits_p306.py` tests passed.
- **Why NOT READY**: the offline gate on TARGET did **not** pass cleanly because **`tests/integration/test_codex_p304b.py::test_real_codex_offline_pricing_calc_qualification_end_to_end` FAILED** (`AssertionError: assert 1000 == 1024` at line `1302`). Although the broker behavior is correct (clamping `max_output_tokens` to `CODEX_RUN_LIMITS.max_total_output_tokens = 1_000`), that test assertion must be updated and re-verified before authorizing Item C live execution.

---

## 8. Engineering Report Notes (AGENTS.md)
- **Files created/changed**:
  - Updated checkout via fast-forward to `e21a85359c00d65da99cb6170909ff294740ac96` (3 commits).
  - Created backup `data\backups\pre-p306-sync-2026-12-24.sqlite` (`417,792` B, verified standalone).
  - Rebuilt ignored Angular production output `frontend\dist\ai-assistant`.
  - Created this new report `docs\phase-3\P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md`.
  - Zero tracked files edited; zero commits or pushes.
- **Dependencies added**: None (`uv lock --check --offline`: `93` packages).
- **Security considerations**: `.env` values, API keys, tokens, and passwords were never read or printed; real `assistant.db` opened strictly read-only (`?mode=ro` + `PRAGMA query_only=ON`); owner vault untouched; `Commission-CodexIsolation.ps1` not run; live dispatch disabled for all tests; ports `8000` and `49871` verified free before and after.
- **Limitations**: Item B and Item C live calls were not run; known top bar spacing at `360–767 px` and `/settings` `Appearance` tab horizontal clipping at `768 px` were not modified; `test_real_codex_offline_pricing_calc_qualification_end_to_end` remains failing until its stale `1_024` assertion is updated to match `CODEX_RUN_LIMITS.max_total_output_tokens = 1_000`.
- **Next step**: **STOP.** Owner decides whether to authorize (1) updating the stale assertion at `tests/integration/test_codex_p304b.py:1302`, (2) Item B live rerun, and (3) Item C live run after the test fix.
