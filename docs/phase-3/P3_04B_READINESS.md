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
