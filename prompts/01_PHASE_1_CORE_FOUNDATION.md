# Phase 1 — Core local assistant entry point

Read AGENTS.md and the [roadmap gate](../docs/08_ROADMAP_AND_GATES.md). Confirm explicit authorization to begin. Use the single canonical [P1-01 through P1-08 backlog](../docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md) and its individual [work package prompts](phase-1/). Start only the next accepted work package. Use mocks by default. CI is permanently offline, regardless of configuration or authorization. P1-08 collects actual LIVE-01–03 evidence only after P1-07 passes, in separately authorized development/test runs outside CI under the [opt-in live testing controls](../docs/07_TEST_STRATEGY.md#opt-in-live-provider-acceptance). Phase 2+ and runtime access to protected paths remain out of scope.

The owner accepted [ADR-0006](../docs/adr/0006-local-first-hybrid-intelligence-and-conversation.md) on 2026-12-06. Before starting, confirm separate authorization for P1-01. The eight packages retain their order and cover local text chat, provider-neutral history and direct/local/controlled hybrid routing. Basic voice remains Phase 2.

Read the [independent review remediation](../docs/reports/phase-0b-5-review-findings-remediation-2026-12-06.md) before starting. The seven review findings and their implementation acceptance tests remain mandatory. P1-01 has not been authorized.
