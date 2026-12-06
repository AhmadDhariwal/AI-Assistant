# P1-08 — Integration and Release Acceptance

**Prerequisites.** P1-01–P1-07 complete. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: integration, provider and security tests; documentation and acceptance record. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures and keep ordinary tests offline. Explicitly enabled OpenAI/Gemini live runs may use synthetic/public input only, with bounded tokens, requests, retries, deadline and cost, per-attempt reservations and actual usage settlement. Keep CI offline. A fallback needs its own destination grant. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Run locked package checks and the documented acceptance matrix; run real Windows fixture tests and mocked end-to-end scenarios; record disabled options, known limits and gate evidence.

**Acceptance criteria.** Release evidence matches enabled capabilities; missing required fixture coverage blocks enablement; verify actual response, planning, typed output and tool-call evidence through LIVE-01–03 for both providers in controlled opt-in runs before claiming live support.

**Required tests.** All Phase 1 tests in docs/07 and the phase exit gate in docs/08. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Run chat, provider, offline-model, budget and security acceptance. Benchmark the authorized local profile before enablement and validate each cloud profile only through explicit bounded tests outside ordinary CI.

**Additional acceptance and tests.** Collect CHAT-01–03, ROUTE-01, LOCAL-01, HW-01, COST and security evidence and gated LIVE-01–03. Record unavailable/disabled cases.

**Phase 0B-5 acceptance.** Collect LOCAL-NET, AUTH-PAIR, CANCEL and HW-01 evidence as applicable; unverified runtime features stay disabled. Confirm Phase 4 remains transport-gated. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
