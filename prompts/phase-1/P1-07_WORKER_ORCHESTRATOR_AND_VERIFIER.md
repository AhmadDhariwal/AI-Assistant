# P1-07 — Worker, Orchestrator and Verifier

**Prerequisites.** P1-01–P1-06 complete and their interfaces stable. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: worker, orchestrator, shared execution gate, executor and verifier. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Wire bounded claims and proposal loops; implement serialized durable launch, stop and cancel; quiet active local work and reconcile startup; independently verify outcomes.

**Acceptance criteria.** One dispatch path across providers and tools; both race orderings hold; no duplicate execution or false success under uncertain evidence.

**Required tests.** EXEC-01, EXEC-02, REC-01, APP-01, APP-02, INT-01. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Integrate conversation orchestrator, explicit task handoff, sanitized progress/approvals, SSE, generation cancellation and shared gate, verifier and recovery.

**Additional acceptance and tests.** Verify CHAT-02, EXEC and REC cases including independent linked task cancellation and no cloud fallback.

**Phase 0B-5 acceptance.** Verify CANCEL-01/02 for turn stop, task cancel and emergency stop, including shared ordering, downstream propagation, child cleanup and quarantine. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
