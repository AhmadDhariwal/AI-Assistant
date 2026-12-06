# P1-04 — Authenticated FastAPI

**Prerequisites.** P1-01–P1-03 complete. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: api schemas, dependencies, routes and service adapters. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Configure loopback and transport caps; enforce mandatory auth and minimal health; add typed routes and errors; delegate transitions and stop to service interfaces using inert fakes until gate integration.

**Acceptance criteria.** Auth and HTTP parity across all routes; no direct executor/provider path; asynchronous cancel and versioned resume verified.

**Required tests.** AUTH-01, AUTH-02, API-01, API-02 and mocked stop HTTP checks. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Deliver native/same-origin auth, conversation routes, minimal HTML/CSS/JS chat, history/selection, SSE and stop controls. Use typed progress/approval notifications and safe settings.

**Additional acceptance and tests.** Verify CHAT-01–03 with streaming fakes. No tool/agent output rendered as trusted markup.

**Phase 0B-5 acceptance.** Implement the Phase 1 same-origin pairing, short-lived tab bearer and revoke contract. Verify AUTH-PAIR-01/02 including stream expiry, Origin/CSRF and XSS defenses. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
