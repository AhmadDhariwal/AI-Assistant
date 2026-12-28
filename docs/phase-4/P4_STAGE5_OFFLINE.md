# Phase 4 · Track D · Stage 5 offline handoff

**STAGE 5 BLOCKS READY TO JOIN** for offline integration review only. No registration, route,
phone navigation, feature switch, deployment or credential change is included. ADR-0011 credential
isolation and activation each require a separate owner decision. The existing approval for Stages
2–4 does not extend to Stage 5.

## Baseline and scope

The owner replaced the original folder and branch instruction. The sole new linked worktree is
`D:\AI-Assistant-D`, branch `feature/P4-D`, HEAD `3fb262daf2c4624b834e8c073a1b0660dfefa07e`.
Track B commit `10308f7` is an ancestor of `feature/P4` through merge `fc8ed8d`. Comparing
its 22 changed files against `3fb262d` found no differences. No Track B branch movement or
integration working-file changes. The baseline has `ENABLED_STAGE = 2` and only C1 in
`DONE_FIXES`. All 66 application operations remain refused under those defaults.

| Changed file | Purpose |
| --- | --- |
| `src/ai_assistant/api/coordinator.py` | Only existing file edited. Optional keyword-only `active` on check, run_planning, advance, refresh_evidence and claim. Laptop calls always use OwnerAuth. Remote calls require a positive device ID and live callback, including rechecks before planning submission and between local steps. |
| `src/ai_assistant/remote/tasking.py` | Unregistered factory for the exact 28 Stage 5 rows. Validates admission context, delegates to services, projects nested fields, prepares review text, and closes progress subscriptions. |
| `frontend/src/phone/work/task-start.component.ts` | Offline task request. |
| `frontend/src/phone/work/progress.component.ts` | Task steps, coding events and cancellation. |
| `frontend/src/phone/work/coding-proposal.component.ts` | Proposal only, with targets, workspace, tests and limit. |
| `frontend/src/phone/work/approval.component.ts` | Explicit decision, digest verification and read-only, wrapping or horizontally scrollable diff. |
| `frontend/src/phone/work/research-approval.component.ts` | Review the search scope and separately inspect the matching returned grant before running. |
| `frontend/src/phone/work/workflow-steps.component.ts` | Step permissions, limits, progress, revision-bound advance, handoff and cancel. |
| `frontend/src/phone/work/work.spec.ts` | Standalone Angular component tests in jsdom. Only the test imports these components. |
| `tests/integration/test_remote_stage5.py` | Offline handler matrix, disposable SQLite tests, race, stream and authorization regressions. |
| `docs/phase-4/P4_STAGE5_OFFLINE.md` | This handoff. |

## Behavior and boundaries

- The factory takes `services, coordinator, *, active, workflows=None, registry=PHASE_ONE`.
  It accepts only the core's remote principal matching the admitted device and the local owner.
  `active(admitted)` must check that same sign-in and remote period. Pass the server-derived
  `phone:<device.id>:<device.session>` to research, synthesis and model planning. Forward the original
  key to task intake, coding creation, retrieval and account verification. Permission checks and
  fresh passkey redemption remain the responsibility of Authority before invocation.
- The 28 names cover two general approval operations, seven coding operations, six research
  operations plus workspace retrieval, three planner task operations and nine workflow operations.
  No phone action for applying or rolling back a patch, deletion, reconciliation or resetting Stop.
- Only explicit response fields are released. Workspace-relative file names are necessary to
  distinguish targets and show diffs. Absolute host paths, raw tool output, backup identifiers,
  credentials, hidden fields and application approvals are excluded. Unsafe reviews give
  `laptop_only` or `REVIEW_ON_LAPTOP`. Treat either as an instruction to review on the laptop.
  Arbitrary free text cannot be proven secret-free by pattern matching. Keep credential isolation
  and adversarial disclosure testing as activation gates.
- General approval details come from the policy-validated owner view and a known tool schema.
  Unrecognized tools, undeclared arguments and incomplete scope stay on the laptop. The original
  content fingerprint and step version go back to the existing decision service. Rejection can
  omit both hashes. The adapter obtains the service-required fingerprint from the pending record.
  Approval additionally requires SHA-256 of the exact UTF-8 review text, verified on the phone and
  recomputed from a fresh view by the core. The service's atomic transition selects the winner.
- Coding execution uses the distinct immutable approval ID, step version 1 as created in
  `coding/workflow.py`, and the existing snapshot fingerprint. A proposal contains the goal,
  workspace, target names, context, model, verification and limits. No patch exists yet.
  Once staged, the full verified patch is available through `coding.proposals` as read-only
  `changes`. Missing, redacted, unsafe, oversized or mismatched data is never shortened to approve.
  If coding ever supports a second version per execution approval, first expose that version
  in `api/schemas.py` and `coding/workflow.py` and compare it transactionally in the service.
- The signed coding stream uses `subscribe_coding_events` on the event loop with the original
  live check. Preserve IDs, heartbeat and resync, expose only known stages, and close on
  cancellation, error, sign-out or explicit close even before the first event. The progress UI
  can use the stage label alone. Do not forward the upstream free-form message.

## Exact changes for a later join

These are proposals for the integration owner. No change below was made on this branch.

1. In `api/app.py`, after creating the shared services and coordinator and before
   `remote.start()`, register the factory with `remote.attach(...)` only for an approved
   integration configuration. In `remote/controller.py`, provide a public check taking
   `Admitted` which returns false without a current serving period and authority, otherwise
   calls `authority.still(admitted)` for that period. Bind it as `active`. Use the same tool
   registry as the laptop policy. In `remote/link.py` place stream admission inside the cleanup
   region so even a failure of `open_stream` closes the source, and decrement the authority
   counter only if acquired. Preserve the independent Emergency Stop path.
2. In `api/workflow_routes.py`, extract the existing linked branches of `coding_create_task`,
   `execute_research` and `research_synthesize` into shared functions implementing
   `tasking.WorkflowActions`. Both laptop routes and the future phone adapter must use them.
   The required signatures are
   `propose(principal, workflow, body, *, key, active) -> CodingTaskDetail`,
   `async research(principal, workflow, chat, body, *, session, active) -> ResearchTurnResponse`
   and `async synthesize(principal, workflow, chat, body, *, session, active) -> ResearchSynthesisResponse`.
   Forward `active` to `claim`, recheck before dispatch, retain the existing coding_request
   replay/relink ordering, workspace, verification, spending, source, destination and evidence
   checks, and all abandon, finish and link paths. The laptop still obtains its own session.
   Pass the implementation as `workflows=`. With no implementation the three requests containing
   `workflow_id` fail with 503 NOT_AVAILABLE and never fall through to unrelated work.
3. In `remote/permissions.py` add `query=(("cursor", "count"),)` to row 22, keeping C2 and
   `stream=True`. Send the last received number as `params.cursor` (integer 0 through
   2^53−1). The handler passes it as `after`. Resume at N+1 and reload status on 409.
   The present table refuses a cursor. Add `Rule.REJECT_FREE` to row 20 for coding rejections
   if implementing the same scan-free rejection as row 9. Currently row 20 still requires a
   passkey even though the adapter accepts rejection without a content fingerprint. Retain device
   signatures and all approval checks. Keep rows 19, 23, 30, 31 and both special prohibitions.
4. In `remote/confirmations.py`, extend `PhoneConfirmations._covered_match` and the token
   record, with a successful-primary callback from the core. Bind the actual returned reference
   and digest only after the primary service succeeds. Clear on failure, sign-out, period end,
   rotation, revocation, expiry or use. A primary is usable once and may cover exactly one
   follow-up within the existing 60 seconds and the service expiry. Never accept any reference
   or digest merely because it is well formed. Preserve the existing chat match.
   - For both pairs match device ID, session, owner, conversation ID, operation pair, exact
     integer expected_revision and workflow_id including absence. To cover linked requests, add
     `query=_WORK` to rows 34 and 36 so the primary can sign the same workflow as rows 33 and 35.
     Otherwise refuse a linked follow-up. Validate both strict bodies and require primary
     `confirmed=true`. Sign explicit defaults. Compare ordered lists, preserving types.
   - `research.authorize → research.run` must match query, allowed_domains, allowed_origins,
     max_search_results and max_pages_to_fetch. Match approval_ref and binding_digest to the
     actual returned authorization. Bind max_https_requests, search/credit caps, provider,
     monetary limit and expiry through that authorization. The run body has no max_https_requests.
     When no pages are requested the service returns empty origins and zero HTTPS requests.
     Otherwise it canonicalizes origins and uses at least the page count as the HTTPS limit.
     Show normalized scope and require a new review if it differs. Never silently broaden it.
   - `research.consent → research.synthesize` must match evidence_id, ordered citation_ids,
     exact question, profile_key to provider_profile, consent_id and synthesis_digest from the
     successful grant, including the same context, provider/model, wire limits, reservation and
     expiry. Preserve service-side recomputation and single use. The existing matcher supports
     chat only. There is no production research coverage yet.
5. In `frontend/src/phone/phone.component.ts` and its template import the six standalone
   components only after approval. Use `client.ts`'s existing read/signed calls with params,
   the original idempotency key, fresh confirmation and abort signal. Map the combined decision
   to row 9 with approval_id in params and task_id in the body, or row 20 with task_id in params
   and approval_id in the body. Keep decision, expected_version and, for approval, fingerprint
   and review_digest in the signed body. Never retry a decision. Pass an immutable review,
   render laptop-only refusals, and clear state on session end. Supply the current Tavily credit
   cap from trusted policy, show the grant, and send the explicitly reviewed run only. Render
   synthesis and planning consent with exact source IDs, messages, destination and spend before
   signing. Extend the reduced `coding.read` projection in `remote/reading.py` only behind
   the approved Stage 5 gate to reload pending reviews and complete patches after reconnection.
6. Keep `remote/constants.py` unchanged until the fixes are individually accepted and the owner
   authorizes Stage 5. At that later gate synchronize the enabled stage and accepted C1–C4 set
   in both core and gateway, and rebuild the phone assets. No new service, dependency, schema
   migration, global stylesheet, client transport or Angular build change is needed for these blocks.

## Verification

All commands ran from Track D or its frontend. Tests ran one file at a time.

| Command or check | Final result |
| --- | --- |
| `uv sync --frozen --offline` | 90 packages installed in the new worktree's .venv. Local copy fallback. |
| `npm.cmd ci --prefix frontend --offline --no-audit --no-fund --ignore-scripts` | 467 packages installed. Existing whatwg-encoding and glob deprecation warnings. No manifest or lock change. |
| `.venv\Scripts\python.exe -m pytest -q tests/integration/test_remote_stage5.py --tb=short --maxfail=10` | **159 passed**, 0 failed, 0 skipped in 13.25 s. pytest-asyncio emitted its existing unset fixture-loop-scope deprecation warning. |
| `ng.cmd test ai-assistant --watch=false --include=src/phone/work/work.spec.ts` via frontend/node_modules/.bin | **8 passed**, 0 failed, 0 skipped in one file, jsdom. |
| `npm.cmd run typecheck` | Passed all three configured TypeScript projects. |
| `ruff check` and `ruff format --check` on the three changed Python files | All passed, 3 formatted. |
| `mypy src/ai_assistant/remote/tasking.py src/ai_assistant/api/coordinator.py` | Passed, 2 source files. |
| `git diff --check` and status | No whitespace errors. Only the listed source, test and handoff paths. |

**167 tests passed in total.** The 112-case adapter matrix covers valid, malformed, wrong-owner
and ended-session calls for every handler with deterministic test doubles. The 50 synchronized
phone-approve/laptop-reject races are iterations of one test using the actual approval manager,
gate and disposable SQLite, each with exactly one winner. Tests also use the actual coordinator,
task intake, worker cleanup, proposal storage, code review and stream machinery. Synthetic
attestation and an inert runner replace external execution. No network host, port listener,
paid request, Tavily credit, live database, vault or .env was used.

A fresh reviewer reported 0 Critical, 1 High and 2 Medium findings. Removed free-form event
messages, strengthened path filtering, required known tool schemas and complete phone review
fields, and added a second explicit check of the issued research grant. A follow-up found one
remaining Medium case for a removed diff line beginning with an absolute path. Fixed it and
added a digest-valid regression test. The reviewer verified that fix by inspection. No open
Critical, High or Medium findings from that review.

**Deferred until joining** — run full regression and build checks only after coordination with
the integration agent. Exercise real admission, covered-passkey mismatches and replay, linked
workflows and recovery, both channels racing through the actual transports, cursor/resync and
stream exhaustion, T17 time limits and reboot cancellation, and laptop-only patch application.
Check 360 px layout, actual scrolling, focus, accessibility and Stop on hardware. jsdom checks
DOM behavior and simulated dimensions only. Live provider or credit use, credential isolation,
real phone access and activation each remain subject to the owner's separate authorization.

**STAGE 5 BLOCKS READY TO JOIN** — disconnected adapters and components have passed the focused
offline checks. The shared workflow actions, confirmation matching and registration above remain
integration work.
