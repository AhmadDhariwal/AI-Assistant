# P2-04 handoff and ChatGPT reference

Repository `AI-Assistant` · Branch `feature/P2` · Base `2c51b4d` · 2026-12-14

The owner accepted P2-03 and authorized P2-04 offline implementation and testing. The company laptop remains development-only. The personal laptop remains the primary runtime and final acceptance host. [Roadmap exception](../08_ROADMAP_AND_GATES.md#owner-approved-phase-2-development-exception) · [Accepted ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md) · [P2-03 handoff](P2_03_HANDOFF.md)

## Delivery and architecture

- **Session and capture.** The existing same-origin bearer session binds a single capture or playback lease to the owner, conversation, and browser session epoch. The adapter's ready callback controls the recording indicator. Capture has a 30-second absolute deadline, a five-second browser heartbeat timeout, and a hard limit of 960,000 PCM bytes at 16 kHz mono 16-bit. Capture data stays in memory and leaves the capture path on completion, cancellation or failure. The browser receives status and a transcript preview. Its permission policy disables microphone and camera access.
- **Spoken chat.** The browser offers push-to-talk, Finish recording, independently labeled cancellation, editable preview, Confirm and send, Discard, a session-local spoken-reply preference, and Stop speaking. Confirmation uses the normal authenticated message endpoint and calls the same conversation intake, approval and model selection code as typed text. It requires the current preview lease and accepts edits as ordinary user text. Playback uses a completed assistant reply looked up through the conversation owner boundary. No arbitrary playback text enters the speech endpoint. The disposable mock-only app clearly labels synthetic capture, transcripts and playback.
- **Stops and resources.** Capture, transcription and playback have distinct commands. Generation stop and task cancellation retain their existing scopes. Emergency stop uses the existing durable stop generation and execution gate. Lease identity, phase, live pairing and stop generation are rechecked before a preview can publish or a transcript can submit. Capture and playback drop when the browser loses its heartbeat. Stop acknowledgement and adapter quiescence are tracked separately. Unconfirmed cleanup quarantines the adapter. Transcription holds the same local-compute slot as Ollama and refuses admission when busy. Audit records lifecycle codes with no audio or transcript text.
- **Native candidates.** WASAPI opens an exact approved capture endpoint, checks the capture direction, and uses shared-mode PCM with a bounded poll and deterministic COM release. The whisper.cpp adapter verifies enrolled local executable and model paths and SHA-256, supplies fixed English CPU arguments, sends in-memory WAV to binary stdin, and parses bounded UTF-8 stdout. The SAPI child selects exact local voice/output tokens, uses plain-text asynchronous speech and purge on stop, with Job Object termination as the escalation path. The runner uses the existing Windows Job Object, restricted inherited streams and environment, bounded I/O and cleanup, and requires an enrolled offline boundary callback before starting a speech child. [WASAPI capture](https://learn.microsoft.com/en-us/windows/win32/coreaudio/capturing-a-stream) · [whisper.cpp v1.8.4 stdin source](https://github.com/ggml-org/whisper.cpp/blob/v1.8.4/examples/common-whisper.cpp) · [SAPI speak flags](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ee125223%28v%3Dvs.85%29)

Native voice adapters are candidate modules, outside the app's enabled composition. The existing agent protocol remains probe-only. Personal-laptop work must qualify the audio bridge to the per-user agent, verify its native capture/speech boundaries and device quiescence, and verify OS-level isolation for the enrolled audio stack. Desktop native mutation remains disabled pending its independent invocation/stop proof. No speech runtime, microphone, or speaker was accessed by the development tests. [Personal-laptop VOICE-02 plan](VOICE_02_ACCEPTANCE.md)

## Dependencies and provisioning

Reuse the Windows-only optional `comtypes` proposal from P2-03. The reviewed resolution candidate is **1.5.0** (MIT). WASAPI uses stdlib `ctypes` and Windows COM. SAPI uses the installed Windows speech interfaces and the optional COM wrapper. No additional Python audio library is proposed. After approval, add an optional `voice-win` extra with `comtypes>=1.5.0,<1.6; sys_platform == 'win32'` or consolidate it with the proposed UIA extra if both are accepted. Resolve with `uv lock` and review the Windows marker, resolved package/artifact hashes, and installed-wrapper compatibility on supported Python minors. `pyproject.toml` and `uv.lock` were preserved. [comtypes 1.5.0 metadata](https://pypi.org/project/comtypes/1.5.0/)

Provision the MIT-licensed whisper.cpp **v1.8.4** CPU build and exactly the reviewed `tiny.en` or `base.en` model separately, with no runtime download. The selected artifact SHA-256 values, DLL provenance, local voice licensing and device enrollment stay pending until the actual personal-laptop artifacts are approved. Tagged source confirms that `-f -` reads Windows binary stdin and that `-l en -t 2 -ng -nt -np` requests English CPU transcription, two threads, and results without timestamps. No output-file flags are used. [Tagged CLI and source](https://github.com/ggml-org/whisper.cpp/blob/v1.8.4/examples/cli/README.md) · [License](https://github.com/ggml-org/whisper.cpp/blob/v1.8.4/LICENSE)

## File inventory

| Path | Change |
| --- | --- |
| [docs/08_ROADMAP_AND_GATES.md](../08_ROADMAP_AND_GATES.md) | Records authorization and open gates |
| [docs/phase-2/P2_IMPLEMENTATION_BACKLOG.md](P2_IMPLEMENTATION_BACKLOG.md) | Links delivery and VOICE-02 plan |
| [docs/phase-2/P2_04_HANDOFF.md](P2_04_HANDOFF.md) | Consolidated delivery and test evidence |
| [docs/phase-2/VOICE_02_ACCEPTANCE.md](VOICE_02_ACCEPTANCE.md) | Personal-laptop qualification plan and proposed thresholds |
| [src/ai_assistant/api/app.py](../../src/ai_assistant/api/app.py) | Fixture composition, leases, routes and normal message intake |
| [src/ai_assistant/api/schemas.py](../../src/ai_assistant/api/schemas.py) | Closed voice request and response shapes |
| [src/ai_assistant/api/services.py](../../src/ai_assistant/api/services.py) | Owner-scoped completed reply lookup |
| [src/ai_assistant/api/transport.py](../../src/ai_assistant/api/transport.py) | Browser media permissions disabled |
| [src/ai_assistant/api/web/index.html](../../src/ai_assistant/api/web/index.html) | Voice controls and status |
| [src/ai_assistant/api/web/chat.js](../../src/ai_assistant/api/web/chat.js) | Gesture, preview, cancellation and playback flow |
| [src/ai_assistant/api/web/chat.css](../../src/ai_assistant/api/web/chat.css) | Voice panel styles |
| [src/ai_assistant/voice/__init__.py](../../src/ai_assistant/voice/__init__.py) | Voice package |
| [src/ai_assistant/voice/contracts.py](../../src/ai_assistant/voice/contracts.py) | Audio and text limits, in-memory WAV, adapters |
| [src/ai_assistant/voice/service.py](../../src/ai_assistant/voice/service.py) | Authenticated lifecycle, stop and resource admission |
| [src/ai_assistant/voice/synthetic.py](../../src/ai_assistant/voice/synthetic.py) | Silent offline adapters and injection bundle |
| [src/ai_assistant/voice/capture.py](../../src/ai_assistant/voice/capture.py) | WASAPI microphone candidate |
| [src/ai_assistant/voice/jobs.py](../../src/ai_assistant/voice/jobs.py) | Bounded job-contained speech process runner |
| [src/ai_assistant/voice/whisper.py](../../src/ai_assistant/voice/whisper.py) | Artifact validation and local STT candidate |
| [src/ai_assistant/voice/sapi.py](../../src/ai_assistant/voice/sapi.py) | Enrolled local SAPI candidate and isolated entry point |
| [tests/integration/test_voice_conversation.py](../../tests/integration/test_voice_conversation.py) | Synthetic media, HTTP/privacy, lane cancellation, and child cleanup |
| [tests/integration/test_browser_chat.py](../../tests/integration/test_browser_chat.py) | Isolated synthetic voice browser scenario |
| [tests/unit/voice_browser.test.cjs](../../tests/unit/voice_browser.test.cjs) | Deterministic chat UI gesture, confirmation, playback and disabled-state tests |

## Verification

The Python run uses synthetic PCM, mock-only conversation inference, disposable storage and a speech-process echo/timeout fixture. The browser script tests run the shipped JavaScript in a deterministic Node harness. The opt-in Chromium fixture is a separate qualification attempt.

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
& .\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function `
  tests/integration/test_voice_conversation.py tests/integration/test_desktop_execution.py `
  tests/integration/test_desktop_ipc.py tests/integration/test_p107_runtime.py `
  tests/integration/test_p108_acceptance.py tests/integration/test_policy_and_approvals.py `
  tests/integration/test_conversation_lifecycle.py tests/integration/test_task_lifecycle.py `
  tests/integration/test_http_chat.py tests/integration/test_model_gateway.py tests/unit/test_config.py
```

| Check | Result |
| --- | --- |
| Offline pytest command above | **343 passed in 50.17 seconds**, including 28 P2-04 cases. Zero failures or skips. Exit 0. |
| `node --test tests/unit/voice_browser.test.cjs` | **3 passed**. Zero failures or skips. Exit 0. |
| `node --check src/ai_assistant/api/web/chat.js` | Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy` | No issues in 73 source files. Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy --follow-imports=silent tests/integration/test_voice_conversation.py` | No issues in the voice integration test file. Exit 0. |
| `.venv/Scripts/ruff.exe check --no-cache src tests` | All checks passed. Exit 0. |
| `.venv/Scripts/ruff.exe format --check --no-cache src tests` | 102 files already formatted. Exit 0. |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` | 92 packages resolved in 2 ms. Exit 0. |
| `git diff --check`, `git diff --cached --check`, local links and inventory | Exit 0. Git printed an LF-to-CRLF advisory for the backlog. Verified 22 P2-04 paths and 47 local links, and the index SHA-256 matched its opening value. |

Ran the opt-in Chromium suite with `P104_RUN_BROWSER_FIXTURE=1` and the same pytest options against `tests/integration/test_browser_chat.py`. **Four cases failed before the DevTools port opened** in 43.27 s, exit 1. Chromium exited with Windows code `4294930433` for all three existing cases and the new synthetic voice case. Retried the latter with `-k voice_synthetic` and a shorter isolated `--basetemp` under `.pytest_cache`. It reproduced the same startup exit in 14.06 s, with three deselected, exit 1. The Chromium browser scenario remains unverified on this host. HTTP/browser-session integration and JavaScript event tests passed independently.

An earlier synthetic job timeout exposed a process-handle race between the exit poll and job cleanup. The runner now cancels and joins the poll before cleanup can close the handle. The final Python run passed without the Windows invalid-handle diagnostic.

## Git and P2-05 readiness

Existing P2-03 staged work was preserved. No staging, commit, push or provisioning occurred. Share only reviewed source, tests and sanitized documentation from an approved base. Host-specific reports already in branch history, protected databases, `.env`, credentials, binaries and downloaded models stay outside a clean synchronization.

P2-04 provides offline groundwork for a separate P2-05 review. P2-05 has not started. Native audio qualification, optional dependencies, production enablement, and P2-05 each require owner authorization. Phase 1 HW-01, LOCAL-NET-01/02, billing and portability remain open. The USD 27 operational ceiling, USD 3 reserve, and zero automatic cloud fallback still apply.
