# AI-Assistant — Final Project Release Readiness Report

**Date:** 2026-12-15  
**Repository:** `D:\AI-Assistant` (branch `feature/P2`)  
**Target Host:** Owner personal Windows 11 laptop  
**Phase 1 Acceptance Verdict:** **`FAIL / BLOCKED`** *(Not accepted)*  
**Phase 2 Personal-Laptop Acceptance Verdict:** **`BLOCKED`** *(Offline & read-only controls verified; live desktop & local voice blocked)*  
**Production Release Verdict:** **`NOT READY — KEEP ALL RESTRICTED CAPABILITIES DISABLED`**

---

## 1. Completed Requirements (`PASS`)

- **Clean Baseline & Config Integrity:** `.env` (owner-only NTFS ACLs, `read_trusted_dotenv`, `load_live_chat_settings`), `data/assistant.db*`, and the owner's active `Start-OllamaAssistant.ps1` listener (`127.0.0.1:8000`, `200 {"status":"ok"}`) were verified and preserved untouched.
- **Strict Complete Integrated Regression (`0` Skips):** `580 passed, 0 failed, 0 skipped` in `245.12 s` (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`), covering unit, security, Git broker, Windows LPAC, NTFS symlinks, PS 5.1 & PS 7.7.1 launchers, Real Chromium E2E (CSP/XSS, pairing, session expiry, local/cloud/Ollama chat, synthetic PTT/preview/confirm/spoken-reply with `navigator.mediaDevices` disabled), desktop IPC/execution mocks, voice bridge, and billing reconciliation.
- **Static & Lock Verification:** `ruff check` (`0`), `ruff format --check` (`105` files), `mypy` (`0` errors across `75` source files), `node --check` (`0`), `node --test` (`3/3`), `uv --no-cache lock --check --offline` (`93` packages, exit `0`), `git diff --check` (`0`).
- **Windows Dependency Qualification:** `comtypes 1.5.0` added via `desktop-uia` / `voice-win` extras (`sys_platform == 'win32'`) and verified on both Python `3.12.16` and `3.13.18` with COM MTA `UIAutomationClient`, `ComtypesControls`, and `SAPI.SpVoice`.
- **Ollama Integrity & `LOCAL-NET-02`:** Valid Authenticode `ollama.exe v0.40.22` (`127.0.0.1:11434` only, `OLLAMA_NO_CLOUD=1`, zero proxies), verified GGUF blob SHA-256 digests for `1.5b` and `3b`, diagnostic loopback chat (`'OK'`, clean unload), and 40 `LOCAL-NET-02` isolation tests passed.
- **Live Indicator Fixture (Read-Only) & Audio Enumeration:** Live `WindowsIndicatorReader` on `AIAssistant.P2.Indicator.v1` verified `"off"`, rejected a live lookalike instance and stale HWND, and cleaned up `WindowsJob`s in `0.0 s`. `whisper.cpp v1.8.4` binaries & English models verified by SHA-256; WASAPI `eCapture` init+close and SAPI token validation passed.

---

## 2. Failed Requirements (`FAIL`)

1. **`HW-01` Hardware Performance (`qwen2.5:1.5b-instruct-q4_K_M` & `qwen2.5:3b-instruct-q4_K_M`):**
   - `1.5b` failed `ttft_cold_p95_conversation_short` (`1.4069 s > 1.2 s`), `min_decode_tokens_per_sec` (`7.8595 < 9.0 tok/s`), `max_cpu_percent` (`100.0% > 92.0%`), and `foreground_slowdown_ratio` (`1.362 > 1.35`).
   - `3b` failed `ttft_cold_p95_conversation_short` (`2.9512 s > 1.5 s`), `ttft_cold_p95_conversation_long_context` (`19.4961 s > 14.0 s`), `ttft_warm_p95_conversation_short` (`0.438 s > 0.4 s`), `min_decode_tokens_per_sec` (`3.7676 < 6.5 tok/s`), and `max_cpu_percent` (`100.0% > 92.0%`).
2. **Live Authenticated Named-Pipe IPC (`DesktopSupervisor.probe()` / `WindowsAgentEndpoint.open()`):** Timed out (`TimeoutError`) at `WindowsPipe.connect()` (`IO_SECONDS = 2.0`) while child `python -I -B -m ai_assistant.desktop` needed `2.76–3.82 s` to import.
3. **Unmodified `Whisper.transcribe()` on `whisper.cpp v1.8.4`:** Raised `VoiceError("No speech recognized.")` on real speech PCM because `src/ai_assistant/voice/whisper.py:65` omits `-of` alongside `-f -`.
4. **Synthetic `VOICE-02` Threshold Misses (Diagnostic `-of unused`):** `ggml-tiny.en.bin` scored `16.25%` normalized WER (`> 15%` quiet limit; partly ITN formatting); `ggml-base.en.bin` hit `790.97 MiB` peak private bytes (`> 768 MiB` proposed child limit).
5. **Cross-Drive Portability:** `config.py:39,245-247` and `hw_benchmark.py:352` hardcode drive `D:`; `Start-OllamaAssistant.ps1` lacks `--project-root`.

---

## 3. Blocked & Unverified Requirements (`BLOCKED` / `NOT VERIFIED`)

- **`LOCAL-NET-01` (`BLOCKED`):** No Windows Firewall outbound rule or AppContainer isolation protects live `ollama.exe` or `whisper-cli.exe` (non-admin session; 0 rules found; no live packet-capture proof).
- **Cloud Billing Reconciliation (`NOT VERIFIED`):** Authoritative OpenAI and Google `2026-12` CSV/JSON billing exports are absent locally.
- **ADR-0007 Native UIA Mutation (`BLOCKED`):** Owner has not chosen **Alternative A** vs **Alternative B**, and real `Invoke()` barrier tests have not run.
- **Live Human/Physical `VOICE-02` (`BLOCKED`):** Quiet + room-noise human mic corpus, physical device unplugging, desktop lock (`Win+L`), browser disconnect during real capture/playback, and human SAPI intelligibility (`>= 18/20`) remain unexecuted.
- **Fresh `LIVE-01..03` Paid Cloud Requests (`NOT VERIFIED` / Intentionally Skipped):** Zero paid requests were sent during this run.

---

## 4. Host-Specific Limitations

- Intel Core i5-8365U (4C/8T @ 1.60 GHz, CPU-only inference/STT) saturates at `100%` CPU during Ollama inference and spends `2.76–3.82 s` importing `pydantic` under `-I -B`.
- `HW-01` runs executed on battery (`on_ac_power: False`, `~3.7–4.0 GiB` free RAM); total RAM (`15.81 GiB`) leaves `~3.0–4.0 GiB` free under normal desktop load, requiring sequential execution of Chromium E2E and heavy benchmarks.
- Standard non-admin user session cannot configure host Windows Firewall rules without separate elevation.

---

## 5. Remaining Engineering Defects

1. **`src/ai_assistant/desktop/ipc.py:117,159` (`IO_SECONDS = 2.0`):** Startup `ConnectNamedPipe` timeout is shorter than Python `-I -B` child import latency on this CPU.
2. **`src/ai_assistant/voice/whisper.py:65`:** Missing `-of` flag (e.g., `-of unused`) causes `whisper-cli.exe v1.8.4` to suppress stdout when `-f -` is passed.
3. **`src/ai_assistant/config.py:39,245-247` & `src/ai_assistant/llm/hw_benchmark.py:352`:** Hardcoded `D:/AI-Assistant` and `D:\` paths break non-`D:` checkouts; `Start-OllamaAssistant.ps1` omits `--project-root`.
4. **`.env` mismatch (minor):** `.env` has `DEFAULT_MODEL_PROVIDER=google` and `DEFAULT_MODEL_NAME=gemini-3.1-flash-lite` instead of `"gemini"` / `""` (masked by `load_live_chat_settings`).
5. **`Settings` enrollment gap:** Whisper artifact paths/SHA-256 and WASAPI/SAPI device tokens are not yet configurable in `Settings` (`config.py`).
6. **Git branch ancestor history (`P2_05_HANDOFF.md` §7):** Ancestor commits (`03acfbb`, `627e7b6`, etc.) still contain company-laptop and raw HW-01 report files; sanitize before pushing to any shared remote.

---

## 6. Security Risks

- **Unsigned external binaries:** `whisper-cli.exe` and `v1.8.4` DLLs are `NotSigned` upstream and rely strictly on SHA-256 validation (`WhisperArtifacts.validate()`).
- **Unisolated OS egress for native inference/STT binaries:** Without Windows Firewall / AppContainer outbound blocks (`LOCAL-NET-01`), `ollama.exe` and `whisper-cli.exe` rely on env/flag hygiene (`OLLAMA_NO_CLOUD=1`, `NO_PROXY=*`) rather than OS egress enforcement.
- **Unresolved UIA claim-to-invoke race:** Mitigated today solely because `native_mutation_enabled=False` and `ALLOW_DESKTOP_ACTIONS=false`.

---

## 7. Actual Test Evidence Summary

| Suite / Check | Result |
| --- | --- |
| Strict `pytest` (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`) | **`580 passed, 0 failed, 0 skipped`** (`245.12 s`) |
| Ruff check / Ruff format / Strict Mypy | **Exit `0`** (`105` files formatted; `75` source files `0` errors) |
| Node JS (`voice_browser.test.cjs` / `chat.js`) / `uv lock --check` / `git diff --check` | **`3/3` passed / Exit `0` / `93` packages (`0`) / Exit `0`** |
| Live COM MTA (`3.12` & `3.13`) / Live Indicator Fixture (read-only) | **`PASS`** (`lookalike_rejected=True`, `stale_hwnd_rejected=True`, `0.0 s` cleanup) |
| Live `DesktopSupervisor.probe()` / Unmodified `Whisper.transcribe()` | **`FAIL`** (`TimeoutError` at `2.0 s` / `VoiceError: No speech recognized.`) |
| `HW-01` (`1.5b` / `3b`, `175` runs each) | **`BLOCKED` / `hardware_status: FAIL`** |
| Synthetic `VOICE-02` (`tiny.en` / `base.en`, `-of unused`) | `16.25%` WER, `682.62 MiB` / `13.12%` WER, `790.97 MiB`; `0` temp files |

---

## 8. Dependency & Artifact Inventory

- **Git-tracked dependency changes (unstaged):** [.gitignore](file:///D:/AI-Assistant/.gitignore), [pyproject.toml](file:///D:/AI-Assistant/pyproject.toml), [uv.lock](file:///D:/AI-Assistant/uv.lock) (`93` packages including `comtypes==1.5.0`, PyPI wheel SHA-256 `c648ed3b243b1eb3b7cb893a873d1b35104ca1c8922061f4b1efafeb255bacb5`).
- **Local `whisper.cpp v1.8.4` (`D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\`, untracked):** `whisper-cli.exe` (`d4c598cf...cf64`), `whisper.dll` (`ce195879...6e87`), `ggml.dll` (`9f2b124c...bfa0`), `ggml-base.dll` (`138a2b1a...6f9d`), `ggml-cpu.dll` (`9a74d977...9bcb`), `SDL2.dll` (`de23db16...d677`), `ggml-tiny.en.bin` (`921e4cf8...0b1f`), `ggml-base.en.bin` (`a03779c8...d002`).
- **Local Ollama models (`C:\Users\Ahmad\.ollama\models\blobs\`):** `qwen2.5:1.5b-instruct-q4_K_M` (`183715c4...a5b4`), `qwen2.5:3b-instruct-q4_K_M` (`5ee4f07c...caa6`).

---

## 9. Budget Status (`data/assistant.db`, `2026-12`)

- **Monthly Budget / Operational Ceiling / Safety Reserve:** `$30.00` / `$27.00` / `$3.00` (`3,000,000` micro-USD untouched).
- **Settled / Active Holds / Available:** `$0.000439` (`439` micro-USD: OpenAI `108`, Gemini `331`) / `$0` / `$26.999561`.
- **Reconciliation Status:** `NOT VERIFIED` pending OpenAI and Google billing exports.

---

## 10. Independent Capability Enablement Decisions

| Capability | Env Flag | Current State | Decision & Basis |
| --- | --- | --- | --- |
| **1. Local Ollama Inference** | `ENABLE_LOCAL_INFERENCE` | `false` | **DO NOT ENABLE** — `LOCAL-NET-01` OS egress `BLOCKED`; `HW-01` `FAIL` for both `1.5b` and `3b`. |
| **2. Live OpenAI / Gemini Chat** | `ENABLE_LIVE_CHAT` | `false` | **HOLD / DO NOT ENABLE** — `.env` keys + offline/Chromium controls pass, but `2026-12` billing reconciliation is `NOT VERIFIED` (`Start-LiveAssistant.ps1` / `Start-UnifiedAssistant.ps1` require per-session opt-in and reconciled ledger). |
| **3. Desktop UIA Fixture Execution** | `ALLOW_DESKTOP_ACTIONS` | `false` | **DO NOT ENABLE** — Live `WindowsPipe.connect()` `FAIL`; ADR-0007 Alternative A vs B owner decision and real UIA stop barrier proof `BLOCKED`. |
| **4. Local Push-to-Talk Voice** | `ALLOW_LOCAL_VOICE` | `false` | **DO NOT ENABLE** — `Whisper.transcribe()` `FAIL` on `v1.8.4`; IPC `FAIL`; OS egress + human/device `VOICE-02` matrix `BLOCKED`. |
| **Cloud Fallback / IPC Probe** | `ALLOW_CLOUD_FALLBACK` / `ENABLE_DESKTOP_IPC_PROBE` | `false` / `false` | **PERMANENTLY `false`** in production. |

---

## 11. Final Owner Approval Requirements (Exact Next Actions)

1. **Approve bug fixes for the 3 discovered defects:** (a) bounded startup connect timeout in `WindowsPipe.connect()`, (b) `-of` flag fix in `voice/whisper.py`, and (c) removing hardcoded `D:` drive paths.
2. **Authorize OS firewall egress rules (`LOCAL-NET-01`):** Elevated firewall/AppContainer block for `ollama.exe` and `whisper-cli.exe` + packet verification.
3. **Decide `HW-01` path:** Re-run on AC power (`>= 4 GiB` free RAM) after `LOCAL-NET-01` and either approve recalibrated i5-8365U thresholds or select a different model/host.
4. **Provide `2026-12` OpenAI & Gemini billing exports:** Run `ai_assistant.llm.reconciliation` to verify the `$0.000439` ledger before enabling `ENABLE_LIVE_CHAT`.
5. **Select ADR-0007 Alternative A or B:** Sign off on one option and authorize real UIA barrier tests against the Indicator Fixture.
6. **Authorize live human/device `VOICE-02` run:** After defects (1a)/(1b) and firewall rules are fixed, run the live quiet/room-noise mic, device-unplug, lock, and SAPI intelligibility tests.
