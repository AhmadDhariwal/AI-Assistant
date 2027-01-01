# Local Ollama Qualification Report (`HW-01`, `LOCAL-NET-01`, `LOCAL-NET-02`)

**Date:** 2026-12-15  
**Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)  
**Overall Local Inference Verdict:** **`FAIL / BLOCKED`** — **`ENABLE_LOCAL_INFERENCE` MUST REMAIN `false`.**

---

## 1. Ollama Installation, Signature & Model Integrity (`LOCAL-NET-02 = PASS`)

- **Executable:** `C:\Users\Ahmad\AppData\Local\Programs\Ollama\ollama.exe`
- **Version:** `0.40.22`
- **Authenticode Signature:** `Valid` (`CN=Ollama Inc., O=Ollama Inc., L=Toronto, S=Ontario, C=CA`)
- **Executable SHA-256:** `617ACBF666264A4CCE56B068280261F3E21EDA9CC8983DEE124C3A2791C6D00F`
- **Network Binding & Env:** Listening strictly on `127.0.0.1:11434` (PID `8308`), `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`, zero proxy variables, zero `:cloud` tags.
- **Diagnostic Loopback Probe:** `POST http://127.0.0.1:11434/v1/chat/completions` (`qwen2.5:1.5b-instruct-q4_K_M`, `NO_PROXY=*`, `trust_env=False`, `follow_redirects=False`) returned HTTP `200` (`'OK'`) and unloaded cleanly (`keep_alive: 0`, `ollama ps` empty).

| Candidate Model | Manifest Digest (`profiles.py`) | Blob Size (Bytes) | Verified GGUF Blob SHA-256 | Match |
| --- | --- | ---: | --- | --- |
| `qwen2.5:1.5b-instruct-q4_K_M` | `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` | `986,048,512` | `183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` | **`True`** |
| `qwen2.5:3b-instruct-q4_K_M` | `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b` | `1,929,903,008` | `5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` | **`True`** |

---

## 2. `LOCAL-NET-01` vs `LOCAL-NET-02` Separation

- **`LOCAL-NET-02` (Application Boundary — `PASS`):** All 40 tests in `tests/integration/test_local_network_isolation.py` passed (`0` skips), proving `LocalIsolationBoundary` and `GuardedLocalTransport` reject `:cloud` tags, tampered SHA-256 digests, LAN/non-loopback hosts, HTTP redirects, proxy env vars, and runner drift with zero cloud fallback.
- **`LOCAL-NET-01` (OS-Level `ollama.exe` Egress Isolation — `BLOCKED`):** While Windows LPAC denies real IPv4/IPv6/UDP-DNS sinks in the fixture harness, **no Windows Firewall outbound block or AppContainer isolation is applied to the running `ollama.exe` / runner child processes** (`Get-NetFirewallRule` returned 0 matching rules; live packet-capture egress proof not run).

---

## 3. Corrected-Collector `HW-01` Results (`5` Cold + `20` Warm x `7` Workloads = `175` Runs Each)

Both runs executed strictly sequentially with `ollama ps` empty before/after, `collector_evidence` 100% complete (no placeholder constants), `0` failures, `0` timeouts, and `25/25` cancellation quiescence verified. Both runs occurred on battery (`on_ac_power: False`; `ram_free_mib`: `4,036` before 1.5B, `3,747` before 3B).

| Metric (Frozen / Supplementary Limit) | `qwen2.5:1.5b-instruct-q4_K_M` | `qwen2.5:3b-instruct-q4_K_M` | Verdict |
| --- | ---: | ---: | --- |
| **Overall `verdict.status` / `hardware_status`** | `BLOCKED` / **`FAIL`** | `BLOCKED` / **`FAIL`** | **`FAIL` (Hardware) / `BLOCKED` (LOCAL-NET-01)** |
| **Model load p95** (`<= 8.0 s` / `<= 9.0 s`) | `4.5537 s` (PASS) | `6.9795 s` (PASS) | PASS |
| **Short cold TTFT p95** (`<= 1.2 s` / `<= 1.5 s`) | **`1.4069 s` (FAIL)** | **`2.9512 s` (FAIL)** | **FAIL** |
| **Long cold TTFT p95** (`<= 10.0 s` / `<= 14.0 s`) | `9.6672 s` (PASS) | **`19.4961 s` (FAIL)** | 1.5B PASS / **3B FAIL** |
| **Short warm TTFT p95** (`<= 0.30 s` / `<= 0.40 s`) | `0.1684 s` (PASS) | **`0.4380 s` (FAIL)** | 1.5B PASS / **3B FAIL** |
| **Min cold prompt throughput** (`>= 15.0 tok/s`, supp.) | `39.1551 tok/s` (PASS) | `18.7528 tok/s` (PASS) | PASS |
| **Min decode speed** (`>= 9.0` / `>= 6.5 tok/s`) | **`7.8595 tok/s` (FAIL)** | **`3.7676 tok/s` (FAIL)** | **FAIL** |
| **Peak RAM / Peak WS / Commit** (`<= 1800` / `<= 2800 MiB`) | `1236` / `1248` / `1315 MiB` (PASS) | `2187` / `2199` / `2290 MiB` (PASS) | PASS |
| **Min free RAM headroom** (`>= 1024 MiB`) | `2231 MiB` (PASS) | `1664 MiB` (PASS) | PASS |
| **Max / p95 CPU %** (`<= 92.0%`, supp.) | **`100.0%` / `100.0%` (FAIL)** | **`100.0%` / `100.0%` (FAIL)** | **FAIL** |
| **Foreground slowdown ratio** (`<= 1.35`, supp.) | **`1.362` (FAIL)** | `1.000` (`p95 1.0479`, PASS) | **1.5B FAIL** / 3B PASS |
| **English / Multilingual / Tool validity** (`1.0`/`1.0`/`>=0.95`) | `1.0` / `1.0` / `1.0` (PASS) | `1.0` / `1.0` / `1.0` (PASS) | PASS |
| **Cancel quiescence p95 / max** | `0.5847 s` / `0.5917 s` (`25/25`) | `1.2309 s` / `1.2578 s` (`25/25`) | PASS |
| **Final `ollama ps` unload** | Empty (`[]`) | Empty (`[]`) | PASS |

---

## 4. Launcher Comparison & Capability Decision

- **`Start-OllamaAssistant.ps1` vs `Start-UnifiedAssistant.ps1`:** `Start-OllamaAssistant.ps1` clears child env to `SystemRoot/WINDIR/TEMP/TMP`, injects `NO_PROXY=*` + ephemeral `LOCAL_API_TOKEN`, probes `127.0.0.1:11434/api/tags`, passes `--local-ollama --database-url ... --shutdown-on-stdin` (omitting `--project-root` and `--env-file`), and opens `Database.for_settings`. `Start-UnifiedAssistant.ps1` passes `--unified-chat --env-file <root>\.env --project-root <root> --database-url ... --shutdown-on-stdin`, omits `NO_PROXY=*` in the PowerShell child env (relying on `ollama_trust_env=False` in Python), and uses `open_durable_live_ledger`.
- **Capability Decision:** **`ENABLE_LOCAL_INFERENCE=false` (DO NOT ENABLE)** — blocked by `LOCAL-NET-01` OS egress proof and `HW-01` decode/TTFT/CPU failures on both candidate models.
