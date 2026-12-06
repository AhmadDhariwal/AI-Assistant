# P1-02 — SQLite and Persistence

**Prerequisites.** P1-01 complete; ADR-0003 and lifecycle schema frozen. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: storage connections, migration resources, repositories, ledger and recovery records. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Acquire stable process lock before opening DB; initialize profiles; implement atomic migrations; add typed repositories for task/step/approval/audit/control and ledger; expose recovery primitives and verify restore.

**Acceptance criteria.** One process owns storage; verified PRAGMAs; rollover, migrations and rollback persist atomically; no runtime DB used by tests.

**Required tests.** DB-01, DB-02, DB-03 and storage-level REC-01, COST-01, COST-02. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Add conversation, message and turn repositories and migrations with revision/idempotency, retention duties and optional task association. Keep UTC holds at USD 27 with USD 3 protected.

**Additional acceptance and tests.** Verify CHAT-01 persistence and provider-turn ledger association in temp databases.

**Phase 0B-5 acceptance.** Keep browser pairing/session material process-local and ephemeral. Persist turn stop, task cancel, system latch and cleanup evidence separately without logging credentials. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
