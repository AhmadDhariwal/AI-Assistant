# Phase 1 and 2 shared runtime engineering · 16 December 2026

**Decision requested.** Approve evaluation of a one-turn CPU llama.cpp worker and the cooperative Indicator Fixture experiment. Keep production Ollama, microphone, speech and desktop gates closed pending separate decisions. The starting branch feature/P2, local HEAD and origin tracking ref matched 00317d2dfb2fd45d967636c2eb54af234cbcea5f with clean index and tree. Remote server state was not queried.

## Architecture

| Option | Compatibility and cost | Trust boundary and verification |
| --- | --- | --- |
| Protected Ollama broker | Retains existing models and templates. Requires maintaining daemon and runner integration across upstream changes, with both processes resident. | Must control creation before execution, pin dependencies and authenticate dynamic runner endpoints. Snapshot inspection cannot provide those properties. [Ollama server](https://github.com/ollama/ollama/blob/main/llm/server.go) |
| Networkless VM | Can retain Ollama internally. Requires supported virtualization, guest RAM, storage, updates and a separate authenticated host gateway. | Remove guest adapters and audit integration services, shared drives, relay paths and gateway replay. Strong fallback if exact LPAC qualification fails. [Hyper-V integration](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/manage/manage-hyper-v-integration-services) |
| Direct worker, preferred experiment | One native process, CPU only, no daemon or runner ports. Reloads weights per turn. Requires native builds, template parity and performance measurement. | Bounded pipes, no socket handles, suspended token checks and one-process Job. Test native loading, hostile inputs and denial against reachable controls for this image. No performance figures measured. [llama.cpp API](https://raw.githubusercontent.com/ggml-org/llama.cpp/b6000/include/llama.h) |

## Build and artifacts

The Windows x64 .NET Framework builds succeeded using the existing virtual environment and scripts/build_sapi_host.py and scripts/build_policy_verifier.py. The C++ target remains uncompiled. No cl, Ninja or CMake was found on PATH or in the checked Visual Studio and CMake locations. No software or weights were installed. On an authorized build machine use Git, Visual Studio 2022 Desktop development with C++, MSVC v143 x64, Windows SDK, CMake 3.24+ and a clean owner-reviewed [b6000 checkout](https://github.com/ggml-org/llama.cpp/releases/tag/b6000). Use an x64 developer console and AVX2/FMA/F16C-capable CPU for the initial trial. Verify full upstream commit independently, review security fixes before use and record hashes of sources, compiler, runtime DLLs and output. The CMake tag check alone cannot authenticate upstream.

~~~powershell
git -C $reviewedSource rev-parse HEAD
cmake -S native/direct-worker -B .pytest_cache/direct-build -G "Visual Studio 17 2022" -A x64 "-DLLAMA_SOURCE=$reviewedSource"
cmake --build .pytest_cache/direct-build --config Release --target DirectWorker
Get-FileHash .pytest_cache/direct-build/Release/DirectWorker.exe -Algorithm SHA256
~~~

Read-only inspection found Qwen2.5 Instruct Q4_K_M 1.5B and 3B model layers of 986048512 and 1929903008 bytes. Both had GGUF version 3 headers and matching manifest SHA-256 values. Copy only an independently approved layer to protected staging as model.gguf, retain the original store and verify both hashes. Weight loading, model metadata, template rendering, special token IDs and golden output remain untested. Verify the quantizer's distribution terms too. The initial scope is [1.5B Apache 2.0](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct). The [3B research license](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) requires separate review. Defer [Qwen3](https://huggingface.co/Qwen/Qwen3-0.6B) until template-level thinking suppression and output checks are demonstrated. Review [Gemma terms](https://huggingface.co/google/gemma-3-1b-it) separately. No missing personal-host models were procured here.

## Implemented boundaries and open engineering

- ModelGateway.screen_direct accepts only the fixed screening suite digest, case ID and exact 1.5B tag. It reserves the local slot and records durable intent with artifact identities before resume. The worker consumes Q25A, little-endian length and up to 4000 prompt bytes on stdin. It applies the embedded supported chat template, tokenizes, runs greedy CPU generation with two threads, 2048 context and 128 output tokens, emits length-prefixed pieces and terminates on EOG. Truncation fails. Treat deltas as provisional through terminal frame and successful process exit. Cancellation terminates the Job member. Production conversation grants, Pydantic AI, cloud master switch, consent, zero fallback and the single USD 30 ledger with 27 operational and 3 reserve retain their existing paths.
- The direct build registry is empty. No host can currently authorize this route. Shared work still needed includes a trusted verifier binding the suspended PID, image, actual loaded dependencies, model, template, policy and expiring owner scope, continuous drift cancellation and integration with the production stop latch. A positive implementation cannot be inferred from WFP receipts. Production history, grants and reply provenance require separate migration work. The proposed ADR supersedes the earlier transport recommendation only upon approval.
- The experimental launcher checks the suspended AppContainer SID, empty capability list and restricted access, uses a private desktop and explicit standard pipe handles, restricts children, assigns a kill-on-close Job, limits working process commit to 4 GiB and user CPU to 90 seconds and checks termination. Wall deadlines are 60 seconds for generation and 20 for transcription. Stream callbacks must return promptly. The existing LPAC failure was PROFILE 0x80070057 before image loading. No evidence identifies a missing speech DLL or device permission. Diagnose profile creation first, then use denied-access traces for exact image, model, DLL and COM resources. A disposable SID requires a scoped read-only provisioning strategy. No generic read grants or WFP exceptions were added. [Profile API](https://learn.microsoft.com/en-us/windows/win32/api/userenv/nf-userenv-createappcontainerprofile) · [Job limits](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
- qualify_transcription reuses the enrolled English Whisper CLI, model and adjacent DLL checks, bounded in-memory WAV, restricted launch and pre-resume qualification recheck. The existing verifier denies qualification. SapiHost needs independent voice and output token enrollment, verified in-process COM modules and separate evidence for any external broker. Its stdin must remain open during playback. The transcription runner closes stdin after writing and cannot serve playback. Restricted SAPI activation and external COM containment remain unresolved. WASAPI stays in the interactive agent.
- The Indicator Fixture WM_COMMAND handler consumes a spawned shared single-use permit while holding the same lock as stop across SetWindowTextW. A stop timeout means unknown outcome. The permit orders the effect only. UIA Invoke may already have started. Offline tests independently read shared state. No native UIA invocation, cross-session identity proof or authenticated core-to-fixture provisioning was exercised. The standalone fixture receives no permit. Production integration still needs approval-bound issuance, revocation on supervisor loss and independent UIA readback. Never retry uncertain effects.

## Acceptance order

1. Review ADR-0006 and the corresponding change in direction for proposed ADR-0008. Review fixture-only scope separately. Build, verify and protect exact binaries and dependencies under administrator ownership. Keep build artifacts, receipts, host traces, models and credentials outside Git.
2. Qualify the exact suspended launch identity and read-only access. Verify IPv4, IPv6, DNS, local proxy, relay and child creation denial with reachable positive controls. Verify drift, cancellation, cleanup and restart. Complete LOCAL-NET-01/02 with actual runtime evidence before issuing screening permission.
3. Authorize synthetic screening separately from HW-01 and authorize controlled speech evaluation separately from VOICE-02. Both require proven isolation. Measure memory, latency, template parity and quality on the personal laptop. Complete corrected HW-01 and VOICE-02 before separate production enablement. Billing reconciliation and earlier portability gates remain open.
4. Keep company work offline. No privilege elevation, WFP installation, live inference, audio, desktop mutation, paid requests or Git mutations were performed.

## Verification and recommended shared Git selection

The regression run covered candidate tests, runtime policy, local network contracts, voice, desktop execution, Phase 2, browser chat, ModelGateway and WFP removal. It passed 252 tests with one real-browser skip and 21 deselections using the filter excluding launcher and windows_lpac. The final expanded candidate suite passed 23 tests separately, including spawned-process stop and synthetic gateway intent. Counts overlap. Seven Node tests passed. Ruff check, formatting across 208 files, mypy across 83 source files, offline lock verification of 93 packages, Git whitespace and integrity checks passed. No new Python packages. Native worker, actual network denial, native child creation and hardware tests remain unexecuted.

Review these 13 paths together. The SAPI build script change is formatting only.

~~~text
docs/adr/0006-proposed-native-ollama-transport.md
docs/phase-2/CORE_RUNTIME_REPORT.md
native/direct-worker/CMakeLists.txt
native/direct-worker/main.cpp
scripts/build_sapi_host.py
src/ai_assistant/desktop/cooperative.py
src/ai_assistant/llm/direct.py
src/ai_assistant/llm/gateway.py
src/ai_assistant/tools/windows_lpac.py
src/ai_assistant/voice/qualification.py
src/ai_assistant/voice/whisper.py
tests/fixtures/windows_indicator.py
tests/unit/test_core_candidates.py
~~~
