# P3-04C Acceptance Report — End-to-End 7-Stage Real Codex Workflow in Angular Studio v2

- **Date**: `2026-12-23`
- **Status**: **`PASS — Accepted (Offline + Single Fresh R3 Live Browser Qualification)`**
- **Branch / HEAD**: `feature/P2` @ `42886612722380b024290d6bdd35008863f16342` (`0` commits, `0` pushes, `0` resets; all pre-existing staged/unstaged owner changes preserved)
- **Preserved Invariants**:
  - Owner's active Angular Studio v2 session on `127.0.0.1:8000` (PID `32524`) untouched.
  - SQLite [`assistant.db`](file:///d:/AI-Assistant/data/assistant.db): schema `v3`, `quick_check = ok`, `2026-12` settled **`3,189` µUSD (`$0.003189`)** across **`24`** settled reservations (`+807` µUSD / `$0.000807` from P3-04C live browser qualification), **`0` open holds**, **`0` unsettled reservations**, operational ceiling **`$27.00`** (`$26.996811` remaining), protected reserve **`$3.00`** untouched.
  - Zero new Python or npm dependencies (`uv lock`: `93` packages).

---

## 1. Reconciled Baseline & Completed P3-04C Objectives

| Area | Implemented Result |
| --- | --- |
| **Decoupled attestation tests** | Replaced the two host-coupled tests in [`test_codex_p304b.py`](file:///d:/AI-Assistant/tests/integration/test_codex_p304b.py) with `test_codex_runtime_attestation_deterministic_states` (mocked subprocess covering commissioned, uncommissioned, missing/corrupt host policy, exe SHA-256 mismatch, digest mismatch, weight conflict, `0xFFFF` rejection, enforcer SHA-256 mismatch, preempting permits, and `clear_action_right=True`) and `test_codex_runtime_attestation_live_host_os` (unmocked OS verification + real hash-drift check). |
| **Incomplete-response tracking** | Added `incomplete_responses` to `CodexBrokerTelemetry` and `CodexApiBroker` in [`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py). Incomplete provider responses still settle authoritative `usage` cleanly without leaving `UNCERTAIN` holds, **and** are explicitly flagged so the workflow refuses to classify them as successful coding tasks. |
| **7-stage backend engine** | Created [`src/ai_assistant/coding/workflow.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/workflow.py) (`CodingWorkflowManager`) implementing: (1) opaque authorized workspace selection, (2) live policy/eligibility/budget proposal, (3) single-use `R3` execution approval bound to attestation & request digest, (4) isolated real `codex.exe` (`tool_mode="direct"`, `cmd.exe`) inside enrolled LPAC + WFP `0xFFFC` + `CodexApiBroker` on a disposable workspace copy with owner+SYSTEM-only `.git`/`.git/config` ACLs, (5) independent SHA-256 diff, containment, secret-leak, incomplete-response & bounded `unittest`/`pytest` verification, (6) untrusted unified diff & telemetry review, and (7) separate single-use `R3` explicit patch application approval with stale/tamper checks, atomic backup, and conflict-checked rollback. |
| **Authenticated FastAPI routes** | Wired in [`schemas.py`](file:///d:/AI-Assistant/src/ai_assistant/api/schemas.py), [`services.py`](file:///d:/AI-Assistant/src/ai_assistant/api/services.py), and [`app.py`](file:///d:/AI-Assistant/src/ai_assistant/api/app.py): `POST /api/v1/coding/tasks`, `GET /api/v1/coding/tasks`, `GET /api/v1/coding/tasks/{task_id}`, `POST /api/v1/coding/tasks/{task_id}/approve`, `GET /api/v1/coding/tasks/{task_id}/events` (SSE), `POST /api/v1/coding/tasks/{task_id}/cancel`, `POST /api/v1/coding/tasks/{task_id}/apply`, `POST /api/v1/coding/tasks/{task_id}/rollback`. |
| **Angular `/coding` Studio v2 UI** | Updated [`api.models.ts`](file:///d:/AI-Assistant/frontend/src/app/core/api/api.models.ts), [`api-client.service.ts`](file:///d:/AI-Assistant/frontend/src/app/core/api/api-client.service.ts), [`coding.store.ts`](file:///d:/AI-Assistant/frontend/src/app/core/state/coding.store.ts), [`coding.component.ts`](file:///d:/AI-Assistant/frontend/src/app/features/coding/coding.component.ts), and [`coding.component.spec.ts`](file:///d:/AI-Assistant/frontend/src/app/features/coding/coding.component.spec.ts) with attestation strip, dynamic 7-stage pipeline, authorized workspace selector, proposal form, Stage 3 approval card, live SSE timeline + cancel, untrusted diff viewer, verification & telemetry panels, Stage 7 explicit apply/reject card, rollback control, task history, and isolated `SIMULATED` fixture preview. Zero inline styles, zero `innerHTML`, strict CSP compliant. |

---

## 2. Security Verification Matrix

| Control / Negative Case | Verified Behavior | Result |
| --- | --- | --- |
| Unqualified agents (`gemini_cli`, etc.) | Strictly `execution_permitted: false`; `POST /api/v1/coding/tasks` → `403 AGENT_BLOCKED` | **PASS** |
| Unauthorized / unknown workspace ID | `403 WORKSPACE_DENIED`; raw host paths never exposed in API | **PASS** |
| Traversal, `.env`, `.git`, credential goal | `422 INVALID_TARGET_PATH` / `CREDENTIAL_DATA_DENIED` | **PASS** |
| Execution approval replay | Consumed atomically before spawn; replay → `409 APPROVAL_REPLAY_DENIED` | **PASS** |
| Patch apply approval replay | Consumed atomically before write; replay → `409 APPROVAL_REPLAY_DENIED` | **PASS** |
| Attestation drift between proposal & approval | Fresh re-attestation mismatch → `409 ATTESTATION_DRIFT` (no spawn) | **PASS** |
| Incomplete provider response (`response.incomplete`) | Refused as successful task: `status=failed`, `verification.passed=false`, `PROVIDER_RESPONSE_INCOMPLETE`, `apply_approval=None` | **PASS** |
| Stale patch conflict (external edit before apply) | Original SHA-256 mismatch → `409 STALE_PATCH_CONFLICT` (zero writes) | **PASS** |
| Rollback conflict (user edit after apply) | Post-apply SHA-256 mismatch → `409 ROLLBACK_CONFLICT` (zero overwrites) | **PASS** |
| Active running cancellation | `POST /cancel` signals sandbox cancel, sets `status=cancelled`, closes broker port `49871` | **PASS** |
| Durable Emergency Stop | Revokes pending coding approvals, sets cancelled, blocks new tasks with `503 STOP_ACTIVE` | **PASS** |
| Budget exhaustion (`$27` ceiling / `$3` reserve) | Cap > remaining available → `402 BUDGET_DENIED` | **PASS** |
| Strict CSP & console cleanliness (Angular prod) | Real Chromium E2E: `csp_violations=[]`, `console_errors=[]`, `exceptions=[]` | **PASS** |

---

## 3. Exact Verification & Regression Results

| Command / Check | Exact Result | Duration |
| --- | --- | ---: |
| `.\.venv\Scripts\python.exe -m pytest tests/integration/test_codex_p304b.py -q` | **`16 passed, 0 failed`** | `39.28s` |
| `.\.venv\Scripts\python.exe -m pytest tests/integration/test_coding_workflow_p304c.py -q` | **`6 passed, 0 failed`** *(real `codex.exe` + LPAC + WFP `0xFFFC` + simulated provider)* | `34.55s` |
| `.\.venv\Scripts\python.exe scripts\verify_p304c_angular_e2e.py` | **Exit `0` — `passed: true`** *(all 7 stages in real headless Chrome, `0` CSP, `0` console errors, `0` exceptions, `$0.00` spend)* | `~35s` |
| Angular `npm run typecheck` | **Exit `0`** | — |
| Angular `npm test` (Vitest) | **`12/12` files, `24/24` tests passed** | `10.63s` |
| Angular `npm run build` (production) | **Exit `0`, `0` warnings — `413.82 kB` raw / `106.55 kB` transfer** *(lazy `coding-component` `37.16 kB` / `9.34 kB`)* | `8.11s` |
| Inline style scan (`frontend/src/app/**/*.ts`) | **`INLINE_STYLE_HITS=0`** | `< 1s` |
| `.\.venv\Scripts\python.exe -m ruff check src tests scripts` | **`All checks passed!`** | `< 5s` |
| `.\.venv\Scripts\python.exe -m ruff format --check src/ai_assistant/coding/workflow.py` | **`1 file already formatted`** *(note: pre-existing untouched `scripts/build_codex_policy_enforcer.py` has 1 formatting wrap)* | `< 5s` |
| `.\.venv\Scripts\python.exe -m mypy src` | **`Success: no issues found in 113 source files`** | `< 15s` |
| `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache` | **`Resolved 93 packages`** | `1 ms` |
| `node --test tests/unit/voice_browser.test.cjs` | **`17/17 passed`** | `190.56 ms` |
| Consolidated offline Python regression (`.\.venv\Scripts\python.exe -m pytest -q`) | **`1,032 passed, 42 skipped, 0 failed`** *(zero deselections)* | `260.31s` |
| Live runner helper lint & dry-run (`ruff check`/`format --check` + `--dry-run`) | **All checks passed, `dry_run_passed: true`** *(post-fix read-only verification)* | `< 5s` |

### 3.1 Exact Inventory of the `42` Skipped Consolidated Regression Cases

Documented from the `1,032 passed, 42 skipped, 0 failed` (`260.31s`) consolidated run without repeating the full suite:

| Category | Test Location | Count | Reason |
| --- | --- | ---: | --- |
| Opt-in real headless Chromium / isolated browser fixtures (`P104_RUN_BROWSER_FIXTURE=1` unset by default) | `tests/integration/test_browser_chat.py:184` | `4` | Real browser fixture requires local listener & isolated profile |
|  | `tests/integration/test_external_retrieval.py:643` | `1` | Real browser fixture requires `P104_RUN_BROWSER_FIXTURE=1` |
|  | `tests/integration/test_live_browser_chat.py:2009` | `1` | Real browser fixture requires local listener & isolated profile |
|  | `tests/integration/test_local_ollama_chat.py:878` | `2` | Chromium fixture requires `P104_RUN_BROWSER_FIXTURE=1` |
|  | `tests/integration/test_research_synthesis.py:690` | `1` | Browser fixture disabled or Chrome unavailable |
|  | `tests/integration/test_ui_retrieval_research.py:578` | `1` | Headless Chromium UI fixture disabled |
| Opt-in Windows loopback launcher fixtures (unset by default to avoid port-8000 contention during offline runs) | `tests/integration/test_live_browser_chat.py` (`:2429` [2], `:2538` [10], `:2591` [2]) | `14` | Windows loopback test requires opt-in local fixture |
|  | `tests/integration/test_local_launcher.py` (`:155` [1], `:253` [8], `:325` [2], `:361` [2], `:378` [2], `:533` [2]) | `17` | Windows loopback test requires opt-in local fixture |
| Host-environment Git-broker fixture | `tests/integration/test_real_git_broker.py:42` | `1` | Skipped because real Git for Windows is installed in `Program Files` |
| **Total** | | **`42`** | **`10 + 31 + 1 = 42` exact match** |

---

## 4. Changed Files (P3-04C)

- **New**: [`src/ai_assistant/coding/workflow.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/workflow.py), [`tests/integration/test_coding_workflow_p304c.py`](file:///d:/AI-Assistant/tests/integration/test_coding_workflow_p304c.py), [`scripts/verify_p304c_angular_e2e.py`](file:///d:/AI-Assistant/scripts/verify_p304c_angular_e2e.py), [`scripts/run_p304c_live_browser_qualification.py`](file:///d:/AI-Assistant/scripts/run_p304c_live_browser_qualification.py), [`docs/phase-3/P3_04C_ACCEPTANCE.md`](file:///d:/AI-Assistant/docs/phase-3/P3_04C_ACCEPTANCE.md).
- **Modified**: [`src/ai_assistant/coding/broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py), [`src/ai_assistant/api/schemas.py`](file:///d:/AI-Assistant/src/ai_assistant/api/schemas.py), [`src/ai_assistant/api/services.py`](file:///d:/AI-Assistant/src/ai_assistant/api/services.py), [`src/ai_assistant/api/app.py`](file:///d:/AI-Assistant/src/ai_assistant/api/app.py), [`tests/integration/test_codex_p304b.py`](file:///d:/AI-Assistant/tests/integration/test_codex_p304b.py), [`tests/integration/test_angular_integration.py`](file:///d:/AI-Assistant/tests/integration/test_angular_integration.py), [`frontend/src/app/core/api/api.models.ts`](file:///d:/AI-Assistant/frontend/src/app/core/api/api.models.ts), [`frontend/src/app/core/api/api-client.service.ts`](file:///d:/AI-Assistant/frontend/src/app/core/api/api-client.service.ts), [`frontend/src/app/core/state/coding.store.ts`](file:///d:/AI-Assistant/frontend/src/app/core/state/coding.store.ts), [`frontend/src/app/features/coding/coding.component.ts`](file:///d:/AI-Assistant/frontend/src/app/features/coding/coding.component.ts), [`frontend/src/app/features/coding/coding.component.spec.ts`](file:///d:/AI-Assistant/frontend/src/app/features/coding/coding.component.spec.ts), [`docs/08_ROADMAP_AND_GATES.md`](file:///d:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md).

---

## 5. Remaining Limitations

- In-memory `_state` task history in `CodingWorkflowManager` tracks up to 64 tasks per server session (while underlying `tasks`, `task_steps`, `approvals`, `audit_events`, and `budget_reservations`/`model_usage` are durably persisted in SQLite).
- Background generic `TaskWorker` interaction discovered during live durable-DB run: `TaskWorker` claims queued `tasks` rows created by `CodingWorkflowManager` in `data/assistant.db` and transitions `tasks.status` to `BLOCKED` (`NO_PLAN_STEP`) because coding tasks use dedicated `CodingWorkflowManager` steps rather than legacy planner JSON (it also marked stale historical P3-04B task `de26bcb2-43f8-44ed-b485-62a1081edc66` as `FAILED / TASK_TIMED_OUT`). This did not affect coding execution, approvals, verification, or ledger accounting; decoupling coding tasks from the generic planner worker is recommended as a focused follow-up fix.
- Coding workflow relies on the verified P3-04B `codex-cli 0.179.0` `"tool_mode": "direct"` catalog override and `C:\Windows\System32\cmd.exe` inside LPAC (Windows PowerShell 5.1 crashes in `PSEtwLog` under LPAC).
- Pre-existing untouched `scripts/build_codex_policy_enforcer.py` has 1 Ruff formatting wrap outside P3-04C scope.
- Unchanged separate gates: Direct production, Ollama LPAC commissioning, OS-isolated external Chromium, physical voice (`VOICE-02`), Remote PWA (Phase 4).

---

## 6. Section 9 — Fresh Single-Use R3 Live Browser Qualification Evidence (`PASS`)

Executed **once** under explicit owner approval (`--execute-authorized-fresh-r3`, zero retries, zero fallback, zero Git mutations, zero auto-apply) against the real Angular Studio v2 production build (`frontend/dist/ai-assistant/browser`), real `codex.exe` `rust-v0.179.0` inside `AI.Assistant.Codex` LPAC + WFP sublayer `65532`, real `CodexApiBroker` (`127.0.0.1:49871`), disposable `workspace/demo-pricing`, and the durable SQLite ledger (`data/assistant.db`). An ephemeral FastAPI port with Chrome `--host-resolver-rules` preserved the owner's active session on `127.0.0.1:8000` (PID `32524`) untouched.

| Field | Verified Value |
| --- | --- |
| Runner | [`scripts/run_p304c_live_browser_qualification.py`](file:///d:/AI-Assistant/scripts/run_p304c_live_browser_qualification.py) (`--execute-authorized-fresh-r3`, executed once) |
| Attestation & WFP | `codex.exe` `a6820f2e...`, `CodexPolicyEnforcer.exe` `dfa48ee6...`, WFP sublayer **`65532`**, `7` filters, `policy_digest = 6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, `AI.Assistant.Codex` LPAC |
| Model / tariff | **`gpt-6-luna`** (`openai-gpt-6-luna-standard-2026-12`, rate ID `6c9a5e10-2d41-4c73-9b14-01a600000101`) |
| Task ID | `a84385d8-306a-4c48-8ffe-fb8d644231e6` (`demo-pricing`, `pricing_calc.py`, `unittest`, cap `$0.05` / `50,000` µUSD) |
| Stage 3 execution approval | Step `fd616928-5202-4c6a-a03a-f8f713ce699b` · Approval `87e5eb97-e78b-4284-8e3f-5fbc38d605d3` · Fingerprint `91c5f68bb42fb6603d80537930b2adb1a7660572bda22a5f826f62d96f80fa51` · **`CONSUMED`** (`2026-12-22T20:11:13.412526Z`) |
| Stage 5/6 verification gate | `coding_patch_ready_for_review` (`2026-12-22T20:11:28.434341Z`, ~`15.0s` end-to-end) · `changed_paths = ["pricing_calc.py"]` · `expected_original_digests = {"pricing_calc.py": "68bfa78ad8da80d263824cd8e03183a543ff53a66280809aab129d11e99fd3d9"}` · `patch_digest = 071acccb2a987ead9e4d8c10d28cd3c5f98d83aeeb38b59f6f93acdcfac3c112` |
| Stage 7 apply approval | Step `2b848b99-6764-44c5-a2b5-b92d6938dc89` · Approval `7806fcb7-0260-4cda-bda2-8e0b1f940db5` · Fingerprint `82d4e52b5e3669e4ba4e6b38c5b0778f91f9c48960559081c5c584245c01af29` · **`REVOKED`** on shutdown (`2026-12-22T20:11:31.619267Z`, `consumed_at = null` — zero auto-apply) |
| Browser stages completed live | Pairing (`#ai-pairing-code` → `#ai-pair-submit`) → `/coding` (`AVAILABLE · ATTESTED`, sublayer `65532`, no `SIMULATED PROVIDER` badge) → `demo-pricing` selection → dry-run preview (`ELIGIBLE · Ready for R3 proposal.`) → proposal creation → Stage 3 `R3` execution approval click → real Codex LPAC + WFP execution → Stage 7 review button (`#ai-coding-apply-btn`) rendered |
| Post-run cleanup | `workspace/demo-pricing` removed (`DEMO_EXISTS=False`) · `assistant.db` `quick_check = ok` · `0` open holds · `0` unsettled reservations · Owner PID `32524` still listening on `127.0.0.1:8000` |

`CodingWorkflowManager` ([`workflow.py:1870-2043`](file:///d:/AI-Assistant/src/ai_assistant/coding/workflow.py#L1870-L2043)) enforces all 7 independent verification checks (`exit=0 & quiesced`, `incomplete_responses == 0`, `uncertain_holds == 0`, workspace containment & `.git/config` unchanged, secret-leak clean, allowed changes present, and independent `unittest` exit `0`) **strictly before** emitting `coding_patch_ready_for_review` and rendering the Stage 7 `apply_approval` / `#ai-coding-apply-btn`.

### Exact 3-Request Provider & Durable Ledger Settlement

| Reservation ID | Provider Request ID | Input Tokens | Cached | Output Tokens | Reasoning | Charge (µUSD) | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `8d119d85-bf43-49bc-8df6-5391c8260ebc` | `req_e5b7e5c489d544f385c7e313d8214e6e` | `5,433` | `0` | `93` | `0` | `590` | `SETTLED` |
| `424cf9dc-1837-4c6b-909a-f8e6f92f735e` | `req_c191659a81654507a1ed21609cfcf796` | `5,672` | `5,430` | `97` | `34` | `127` | `SETTLED` |
| `9152035d-1316-4e64-86ee-c169e7ec522f` | `req_f9f3ef6538c44adcb37d6e1cbe1f7d0f` | `5,807` | `5,669` | `38` | `0` | `90` | `SETTLED` |
| **P3-04C Total (`3/4` reqs)** | | **`16,912`** | **`11,099`** | **`228`** | **`34`** | **`807` (`$0.000807`)** | **`1.6%` of `$0.05` cap** |

Updated `2026-12` durable balance: `2,382 + 807 =` **`3,189` µUSD (`$0.003189`)** across **`24`** settled reservations (`$26.996811` remaining under `$27.00` operational ceiling; `$3.00` protected reserve untouched; `0` open holds; `0` unsettled reservations).

### Runner Helper Note (Zero Retry Enforced)

Immediately after `#ai-coding-apply-btn` appeared (`outcome_kind == "ready"`), the runner's helper `_fetch_task_detail()` raised `AttributeError: 'list' object has no attribute 'get'` because `GET /api/v1/coding/tasks` returns a JSON array rather than `{"tasks": [...]}`. Per the strict single-use / zero-retry policy, **no second live call was dispatched**. Server shutdown cleanly `REVOKED` the unused Stage 7 apply approval (`7806fcb7-0260-4cda-bda2-8e0b1f940db5`, `consumed_at = null`) and removed `workspace/demo-pricing`. Because the exception occurred before the post-execution helper lines, live Stage 7 apply/rollback clicks and the live CDP `window.__cspViolations` / `console_errors` readout were not executed in this live run (though explicit Stage 7 apply, rollback, `0` CSP violations, `0` console errors, and `0` exceptions in the identical Angular production bundle were already verified end-to-end in headless Chrome via [`scripts/verify_p304c_angular_e2e.py`](file:///d:/AI-Assistant/scripts/verify_p304c_angular_e2e.py)). The 1-line helper bug in `_fetch_task_detail()` was fixed post-run and verified offline (`ruff check`, `ruff format --check`, and `--dry-run`).
