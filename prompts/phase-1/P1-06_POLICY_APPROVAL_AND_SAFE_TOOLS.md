# P1-06 — Policy, Approval and Safe Tools

**Prerequisites.** P1-01–P1-05 complete; platform fixture runner available. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: policy, approvals, tool registry, Windows path guard and read-only Git adapter. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Implement default-deny policy and approval snapshots; prototype validated-handle read/list; define isolated read-only status and separately gated diff; add verifiers/audit; enable only proven scopes.

**Acceptance criteria.** Approval matches exact action, expiry and version. No real tool enabled without its Windows isolation evidence. Writes disabled.

**Required tests.** APP-01, APP-02, SEC-WS-01 through SEC-WS-15 as applicable. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Share registry, approvals and policy across direct skills and all providers. Register typed Windows candidates under Phase 1 schema/mock or approved safe tool scope. Defer real desktop skills to Phase 2.

**Additional acceptance and tests.** Verify ROUTE-01, APP and SEC-WS cases. Local output cannot grant permissions.

**Phase 0B-5 acceptance.** Only Phase 1 approved tools and mocks. No public retrieval or coding-agent capability; the shared gate never substitutes for OS network and filesystem isolation. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
