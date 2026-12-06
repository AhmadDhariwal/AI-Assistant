# P1-05 — ModelGateway and Privacy

**Prerequisites.** P1-01–P1-04 complete; ledger and policy interfaces fixed. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: llm gateway, adapters, egress policy and reservation service. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures and mocked provider transport. CI is permanently offline and no configuration or authorization can enable live calls in CI. A fallback needs its own destination grant. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Define provider-neutral schemas and offline test model; add OpenAI and Gemini transport fixtures; implement data classification and bounded pricing; enforce per-attempt reservation, settlement, usage and retry limits.

**Acceptance criteria.** Deliver the gateway, provider mocks and dedicated LIVE-01–03 harness for planning, structured outputs, tool calls and usage settlement. Verify both provider shapes and harness controls offline. Retain ambiguous holds. P1-08 owns actual LIVE-01–03 evidence after P1-07 passes.

**Required tests.** PROV-01, PRIV-01, PRIV-02, COST-01, COST-02 with mocked transport. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**Accepted ADR-0006 scope (after explicit Phase 1 authorization).** Add Ollama, OpenAI and Gemini via Pydantic AI and neutral message mapping. Implement deterministic skill/local/escalation routing, model capability and egress checks, resource limits and per-attempt ledger controls.

**Additional acceptance and tests.** Verify ROUTE-01, LOCAL-01 and PROV-01 with fakes.

**Phase 0B-5 acceptance.** Keep real local inference disabled until LOCAL-NET-01/02 and HW-01 pass for the selected profile. Any early HW-01 run is a separately owner-authorized standalone offline benchmark, independent of P1-05 acceptance. Require passing OS isolation evidence from LOCAL-NET-01/02, separate owner authorization for provisioning, and frozen owner-approved performance thresholds before the benchmark. Never auto-download or fall back to a cloud profile. See the [test strategy](../../docs/07_TEST_STRATEGY.md#hardware-and-later-phase-evidence).
