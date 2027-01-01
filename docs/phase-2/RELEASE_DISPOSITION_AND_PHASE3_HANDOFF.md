# Phase 2 release disposition and Phase 3 handoff

Disposition date: 2026-12-20. Branch: `feature/P2`.

The owner freezes the existing 19-file Phase 2 engineering change set. Its final
regression evidence is 823 passed and 1 skipped, 10 JavaScript tests passed, Ruff
passed and mypy passed for 87 source files. These are the 2026-12-19 results, not
new runs. The System Git installation location caused the single skip. No source,
threshold, model, dependency or architecture change is authorized by this disposition.
This new document is an additional documentation-only synchronization item.

## Separate milestones

| ID | Milestone | Disposition |
|---|---|---|
| P2-ENGINEERING | Shared Direct qualification implementation, typed evidence, native enforcement, restricted conversation and regression integration | COMPLETE for the reviewed 19-file change set; synchronization/commit/release publication remain owner-controlled |
| P2-DIRECT-PRODUCTION | Qualify and enroll production local conversation | BLOCKED: genuine formal qualification rejected |
| P2-VOICE | Independently qualify and enroll microphone/STT/playback | OPEN: own enrollment, isolation, VOICE-02, device consent and acceptance required |
| P2-CLOUD | Independently accept paid cloud routes and reconcile billing | Bounded LIVE-03 smoke ACCEPTED for both selected providers after explicit approval; full LIVE-01/02/03 and billing reconciliation remain OPEN |
| P2-FIXTURE | Accept authenticated cooperative fixture and Emergency Stop | ACCEPTED for the explicitly approved five-test disposable native fixture scope; broader production desktop enablement remains OPEN |
| P2-COMMISSIONING | Protected installation, owner signing and actual enabled-capability acceptance | OPEN; never inferred from P2-ENGINEERING |

P2-ENGINEERING does not assert every voice qualification helper is production-ready.
In particular, the older `voice.qualification.qualify_playback` requires the legacy
`SapiHost.exe` basename and LPAC launch. The approved `agent_audio` production
composition uses the enrolled native executable through `WindowsSpeechRunner` with
child restriction. That legacy helper is not a valid acceptance route for the
approved native SAPI architecture. Record this mismatch as a voice qualification
blocker; do not rename a binary, bypass checks or migrate architecture to conceal it.

## Preserve failed qualification and production denial

Retain original and corrected formal reports, all raw observations, earlier failed
measurements, original HW-01 thresholds, canonical 75% aggregate, artifact reviews
and the native denial. Keep the owner-held commissioning evidence outside Git.
Do not automatically rerun qualification. Do not sign the failed report or enable
production Direct as a consequence of passing unrelated capability tests.

The failed requirements are long warm TTFT, general cold TTFT on an unsupported
tool-positive refusal, minimum decode and system CPU maximum. Exact personal-host
measurements and report hashes remain in the owner-held evidence, outside Git.
Conversation-quality and security passes do not waive these performance gates.
`PolicyVerifier` rejected the actual report with `DIRECT_QUALIFICATION_FAILED`.

## Independent capability gates

| Capability | Depends on Direct HW-01? | Permitted next activity | What remains blocked |
|---|---|---|---|
| Controlled file-only Whisper | No | Existing controlled authorization, LPAC and immutable artifact validation, synthetic WAV only | Physical microphone and production voice readiness are not established |
| Physical capture / production voice | No intrinsic HW-01 dependency | Separate `voice_qualification` grant requires protected voice enrollment, pinned owner CMS decision and independent LOCAL-NET evidence; explicit physical-device approval is also mandatory | `voice_ready` and `voice_child` require VOICE-02; production agent routes cannot be used as a shortcut to obtain missing evidence |
| Native Microsoft David playback | No intrinsic HW-01 dependency | Review exact native-host enrollment, restricted Job boundary, output/voice identity and offline evidence first | No valid acceptance through the legacy LPAC-only playback helper; no device access or signing without exact reviewed scope |
| Cloud | No | Existing per-run live harness, exact provider/model, consent, bounded tokens/count/cost/deadline, shared durable ledger and no fallback | Paid sends require explicit approval; two smoke requests cannot establish the full LIVE-01/02/03 matrix or billing reconciliation |
| Cooperative Indicator Fixture | No | Existing authenticated native fixture integration tests, Job containment, one-use permits, readback, stop/replay/tamper checks; owner must approve visible native fixture activity | General third-party UIA mutation remains disabled; seeded test approvals are not production owner authorization |

The native `VerifyStandaloneVoice` branch checks voice authorization independently
of Direct enrollment and the rejected legacy Ollama WFP branch. `RequireReports`
does not require HW-01 for voice; it requires VOICE-02 for readiness/children but
not for the narrower qualification operation. This is a limited measurement grant,
not permission to fabricate or pre-sign passing VOICE-02 results. Voice-specific
network evidence cannot be substituted with the Direct worker's evidence.

The controlled Whisper path uses a disposable LPAC identity. That can establish
bounded synthetic transcription behavior, not production Whisper-SID network
qualification, room-noise accuracy, device-loss safety or human intelligibility.
Production voice enrollment and applicable proposed VOICE-02 limits/sample set must
be explicitly settled before scoring. No threshold change is made here.

## Concrete independent acceptance scopes

### Disposable desktop fixture — approval required

Proposed command, normal interactive user, no administrator console:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/integration/test_authenticated_fixture.py --tb=short -o asyncio_default_fixture_loop_scope=function
```

This runs exactly the five existing tests. The repository-owned disposable Win32
Indicator Fixture may appear and change Off to On. Coverage includes actual readback,
single-use/replay rejection, stop before claim, post-claim unknown outcome, expired/
tampered/wrong-scope permits, disconnect, concurrency and Emergency Stop. It uses
temporary/in-memory test state and cleans up its Job. It does not authorize any
other application, production desktop flag, audio, cloud request, signing or install.
A passing run qualifies this bounded integration fixture only. The owner explicitly
approved this scope; all five existing tests passed in the disposition session.

### Bounded cloud smoke — separate approval required

Selected existing profiles: `openai-gpt-6-luna-standard-2026-12` and
`gemini-3.5-flash-lite-standard-2026-12`. Run only `LIVE-03`, one request per provider,
maximum two total, no retries/fallback/tools, public synthetic prompt only:
“Give a brief reply about a synthetic blue square.” Maximum input allowance 512
tokens and output 64 tokens, 60-second run deadline per provider. Per-provider run
cap 25,000 micro-USD (USD 0.025); combined approval maximum USD 0.05. Existing
USD 30/27/3 monthly controls, uncertain holds and cancellation remain mandatory.
Use the existing assistant durable ledger, not a fresh ledger to avoid its budget.
Stop on failed admission, uncertain billing, changed rates or failed security gates.

The existing live harness CLI supports all these reductions without shared source
changes: `--cases LIVE-03 --max-requests 1 --input-tokens 512 --output-tokens 64
--deadline-seconds 60 --spend-cap-micro-usd 25000`. Each provider run requires the
owner approval UUID, trusted local configuration loaded without displaying secrets,
and `--confirm-live-spend`. Do not use the default six-case pytest live suite under
this two-request authorization. The owner explicitly approved this scope and both
LIVE-03 requests passed, with settled ledger entries and no remaining holds. The
two-request authorization is consumed; it is not ongoing permission for more calls.
Exact usage, request IDs, charges and approval records remain outside Git. Provider
billing-export reconciliation and LIVE-01/LIVE-02 remain unverified by this smoke.

Public provider sources checked for this proposal: [OpenAI GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
and [Gemini Developer API pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite).
They support the selected model IDs and repository Standard text pricing. Account
availability, credentials, ledger eligibility and exact wire-token admission are
still pre-send gates, not inferred from documentation. If 512 tokens is insufficient,
report the block; do not increase the bound silently.

### Voice signing, installation and physical access — not ready for authorization

Do not request broad administrator/device approval while exact voice receipts,
production-identity-specific isolation evidence and device bindings are missing.
Prepare those concrete artifacts first. Then obtain separate explicit confirmation
of signing bytes, artifact hashes, narrowly scoped protected installation and the
identified capture/output devices. Windows PowerShell 5.1 is required for the
existing protected commissioning implementation. A Direct signing/install scope
must not be reused to authorize independent voice installation.

## Supported operation

| Mode | Status | Command / restriction |
|---|---|---|
| Mock local assistant | Available without paid/cloud or native device activation | `scripts/Start-LocalAssistant.ps1` |
| Controlled Direct evaluation | Available, evaluation-only; failed production qualification is disclosed | `scripts/Start-UnifiedAssistant.ps1 -Offline -WorkerPath <reviewed absolute DirectWorker.exe path>` |
| File-only speech check | Controlled evaluation only | `python -m pytest -q tests/integration/smoke_whisper_local.py` with its existing device-disabled owner grant |
| Cloud-only browser | Conditional, after its own settings, consent, budget and acceptance gates | `scripts/Start-LiveAssistant.ps1`; launching does not grant per-turn cloud consent |
| Cooperative fixture | Conditional, exact approved test scope above | Not general desktop automation or production deployment |
| Production Direct / combined production voice | Blocked | Do not start `Start-UnifiedAssistant.ps1 -DirectProduction` as an accepted capability |

Independent acceptance is limited to the real five-test cooperative fixture and
the two real cloud LIVE-03 smoke cases. File-only Whisper also passed both existing
controlled/adapter smoke cases; this does not qualify physical or production voice.
No complete production voice/cloud/general-desktop capability is asserted. Existing
default-deny settings stay disabled; no .env, policy, networking or device change is
made here. The paid scope changed only its authorized synthetic conversation and
ledger records through the existing application APIs.

## Phase 3 handoff: dependency-independent work only

This is a handoff/preparation milestone, not blanket Phase 3 implementation approval.
The owner's present authorization covers disposition and handoff. Existing ADR and
phase gates continue to apply to new runtime integrations.

| Candidate Phase 3 work | Can proceed without production Direct/voice | Acceptance boundary |
|---|---|---|
| Retrieval contracts, document trust labels and prompt-injection fixtures | Yes, offline fixtures and owner-approved/synthetic documents | Keep retrieved text untrusted; no instruction authority, no secret indexing or network fetch without its own scope |
| Public-search adapter contracts and mocked results | Yes, mocks only | Real public search needs explicit endpoint/data-egress scope and applicable ADR/budget gates |
| Browser workflow contracts, replay/cancellation and disposable public fixtures | Yes, offline/disposable fixtures | Authenticated sites, reused personal sessions, external communications and real mutations need independent approvals |
| Coding-agent request/approval contracts and rejection tests | Yes, policy-only and mocked subprocesses | Specialist CLI stays disabled until fixed executable/filesystem/network/cleanup isolation qualifies |
| Tool coordination with mocked providers or explicit deterministic skill routing | Yes, preserve gateway ownership of authorization | No dependence on unqualified local model tool execution; no automatic cloud fallback |
| Cloud-backed Phase 3 experiments | Only after independently approved cloud admission and budget | Not enabled by a passing mock test or two-request smoke run alone |

Deferred: production local retrieval answers requiring Direct; physical voice-driven
workflows; general UIA mutation; specialist coding CLI execution; authenticated-site
automation; phone/remote transport without its ADR; continuous listening and autonomy.
Do not reopen the selected Phase 2 inference engine or commission legacy WFP.

## Synchronization inventory

Synchronize the frozen 19 paths below as one engineering set, plus this disposition
document as a separately reviewable documentation-only addition. The owner-held
`frozen-19.json` records baseline commit, Git blobs, staged and working SHA-256 and
byte sizes; `frozen-19.patch` is a review-only source patch. These are not enrollment
manifests and confer no runtime trust. Working/staged byte hashes may differ solely
because of Git line-ending normalization; verify the recorded representation.

Exclude .env, credentials, keys/certificates, databases, vendor/model artifacts,
generated executables, device IDs, private receipts and all host qualification
artifacts. Preserve all existing staging. No commit or push is authorized.

| Portable path | SHA-256 of staged portable bytes |
|---|---|
| `docs/phase-2/DIRECT_QUALIFICATION_CONTRACT.md` | `b21cfad1712bba9b5b5bcfe4e3ab4a48d8e431f4a7359847c4a35f4ff84f7a9b` |
| `native/direct-worker/CMakeLists.txt` | `cf03b681b852aa0232e164c6ed4f98eea05df8e85b0505f69a8f119dc533904e` |
| `native/direct-worker/isolation_probe.cpp` | `ce38020446d7d1b3e3dcc1d5ead2ed7f4ccc4515354f08ea899ff08cd121215c` |
| `native/direct-worker/main.cpp` | `5171bfd9f82027f5e68ef5f9fcbc6f02e6b2170b0e712d1ddbedf3a2bbde947c` |
| `native/policy-verifier/DirectQualification.cs` | `97a79dbb086ca4f31eab100af0a26a926e643012b84b52ce999abfc4fe876978` |
| `native/policy-verifier/Program.cs` | `3e5d400ec18433d082053234b65641dbcc8cf11d2e5a6062fcf7dbafe2a37c2d` |
| `native/policy-verifier/Qualification.cs` | `ca6556be1a603330760f0fcf842c2f2603a2484efd837aaa270d0f33c7c4902b` |
| `scripts/build_direct_isolation_probe.py` | `f6c3406d51ba5b06f169c52a61e9ecae95058f15cd8d8e8228eccde0cc81f95a` |
| `scripts/build_whisper_lpac.py` | `69eea636019017376a665b97786daf2717c1957a38f9b706e9c0cabcb21b923d` |
| `src/ai_assistant/llm/direct.py` | `478e37c100d9e5db71727fd69e54f50b04bff6e5999765f0dcad354426053034` |
| `src/ai_assistant/llm/direct_eval.py` | `7cf6dc9b71a141efb8f27952ca913460088d181d6310e6ecf84ed6c9664b2e9f` |
| `src/ai_assistant/llm/direct_qualification.py` | `9145611bae49d3f29c1f3f84aa8d57e6941ee3902b7010fce9b6ebdbd25116fe` |
| `src/ai_assistant/llm/gateway.py` | `415daee9f7d380d98deb3d92eb5d49a519bc4a0ff3d28049f423d4580e0d7ff3` |
| `src/ai_assistant/llm/hw_benchmark.py` | `eff5aa5299416893e997cf734662da21dc3213d4cbc9ee95035d768a4eb4a068` |
| `src/ai_assistant/voice/jobs.py` | `d81e15acd383bfae893336c4e2eeb8e0fa47f4db7aedf2d52395576eee9b7ab0` |
| `tests/integration/smoke_whisper_local.py` | `2b48c096a9f0ca7d852675c8861b44927a005737e2a90e8f0bfbbdcd8e6e9957` |
| `tests/integration/test_direct_chat_app.py` | `24506763c5bfc08a58e93a35565154ea9999375e2deea30a3f841ace936ddafd` |
| `tests/integration/test_direct_qualification.py` | `dd1a799dda96b12bcf0fa1ef9cd2708c3b08b479cbb80fe260d2266f9033ff22` |
| `tests/unit/test_direct_eval.py` | `0014a08134d509133c29375fb1536e880599a25b618cea348f01dac61e9a83b0` |
