# AI-Assistant — Company Laptop Ollama Setup, HW-01 Correction & Runtime Qualification

- **Date:** 2026-12-14
- **Host:** `ICOMM-AHMAD-HASS` (Microsoft Windows 11 Pro Build `26300`)
- **CPU / GPU / RAM:** `11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz` (`4` cores / `8` logical threads), `Intel(R) Iris(R) Xe Graphics` (`1024 MiB` adapter RAM), `20,279 MiB` (`~20 GiB`) total physical RAM
- **Power / Disk:** Balanced (`381b4222-f694-41f0-9685-ff5bb260df2e`), AC power (`on_ac_power=true`), `C:\` only (`~22.90–24.8 GiB` free after provisioning; no `D:\` drive)
- **Overall Qualification Status:** **`BLOCKED`** (OS-level `LOCAL-NET-01` runtime network isolation is blocked under corporate laptop policy, `max_cpu_percent` `100% > 92%` and `foreground_slowdown_ratio` `1.91x–2.95x > 1.35x` exceed draft supplementary ceilings, and `Start-OllamaAssistant.ps1` standalone path hits `config.PROJECT_ROOT = D:/AI-Assistant`)

---

## 1. Ollama Installation & Model Inventory

- **Executable:** `C:\Users\ahmad.hassan\AppData\Local\Programs\Ollama\ollama.exe`
- **Version:** `0.40.21`
- **SHA-256:** `38F6F442525D79D538E2902A2C879DE299CA055C7D586D59EB5F8C26473DE73E`
- **Authenticode:** `Valid` (`CN=Ollama Inc., O=Ollama Inc., L=Toronto, S=Ontario, C=CA`)
- **Hardened Daemon Configuration:** Stopped prior user tray/daemon (`ollama` PID `18244`, `ollama app` PID `11184`, freeing `~1.05 GiB` RAM) and started headless `ollama.exe serve` (`PID 8476`) with:
  - `OLLAMA_HOST=127.0.0.1:11434`
  - `OLLAMA_NO_CLOUD=1` (`Ollama cloud disabled: true` logged at startup)
  - `OLLAMA_MAX_LOADED_MODELS=1`
  - `OLLAMA_NUM_PARALLEL=1`
  - `OLLAMA_NOHISTORY=1`, `OLLAMA_ORIGINS=""`, `NO_PROXY=*`, empty `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`
- **Listeners:** Port `11434` bound strictly to `127.0.0.1:11434` (`PID 8476`); Port `8000` free (`0` listeners).

| Model Tag | Registry ID | Enrolled Blob SHA-256 | Verified Disk Size | `ollama ps` Allocation (ctx=4096) |
|---|---|---|---|---|
| `qwen2.5:1.5b-instruct-q4_K_M` | `65ec06548149` | `183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` (exact match) | `986,048,512` bytes | `1.2 GB`, `100% CPU`, `llamacpp` |
| `qwen2.5:3b-instruct-q4_K_M` | `357c53fb659c` | `5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` (exact match) | `1,929,903,008` bytes | `2.2 GB`, `100% CPU`, `llamacpp` |

Total models store under `%USERPROFILE%\.ollama\models`: `2,915,986,553` bytes. After every test/unload check, `ollama ps` confirmed `models: []`.

---

## 2. HW-01 Collector Defects Fixed

Inspected and fixed in `src/ai_assistant/llm/hw_benchmark.py`:

1. **Removed unconditional `ACCEPTANCE_EVIDENCE_INCOMPLETE` injection & fake CLI `local_net_*_passed=True` defaults:** CLI defaults `--local-net-01-passed` and `--local-net-02-passed` to `False`, adds `--allow-blocked-security` and `--output`, and populates genuine `CollectorEvidence` (9 verifiable boolean gates; fail-closed if any is missing or `False`).
2. **Replaced post-inference PowerShell polling with continuous `ctypes` `_WindowsResourceSampler`:** Polls `GetSystemTimes`, `GlobalMemoryStatusEx`, `CreateToolhelp32Snapshot`, and `K32GetProcessMemoryInfo` (`PROCESS_MEMORY_COUNTERS_EX`) every `200 ms` across all `ollama*`/`llama*` descendant processes during both `load_model` and `run_inference` to record Working Set, Windows `PeakWorkingSetSize`, Private/Commit MiB, p95/max CPU %, active runner PIDs, and true `min_observed_free_ram_mib`.
3. **Eliminated fake `host.ram_free_mib - peak_ram` headroom arithmetic:** Now uses minimum `GlobalMemoryStatusEx.ullAvailPhys` observed across live sampler ticks.
4. **Measured real direct-skill baseline (`_measure_direct_skill_baseline`):** Removed constant `0.0005s`; executes real `ai_assistant.llm.routing.route()` + `PHASE_ONE.resolve("system_health", "1").parse({})` + `SafeMetadata` validation under `time.perf_counter()`.
5. **Measured real foreground responsiveness & slowdown (`_foreground_work_unit_ms`, `ForegroundProbeSummary`):** Removed constant `1.0`; measures idle p50/p95 (`30` units) vs concurrent active inference p50/p95 (`6,412` samples for 1.5B; `14,059` samples for 3B).
6. **Separated cold uncached prompt speed from warm KV-cache hits:** Prefixes unique `[HW01-COLD-RUN-NNN]` nonce on cold repetitions and reports `prompt_tokens_per_sec_cold` independently from combined `prompt_tokens_per_sec` (without `num_predict=96` clipping bullet 3 on long context—raised `conversation_long_context` cap to `256` within `512` profile limit).
7. **Replaced substring heuristics with strict English/multilingual & structured `tool_calls` validation:** Passes real `Empty.model_json_schema()` tool definition to `/api/chat`, validates streamed `message.tool_calls` against `PHASE_ONE.resolve("system_health", "1").parse()`, rejects extra/malformed arguments on `tool_positive`, and rejects tool syntax on `tool_negative`.
8. **Replaced `cancel() -> True` stub with real stream abort & quiescence verification (`CancellationSummary`):** Aborts active HTTP stream on first token, polls `/api/ps`, runs bounded `4`-token post-cancel readiness probe, and verifies quiescence latency.
9. **Added `UnloadVerification` & `DiskAccounting`:** Polls `/api/ps` until model disappears (`32/32` verified empty for both models), tracks runner PIDs before/after unload, and records model directory/artifact/disk-free deltas.
10. **Threshold Reconciliation Without Weakening:** Preserved all frozen Section 6.2 `approved_thresholds()` limits unchanged, reconciled alongside draft supplementary checks in `ThresholdCheckResult` items, and surfaced independent `hardware_status` vs fail-closed overall `verdict.status`.

---

## 3. Hardware Benchmark Comparison (Canonical Sequential Runs: `5 cold / 20 warm` × 7 Workloads = 175 Runs Each)

- **Artifacts:**
  - `docs/reports/hw01-1.5b-company-laptop-2026-12-14.json`
  - `docs/reports/hw01-3b-company-laptop-2026-12-14.json`
  - Historical personal-laptop artifacts (`docs/reports/hw01-*-acceptance-2026-12-14.json`) preserved untouched.

| Metric / Check | Threshold (Source) | `qwen2.5:1.5b-instruct-q4_K_M` | `qwen2.5:3b-instruct-q4_K_M` |
|---|---|---|---|
| Initial Host Free RAM | Informational | `2,658 MiB` | `5,100 MiB` |
| Model Load p95 | `<= 8.0s` (1.5B) / `<= 9.0s` (3B) [S6.2] | **`1.68s` med / `2.14s` p95** (PASS) | **`2.62s` med / `5.35s` p95** (PASS) |
| Direct Skill Baseline Latency | Observational [S6.2] | `0.0001s` med / `0.0001s` p95 (`1.0` acc) | `0.0001s` med / `0.0002s` p95 (`1.0` acc) |
| `conversation_short` Cold TTFT p95 | `<= 1.2s` (1.5B) / `<= 1.5s` (3B) [S6.2] | **`0.7011s`** (`0.5525s` med) (PASS) | **`1.0995s`** (`1.078s` med) (PASS) |
| `conversation_short` Warm TTFT p95 | `<= 0.30s` (1.5B) / `<= 0.40s` (3B) [S6.2] | **`0.1779s`** (`0.1432s` med) (PASS) | **`0.2780s`** (`0.1713s` med) (PASS) |
| `conversation_long_context` Cold TTFT p95 | `<= 10.0s` (1.5B) / `<= 14.0s` (3B) [S6.2] | **`4.5216s`** (`4.081s` med) (PASS) | **`10.6788s`** (`9.5666s` med) (PASS) |
| Min Cold Uncached Prompt Speed | `>= 15.0 tok/s` [Draft] | **`105.07 tok/s`** (`short` cold med) (PASS) | **`43.64 tok/s`** (`tool_negative` cold med) (PASS) |
| Decode Throughput (Min / Medians) | `>= 9.0` (1.5B) / `>= 6.5` (3B) [S6.2] | **`13.80 min`** (`16.39–21.15 med`) (PASS) | **`5.4818 min`** (`8.60–10.70 med`) (**FAIL**) |
| Peak Process-Tree RAM / Peak WS / Commit | `<= 1800` (1.5B) / `<= 2800` (3B) [S6.2] | `1,236` / `1,266` / `1,337 MiB` (PASS) | `2,187` / `2,219` / `2,298 MiB` (PASS) |
| Min Observed System Free RAM | `>= 1024 MiB` [S6.2] | **`1,760 MiB`** (PASS) | **`2,144 MiB`** (PASS) |
| CPU Utilization (Max / p95) | `<= 92.0%` [Draft] | `100.0%` max / `100.0%` p95 (**FAIL**) | `100.0%` max / `100.0%` p95 (**FAIL**) |
| Foreground Slowdown Ratio (p50 / p95) | `<= 1.35x` [Draft] | `1.9112x` (`2.8487x` p95) (**FAIL**) | `2.9507x` (`3.6795x` p95) (**FAIL**) |
| Timeouts / Failures / Resource Exhausted | `0` / `0.0` / `0` [S6.2] | `0` / `0` / `0` (PASS) | `0` / `0` / `0` (PASS) |
| English / Multilingual / Tool Validity | `1.0` / `1.0` / `>= 0.95` [S6.2] | `1.0` / `1.0` / `1.0` (PASS) | `1.0` / `1.0` / `1.0` (PASS) |
| Cancellation Quiescence & Post-Probe | Verified (`25/25`) | `25/25` quiesced (`abort p95=0.5964s`, `quiesce p95=0.2523s`) | `25/25` quiesced (`abort p95=1.223s`, `quiesce p95=0.7446s`) |
| Section 6.2 Frozen Hardware Verdict | All S6.2 Checks | **ALL S6.2 CHECKS PASS** | **FAIL (`min_decode 5.4818 < 6.5`)** |
| Combined Hardware Check Status | S6.2 + Draft Checks | `FAIL` (draft CPU & foreground contention) | `FAIL` (S6.2 decode min + draft CPU/FG) |
| Overall HW-01 Verdict (`evaluate_hw01`) | Hardware + Security Gates | **`BLOCKED`** | **`BLOCKED`** |

---

## 4. `LOCAL-NET-01` & `LOCAL-NET-02` Against Actual Ollama Runtime (`PID 8476`)

- **`LOCAL-NET-02` (Application Boundary, Integrity & Feature Isolation): PASS**
  - Loopback-only binding: `Get-NetTCPConnection -LocalPort 11434 -State Listen` confirms `127.0.0.1:11434` only (`PID 8476`).
  - `OLLAMA_NO_CLOUD=1` verified: `ollama run qwen3-coder:480b-cloud "hi"` returns exit `1` (`Error: ollama cloud is disabled: remote model details are unavailable`); `validate_local_model_tag` denies `-cloud` and invalid tags (`LOCAL_MODEL_DENIED`).
  - `GuardedLocalTransport` against real loopback Ollama + poisoned `HTTP_PROXY=http://127.0.0.1:9` rejects proxy env (`LOCAL_ENV_VIOLATION`), rejects HTTP `302` redirect (`REDIRECT_DENIED`), rejects leaked `Authorization: Bearer sk-...` (`EGRESS_DENIED`), denies non-loopback / `localhost` / wrong-port endpoints (`LOCAL_ENDPOINT_DENIED`), and passes clean `200 OK` loopback `/v1/chat/completions`.
  - `LocalIsolationBoundary` verifies real `ollama.exe` SHA-256 and both GGUF blob SHA-256 hashes, and transitions to `LOCAL_QUARANTINED` (`runtime_pid_changed`) on simulated PID drift.
- **`LOCAL-NET-01` (OS-Level Runtime Network Isolation): `BLOCKED`**
  - Read-only OS inspection of live `ollama.exe` (`PID 8476`) confirms `TokenIsAppContainer = 0` and `0` outbound Windows Firewall rules restricting `ollama.exe`. No OS-enforced WFP/Windows Firewall/AppContainer outbound deny rule wraps the live `ollama.exe` process on this company laptop, and corporate firewall/ACL settings were left unmodified as instructed.

---

## 5. Integration & Controlled Chromium Browser Qualification

- **Direct CLI (`ollama run`):** `qwen2.5:1.5b` -> `'Ready.'` (exit `0`); `qwen2.5:3b` -> `'READY.'` (exit `0`), unloaded afterward.
- **Direct HTTP API (`/v1/chat/completions`):** `qwen2.5:1.5b` -> `200 'Sure!'`; `qwen2.5:3b` -> `200 'LOCAL.'`, unloaded afterward.
- **`ModelGateway.chat_local()` + `LocalIsolationBoundary`:** Verified both models (streaming deltas, mid-stream cancellation via `asyncio.CancelledError`, post-cancel recovery, unavailable-model fail-closed `LOCAL_UNAVAILABLE`, `budget_reservations=0`, `model_usage=0`, `11` audit events). Default `Settings` confirmed disabled (`enable_local_inference=False`, `allow_cloud_fallback=False`, `enable_live_providers=False`, `enable_live_chat=False`).
- **Real Google Chrome (`chrome.exe`) E2E (`BROWSER_QUAL_EXIT=0`):** Disposable SQLite DB + real loopback Ollama + mocked cloud transports (`0` live OpenAI/Gemini calls):
  - Unified selector hydrated `['Local', 'Cloud']` with all `4` profiles and `CREDENTIAL_LEAKS=0`; Cloud option enforced consent check (`#consent-row` shown, `#send` disabled).
  - Live `1.5B` streamed `'READY'`; switching to `3B` preserved multi-turn continuity (`'The exact code word you asked me to remember is ORANGE72.'`); clicking `#stop` interrupted mid-stream (`NOTICE='Generation stopped.'`); simulated daemon outage showed `'Local Ollama service is unavailable on 127.0.0.1:11434. No cloud fallback occurred.'` without cloud fallback; recovery turn succeeded; DB confirmed `budget_reservations=0`, `model_usage=0`.
- **Launchers:**
  - `tests/integration/test_local_ollama_chat.py -k launcher`: `2 passed` (PS 5.1 & pwsh 7).
  - `tests/integration/test_unified_chat.py -k launcher`: `2 passed` (PS 5.1 & pwsh 7).
  - Direct `scripts/Start-OllamaAssistant.ps1` execution on this `C:\`-only host stops fail-closed at `Database.for_settings` (`FileNotFoundError: 'D:\\'`) because `src/ai_assistant/config.py:39` freezes `PROJECT_ROOT = PureWindowsPath("D:/AI-Assistant")` and `src/ai_assistant/api/listener.py:147` omits `project_root` in `--local-ollama` mode (whereas `Start-UnifiedAssistant.ps1` passes `--project-root`).

---

## 6. Post-Benchmark Verification & Regression Summary

- Full offline `pytest` (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`): **`405 passed, 25 skipped, 2 failed`**:
  - `1` environmental path failure (`test_local_net_01_windows_lpac_denies_sinks_reachable_by_control_process`): `lpac_fixture()` looks for `C:\Program Files\Git\mingw64\bin\git.exe`, unavailable where Git is installed per-user.
  - `1` startup timing flake in `test_local_ollama_real_chromium_select_switch_stop_and_recovery[False]`: re-ran `tests/integration/test_local_ollama_chat.py -k real_chromium` directly -> **`2 passed`** in `39.22s`.
  - `25` expected office-host skips: `20` unavailable enrolled `C:\Program Files\Git\cmd\git.exe` (`test_real_git_broker.py` + `test_windows_lpac.py`) and `5` `SeCreateSymbolicLinkPrivilege` off (`test_windows_tool_paths.py`).
- `uv run ruff check .`: PASS (`0` errors)
- `uv run ruff format --check .`: PASS (`139 files already formatted`)
- `uv run mypy --cache-dir <temp> src tests/unit/test_hw01_thresholds.py tests/integration/test_hw01_benchmark.py`: PASS (`55 source files`, `0` issues; full `tests/` has `137` pre-existing missing annotations outside `[tool.mypy]` `packages = ["ai_assistant"]`)
- `node --check src/ai_assistant/api/web/chat.js`: PASS
- `uv --no-cache lock --check --offline`: PASS (`92` packages resolved)
- `git diff --check`: PASS

---

## 7. Recommendation for Company Laptop & Phase 2 Readiness

- **Model Recommendation:** **`qwen2.5:1.5b-instruct-q4_K_M`** (`65ec06548149`) is clearly recommended over `3B`: it passed **every** Section 6.2 frozen threshold on this i5-1135G7 host with `0` errors (`13.80` min / `16.4–21.1` med `tok/s` decode, `0.70s` cold / `0.18s` warm short TTFT p95, `1,236 MiB` peak RAM, `1,760 MiB` free RAM headroom, `100%` accuracy/tool validity), whereas `qwen2.5:3b` failed frozen decode minimum (`5.4818 < 6.5 tok/s`).
- **Remaining Blockers Before Enabling Default-On Local Runtime or Phase 2:**
  1. **OS-level `LOCAL-NET-01` enforcement (`BLOCKED`):** Provision an IT/owner-approved Windows Firewall / WFP outbound deny rule or AppContainer sandbox for `ollama.exe`.
  2. **Company-Laptop Project Root & Launchers:** Either run from/align `config.PROJECT_ROOT` (`D:/AI-Assistant` vs `C:\Users\ahmad.hassan\Desktop\AI-Assistant`) via an ADR-backed fix in `listener.py` (`--project-root`) or keep local launcher explicitly pointed to a host-supported root.
  3. **Draft CPU & Foreground Contention Ceilings:** Owner decision/ADR on 4-core CPU laptop thresholds (`100%` CPU peak and `1.91x` synthetic foreground micro-probe contention during `num_thread=4` inference, e.g., testing `cpu_threads=2` or adjusting the draft foreground/CPU supplementary limits).
