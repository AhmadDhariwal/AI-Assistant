# Functional runtime integration handoff

The application-side integration is on `feature/P2`. The company checkout has no commissioned Windows policy verifier or protected voice enrollment. It remains an offline development host. The personal laptop remains the acceptance host.

## Functional readiness

| Mode | What the frontend exposes | When Send works | Voice |
| --- | --- | --- | --- |
| Mock | Synthetic development label, conversation modes, Stop, copy, system health | A draft in the paired, idle mock conversation | Add `-SyntheticVoice` for the disposable capture, transcript preview, confirmation and simulated playback lifecycle |
| Ollama | Always-visible Local selector in Ollama mode. Installed, unqualified, missing, unavailable and ready are distinct. Unavailable options have explanations. | One authorized ready local profile for text, or an exact offline skill. System health works independently. | `-LocalVoice` requests the qualified native bridge |
| Unified | Local and Cloud groups, explicit selection, exact model label and cloud consent | A selected ready local profile, or a selected authorized cloud profile with turn consent. A failed local turn never switches providers. | `-LocalVoice` requests the same bridge. Audio stays local. Only a reviewed transcript can be sent to a selected cloud provider with consent. |
| Native voice on the company checkout | Installed artifacts can be detected. Protected enrollment, runtime isolation evidence and native IPC readiness are outstanding. | Text follows the selected provider rules above. | The app and agent composition exists. Microphone and speaker remain disabled here. |

Previously the browser hid the selector when the set of admitted profiles was empty. This concealed the cause of disabled Send. The browser now renders requested provider modes independently of readiness. The guarded background action and task policy still handle system health. The pre-existing listener did not answer the sandbox's loopback requests during this turn. The diagnosis uses product source and authenticated disposable application tests.

## Runtime boundary

The listener supplies a standard-user verifier client to ModelGateway. It resolves `%ProgramData%\AI-Assistant\Policy\PolicyVerifier.exe` through the Windows known-folder API, verifies administrator/system ownership and rejects nonprivileged write permissions on the managed directories and executable. It invokes a fixed read-only protocol over bounded pipes. Each request carries a fresh nonce, operation, subject and configuration digest. Replies must echo them and carry current, expiring evidence. An ordinary JSON file, environment flag, listener response or browser selection cannot authorize inference.

Before entering a local model turn and before sending, the application requires a matching owner decision, LOCAL-NET-01 and LOCAL-NET-02 evidence, the reviewed artifact and a qualified hardware record. It independently reads Windows IPv4 and IPv6 listener tables, requires the enrolled PID to own the only port 11434 listener on 127.0.0.1, and checks the creation time and executable image of the listener and reported runners. It rechecks during generation and before persisting the response. The commissioned verifier still has to verify immutable model inventory, executable and runner digests, and the **effective** WFP policy. The code supplies the client and local cross-checks. This repository contains no commissioned `PolicyVerifier.exe`, and no positive production attestation was generated here. [Windows TCP owner tables](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable) · [Windows Filtering Platform](https://learn.microsoft.com/en-us/windows/win32/fwp/)

After owner authorization, the administrator must commission an approved verifier at that exact location. The normal app uses no admin rights. The verifier accepts one UTF-8 JSON request on stdin using `--verify-stdin-v1`, writes one bounded JSON response on stdout, and exits. It must never install policy, alter the daemon, launch children, or send prompts. Contract types are `Query` and `Reply` in `runtime/policy_verifier.py`, `OllamaEvidence` in `llm/runtime_admission.py` and `VoiceEvidence` in `voice/enrollment.py`. Revoke or deny if the live host, listener, runner tree, trusted executable or installed configuration changes. Record effective WFP policy and observed test traffic, including external IPv4/IPv6, DNS, LAN, proxy/relay denial and the narrow loopback grant. Job containment and application settings remain complementary controls.

## Audio and IPC

The opt-in production listener loads the private administrator-owned `voice-enrollment.json` alongside the verifier. Its schema pins the v1.8.4 artifact directory, executable, exact companion DLL names and SHA-256 values, one English model, microphone endpoint, local SAPI voice and local output endpoint. The schema binds the existing two-thread, 20-second transcription and 30-second playback bounds. The verifier must bind both network reports, VOICE-02 and owner authorization to the exact enrollment digest. The digest is also bound into the mutually authenticated agent bootstrap. The agent builds WASAPI, Whisper and SAPI adapters using the enrolled record. It verifies the exact installed comtypes version and rechecks the policy for every speech child. Capture and PCM stay in the agent, with in-memory Whisper WAV and no raw audio or transcript files. The core keeps the existing separate lease, recording, transcription, response and playback cancellation paths. On loss of qualification it stops the active voice work. The protected enrollment must be supplied outside Git.

The native pipe opens failed at access error 5 under the observed Low-integrity token (RID 4096), including with the older broader test mask. NTFS/pipe ACLs were not relaxed. The agent now validates the standard-user console peer before it attempts the pipe. A medium-integrity, non-elevated personal console is required for a positive same-user native connection and Job cleanup result. The company environment also denied junction creation and Windows PowerShell 5.1 script execution. Edge and Chrome fixture processes exited before DevTools was ready. A separate blank-page headless Chrome diagnostic also exited before DOM output, with exit code 2147483651. Browser sandbox, firewall and policy remained intact. [Windows integrity enforcement](https://learn.microsoft.com/en-us/windows/win32/secauthz/mandatory-integrity-control) · [Named pipe access rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)

## Startup and personal-host provisioning

Run these commands in PowerShell from the synchronized checkout. Use the normal launcher token and pairing flow. Keep only one listener on standard port 8000.

```powershell
& .\scripts\Start-LocalAssistant.ps1
& .\scripts\Start-LocalAssistant.ps1 -SyntheticVoice
& .\scripts\Start-OllamaAssistant.ps1
& .\scripts\Start-UnifiedAssistant.ps1
& .\scripts\Start-LiveAssistant.ps1
# Only after personal-host authorization, verifier commissioning and enrollment
& .\scripts\Start-OllamaAssistant.ps1 -LocalVoice
& .\scripts\Start-UnifiedAssistant.ps1 -LocalVoice
```

The two existing Qwen 2.5 model inventories were rehashed, including every one of the six local blobs for each. Their weight and reviewed upstream manifest digests matched the enrolled registry. The three primary candidates were absent. Company download authorization was not established and no candidates were downloaded. The company checkout already has comtypes 1.5.0, Whisper v1.8.4 at the candidate path and both English model files. No voice dependencies were downloaded or installed.

On the personal host, after separate owner and policy approval for the official registry, use the approved provisioning daemon with the company's normal proxy and TLS policy where applicable. Keep the standard runtime locked while provisioning. Do not remove the existing models.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
ollama pull qwen3:0.6b-q4_K_M
ollama pull qwen2.5:0.5b-instruct-q4_K_M
ollama pull gemma3:1b-it-q4_K_M
```

With the exact candidate files present, record full inventory digests using the approved personal environment. Review the manifests for remote descriptors and confirm no extra identities participate in the qualified runtime. Perform the separately approved native IPC, LOCAL-NET-01/02, HW-01 and VOICE-02 procedures before enabling actual use.

```powershell
@'
from ai_assistant.llm.ollama_inventory import default_model_store, inspect_inventory
from ai_assistant.llm.profiles import LOCAL_SCREENING_PROFILES
root = default_model_store()
assert root is not None
for profile in LOCAL_SCREENING_PROFILES[:3]:
    print(profile.model, inspect_inventory(root, profile.model, hash_blobs=True))
'@ | .\.venv\Scripts\python.exe -B -
```

## Transport decision for the owner

Retain ADR-0006 production `/v1/chat/completions` pending an approved amendment. The current compatibility adapter sends bounded generation, temperature and top-p. Actual approved resource configuration and cancellation depend on the commissioned verifier and enrolled runtime bounds. Proposal for approval is to allow native `POST /api/chat` only on the existing fixed loopback gateway through ModelGateway, with exact enrolled tags and typed `num_ctx`, `num_thread`, `num_gpu=0`, `num_predict`, `think:false` for supported tags and `keep_alive:0`. Require independently observed unload and process-tree quiescence on cancellation. Keep provisioning verbs and unverified tool calls unavailable. This package does not change the accepted production endpoint. [Ollama compatibility limitations](https://docs.ollama.com/api/openai-compatibility#setting-the-local-context-size) · [Native chat parameters](https://docs.ollama.com/api/chat)

The offline screening command builds the exact reviewed native request plan and workload digest. It performs no inference. Use the existing HW-01 collector for separately authorized runs after commissioning and threshold approval. Candidate quality and performance remain unscored.

```powershell
.\.venv\Scripts\python.exe -m ai_assistant.llm.screening tests/fixtures/local_model_screening_v1.json --model qwen3:0.6b-q4_K_M --cpu-threads 3 --context 4096
```

Synchronize only the reviewed unstaged integration changes and the separately staged Priority 2A changes as the owner directs. Exclude machine enrollments, provider keys, databases, private reports and model blobs. No dependency or lockfile edits are required. The USD 30 monthly cap, USD 27 operational ceiling, USD 3 reserve, explicit cloud consent and zero automatic fallback are preserved.

## Verification

| Check | Result |
| --- | --- |
| `python -m pytest -q tests --basetemp <scratch> -ra --tb=short` | 598 passed, five failed, 52 skipped. Three Windows PowerShell 5.1 script authorizations, the native Low-integrity pipe connection and junction creation were denied. Existing privilege and opt-in skips remain visible. |
| Focused voice, local provider, integration and policy tests | 100 passed, two PowerShell 5.1 authorization failures and two opt-in Chromium skips. The final standalone policy/listener suite separately passed nine tests. |
| Disposable synthetic listener on an ephemeral loopback port | Passed actual HTTP pairing, status, capture, transcript preview, edited confirmation, conversation response and simulated playback. The owned Python listener shut down with exit 0. |
| `P104_RUN_BROWSER_FIXTURE=1` and `python -m pytest -q tests/integration/test_local_ollama_chat.py -k real_chromium` | Two failed before DevTools startup, with process exit 4294930433. No browser assertions ran. |
| `node --check src/ai_assistant/api/web/chat.js` and `node --test tests/unit/voice_browser.test.cjs` | Exit 0. Seven browser-script tests passed. |
| `ruff check src tests`, `ruff format --check src tests`, `mypy src` | Exit 0. Both PowerShell hosts parsed the launchers with exit 0. |
| `uv lock --check --offline --no-cache --python .venv/Scripts/python.exe`, Git whitespace checks and `git fsck --no-dangling` | Exit 0. The existing staged index SHA-256 remained `5ae52d5fc9205adda6b6a58665f9f467bc6a72f8aa4e4da48045af0ce2c353fc`. |

No model inference, paid provider calls, physical audio, desktop mutation, company policy changes, downloads, staging, commits, pushes or merges occurred.

## Integration diff

| Area | Files relative to the repository |
| --- | --- |
| Launchers | `scripts/Start-LocalAssistant.ps1`, `scripts/Start-OllamaAssistant.ps1`, `scripts/Start-UnifiedAssistant.ps1` |
| API, listener, frontend | `src/ai_assistant/api/__main__.py`, `app.py`, `listener.py`, `schemas.py`, `services.py`, `web/chat.js`, `web/index.html` |
| Agent and audio | `src/ai_assistant/desktop/__main__.py`, `supervisor.py`, `src/ai_assistant/voice/bridge.py`, `enrollment.py`, `synthetic.py` |
| Model and verification | `src/ai_assistant/llm/gateway.py`, `runtime_admission.py`, `screening.py`, `src/ai_assistant/runtime/policy_verifier.py`, `windows_listener.py`, `src/ai_assistant/storage/ownership.py` |
| Tests | `tests/integration/test_p2_integration.py`, `test_voice_conversation.py`, `tests/unit/test_runtime_policy_verifier.py`, `voice_browser.test.cjs` |
| Handoff | `docs/phase-2/FUNCTIONAL_RUNTIME_HANDOFF.md` |
