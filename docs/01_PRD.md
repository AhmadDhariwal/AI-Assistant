# Product Requirements Document

## Problem
The user manually transfers prompts and summaries between ChatGPT, coding agents, browsers, IDEs, and desktop apps. This interrupts work and requires continuous laptop interaction.

## Vision
A personal digital operator that accepts one instruction and coordinates required tools/devices to complete it within user-defined permissions.

## Primary journeys
- Submit a text task; receive a plan, execution status, and verified result.
- Coordinate one coding agent through supported CLI/API/extension; inspect its diff; run approved tests; report evidence.
- Control selected desktop applications through accessibility/UI Automation with verification.
- Later: submit tasks from Android/PWA, approve actions remotely, and queue local work while laptop is offline. **Amended by [ADR-0017](adr/0017-phase4-remote-access.md), 2026-12-26:** offline queueing is not in version 1; the phone shows "Laptop offline".
- Phase 1: hold a two-way conversation, select or resume a chat, stop generation, and move to an explicitly requested action with status and approval feedback.
- Phase 2: local push-to-talk and spoken replies alongside permitted Windows control. Phase 4: phone chat and voice. Phase 5: advanced conversation and voice controls.

## Functional requirements
FR-01 text task intake; FR-02 structured plan/acceptance criteria; FR-03 typed tool registry; FR-04 deterministic authorization before side effects; FR-05 allowlisted execution; FR-06 task/audit persistence; FR-07 verified results; FR-08 direct and Ollama-local routing, with controlled OpenAI/Gemini test profiles; FR-09 usage/cost accounting; FR-10 timeout/cancel; FR-11 Windows UIA in Phase 2; FR-12 browser/IDE/remote/mobile/voice in later phases.

## Non-functional requirements
Security/default-deny; reliability/bounded retries; recovery/checkpoints; observability/redaction; USD 30/month target; maintainability/modular monolith; provider portability; testability without live APIs.

## Permission classes
Read-only scoped; reversible low-risk; high-impact requiring approval; prohibited; unknown defaults to deny.

## Success metrics
Verified task completion rate; 100% rejection of unauthorized actions in tests; restart recovery; cost per task; manual handoffs removed; zero false completion in acceptance tests.

## Open questions
- **Confirmed:** Allowlisted workspace root is `D:\AI-Assistant\workspace`, isolated test repository is `D:\AI-Assistant\workspace\demo-project` (`ADR-0004`), SQLite database is `D:\AI-Assistant\data\assistant.db` (`ADR-0003`), with implementation and gate status tracked in the [roadmap](08_ROADMAP_AND_GATES.md).
  - **Owner decision for Computer Control folders (2026-12-31):** The workspace rule above stays unchanged for all other tools. For Computer Control only, the owner allows single folders chosen in Settings — never a whole drive, the user folder, or all of Documents, Desktop, or Downloads; file changes require the **"May be changed"** tick. See [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md#decided-by-the-owner-2026-12-31).
- **Remaining (Owner Decisions Deferred to Later Gates / Ops):**
  - Confirm target IDE/coding agent for Phase 3 (`docs/08_ROADMAP_AND_GATES.md`).
  - Confirm Windows build and allowed desktop applications for Phase 2.
  - Attach private Git remote for `D:\AI-Assistant` when ready.
  - USD 30/month covers incremental API/runtime costs, excluding consumer subscriptions. The owner approved a $27 operational reservation ceiling and $3 protected safety reserve. OpenAI and Gemini development tests are approved with per-run opt-in and [egress controls](06_TOOL_AND_API_CONTRACTS.md). Sensitive information is blocked by default.

Phase 1 requires owner authentication for all sensitive local API operations, explicit authorization for workspace egress, a persistent budget ledger, and durable cancellation and stop handling. Workspace and Git operations stay disabled until the corresponding isolated tests pass.

Phase 1 conversation is a core capability under the [accepted ADR-0006](adr/0006-local-first-hybrid-intelligence-and-conversation.md). Serve authenticated local streaming chat and persist portable history in SQLite. Questions, explanations, discussion and summaries do not trigger computer actions. Action requests create a separate task, require policy checks and report outcomes without exposing hidden reasoning. No native Android requirement for the Phase 4 PWA.

## Product plan update (2026-12-30)

The owner wants to control the laptop through clear commands by chat, later by voice, and from the phone, growing step by step into a general computer operator (for example opening websites, programs, or PDF files, and drafting WhatsApp replies). Computer Control (Parts 1 to 4) is **planned** in parallel to the end of Phase 4 and before voice. See [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md) as the single source for the plan.
