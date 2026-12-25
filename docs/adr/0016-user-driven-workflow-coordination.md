# ADR 0016 — Bounded workflow coordination

Accepted for P3-04D and the offline P3-05 implementation.

The existing task worker owns planner tasks. A typed execution_owner column isolates coding, research, retrieval and specialist tasks. Historical rows default to legacy, preventing accidental adoption. New workflows use migration 0005 and the existing SQLite writer. Workflow revisions use compare-and-swap updates. Request UUIDs bind an input fingerprint and prevent repeated starts.

The coordinator recognizes routine diagnostics deterministically and constructs at most eight sequential steps. Strict proposal schemas reject duplicate actions, unknown capabilities, forward dependencies and cycles. Model review uses an explicit prompt sent through the existing ModelGateway chat path with history disabled and destination consent. A completed same-conversation turn from the selected destination is required to import its JSON. Imported proposals may only order the requested allowlisted actions within fixed specialist prerequisites. Model text supplies no executable command or authority.

Workspace inspection reuses RetrievalOrchestrator, WindowsPathGuard and provenance verification without model inference. Public research and synthesis use the existing screens and destination-specific approvals. Coding proposals enter CodingWorkflowManager with independent execution and patch application decisions. A workflow handoff records the specialist identifier. Status is projected from coding history and verification. Review-ready execution remains waiting until the independent patch decision.

Automatic destination selection is deferred. The plan retains the manually selected provider and model. Eligibility, commissioning, conservative context allowance and budget are checked before model steps. Missing destinations produce an explicit blocked state. Routine diagnostics perform no model request.

History is owner-scoped and bounded to 30 records per query. Working context contains conversation, workspace and prior workflow references. Follow-up references resolve a selected workflow or a unique conversation candidate. Continuing an interrupted mutation requires a fresh proposal. No credentials or ephemeral broker capabilities enter snapshots. Source excerpts remain in the established retrieval and conversation boundary. Snapshot text is capped at 32 KiB.

Plans have a 20-minute deadline. Local inspection has a 15-second deadline and cooperative cancellation. Authentication is checked between coordinator steps. GET polling does not extend sessions. Emergency Stop cancels local inspections and interrupts open plans. Already approved specialist work retains its independent policy and cancellation rules. Restart interrupts open coordinator plans and coding work without replaying approvals, paid requests or patch application. Historical diffs retain hashes and changed-file metadata. Disposable artifacts and rollback handles are unavailable after restart.

Workflow history uses explicit refresh. A selected running workflow refreshes every four seconds and stops when it reaches a decision or terminal state. Existing coding SSE remains available. No autonomous background execution loop, new infrastructure, framework or dependency is introduced. Parallel read execution can be added later if it preserves the existing single inference gate.

Before owner database upgrade, obtain explicit migration authorization and create and verify a backup with the existing maintenance procedure. The engineering fixtures migrate only disposable databases. Never roll back SQL in place. Stop the listener and restore a verified pre-upgrade copy with the earlier application version. Keep uncertain reservations for reconciliation. Historical incorrectly classified tasks require a separately reviewed reconciliation proposal.

## Amendment: P3-05E (2026-12-23)

Accepted for the offline P3-05E implementation. The text above is the original decision. Where they
differ, this amendment applies.

**Integrated model planning replaces the copied prompt.** The coordinator sends one owner-confirmed
request through the existing consent, ledger and ModelGateway path, without history. The reply is
parsed against a strict contract and rebuilt into trusted steps. A rejected reply leaves the current
plan unchanged. Model planning is never started automatically.

**Plans are editable before they start.** Edits use the same graph rules. Start and edit requests
carry the reviewed revision, so a stale screen cannot start a changed plan.

**Destinations are recommended, not selected.** Recommendations combine commissioning, tariff, input
limit, privacy, memory and budget, and give reasons. The owner selects. There is no fallback.

**Handoffs pass references.** A workflow stores evidence identifiers, origins, hashes and expiry.
Each handoff checks them again. Changed or expired evidence stops the step until it is refreshed.
Refreshing repeats free local reads. Public research needs a new approval.

**Follow-ups resolve from durable records.** Ambiguous references list candidates. Continuing an
ended workflow creates a new plan. Completed results are reused only while their evidence is valid,
and approvals are never reused.

**Consequences.** No migration, dependency, listener or background loop is added. Evidence remains
in memory with a 10-minute lifetime. A vector store and parallel execution remain out of scope.
