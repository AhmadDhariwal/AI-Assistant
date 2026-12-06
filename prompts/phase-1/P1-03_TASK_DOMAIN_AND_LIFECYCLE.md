# P1-03 — Task Domain and Lifecycle

**Prerequisites.** P1-02 complete; storage interfaces frozen. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: domain models, Task Manager and transition/recovery services. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Implement typed task and step transitions, version checks and atomic claim; intake replay; cancellation states; resume and restart reconciliation using storage primitives.

**Acceptance criteria.** All illegal paths rejected; idempotency and checkpoint behavior match docs/05; uncertain effects cannot dispatch.

**Required tests.** API-01, API-02, REC-01 and domain portions of EXEC-01. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Define separate conversation/turn transitions and task handoff. One active turn, explicit action only, and separate stop-generation versus task cancellation.

**Additional acceptance and tests.** Verify CHAT-01/02 state, replay and interruption rules alongside canonical task tests.

**Phase 0B-5 acceptance.** Model independent turn/task/latch transitions with shared gate ordering. Stop before task handoff prevents new tasks; existing linked tasks require their own cancellation. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
