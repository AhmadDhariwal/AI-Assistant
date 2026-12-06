# P1-01 — Configuration and Bootstrap

**Prerequisites.** Phase 0B gate and explicit owner start authorization. Read AGENTS.md, the [canonical backlog](../../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md), [architecture](../../docs/03_ARCHITECTURE.md) and [test strategy](../../docs/07_TEST_STRATEGY.md). Verify the applicable gate before editing.

**Scope and expected files/components.** Under `src/ai_assistant/` and the matching `tests/` suites: config, bootstrap, logging, package entry point. Change project configuration or docs only where required for this work package.

**Restrictions.** Keep the approved dependency versions and workspace boundary. Use temporary fixtures, no protected user data or live calls. No Phase 2+ work and no additional work-package implementation.

**Implementation sequence.** Validate owner token, paths, provider-disabled defaults and limits; install redacted logging; wire entry point and process lifecycle; reserve database open until P1-02.

**Acceptance criteria.** Missing/invalid token blocks startup; loopback settings and redaction validated; clean entry point imports.

**Required tests.** AUTH-01 (settings subset), packaging/import and log-redaction tests. Run applicable pytest, Ruff and mypy checks and inspect the diff.

**Final report.** Summary, changed files, dependencies and rationale, exact test commands/results, security decisions, limitations and next authorized step. Identify any disabled capability or unverified gate.

**ADR-0006 proposal (after independent review, owner acceptance and Phase 1 authorization).** Validate local-only Ollama endpoint and model settings, local resource limits, explicit cloud test profiles and owner chat settings. Default to offline/mock and fail closed for unavailable local profiles.

**Additional acceptance and tests.** Config tests reject unsafe endpoint, redirects and escalation; check conversation defaults.

**Phase 0B-5 acceptance.** Validate native/bootstrap settings, browser session TTL defaults, enrolled local model configuration and fail-closed OS isolation prerequisites. Provisioning is a separately authorized maintenance path. See the [review test matrix](../../docs/07_TEST_STRATEGY.md#review-findings-tests).
