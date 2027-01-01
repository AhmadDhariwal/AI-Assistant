# Native runtime handoff · 16 December 2026

**DirectWorker.exe was not built.** The company host lacks the authorized C++ build environment. The candidate cannot admit inference. Phase 1 and 2 runtime acceptance and production migration remain open. The baseline was feature/P2 at 00317d2dfb2fd45d967636c2eb54af234cbcea5f with 13 staged files. This report updates CORE_RUNTIME_REPORT.md.

## Build and provenance

The build prerequisite check stopped before configuration. No cl, dumpbin, CMake, Ninja, VS installer discovery tool, standard Windows SDK include tree or reviewed llama.cpp checkout was found in checked locations. No installation authorization was available. AVX2 and FMA were reported by .NET and CPUID leaf 1 ECX bit 29 confirmed F16C. Compiler version, SDK version, output PE architecture, executable digest and loaded DLL hashes are unverified.

Use an authorized Windows x64 build machine with Visual Studio 2022 Build Tools, Desktop development with C++, MSVC v143 x64/x86, Windows 10 or 11 SDK, CMake 3.24+, Git and Python 3.12+. Open the x64 Native Tools console. The VS generator needs no Ninja. Use a clean independently acquired and reviewed checkout. The repository checks the exact [b6000 commit](https://github.com/ggml-org/llama.cpp/commit/4762ad7316dcdec20016ab5985fb46a27902204d) and Git status. Preserve the [MIT license](https://github.com/ggml-org/llama.cpp/blob/4762ad7316dcdec20016ab5985fb46a27902204d/LICENSE). This historical revision is an experimental compatibility pin. Review [security advisories](https://github.com/ggml-org/llama.cpp/security/advisories), parser exposure and build inputs before accepting a binary. The upstream identity check does not establish a full security review.

~~~powershell
git -C $reviewedSource rev-parse HEAD
.\.venv\Scripts\python.exe scripts/build_direct_worker.py --source $reviewedSource
~~~

Expected commit is 4762ad7316dcdec20016ab5985fb46a27902204d. The script builds only DirectWorker in a fresh ignored directory and prints the executable SHA-256, SDK, toolset and static imports. The target links llama directly with CPU AVX2/FMA/F16C, no server, CURL, RPC, GPU or example targets. Verify actual imports, PE architecture and runtime module inventory separately on the build host. No HTTP transport appears in worker source.

The existing Windows .NET Framework builds succeeded using the corresponding scripts/build_*.py commands. Local SHA-256 values follow.

| Executable | SHA-256 |
| --- | --- |
| PolicyVerifier.exe | 1e38aa152e1d6d8c75bed02008f1e0fa0cc906e4969537c130ba13df4fbc3d9d |
| PolicyEnforcer.exe | 0bcabd4fab203fa55dd19384c5b93ce774ef627c2d600453c45390b2f5e53dbe |
| SapiHost.exe | ba795a45b2afaee5aca05f8f849489b8e3a6a1a849f8ade7ca59cd96065ceb4d |

## Weight inspection and execution

Read-only inspection of the original Qwen2.5 1.5B Instruct Q4_K_M layer matched the manifest SHA-256 183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4. GGUF v3 reported qwen2, 338 tensors, 32768 context, GPT-2 tokenizer with 151936 entries, BOS/padding 151643, message start 151644 and EOS 151645. Embedded template SHA-256 was d5495a1e5db0611132a97e46a65dbb64a642a499421228b9c8b93229097fa9a4. No staged copy was available. Review [Apache 2.0 model terms](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) and quantizer notices. Test exact rendered chat, token IDs and stop behavior against golden examples before accepting the [native template implementation](https://raw.githubusercontent.com/ggml-org/llama.cpp/b6000/include/llama.h).

The candidate retains one worker per request and one local slot. Reload costs remain unmeasured. Residency could remove reload latency but would require verified KV and sampler clearing, reauthorization, eviction and stop handling. Screening uses the pinned corpus and Q25A. Q25B uses a fixed application system message and alternating authorized conversation history. Both enforce 4000 bytes, 2048 context, two threads and at most 128 generated tokens. RDY1 precedes prompt release. Frames remain provisional until a single terminal marker, successful exit and cleanup. The unregistered gateway returns completed text only. Production conversation repository wiring, usage accounting for direct replies and persistence acceptance remain open.

## Windows boundary and commissioning

The disposable profile call returned E_INVALIDARG (0x80070057) before SID allocation or image loading. The running token was Low integrity. Valid randomized names and both null and allocated zero-count capability arguments failed. No specific Windows policy or bad argument was isolated. Retest [CreateAppContainerProfile](https://learn.microsoft.com/en-us/windows/win32/api/userenv/nf-userenv-createappcontainerprofile) in an authorized ordinary user session. Derivation of all three stable package SIDs succeeded here. Derivation alone cannot demonstrate launch or confinement.

The launcher uses a [creation-time Job list](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute), suspended image and membership checks, zero capabilities, restricted children, explicit pipe handles, 4 GiB process commit, 90 user CPU seconds, wall deadlines and termination checks. Confirm actual token, process creation time, loaded modules, denial of external and local relay traffic, denied child creation, timeout and cleanup with reachable controls on the authorized host. Synchronous caller callbacks must return promptly. The watchdog cannot interrupt a blocked application callback.

1. Commission protected ProgramData/AI-Assistant/Policy as described in POLICY_VERIFIER_COMMISSIONING.md. Stage only DirectWorker.exe and model.gguf under DirectQ25. Keep direct.json in the protected parent. Use the exact Manifest schema in direct_enrollment.py, including case-folded absolute module paths and SHA-256 values. Obtain the full inventory through an owner-authorized isolated bootstrap trace. A bootstrap inventory collection and enforcement procedure still needs validation.
2. Review the manifest independently. Dry-run scripts/grant_direct_read.py --reviewed-manifest-sha256 HASH with the project Python. The separate --apply option requires personal-host administrator authorization. It targets the dedicated package SID, directory and binary RX and model R, without inheritance. Retain the ACL baseline and restore it if commissioning fails. The script was not applied here.
3. Sign separate direct_screen_manifest and direct_chat_manifest receipts for the exact model and manifest digest using the protected CMS procedure. Both require owner and LOCAL-NET evidence. Chat also requires HW-01. The verifier authenticates metadata separately. Its direct_isolation operation still denies launch. Live OS policy proof, binding to process creation time and independent enforcement remain shared blockers. The parent compares loaded module hashes at bootstrap and periodically, rechecks scope, expiry, grants and durable stop generation. No legacy WFP release gate was opened.
4. Whisper uses the dedicated SID, pinned artifacts, bounded WAV and EOF. SapiHost uses a distinct SID and holds stdin open until exit. Verify the actual protected tokens, in-process COM modules and any external broker identity before enabling playback. Real COM activation, speech isolation, device access and VOICE-02 remain unqualified. No microphone access was granted.
5. The approved simulation uses the existing authenticated target check and consumed approval, validates the task, attempt, fingerprint, target digest, expiry and stop generation, serializes one fixture effect with stop and checks the independent IPC readback. Quarantine prevents consumption. Unknown outcomes remain inconclusive. Native supervisor-loss notification, authenticated permit delivery into a real fixture and native UIA ordering remain open. Preventing a cooperative effect cannot prevent an earlier Invoke call.

## Evidence and decisions

The final offline pytest run passed 288 tests, skipped the LPAC startup and opt-in browser fixtures and deselected 20 launcher cases. It covered test_native_completion, test_core_candidates, test_runtime_policy_verifier, test_policy_verifier_executable, test_local_network_isolation, test_voice_conversation, test_desktop_execution, test_p2_integration, test_live_browser_chat, test_model_gateway and test_wfp_removal with -k 'not launcher'. Synthetic tests exercised malformed framing, substitution, crash, cancellation, overflow, timeout, scope and stop ordering. Actual .NET verification, Windows SID derivation and disposable profile diagnostics ran. DirectWorker execution, native confinement and hardware testing did not run. Seven Node tests passed. Ruff lint and formatting passed across 213 formatted files, mypy passed 84 source files, offline uv lock resolved 93 packages and git fsck and both whitespace checks passed.

Owner decisions are approval of the revised ADR-0006 experiment and ADR-0008 enforcement direction, authorized build and personal-host commissioning, and separate permissions for live screening, voice and UIA acceptance. Production migration requires a subsequent decision. Keep the existing Ollama route, cloud master switch, explicit consent, zero fallback and single USD 30 ledger with USD 27 operational and USD 3 reserve.

## Exact working-tree additions and edits this turn

Review these 18 paths alongside the existing 13 staged paths. Several have staged predecessors. Synchronize reviewed source, tests and documentation only. Exclude binaries, machine-specific evidence, credentials, databases and model files.

~~~text
docs/phase-2/NATIVE_RUNTIME_HANDOFF.md
native/direct-worker/CMakeLists.txt
native/direct-worker/main.cpp
native/policy-verifier/Program.cs
native/policy-verifier/Qualification.cs
scripts/build_direct_worker.py
scripts/grant_direct_read.py
src/ai_assistant/desktop/interlock.py
src/ai_assistant/llm/contracts.py
src/ai_assistant/llm/direct.py
src/ai_assistant/llm/direct_enrollment.py
src/ai_assistant/llm/gateway.py
src/ai_assistant/runtime/policy_verifier.py
src/ai_assistant/tools/desktop_fixture.py
src/ai_assistant/tools/windows_lpac.py
src/ai_assistant/voice/qualification.py
tests/unit/test_core_candidates.py
tests/unit/test_native_completion.py
~~~
