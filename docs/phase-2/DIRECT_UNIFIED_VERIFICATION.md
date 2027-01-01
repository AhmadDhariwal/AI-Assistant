# Phase 2 direct and Unified verification, 17 December 2026

The baseline is feature/P2 at 7ee30f5. The three reported speech changes in
scripts/build_whisper_lpac.py, src/ai_assistant/voice/whisper.py and
src/ai_assistant/voice/qualification.py were committed there. The starting index
contained api/listener.py, llm/direct.py, llm/direct_eval.py and
tests/unit/test_direct_eval.py. There were no unstaged or untracked changes.
Keep both layers of listener.py and direct.py when synchronizing. Review the
complete working tree against HEAD and include the new scripts, tests and this
runbook. Exclude vendor, data, credentials, reports and build outputs.

## Setup and run

Use a reviewed Windows x64 checkout and an approved existing uv installation.
Run from the checkout. Only use the sync command on a new host with approval and
cached build dependencies. Leave an existing environment intact.

~~~powershell
uv sync --locked --offline --extra desktop-uia --extra voice-win
.\.venv\Scripts\python.exe scripts/provision_runtime.py
~~~

Verification hashes all five existing inventories in the standard per-user model
store. No daemon, model pull, package download, elevation or policy install occurs.
After separate IT approval, a missing runtime file can be restored from a
read-only, independently reviewed offline kit mirroring vendor. Set $kit to its
absolute path. The command refuses an existing mismatched file.

~~~powershell
.\.venv\Scripts\python.exe scripts/provision_runtime.py --approved-kit $kit
~~~

The digest inventory is PINS in scripts/provision_runtime.py for DirectWorker,
native SapiHostNative, static whisper-cli, ggml-tiny.en and ggml-base.en. The
exact GGUF tags and hashes are in DIRECT_EVAL_PROFILE_KEYS and their entries in
src/ai_assistant/llm/profiles.py. Local build digests are reproducibility checks
only. They grant no production trust. Do not fetch alternate builds to satisfy a
mismatch. Obtain independent approval of official source and kit provenance on
each host. Distinguishing the three workflows:

1. **Verify-only (existing host inventory):** `.\.venv\Scripts\python.exe scripts/provision_runtime.py`
2. **Offline kit restore (missing files only, fails on hash mismatch):** `.\.venv\Scripts\python.exe scripts/provision_runtime.py --approved-kit $kit`
3. **Portable source rebuild (requires existing portable LLVM-MinGW / CMake / Ninja and reviewed upstream sources under `vendor/`):**

~~~powershell
.\.venv\Scripts\python.exe scripts/build_direct_worker.py --source vendor/llama.cpp-b6000 --toolchain llvm-mingw
.\.venv\Scripts\python.exe scripts/build_whisper_lpac.py --source vendor/whisper.cpp-v1.8.4-src
.\.venv\Scripts\python.exe scripts/build_sapi_host_native.py
.\.venv\Scripts\python.exe scripts/build_policy_verifier.py
~~~

Run one launcher at a time. Type stop before changing modes. Direct uses controlled
evaluation. Unified -Offline never reads a cloud file. Standard Unified uses the
trusted .env and supports direct evaluation even when ENABLE_LIVE_CHAT=false.
Start-LocalAssistant is Mock. Start-LiveAssistant is Cloud. Only enable cloud with
owner authorization. OpenAI and Gemini require explicit choice and per-turn consent,
privacy checks and a reservation on the same durable ledger. The cap is USD 30,
with USD 27 operational and USD 3 reserved. There is no automatic fallback.

~~~powershell
.\scripts\Start-DirectAssistant.ps1
.\scripts\Start-UnifiedAssistant.ps1 -Offline
.\scripts\Start-UnifiedAssistant.ps1
.\scripts\Start-LocalAssistant.ps1
.\scripts\Start-LiveAssistant.ps1
~~~

## Reproduce the checks

~~~powershell
.\.venv\Scripts\python.exe -m pytest -qs tests/integration/smoke_unified_local.py tests/integration/smoke_whisper_local.py --tb=short
.\.venv\Scripts\python.exe -m pytest -q tests/unit tests/integration --tb=short
node --test tests/unit/voice_browser.test.cjs
.\.venv\Scripts\ruff.exe check src tests scripts/provision_runtime.py
.\.venv\Scripts\python.exe -m mypy
git diff --check
git diff --cached --check
~~~

The opt-in smoke files are outside default discovery. The final real run passed
three checks in 58.28 seconds. In the authenticated app Qwen3 0.6B streamed 15
chunks, Qwen2.5 1.5B streamed 22 in the same conversation and both answers matched
the UTF-8 stored messages. A third turn stopped after worker readiness. Windows
process handles confirmed exit for all three. The PowerShell -Offline launcher
served five profiles, delivered 17 SSE events and saved a Qwen3 response. The
static LPAC Whisper tiny.en run recognized the bundled jfk.wav speech in 1687 ms
and the second task cancelled. This is prerecorded speech. No physical microphone,
speaker or desktop effect was exercised. Routine provider tests use fakes.

## Admission and remaining work

* Direct production verifier implemented independently of legacy Ollama WFP gates:
  `native/policy-verifier` implements `direct_isolation` (`InspectLpacWorker`,
  GGUF chat-template SHA-256 verification, AppContainer Token Class 29/30/31 + live
  `AccessCheck` denying `ALL APPLICATION PACKAGES`, `ProcessChildProcessPolicy`,
  Job membership, handle bound, zero sockets, and per-launch digest binding
  `{manifest}/{pid}/{sid}/{chat}/{generation}`). Production commissioning still
  requires administrator-owned ACL enrollment in `%ProgramData%` (`DirectQ25`,
  signed CMS decision) and formal host acceptance (HW-01, LOCAL-NET-01/02). Do
  not install legacy WFP.
* Native C++ SAPI host & LPAC boundary investigation: `vendor/sapi-host-native/SapiHostNative.exe`
  builds cleanly without a `.NET` runtime or embedded manifest, passes `synth_pcm`
  synthesis inside `WindowsJob(..., restrict_children=True)` (`JOB_OBJECT_LIMIT_ACTIVE_PROCESS=1`),
  and produces 16 kHz PCM verified end-to-end by LPAC Whisper. Inside zero-capability
  `WindowsLpac()`, `SapiHostNative.exe` fails at `CoInitializeEx(COINIT_MULTITHREADED)`
  with `ERR_COINIT_0x80070005` (`E_ACCESSDENIED`), and SAPI activation loads 61 DLLs
  (`sapi.dll`, `sapi_onecore.dll`, `msttsengine_onecore.dll`, `mmdevapi.dll`,
  `audioses.dll`, RPC/COM). Recommended owner architecture for playback: synthesize
  bounded PCM inside an isolated synthesis boundary (`synth_pcm`) and transfer only
  validated `PCM` frames over authenticated IPC for playback by the interactive user
  agent, keeping microphone input (`input_enabled`) independently available even when
  playback is disabled or unenrolled.
* Authenticated desktop fixture execution: `AuthorizedNativeFixtureBridge` +
  `FixturePermitChannel` + `FixturePermitGate` deliver MAC-signed, single-use
  permits over a DACL-protected logon-SID named pipe bound strictly to the
  repository disposable `Indicator Fixture` (`pid`, `created`, `hwnd`, `instance`,
  `stop_generation`, `expires_at_ns`), with atomic mutex-protected mutation and
  cross-process `SendMessageTimeoutW(WM_GETTEXT)` verification (`unknown_outcome`
  without automatic replay on post-claim stop/disconnect). General third-party
  UIA mutation remains disabled (`IpcIndicatorBridge.native_mutation_enabled=False`).
* Shortlisted local model evaluation (frozen 10-case comparison under real LPAC):
  Adding `FLAG_REPEAT_PENALTY = 4` (1.15f penalty over 64 tokens) on `DW1B`
  eliminated 256-token infinite repetition loops on `qwen3:0.6b-q4_K_M` (`24.83 tok/s`
  mean, `777.31 MiB` peak RSS) and shortened runaway answers on `qwen2.5:1.5b-instruct-q4_K_M`
  (`13.05 tok/s` mean, `1059.08 MiB` peak RSS). Strict 10-case scoring remained
  `6/10` on both models (both failed `ambiguous-location`, `claude-opus-5` factual
  hallucination/misattribution, `extract-order` markdown-fenced/malformed JSON, and
  `urdu-format` coherence/language compliance). Existing HW-01 thresholds are
  preserved unweakened. Proposed **Restricted Local Conversation Profile** for
  separate owner approval: permit bounded offline use for short English Q&A,
  provided-text summarization, private-data refusal, and brief multi-turn context
  with explicit UI disclosure ("Offline Restricted Profile — unsuitable for unverified
  recent facts, strict JSON, or Urdu script") and zero tools or cloud fallback.

## Synchronization selection

Review the following 31 paths together against
7ee30f549e6d4cfce05e3ace7aaab8532390fc34. This includes all four starting
index paths and five new files. Nothing was staged by the verification work.

~~~text
docs/adr/0006-proposed-native-ollama-transport.md
docs/adr/0008-proposed-wfp-runtime-boundary.md
docs/phase-2/DIRECT_UNIFIED_VERIFICATION.md
native/policy-verifier/Qualification.cs
scripts/provision_runtime.py
scripts/Start-UnifiedAssistant.ps1
src/ai_assistant/api/__main__.py
src/ai_assistant/api/app.py
src/ai_assistant/api/listener.py
src/ai_assistant/api/schemas.py
src/ai_assistant/api/services.py
src/ai_assistant/api/web/chat.js
src/ai_assistant/config.py
src/ai_assistant/desktop/cooperative.py
src/ai_assistant/desktop/interlock.py
src/ai_assistant/llm/direct_enrollment.py
src/ai_assistant/llm/direct_eval.py
src/ai_assistant/llm/direct.py
src/ai_assistant/llm/gateway.py
src/ai_assistant/tools/desktop_fixture.py
src/ai_assistant/voice/availability.py
src/ai_assistant/voice/enrollment.py
src/ai_assistant/voice/qualification.py
tests/integration/smoke_unified_local.py
tests/integration/smoke_whisper_local.py
tests/integration/test_direct_chat_app.py
tests/integration/test_p2_integration.py
tests/integration/test_voice_conversation.py
tests/unit/test_direct_eval.py
tests/unit/test_native_completion.py
tests/unit/test_provision_runtime.py
~~~

## Artifact inventory

The two workers and two speech files use the following SHA-256 pins. The
five weights remain in the per-user store. These values do not commission
the host. The portable compiler and source trees were reused without a build.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| DirectWorker.exe | 4639744 | c01d39ac9ef8e265b9f0a74bd5084c10f6607adf68598ae26423aff9dad8d5c0 |
| SapiHostNative.exe | 790016 | 0d5ec0676f7767c112dfeea7756af7ba664c3dec7be6b6c43b7aa71c5469a190 |
| PolicyVerifier.exe (check build) | — | 07e4efcffc8647c175b8007d61a0da7a8cc00e6c5f4e1b6c2a6cb02d227d0b73 |
| whisper-cli.exe | 4369408 | c559b7fd19b4f30e29e83dfeee1dfa885ad93f2f05b662160fffae615fd7b4ad |
| ggml-tiny.en.bin | 77704715 | 921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f |
| ggml-base.en.bin | 147964211 | a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002 |

| GGUF model | SHA-256 |
| --- | --- |
| qwen2.5:1.5b-instruct-q4_K_M | 183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4 |
| qwen2.5:0.5b-instruct-q4_K_M | c5396e06af294bd101b30dce59131a76d2b773e76950acc870eda801d3ab0515 |
| qwen3:0.6b-q4_K_M | 7f4030143c1c477224c5434f8272c662a8b042079a0a584f0a27a1684fe2e1fa |
| gemma3:1b-it-q4_K_M | 2f8c3d137f2496dcb4019e17a50f2974b89c1be1a742db3c80cc86f91cafeeef |
| qwen2.5:3b-instruct-q4_K_M | 5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6 |

## Final regression results

The offline suite with -rs passed 712 tests and skipped 41 in 186.99 seconds.
The earlier intermittent cancellation test sent stop before its fake worker
started. It now synchronizes on worker readiness. The final targeted rerun
passed 97 tests. Browser JavaScript tests passed 8 of 8. Ruff passed and mypy
reported no issues in 87 source files. Both Git whitespace checks passed.
The opt-in launcher comparison passed both Direct and Unified -Offline in
52.77 seconds. Each served 17 SSE events and saved the same local response.
The native verifier compiled to an ignored check directory without installation.
No paid request, model download, physical device access or native mutation occurred.
