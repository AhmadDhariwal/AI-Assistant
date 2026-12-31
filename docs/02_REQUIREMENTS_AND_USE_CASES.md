# Requirements and use cases

The owner submits a text task through the authenticated loopback API. Intake validates the request and handles replay before new work admission. The worker claims a task through the Task Manager, obtains an offline or permitted provider proposal, validates the plan, and executes only enabled typed tools under the deterministic gate. The owner can inspect state, review an exact approval, cancel, resume a permitted checkpoint, reconcile uncertain outcomes, or activate the persistent emergency stop. The verifier confirms observed postconditions. Ground truth for task and step transitions is [05](05_DATA_AND_TASK_LIFECYCLE.md). HTTP shapes and authorization are in [06](06_TOOL_AND_API_CONTRACTS.md).

- The system persists tasks, step and attempt evidence, approval decisions, cancellation, audit and provider cost. Acknowledgment of cancellation precedes proof of quiescence. Unknown effects require independent reconciliation.
- Scoped file and Git reads require the owner-pinned workspace identities and isolated fixture evidence. Local read permission does not grant provider egress.
- Egress checks synthetic test data, public information, user instructions, workspace source, personal information, sensitive information, and secrets/credentials as distinct permissions. The strictest applicable restriction governs. Minimize and redact, and independently authorize fallback. See [06](06_TOOL_AND_API_CONTRACTS.md).
- Every billable attempt reserves its conservative bound under the persistent USD 27 reservation ceiling, with USD 3 reserved within the USD 30 monthly budget. Offline and live API behavior have separate gates in [07](07_TEST_STRATEGY.md).

## Conversation-first journeys

- Ask a question, discuss a project or request clarification. Continue the same authenticated conversation after restart or authorized provider changes. The application reconstructs bounded context from its own SQLite records.
- Ask for an explicit computer action from chat. The router checks a direct typed skill first, then local interpretation when needed, then only authorized escalation. The Task Manager creates a linked task. Chat shows progress, approval and verification events. Turning an ambiguous conversation into an action requires clarification.
- Stop generation without cancelling a linked action. Resume a conversation after disconnection by reading authoritative revisions, never by resubmitting trusted history. See [conversation API](06_TOOL_AND_API_CONTRACTS.md#conversation-api-phase-1).
- In Phase 2, speak via local push-to-talk and hear a reply. Phase 4 adds authorized phone conversation sync and voice. Phase 5 adds advanced voice; Phase 6 memory stays separate.

## Computer Control and voice input requirements (2026-12-30; updated 2026-12-31)

Planned requirements for the Computer Control track (Parts 1 to 4) and for voice as a second way to submit the same typed actions. Full order and scope: [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md). Every requirement below has state **planned**.

### Computer Control Part 1 — Launch, search and session power

- **CC-1.1** (*State: planned*): From typed laptop commands, open websites on the owner's Settings list directly; for any other website address, show the full address and ask for owner approval; open only programs and files inside single folders chosen in Settings (never a whole drive, the user folder, or all of Documents, Desktop, or Downloads). Automated tests verify that unlisted programs, paths outside chosen folders, raw shell commands, and traversal/reparse escapes are denied and audited.
- **CC-1.2** (*State: planned*): Search only websites on the owner's list using validated, bounded query text. Automated tests verify that unlisted search sites, look-alike hosts, and disallowed schemes are rejected.
- **CC-1.3** (*State: planned*): Lock works directly after a typed laptop command when Emergency Stop is off. Sleep requires owner approval and an Emergency Stop check. Automated tests verify that denied, expired, or stopped sleep requests — and stopped lock requests — never change session power state.

### Computer Control Part 2 — Scoped files and WhatsApp draft

- **CC-2.1** (*State: planned*): Create a folder, copy a single file (never a whole folder), move, or rename only inside chosen folders ticked **"May be changed"**, with owner approval for each action, handle-verified paths, and postcondition checks. Nothing is ever replaced. Undo covers only the last move or rename, requires a new owner approval, and works only if nothing changed since. Automated tests reject folders without the tick, whole-folder copies, existing targets, reparse points, and stale undo attempts.
- **CC-2.2** (*State: planned*): Delete files only into the Windows Recycle Bin after owner approval, only inside chosen folders ticked **"May be changed"**, and never permanently. The owner restores files in the Recycle Bin themselves. If this cannot be made safe, delete stays off. Automated tests verify permanent deletion is denied and folders without the tick are rejected.
- **CC-2.3** (*State: planned*): For WhatsApp, Studio first shows person, number, and text for owner approval. Only after approval does it open WhatsApp with the text ready so the owner presses **Send** themselves. Automated and manual tests verify approval comes first, the assistant never presses **Send**, and it never sends files on its own.

### Computer Control Part 3 — Multi-step AI proposals

- **CC-3.1** (*State: planned*): An AI model may propose a multi-step plan composed exclusively of typed Computer Control actions from Parts 1 and 2. Automated tests verify malformed, unknown, or out-of-scope proposed steps are rejected before display.
- **CC-3.2** (*State: planned*): No proposed step runs without explicit owner approval, and risky steps keep individual confirmation. Automated tests verify that rejection, editing, or Emergency Stop halts all unstarted steps and writes audit records.

### Computer Control Part 4 — Browser pages and program windows

- **CC-4.1** (*State: planned*): Read or act on allowlisted browser pages and enrolled program windows only after re-verifying target window or page identity before dispatch and checking the observed postcondition afterward. Automated tests fail closed on target drift or mismatch.
- **CC-4.2** (*State: planned*): Reject elevated/administrator windows, Windows login or credential prompts, CAPTCHA/MFA gates, and payment screens. Automated tests verify every restricted target is refused and audited.

### Voice as a second way in (Phase 5)

- **VOICE-IN-01** (*State: planned*): Spoken commands on the laptop produce transcripts that enter the same typed-action parser, permission engine, and audit log as typed chat; voice never bypasses the shared gate or calls Windows directly.
- **VOICE-IN-02** (*State: planned*): Any risky spoken action — including locking (even though typed lock runs directly), sleeping, changing or deleting files, opening an unlisted website, WhatsApp, or spending — requires an explicit non-voice owner confirmation before execution. Automated tests verify a spoken transcript alone cannot approve or run these actions.
- **VOICE-IN-03** (*State: planned*): Physical voice stays disabled until `VOICE-02` qualification passes and the owner enables it; Emergency Stop aborts active capture, transcription, playback, and pending spoken actions.
