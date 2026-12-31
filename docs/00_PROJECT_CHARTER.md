# Project Charter

## Vision
A personal digital operator that holds two-way conversations in text and, from Phase 2, basic voice, plans tasks, coordinates AI models and specialist tools, and performs authorized work on the user's Windows computer and later Android device.

## Principles
1. Local-first for device execution and privacy.
2. Autonomous only within explicit permissions.
3. Default-deny when permission is uncertain.
4. Prefer APIs/CLIs/accessibility interfaces over fragile visual automation.
5. Verify postconditions; do not trust self-reported completion.
6. Keep provider, tool, workflow, and UI boundaries replaceable.
7. Target USD 30/month incremental API/runtime cost (separate from consumer AI subscriptions).
8. Deliver in tested phases.

## Initial scope
One owner; Windows 11; authenticated local text chat and explicit action tasks; one agent framework; direct skills and local Ollama with controlled OpenAI/Gemini testing; a small safe toolset inside `ALLOWLISTED_WORKSPACE_ROOT` (`D:\AI-Assistant\workspace`); SQLite persistence (`D:\AI-Assistant\data\assistant.db`); deterministic policy, fingerprinted approvals (`ADR-0005`), and audit records.

## Out of scope initially
Unrestricted shell/desktop access; destructive actions; browser session extraction; native Android; always-listening microphone; cloud always-on worker; multiple autonomous agents; multi-user support.

## Success
A text instruction creates a task, selects an allowed tool, passes deterministic authorization, executes within scope, verifies its outcome, and persists result and audit event. Unauthorized actions are rejected.

## Confirmed Owner Decision — Workspace Security
- **Status:** CONFIRMED (approved by project owner on 2026-12-06).
- **ALLOWLISTED_WORKSPACE_ROOT:** `D:\AI-Assistant\workspace`
- **ISOLATED_TEST_REPOSITORY:** `D:\AI-Assistant\workspace\demo-project` (independent Git repository).
- Initial runtime file-operation tools must access **only** `ALLOWLISTED_WORKSPACE_ROOT`.
- Initial runtime file tools must **never** access the `D:\AI-Assistant` source repository, the entire `D:` drive, the user profile, Desktop, Documents, Downloads, UNC paths, or any path outside `ALLOWLISTED_WORKSPACE_ROOT` (including via traversal, symlink, junction, or reparse point).
- Any future expansion of workspace permissions requires an explicit owner-authorized configuration change.
- **Owner decision for Computer Control folders (2026-12-31):** The workspace rule above stays unchanged for all other tools. For Computer Control only, the owner allows single folders chosen in Settings — never a whole drive, the user folder, or all of Documents, Desktop, or Downloads; file changes require the **"May be changed"** tick. See [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md#decided-by-the-owner-2026-12-31).
- See [04_SECURITY_AND_THREAT_MODEL.md](04_SECURITY_AND_THREAT_MODEL.md), [07_TEST_STRATEGY.md](07_TEST_STRATEGY.md), [adr/0004-workspace-security-boundary.md](adr/0004-workspace-security-boundary.md), and [adr/0005-policy-approval-and-safe-execution.md](adr/0005-policy-approval-and-safe-execution.md).

## Current phase

Phase 0B closes design, packaging and host verification. Phase 1 requires separate explicit owner authorization. The approved USD 30 monthly incremental API/runtime budget excludes consumer subscriptions and consists of a USD 27 operational reservation ceiling and a protected USD 3 safety reserve. Offline testing is the default. Controlled OpenAI and Gemini development and agent tests are approved with explicit per-run opt-in, bounded spend and the [egress contract](06_TOOL_AND_API_CONTRACTS.md). See the [exit gate](08_ROADMAP_AND_GATES.md). Runtime database and bootstrap paths are server-owned and inaccessible to file tools.

The owner selected hybrid intelligence, early voice and controlled cloud use. [ADR-0006](adr/0006-local-first-hybrid-intelligence-and-conversation.md) records the accepted architecture as of 2026-12-06. Phase 1 is not authorized.

## Product plan update (2026-12-30)

The owner's goal is a general, permission-controlled computer operator for the laptop, driven by typed chat, later by voice, and from the paired phone. Computer Control (Parts 1 to 4) is **planned** as a parallel line of work alongside the end of Phase 4 and ahead of voice. See [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md) for the full plan, current state, and open owner decisions.
