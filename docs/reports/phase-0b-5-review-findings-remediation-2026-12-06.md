# Phase 0B-5 — ADR-0006 independent review findings remediation

**READY FOR OWNER ACCEPTANCE**

All seven findings have a documented design resolution and future acceptance evidence. [ADR-0006](../adr/0006-local-first-hybrid-intelligence-and-conversation.md) remains proposed pending owner acceptance. The shared USD 27 operational ceiling and USD 3 protected reserve are unchanged. Phase 1 and P1-01 have not started.

| Finding | Resolution and required evidence |
| --- | --- |
| Local inference isolation | Owner-approved provisioning is separate from inference and enrolls verified local artifacts. Regular inference uses a restricted identity, an OS-enforced default-deny network boundary with only the required gateway loopback, and disabled cloud features. Missing evidence or policy drift fails closed and quarantines affected work. No download or cloud fallback. LOCAL-NET-01/02 require positive network controls and observed denial for runtime and children. [Threat model](../04_SECURITY_AND_THREAT_MODEL.md#local-inference-network-boundary). |
| Conversation authentication | Native owner credential stays out of the browser. Use a one-use pairing code, short-lived in-tab bearer, expiration/rotation/revocation and forced stream closure. Document HttpOnly/SameSite tradeoffs, exact origin, non-ambient authentication, CSP and safe rendering. AUTH-PAIR-01/02 cover CSRF, XSS, credential and stream races. [API contract](../06_TOOL_AND_API_CONTRACTS.md#loopback-http-and-same-origin-chat-adr-0006-proposal). |
| Cancellation | Named generation stop, task cancellation and system emergency latch have separate scopes, acknowledgments and observable quiescence. Shared serialized admission blocks launches after a winning stop. Propagate cancellation to transports and supported child trees; quarantine unverified local work and retain ambiguous provider holds. CANCEL-01/02 cover dispatch/finish/handoff races and process cleanup. [Lifecycle](../05_DATA_AND_TASK_LIFECYCLE.md#cancellation-and-emergency-stop-ordering). |
| Phone transport | Compare private VPN, secure tunnel and authenticated relay while preserving app authorization, encrypted transport, revocation and reconnect. Phase 4 stays blocked pending a transport ADR accepted by the owner. No service or spend selected. REMOTE-GATE-04 follows the transport choice. [Transport options](../03_ARCHITECTURE.md#phase-4-transport-decision-blocked). |
| Coding agents | Use a disposable Windows boundary as the reference, with no host mounts/credentials/IPC, verified filesystem and network policy, controlled artifact brokerage, least privilege, and verified process or environment teardown. Environment settings and job lifetime controls do not supply isolation. Adapters stay off until AGENT-ISO-01/02 pass. [Threat model](../04_SECURITY_AND_THREAT_MODEL.md#phase-3-coding-agent-enforcement). |
| Hardware | HW-01 defines frozen workloads/settings, near-2B and 4B comparison, baseline and cold/warm repetition, resource, latency, throughput and accuracy evidence, concurrent responsiveness and owner-approved thresholds before scoring. No results are claimed. [HW-01](../07_TEST_STRATEGY.md#hw-01-reproducibility-and-selection). |
| Research and retrieval | Phase 1 synthesizes provided or already authorized material; Phase 2 URL launch is not retrieval. Phase 3 independently gates public search, public browser automation, enrolled authenticated site use and dedicated ChatGPT browser-session interaction. Check explicit intent, destination, scope, expiry and egress on every external hop. RETRIEVE-03 covers all four. [Retrieval contract](../06_TOOL_AND_API_CONTRACTS.md#external-research-and-retrieval-scope). |

Changes are documentation only: ADR-0006, architecture/security/lifecycle/API/test/roadmap/research documents, the existing eight-package backlog and relevant Phase 1–6 prompts. Phase 1 conversation, Phase 2 basic voice, Phase 4 phone conversation, Phase 5 advanced voice and Phase 6 separate memory retain their allocations. Existing workspace, policy, storage and budget decisions remain in force. References for the proposed controls are in the [research register](../10_RESEARCH_REGISTER.md#phase-0b-5-review-evidence).

## Validation and Git summary

- Static checks passed (exit 0). Resolved 212 relative Markdown links and anchors, checked the eight ordered Phase 1 packages/prompts and six architectural diagrams for consistency, and checked the preserved phase allocations, control routes and budget values. Diagrams were not rendered.
- Both Git whitespace checks passed (exit 0). Comparing opening and closing file hashes isolated this task to 23 existing Markdown files and the new report. No source, test, dependency, or existing report changed. ADR-0004, pyproject.toml and uv.lock matched the opening state. No runtime tests were run for these documentation changes.
- Git index was byte-identical before and after (SHA-256 `76B6EE4B57F1C69EEBCC625565DDDB79735ED61617D7C98A5C7D2B93858E5279`, 52 staged entries). No stage, unstage, commit or push. Metadata-only checks confirmed that .env and the database sizes and last-write times were unchanged. Their contents and the demo repository were not accessed.
- The requested Git summary completed successfully: 31 files in the unstaged tracked diff versus the index (includes pre-existing blueprint changes), 52 staged files, and full porcelain status including the untracked report. The hash comparison above separates this task's edits from existing changes.

The requested PowerShell summary was run from the project root, with optional Git index refresh disabled for the shell:

```powershell
cd D:\AI-Assistant

Write-Host "`n=== WORKING TREE CHANGES ==="
git diff --stat
git diff --name-status

Write-Host "`n=== STAGED CHANGES ==="
git diff --cached --stat
git diff --cached --name-status

Write-Host "`n=== COMPLETE STATUS ==="
git status --porcelain=v1
```

Owner acceptance is the next decision. Separate explicit authorization is still required to start P1-01. Phase 4 transport and any paid service remain separate owner decisions. No model, network isolation, hardware benchmark, coding agent, or remote runtime was exercised here.
