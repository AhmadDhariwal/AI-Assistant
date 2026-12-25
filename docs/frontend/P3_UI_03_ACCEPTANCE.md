# P3-UI-03 Acceptance Report — Angular Production Cutover (Track A) & Codex Commissioning Prep (Track B)

## 1. Executive Summary & Reconciled Git Baseline

- **Date**: `2026-12-21`
- **Branch / HEAD**: `feature/P2` @ `a1039aef8df94ad8edf774053bb9a1c24575a138`
- **Pre-existing Staged Owner Changes Preserved**: All `9` pre-existing staged paths (`08_ROADMAP_AND_GATES.md`, `P3_UI_02_ACCEPTANCE.md`, `ui-dialog.service.spec.ts`, 5 SCSS files, `test_local_ollama_chat.py`) remain preserved intact. **`0` commits, `0` pushes, `0` merges, `0` resets.**
- **Track A Disposition**: **`PASS — Angular Studio v2 is now the default frontend`** across `config.py` and all five standard PowerShell launchers. Explicit `-UiFrontend legacy` rollback and automatic missing/incomplete-build fallback remain verified and intact. Legacy `src/ai_assistant/api/web/` was **not** deleted.
- **Track B Disposition**: **`PREPARED — Stopped at Real Codex Commissioning Authorization Checkpoint`**. Reused completed P3-04A/P3-04B coding modules; pinned `rust-v0.179.0` with exact SHA-256 digests and project-local `vendor/codex/` discovery; added the 7-stage P3-04C workflow contract (`execution_permitted: false`). **Zero** software installed, **zero** privileges elevated, **zero** WFP/Firewall rules modified, **zero** paid calls.
- **SQLite Ledger (`D:\AI-Assistant\data\assistant.db`)**: Unchanged — schema **v3**, `2026-12` settled spend **`1,570` µUSD (`$0.001570`)** across `18` settled reservations, **`0`** open holds (`[]`), `system_control = (1, 0, 4, None, 196, 197, 0, 0)`.
- **Port `8000` Note**: PID `32524` (parent `pwsh.exe` PID `19460`, started `22:20:23` by the owner as `Start-LocalAssistant.ps1 -UiFrontend angular`) was left **untouched**. All automated launcher and Chromium cutover verification runs executed cleanly on isolated ephemeral ports without affecting the owner's session.

---

## 2. Track A — Changed Configuration, CLI & Launcher Files

| File | Change |
| --- | --- |
| [config.py](file:///d:/AI-Assistant/src/ai_assistant/config.py#L275) | Changed `ui_frontend: Literal["legacy", "angular"] = "legacy"` → **`"angular"`**. |
| [__main__.py](file:///d:/AI-Assistant/src/ai_assistant/api/__main__.py#L151) | Updated `--ui-frontend` help text to `(default: angular)`. |
| [.env.example](file:///d:/AI-Assistant/.env.example#L37-L39) | Documented commented `# UI_FRONTEND=angular` option and legacy rollback/fallback. |
| [Start-LocalAssistant.ps1](file:///d:/AI-Assistant/scripts/Start-LocalAssistant.ps1#L8-L9) | Changed default `$UiFrontend` `'legacy'` → **`'angular'`** (`-UiFrontend legacy` preserved). |
| [Start-LiveAssistant.ps1](file:///d:/AI-Assistant/scripts/Start-LiveAssistant.ps1#L11-L12) | Changed default `$UiFrontend` `'legacy'` → **`'angular'`** (`-UiFrontend legacy` preserved). |
| [Start-UnifiedAssistant.ps1](file:///d:/AI-Assistant/scripts/Start-UnifiedAssistant.ps1#L15-L16) | Changed default `$UiFrontend` `'legacy'` → **`'angular'`** (`-UiFrontend legacy` preserved). |
| [Start-OllamaAssistant.ps1](file:///d:/AI-Assistant/scripts/Start-OllamaAssistant.ps1#L8-L9) | Changed default `$UiFrontend` `'legacy'` → **`'angular'`** (`-UiFrontend legacy` preserved). |
| [Start-DirectAssistant.ps1](file:///d:/AI-Assistant/scripts/Start-DirectAssistant.ps1#L10-L11) | Changed default `$UiFrontend` `'legacy'` → **`'angular'`** (`-UiFrontend legacy` preserved). |

Zero local/cloud model enablement flags, authentication rules, CSP directives, or budget limits were modified.

---

## 3. Angular Default Startup, Legacy Rollback & Fallback Verification

Verified via real headless Chromium (`verify_p3_ui_03_cutover.py`, ephemeral ports preserving owner PID `32524` on port `8000`):

| Case | Args / Dist | Served UI | Key Assertions | Result |
| --- | --- | --- | --- | --- |
| **`default_angular`** | No `-UiFrontend` flag, valid dist | **Angular Studio v2 (`<ai-root>`)** | Strict CSP (`0` violations), `0` console errors, pairing succeeded, offline mock reply rendered, `/coding` showed 7-stage P3-04C contract with all execution buttons disabled, `/settings` reported `Active UI: angular`, graceful stop (`rc = 0`, `"Assistant stopped."`) | **PASS** |
| **`legacy_rollback`** | `-UiFrontend legacy`, valid dist | **Legacy (`#pair-form`)** | Strict CSP (`0` violations), `0` console errors, `#pair-form[data-ready="true"]`, live pairing succeeded, graceful stop (`rc = 0`, `"Assistant stopped."`) | **PASS** |
| **`missing_build_fallback`** | No `-UiFrontend` flag, **no `frontend/dist/`** | **Legacy fallback (`#pair-form`)** | FastAPI fell back automatically with zero crash, strict CSP (`0` violations), pairing succeeded, graceful stop (`rc = 0`, `"Assistant stopped."`) | **PASS** |

*(Also covered deterministically in `test_angular_integration.py` for valid dist, explicit `legacy` rollback, missing dist, and incomplete dist missing a referenced CSS asset, plus `test_local_launcher.py` across both PowerShell 5.1 and PowerShell 7.)*

---

## 4. Track B — P3-04B Commissioning Prep & P3-04C Angular Workflow Contract

Full technical details and rollback steps are recorded in [P3_04B_READINESS.md Section 10](../phase-3/P3_04B_READINESS.md#L166-L234):

- **Reused existing modules** (nothing recreated): `CodingAgentAdapter`, `CodexCodingAgentAdapter`, `CodexApiBroker`, `AGENT-ISO-01`/`02` LPAC probes, `WindowsJob`, `ApprovalManager`, `LedgerRecords`, and independent diff/test verification.
- **Pinned official releases verified** (via GitHub API):
  - **OpenAI Codex CLI `rust-v0.179.0`** (`2026-12-17T22:51:58Z`): `.zip` `205,904,572 B` (SHA-256 `d82d17aad1...`), unpacked `codex.exe` `406,134,576 B` (SHA-256 `a6820f2e50...`), project-local target `vendor\codex\rust-v0.179.0\codex.exe` (wired into `ARTIFACT_PINS` in [provisioning.py](file:///d:/AI-Assistant/src/ai_assistant/runtime/provisioning.py) and `trusted_vendor_root` in [discovery.py](file:///d:/AI-Assistant/src/ai_assistant/coding/discovery.py) while keeping `CWD_HIJACK_DENIED` active everywhere else).
  - **System MSI PowerShell `7.6.11`** *(optional, elevated sandbox only)*: `PowerShell-7.6.11-win-x64.msi` `118,083,584 B` (SHA-256 `630c66f5d3...`), since host `pwsh` is MS Store `v7.7.1` and `v7.7.1` ships `.zip` only for `win-x64`.
- **Store `OpenAI.Codex` (`26.1212.5555.0`)**: Detected read-only under `WindowsApps`; intentionally **not** reused (desktop-managed, auto-updated, non-pinned).
- **Administrator privileges**: **Not required** for project-local binary placement; **genuinely necessary** for per-AppContainer-SID WFP broker-only network pinning (`AGENT-ISO-02`, blocking direct `api.openai.com` bypass) and optional MSI PS7 + `codex sandbox setup --elevated --current-user`.
- **P3-04C 7-stage backend + Angular contract** added in [schemas.py](file:///d:/AI-Assistant/src/ai_assistant/api/schemas.py), [services.py](file:///d:/AI-Assistant/src/ai_assistant/api/services.py), [api.models.ts](file:///d:/AI-Assistant/frontend/src/app/core/api/api.models.ts), [coding.store.ts](file:///d:/AI-Assistant/frontend/src/app/core/state/coding.store.ts), and [coding.component.ts](file:///d:/AI-Assistant/frontend/src/app/features/coding/coding.component.ts):
  1. `User request` (`READY`) → 2. `Task proposal` (`READY`) → 3. `Owner approval` (`BLOCKED`) → 4. `Isolated execution` (`BLOCKED`) → 5. `Independent verification` (`PENDING`) → 6. `Diff review` (`PENDING`) → 7. `Explicit application` (`PENDING`).
  - Execution buttons strictly bind to `[disabled]="!agent.execution_permitted"`; `execution_permitted` remains `false`.
  - Fixed latent attribute bug in `services.py` (`item.rejection_reason` → `item.trust_rejection_reason` for `capability_state == "blocked" and not item.trust_verified`).
- **Bounded qualification caps exposed in `policy_summary`**: `max_requests = 4`, `max_input_tokens = 4096`, `max_output_tokens = 1024`, `timeout_seconds = 60`, `spend_cap_micro_usd <= 50,000` (`$0.05`), `allow_retries = false`, `allow_fallback = false`, `allow_git_mutations = false`, `allow_auto_apply = false`.

---

## 5. Exact Focused Verification Results

*(Per Track A scope, the full 1,047-test suite was **not** repeated for this frontend default change; targeted suites covered every touched contract and launcher path.)*

| Command / Verification | Exact Result | Duration |
| --- | --- | --- |
| Angular `npm run typecheck` | **Exit `0`** | included in `35s` |
| Angular `npm test` (Vitest) | **`12/12` files, `23/23` tests passed** (incl. P3-04C workflow + disabled button assertions) | `6.92s` |
| Angular `npm run build` (prod) | **Exit `0`, `0` warnings — `410.83 kB` raw / `106.18 kB` transfer** | `8.69s` |
| Inline style scan (`frontend/src/app/**/*.ts`) | **`INLINE_STYLE_HITS=0`** | `< 1s` |
| Focused Track A/B pytest (`test_angular_integration.py`, `test_portability_provisioning.py`, `test_coding_agent_p304a.py`, `test_codex_p304b.py`, `test_http_chat.py`, `test_ui_retrieval_research.py`, `test_research_synthesis.py`, `test_unified_chat.py`) | **`118 passed, 2 skipped, 0 failed`** | `125.80s` |
| Focused Ollama listener + Chromium (`test_local_ollama_chat.py`) | **`3 passed, 9 deselected`** | `37.35s` |
| Ephemeral-port launcher suite (`test_local_launcher.py -k "not test_real_local_launcher_pairs_and_stops_with_redirected_stdin"`) | **`16 passed, 2 deselected`** (PS 5.1 & PS 7, incl. default Angular + legacy rollback) | `147.94s` |
| Real Chromium cutover script (`verify_p3_ui_03_cutover.py`) | **`3/3 PASS`** (`default_angular`, `legacy_rollback`, `missing_build_fallback`; `0` CSP, `0` console errors) | `43s` |
| `.\.venv\Scripts\python.exe -m ruff check src tests` | **`All checks passed!`** | `< 5s` |
| `.\.venv\Scripts\python.exe -m ruff format --check src tests` | **`171 files already formatted`** | `< 5s` |
| `.\.venv\Scripts\python.exe -m mypy src` | **`Success: no issues found in 111 source files`** | `< 15s` |
| `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache` | **`Resolved 93 packages`** | `34 ms` |
| `node --test tests/unit/voice_browser.test.cjs` | **`17/17 passed`** | `429.50 ms` |
| `.\scripts\Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,frontend,coding-agent` | **Exit `0`** (pinned Codex `rust-v0.179.0`, `gemini_cli` skipped compatible, Node `v24.19.0`/npm `11.17.0` reused, `Elevation required: False`) | `< 10s` |

---

## 6. Remaining Blockers & Authorization Checkpoint

- **Stopped cleanly at real Codex commissioning approval checkpoint.** No host changes or paid requests were performed.
- **Unchanged gates**: Real Codex CLI (`codex.exe` not installed in `vendor/codex/`, WFP broker-only rules & optional MSI PowerShell `7.6.11` unconfigured), Direct production, Ollama LPAC commissioning, OS-isolated external Chromium, physical voice (`VOICE-02`), and Remote PWA (Phase 4).
- **To run the default frontend**:
  - `.\scripts\Start-LocalAssistant.ps1` (Angular Studio v2)
  - `.\scripts\Start-LocalAssistant.ps1 -UiFrontend legacy` (explicit rollback)
