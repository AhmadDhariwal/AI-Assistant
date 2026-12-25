# AI-Assistant — Phase 1 Final Acceptance Report

**Date:** 2026-12-15  
**Target Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)  
**Overall Phase 1 Verdict:** **`FAIL / BLOCKED`** *(Phase 1 runtime acceptance is **NOT ACCEPTED**; multiple mandatory gates remain `FAIL`, `BLOCKED`, or `NOT VERIFIED`.)*

---

## 1. Phase 1 Gate Summary Matrix

| Gate | Verdict | Evidence & Reason |
| --- | --- | --- |
| **Part A — Clean Baseline & Launchers** | **`PASS`** | Git branch `feature/P2` verified; `.env` & `data/assistant.db*` preserved untouched; owner-only NTFS ACLs verified; `Start-LocalAssistant.ps1`, `Start-LiveAssistant.ps1`, `Start-OllamaAssistant.ps1`, and `Start-UnifiedAssistant.ps1` verified under PS 5.1 & PS 7.7.1; active `Start-OllamaAssistant.ps1` on `127.0.0.1:8000` returned `GET /health -> 200 {"status":"ok"}`. |
| **Part B.1 — HW-01 (`qwen2.5:1.5b-instruct-q4_K_M`)** | **`BLOCKED`** *(Hardware: `FAIL`)* | Full corrected-collector run (`5` cold + `20` warm x `7` workloads = `175` runs) completed cleanly and unloaded (`ps_after_unload = []`), but failed `ttft_cold_p95_conversation_short` (`1.4069 s` vs `<= 1.2 s`), `min_decode_tokens_per_sec` (`7.8595` vs `>= 9.0 tok/s`), `max_cpu_percent` (`100.0%` vs `<= 92.0%`), `foreground_slowdown_ratio` (`1.362` vs `<= 1.35`), and `local_net_01_passed` (`False`). Run occurred on battery (`on_ac_power: False`, `ram_free_mib: 4036`). |
| **Part B.1 — HW-01 (`qwen2.5:3b-instruct-q4_K_M`)** | **`BLOCKED`** *(Hardware: `FAIL`)* | Full corrected-collector run (`175` runs) completed cleanly and unloaded (`ps_after_unload = []`), but failed `ttft_cold_p95_conversation_short` (`2.9512 s` vs `<= 1.5 s`), `ttft_cold_p95_conversation_long_context` (`19.4961 s` vs `<= 14.0 s`), `ttft_warm_p95_conversation_short` (`0.438 s` vs `<= 0.4 s`), `min_decode_tokens_per_sec` (`3.7676` vs `>= 6.5 tok/s`), `max_cpu_percent` (`100.0%` vs `<= 92.0%`), and `local_net_01_passed` (`False`). Run occurred on battery (`on_ac_power: False`, `ram_free_mib: 3747`). |
| **Part B.2 — `LOCAL-NET-01` (OS Process Network Isolation)** | **`BLOCKED`** | Windows LPAC fixture tests (`test_local_network_isolation.py`, `test_windows_lpac.py`) passed against real IPv4/IPv6/UDP-DNS sinks (`P106_REQUIRE_LPAC=1`). However, **live `ollama.exe` and its runner child** have no OS firewall or AppContainer outbound block configured (standard non-admin user; `Get-NetFirewallRule` found 0 matching rules; packet-capture egress proof not run). |
| **Part B.2 — `LOCAL-NET-02` (Application Boundary & Artifact Lock)** | **`PASS`** | Verified `ollama.exe v0.40.22` Authenticode signature (`CN=Ollama Inc.`), `127.0.0.1:11434`-only listener, `OLLAMA_NO_CLOUD=1`, zero proxy vars, zero `:cloud` tags, exact SHA-256 verification of both GGUF blobs against `src/ai_assistant/llm/profiles.py`, diagnostic loopback inference (`'OK'`, HTTP `200`, clean unload), and 40 adversarial isolation tests. |
| **Part B.3 — Cloud Billing Reconciliation** | **`NOT VERIFIED`** | Read-only SQLite ledger inspection (`data/assistant.db`, period `2026-12`) verified `$0.000439` settled (`439` micro-USD: OpenAI `108`, Gemini `331`), `$0` active holds, `$26.999561` available under the `$27.00` operational ceiling, and `$3.00` reserve untouched. However, **zero authoritative OpenAI or Google billing CSV/JSON exports** exist locally, so request-level/aggregate reconciliation remains `NOT VERIFIED`. |
| **Part B.4 — Portability & Windows Launchers** | **`FAIL`** *(Defect)* / **`PASS`** *(Host)* | PS 5.1/7.7.1 launchers, Git discovery, LPAC, NTFS symlinks (`P106_REQUIRE_SYMLINKS=1`), and workspace containment all passed on `D:\AI-Assistant`. However, **`src/ai_assistant/config.py:39,245-247`** (`PROJECT_ROOT = PureWindowsPath("D:/AI-Assistant")`, `sqlite:///D:/`) and **`src/ai_assistant/llm/hw_benchmark.py:352`** (`shutil.disk_usage("D:\\")`) hardcode drive `D:`, and `Start-OllamaAssistant.ps1` does not pass `--project-root`. Cross-drive portability fails. |
| **Part B.5 — P1-07/P1-08 Security & `LIVE-01..03`** | **`PASS`** *(Offline)* / **`NOT VERIFIED`** *(Fresh Live)* | Filesystem/Git isolation, serialized dispatch, emergency stop, Job Object cleanup, startup recovery, and `LIVE-01..03` offline harness passed (`580/580` strict pytest, `0` skips). Prior settled 2026-12 entries exist in `data/assistant.db` (`5` OpenAI, `4` Gemini); no new live paid API requests were made during this acceptance run. |

---

## 2. Host Baseline & Configuration Integrity

- **OS & Hardware:** Microsoft Windows 11 Pro Build `26300` (`10.0.26300`, 64-bit), Intel Core i5-8365U @ 1.60 GHz (4C/8T), Intel UHD Graphics 620 (`1024 MiB`), `15.81 GiB` RAM (`16,190 MiB` total; `2,965–4,061 MiB` free across runs), Disk `C:` `28.17–28.28 GiB` free, Disk `D:` `74.78–75.00 GiB` free, Power Plan Balanced.
- **Python & Tooling:** `.venv` CPython `3.12.16`, `uv 0.13.13`, `git 2.48.1.windows.1` (`C:\Program Files\Git\cmd\git.exe` and `mingw64\bin\git.exe`), PowerShell `5.1.26100.10248` and `7.7.1`, Node `v24.19.0`, Google Chrome `v158.0.8127.109`.
- **`.env` & Default-Deny Verification (no secrets read/printed):**
  - Owner-only NTFS ACLs verified on `D:\AI-Assistant`, `.env`, and `data\`.
  - `read_trusted_dotenv` and `load_live_chat_settings(..., unified_chat=True)` both validated (`openai: True`, `gemini: True`).
  - Default-deny preserved: `ALLOW_DESKTOP_ACTIONS=false`, `ALLOW_BROWSER_AUTOMATION=false`, `ENABLE_LOCAL_INFERENCE=false`, `ENABLE_LIVE_PROVIDERS=false`, `ALLOW_CLOUD_FALLBACK=false`, `OLLAMA_FOLLOW_REDIRECTS=false`, `OLLAMA_TRUST_ENV=false`, `MONTHLY_BUDGET_USD=30` (`ALLOW_LOCAL_VOICE`, `ENABLE_DESKTOP_IPC_PROBE`, `ENABLE_LIVE_CHAT` omitted and default to `false`).
  - Noted non-blocking `.env` discrepancy (left untouched): `.env` sets `DEFAULT_MODEL_PROVIDER=google` and `DEFAULT_MODEL_NAME=gemini-3.1-flash-lite`, whereas `Settings` expects `"gemini"` (or `""` for live/unified chat, overridden by `load_live_chat_settings`).

---

## 3. Cloud Billing Reconciliation Snapshot (`data/assistant.db`, `2026-12`)

| Metric / Field | OpenAI (`gpt-6-luna`) | Gemini (`gemini-3.5-flash-lite`) | Combined (`2026-12`) |
| --- | ---: | ---: | ---: |
| Settled requests | `5` (`527` in / `105` out tokens) | `4` (`231` in / `104` out tokens) | `9` |
| Settled spend (`micro-USD`) | `108` (`$0.000108`) | `331` (`$0.000331`) | `439` (`$0.000439`) |
| Active / unresolved holds | `0` | `0` | `0` |
| Available operational headroom | — | — | `$26.999561` (`26,999,561` micro-USD) |
| Protected safety reserve | — | — | `$3.000000` (`3,000,000` micro-USD, untouched) |
| Authoritative export reconciliation | `NOT VERIFIED` | `NOT VERIFIED` | `NOT VERIFIED` (no CSV/JSON export files present) |

---

## 4. Phase 1 Strict Regression Evidence

- **Complete strict 0-skip pytest (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`):** **`580 passed, 0 failed, 0 skipped` in `245.12 s`** (covering all Phase 1 unit, security, Git broker, Windows LPAC, NTFS symlink, Chromium E2E, launcher, and billing reconciliation tests).
- **Static & lock checks:** `ruff check` (`0`), `ruff format --check` (`105` files), `mypy` (`0` errors in `75` source files), `node --check` (`0`), `node --test` (`3/3`), `uv --no-cache lock --check --offline` (`93` packages, exit `0`), `git diff --check` (`0`).

---

## 5. Required Actions Before Phase 1 Can Be Accepted

1. **OS-level `LOCAL-NET-01` proof:** Configure and verify OS firewall / AppContainer outbound denial for `ollama.exe` and its runner child (with packet-capture/sink proof), then re-run `hw_benchmark` with `--local-net-01-passed`.
2. **`HW-01` remediation or threshold recalibration:** Plug in **AC power** (`on_ac_power: True`), close memory-heavy apps (`>= 4 GiB` free RAM), and either recalibrate/approve `HW-01` thresholds for this 4C/8T i5-8365U CPU (since `1.5b` decode hit `7.8595` vs `9.0 tok/s` and `3b` hit `3.7676` vs `6.5 tok/s`, and both hit `100%` CPU) or change candidate hardware/models.
3. **Billing reconciliation:** Supply authoritative OpenAI and Google `2026-12` CSV/JSON billing exports and run `python -I -B -m ai_assistant.llm.reconciliation`.
4. **Portability fix:** Remove hardcoded `D:/AI-Assistant` / `D:/` paths from `src/ai_assistant/config.py` and `src/ai_assistant/llm/hw_benchmark.py`, and reconcile project-root handling in `scripts/Start-OllamaAssistant.ps1`.
