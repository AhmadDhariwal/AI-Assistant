# P1-08 — Integration and Release Acceptance

**Prerequisites.** P1-01–P1-07 complete. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: integration, provider and security tests; documentation and acceptance record. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures and keep ordinary tests offline. CI is permanently offline and no configuration or authorization can enable live calls in CI. Run live tests only outside CI with separate owner authorization and explicit per-run opt-in. Use synthetic or public input only, with bounded tokens, requests, retries, deadline and cost, destination-specific egress checks, per-attempt reservations and actual usage settlement. A fallback needs its own destination grant. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Run locked package checks and the documented acceptance matrix; run real Windows fixture tests and mocked end-to-end scenarios; record disabled options, known limits and gate evidence.

**Acceptance criteria.** P1-08 owns actual LIVE-01–03 evidence. After P1-07 passes, use the integrated gate and P1-05 harness to collect actual response, planning, typed output, tool-call continuation, usage and settlement evidence separately for OpenAI and Gemini. Release evidence must match enabled capabilities. Missing required evidence blocks enablement of the affected capability.

**Required tests.** All Phase 1 tests in docs/07 and the phase exit gate in docs/08. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**Accepted ADR-0006 scope (after explicit Phase 1 authorization).** Run chat, provider, offline-model, budget and security acceptance. Review existing qualifying HW-01 evidence or collect it through a separately owner-authorized standalone offline benchmark. Require separate provisioning authorization, verified OS isolation under LOCAL-NET-01/02, and frozen owner-approved performance thresholds before the benchmark. Keep real local inference disabled until LOCAL-NET-01/02 and HW-01 pass for the selected profile.

**Additional acceptance and tests.** Collect CHAT-01–03, ROUTE-01, LOCAL-01, HW-01, COST and security evidence and gated LIVE-01–03. Record unavailable/disabled cases.

**Live-test reporting.** Report six separate results, one for each combination of OpenAI or Gemini and LIVE-01, LIVE-02 or LIVE-03. Each result must explicitly be PASS, FAIL, NOT RUN or BLOCKED. For NOT RUN or BLOCKED, record the missing prerequisite or reason. For executed tests, record sanitized evidence, provider request ID where available, actual usage and settlement. Never report an unexecuted test as PASS. Preserve separate explicit owner opt-in, the shared ledger, USD 27 operational ceiling and USD 3 protected reserve, and bounded tokens, requests, retries, deadline and spending for every run.

**Phase 0B-5 acceptance.** Collect LOCAL-NET-01/02, AUTH-PAIR, CANCEL and HW-01 evidence as applicable. Unverified runtime features stay disabled. Confirm Phase 4 remains transport-gated. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
