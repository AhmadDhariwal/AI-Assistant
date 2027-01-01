# WFP precommissioning security audit

> Follow-up: [Priority 2 remediation](PRIORITY_2_SECURITY_REMEDIATION.md) now fixes the cloud master switch and transaction/removal reporting. Its behavior supersedes the historical live-launcher override and removal implementation below. Enforcement is still unproven and both release gates remain closed.

Date: 2026-12-16. Scope: existing `feature/P2` at `b549a50`, initially clean working tree/index, offline security remediation within the Phase 2 qualification boundary. **Verdict: NOT COMMISSIONABLE. Do not request administrator installation authorization for this build.** This report supersedes the WFP installation, coverage, rollback and launcher-safety claims in the personal-laptop handoff. Passing offline tests does not qualify OS isolation.

## Evidence and exact images

Read-only package enumeration found these installed images. SHA-256 values were computed from the files, without executing Ollama or loading a model:

| Role | Exact path | SHA-256 | Legacy filter coverage |
| --- | --- | --- | --- |
| Ollama daemon | `C:\Users\Ahmad\AppData\Local\Programs\Ollama\ollama.exe` | `617acbf666264a4cce56b068280261f3e21eda9cc8983dee124c3a2791c6d00f` | Six AppId blocks and five IPv4 TCP loopback permits |
| GGUF model runner | `C:\Users\Ahmad\AppData\Local\Programs\Ollama\lib\ollama\llama-server.exe` | `9b6a73dde64ac8be2d125f7cf21c3cb87aa571a403c684455ac6dd5f69002014` | **None** |
| Whisper child | `D:\AI-Assistant\vendor\whisper-cpp-v1.8.4\whisper-cli.exe` | `d4c598cf97de103f888d1a53b8abddc85bf27ab752f785ca69318cedc8a2cf64` | Six blocks only if installed with this exact path |
| SAPI candidate build | `D:\AI-Assistant\.pytest_cache\sapi-host-build\SapiHost.exe` | `56d10f6070611dbc3a023222780af4962e665d3381ecec33b8988c5a65ba0215` | Six blocks only if installed with this exact path; moving it changes AppId |

The Ollama PE's Go build metadata identifies `v0.40.22`, revision `e6d2dbc2842c67bbb5d5c3fa84139e7c226fe694`. The matching [upstream source](https://github.com/ollama/ollama/blob/e6d2dbc2842c67bbb5d5c3fa84139e7c226fe694/llm/llama_server.go) locates one `llama-server` image, starts it with `--host 127.0.0.1` and an allocated port, and loads backend libraries dynamically. The installed package has only one `llama-server.exe`; CPU/GPU DLLs are not separate executable AppIds. The five GGUF screening candidates therefore require this runner coverage, rather than five model-named executables. Also found: `ollama app.exe`, `llama-quantize.exe`, and `unins000.exe`; none is covered or approved as an inference child.

This identifies installed images and source-selected launch behavior, **not observed per-model PID/token identities**. `Get-Process -Name '*ollama*'` returned no visible processes; CIM process enumeration was denied in the sandbox. No inference was started. Actual launch path, PID, creation time, command digest, primary token/logon/session and every loaded DLL must still be collected for each candidate under the future approved commissioning procedure. Model hashes do not establish runner confinement. Binaries live in user-writable locations; path AppIds are neither executable hashes nor immutable-code guarantees.

The five models reported installed in the handoff are `qwen3:0.6b-q4_K_M`, `qwen2.5:0.5b-instruct-q4_K_M`, `gemma3:1b-it-q4_K_M`, `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:3b-instruct-q4_K_M`. Each is GGUF and source-selected to the same runner image above; each requires a future observed launch identity check. No model-store requalification was performed here.

## Six-layer filter behavior

The diagnostic plan remains the legacy 23-filter plan, explicitly marked `commissioning_allowed=false`. There is no installed-state claim. The original installer set filter flags to `0x2` (BOOTTIME), while labelling them persistent; the verifier required the same incorrect bit. Both now use `0x1` (PERSISTENT). The competing-hard-permit check now uses `0x8` (CLEAR_ACTION_RIGHT), rather than `0x10` (PERMIT_IF_CALLOUT_UNREGISTERED). Values are confirmed against Microsoft's [SDK header](https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/shared/fwpmtypes.h). Correct constants do not establish successful installation or reboot coverage.

| Layer, both address families | AppId-only block behavior | Higher-weight legacy IPv4 exceptions for daemon only |
| --- | --- | --- |
| ALE_AUTH_CONNECT | Denies new outbound TCP connections and non-TCP authorization, including UDP; no protocol restriction on the block | TCP, both addresses exactly 127.0.0.1, **remote** port 49152–65535 |
| ALE_AUTH_RECV_ACCEPT | Denies inbound TCP accept and incoming non-TCP authorization | TCP, both addresses exactly 127.0.0.1, **local** port 11434 or 49152–65535 |
| ALE_AUTH_LISTEN | Denies TCP listen; this layer does not by itself deny UDP binding | TCP, local address exactly 127.0.0.1, **local** port 11434 or 49152–65535; no remote predicate at LISTEN |

All six blocks exist for daemon, Whisper and SAPI paths. No IPv6 permit exists: IPv6 loopback and dual-stack/mapped traffic must remain denied for covered AppIds. Wildcard/LAN listeners do not satisfy the IPv4 permits. Whisper/SAPI have no permit. All actual runner activity escapes these image-specific blocks because the runner path is absent. See Microsoft's [ALE layer contract](https://learn.microsoft.com/en-us/windows/win32/fwp/ale-layers) and [dual-IP classification caveat](https://learn.microsoft.com/en-us/windows/win32/fwp/application-layer-enforcement--ale-).

## Demonstrated authorization gaps

1. **Unfiltered runner.** Receipt validation permits a different enrolled runner image, but neither installer nor verifier binds that image to six mandatory block filters. Fingerprint equality proves agreement with signed records, not semantic completeness. A signed empty/incomplete semantic policy must never become isolation evidence.
2. **Unrelated loopback relay.** A service at `127.0.0.1:55000` satisfies the daemon CONNECT permit whether it is a runner or an internet-forwarding proxy. No peer image, PID, token, ownership or lifetime predicate exists. The accept/listen exceptions also expose runner-range services to arbitrary local clients. The 11434 exception does not authenticate the gateway: any local process can call the daemon. These are static port-range permissions, not short-lived WFP sessions. A port number cannot prove a peer. The requested proof of unrelated-activity denial is therefore false for this implementation.
3. **Overbroad socket audit.** `VerifyProcessSockets` accepts an established IPv4 loopback row when either endpoint uses any ephemeral port, including an ordinary outgoing socket with a local ephemeral port and an unrelated remote service port. It does not map the peer tuple to an enrolled runner. A TCP/UDP snapshot cannot prevent later connections or transient activity between checks.
4. **Process race.** `VerifyOllama` checks daemon and enrolled descendants against an installation timestamp and receipt PID/creation/hash/command digests. However, the timestamp is taken **before** the transaction, not after commit. A process born during installation can satisfy it with earlier sockets. WMI descendant snapshots neither prevent future children nor retain exited/reparented children, prove inherited socket absence, or continuously detect PID/tree changes. Hashing an image on disk does not attest loaded memory or DLLs.

These gaps remain engineering blockers. This audit does not replace broad permits with another unproved range or add a no-children policy to the daemon.

## Arbitration and lifecycle

Weights 200 (permits) and 100 (blocks) select the first terminating match within this sublayer. Consequently a matching permit skips that sublayer's block. The basic BLOCK action is normally hard; an ordinary PERMIT is normally soft, so another sublayer may still block permitted traffic. A hard permit higher in arbitration or a callout changes the analysis. Maximum sublayer weight alone is not a complete effective-policy proof. The corrected 0x8 test catches one class of competing hard permit; it does not analyze every callout, redirect/injection layer or future policy change. Enumeration observes readable snapshots, not permanent exclusive ownership. Microsoft's [arbitration rules](https://learn.microsoft.com/en-us/windows/win32/fwp/filter-arbitration) and [enumeration access/snapshot contract](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/fwpmk/nf-fwpmk-fwpmfiltercreateenumhandle0) are the reference.

Persistent objects and boot-time objects have distinct lifecycles. The old flag confused them. A corrected persistent flag alone does not promise protection before BFE startup, while BFE is unavailable, or across provider/service enablement changes. The provider has no enrolled auto-start service identity. Reboot/BFE/provider-state behavior and DISABLED flags require independent qualification; see [WFP object management](https://learn.microsoft.com/en-us/windows/win32/fwp/object-management). Existing sockets must be eliminated by controlled quiescence and restart; neither installing filters nor a recent process timestamp is accepted as proof of cleanup.

## Child restrictions and real voice launch identities

`agent_audio` constructs `WindowsSpeechRunner(require_child, restrict_children=True)` for Whisper and SapiHost. `WindowsJob` uses ACTIVE_PROCESS_LIMIT=1, KILL_ON_JOB_CLOSE, the creation-time JOB_LIST attribute, a three-pipe handle allowlist, CHILD_PROCESS_RESTRICTED=1, suspended creation and resume. These restrictions apply to each speech executable, not to the parent desktop agent or external Ollama daemon. Applying ACTIVE_PROCESS_LIMIT=1 to the daemon would prevent legitimate `llama-server.exe` creation. No daemon supervisor currently enforces an approved future-child image set before execution; Ollama's own runner Job does not supply application-owned authorization.

`CreateProcessW` inherits the caller's primary token: the speech children are **not LPAC**, and no new restricted user/network identity is created by the Job. WFP AppId rules cover exact image paths across users, rather than the owner SID (which only controls BFE read permissions). The voice verifier checks an enrolled **path before process creation**, not the future child's token/PID/creation/socket identity. It does not prove that receipt filters cover that path. The Python SAPI fallback uses the interpreter image, which the legacy policy does not block; `VerifyVoice` rejects this fallback as unenrolled rather than safely confining it. Production must require the dedicated enrolled SapiHost. In-process SAPI COM libraries share its image identity, but any out-of-process COM broker is a separate unproved identity. No actual audio/COM activation or network-denial test was performed.

## Installation, rollback and partial failure

The old code deletes/recreates known policy in a BFE transaction, then calls `FwpmEngineSetSecurityInfo0` **inside that transaction**. Microsoft's [access-control contract](https://learn.microsoft.com/en-us/windows/win32/fwp/access-control) prohibits these calls inside explicit transactions. The handoff's atomic policy-plus-ACL claim is invalid. Read access on the engine also does not automatically grant read/enum rights on existing containers and unrelated protected objects.

The old post-commit competing-sublayer check could return exit 2 after policy was already installed; post-commit enumeration failure could also report failure with filters retained. Pre-commit failure attempts an abort, but abort results are ignored. No durable recovery journal or exact previous-policy/ACL baseline exists. Reinstallation is replacement, not a verified restart protocol. Build hashes from the earlier handoff must not authorize changed sources.

Installation now rejects **all callers, including administrators**, with `WFP_POLICY_NOT_COMMISSIONABLE` before any BFE access. Plan output exposes binary paths, port direction and corrected flags, with a denial marker. No privileged calls were exercised.

Legacy removal remains separately authorized administrator work. It now propagates enumeration/filter deletion errors instead of silently ignoring them. It no longer removes engine read ACEs: the old SID-less path could remove every domain/local-user matching read ACE, and even a supplied SID cannot prove ACE ownership without a baseline. Output explicitly says `engine_acl_restored=false`. Remaining read ACLs require separately reviewed baseline recovery; removal is not a full system rollback. Revoking policy while runtimes are alive removes their confinement, so stop and independently confirm process/socket quiescence first. Transaction abort/commit and deletion behavior have not been exercised against live BFE.

## Live chat and paid-request proof

`Start-LiveAssistant.ps1` supplies `--live-chat`; `Start-UnifiedAssistant.ps1` supplies `--unified-chat`. `api/listener.py` selects `load_live_chat_settings`, which merges `enable_live_chat=True` over dotenv values. **`ENABLE_LIVE_CHAT=false` is a default, not a master kill switch for these explicit launchers.** Thus `live_chat=True` is real capability status, not merely a cosmetic diagnostic. This behavior is unchanged and now explicitly regression-tested with a synthetic dotenv containing false for both loader modes. No real `.env` or credentials were read in this audit.

Startup/status/pairing do not themselves dispatch a paid request. However, a paid request **can** occur in these modes if valid credentials, authenticated owner pairing, an approved profile, eligible content, a fresh context-bound single-use consent, available budget/durable reservation and clear stop/billing gates all hold. Fake-provider tests prove zero sends for missing/expired/tampered/replayed consent and one adapter send after valid consent, with ledger checks and no fallback. They prove reachability of the paid path without spending money; they do not prove that historical launch sessions made zero calls. Avoid both live/unified launchers during offline commissioning preparation. Ordinary disabled settings reject live consent/messages. Local inference admission remains denied independently.

## Changes and verification

- `native/policy-verifier/Qualification.cs`: unconditional release gate before runtime admission; audit observations also cannot return success after matching receipts.
- `native/policy-verifier/Program.cs`: separate audit dispatch, retaining read-only diagnostics and strict query/error protocol.
- `native/policy-verifier/WindowsInspection.cs`: correct persistence and action-right flags; its effective-isolation method remains diagnostic behind the unconditional gate.
- `native/policy-enforcer/Program.cs`: unconditional install refusal, explicit uncommissionable diagnostic plan with image/port/flags, safer legacy removal error handling and no unowned engine-ACE deletion.
- `tests/integration/test_policy_verifier_executable.py`: build real verifier/enforcer/SapiHost; test all five denied admission operations, audit denial, compiled SDK constants/release gate, complete six-layer legacy matrix, exposed missing runner/range gap and install refusal before admin/BFE access. SapiHost receives invalid input only, before COM/audio initialization.
- `tests/integration/test_live_browser_chat.py`: synthetic false dotenv override for live and unified modes, retaining fake transport/consent/budget tests.
- `docs/phase-2/POLICY_VERIFIER_COMMISSIONING.md` and `docs/phase-2/PERSONAL_LAPTOP_RUNTIME_ACCEPTANCE_HANDOFF.md`: prominent superseding audit notices.
- `docs/reports/WFP_PRECOMMISSIONING_SECURITY_AUDIT.md`: this new report, exact images/hashes, findings, checks and revised administrator prerequisites. No dependencies or lockfile changes.

Exact executed test results follow. Live sink, restart, privileged installation/rollback, per-model process identity and actual voice-token network tests remain **NOT RUN**. The historical `668 passed, 1 skipped` is not a result of this audit.

### Executed checks

All commands use the existing environment, without dependency installation:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/integration/test_policy_verifier_executable.py tests/integration/test_live_browser_chat.py tests/integration/test_unified_chat.py tests/integration/test_local_network_isolation.py tests/unit/test_runtime_policy_verifier.py tests/unit/test_config.py -q -k 'not unified_launcher_start_pair_and_clean_stop' -rs
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m ruff format --check src tests
.\.venv\Scripts\python.exe -m mypy src
git diff --check
git diff --cached --check
```

The final combined focused run passed **145 tests, 16 skipped, 2 deselected in 23.48s**, exit 0. Fifteen skips require opt-in real browser/listener fixtures; one real LPAC fixture was blocked at PROFILE (`0x80070057`). The two deselections are PowerShell launcher integration cases. An earlier run including them produced **143 passed, 16 skipped, 1 failed in 33.32s**: the Windows PowerShell case was denied by host execution policy because the generated fixture was unsigned. Its PowerShell 7 counterpart passed that run. No execution-policy bypass or system setting change was attempted.

The first compiled-constant probe used `Assembly.LoadFrom`, which failed on a sandbox path containing `#`: that intermediate run had **142 passed, 16 skipped, 2 deselected, 1 failed in 22.45s**. Loading the same locally built assembly bytes corrected the test; subsequent runs passed. The added positive-send regressions use fake provider transports and synthetic credentials. Native binaries are compiled in temporary test directories; the SAPI negative test exits before COM activation. Existing cached/protected executables are not replaced by these source edits and must not be treated as updated builds.

Ruff lint, format check (115 files), mypy (80 source files) and both Git whitespace checks passed. The native suite was rerun after the final deletion-error correction; its result is recorded in the final verification addendum below. Pytest emitted its pre-existing unset `asyncio_default_fixture_loop_scope` deprecation warning. No full-suite 668-test rerun is claimed. No staging, commits, pushes, merges, elevation, WFP installation/removal, networking configuration, physical audio or paid requests occurred. Dependencies and `uv.lock` are unchanged.

Final native verification after the deletion-error correction: `.\.venv\Scripts\python.exe -m pytest tests/integration/test_policy_verifier_executable.py -q` — **12 passed in 4.93s**, exit 0. Ruff lint/format and mypy were rerun successfully after the final test edits; Git whitespace checks passed with an unchanged empty index. Windows line-ending conversion notices are informational. No broader rerun was necessary for this native-only correction.

## Updated administrator commissioning instructions

1. **Current build: STOP before elevation.** Do not run `Install-LocalIsolationPolicy.ps1`, install the enforcer, provision admission receipts or enable local inference/physical voice. Correct constants and passing tests are insufficient. Retain disabled capabilities. No administrator authorization is requested by this audit.
2. Prepare a reviewed enforcement design/ADR: pin all daemon/runner/speech images and DLL sets in protected locations; supervise creation before execution; allow legitimate runner children but deny unapproved images before they run. Resolve SAPI helper/COM identities. Require semantic filter-to-image coverage independently of receipt fingerprints.
3. Replace broad loopback ranges and unauthenticated gateway access with a demonstrably peer-bound IPC boundary. Exact ports alone are insufficient because of port reuse/substitution. The design must address daemon-to-runner and gateway-to-daemon authorization, continuous lifetime/identity binding, handle inheritance, cancellation and restart. This is a proposal requiring review, not implemented enforcement.
4. Implement/review transactional filter installation separately from ACL changes using an exact protected baseline, durable journal, compensation/recovery, preflight arbitration and unambiguous committed/failed/retained-policy status. Establish provider/service/reboot behavior and retain fail-closed admission until proof exists. Do not attempt ad hoc engine-wide ACL restoration.
5. Only after those changes and offline regression review, prepare exact binary/source hashes, intended SID/token/session identities, before/after filter matrix, approved endpoints and baseline/recovery procedure for a separate owner authorization. Quiesce all matching processes before installation; start fresh controlled instances only after committed policy and ACL postconditions are independently verified.
6. Under that future explicit authorization, qualify actual daemon and each model runner plus exact Whisper/SapiHost launch identities against reachable owner-controlled IPv4/IPv6 TCP/UDP sinks, LAN/DNS, low/high-port loopback relays, spoofed gateway/runner peers and inbound attempts. Test wildcard/dual-stack binds, early/pre-existing sockets, policy drift, future-child attempts, DLL/image changes, BFE restart/reboot, cancellation, partial installation and rollback. Positive controls must establish sink reachability. No microphone/speaker use is required for the network fixture; physical VOICE-02 remains separately authorized.
7. Keep admission disabled on any inconclusive case. Only independently reviewed successful effective-enforcement evidence may justify removing the unconditional release gate in a later change. Model screening, HW-01, native transport decisions and physical VOICE-02 remain separate gates.
