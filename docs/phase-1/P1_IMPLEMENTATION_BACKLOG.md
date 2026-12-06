# Phase 1 implementation backlog

Canonical order frozen in Phase 0B-2. Scope below incorporates ADR-0006, accepted on 2026-12-06. The seven Phase 0B-5 acceptance gates remain mandatory. This is a specification. Begin only after the [Phase 0B gate](../08_ROADMAP_AND_GATES.md) and owner start authorization. Use the acceptance IDs in [test strategy](../07_TEST_STRATEGY.md). Keep Python 3.12 and the existing dependency versions.

## P1-01 — Configuration and Bootstrap

Prerequisites: Phase 0B gate and explicit owner start authorization.

Expected components: config, bootstrap, logging, package entry point.

Implementation order: Validate owner token, paths, provider-disabled defaults and limits; install redacted logging; wire entry point and process lifecycle; reserve database open until P1-02.

Acceptance: Missing/invalid token blocks startup; loopback settings and redaction validated; clean entry point imports.

Required tests: AUTH-01 (settings subset), packaging/import and log-redaction tests.

ADR-0006 scope: Validate local-only Ollama endpoint and model settings, local resource limits, explicit cloud test profiles and owner chat settings. Default to offline/mock and fail closed for unavailable local profiles.

Acceptance extension: Config tests reject unsafe endpoint, redirects and escalation; check conversation defaults.

[Implementation prompt](../../prompts/phase-1/P1-01_CONFIGURATION_AND_BOOTSTRAP.md)

## P1-02 — SQLite and Persistence

Prerequisites: P1-01 complete; ADR-0003 and lifecycle schema frozen.

Expected components: storage connections, migration resources, repositories, ledger and recovery records.

Implementation order: Acquire stable process lock before opening DB; initialize profiles; implement atomic migrations; add typed repositories for task/step/approval/audit/control and ledger; expose recovery primitives and verify restore.

Acceptance: One process owns storage; verified PRAGMAs; rollover, migrations and rollback persist atomically. Concurrent admissions share the USD 27 settled-plus-held hard ceiling within USD 30/month and cannot access the USD 3 reserve; no runtime DB used by tests.

Required tests: DB-01, DB-02, DB-03 and storage-level REC-01, COST-01, COST-02.

ADR-0006 scope: Add conversation, message and turn repositories and migrations with revision/idempotency, retention duties and optional task association. Keep UTC holds at USD 27 with USD 3 protected.

Acceptance extension: Verify CHAT-01 persistence and provider-turn ledger association in temp databases.

[Implementation prompt](../../prompts/phase-1/P1-02_SQLITE_AND_PERSISTENCE.md)

## P1-03 — Task Domain and Lifecycle

Prerequisites: P1-02 complete; storage interfaces frozen.

Expected components: domain models, Task Manager and transition/recovery services.

Implementation order: Implement typed task and step transitions, version checks and atomic claim; intake replay; cancellation states; resume and restart reconciliation using storage primitives.

Acceptance: All illegal paths rejected; idempotency and checkpoint behavior match docs/05; uncertain effects cannot dispatch.

Required tests: API-01, API-02, REC-01 and domain portions of EXEC-01.

ADR-0006 scope: Define separate conversation/turn transitions and task handoff. One active turn, explicit action only, and separate stop-generation versus task cancellation.

Acceptance extension: Verify CHAT-01/02 state, replay and interruption rules alongside canonical task tests.

[Implementation prompt](../../prompts/phase-1/P1-03_TASK_DOMAIN_AND_LIFECYCLE.md)

## P1-04 — Authenticated FastAPI

Prerequisites: P1-01–P1-03 complete.

Expected components: api schemas, dependencies, routes and service adapters.

Implementation order: Configure loopback and transport caps; enforce mandatory auth and minimal health; add typed routes and errors; delegate transitions and stop to service interfaces using inert fakes until gate integration.

Acceptance: Auth and HTTP parity across all routes; no direct executor/provider path; asynchronous cancel and versioned resume verified.

Required tests: AUTH-01, AUTH-02, API-01, API-02 and mocked stop HTTP checks.

ADR-0006 scope: Deliver native/same-origin auth, conversation routes, minimal HTML/CSS/JS chat, history/selection, SSE and stop controls. Use typed progress/approval notifications and safe settings.

Acceptance extension: Verify CHAT-01–03 with streaming fakes. No tool/agent output rendered as trusted markup.

[Implementation prompt](../../prompts/phase-1/P1-04_AUTHENTICATED_FASTAPI.md)

## P1-05 — ModelGateway and Privacy

Prerequisites: P1-01–P1-04 complete; ledger and policy interfaces fixed.

Expected components: llm gateway, adapters, egress policy and reservation service.

Implementation order: Define provider-neutral schemas and offline test model; add OpenAI and Gemini transport fixtures; implement all seven egress permissions, scoped workspace grants and bounded pricing; enforce per-attempt reservation, settlement, usage and retry limits.

Acceptance: Verify both provider shapes offline. Support explicit live OpenAI/Gemini testing with bounded token, request, retry and spend controls, actual response evidence and per-attempt settlement. Retain ambiguous holds and require independent destination authorization for fallback.

Required tests: PROV-01, PRIV-01, PRIV-02, COST-01 and COST-02 with mocked transport. Implement the LIVE-01–03 opt-in harness. Collect real evidence only in an explicitly enabled run after the shared gate is integrated.

ADR-0006 scope: Add Ollama, OpenAI and Gemini via Pydantic AI and neutral message mapping. Implement deterministic skill/local/escalation routing, model capability and egress checks, resource limits and per-attempt ledger controls.

Acceptance extension: Verify ROUTE-01, LOCAL-01 and PROV-01 with fakes, HW-01 on the authorized local fixture, and controlled LIVE-01–03 after gate integration.

[Implementation prompt](../../prompts/phase-1/P1-05_MODEL_GATEWAY_AND_PRIVACY.md)

## P1-06 — Policy, Approval and Safe Tools

Prerequisites: P1-01–P1-05 complete; platform fixture runner available.

Expected components: policy, approvals, tool registry, Windows path guard and read-only Git adapter.

Implementation order: Implement default-deny policy and approval snapshots; prototype validated-handle read/list; define isolated read-only status and separately gated diff; add verifiers/audit; enable only proven scopes.

Acceptance: Approval matches exact action, expiry and version. No real tool enabled without its Windows isolation evidence. Writes disabled.

Required tests: APP-01, APP-02, SEC-WS-01 through SEC-WS-15 as applicable.

ADR-0006 scope: Share registry, approvals and policy across direct skills and all providers. Register typed Windows candidates under Phase 1 schema/mock or approved safe tool scope. Defer real desktop skills to Phase 2.

Acceptance extension: Verify ROUTE-01, APP and SEC-WS cases. Local output cannot grant permissions.

[Implementation prompt](../../prompts/phase-1/P1-06_POLICY_APPROVAL_AND_SAFE_TOOLS.md)

## P1-07 — Worker, Orchestrator and Verifier

Prerequisites: P1-01–P1-06 complete and their interfaces stable.

Expected components: worker, orchestrator, shared execution gate, executor and verifier.

Implementation order: Wire bounded claims and proposal loops; implement serialized durable launch, stop and cancel; quiet active local work and reconcile startup; independently verify outcomes.

Acceptance: One dispatch path across providers and tools; both race orderings hold; no duplicate execution or false success under uncertain evidence.

Required tests: EXEC-01, EXEC-02, REC-01, APP-01, APP-02, INT-01.

ADR-0006 scope: Integrate conversation orchestrator, explicit task handoff, sanitized progress/approvals, SSE, generation cancellation and shared gate, verifier and recovery.

Acceptance extension: Verify CHAT-02, EXEC and REC cases including independent linked task cancellation and no cloud fallback.

[Implementation prompt](../../prompts/phase-1/P1-07_WORKER_ORCHESTRATOR_AND_VERIFIER.md)

## P1-08 — Integration and Release Acceptance

Prerequisites: P1-01–P1-07 complete.

Expected components: integration, provider and security tests; documentation and acceptance record.

Implementation order: Run locked package checks and the documented acceptance matrix; run real Windows fixture tests and mocked end-to-end scenarios; record disabled options, known limits and gate evidence.

Acceptance: Release evidence matches enabled capabilities; missing required fixture coverage blocks enablement; capture LIVE-01–03 for both providers in opted-in development runs before stating their live behavior is verified. Ordinary CI and pytest stay offline.

Required tests: All Phase 1 tests in docs/07 and the phase exit gate in docs/08.

ADR-0006 scope: Run chat, provider, offline-model, budget and security acceptance. Benchmark the authorized local profile before enablement and validate each cloud profile only through explicit bounded tests outside ordinary CI.

Acceptance extension: Collect CHAT-01–03, ROUTE-01, LOCAL-01, HW-01, COST and security evidence and gated LIVE-01–03. Record unavailable/disabled cases.

[Implementation prompt](../../prompts/phase-1/P1-08_INTEGRATION_AND_ACCEPTANCE.md)

## Dependency and release rules

Use the sequence P1-01 → P1-02 → P1-03 → P1-04 → P1-05 → P1-06 → P1-07 → P1-08. Do not implement competing persistence, lifecycle, or dispatch contracts in parallel. A discovered inconsistency is resolved in the canonical documents before a dependent package changes code. Keep workspace/Git candidates disabled until their isolation gates pass. Use temporary synthetic databases and Windows fixtures. Live tests are approved only with explicit run opt-in and [the test controls](../07_TEST_STRATEGY.md); ordinary tests and CI remain offline. Later phase work requires separate authorization.

Phase 0B-5 acceptance refinements do not alter package order: enforce owner pairing and browser token lifetime in P1-01/P1-04, conversation cancellation ordering in P1-02/P1-03/P1-07, inference isolation and HW-01 in P1-05/P1-08, and phase-limited shared tool policy in P1-06. See [review findings tests](../07_TEST_STRATEGY.md#review-findings-tests).
