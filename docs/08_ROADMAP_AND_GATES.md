# Roadmap and phase gates

## Phase 0B exit

| Gate | Required evidence |
| --- | --- |
| Audit findings | Document resolution of SEC-01, SEC-02, SEC-03, API-01, DB-01, COST-01, PRIV-01 and PKG-01 in the closeout report. |
| Architecture | Agree component ownership, six diagrams, storage durability, secrets and mandatory local auth. |
| Protocols | Freeze task/step graph, atomic approval and dispatch/stop rules, cost reservations and egress, and Windows/Git isolation acceptance tests. |
| Packaging | Reproduce locked sync and wheel/sdist build on Python 3.12. Verify installed package and baseline checks. |
| Backlog | Freeze [P1-01 through P1-08](phase-1/P1_IMPLEMENTATION_BACKLOG.md), dependencies and acceptance evidence. |
| Owner decisions | USD 30 total, USD 27 operational ceiling and USD 3 safety reserve approved. Controlled OpenAI/Gemini testing approved under explicit run controls. |
| Native host verification | Verify default Windows asyncio, sleep, loopback TCP and clean shutdown under Python 3.12.16 with bounded timeout. |

Phase 0 readiness is recorded in the [final owner decisions and readiness report](reports/phase-0b-final-owner-decisions-2026-12-06.md). Independent review findings are addressed in the [Phase 0B-5 report](reports/phase-0b-5-review-findings-remediation-2026-12-06.md). The owner accepted ADR-0006 on 2026-12-06. Current Phase 1 and Phase 2 status is recorded below.

## Later gates

1. Core local assistant. Authenticated local text chat and streaming, conversation persistence, direct skill routing, capped local Ollama, mocked providers by default, bounded tasks, approval and audit. Enable workspace/Git tools only after applicable isolation tests pass. Controlled live tests use the approved opt-in workflow. Record LIVE-01–03 evidence before claiming live behavior verified.
2. Windows execution and basic voice. Per-user process, authenticated IPC, harmless UIA, local whisper.cpp push-to-talk and isolated SAPI spoken replies.
3. Retrieval/browser/coding agents. Independently gate public search, public automation, authenticated sites and ChatGPT browser interaction. Keep specialist CLI disabled until Windows filesystem, network and cleanup tests pass.
4. Remote PWA — blocked until an owner-accepted transport ADR. Compare private VPN, secure tunnel and authenticated relay. Shared laptop/phone conversations, task/approvals, supported phone voice, authenticated encrypted transport, reconnect, revocation and replay safety. Offline queuing depends on the accepted design. No paid service without separate owner approval.
5. Advanced voice. Optional wake word, hands-free and continuous conversation, VAD, streaming speech, barge-in, improved TTS and audio device handling. Always-listening requires owner opt-in.
6. Memory/autonomy. Separate from ordinary chat. Scoped memory, durable scheduling and bounded delegation.
7. Release hardening. Security review, installer, restore, budget and end-to-end acceptance.

Honor prior exit criteria or explicit exceptions before starting any phase.

[ADR-0006](adr/0006-local-first-hybrid-intelligence-and-conversation.md) was accepted on 2026-12-06 on the basis of the [Phase 0B-4 architecture report](reports/phase-0b-4-adr-0006-architecture-update-2026-12-06.md) and the Phase 0B-5 remediation. See the [owner acceptance report](reports/adr-0006-owner-acceptance-2026-12-06.md).

Local inference enablement requires LOCAL-NET-01/02 and owner-approved HW-01 results. The seven Phase 0B-5 findings and their implementation [acceptance tests](07_TEST_STRATEGY.md#review-findings-tests) remain mandatory at the applicable gates, including browser auth, cancellation, coding-agent isolation, phone connectivity and retrieval. Phase 0 records no implementation test results.

## Owner-approved Phase 2 development exception

On 2026-12-14 the owner accepted the Phase 1 development handoff and authorized Phase 2 development and offline testing while Phase 1 runtime acceptance remains open. The personal laptop is the primary runtime and final acceptance host. The company laptop is limited to implementation, mocks, and offline fixtures without real desktop or audio interaction. Real Windows UI or audio validation requires separate owner authorization for an isolated harmless fixture on the personal laptop.

HW-01 with the corrected collector, actual-runtime LOCAL-NET-01/02, cloud billing reconciliation, and portability remain open. Runtime enablement requires applicable Phase 1 evidence, the corresponding Phase 2 capability gate on the personal laptop, and explicit owner approval. The development exception expires at that enablement decision. The owner accepted [ADR-0007](adr/0007-windows-interactive-execution-and-local-voice.md) and the P2-02, P2-03, and P2-04 offline handoffs, and authorized P2-05 shared integration and offline testing. Consolidated P2-05 delivery and the personal-laptop qualification procedure are recorded in [P2-05 handoff](phase-2/P2_05_HANDOFF.md) and [Personal-Laptop Acceptance Runbook](phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md). Real desktop validation, native UIA mutation (pending owner selection of ADR-0007 Alternative A vs B), device use, provisioning, runtime enablement, and Phase 3 remain gated. [Transition record](phase-2/PHASE_1_TRANSITION_AND_PHASE_2_PLAN.md) · [Phase 2 backlog](phase-2/P2_IMPLEMENTATION_BACKLOG.md)
