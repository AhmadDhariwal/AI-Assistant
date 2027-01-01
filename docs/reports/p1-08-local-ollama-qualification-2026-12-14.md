# P1-08 — Local Ollama Qualification, Integration, and Hardware Acceptance Report

**Date:** 2026-12-14  
**Repository:** `D:\AI-Assistant`  
**Branch:** `feature/P1`  
**Opening / Closing HEAD:** `214dd55f42b76f785d0dbdc2dd498d8ebdefee8b`  
**Opening / Closing `.git/index` SHA-256:** `79980D1B5466AB098E82BEF86317D17277E0C9CB1289995DF098D783C1F84FA7`

---

## 1. Executive Summary

| Gate / Area | Status | Notes |
|---|---|---|
| Ollama Runtime & Model Integrity (`0.40.22`) | **PASS** | Hardened `ollama.exe serve` (`PID=6592`) exclusively bound to `127.0.0.1:11434`, Authenticode valid (`Ollama Inc.`), `OLLAMA_NO_CLOUD=1`; both Qwen GGUF blobs SHA-256 verified |
| `LOCAL-NET-01` (Loopback Boundary & Proxy/Redirect Lock) | **PASS** | Verified in unit/integration tests AND live against `PID=6592`: `OLLAMA_NO_CLOUD=true`, zero proxy env, `HTTP/HTTPS_PROXY=""`, `NO_PROXY="*"`, non-loopback & `localhost` aliases rejected, redirect chains forbidden |
| `LOCAL-NET-02` (Zero Cloud Leakage / OS Enforcement) | **PASS** | Live `POST /api/show` on `qwen2.5:1.5b-cloud` -> HTTP `403` (`ollama cloud is disabled`); `POST /api/pull` -> HTTP `500` offline error; `GuardedLocalTransport` blocked external/proxy headers; LPAC `test_windows_lpac.py` network/child-process denial verified |
| Sequential Live Model Testing (`qwen2.5:1.5b` & `qwen2.5:3b`) | **PASS** | CLI, direct `/v1/chat/completions` (non-stream & stream), `ModelGateway.chat_local`, continuity, mid-stream cancellation, `LOCAL_UNAVAILABLE`, clean unload (`ollama ps` empty), zero budget/usage DB charges |
| `HW-01` Hardware Benchmark & Calibration | **NOT VERIFIED** | Calibration runs completed cleanly on real `1.5B` (3C/5W + RAM probe) and `3B` (2C/3W) with `0` failures, `0` timeouts, `1.0` accuracy/tool validity, Intel UHD 620 dropped (100% CPU `llamacpp` runner); strict pass remains blocked pending owner approval of frozen HW-01 thresholds |
| Default Enablement Rule (`ENABLE_LOCAL_INFERENCE`) | **BLOCKED (Default `False` Preserved)** | Per strict gating rules, because frozen HW-01 thresholds are unapproved (`NOT_VERIFIED`), default `Settings.enable_local_inference` remains `False`; opt-in local chat works via `load_local_ollama_settings()`, `serve --local-ollama`, and `.\scripts\Start-OllamaAssistant.ps1` |
| Launcher End-to-End (`Start-OllamaAssistant.ps1`) | **CONDITIONAL PASS** | Port `8000` was occupied by pre-existing `PID=24784`; launcher `PORT_IN_USE` exit (`1`) & untouched listener verified, PS 5.1 & PS 7.7 parity + ephemeral-port readiness verified in automated tests |
| Live Browser Chat Demonstration (Chromium + Real Ollama) | **PASS** | Paired cleanly, verified both Qwen models in selector, Consent UI suppressed locally, streamed `1.5B`, switched to `3B` with continuity, tested mid-stream Stop + recovery turn, verified DB messages & zero cloud ledger rows |
| Offline Regression & Static Suite | **PASS** | Executed post-edit after all changes (see Section 8 for exact counts) |
| Cloud Billing Export Reconciliation (`2026-12`) | **NOT VERIFIED** | Unchanged from prior P1-08 qualification report (`p1-08-final-qualification-2026-12-13.md`): import/reconciliation engine passed tests, awaiting authoritative provider billing exports |

---

## 2. Environment, Runtime Identity, and Model Inventory

### 2.1 Host Hardware & Software Profile

- **OS:** Microsoft Windows 11 Pro (Build `26300`)
- **CPU:** Intel(R) Core(TM) i5-8365U CPU @ 1.60GHz (`4` physical cores / `8` logical processors)
- **System RAM:** `16190` MiB total (`2900`–`3698` MiB free observed prior to runs)
- **GPU:** Intel(R) UHD Graphics 620 (`1024` MiB adapter RAM) — **dropped by Ollama at startup** (`dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1`); all inference ran on `inference compute id=cpu library=cpu` (`runner=llamacpp`, `size_vram=0`)
- **Power Plan:** Balanced (`on_ac_power=True`)
- **Disk Free:** `C:\` `28.1` GiB, `D:\` `75.0` GiB
- **Tooling:** Python `3.12.16`, `uv` `0.13.13`, PowerShell `5.1` & `7.7`

### 2.2 Hardened Ollama Daemon Identity (`LOCAL-NET-01` / `LOCAL-NET-02`)

An initial desktop `ollama app.exe` (`PID=8312`) / unsanitized `ollama.exe serve` (`PID=15648`, `OLLAMA_NO_CLOUD:false`) was terminated and replaced with a hardened minimal-environment daemon:

- **Executable:** `C:\Users\Ahmad\AppData\Local\Programs\Ollama\ollama.exe` (`version 0.40.22`)
- **Authenticode Status:** `Valid`, Signer `Ollama Inc.`
- **Executable SHA-256:** `617ACBF666264A4CCE56B068280261F3E21EDA9CC8983DEE124C3A2791C6D00F`
- **Daemon PID:** `6592`
- **Active TCP Listener (`Get-NetTCPConnection -State Listen`):** Exclusively `127.0.0.1:11434` (`PID=6592`, zero LAN/wildcard sockets)
- **Verified Server Startup Environment (`task-1213.log`):**
  - `OLLAMA_HOST:http://127.0.0.1:11434`
  - `OLLAMA_NO_CLOUD:true` (`Ollama cloud disabled: true`)
  - `OLLAMA_MAX_LOADED_MODELS:1`
  - `OLLAMA_NUM_PARALLEL:1`
  - `OLLAMA_NOHISTORY:true`
  - `OLLAMA_ORIGINS:""`
  - `NO_PROXY:*`, empty `HTTP_PROXY`/`HTTPS_PROXY`

### 2.3 Verified Model Artifacts (`C:\Users\Ahmad\.ollama\models`)

| Model Tag | Manifest Digest | API Reported Size | GGUF Blob File | Blob Bytes | Blob SHA-256 Match |
|---|---|---|---|---|---|
| `qwen2.5:1.5b-instruct-q4_K_M` | `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` | `986061892` B | `sha256-183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` | `986048512` B | `MATCH=True` |
| `qwen2.5:3b-instruct-q4_K_M` | `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` | `1929912432` B | `sha256-5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` | `1929903008` B | `MATCH=True` |

---

## 3. Exact Files Modified and Created

### 3.1 Modified Existing Tracked Files (Relative to Pre-Task Baseline)

- `src/ai_assistant/llm/profiles.py`: Added `LocalChatProfileKey`, `QUALIFIED_LOCAL_CHAT_KEYS`, `ReviewedLocalProfile`, `QUALIFIED_LOCAL_CHAT_PROFILES`, `is_local_chat_profile()`, and `get_local_chat_profile()` for `ollama-qwen2.5-1.5b-instruct-q4_K_M` and `ollama-qwen2.5-3b-instruct-q4_K_M` (`context_window=4096`, `max_output_tokens=512`).
- `src/ai_assistant/config.py`: Preserved default `enable_local_inference: bool = False` in `Settings`; enforced strict mutual exclusion (`enable_local_inference` vs `enable_live_providers`), CI denial, `allow_cloud_fallback=False`, `ollama_follow_redirects=False`, `ollama_trust_env=False`, and zero cloud credentials in `validate_boundary()`; added `load_local_ollama_settings()`.
- `src/ai_assistant/llm/local_isolation.py` *(also carried pre-existing staged changes)*: Enforced `OLLAMA_NO_CLOUD="1"` in `sanitize_local_environment()`, fixed placeholder `authorization: Bearer fixture-only` validation in `GuardedLocalTransport.handle_async_request()`, and enforced exact `observed_runtime_pid` matching in `LocalIsolationBoundary.verify_ready()` when a PID is supplied.
- `src/ai_assistant/llm/adapters.py` *(also carried pre-existing staged changes)*: Added `_GuardedLocalExchangeTransport` and `local_live`/`local_policy` handling inside `OpenAICompatibleAdapter.exchange()` with non-stream and `stream_options={"include_usage": True}` token reporting.
- `src/ai_assistant/llm/gateway.py`: Added `ModelGateway.chat_local()` guarded by `_local_slot`, enforcing strict `LOCAL-NET-01`/`02` endpoint + runtime checks, audit-only token recording, zero `budget_reservations` / `model_usage` ledger writes, zero retries, and zero cloud fallback (`DEADLINE_EXCEEDED`, `LOCAL_UNAVAILABLE`, `LOCAL_QUARANTINED`, `EGRESS_DENIED`).
- `src/ai_assistant/api/events.py`, `schemas.py`, `services.py`, `app.py`, `listener.py`, `__main__.py`: Added `LocalChatProfileView`, local-chat fields on `SystemStatus`, `_PendingLocalTurn`, `_local_request` / `ModelGateway.chat_local` turn orchestration, cancellation cleanup, and CLI `serve --local-ollama`.
- `src/ai_assistant/api/web/chat.js`: Integrated local Ollama profiles into the browser provider/model selector (appending ` · Local`, hiding `#consent-row` for local profiles, omitting `/consent` calls, and displaying safe local SSE errors).
- `src/ai_assistant/llm/hw_benchmark.py` *(also carried pre-existing staged file)*: Populated real `ollama_version` in `collect_host_profile()`, added `LiveOllamaBenchmarkDriver` + `--run-calibration` CLI in `calibration_offline_ollama` mode (explicitly returning `NOT_VERIFIED` while thresholds remain unapproved), and summed `ollama*,llama-server*` process WorkingSet64 in `sample_resources()`.
- `tests/integration/test_hw01_benchmark.py` *(also carried pre-existing staged file)*: Updated hardware probe assertions for hosts where Ollama `0.40.22` is installed (`ollama_version` non-empty and unapproved calibration status).

### 3.2 Newly Created Files

- `scripts/Start-OllamaAssistant.ps1`: PowerShell 5.1 & 7.7 compatible launcher (CI block, `http://127.0.0.1:11434/api/tags` pre-flight check, hardened sanitized child environment with zero cloud credentials, disposable-DB friendly arguments, `/health` readiness check, owner pairing, clean shutdown).
- `tests/integration/test_local_ollama_chat.py`: 7 end-to-end integration tests covering local settings isolation, zero cloud billing charges, local conversation continuity, cancellation/unavailable error handling, Chromium local UI flow, and PS 5.1/7.7 `Start-OllamaAssistant.ps1` execution.
- `docs/reports/p1-08-local-ollama-qualification-2026-12-14.md`: This report.

**Pre-existing files preserved untouched:** `.env`, `data/assistant.db`, `pyproject.toml`, `uv.lock`, `scripts/Start-LocalAssistant.ps1`, `scripts/Start-LiveAssistant.ps1`, `docs/adr/*`, and the 5 untouched staged-only files (`docs/reports/p1-08-final-qualification-2026-12-13.md`, `src/ai_assistant/llm/reconciliation.py`, `tests/integration/test_billing_reconciliation.py`, `tests/integration/test_live_browser_chat.py`, `tests/integration/test_local_network_isolation.py`), as well as the index state of all 9 staged files.

---

## 4. Security & Network Isolation Evidence (`LOCAL-NET-01` / `LOCAL-NET-02`)

1. **Running Daemon Verification:** Verified PID `6592` log banner confirms `OLLAMA_HOST=http://127.0.0.1:11434`, `OLLAMA_NO_CLOUD=true`, `Ollama cloud disabled: true`, `NO_PROXY=*`, empty `HTTP_PROXY`/`HTTPS_PROXY`, and `Listening on 127.0.0.1:11434`.
2. **Cloud Access Denial at Server Boundary (`PID=6592`):**
   - `POST http://127.0.0.1:11434/api/show` for `qwen2.5:1.5b-cloud` -> **HTTP `403`** (`{"error":"ollama cloud is disabled: remote model details are unavailable"}`).
   - `POST http://127.0.0.1:11434/api/pull` -> **HTTP `500`** (`{"error":"pull model manifest: file does not exist"}`).
3. **Client Transport & Gateway Guards:**
   - `LocalIsolationBoundary.verify_ready()` + `GuardedLocalTransport` rejected `https://api.openai.com/...`, rejected `http://localhost:11434/...` alias, rejected proxy environment variables and proxy headers, disabled HTTP redirects (`OLLAMA_FOLLOW_REDIRECTS=false`), disabled `trust_env` (`OLLAMA_TRUST_ENV=false`), and blocked non-loopback destinations.
4. **Default-Deny Configuration & Zero Cloud Fallback:**
   - Verified `load_settings()` defaults: `enable_local_inference=False`, `enable_live_providers=False`, `allow_cloud_fallback=False`, `ollama_follow_redirects=False`, `ollama_trust_env=False`.
   - Verified in both `Settings.validate_boundary()` and `ModelGateway.chat_local()` that cloud API keys and live cloud fallback are forbidden during local operation, and zero rows are inserted into `budget_reservations` or `model_usage` (preserving the USD 27 operational ceiling + USD 3 reserve untouched).

---

## 5. Sequential Live Model Qualification Results

Both models were exercised individually against live hardened Ollama `PID=6592` (`127.0.0.1:11434`) with synthetic prompts and clean unload (`ollama ps` empty) between tests:

| Check | `qwen2.5:1.5b-instruct-q4_K_M` | `qwen2.5:3b-instruct-q4_K_M` |
|---|---|---|
| 1. Direct CLI (`ollama run`) | `exit 0` (`"OK\n4"`) | `exit 0` (`"OK, 4"`) |
| 2. Direct HTTP `/v1/chat/completions` (non-stream) | PASS (`"OK, 2+2 is 4."`, `prompt_tokens=38`, `completion_tokens=11`, `total_tokens=49`) | PASS (`"OK, 4"`, `prompt_tokens=38`, `completion_tokens=5`, `total_tokens=43`) |
| 3. Direct HTTP `/v1/chat/completions` (stream + usage) | PASS (`prompt_tokens=35`, `completion_tokens=24`, `total_tokens=59`) | PASS (`"LOCAL-STREAM-OK"`, `prompt_tokens=35`, `completion_tokens=6`, `total_tokens=41`) |
| 4. `ModelGateway.chat_local` non-stream | PASS (`"5 + 7 = 12"`, `in=42`, `out=9`) | PASS (`"12"`, `in=42`, `out=3`) |
| 5. `ModelGateway.chat_local` stream + continuity | PASS (`"BLUE-42"`, `in=65`, `out=5`) | PASS (`"The code phrase is BLUE-42."`, `in=59`, `out=10`) |
| 6. Ledger / Audit Integrity | `budget_reservations=0`, `model_usage=0`; `local_chat_send_intent` & `local_chat_completed` logged | `budget_reservations=0`, `model_usage=0`; `local_chat_send_intent` & `local_chat_completed` logged |
| 7. Mid-stream Cancellation | `CancelledError` cleanly aborted after 2 chunks | `CancelledError` cleanly aborted after 2 chunks |
| 8. Unavailable Handling (`DownTransport`) | Returned `LOCAL_UNAVAILABLE`, zero cloud fallback | Returned `LOCAL_UNAVAILABLE`, zero cloud fallback |
| 9. Explicit Unload & Cleanup | `ollama ps` confirmed `{"models": []}` | `ollama ps` confirmed `{"models": []}` |

---

## 6. `HW-01` Hardware Calibration Measurements & Proposed Thresholds

### 6.1 Measured Benchmark Results (`calibration_offline_ollama`, CPU `llamacpp`, `size_vram=0`, `ctx=4096`)

> **Verdict:** **`NOT_VERIFIED`** — Zero failures, zero timeouts, `1.0` accuracy and `1.0` tool validity across every workload for both models; awaiting owner approval of frozen HW-01 thresholds before a strict `PASS` / `FAIL` gate can be evaluated. *(Note: Warm prompt evaluation rates on `conversation_long_context` reflect `llamacpp` KV prefix-cache hits on repeated identical context; `min` captures the true cold uncached prompt prefill rate.)*

| Metric | `qwen2.5:1.5b-instruct-q4_K_M` (3 Cold / 5 Warm) | `qwen2.5:3b-instruct-q4_K_M` (2 Cold / 3 Warm) |
|---|---|---|
| Runner / GPU Offload | CPU `llamacpp` (`size_vram=0`, iGPU dropped) | CPU `llamacpp` (`size_vram=0`, iGPU dropped) |
| Model Load Time (median / p95 / max) | `3.4816s` / `6.2544s` / `6.2544s` *(n=18)* | `6.0407s` / `6.8897s` / `6.8897s` *(n=12)* |
| Peak Process-Tree RAM (`ollama*` + `llama-server*`) | `1201` MiB *(measured in RAM probe run)* | `2150` MiB *(min free RAM observed: `1548` MiB)* |
| Peak CPU Utilization (`200ms` polling) | `90.0%` | `30.0%` *(sampled aggregate window)* |
| Short Chat Cold / Warm TTFT (median) | `0.6738s` / `0.1202s` (p95 `0.6976s` / `0.1312s`) | `0.9933s` / `0.1905s` (p95 `1.0411s` / `0.2332s`) |
| Short Chat Decode Speed (median / min) | `12.3397` / `11.7612` tok/s | `8.0042` / `7.8498` tok/s |
| Long Context Cold / Warm TTFT (median) | `7.4315s` / `0.1311s` (p95 `8.1344s` / `0.1342s`) | `10.7498s` / `0.1926s` (p95 `11.0695s` / `0.2073s`) |
| Long Context Prompt Prefill (min / median) | `51.4332` / `3709.3188` tok/s *(warm cache)* | `37.7813` / `2409.0121` tok/s *(warm cache)* |
| Long Context Decode Speed (median / min) | `11.9205` / `10.1799` tok/s | `7.2570` / `7.1002` tok/s |
| Long Context Total Latency (median / p95) | `5.7367s` / `14.4174s` | `9.0589s` / `19.9249s` |
| Multilingual Total / Decode (median) | `2.2132s` (p95 `5.4989s`) / `13.5226` tok/s | `6.0269s` (p95 `7.6162s`) / `7.8872` tok/s |
| Tool Positive / Negative Validity & Accuracy | `1.0` / `1.0` (`failures=0`, `timeouts=0`) | `1.0` / `1.0` (`failures=0`, `timeouts=0`) |
| Cancellation Probe (`cancelled / attempts`) | `8 / 8` (median `0.1430s`, p95 `0.6327s`) | `5 / 5` (median `0.2025s`, p95 `1.2133s`) |
| English / Multilingual Accuracy | `1.0` / `1.0` | `1.0` / `1.0` |

### 6.2 Proposed `HW-01` Acceptance Thresholds (Draft — Unapproved, Owner Sign-Off Required)

| Threshold Parameter | Proposed Value (`1.5B` Primary) | Proposed Value (`3B` Secondary / Heavy) | Rationale Based on Calibration |
|---|---|---|---|
| `max_model_load_p95_seconds` | `<= 8.0s` | `<= 9.0s` | Measured p95 `6.25s` (`1.5B`), `6.89s` (`3B`) |
| `max_short_cold_ttft_p95_seconds` | `<= 1.2s` | `<= 1.5s` | Measured p95 `0.70s` (`1.5B`), `1.04s` (`3B`) |
| `max_short_warm_ttft_p95_seconds` | `<= 0.30s` | `<= 0.40s` | Measured p95 `0.13s` (`1.5B`), `0.23s` (`3B`) |
| `max_long_cold_ttft_p95_seconds` | `<= 10.0s` | `<= 14.0s` | Measured p95 `8.13s` (`1.5B`), `11.07s` (`3B`) |
| `min_decode_tokens_per_sec` | `>= 9.0 tok/s` | `>= 6.5 tok/s` | Measured min `10.18` (`1.5B`), `7.10` (`3B`) |
| `max_peak_ram_mib` | `<= 1800 MiB` | `<= 2800 MiB` | Measured `1201 MiB` (`1.5B`), `2150 MiB` (`3B`) |
| `min_free_ram_mib` | `>= 1024 MiB` | `>= 1024 MiB` | Protects 16 GiB Win11 foreground apps |
| `max_failure_or_timeout_count` | `0` | `0` | Strictly zero stability failures allowed |
| `min_accuracy_and_tool_validity` | `1.0` / `>= 0.95` | `1.0` / `>= 0.95` | Measured `1.0` across all tasks |

---

## 7. Real Chromium Browser Chat & Launcher Demonstration

1. **Launcher Port Conflict Safety (`Start-OllamaAssistant.ps1`):**
   - Port `8000` was occupied by pre-existing `PID=24784` (`ai_assistant.api serve --live-chat`). Running `.\scripts\Start-OllamaAssistant.ps1` exited safely with code `1` (`PORT_IN_USE`) without touching the existing listener.
2. **Real Headless Chromium + Disposable DB + Live Ollama (`PID=6592`) End-to-End Demo:**
   - Mapped loopback UI cleanly to canonical browser origin `http://127.0.0.1:8000` against disposable `ollama_qualification.db` (cleaned up immediately after verification).
   - **Pairing:** One-time pairing succeeded (`DEMO_PAIR_CODE_ISSUED:True`), selector showed both Qwen models (`ollama-qwen2.5-1.5b-instruct-q4_K_M`, `ollama-qwen2.5-3b-instruct-q4_K_M`), `#consent-row` stayed hidden, header read `Ollama · Qwen 2.5 1.5B (Q4_K_M) · Local`.
   - **Turn 1 (`1.5B`):** Sent `"Say ONLY the word LOCAL15B and nothing else."` -> streamed `"LOCAL15B"`.
   - **Model Switch + Turn 2 (`3B` Continuity):** Switched UI selector to `3B` (`Ollama · Qwen 2.5 3B (Q4_K_M) · Local`) and sent `"Reply concisely: repeat the word LOCAL15B plus OK3B."` -> streamed `"LOCAL15BOK3B"`.
   - **Turn 3 (Mid-Stream Cancellation):** Sent 200-word storage essay prompt, clicked Stop after partial token `"Storage "` arrived -> UI showed `"Generation stopped."` cleanly.
   - **Turn 4 (Recovery):** Sent `"Say ONLY RECOVERY-OK."` -> streamed `"RECOVERY-OK"`.
   - **Database & Model Unload Post-Check:** Verified `budget_reservations=0`, `model_usage=0`, all 4 user/assistant message pairs attributed to `ollama` (`qwen2.5:1.5b-instruct-q4_K_M` / `qwen2.5:3b-instruct-q4_K_M` / `interrupted` state), and `ollama ps` returned empty.

---

## 8. Final Post-Edit Regression & Static Checks

All checks below ran cleanly after the final source, test, and report edits with zero failures and zero skipped tests:

| Check / Command | Exact Result | Exit Code |
|---|---|---|
| Full strict offline `pytest` (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`) | `418 passed in 278.49s`, `0` failed, `0` skipped | `0` |
| `ruff check --no-cache .` | `All checks passed!` | `0` |
| `ruff format --check --no-cache .` | `136 files already formatted` | `0` |
| `mypy --no-incremental` | `Success: no issues found in 55 source files` | `0` |
| `node --check src/ai_assistant/api/web/chat.js` | Syntax clean | `0` |
| `uv --no-cache lock --check --offline` | `Resolved 92 packages in 2ms` | `0` |
| `git diff --check` | Clean (LF/CRLF autocrlf info warnings only) | `0` |
| `git diff --cached --check` | Clean | `0` |

---

## 9. Exact Local Launch Instructions

Start the hardened Ollama daemon bound strictly to loopback with cloud features disabled:

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_NOHISTORY = '1'
$env:OLLAMA_ORIGINS = ''
$env:NO_PROXY = '*'
$env:HTTP_PROXY = ''
$env:HTTPS_PROXY = ''
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve
```

Ensure port `8000` is free (stop any previously running assistant on `127.0.0.1:8000` if desired), then run the local Ollama launcher (supports both PowerShell `5.1` and `7.7`, defaulting to an isolated disposable DB or explicit `-DatabasePath`):

```powershell
.\scripts\Start-OllamaAssistant.ps1
```

---

## 10. Remaining Blockers

1. **HW-01 Threshold Approval (Owner Decision):** Formal sign-off on frozen HW-01 thresholds (Section 6.2) is required before flipping default `Settings.enable_local_inference` from `False` to `True` under strict gate rules.
2. **Pre-existing Listener on Port `8000` (`PID=24784`):** Port `8000` remained occupied by an earlier user-owned `--live-chat` process during qualification; `Start-OllamaAssistant.ps1` cleanly refuses to hijack an occupied port (`exit 1`).
3. **Cloud Billing Exports (`2026-12`):** Authoritative OpenAI and Gemini provider billing exports for prior cloud spending reconciliation remain unavailable (carried forward as `NOT VERIFIED`).
