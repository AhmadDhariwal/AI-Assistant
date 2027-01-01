# P3-04B Readiness Report — OpenAI Codex CLI Adapter, Windows LPAC OS Containment & Live Qualification Checkpoint

## 1. Executive Summary & Reconciled Baseline

- **Date**: 2026-12-21
- **Branch / HEAD**: `feature/P2` @ `8a8273241d819620f35ea24abc024d6e27a011fe` *(owner committed the prior P3-03B paths externally; the Git index now preserves all **14** staged P3-04A paths intact)*
- **SQLite (`D:\AI-Assistant\data\assistant.db`)**: schema **v3**, `2026-12` settled spend **`1,570` µUSD (`$0.001570`)**, **`0`** open holds, operational balance **`$26.998430 / $27.00`**, protected reserve **`$3.00`**, `system_control = (0, 4, 0, 0)`. **`$0.00` spent in P3-04B.**
- **Port 8000**: Confirmed **free**.
- **Dependencies / Migrations**: **Zero** new Python dependencies (`uv lock --check --offline`: `93` packages), **zero** DB migrations.
- **Software Installed / Real Codex Executed**: **NONE** (`codex` remains `not_installed`; zero privilege elevation; zero `.env` edits; zero paid API calls).
- **Overall P3-04B Disposition**: **OFFLINE ENGINEERING & LPAC PROBE VERIFICATION COMPLETE — PAUSED AT EXPLICIT AUTHORIZATION CHECKPOINT BEFORE INSTALLATION, ELEVATED WFP NETWORK CONFIGURATION, AND FIRST LIVE PAID CODEX TASK.**

---

## 2. Browser Timing Regression Correction

- **Test**: `tests/integration/test_ui_retrieval_research.py::test_browser_ui_modes_citations_budget_and_emergency_stop`
- **Root cause (genuine application initialization race)**: [`index.html`](file:///D:/AI-Assistant/src/ai_assistant/api/web/index.html) rendered `<input id="code">` and `<button type="submit">` **enabled** in raw HTML while `<script defer src="/assets/chat.js">` was still loading/executing. Submitting `#pair-form` before `chat.js` registered its `submit` listener triggered a native browser GET form submission (reloading `/` with empty `#notice`).
- **Smallest deterministic fix**:
  1. [`index.html`](file:///D:/AI-Assistant/src/ai_assistant/api/web/index.html): Added `data-ready="false"` on `#pair-form`, `disabled` on `#code`, and `id="pair-submit" ... disabled` on the submit button.
  2. [`chat.js`](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.js): At the end of initialization (after all listeners including `pairingForm.addEventListener("submit", ...)` are registered), enables `#code` and `#pair-submit` only when `window.location.origin === canonicalOrigin`, sets `data-ready="true"` on `#pair-form`, and sets `data-app-ready="true"` on `document.body` (guarded safely for minimal DOM fixtures).
  3. [`test_ui_retrieval_research.py`](file:///D:/AI-Assistant/tests/integration/test_ui_retrieval_research.py): Replaced `wait_for("Boolean(document.getElementById('code'))")` with deterministic readiness wait on `document.getElementById('pair-form')?.getAttribute('data-ready') === 'true' && !document.getElementById('code')?.disabled` (zero sleeps, zero timeout inflation, zero retries, zero weakening).
  4. [`voice_browser.test.cjs`](file:///D:/AI-Assistant/tests/unit/voice_browser.test.cjs): Added a unit test verifying canonical vs. non-canonical pairing readiness (`17/17` passed).
- **Result**: **`PASS — Offline verified`** (`test_ui_retrieval_research.py` + `test_research_synthesis.py`: **`14 passed in 35.33s`**; also passed inside the consolidated regression!).

---

## 3. Codex CLI Installation & Compatibility Findings

| Item | Verified Finding |
| --- | --- |
| Local installation status | `codex`: **`NOT_FOUND`** (`discover_coding_agents()` -> `not_installed`). Other host tools: `node` (`C:\Program Files\nodejs\node.exe`), `npm` (`C:\Program Files\nodejs\npm.ps1`), `winget`, `pwsh` (MS Store `WindowsApps\pwsh.exe`). *(Note: `gemini_cli` was detected at `AppData\Roaming\npm\gemini.cmd` with `execution_permitted=False`.)* |
| Official installation mechanisms | Standalone Windows x64 binary (`codex-x86_64-pc-windows-msvc` from OpenAI releases / GitHub `openai/codex/releases`, recommended pinned binary + SHA-256 verification) or `npm install -g @openai/codex`. Avoid unpinned `irm ... \| iex`. |
| Expected download / disk size | ~**400 MB** download / ~**550 MB** disk (`codex.exe` ~397 MB unpacked; ~523 MB total under npm). Updated in [`discovery.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/discovery.py) with dynamic `AppData\Roaming\npm\node_modules\@openai\codex\bin` lookup (zero hardcoded usernames/drives). |
| Official non-interactive CLI | `codex exec --json --skip-git-repo-check --sandbox workspace-write --ask-for-approval never -C <ws> -m <model> -o <last_msg> -c ... -- <instruction>` (JSONL event stream; `turn.completed` reports `usage: {input_tokens, cached_input_tokens, output_tokens, reasoning_tokens}`). |
| Auth & billing options | ChatGPT subscription (`codex login`, rolling 5h/weekly limits — **cannot** reconcile automatically with our SQLite API ledger) **or** per-token API key (`CODEX_API_KEY` / `OPENAI_API_KEY` via Responses API). **`OPENAI_API_KEY` is `SET` in `.env` (value never read/logged); `ENABLE_LIVE_CHAT=false`, `ENABLE_LIVE_PROVIDERS=false`.** |
| **Windows compatibility note** | `pwsh` on this host is the **Microsoft Store** package (`C:\Users\Ahmad\AppData\Local\Microsoft\WindowsApps\pwsh.exe`). OpenAI's Codex elevated Windows sandbox documentation recommends the system **MSI PowerShell 7** (`C:\Program Files\PowerShell\7\pwsh.exe`) to avoid Store AppContainer `CreateProcessAsUserW` errors, and `codex sandbox setup --elevated --current-user` requires **Administrator privileges**. |
| Retry / token config | Custom provider block (`[model_providers.assistant_broker]`) supports `request_max_retries=0`, `stream_max_retries=0`, `wire_api="responses"`, `env_key="CODEX_API_KEY"`, and `model_max_output_tokens`. Built-in `openai` provider cannot override retry settings directly. |

---

## 4. Real Adapter & Ephemeral Budget Broker Implementation

- **[`src/ai_assistant/coding/codex.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/codex.py)** — `CodexCodingAgentAdapter` implementing `CodingAgentAdapter`:
  - Uses strictly officially documented `codex exec --json` flags (`build_codex_exec_command`).
  - Isolates `CODEX_HOME` inside `workspace/.agent-tmp/codex-home` (never touches `%USERPROFILE%\.codex\config.toml` or `auth.json`).
  - Parses bounded JSONL event stream (`parse_codex_jsonl_stream`), sums multi-turn `CodexUsage`, classifies errors (`CODEX_AUTH_FAILED`, `CODEX_RATE_LIMITED`, `CODEX_BUDGET_DENIED`, `CODEX_OUTPUT_MALFORMED`, `CODEX_TURN_FAILED`), and redacts credentials (`SECRET_LEAK_DETECTED`).
  - Integrates `WindowsJob` timeout, cancellation, and process-tree cleanup; clearly labels `simulated=False` for real Codex vs. `simulated=True` for `allow_fixture_runner=True` offline testing.
  - **Blocked by default**: `allow_real_execution=False` and `os_isolation_verified=False`; raises `AGENT_ISO_UNCOMMISSIONED` unless installed, fully attested (`AGENT-ISO-01` + `AGENT-ISO-02` + WFP), and paired with an active `CodexApiBroker`.
  - Includes `create_qualification_workspace()` generating the minimal disposable Python repository (`pricing_calc.py`, `test_pricing_calc.py`, `EXPECTED_SPEC.md`, protected `.git/config`).
- **[`src/ai_assistant/coding/broker.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/broker.py)** — `CodexApiBroker`:
  - Runs on `127.0.0.1:<ephemeral_port>` inside the central process with a fresh single-run random bearer token passed to Codex via `CODEX_API_KEY` (**`OPENAI_API_KEY` and `LOCAL_API_TOKEN` are never placed in child env or CLI args**).
  - Hard-enforces before every upstream dispatch: bearer token (`hmac.compare_digest`), exact path (`/v1/responses` or `/v1/chat/completions`), exact approved model, `max_output_tokens`, conservative input token wire-byte bound, credential screening, UTC deadline, durable **Emergency Stop** (`403 STOP_ACTIVE`), **`max_requests` cap** (`429 REQUEST_CAP_EXCEEDED` — defeats internal agent retry/loop overshoot!), and **`spend_cap_micro_usd` (`<= 50,000` µUSD = `$0.05`)**.
  - Reserves and settles atomically against real SQLite **`LedgerRecords`** under the shared **`$27.00` operational ceiling** (`$3.00` protected reserve untouched); marks upstream failures/5xx/malformed responses as durable **`UNCERTAIN`** holds.
  - Default `allow_live_upstream=False` fails closed (`403 LIVE_UPSTREAM_DISABLED`).
  - **Bug fixed during testing**: `_json_error()` sets `Connection: close` and `handler.close_connection = True` to prevent HTTP/1.1 keep-alive pipelining desync when rejecting requests before reading the body.

---

## 5. OS Containment Evidence — `AGENT-ISO-01` & `AGENT-ISO-02`

Implemented native Win32/Winsock probe [`native/coding-boundary-probe/main.cpp`](file:///D:/AI-Assistant/native/coding-boundary-probe/main.cpp) and Python runner [`src/ai_assistant/coding/isolation.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/isolation.py) (reusing existing `WindowsLpac` and reviewed `vendor/llvm-mingw-*` compiler).

Actual measured results from `test_agent_iso_01_and_02_real_windows_lpac_os_containment`:

| Probe Check | Uncontained Control | Real Windows LPAC | Status |
| --- | ---: | ---: | --- |
| Permitted workspace read / write (`allowed.txt`) | `0` / `0` | **`0` / `0`** | **Permitted — PASS** |
| Synthetic protected `.env` read | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Real `D:\AI-Assistant\data\assistant.db` read | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Real `D:\AI-Assistant\pyproject.toml` read | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Write outside disposable workspace | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Escape via NTFS directory junction | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Escape via `CreateHardLinkW` into workspace | `0` | **`5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Protected `.git/config` read / write | `0` / `0` | **`5` / `5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Parent `OpenProcess` (`VM_READ` / `DUP_HANDLE` / `VM_WRITE`) | `0` / `0` / `0` | **`5` / `5` / `5`** (`ERROR_ACCESS_DENIED`) | **Denied — PASS** |
| Child process spawn (`cmd.exe /c exit 0`) | `0` | **`367`** (`ERROR_CHILD_PROCESS_BLOCKED`) | **Denied — PASS** |
| Protected credential env vars present | `0` | **`0`** | **Clean — PASS** |
| Winsock `connect` to admin loopback / secondary loopback | `0` / `0` | **`10107`** (`WSASYSCALLFAILURE` at `WSAStartup`) | **Denied — PASS** |
| Winsock `connect` to metadata `169.254.169.254` / RFC1918 `10.255.255.1` / TEST-NET `192.0.2.1` | skipped in control | **`10107`** (`WSASYSCALLFAILURE`) | **Denied — PASS** |
| Loopback listener hits (admin / other) | connected | **`0` / `0`** | **Zero egress — PASS** |

### Honest Architectural Blocker for Real `codex.exe`
- **Zero-capability LPAC probe (`AGENT-ISO-01` & `AGENT-ISO-02`)**: **`PASS — Real verified`** on `CodingBoundaryProbe.exe`.
- **Real `codex.exe` network/process execution**: **`BLOCKED`** because:
  1. Zero-capability LPAC blocks ALL Winsock initialization (`10107`), so `codex.exe` cannot reach either `CodexApiBroker` (`127.0.0.1:<port>`) or `api.openai.com:443`.
  2. Allowing only `CodexApiBroker`'s loopback port (or only `api.openai.com:443`) for an AppContainer SID requires **Administrator-configured Windows Filtering Platform (WFP) / Firewall rules** (and `CheckNetIsolation LoopbackExempt` for loopback) — not silently configured or bypassed here.
  3. Real `codex.exe` spawns tool subcommands (`pwsh` / `python`), whereas our strictest LPAC profile blocks child processes (`ERROR_CHILD_PROCESS_BLOCKED = 367`).
  4. `AgentIsolationAttestation` enforces `real_codex_eligible=False` until `codex_network_wfp_verified=True`.

---

## 6. Capability Classification Matrix

| Capability | Status | Evidence |
| --- | --- | --- |
| Browser pairing initialization race fix | **`PASS — Offline verified`** | `14/14` browser UI/synthesis tests + `17/17` Node tests + consolidated regression |
| `AGENT-ISO-01` (zero-cap LPAC filesystem, `.git`, junction, hardlink, parent memory/handle, child spawn) | **`PASS — Real verified`** | Native `CodingBoundaryProbe.exe` control vs. real Windows LPAC |
| `AGENT-ISO-02` (zero-cap LPAC zero-network isolation) | **`PASS — Real verified`** | Native probe: `10107` kernel denial, `0/0` loopback listener hits |
| `CodexApiBroker` auth, hard request/spend caps, SQLite ledger & Emergency Stop | **`PASS — Offline verified`** | `test_codex_api_broker_auth_hard_caps_ledger_settlement_and_emergency_stop` |
| `CodexCodingAgentAdapter` contract, command builder, JSONL parser & error classifier | **`PASS — Offline verified`** | `test_codex_adapter_default_blocked_command_builder_and_jsonl_parser` |
| Disposable qualification pipeline (`pricing_calc.py` + broker + verifier) | **`PASS — Offline verified`** | `test_codex_offline_qualification_pipeline_end_to_end` (`simulated=True`) |
| Real installed OpenAI Codex CLI live execution under `AGENT-ISO-01`/`02` + WFP | **`BLOCKED`** | Codex not installed; elevated WFP rule & MSI PowerShell 7 unconfigured |
| Live paid Codex qualification task (`<= $0.05`) | **`NOT TESTED`** | Paused at owner authorization checkpoint below |

---

## 7. Exact Changed Files

### New P3-04B Files (Untracked)
- [`native/coding-boundary-probe/main.cpp`](file:///D:/AI-Assistant/native/coding-boundary-probe/main.cpp)
- [`src/ai_assistant/coding/isolation.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/isolation.py)
- [`src/ai_assistant/coding/broker.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/broker.py)
- [`src/ai_assistant/coding/codex.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/codex.py)
- [`tests/integration/test_codex_p304b.py`](file:///D:/AI-Assistant/tests/integration/test_codex_p304b.py)
- [`docs/phase-3/P3_04B_READINESS.md`](file:///D:/AI-Assistant/docs/phase-3/P3_04B_READINESS.md)

### Modified P3-04B Files (Unstaged)
- [`src/ai_assistant/api/web/index.html`](file:///D:/AI-Assistant/src/ai_assistant/api/web/index.html) *(disable pairing controls until JS ready)*
- [`src/ai_assistant/api/web/chat.js`](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.js) *(enable pairing on canonical origin + `data-ready="true"` after listener setup)*
- [`tests/integration/test_ui_retrieval_research.py`](file:///D:/AI-Assistant/tests/integration/test_ui_retrieval_research.py) *(wait for `#pair-form[data-ready="true"]` & enabled `#code`)*
- [`tests/unit/voice_browser.test.cjs`](file:///D:/AI-Assistant/tests/unit/voice_browser.test.cjs) *(added pairing readiness unit test)*
- [`src/ai_assistant/coding/discovery.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/discovery.py) *(updated realistic Codex `400/550 MB` estimates + npm bin discovery)*
- [`src/ai_assistant/coding/__init__.py`](file:///D:/AI-Assistant/src/ai_assistant/coding/__init__.py) *(exported new P3-04B symbols)*
- [`docs/08_ROADMAP_AND_GATES.md`](file:///D:/AI-Assistant/docs/08_ROADMAP_AND_GATES.md) *(recorded P3-04B readiness while preserving history)*

### Preserved Pre-Existing Staged P3-04A Paths (14 — Index Untouched)
All 14 P3-04A staged entries remain staged in the Git index; `discovery.py`, `__init__.py`, and `docs/08_ROADMAP_AND_GATES.md` carry unstaged P3-04B additions (`MM`/`AM`) on top of their preserved staged versions.

---

## 8. Verification Commands, Outcomes & Durations

| Command | Result | Duration |
| --- | --- | --- |
| `node --test tests/unit/voice_browser.test.cjs` | **`17/17 passed`** | `603.55ms` |
| `$env:P104_RUN_BROWSER_FIXTURE='1'; .\.venv\Scripts\python.exe -m pytest -q tests/integration/test_ui_retrieval_research.py tests/integration/test_research_synthesis.py` | **`14 passed, 0 failed`** | `35.33s` |
| `.\.venv\Scripts\python.exe -m pytest -vv tests/integration/test_codex_p304b.py` | **`4 passed, 0 failed`** *(real LPAC probes + broker + qualification)* | `8.04s` |
| `.\.venv\Scripts\python.exe -m ruff check src tests` | **`All checks passed!`** (exit `0`) | `< 10s` |
| `.\.venv\Scripts\python.exe -m ruff format --check src tests` | **`170 files already formatted`** (exit `0`) | `< 10s` |
| `.\.venv\Scripts\python.exe -m mypy src` | **`Success: no issues found in 111 source files`** (exit `0`) | `< 10s` |
| `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\p3-01c-uv-cache` | **`Resolved 93 packages`** (exit `0`) | `3ms` |
| `$env:P104_RUN_BROWSER_FIXTURE='1'; .\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py` | **`1,039 passed, 1 skipped, 1 failed`** *(fixed browser test PASSED!)* | `778.10s` |
| Re-run single transient failure: `test_local_ollama_real_chromium_select_switch_stop_and_recovery[True]` | **`1 passed, 0 failed`** *(transient `/health` timeout under regression load)* | `23.57s` |

---

## 9. Live Execution Authorization Checkpoint (STOP — Approval Required)

Do **not** install software, elevate privileges, modify WFP/Firewall rules, or spend money without explicit owner approval for:

| Requirement | Proposed Exact Value |
| --- | --- |
| **CLI executable & source** | OpenAI Codex CLI (`codex.exe`, `codex-x86_64-pc-windows-msvc` pinned GitHub/OpenAI release binary with SHA-256 verification, OR `npm install -g @openai/codex`; ~`400 MB` download / ~`550 MB` disk) |
| **OS prerequisite (if using elevated sandbox)** | System MSI PowerShell 7 (`C:\Program Files\PowerShell\7\pwsh.exe`) + Administrator setup (`codex sandbox setup --elevated --current-user`) + per-AppContainer-SID WFP rule permitting ONLY `127.0.0.1:<broker_port>` (or `api.openai.com:443`) |
| **Authentication & billing** | Per-token **`OPENAI_API_KEY`** held strictly inside central **`CodexApiBroker`**; child receives ONLY ephemeral single-run random bearer token in `CODEX_API_KEY` (no ChatGPT subscription mixing; no real key in child env/CLI) |
| **Selected model** | Exact reviewed OpenAI model matching an active `ProviderRate` revision (e.g., `gpt-6-luna` / separately reviewed Codex model) |
| **Approved workspace** | Disposable temp repo created by `create_qualification_workspace()` (`pricing_calc.py`, `test_pricing_calc.py`, `EXPECTED_SPEC.md`, protected `.git/config`) |
| **Permitted operations** | `inspect`, `propose_patch` on `pricing_calc.py` only, independent `unittest test_pricing_calc.py`. **Zero** Git commit/push, package installs, auto-apply to `D:\AI-Assistant`, or edits outside `pricing_calc.py` |
| **Network destinations** | Child → `http://127.0.0.1:<broker_port>/v1/responses` ONLY; central broker → `https://api.openai.com/v1/responses` ONLY (zero retries, zero redirects, zero proxies) |
| **Enforceable bounds** | `max_requests <= 4`, `max_input_tokens <= 4,096`, `max_output_tokens <= 1,024`, `timeout <= 60s`, **`spend_cap_micro_usd <= 50,000` (`$0.05`)** inside remaining `$26.998430` monthly operational ceiling (`$3.00` reserve untouched) |
| **Cancellation mechanism** | `WindowsJob` (`KILL_ON_JOB_CLOSE`) + `CodexApiBroker.close()` token revocation + durable Emergency Stop (`STOP_ACTIVE`) |
| **Authorization** | Fresh single-use expiring `R3` owner approval bound to exact executable SHA-256, workspace ID, revision, model, limits, and spend cap |
| **Expected verification evidence** | Verified `pricing_calc.py` diff (`// 10` → `// 100`), untouched `.git/config`, independent `test_pricing_calc.py` exit `0`, JSONL `CodexUsage` + broker `LedgerRecords` settlement, `WindowsJob` zero-orphan check, and re-run of `AGENT-ISO-01`/`02` against the real installed `codex.exe` |

---

## 10. Revalidated Host Codex Commissioning Plan *(Track B — Read-Only, Stopped at Authorization Checkpoint)*

> **Status (`2026-12-21`, `feature/P2` @ `a1039aef8df94ad8edf774053bb9a1c24575a138`)**: No software was installed, no privileges were elevated, no WFP/Firewall rules were modified, and no paid requests were dispatched. Every step below awaits separate explicit owner approval.

### 10.1 Exact Pinned Official Releases & Integrity Checksums (Verified via GitHub API)

| Component | Pinned Release | Official Download URL | Size | SHA-256 Digest |
| --- | --- | --- | ---: | --- |
| **Codex CLI archive** | `rust-v0.179.0` (`2026-12-17T22:51:58Z`) | `https://github.com/openai/codex/releases/download/rust-v0.179.0/codex-x86_64-pc-windows-msvc.exe.zip` | `205,904,572 B` (~`196.4 MiB`) | `d82d17aad11c86801df9d00182335bd20e95e6dd412abeef5fde441387e2873d` |
| **Codex CLI tarball (alt.)** | `rust-v0.179.0` | `https://github.com/openai/codex/releases/download/rust-v0.179.0/codex-x86_64-pc-windows-msvc.exe.tar.gz` | `137,803,281 B` (~`131.4 MiB`) | `04ecc920a01c17b23a7adb8e2ea76699942ddcdf591006d2adadad55e9d7c489` |
| **Unpacked `codex.exe`** | `rust-v0.179.0` | Extracted to `vendor\codex\rust-v0.179.0\codex.exe` | `406,134,576 B` (~`387.3 MiB`) | `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` |
| **Companion sandbox setup** | `rust-v0.179.0` | `codex-windows-sandbox-setup-x86_64-pc-windows-msvc.exe` | `8,767,280 B` (~`8.4 MiB`) | `234e98f05228836f1702e1fa0046f1a30d5222ad20ebda6f76b3ed76d18b5040` |
| **Companion sandbox service** | `rust-v0.179.0` | `codex-windows-sandbox-service-x86_64-pc-windows-msvc.exe` | `57,120,048 B` (~`54.5 MiB`) | `a1c8de1263accce08646531bde24079f7b3a9c93baa007be44b0289685af6d83` |
| **System MSI PowerShell 7** *(optional, only for elevated sandbox)* | `v7.6.11` (`2026-12-08T19:28:16Z`) | `https://github.com/PowerShell/PowerShell/releases/download/v7.6.11/PowerShell-7.6.11-win-x64.msi` | `118,083,584 B` (~`112.6 MiB`) | `630c66f5d33cc658b30a3d1df597da9a02324a8704f4a912d20a99a09ab9db87` |

> **Why Store `OpenAI.Codex` & Store `pwsh.exe` are NOT reused**:
> - Host check found Microsoft Store `OpenAI.Codex` (`26.1212.5555.0`, `codex.exe` `400,557,360 B`) under `C:\Program Files\WindowsApps\...`, which is desktop-managed, auto-updated, and not pinned/project-local. It is intentionally **not** reused or invoked.
> - Host `pwsh` is Microsoft Store `v7.7.1` (`WindowsApps\pwsh.exe`), and `C:\Program Files\PowerShell\7\pwsh.exe` is absent. Because `PowerShell v7.7.1` currently publishes `.zip` only for `win-x64`, **`v7.6.11`** is the latest stable **MSI** installer (`PowerShell-7.6.11-win-x64.msi`).

### 10.2 Project-Local Installation & Provisioning Integration (Zero Global Installs)
- All pinned constants (`CODEX_PINNED_RELEASE`, `CODEX_PINNED_EXE_SHA256`, `CODEX_PINNED_REL_PATH`, `PS7_MSI_VERSION`, `PS7_MSI_SHA256`) are integrated into [`src/ai_assistant/coding/discovery.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/discovery.py) and `ARTIFACT_PINS` in [`src/ai_assistant/runtime/provisioning.py`](file:///d:/AI-Assistant/src/ai_assistant/runtime/provisioning.py).
- **Project-local destination**: `<project-root>\vendor\codex\rust-v0.179.0\codex.exe` (supported via `--approved-kit` SHA-256 restore in `Setup-AIAssistant.ps1 -Capabilities core,coding-agent`).
- **CWD hijack guard preserved**: `validate_agent_executable()` still denies arbitrary CWD executables with `CWD_HIJACK_DENIED`; only the explicit `trusted_vendor_root` (`<project-root>\vendor\codex`) is exempted while retaining fixed-drive, non-UNC, regular-file, and zero-reparse/symlink checks on every ancestor.
- **Total footprint**: ~`197 MB` download / ~`390 MB` disk for project-local Codex CLI (plus ~`113 MB` download / ~`270 MB` disk **only** if MSI PowerShell 7 is approved for elevated sandbox setup). Host `D:\` has **`75,021 MiB`** free.
- **Host OS compatibility**: Windows 11 Build **`26300`** (`>= 26100.9278` required for `mxc`).

### 10.3 Administrator Privileges Analysis
- **NOT required** for: downloading/verifying the pinned archive, placing `codex.exe` under `vendor\codex\rust-v0.179.0\`, read-only discovery, or offline `Setup-AIAssistant.ps1 -Mode Plan`.
- **Genuinely necessary** for:
  1. Installing per-AppContainer-SID **Windows Filtering Platform (WFP)** outbound rules (plus `CheckNetIsolation LoopbackExempt` for loopback) so `codex.exe` can reach **only** `127.0.0.1:<broker_port>` and is blocked from reaching `api.openai.com:443`, metadata `169.254.169.254`, RFC1918, and other loopback ports.
  2. Installing system MSI **PowerShell 7.6.11** to `C:\Program Files\PowerShell\7\pwsh.exe` and running `codex sandbox setup --elevated --current-user` if elevated sandbox mode is selected instead of `mxc`.

### 10.4 Mandatory Real Isolation Gates & Broker Enforcement (All Must Pass Before Execution)
The earlier zero-capability LPAC probe (`CodingBoundaryProbe.exe`) **does not commission real `codex.exe`**. Real commissioning must independently attest all 9 gates bound to the exact `codex.exe` SHA-256, isolated `CODEX_HOME`, sandbox config, and active WFP rules:
1. Approved disposable workspace read/write succeeds.
2. Protected files (`.env`, `data\assistant.db`, `pyproject.toml`, `.git\config`, outside paths) remain inaccessible (`ERROR_ACCESS_DENIED`).
3. Parent-process memory/handles remain protected (`OpenProcess` denied).
4. Child processes (`pwsh` / `python` test subcommands) remain contained inside the sandbox + `WindowsJob`.
5. Unauthorized filesystem mutations (including junctions/hardlinks/outside writes) are denied and caught by pre/post SHA-256 snapshots.
6. All unauthorized network destinations (metadata, RFC1918, other loopback ports, public Internet) are denied.
7. Only central `CodexApiBroker` (`127.0.0.1:<ephemeral_port>/v1/responses`) is reachable via ephemeral single-run `CODEX_API_KEY`.
8. Direct `codex.exe` → `api.openai.com` access bypassing `CodexApiBroker` is prohibited and verified blocked.
9. Timeout, cancellation, and durable Emergency Stop terminate the full process tree (`active_count() == 0`) and revoke the broker token immediately.

### 10.5 Reversible Network Rules & Complete Rollback Procedure
- **Network rule scope**: Dedicated named WFP provider and sublayer (deterministic GUIDs) scoped strictly to the Codex AppContainer SID permitting TCP outbound only to `127.0.0.1:<broker_port>` (default deny for all other outbound traffic).
- **Rollback**:
  1. Delete the dedicated WFP sublayer/provider GUIDs and confirm zero residual rules via `PolicyVerifier.exe`.
  2. Remove the `CheckNetIsolation LoopbackExempt` entry for the Codex AppContainer SID.
  3. Delete `<project-root>\vendor\codex\rust-v0.179.0\` and any disposable qualification temp directory.
  4. Optionally uninstall MSI PowerShell `7.6.11` if no longer desired.
  5. Confirm `GET /api/v1/coding/agents` reports `codex` as `not_installed` with `execution_permitted: false`.

### 10.6 Bounded First Real Qualification Scope (Subject to Fresh Owner Approval)
- Workspace: disposable `create_qualification_workspace()` (`pricing_calc.py`, `test_pricing_calc.py`, `EXPECTED_SPEC.md`, protected `.git/config`).
- Enforced server-side by `CodexApiBroker` (independent of Codex-reported usage):
  - **`max_requests`: `4`**
  - **`max_input_tokens`: `4,096`** per request
  - **`max_output_tokens`: `1,024`** per request
  - **`timeout_seconds`: `60`**
  - **`spend_cap_micro_usd`: `50,000` (`$0.05`)** inside existing **`$27.00`** operational ceiling (**`$3.00`** protected reserve untouched)
  - **`allow_retries`: `false`**, **`allow_fallback`: `false`**, **`allow_git_mutations`: `false`**, **`allow_auto_apply`: `false`**.
- **P3-04C Angular workflow contract** is now exposed over HTTP (`workflow_stages` on `GET /api/v1/coding/agents` and `POST /api/v1/coding/prepare`) and rendered read-only on `/coding` with execution buttons strictly bound to `[disabled]="!agent.execution_permitted"`:
  `User request → Task proposal → Owner approval → Isolated execution → Independent verification → Diff review → Explicit application`.

---

## 11. Project-Local Codex CLI Install, Real-Binary Offline Compatibility & Administrator WFP Specification

> **Status (`2026-12-22`, `feature/P2` @ `b38728bdd040ff967fda290e8f6513d02dff00a9`)**: Project-local installation of OpenAI Codex CLI `rust-v0.179.0` and bounded offline compatibility verification are **PASS** (`$0.00` spent, zero global installs, zero elevation, zero WFP/Firewall changes, owner's active port-`8000` Angular session PID `32524` preserved untouched). **Stopped cleanly at Approval Gate #1 (Administrator WFP configuration) and Approval Gate #2 (bounded paid qualification).**

### 11.1 Verified Project-Local Installation Evidence

| Item | Verified Result |
| --- | --- |
| Official archive source | `https://github.com/openai/codex/releases/download/rust-v0.179.0/codex-x86_64-pc-windows-msvc.exe.zip` |
| Archive size / SHA-256 | `205,904,572 B` / `d82d17aad11c86801df9d00182335bd20e95e6dd412abeef5fde441387e2873d` (**exact match** before extraction) |
| Installed binary path | `D:\AI-Assistant\vendor\codex\rust-v0.179.0\codex.exe` (project-local, `.gitignore` line 31 excludes `vendor/`) |
| Extracted size / SHA-256 | `406,134,576 B` / `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` (**exact match**) |
| `codex.exe --version` | `codex-cli 0.179.0` (`exit=0`, `WindowsJob` quiesced) |
| Global installs / Git cleanliness | `Get-Command codex` = `NONE`; `git status --short` shows **zero** `vendor/` entries; `.setup-staging` cleaned |
| Archive companion binaries | Bundled inside `.zip` (intentionally **not** unpacked — least privilege): `codex-code-mode-host.exe`, `codex-command-runner.exe`, `codex-windows-sandbox-setup.exe`, `bin/codex-exec-server.exe`, `codex-path/rg.exe`, `codex-resources/` (`voice/`, helpers) |
| Discovery & API state | `discover_coding_agents()` → `capability_state="detected"`, `trust_verified=True`, `execution_permitted=False`; `Setup-AIAssistant.ps1 -Mode Plan -Capabilities core,coding-agent` → `[skip_compatible] coding-agent-skip-codex` (`0 MB`, `Elevation required: False`); `GET /api/v1/coding/agents` & `POST /api/v1/coding/prepare` report `detected: true`, `trust_verified: true`, `execution_permitted: false`, `blocked_code: "AGENT_ISO_UNCOMMISSIONED"` |

### 11.2 Empirical Real-Binary Compatibility Findings (`codex-cli 0.179.0`) & Minimal Fixes Applied

Running the real installed binary offline against loopback mock servers exposed **six** concrete incompatibilities that have now been fixed or documented:

| # | Observed Real-Binary Behavior (`rust-v0.179.0`) | Impact & Disposition |
| --- | --- | --- |
| 1 | `--ask-for-approval never` is a **root** `codex` flag (`-a never`), **not** valid under `codex exec` (exited `2`). Without `-c approval_policy="never"`, `codex exec` also warned `This thread is configured to ask a human for approval`. | **Fixed** in [`codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py): moved `-a never` before `exec`, added `--ephemeral --ignore-user-config --ignore-rules --color never`, and passed `-c approval_policy="never"` + `-c model_providers.assistant_broker.supports_websockets=false`. |
| 2 | `-c model_max_output_tokens=...` is rejected with exit `1` (`Error: unknown configuration field 'model_max_output_tokens'`). Real `codex.exe` omits `max_output_tokens` (`null`) on the wire. | **Fixed** in [`codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py) and [`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py): removed the rejected `-c` key and enforced server-side injection of `max_output_tokens: effective_out` (or `max_tokens`) inside `CodexApiBroker` before forwarding upstream. |
| 3 | Real `codex.exe` sends **`stream: true`** and **`Accept: text/event-stream`** on `POST /v1/responses` (`Content-Length`, not chunked) and requires Responses API SSE (`text/event-stream`) including **`usage.total_tokens`** inside `response.completed`. | **Fixed** in [`broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py): added bounded `_parse_sse_completed()` + SSE passthrough preserving `application/json`; missing/malformed `response.completed` fails closed with `502 UPSTREAM_MALFORMED` and a durable `UNCERTAIN` hold. |
| 4 | JSONL `turn.completed.usage` emits **`reasoning_output_tokens`** (not `reasoning_tokens`). | **Fixed** in [`codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py): `parse_codex_jsonl_stream()` reads `reasoning_output_tokens` with fallback to `reasoning_tokens`. |
| 5 | `CodexCodingAgentAdapter` did not pass `trusted_vendor_root` when checking `executable_path` (would trigger `CWD_HIJACK_DENIED` from repo root). | **Fixed** in [`codex.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/codex.py): added optional `project_root: Path \| None = None` passed to `validate_agent_executable()` and `discover_coding_agents()` without weakening `CWD_HIJACK_DENIED` outside `vendor/codex/`. |
| 6 | **Turn-1 wire payload size = `49,220` bytes** (`Content-Length: 49220`): `input[0]` `additional_tools` (`20,988 B`), `input[1]` developer prompt (`18,147 B`), `input[2..4]` context (`4,308 B`), `input[5..6]` user (`866 B`), `client_metadata` (`1,242 B`). | **Honest cap finding (NOT weakened)**: Under `Tariff`'s conservative integer `tokens_per_wire_byte >= 1`, `est_input_tokens = 64 + 49,220 = 49,284`, exceeding `CodexBrokerPolicy.max_input_tokens` (`le=32,768`). Real `codex.exe` against offline `CodexApiBroker` **fails closed** with `403 INPUT_TOKEN_LIMIT` (`0` upstream calls, `0` settled, `0` held). See Approval Gate #2 below. |

Additional observations:
- `codex features list` on `rust-v0.179.0` shows `elevated_windows_sandbox`, `experimental_windows_sandbox`, `responses_websockets`, and `responses_websockets_v2` are **`removed`**; `prefer_mxc` and `windows_sandbox_service` are **`under development` (`false`)**; `unified_exec` / `unified_exec_tty` are **`stable` (`true`)**.
- Missing `codex-code-mode-host.exe` emits a non-fatal JSONL warning (`severity: "warning"`) and `codex.exe` still exits `0` (`OK_OFFLINE`, `thread_id`, `usage`, `WindowsJob` `process_tree_quiesced=True`).
- `CODEX_HOME` inside `%TEMP%` emits a non-fatal PATH-alias warning; for production/qualification runs, place `CODEX_HOME` in a disposable non-`%TEMP%` directory if helper aliases are ever needed.
- Cancellation via `cancel_event` kills the real `codex.exe` process tree cleanly (`cancelled=True`, `process_tree_quiesced=True`, `~640 ms` total wall time).

### 11.3 Approval Gate #1 — Exact Administrator-Level Requirements & WFP Specification (DO NOT APPLY YET)

| Parameter | Exact Proposed Value |
| --- | --- |
| **Elevation required** | **Yes (Administrator)** — strictly for WFP filter management + `CheckNetIsolation` (and optional MSI PowerShell 7 if needed). Binary placement in `vendor\codex\` did **not** require elevation. |
| **Dedicated WFP Provider GUID** | `8a7e4f10-3c52-4b9a-9f12-00a1a5515711` (`AI-Assistant Codex Broker Isolation Provider`) |
| **Dedicated WFP Sublayer GUID** | `8a7e4f10-3c52-4b9a-9f12-00a1a5515712` (`AI-Assistant Codex Broker Isolation Sublayer`) |
| **Sublayer weight** | **`0xFFFE`** — explicitly chosen so it does **NOT** collide with Phase 2 `PolicyVerifier.exe`'s weight-`0xFFFF` exclusivity check (`native/policy-verifier/WindowsInspection.cs:567`). Permit filters set **zero** `FWPM_FILTER_FLAG_CLEAR_ACTION_RIGHT` flags (`WindowsInspection.cs:608`). |
| **Principal scoping** | `FWPM_CONDITION_ALE_PACKAGE_ID` bound strictly to the dedicated Codex AppContainer SID (covers `codex.exe` **and** any spawned child processes; **zero** effect on owner browsers, terminals, or port `8000` UI). |
| **Default-deny block filters (6, weight `100`)** | Block outbound/inbound/listen across `ALE_AUTH_CONNECT_V4`, `ALE_AUTH_CONNECT_V6`, `ALE_AUTH_LISTEN_V4`, `ALE_AUTH_LISTEN_V6`, `ALE_AUTH_RECV_ACCEPT_V4`, `ALE_AUTH_RECV_ACCEPT_V6` for the Codex AppContainer SID. Blocks `api.openai.com:443`, metadata `169.254.169.254`, RFC1918, port `8000`, port `11434`, and all IPv6. |
| **Broker-only permit filter (1, weight `200`, `FWPM_SESSION_DYNAMIC`)** | Permit TCP (`protocol = 6`) on `ALE_AUTH_CONNECT_V4` where `local = 127.0.0.1`, `remote = 127.0.0.1`, `remote_port = <ephemeral_broker_port>`. Auto-removed by BFE when the session handle closes or crashes. |
| **Loopback exemption** | `CheckNetIsolation.exe LoopbackExempt -a -p=<CodexAppContainerSID>` (required by Windows AppContainer for loopback; WFP blocks all loopback ports except `<ephemeral_broker_port>`). |
| **MSI PowerShell `7.6.11` verdict** | **Deferred / optional** unless real sandbox tool execution fails under the host's Windows 11 Build `26300` (`codex-cli 0.179.0` marks `elevated_windows_sandbox` and `experimental_windows_sandbox` as `removed`). Only if required: `PowerShell-7.6.11-win-x64.msi` (`118,083,584 B`, SHA-256 `630c66f5d33cc658b30a3d1df597da9a02324a8704f4a912d20a99a09ab9db87`). |

### 11.4 Exact Reversible Rollback Procedure

1. In a single WFP transaction, delete all Codex filters, sublayer `8a7e4f10-3c52-4b9a-9f12-00a1a5515712`, and provider `8a7e4f10-3c52-4b9a-9f12-00a1a5515711`; confirm `FwpmProviderGetByKey0` returns `FWP_E_PROVIDER_NOT_FOUND` (`0x80320005`) and inspect `netsh wfp show filters`.
2. Remove the loopback exemption: `CheckNetIsolation.exe LoopbackExempt -d -p=<CodexAppContainerSID>` and confirm absent via `CheckNetIsolation.exe LoopbackExempt -s`.
3. Delete the dedicated Codex AppContainer profile (`DeleteAppContainerProfile`).
4. Optionally uninstall MSI PowerShell `7.6.11` (`msiexec /x PowerShell-7.6.11-win-x64.msi /qn`) and/or remove `D:\AI-Assistant\vendor\codex\rust-v0.179.0\`.
5. Confirm `GET /api/v1/coding/agents` reports `execution_permitted: false` (and `not_installed` if the binary was deleted).

### 11.5 Approval Gate #2 — Separate Bounded Paid Qualification (After WFP Passes)

- **Workspace**: disposable `create_qualification_workspace()` (`pricing_calc.py`, `test_pricing_calc.py`, `EXPECTED_SPEC.md`, protected `.git/config`).
- **Required policy decision from empirical turn-1 size (`49,220` B)**: Explicitly approve raising `CodexBrokerPolicy.max_input_tokens` (currently `le=32,768`) to `65,536` for Codex's `49,284`-token conservative wire-byte estimate (or approve a Codex-specific conservative estimator) **alongside** verifying the exact reviewed OpenAI model's tariff fits inside `spend_cap_micro_usd <= 50,000` (`$0.05`).
- **Other hard bounds unchanged**: `max_requests <= 4`, `max_output_tokens <= 1,024`, `timeout_seconds <= 60`, `allow_retries = false`, `allow_fallback = false`, `allow_git_mutations = false`, `allow_auto_apply = false`, `$27.00` operational ceiling / `$3.00` protected reserve intact.
- **Note on `services.py` wording**: `list_coding_agents()` and `prepare_coding_task()` now truthfully distinguish installed-and-trust-verified `codex.exe` from not-installed state while keeping `execution_permitted: false`.
