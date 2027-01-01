# Policy verifier build and personal-host commissioning

## Recommended Phase 2 Commissioning Workflow (ADR-0009, 2026-12-18)

Production Phase 2 runtime uses direct LPAC `DirectWorker.exe` (`direct_chat_manifest` + `direct_isolation`) and standalone decoupled voice verification (`voice_qualification`, `voice_ready`, `voice_child`) rather than the blocked legacy Ollama WFP path. Legacy Ollama WFP commissioning remains intentionally uncommissionable and must never be installed.

Use the single repository preflight and personal-laptop commissioning workflow:

~~~powershell
# 1. Inspect dependencies, artifact pins vs untrusted candidates, models, enrollment, and voice readiness (read-only, zero .env secret reads)
.\.venv\Scripts\python.exe scripts/provision_runtime.py --preflight
pwsh -NoProfile -File .\scripts\Commission-PersonalLaptop.ps1 -Mode Preflight

# 2. Non-elevated staging: builds PolicyVerifier.exe and writes templates + SHA-256 inventory to commissioning-staging/
pwsh -NoProfile -File .\scripts\Commission-PersonalLaptop.ps1 -Mode Stage -DirectModel qwen2.5:1.5b-instruct-q4_K_M -VoiceModel ggml-tiny.en.bin

# 3. Owner signing (offline owner cert): generate owner-signed CMS .p7m receipts + direct.json / voice-enrollment.json + evidence/*.json

# 4. Elevated Administrator console on personal laptop ONLY:
# pwsh -NoProfile -File .\scripts\Commission-PersonalLaptop.ps1 -Mode Install -OwnerCertificate <path\owner.cer> -OwnerCertificateSha256 <64-hex>

# 5. Standard-user verification & rollback (Admin):
# pwsh -NoProfile -File .\scripts\Commission-PersonalLaptop.ps1 -Mode Verify
# pwsh -NoProfile -File .\scripts\Commission-PersonalLaptop.ps1 -Mode Rollback
~~~

---

> See [Priority 2 remediation](../reports/PRIORITY_2_SECURITY_REMEDIATION.md) for current cloud authorization precedence, explicit partial/unknown cleanup outcomes and verification. No installation authorization is requested; [proposed ADR-0008](../adr/0008-proposed-wfp-runtime-boundary.md) awaits review.

> **2026-12-16 security audit: installation blocked.** The current enforcer refuses installation even as administrator; verifier admission always denies. The [precommissioning audit](../reports/WFP_PRECOMMISSIONING_SECURITY_AUDIT.md) supersedes installation/rollback guidance below. Missing `llama-server.exe` coverage, unrelated loopback relay authorization, incorrect legacy flags, and invalid in-transaction ACL updates prevent commissioning. Do not elevate or provision runtime receipts using this procedure. Build and read-only inspection remain available; complete the audit's engineering prerequisites before requesting owner authorization.

## Readiness

The repository now contains the C# source for PolicyVerifier.exe. It audits Windows host identity, signed owner decisions, executable/model hashes, listener and runner identity, command-line drift and live BFE filter records. **The current WFP observation backend denies admission.** Matching ALE filters cannot establish coverage of other effective callouts, earlier flows, local relays, inherited handles or future children. Whisper's existing launch hook also presents a path before the target token exists. This version cannot prove confinement of that future child. A matched audit ends with EFFECTIVE_ISOLATION_UNPROVEN. No company policy was installed or changed. [WFP operation](https://learn.microsoft.com/en-us/windows/win32/fwp/basic-operation) · [Filter arbitration](https://learn.microsoft.com/en-us/windows/win32/fwp/filter-arbitration)

## Build and verify

Use existing Python 3.12+ and Windows x64 with .NET Framework 4.8. The build specifies C# 5, x64, optimization and framework references. It downloads nothing. Run from the checkout.

~~~powershell
.\.venv\Scripts\python.exe scripts/build_policy_verifier.py
$verifier = (Resolve-Path .\.pytest_cache\policy-verifier-build\PolicyVerifier.exe).Path
Get-FileHash -Algorithm SHA256 -LiteralPath $verifier
& $verifier --host-id-v1
& $verifier --hash-file-v1 $verifier
~~~

Retain the exact reviewed executable, its hash and compiler/source revision. The inbox compiler can vary PE timestamps and module identities. The procedure reproduces the inputs and commands, with the hash binding the actual output.

Use --inspect-process-v1 followed by a PID to collect its creation identity and exact image hash. Use --command-digest-v1 followed by a PID to hash the WMI command line without printing it. Use --inspect-filter-v1 followed by a WFP filter GUID to fingerprint its layer, sublayer, flags, provider, weights, action, context and supported condition values. Missing BFE read access, disabled filters, callout actions and unsupported condition encodings fail closed. [Windows TCP listener identity](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable) · [BFE access control](https://learn.microsoft.com/windows/win32/fwp/access-control) · [WFP filter structure](https://learn.microsoft.com/windows/win32/api/fwpmtypes/ns-fwpmtypes-fwpm_filter0)

## Protected commissioning

After separate owner approval on the personal laptop, use an authorized administrator console to install the reviewed build and public owner certificate. On a new install, the script creates a protected ProgramData directory, grants SYSTEM and Administrators full control, grants Users read/execute access, verifies the copied hashes and refuses to overwrite existing enrollment. It does not change WFP, launch a daemon, install a certificate or elevate.

~~~powershell
& .\scripts\Initialize-PolicyVerifier.ps1 -Executable $verifier -ExecutableSha256 $reviewedHash -OwnerCertificate $ownerPublicCer -OwnerCertificateSha256 $reviewedCertificateHash
$policy = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'AI-Assistant\Policy'
Get-Acl -LiteralPath $policy, (Join-Path $policy 'PolicyVerifier.exe'), (Join-Path $policy 'owner.cer') |
    Select-Object Path, Owner, AccessToString
~~~

Keep the owner's private signing key out of Git and the runtime account. Store the private reports as evidence\<sha256>.json in the protected folder. Create a schema-1 receipt with host SHA-256, operation, subject, configuration digest, the distinct report digests, the live filter records and the runtime-specific fields below. Use UTC timestamps formatted yyyy-MM-ddTHH:mm:ssZ and a lifetime of seven days or less. Sign the exact receipt bytes as attached CMS with the owner certificate pinned as owner.cer. Install it as <operation>-<sha256-of-UTF8-subject>.p7m. Authorizing a runtime requires a new receipt after configuration or identity changes.

- Model operations are ollama_screening and ollama. Both require owner_decision, local_net_01_report and local_net_02_report. Production alone additionally requires hw_01_report. Bind process_id, process_created, command_sha256, executable path/length/SHA-256, and the exact runners with PID, creation time, image path, SHA-256 and command-line digest. Specify model_store, manifest_sha256 of the installed manifest and model_artifact of the one model layer. The verifier hashes every blob in the installed manifest.
- Voice operations are voice_qualification, voice_ready and voice_child. Qualification requires the two network reports and owner authorization. Normal readiness and child admission also require voice_02_report. Use voice as the qualification/readiness subject, or the exact canonical image path for a child. Use the existing voice-enrollment.json schema. The verifier independently hashes the selected English model, CLI, exact companion DLL set and enrolled speech executable. The requested configuration digest binds the exact protected enrollment bytes. The verifier opens no audio devices.
- Filters are an array of key and sha256 records. The network_policy digest is the SHA-256 of the compact UTF-8 JSON map of canonical lower-case GUIDs to live fingerprint strings, sorted by GUID. The independently observed conditions and action must match.

Example signing commands for an authorized personal owner session, using an existing signing certificate and private key. Keep receipt files and report contents private.

~~~powershell
Add-Type -AssemblyName System.Security
$signingCertificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$ownerThumbprint"
$content = [Security.Cryptography.Pkcs.ContentInfo]::new([IO.File]::ReadAllBytes($receiptJson))
$message = [Security.Cryptography.Pkcs.SignedCms]::new($content, $false)
$message.ComputeSignature([Security.Cryptography.Pkcs.CmsSigner]::new($signingCertificate))
[IO.File]::WriteAllBytes($privateReceiptP7m, $message.Encode())
~~~

Read-only audit using a private query file containing nonce, operation, subject and digest. Exit 1 is expected even after matching observations. The stdin client uses a short deadline. Full blob hashing or denied WMI/BFE access also fails closed.

~~~powershell
Get-Content -Raw -LiteralPath $privateQuery |
    & (Join-Path $policy 'PolicyVerifier.exe') --audit-stdin-v1
~~~

## Operating-system qualification and rollback

A deployable enforcement policy is pending. Before authorizing one, commission a default-deny boundary covering the daemon and future runners, with only the exact approved Ollama gateway loopback flow. Whisper and SAPI require no network. Cover IPv4, IPv6, DNS, LAN, relays and proxies. Capture effective OS policy and actual process/token/Job identities privately under the separately authorized Windows administrator scope. A policy installer mechanism that establishes these properties for the chosen runtime is still required. There is no authorized firewall installation command in this package.

~~~powershell
netsh wfp show state file="$privateEvidenceDirectory\wfpstate.xml"
& $verifier --inspect-filter-v1 $reviewedFilterGuid
~~~

Use owner-controlled reachable test sinks. First confirm a permitted control can reach each sink. Exercise both negative directions from the exact enrolled runtime and runner tree, plus Whisper and SAPI under their real launch identities. Capture OS enforcement evidence and no deliveries at the sinks. Confirm only the intended gateway loopback works, including after a restart. Verify cancellation, unload and process-tree cleanup. A generic LPAC fixture or a firewall export alone does not satisfy these checks.

If identity or policy drifts, keep production closed, stop the controlled test workload and revoke its private receipts. Restore an owner-approved policy baseline only through the administrator's existing change procedure. For a verifier upgrade, archive the protected original directory outside the install path under administrator control, verify the new hashes and recommission. The initializer never deletes or replaces an enrollment.

## Separate screening and production

The screening command emits frozen requests and a scope digest. Its admission path checks the typed screening proof separately from production and requires no HW-01 result. The corresponding voice qualification preflight requires the isolation and owner evidence without requiring VOICE-02. Both remain denied by the current WFP backend. No scoring or physical device access occurs in these commands.

~~~powershell
.\.venv\Scripts\python.exe -m ai_assistant.llm.screening tests/fixtures/local_model_screening_v1.json --model qwen3:0.6b-q4_K_M --cpu-threads 3 --context 4096
.\.venv\Scripts\python.exe -m ai_assistant.llm.screening tests/fixtures/local_model_screening_v1.json --model qwen3:0.6b-q4_K_M --cpu-threads 3 --context 4096 --check-admission
.\.venv\Scripts\python.exe -m ai_assistant.voice.enrollment --check-qualification
~~~

Keep production OpenAI-compatible Ollama transport in place pending the [proposed ADR-0006 amendment](../adr/0006-proposed-native-ollama-transport.md). Do not send the native screening request plan outside ModelGateway.

## Model procurement

No candidates were downloaded. Preserve the existing Qwen models and Whisper artifacts. After approved personal-host provisioning setup, pull only the three reviewed candidates from the official registry. Keep the approved proxy and TLS settings and keep provisioning outside the secured inference daemon.

~~~powershell
ollama pull qwen3:0.6b-q4_K_M
ollama pull qwen2.5:0.5b-instruct-q4_K_M
ollama pull gemma3:1b-it-q4_K_M
@'
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import LOCAL_SCREENING_PROFILES
root = default_model_store()
assert root is not None
for profile in LOCAL_SCREENING_PROFILES[:3]:
    print(profile.model, inspect_inventory(root, profile.model, hash_blobs=True))
'@ | .\.venv\Scripts\python.exe -B -
~~~

Record the complete installed manifests and every verified blob digest in private acceptance evidence. Priority 2B remains blocked on a verified enforceable runtime boundary and separate owner authorization.

## Implementation handoff

| Files | Change |
| --- | --- |
| `native/policy-verifier/Program.cs`, `Qualification.cs`, `WindowsInspection.cs` | Native query handling, protected owner decisions, host and runtime observation, BFE fingerprints and fail-closed admission. |
| `scripts/build_policy_verifier.py`, `scripts/Initialize-PolicyVerifier.ps1` | Offline build and owner-authorized protected installation procedure. |
| `src/ai_assistant/runtime/policy_verifier.py` | Strict nonce-bound request and response handling, including explicit denials. |
| `src/ai_assistant/llm/runtime_admission.py`, `src/ai_assistant/llm/screening.py` | Separately scoped screening preflight and production qualification. |
| `src/ai_assistant/voice/enrollment.py` | Separately scoped VOICE-02 preflight and normal voice admission. |
| `tests/integration/test_policy_verifier_executable.py`, `tests/unit/test_runtime_policy_verifier.py` | Built-executable integration and protocol, drift, identity and qualification regression coverage. |
| `docs/adr/0006-proposed-native-ollama-transport.md`, `docs/phase-2/POLICY_VERIFIER_COMMISSIONING.md` | Owner decision record, build and personal-host qualification runbook. |

The Windows x64 executable built successfully with SHA-256 `2042806bb72358bb549ac38c9a73c214889acc9bcd47da5f32678e098fc8d24f`. The focused pytest run passed 120 tests, covering the real verifier, screening, HW-01 benchmark plumbing, voice and Phase 2 integration. Ruff lint and formatting, mypy, offline `uv lock --check`, and both staged and unstaged Git whitespace checks passed. No dependency or lockfile changes were needed.

The company console ran at Low integrity. Disposable native IPC testing requires an authorized medium-integrity console and remains open. The build and commissioning instructions are ready for review. Production commissioning still needs a verifiable enforcement boundary, owner-authorized installation and enrollment on the personal laptop, and actual-runtime isolation tests against reachable control sinks. Complete the existing HW-01 and VOICE-02 acceptance gates before enabling their respective production paths. The proposed transport requires a separate ADR decision.
