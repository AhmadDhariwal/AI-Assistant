# P1-08 Final Qualification Report (2026-12-13)

- **Repository:** `D:\AI-Assistant`
- **Branch:** `feature/P1`
- **HEAD:** `e58c9a63894be6d88fd2232139ab325f515972ce`
- **Opening `.git/index` SHA-256:** `886FD4E82DC94687388C8C98672716291B72B6748A07B5057AB24B249AAD8F48`
- **Report Date:** `2026-12-13`

## 1. Qualification Status Matrix

| Area | Status | Notes |
|---|---|---|
| Provider Billing Reconciliation (`reconciliation.py` + offline tests) | **PASS** (workflow) / **NOT VERIFIED** (authoritative billing truth) | Read-only SQLite reconciliation workflow, idempotent provenance archive, and CSV/JSON export validation passed (`test_billing_reconciliation.py`). Authoritative OpenAI/Gemini billing exports are not present in the workspace, so 2026-12 ledger settlement truth remains `NOT VERIFIED`. |
| `LOCAL-NET-01` (Loopback/LPAC network isolation & identity lock) | **PASS** (offline + LPAC boundary) / **BLOCKED** (real Ollama identity) | `LocalIsolationBoundary`, `GuardedLocalTransport`, `adapters.py` Ollama guards, and OS-level Windows LPAC probe (`verify_windows_lpac_network_isolation`) passed against real IPv4/IPv6 TCP/UDP/DNS sinks. Real Ollama binary/artifact identity verification is `BLOCKED` pending provisioning authorization. |
| `LOCAL-NET-02` (Sanitized environment, no proxy bypass, fail-closed timeout/cancel/cleanup) | **PASS** | Proxy env sanitization, credential/proxy-header blocking, fail-closed drift/revocation quarantine, timeout/cancel/process-tree cleanup, and cross-provider isolation verified in `test_local_network_isolation.py` and `test_model_gateway.py`. |
| `HW-01` (Hardware inspection & benchmark harness) | **PASS** (harness & read-only inspection) / **NOT RUN & BLOCKED** (live host benchmark) | Read-only host hardware inspection and `HwBenchmarkRunner` fail-closed acceptance logic verified in `test_hw01_benchmark.py`. Live target-host Ollama benchmark is `NOT RUN` and `BLOCKED` pending Ollama installation, model pull, and frozen owner-approved HW-01 thresholds. |
| Complete Strict Offline Regression Suite | **PASS** | `411 passed in 285.62s`, `0` failed, `0` skipped under `P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`. |
| Overall P1-08 Readiness Verdict | **CONDITIONAL / NOT FULLY QUALIFIED FOR LOCAL INFERENCE** | Offline architecture, billing reconciliation tooling, network isolation boundary, and hardware harness are verified; `ENABLE_LOCAL_INFERENCE` remains disabled (`False`) and authoritative cloud billing exports remain `NOT VERIFIED`. |

## 2. Implemented Artifacts & Working Tree Scope

### Newly Created Source Modules
- `src/ai_assistant/llm/reconciliation.py`: Read-only SQLite snapshot reader (`mode=ro`, `PRAGMA query_only=ON`, `trusted_schema=OFF`, `SQLITE_DBCONFIG_DEFENSIVE`), hardened CSV/JSON `parse_provider_export` (2 MiB cap, duplicate-key and non-finite JSON rejection, credential-token rejection), idempotent `ReconciliationArchive`, `reconcile_billing` (`NOT_VERIFIED`, `VERIFIED_AGGREGATE` with `request_level_confirmed=False`, `VERIFIED_REQUEST_LEVEL`, `DISCREPANCY`), and read-only CLI.
- `src/ai_assistant/llm/local_isolation.py`: `validate_local_endpoint` (`http://127.0.0.1:11434/v1` and `/v1/chat/completions` only; rejects `localhost`, `127.0.0.2`, `127.1`, octal/int IP, IPv6, LAN/external domains, userinfo/query/fragment), `validate_local_model_tag`, `reject_provisioning_command`, `verify_local_artifact` (symlink/junction/SHA-256 checks), `sanitize_local_environment` and `assert_no_proxy_or_secret_env`, `LocalIsolationBoundary` (revocation, executable/PID/artifact drift, rogue child quarantine with `ExecutionGate` and redacted `AuditEntry`), `GuardedLocalTransport`, and `verify_windows_lpac_network_isolation`.
- `src/ai_assistant/llm/hw_benchmark.py`: Read-only `collect_host_profile`, `proposed_candidate_profiles` (`qwen2.5:1.5b-instruct-q4_K_M`, `qwen2.5:3b-instruct-q4_K_M`), unapproved `proposed_thresholds_draft` (`owner_approved=False`), `canonical_workloads` (7 workloads, 5 cold / 20 warm default), `HwBenchmarkRunner`, fail-closed `evaluate_hw01`, and `--inspect-host` CLI.

### Modified Files in Working Tree
- `src/ai_assistant/llm/adapters.py`: Enforced strict loopback endpoint validation, local model-tag validation, explicit `Host: 127.0.0.1:11434`, no proxy headers, and `credential is None` on the Ollama branch (ordered after `live=True` `REAL_TRANSPORT_DISABLED` checks so existing offline/live provider tests remain intact).
- `tests/integration/test_live_browser_chat.py`: Fixed async race in `test_live_chat_real_chromium_provider_select_consent_switch_stop_and_security` by wrapping `_wait(..., "live stream stopped cleanly")` in `try/finally` before unlinking `pause-live-stream`.

### New Integration Test Suites
- `tests/integration/test_billing_reconciliation.py` (6 tests)
- `tests/integration/test_local_network_isolation.py` (40 tests)
- `tests/integration/test_hw01_benchmark.py` (4 tests)

## 3. Read-Only Production Ledger Reconciliation Snapshot (`D:\AI-Assistant\data\assistant.db`)

- **Database Schema Version:** `2`
- **Configured `provider_rates`:** `2` (`openai`/`gpt-6-luna`, `gemini`/`gemini-3.5-flash-lite`)
- **Month Audited:** `2026-12`
- **Combined Ledger Totals (UTC):**
  - `settled_micro_usd`: `439` (\$0.000439)
  - `held_micro_usd`: `0`
  - `available_micro_usd`: `26,999,561` (under `27,000,000` micro-USD ceiling)
  - `safety_reserve_micro_usd`: `3,000,000` (untouched)
- **Provider Breakdown (`NOT_VERIFIED` — no authoritative CSV/JSON exports present):**
  - **OpenAI (`gpt-6-luna`):** `5` settled requests (`527` input / `105` output tokens, `108` micro-USD total: `req_493b5605005c4c3db776884987e523a2`=33, `req_132f34f6f7a24592a48255041970c071`=22, `req_1edff113062a4322bf7e73d8fe2f4ede`=23, `req_a1cdcef0cc7941cfa036212053feb605`=10, `req_397b93f1c6724252a48255041970c0d6`=20); `request_level_confirmed=false`; `unconfirmed_request_ids=5`.
  - **Gemini (`gemini-3.5-flash-lite`):** `4` settled requests (`231` input / `104` output tokens, `331` micro-USD total: `0JQda_7ePNmU4t4P24DxaQ`=110, `8pQda4WFD7L0694P2YyB2Q4`=58, `85Qda4D5K-LE4t4PqM29gQI`=94, `EZUda7nILvvtxs0PtLa0yA4`=69); `request_level_confirmed=false`; `unconfirmed_request_ids=4`.

## 4. Target Host Hardware Snapshot (`--inspect-host`, Read-Only)

- **OS:** `Microsoft Windows 11 Pro` Build `26300`
- **CPU:** `Intel(R) Core(TM) i5-8365U CPU @ 1.60GHz` (`4` cores / `8` logical processors)
- **Memory:** `16,190 MiB` total RAM (`2,466 MiB` free during `hw_benchmark --inspect-host` probe)
- **GPU:** `Intel(R) UHD Graphics 620` (`1,024 MiB` adapter RAM; CPU-first inference target)
- **Power Plan:** `Balanced` (`on_ac_power=true`)
- **Free Disk Space:** `C:` `36.14 GiB` free, `D:` `76.91 GiB` free
- **Ollama Status:** `ollama_installed=false`, `ollama_port_listening=false`, no Ollama Windows service installed

## 5. Proposed Unapproved HW-01 Candidate Profiles & Thresholds (Owner Approval Required)

These thresholds remain `owner_approved=False` (`approval_ref=null`, `frozen_at=null`). `evaluate_hw01` rejects unapproved thresholds fail-closed.

- **Candidate Profiles (CPU-first `Q4_K_M`, `cpu_threads=4`, `context_tokens=4096`, `input_tokens=3584`, `output_tokens=512`, `resident_models=1`, `concurrent_inferences=1`):**
  - `qwen2.5:1.5b-instruct-q4_K_M`
  - `qwen2.5:3b-instruct-q4_K_M`
- **Canonical Workloads:** 7 workloads in `canonical_workloads`, with `5` cold runs and `20` warm runs per workload by default.
- **Proposed Draft Thresholds (Unapproved):**
  - `max_model_load_seconds`: `15.0`
  - `max_ttft_cold_seconds`: `12.0`
  - `max_ttft_warm_seconds`: `3.5`
  - `min_prompt_tokens_per_sec`: `15.0`
  - `min_decode_tokens_per_sec`: `6.0`
  - `max_peak_ram_mib`: `4096`
  - `min_free_ram_headroom_mib`: `2048`
  - `max_cpu_percent`: `92.0`
  - `max_timeout_count`: `0`
  - `max_failure_rate`: `0.0`
  - `min_english_accuracy`: `0.9`
  - `min_multilingual_accuracy`: `0.8`
  - `min_tool_validity`: `0.9`
  - `max_foreground_slowdown_ratio`: `1.35`

## 6. Proposed Ollama Provisioning Specification (Pending Explicit Owner Approval)

Ollama was NOT installed and no models were pulled. Authorizing real local inference qualification requires explicit owner sign-off on:

1. **Software Installation & Binary Pinning:** Official Windows Ollama installer pinned by installer SHA-256; executable path and SHA-256 recorded in the `LocalIsolationBoundary` pin manifest.
2. **Model Artifacts & Storage:** Candidate `qwen2.5:1.5b-instruct-q4_K_M` and/or `qwen2.5:3b-instruct-q4_K_M` (~3–4 GiB storage footprint on `D:\` or `%LOCALAPPDATA%`, pinned by model digest).
3. **Network & Firewall Controls:** Bind strictly to `http://127.0.0.1:11434` (`OLLAMA_HOST=127.0.0.1:11434`), loopback-only Windows Firewall / AppContainer outbound block on the Ollama executable after model pull, no HTTP/HTTPS proxy env vars, and no OpenAI/Gemini credentials in process environment.
4. **Resource Limits:** `1` resident model max, `1` concurrent inference max, `4` CPU threads max, `<= 4096 MiB` peak RAM cap, and `>= 2048 MiB` free system RAM headroom before dispatch.
5. **Provisioning Gate:** Run `HW-01` against frozen owner-approved thresholds and re-verify `LOCAL-NET-01`/`LOCAL-NET-02` against the real pinned Ollama binary before enabling `ENABLE_LOCAL_INFERENCE`.
