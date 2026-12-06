# P1-05 — ModelGateway and Privacy

**Prerequisites.** P1-01–P1-04 complete; ledger and policy interfaces fixed. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: llm gateway, adapters, egress policy and reservation service. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures and keep ordinary tests offline. Explicitly enabled OpenAI/Gemini live runs may use synthetic/public input only, with bounded tokens, requests, retries, deadline and cost, per-attempt reservations and actual usage settlement. Keep CI offline. A fallback needs its own destination grant. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Define provider-neutral schemas and offline test model; add OpenAI and Gemini transport fixtures; implement data classification and bounded pricing; enforce per-attempt reservation, settlement, usage and retry limits.

**Acceptance criteria.** Verify both provider shapes offline and deliver the dedicated live harness for real planning, structured outputs and tool calls. Retain ambiguous charges. Run LIVE-01–03 only after the shared gate from P1-07 is available and the run is explicitly enabled.

**Required tests.** PROV-01, PRIV-01, PRIV-02, COST-01, COST-02 with mocked transport. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**Approved budget.** Total USD 30 per UTC month. Enforce one shared USD 27 reservation ceiling across providers and runs, including concurrent attempts. The USD 3 reserve is excluded from availability. See [cost policy](../../docs/09_COST_AND_DEPENDENCY_POLICY.md).

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Add Ollama, OpenAI and Gemini via Pydantic AI and neutral message mapping. Implement deterministic skill/local/escalation routing, model capability and egress checks, resource limits and per-attempt ledger controls.

**Additional acceptance and tests.** Verify ROUTE-01, LOCAL-01 and PROV-01 with fakes, HW-01 on the authorized local fixture, and controlled LIVE-01–03 after gate integration.

**Phase 0B-5 acceptance.** Keep model provisioning separate. Verify LOCAL-NET-01/02 and get frozen owner thresholds for HW-01 before enabling a real local model. Never auto-download or fall back to a cloud profile. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
