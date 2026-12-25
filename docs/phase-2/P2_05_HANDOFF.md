# P2-05 handoff, dependency inventory, and Phase 2 closeout

Repository `AI-Assistant` · Branch `feature/P2` · Head `c52f8d7` · 2026-12-14

The owner accepted P2-04 and authorized P2-05 shared integration, security remediation, offline verification, dependency/environment inventory, and personal-laptop qualification runbook preparation. The company laptop remains strictly development-only (`ALLOW_DESKTOP_ACTIONS=false`, `ALLOW_LOCAL_VOICE=false`, `ENABLE_DESKTOP_IPC_PROBE=false`, zero real device/network/UI mutation). The personal laptop remains the sole runtime and final acceptance host. [Accepted ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md#p2-05-integration-and-native-boundary-status) · [Personal-laptop runbook](PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md) · [Phase 2 backlog](P2_IMPLEMENTATION_BACKLOG.md)

---

## 1. Implementation summary

- **Native execution & emergency-stop interlock remediation (`src/ai_assistant/desktop/interlock.py`).** Preserved `OfflineInterlock` for in-process synthetic tests and added `CrossProcessInterlock` (`LaunchGrant`, `begin_claim`, `commit_invoke_boundary`, `abort_or_revoke`, `execute_bounded`). Core `ExecutionGate.lock` is held only for bounded SQLite/grant state transitions and released before out-of-lock target rechecks and potentially blocking invocation so emergency stop never blocks on a hung UIA/Win32 peer. Stops ordered after `commit_invoke_boundary()` classify the attempt as `unknown_outcome`, escalate via bounded Job Object termination (unconfirmed cleanup raises `CleanupFailed` and quarantines `ExecutionGate.failed = True`), forbid automatic replay, and require independent verifier-only reconciliation.
- **Typed authenticated desktop IPC integration (`wire.py`, `protocol.py`, `__main__.py`, `supervisor.py`, `tools/desktop_fixture.py`).** Split closed base wire types into `src/ai_assistant/desktop/wire.py` (breaking module cycles cleanly), extended `protocol.py` with role-validated typed payloads (`fixture_enroll`/`fixture_enrolled`, `fixture_observe`/`fixture_observed`, `fixture_verify_contract`/`fixture_contract_verified`, `fixture_cancel`/`fixture_cancelled`, plus voice control frames) preserving the 64 KiB cap, directional HMAC-SHA-256, monotonic sequence check, duplicate-key denial, and strict JSON array-to-tuple checks in `target.py`. Wired `run_agent` (`__main__.py`), `DesktopSupervisor` (`open_session`, `enroll_fixture`, `observe_fixture`, `verify_fixture_contract`, `cancel_fixture`, active-attempt scoped admission, session lock recovery, and permanent quarantine on unconfirmed cleanup), and `IpcIndicatorBridge` (`desktop_fixture.py`) over mocked `WindowsIndicatorReader` while keeping real CLI `main()` probe-only and `native_mutation_enabled=False`.
- **Authenticated per-user voice audio bridge (`voice/contracts.py`, `voice/capture.py`, `voice/bridge.py`, `voice/service.py`, `api/app.py`, `config.py`).** Added `LocalAgentAudioHandler` and `AgentAudioBridge` over `DesktopSupervisor.open_session()`, keeping `WasapiCapture` PCM capture and `Whisper` stdin WAV recognition strictly inside the agent process so **zero raw audio bytes cross IPC or touch disk**. Generalized `WasapiCapture` (`stream_factory`) and `Voice` (`_transcription_slot`) to support `SyntheticVoice`, mocked native adapters (`WasapiCapture` + `Whisper` + `Sapi`), and `AgentAudioBridge`. Added `allow_local_voice: bool = False` in `Settings` (hard-denied if enabled before qualification). Preserved explicit push-to-talk, session-bound capture leases, adapter-confirmed recording indicator, `local_slot` serialization with Ollama, independent cancellation/stop-speaking scopes, zero cloud charges, and zero cloud speech/fallback.
- **Chromium startup exit diagnostic (`tests/integration/fixture_process.py`, `tests/integration/test_browser_chat.py`).** Extended `FixtureProcess` to accept a child-owned `Path` for `stdout`/`stderr` (closed immediately in parent after startup) and wired `chromium-stderr.log` reporting into `test_browser_chat.py` without disabling Chrome sandboxes or adding retry hacks.

---

## 2. Native execution security resolution status

- **Resolved in shared code:** Deterministic ordering before `commit_invoke_boundary()` provably prevents execution (`not_started`), out-of-lock target/session rechecks never block core emergency stop, post-invoke interrupts record `unknown_outcome` with mandatory bounded Job termination, unconfirmed cleanup quarantines runtime admission, and zero automatic replay occurs across restarts.
- **Remaining OS-level invariant limitation (ADR-0007 / ADR-0005):** Windows offers no kernel primitive to atomically fuse releasing a userspace lock with entering `IUIAutomationInvokePattern::Invoke()`. A thread descheduled immediately after `commit_invoke_boundary()` could enter UIA just as emergency stop commits, preventing a strict pre-invocation guarantee for uncooperative targets.
- **Status:** **Real native UIA mutation remains strictly disabled** (`ALLOW_DESKTOP_ACTIONS=false`, zero native invoke opcode in `protocol.py`, `native_mutation_enabled=False`). Before enabling real fixture mutation on the personal laptop, the owner must select either **Alternative A** (cooperative target token checked synchronously inside the Indicator Fixture button handler) or **Alternative B** (explicit ADR-0005/0007 amendment committing `STARTED`/`LAUNCHED` before releasing lock, escalating concurrent stops to Job kill + verifier-only reconciliation).

---

## 3. Desktop & voice integration & browser verification status

- **Desktop IPC:** Scoped fixture enrollment, observation (`WindowsIndicatorReader`), approval contract verification (`R3` scope & `expected="off"`), cancellation, session lock/disconnect recovery, and quarantine are all integrated and verified offline against mocked Win32/UIA interfaces.
- **Voice bridge:** Push-to-talk capture, adapter-confirmed recording status, bounded in-memory WAV -> `whisper-cli.exe` stdin, editable preview -> normal chat turn submission, isolated `Sapi` playback + independent `stop_speaking`, `local_slot` contention with Ollama, and quarantine on unconfirmed cleanup are all verified offline across `AgentAudioBridge` <-> `DesktopSupervisor` <-> `run_agent` <-> `LocalAgentAudioHandler`.
- **Browser (`4294930433` / `0xFFFF7001`):** Web/Chromium diagnostics identified `4294930433` (`-36863`) as Chromium Crashpad `kCrashExitCodeNoDump` triggered when headless Chrome helper startup hits host memory/EDR resource pressure (observed earlier at ~2.2 GiB free RAM with 16 Chrome processes during P2-04 concurrent runs). When executed cleanly with isolated stderr capture and no concurrent benchmark/pytest contention on this host, **all 38 real Chromium tests across `test_browser_chat.py`, `test_live_browser_chat.py`, and `test_local_ollama_chat.py` passed (`38 passed, 6 deselected in 170.69s`, exit 0)**, including `test_voice_synthetic_headless_browser_preview_confirm_and_spoken_reply` with `navigator.mediaDevices` disabled. No shared app or browser fixture defect exists; full personal-laptop Chromium acceptance remains Step 12 of the runbook.

---

## 4. Exact changed files (P2-05)

| Path | Change |
| --- | --- |
| [docs/07_TEST_STRATEGY.md](../07_TEST_STRATEGY.md) | Links P2-05 offline tests and personal-laptop runbook |
| [docs/08_ROADMAP_AND_GATES.md](../08_ROADMAP_AND_GATES.md) | Records P2-05 completion and open personal-laptop acceptance gates |
| [docs/adr/0007-windows-interactive-execution-and-local-voice.md](../adr/0007-windows-interactive-execution-and-local-voice.md) | Records P2-05 interlock boundary, Windows/UIA OS limitation, and Alternatives A & B |
| [docs/phase-2/P2_05_HANDOFF.md](P2_05_HANDOFF.md) | Consolidated P2-05 closeout, dependency/env inventory, and Git sync audit |
| [docs/phase-2/P2_IMPLEMENTATION_BACKLOG.md](P2_IMPLEMENTATION_BACKLOG.md) | Records P2-05 delivery and runbook links |
| [docs/phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md](PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md) | Consolidated 14-step personal-laptop setup & qualification runbook |
| [src/ai_assistant/api/app.py](../../src/ai_assistant/api/app.py) | Accepts offline-test-only `AgentAudioBridge` in disposable mock app |
| [src/ai_assistant/config.py](../../src/ai_assistant/config.py) | Adds default-disabled `allow_local_voice: bool = False` hard-deny guard |
| [src/ai_assistant/desktop/__main__.py](../../src/ai_assistant/desktop/__main__.py) | Agent dispatch loop for probe, read-only fixture ops, and audio handler |
| [src/ai_assistant/desktop/interlock.py](../../src/ai_assistant/desktop/interlock.py) | Adds `LaunchGrant` and `CrossProcessInterlock` two-phase stop ordering |
| [src/ai_assistant/desktop/protocol.py](../../src/ai_assistant/desktop/protocol.py) | Closed typed payloads for desktop fixture & voice control, role/payload checks |
| [src/ai_assistant/desktop/session.py](../../src/ai_assistant/desktop/session.py) | Acyclic import of `IPCError`/`WireModel` from `desktop/wire.py` |
| [src/ai_assistant/desktop/supervisor.py](../../src/ai_assistant/desktop/supervisor.py) | Reusable `open_session`, typed fixture RPCs, scoped attempt admission |
| [src/ai_assistant/desktop/target.py](../../src/ai_assistant/desktop/target.py) | Acyclic import + strict JSON array-to-tuple validators |
| [src/ai_assistant/desktop/wire.py](../../src/ai_assistant/desktop/wire.py) | Shared closed wire base (`IPCError`, `CleanupFailed`, `WireModel`, `decode`) |
| [src/ai_assistant/tools/desktop_fixture.py](../../src/ai_assistant/tools/desktop_fixture.py) | Adds `IpcIndicatorBridge` integrating supervisor, interlock, and verifier read |
| [src/ai_assistant/voice/bridge.py](../../src/ai_assistant/voice/bridge.py) | Adds `LocalAgentAudioHandler` and `AgentAudioBridge` (zero raw PCM on IPC/disk) |
| [src/ai_assistant/voice/capture.py](../../src/ai_assistant/voice/capture.py) | Adds injectable `AudioStream` protocol for offline WASAPI testing |
| [src/ai_assistant/voice/contracts.py](../../src/ai_assistant/voice/contracts.py) | Adds `VoiceAdapters` and `BridgedVoiceBackend` protocols |
| [src/ai_assistant/voice/service.py](../../src/ai_assistant/voice/service.py) | Supports `BridgedVoiceBackend`, shared `_transcription_slot`, quarantine state |
| [tests/integration/fixture_process.py](../../tests/integration/fixture_process.py) | Optional file-backed `stdout`/`stderr` capture closed in parent after spawn |
| [tests/integration/test_browser_chat.py](../../tests/integration/test_browser_chat.py) | Captures bounded Chromium stderr diagnostic on early exit |
| [tests/integration/test_p2_integration.py](../../tests/integration/test_p2_integration.py) | 19 offline concurrency, desktop IPC bridge, WASAPI, and voice bridge tests |
| [tests/unit/test_config.py](../../tests/unit/test_config.py) | Verifies default-disabled `allow_local_voice` and hard-deny override check |

Unchanged: `pyproject.toml`, `uv.lock`, `.env`, SQLite databases, scripts, and committed Phase 1/Phase 2 baselines.

---

## 5. Final dependency, provisioning, and configuration inventory

### Proposed `pyproject.toml` and `uv.lock` changes (for owner approval — NOT applied)

Existing `pyproject.toml` and `uv.lock` (`92` base packages) were left untouched on the company laptop. After explicit owner authorization on the personal laptop (Runbook Step 6), apply the following optional dependency additions and regenerate `uv.lock`:

```diff
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -16,6 +16,13 @@ dependencies = [
 ]
 
+[project.optional-dependencies]
+desktop-uia = [
+  "comtypes>=1.5.0,<1.6; sys_platform == 'win32'",
+]
+voice-win = [
+  "comtypes>=1.5.0,<1.6; sys_platform == 'win32'",
+]
+
 [dependency-groups]
 dev = [
```

- **Package:** `comtypes 1.5.0` (MIT, pure-Python Windows COM bindings; no external runtime dependencies beyond Python stdlib). Serves both Microsoft UIA (`IUIAutomation`, pre-generated via `comtypes.client.GetModule('UIAutomationCore.dll')` on a dedicated COM MTA worker) and local SAPI (`SAPI.SpVoice` / `SAPI.SpObjectToken`).
- **WASAPI capture:** Uses Python stdlib `ctypes` COM vtable bindings in `src/ai_assistant/voice/capture.py` (`MMDeviceEnumerator`, `IAudioClient`, `IAudioCaptureClient`, 16 kHz mono 16-bit shared-mode PCM, zero third-party PyAudio/sounddevice dependency required).
- **Local STT & voices (external non-PyPI artifacts — owner-provisioned offline on personal laptop):**
  - `whisper.cpp v1.8.4` CPU Windows release (`whisper-cli.exe` + release DLLs), fixed args `-m <model> -f - -l en -t 2 -ng -nt -np`, binary stdin WAV, verified by SHA-256 and `<= 64 MiB`.
  - Whisper English models `ggml-tiny.en.bin` (~75 MiB) and `ggml-base.en.bin` (~142 MiB), pinned by exact SHA-256 (`<= 256 MiB`).
  - Installed local Windows SAPI voice & output tokens strictly matching `HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\...` and `AudioOutput\...`.

### Configuration, feature flags, environment variables, and artifact paths

| Setting / Env Var | Classification | Current Secure Default | Allowed Post-Qualification / Notes |
| --- | --- | --- | --- |
| `LOCAL_API_TOKEN` | **Mandatory** | Must be set (>= 32-byte unpadded base64url) | Same; stored only in owner-protected `.env` |
| `APP_ENV` | **Mandatory** | `"local"` | `"local"` (prod/personal), `"test"`, `"ci"` |
| `APP_HOST` / `APP_PORT` | Optional (locked) | `"127.0.0.1"` / `8000` | Loopback only |
| `DATABASE_URL` | Optional (bounded) | `"sqlite:///./data/assistant.db"` | Must remain inside `DATA_ROOT` (`D:/AI-Assistant/data`) except in `test` |
| `ALLOWLISTED_WORKSPACE_ROOT` / `ISOLATED_TEST_REPOSITORY` | Mandatory boundary | `D:\AI-Assistant\workspace` / `...\demo-project` | Canonical root invariant |
| `MONTHLY_BUDGET_USD` | Mandatory ceiling | `30` (USD 27 op ceiling + USD 3 reserve) | Locked at `30` |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` | Optional (inert by default) | `None` | Active only with `ENABLE_LIVE_PROVIDERS` or `ENABLE_LIVE_CHAT` |
| `DEFAULT_MODEL_PROVIDER` / `DEFAULT_MODEL_NAME` | Optional | `""` | `"mock"`, `"ollama"`, `"openai"`, `"gemini"` matching profile |
| `ENABLE_LOCAL_INFERENCE` / `LOCAL_PROFILE` | Feature flag (default off) | `false` / `None` | `true` only after `LOCAL-NET-01/02` + `HW-01 PASS` |
| `ENABLE_LIVE_PROVIDERS` / `CLOUD_TEST_PROFILE` | Feature flag (default off) | `false` / `None` | Test/qualification harness only |
| `ENABLE_LIVE_CHAT` / `ENABLE_UNIFIED_CHAT` | Feature flag (default off) | `false` / `false` | Requires durable SQLite ledger + valid API keys |
| `ALLOW_CLOUD_FALLBACK` | Hard-deny safety flag | `false` | Must remain `false` |
| `OLLAMA_ENDPOINT` / `OLLAMA_FOLLOW_REDIRECTS` / `OLLAMA_TRUST_ENV` | Local boundary | `"http://127.0.0.1:11434/v1"` / `false` / `false` | Hard-locked loopback, zero proxy/redirects |
| `ENABLE_DESKTOP_IPC_PROBE` | Test-only flag | `false` | Disposable `:memory:` offline test app only |
| `ALLOW_DESKTOP_ACTIONS` | Hard-deny safety flag | `false` | Remains `false` pending personal-laptop UIA stop proof |
| `ALLOW_LOCAL_VOICE` | Hard-deny safety flag | `false` | Remains `false` pending `VOICE-02` & artifact enrollment |
| `ALLOW_BROWSER_AUTOMATION` | Hard-deny safety flag (Phase 3) | `false` | Reserved; stays `false` |
| **Artifact:** Whisper root (`whisper-cli.exe`, `ggml-*.en.bin`) | **Proposed enrollment path** | None configured in `Settings` yet | Enrolled path + SHA-256 required before activating native `WhisperArtifacts` |
| **Artifact:** WASAPI mic endpoint ID & SAPI HKLM tokens | **Proposed enrollment config** | None configured in `Settings` yet | Exact local device/voice tokens enrolled post `VOICE-02` |

---

## 6. Offline regression and verification results

All checks below ran after final code and runbook edits (note: Chrome E2E suite `task-863` ran immediately after the `fixture_process.py` and `test_browser_chat.py` edits; no browser/app code changed afterward).

| Check | Exact Command / Scope | Result |
| --- | --- | --- |
| Full offline pytest suite (`P104_RUN_BROWSER_FIXTURE=0`) | `& .\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function` | **520 passed, 1 host-blocked failure, 59 skipped** in 123.60 s (Exit 1 due to `test_local_net_01_windows_lpac_denies_sinks_reachable_by_control_process` missing `C:\Program Files\Git\mingw64\bin\git.exe` on this company laptop where Git is installed per-user) |
| P2-05 new integration suite | `tests/integration/test_p2_integration.py` (included in full run) | **19 passed** in 5.73 s (Exit 0) |
| Real Chromium E2E (`P104_RUN_BROWSER_FIXTURE=1`) | `tests/integration/test_browser_chat.py`, `test_live_browser_chat.py`, `test_local_ollama_chat.py` (`-k "browser or chromium or voice_synthetic"`) | **38 passed, 6 deselected** in 170.69 s (Exit 0) |
| JavaScript unit tests | `node --test tests/unit/voice_browser.test.cjs` | **3 passed, 0 failed** in 275.9 ms (Exit 0) |
| JavaScript syntax | `node --check src/ai_assistant/api/web/chat.js` | Exit 0 |
| Ruff lint & formatting | `.venv/Scripts/ruff.exe check --no-cache src tests` & `format --check` | All checks passed; **105 files already formatted** (Exit 0) |
| Strict mypy (src + 6 test files) | `mypy --cache-dir <tmp>` and `--follow-imports=silent` on P2 & config tests | **0 errors in 75 source files; 0 errors in 6 test files** (Exit 0) |
| Offline lockfile check | `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` | **92 packages resolved** in 2 ms (Exit 0) |

**Breakdown of the 59 skipped + 1 blocked tests in `P104_RUN_BROWSER_FIXTURE=0` run:**
- `7` skipped: opt-in Chromium tests (`P104_RUN_BROWSER_FIXTURE=1`, all verified in the dedicated 38-test Chromium run).
- `27` skipped: opt-in Windows loopback live-chat / launcher tests (`tests/integration/test_live_browser_chat.py` & `test_local_launcher.py`).
- `20` skipped + `1` failed (`FileNotFoundError`): company host lacks `C:\Program Files\Git\mingw64\bin\git.exe` (`test_real_git_broker.py`, `test_windows_lpac.py`, `test_local_network_isolation.py`).
- `5` skipped: Windows `SeCreateSymbolicLinkPrivilege` (`WinError 1314`) disabled on standard company user token (`test_windows_tool_paths.py`).
- Excluded/not run (by policy): paid cloud live qualification (`tests/provider/test_live_provider_integration.py`), real Win32 UIA window/invocation, real WASAPI mic / whisper.cpp / SAPI audio, and hardware benchmarks.

---

## 7. Git synchronization audit

- **Current repository state:** Branch `feature/P2`, clean `HEAD` at `c52f8d7` (*Implement the Phase 02:04*), **0 staged files**, **24 uncommitted working-tree paths** (18 modified, 3 new files prior to this handoff doc -> 24 total including `P2_05_HANDOFF.md`).
- **Clean shared Phase 2 candidates (ready to transfer after owner review):** All `src/ai_assistant/**`, `tests/**`, `scripts/**`, `docs/adr/0007-*`, `docs/07_TEST_STRATEGY.md`, `docs/08_ROADMAP_AND_GATES.md`, and `docs/phase-2/{PHASE_1_TRANSITION_AND_PHASE_2_PLAN,WINDOWS_ADAPTER_EVALUATION,P2_IMPLEMENTATION_BACKLOG,P2_02_HANDOFF,P2_03_HANDOFF,P2_04_HANDOFF,VOICE_02_ACCEPTANCE,PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK,P2_05_HANDOFF}.md`.
- **Sensitive / host-specific artifacts already present in branch ancestor history (MUST BE HANDLED CAREFULLY):**
  - `03acfbb`: `docs/reports/hw01-1.5b-company-laptop-2026-12-14.json`, `docs/reports/hw01-3b-company-laptop-2026-12-14.json`, `docs/reports/p1-08-company-laptop-ollama-qualification-2026-12-14.md` (company hostname/paths/device specs).
  - `627e7b6`: `docs/reports/p1-07-office-verification-2026-12-10.md` (company-host verification report).
  - `9d8c7fb`, `8d53bd1`, `d718507`, `e58c9a6`: personal-laptop raw HW-01 JSONs and Phase 1 qualification reports.
  - `.env` and `data/` were **never committed** (verified via `git log --all`).
- **Recommendation:** Because excluding `docs/reports/` from a new commit does **not** remove `03acfbb` or `627e7b6` from history, transfer either: **(a)** a clean reviewed patch/archive of `src/`, `tests/`, `scripts/`, `README.md`, `pyproject.toml`, `uv.lock`, and non-report `docs/` onto an approved clean base on the personal laptop, OR **(b)** keep an owner-authorized sanitized branch rewrite prior to pushing to any shared remote.

---

## 8. Remaining defects vs host-specific qualification, and closeout verdict

- **Engineering defects remaining in shared code:** None identified in offline P2-02–P2-05 scope; the architectural Windows UIA claim-to-invoke race is explicitly bounded and documented under `CrossProcessInterlock` with real native mutation disabled until owner sign-off on Alternative A vs Alternative B.
- **Host-specific / personal-laptop qualification items remaining open:**
  1. Phase 1 personal-laptop carry-forwards: `LOCAL-NET-01/02` actual Ollama runtime isolation, `HW-01` scored run with corrected collector, cloud billing reconciliation, and Git/`SeCreateSymbolicLinkPrivilege` verification.
  2. Optional package approval & installation (`comtypes 1.5.0` + `UIAutomationCore.dll` MTA wrapper compatibility on Python 3.12/3.13).
  3. Live Windows IPC / `WindowsJob` / `WindowsIndicatorReader` verification against `AIAssistant.P2.Indicator.v1`.
  4. Owner decision on Alternative A vs Alternative B and real native UIA stop proof prior to enabling `fixture.set_indicator_on`.
  5. Offline `whisper.cpp v1.8.4` + `tiny.en`/`base.en` SHA-256 provisioning, `VOICE-02` microphone/STT/SAPI measurement matrix, and final personal-laptop Chromium & capability enablement sign-off.
- **Phase 2 Development Closeout Verdict:** **READY FOR PERSONAL-LAPTOP ACCEPTANCE (Offline Development & Integration Complete; Runtime Restricted Capabilities Default-Disabled).**
