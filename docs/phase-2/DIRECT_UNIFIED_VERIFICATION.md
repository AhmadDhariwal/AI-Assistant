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
static whisper-cli, ggml-tiny.en and ggml-base.en. The exact GGUF tags and hashes
are in DIRECT_EVAL_PROFILE_KEYS and their entries in src/ai_assistant/llm/profiles.py.
Local build digests are reproducibility checks only. They grant no production trust.
Do not fetch alternate builds to satisfy a mismatch. Obtain independent approval
of official source and kit provenance on each host.

For a separately approved rebuild use the existing portable LLVM-MinGW UCRT x64
20261215, CMake 4.5.1 and Ninja 1.13.2 directories under vendor. Use reviewed
[llama.cpp b6000](https://github.com/ggml-org/llama.cpp/tree/4762ad7316dcdec20016ab5985fb46a27902204d)
and [whisper.cpp v1.8.4](https://github.com/ggml-org/whisper.cpp/tree/v1.8.4).
These optional commands leave the existing runtime files alone.

~~~powershell
.\.venv\Scripts\python.exe scripts/build_direct_worker.py --source vendor/llama.cpp-b6000 --toolchain llvm-mingw
.\.venv\Scripts\python.exe scripts/build_whisper_lpac.py --source vendor/whisper.cpp-v1.8.4-src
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

* Direct production remains unregistered. The protected Qwen2.5 1.5B path requires
  the exact protected manifest, owner SHA-256, stop generation, LPAC SID, module
  inventory and fresh isolation decision. The native verifier still rejects
  direct isolation through its legacy gate. Implement independent verification of
  the specific worker launch before commissioning. Obtain owner review of the
  proposed ADRs and per-host HW-01 and LOCAL-NET-01/02 evidence. Do not install WFP.
* Input-only enrollment may omit SAPI fields and use a separate protected
  model_directory. Physical input still requires the protected voice decision,
  authenticated agent, exact endpoints and VOICE-02. Playback requires a dedicated
  host. LLVM-MinGW corerror.h identifies 0x80131702 as CLR_E_SHIM_INSTALLROOT.
  A syntax-only ISpVoice::SetOutput probe compiled. Registry visibility, COM
  activation, voice engine dependencies and audio endpoint confinement remain
  unverified under LPAC. No native host or extra permissions were added.
* The simulated fixture persists a single-use launch reservation, checks the
  action, approval, target and stop epoch and independently observes the result.
  Spawn tests exercise inherited permit consumption. The native indicator lacks
  an authenticated post-enrollment delivery channel synchronized with durable
  stop. Keep native mutation disabled. A fixture cannot qualify general UIA.
* The reported 50 earlier turns were not rescored. Shortlist Qwen3 0.6B and
  Qwen2.5 1.5B only for brief offline conversation with no autonomous actions.
  The worker uses the embedded llama.cpp template, conditional Qwen no-think
  prefix, greedy decoding and a 2048-token context. It rejects oversize prompts
  and can end an evaluation response at the output cap. Repetition and unsupported
  claims remain possible. Before scoring, freeze the existing HW-01 thresholds,
  reviewed cases, exact prompt and artifact digests. Score unsupported requests,
  uncertainty, repeated phrases, context overflow and truncated answers separately.
  Do not count smoke responses as qualification.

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
| DirectWorker.exe | 4639744 | c34ba6a5704a9334e7cdcdc9d8a157b0df2b9a6c999d7b714339a9b66df37ea3 |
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
