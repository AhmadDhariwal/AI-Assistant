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
