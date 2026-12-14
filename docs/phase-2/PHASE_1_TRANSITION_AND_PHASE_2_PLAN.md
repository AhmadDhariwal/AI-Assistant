# Phase 1 transition and Phase 2 plan

2026-12-14 · Transition exception approved by the owner.

The owner accepted the Phase 1 development handoff. Runtime acceptance remains open. The personal laptop is the primary runtime and final acceptance host. The company laptop is for development and offline tests only. The handoff preserves unified chat, Ollama integration, and the corrected HW-01 collector and regression tests.

## Approved roadmap exception

The owner explicitly approved the exception in “Owner Authorization — Phase 1 Development Handoff and P2-01.” The [canonical roadmap](../08_ROADMAP_AND_GATES.md#owner-approved-phase-2-development-exception) records the permitted work. Proposed [ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md) requires separate acceptance before P2-02.

> The owner authorizes Phase 2 implementation and offline testing while Phase 1 runtime acceptance remains open. On the company laptop, use mocks and offline fixtures. Real Windows UI and audio validation requires separate authorization for an isolated harmless fixture on the personal laptop. Runtime enablement requires applicable Phase 1 evidence, a passed Phase 2 capability gate on the personal laptop, and explicit owner approval. This exception grants development entry only and expires at the Phase 2 runtime enablement decision.

Keep mocked providers and default-deny policy. Carry forward [workspace containment](../adr/0004-workspace-security-boundary.md), [deterministic approval, audit and cancellation](../adr/0005-policy-approval-and-safe-execution.md), and [privacy and local-first routing](../adr/0006-local-first-hybrid-intelligence-and-conversation.md). Keep desktop execution, voice, live providers, local inference, and cloud fallback disabled by default. Preserve the shared USD 27 monthly operational ceiling and USD 3 protected reserve. Phase 2 development and fixture tests use zero paid calls and zero fallback.

## Outstanding acceptance

| Item | Required evidence or disposition |
| --- | --- |
| HW-01 | Rerun on the personal laptop with the corrected collector after exact-runtime LOCAL-NET evidence and separately authorized provisioning and benchmark execution. Use the frozen thresholds and full workload matrix, including failures and missing measurements. Earlier personal results failed for both models. |
| LOCAL-NET-01/02 | Verify the enrolled Ollama runtime, artifact, and child processes on the personal laptop. Prove OS-level egress denial with reachable control sinks and scoped loopback. Verify application denials, drift and restart handling, quarantine, cancellation, and zero fallback. Earlier application and LPAC fixture evidence leaves the exact boundary open. |
| Cloud billing | Reconcile December 2026 ledger totals with authoritative OpenAI and Google billing exports using the offline reconciliation workflow. Record evidence granularity, discrepancies, and unresolved amounts. |
| Portability | The standalone Ollama launcher can inherit the fixed project root and fail on a checkout without the expected drive. Git/LPAC enrollment and NTFS fixture privileges also vary by machine. Keep host settings and model provisioning local. Verify the documented personal-laptop layout at acceptance. |
| Windows PowerShell 5.1 launcher | Keep the reported defect open. Existing launcher fixtures passed on 5.1 and 7, while the direct standalone startup failure is documented. A cause specific to 5.1 remains unverified. Collect a sanitized reproduction on the supported personal-laptop layout before changing the launcher. |
| Company-host regression | Last recorded full offline run yielded 405 passed, 25 skipped, and 2 failed. Failures were an LPAC fixture Git path mismatch and a Chromium startup timing failure. The focused Chromium rerun passed 2 tests. Skips were 20 Git/Git-LPAC fixture cases and 5 symlink privilege cases. Keep this result as development evidence and use the personal laptop for the strict acceptance matrix. |

## Git synchronization scope

P2-01 started from a clean `feature/P2` checkout at `c168377`. The merged history contains the corrected collector and its tests (`03acfbb`, `20380fc`). It also contains company-specific reports and raw HW-01 JSON. Review the base as well as the diff before sharing. Use a reviewed source-only or documentation-only selection from an approved base when those files must be excluded. Exclude credentials, `.env`, SQLite files and sidecars, downloaded binaries and models, raw billing exports, and company-sensitive reports from new shared changes.

## Phase 2 implementation sequence

The [detailed P2-01 through P2-05 backlog](P2_IMPLEMENTATION_BACKLOG.md) defines package dependencies, files, offline evidence, and personal-laptop acceptance. The [Phase 2 specification](../../prompts/02_PHASE_2_WINDOWS_EXECUTION.md) governs scope. Paths and future implementation details remain proposals under ADR-0007.

| Package and prerequisites | Work and expected files | Acceptance and tests |
| --- | --- | --- |
| P2-01 · Owner-approved roadmap exception | Compare native Win32/UIA, pywinauto, and Microsoft WinApp CLI. Propose a per-user process, local IPC, session checks, explicit target identity, and an isolated harmless app. Record the threat model, dependencies and device test criteria in `docs/adr/` and `docs/phase-2/`. | Owner accepts the ADR, fixture app, target Windows build, and bounded latency/cancellation/audio criteria. Any real adapter spike needs separately authorized personal-laptop fixture access. |
| P2-02 · P2-01 | Add typed IPC and a default-disabled per-user controller under `src/ai_assistant/desktop/`, with configuration, gate, and IPC tests. Reuse the existing dispatch gate and durable audit. Evaluate a local named pipe with an explicit ACL, authenticated peer identity, bounded framing, and replay rejection. | Mock tests deny wrong user/session, malformed or replayed messages, stale requests, lock or disconnect, and stop-before-dispatch. Test timeouts, restart and quiescence, including disconnect after launch. |
| P2-03 · P2-02 | Connect bounded UIA observation and one reversible action on an allowlisted harmless fixture app. Add the adapter under `desktop/`, typed skills in `tools/`, and integration tests. | Verify the exact process/window/control and expected postcondition independently. Deny ambiguous or substituted targets, unapproved actions, expired approvals, and locked or non-interactive desktops. Test timeout, adapter failure, and cancellation races with mocks and a separately authorized fixture. |
| P2-04 · P2-02, P2-03 | Add visible push-to-talk, local English-first whisper.cpp STT, and replaceable isolated SAPI TTS. Reuse the existing authenticated conversation and approval path. Expect `src/ai_assistant/voice/`, scoped changes to `api/` and `api/web/`, and audio lifecycle tests. | Exercise synthetic PCM, fake STT/TTS, transcript continuity, cancel-capture and stop-speaking independently of generation and task cancellation, no raw audio retention, and cleanup after failures. On the personal laptop run VOICE-02 with installed voices, English and owner-selected multilingual samples, device loss, and CPU/RAM contention within preapproved limits. |
| P2-05 · P2-02–04 | Run locked checks and collect personal-laptop evidence for IPC, UIA and VOICE-02. Update `docs/07_TEST_STRATEGY.md` and publish a sanitized result under `docs/phase-2/`. | Offline CI runs pytest, Ruff, mypy, and locked package checks. Personal acceptance records device/build, budgets, and exact passed, failed, skipped or blocked cases. Each capability stays disabled pending its applicable evidence and owner enablement. |

Start with the existing Python, Pydantic, FastAPI, SQLite, and test dependencies. Compare Win32/UIA and SAPI via native bindings with Windows-only `pywin32` or `comtypes`, and evaluate `pywinauto` as a UIA wrapper. Use WinApp CLI as a comparison or fixture tool unless the ADR selects it. Evaluate native capture and a Windows-only capture library only if needed. Keep the approved whisper.cpp executable and model as separately provisioned, pinned local artifacts. Add only selected Python packages to `pyproject.toml` and resolve `uv.lock` with `uv`; real adapters and their dependencies remain optional and Windows-specific.

References: [Microsoft WinApp CLI UI Automation](https://learn.microsoft.com/en-us/windows/apps/dev-tools/winapp-cli/ui-automation), [Windows named-pipe access control](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights), [Microsoft SAPI](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ee125077(v=vs.85)), [whisper.cpp upstream](https://github.com/ggml-org/whisper.cpp).
