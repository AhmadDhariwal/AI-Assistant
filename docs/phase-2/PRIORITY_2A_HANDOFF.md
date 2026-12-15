# Priority 2A model, runtime and frontend handoff

Priority 1 is present on `feature/P2` at `3f05c8b`. The reviewed silence gate, named-pipe permissions and Job Object changes were preserved. This package adds offline development coverage. Actual inference, audio, security qualification and Priority 2B require separate acceptance.

## Local chat and provider selection

Local browser turns now include an application-owned system message naming the exact Ollama model. It asks for concise replies, source honesty, uncertainty, clarification and no unsupported access or action claims. It passes through the same scoped content grants as conversation history. The gateway uses the existing bounded history, same-model provenance and zero-fallback route. The compatibility request explicitly sets temperature 0.2, top-p 0.9, bounded generation and zero retries. The prompt reduces incentives to guess. It cannot verify a small model's factual accuracy, recency or instruction-following on its own. Anthropic's research uses “Claude Opus 5” as a model name and dates it by internal release, which leaves public availability a separate question. [Anthropic research](https://www.anthropic.com/research/working-papers/2026-04/recursive-self-improvement-and-the-pace-of-ai-progress.pdf#page=2) · [Ollama compatibility fields](https://docs.ollama.com/api/openai-compatibility)

The browser shows exact model tags and separates inventory from selectable profiles. Unified mode requires an explicit model choice. Paid turns still require an explicitly selected qualified provider, per-turn consent, privacy screening and the existing durable ledger. The USD 30 monthly cap, USD 27 operational ceiling and USD 3 reserve are unchanged. Auto routes exact offline commands and otherwise uses the selected model. Conversation keeps text in a model turn. Action follows the existing task policy. The system health button submits the existing direct skill without attaching a provider, spending money or disturbing the current draft. The composer handles IME, Enter, Shift+Enter, duplicate submission, recoverable drafts, cancellation status and explicit plain-text copying. Voice retains its separate pending and disabled states and now explains the requirements in a disclosure panel.

## Registry review and provisioning

The approved company scope gives no evidence that model pulls are allowed, and the acceptance runbook prohibits company-laptop downloads. No candidate binaries or model blobs were downloaded. Both existing Qwen models remain in place. The installed CLI reported 0.40.22 and returned exit 0 for the loopback-scoped `--version` diagnostic. There was no running service. This confirms the client version only.

| Exact candidate tag | Registry manifest prefix and size | Architecture and terms | Capability and compatibility |
| --- | --- | --- | --- |
| `qwen3:0.6b-q4_K_M` | `7df6b6e09427` · 523 MB | Qwen3, Q4_K_M, Apache 2.0 | Text chat and family thinking/tools advertised. Architecture support requires Ollama 0.6.6 or later. Test the exact tag and `think:false` on the approved daemon. [Tag](https://ollama.com/library/qwen3:0.6b-q4_K_M) · [Upstream Qwen3 guide](https://github.com/QwenLM/Qwen3/blob/main/docs/source/run_locally/ollama.md) |
| `qwen2.5:0.5b-instruct-q4_K_M` | `a8b0c5157701` · 398 MB | Qwen2, Q4_K_M, Apache 2.0 | Instruct text chat. No separate thinking control enrolled. Qualify the exact daemon and tool behavior separately. [Tag](https://ollama.com/library/qwen2.5:0.5b-instruct-q4_K_M) |
| `gemma3:1b-it-q4_K_M` | `97558784bdc9` · 806 MB | Gemma3, Q4_K_M, Gemma Terms of Use | 1B text chat. Registry documents Ollama 0.6 or later. No thinking or tool profile enrolled. Review Gemma terms before procurement or redistribution. [Tag and license](https://ollama.com/library/gemma3:1b-it-q4_K_M) |
| `qwen3.5:0.8b-q8_0` | `7c00f78aed0f` · 1.0 GB | Qwen35, Q8_0, Apache 2.0 | Optional text/image tag with a projector blob. Verify support on the exact installed daemon and compare resource cost before approval. [Tag](https://registry.ollama.com/library/qwen3.5:0.8b-q8_0) |
| `qwen3:1.7b-q4_K_M` | `8f68893c685c` · 1.4 GB | Qwen3, Q4_K_M, Apache 2.0 | Optional larger text candidate, with family thinking/tools advertised. Same Qwen3 architecture baseline and separate per-tag validation. [Tag](https://ollama.com/library/qwen3:1.7b-q4_K_M) |

Registry prefixes are identification hints. Enrollment requires the complete upstream and installed manifest SHA-256, ordered layer identities, verified complete blob hashes and sizes, licensing and the exact approved profile. The read-only inventory helper rejects remote descriptors, missing blobs and size mismatches. Its full-hash mode is for approved, protected inventories. Actual runtime admission additionally requires live process and policy evidence. New candidates remain outside production profiles. No candidate declares qualified tool use.

The two retained inventories each had six local descriptors with matching file sizes. The helper verified the embedded upstream manifest digests against the previously reviewed registry entries. The installed wrapper digests were `f2b0a490f661d58f20c4b98e5797ecf55e6e96293a88b71e96e7cc389f658f7e` for 1.5B and `cd232a7a8d590449a99eb8fe29b614ef9bf3624d2d17faa496e1135ba4188be0` for 3B. The model-weight hashes remained the existing reviewed descriptor values. The company inventory check compared manifest content and blob sizes. The complete weight files were not rehashed.

## Runtime isolation and implementation boundary

The dedicated launcher can start the local status and offline-skill UI without a running Ollama service. The loopback version probe is informational. A local or unified launch flag, user configuration, model installation or browser selection cannot admit real inference. The gateway requires in-process trusted approval and current observations of host, executable, process creation, installed inventory, reviewed manifest, model bytes, runtime configuration and network policy. It rejects missing, expired or changed evidence and rechecks before the wire send. A production OS attestation provider is still pending. Current production composition supplies none and denies inference. Offline fixture traffic requires an injected transport and a test environment. The hardware CLI also rejects measurement when the trusted boundary verifier is absent, even if legacy CLI flags are present.

Retain the ADR-0006 OpenAI-compatible production transport. It does not provide per-request context length. There is no evidence that passing native `options` or `keep_alive` to that route enforces them. The new offline native payload builder defines CPU-only 2048/4096 context, 2/3/4 threads, bounded output, one resident model and one in-flight request as runtime requirements, `keep_alive:0`, and `think:false` for supported candidates. Running that payload requires a reviewed ADR amendment or separately authorized screening harness. Exact tags still require `/api/show` capability discovery and empirical unload/cancellation evidence. [Compatibility context limits](https://docs.ollama.com/api/openai-compatibility#setting-the-local-context-size) · [Native chat API](https://docs.ollama.com/api/chat)

Job Objects supervise process trees and cleanup. The company-host LPAC profile blocker and generic LPAC fixtures supply no evidence about Ollama runners or Whisper. Propose an owner/admin-approved WFP ALE policy tied to the enrolled service and runner identities, with only the exact loopback gateway flow permitted for Ollama and no network need for Whisper. A shared broker must detect policy loss, daemon replacement, new runner identity and artifact drift, then revoke admission and confirm cleanup. LOCAL-NET-01 needs an instrumented allowed control and actual denied IPv4, IPv6, DNS, LAN, proxy and relay paths. LOCAL-NET-02 needs direct loopback, no proxy/redirect or cloud fallback, sanitized configuration and verified enrolled artifacts. Corporate policy approval and actual-runtime evidence are both pending. [WFP ALE](https://learn.microsoft.com/en-us/windows/win32/fwp/application-layer-enforcement--ale-) · [Windows loopback and AppContainer policy](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall)

## Priority 2B entry requirements

1. On the personal laptop, preserve the two existing models. Obtain approval for the three exact primary tags with the approved provisioning mechanism and local storage, then verify the complete manifests and blobs. Keep optional candidates pending until primary results justify the added footprint.
2. Qualify the exact OS policy, loopback service, runner identities and audited verifier. Verify actual termination, unload and recovery before scored runs. Keep Whisper under its separate exact-executable and device approval.
3. Freeze the immutable revision and SHA-256 of `tests/fixtures/local_model_screening_v1.json`, the hardware workload/threshold digest and the profile configuration. Obtain owner approval before collecting scored results. Use the existing corrected HW-01 collector for TTFT, tokens/s, CPU, private working set, foreground responsiveness and cancel cleanup. Apply the frozen rubric to instruction-following, facts, uncertainty, multilingual responses, summary and structured JSON. Test tool-call reliability only in a separately authorized fixture for models that pass that capability gate.
4. Proposed local-lite admission would require the existing owner-frozen HW-01 performance limits, correct structured JSON, passing uncertainty and no invented-source cases, and owner-approved quality thresholds for the broader rubric. A local-lite profile would offer conversation, supplied-context summaries and offline direct skills through the existing policy path. It would expose no model-generated tools. No new numeric threshold or qualification is effective yet.

Synchronize reviewed source, fixtures, launcher and shared documentation selectively. Exclude credentials, databases, model blobs, private machine reports and manifests tied to a private host. No dependency changes are required for this package. Priority 2B remains blocked on approved provisioning and actual-runtime isolation and authorization.

## Exact files

| Area | Files |
| --- | --- |
| Launcher and configuration | `scripts/Start-OllamaAssistant.ps1`, `src/ai_assistant/config.py` |
| HTTP and runtime composition | `src/ai_assistant/api/app.py`, `schemas.py`, `services.py` |
| Model gateway, verification and screening | `src/ai_assistant/llm/adapters.py`, `gateway.py`, `hw_benchmark.py`, `ollama_inventory.py`, `profiles.py`, `runtime_admission.py`, `screening.py` |
| Browser | `src/ai_assistant/api/web/index.html`, `chat.css`, `chat.js` |
| Tests | `tests/integration/test_local_ollama_chat.py`, `tests/unit/test_local_screening.py`, `tests/unit/voice_browser.test.cjs`, `tests/fixtures/local_model_screening_v1.json` |
| Shared documentation | `docs/phase-2/PRIORITY_2A_HANDOFF.md` |

## Verification on the company development host

The test runs used separate short disposable pytest roots. The full run used process-local `TEMP` and `TMP` under the ignored pytest cache so the disposable Git and Windows path fixtures could run.

| Command | Result |
| --- | --- |
| `python -m pytest -q tests/unit/test_local_screening.py tests/integration/test_local_ollama_chat.py -k 'screening or runtime_admission or inventory or without_runtime or direct_listener or switches' --basetemp <scratch> --tb=short` | 20 passed, 10 deselected, exit 0. Includes fail-closed direct listener, verified prompt and wire configuration, inventory tampering, host/configuration drift, provenance and unsupported profiles. |
| `python -m pytest -q tests --basetemp <scratch> -ra --tb=short` | 587 passed, 5 failed, 52 skipped, exit 1. Three PowerShell 5.1 script authorization failures, one native named-pipe failure and one junction creation failure. Existing LPAC, link and opt-in browser skips remain visible. |
| `P104_RUN_BROWSER_FIXTURE=1` with `python -m pytest -q tests/integration/test_local_ollama_chat.py -k real_chromium --basetemp <scratch> -ra --tb=short` | 2 failed, 10 deselected, exit 1. Both headless browser processes exited with code 4294930433 before DevTools was ready. The browser assertions remain unverified on this host. |
| `node --check src/ai_assistant/api/web/chat.js` and `node --test tests/unit/voice_browser.test.cjs` | Exit 0. Six JavaScript tests passed. |
| `ruff check src tests`, `ruff format --check src tests`, `mypy src` | Exit 0. 110 Python files formatted and 77 source files checked by mypy. |
| `uv lock --check --offline --no-cache --python .venv/Scripts/python.exe` | Exit 0. 93 packages resolved against the existing lock. |
| `git diff --check`, `git diff --cached --check`, `git fsck --no-dangling` | Exit 0. Index SHA-256 remained `302610654C3CFB3249D15D7A317AA7292AC08972FCF48E9AB563E9C8F8762F9A`. No staging, commits, pushes or merges. |

The unchanged native named-pipe fixture also failed in isolation. A smaller diagnostic reproduced `CreateFileW` error 5 on the same-user client connection. The PowerShell 5.1 launcher tests exited before the script body with `AuthorizationManager check failed`. The existing trusted dotenv adversarial fixture failed creating its junction with WinError 5. Both PowerShell parsers accepted the modified launcher. The standard port 8000 bind was unavailable for a new production-launcher smoke, so the running host was left alone. The in-process launcher-mode regression and PowerShell 7 validation paths passed.

This checkout's screening file SHA-256 is `ea9d4782806b57f447aace60f4e0f8906c6f1c9f02e891670c6a05a429e8ddb5`. Freeze the exact transferred file bytes before scoring. No actual inference, speech, paid provider traffic or scored run occurred.
