# P3-05E — Intelligent assistant orchestration: offline acceptance

> **2026-12-24 P3-06 Update**: Follow-up P3-06 offline quality, toast, performance (`12.55% → 0.22%` idle CPU), `ap-doctor`, and consolidated regression results are recorded in [P3_06_FINAL_ACCEPTANCE.md](P3_06_FINAL_ACCEPTANCE.md). Personal-laptop live qualification of P3-06 Section 7 Items A, B, and C remains pending.

> **2026-12-24 Update**: Follow-up live qualification (Items A & B, personal laptop, schema v3 → v5 with verified backup, Studio v3.1) is recorded in [P3_05E_LIVE_ACCEPTANCE.md](P3_05E_LIVE_ACCEPTANCE.md). Item B **PASS** (live Tavily + guarded HTTPS + DeepSeek grounded synthesis, `$0.000217`); Item A **PARTIAL** (strict contract rejection verified live, `$0.000528`, prompt clarified offline awaiting 1 fresh accepted-plan test); Item C remains **EXCLUDED**. The original company-laptop offline acceptance record below (schema v5, 13 skipped Codex tests) is preserved verbatim as historical evidence.

Date: 2026-12-23. Branch `feature/P2`.

**Status: offline implementation complete. Live qualification is not authorized and has not run.**
No paid request, Tavily credit, commissioning step or owner database write was made by this package.

This report extends [P3-05](P3_05_ACCEPTANCE.md), which stays as the historical record. Its
"Draft model review" flow, where a prompt was copied into Conversation, is replaced by the
integrated planning described here.

## Git state

| | Start | End |
| --- | --- | --- |
| HEAD | `47ab18f8eaf303229732b19d8319d90f05d9681c` | unchanged |
| Working tree | clean | uncommitted changes from this package only |
| Index (`git ls-files -s`, SHA-256) | `f2cf2406…7eb5d` | unchanged |

Nothing was staged, committed, pushed, reset or merged.

## What the assistant now does

1. **Interprets the request.** Auto, Conversation and Action are classified by deterministic rules.
   A greeting or ordinary question stays a conversation and never creates a plan.
2. **Shows a plan.** Steps, dependencies, permissions, evidence, verification and cost caps appear
   in Chat. The owner can edit steps before starting. Every edit or start is bound to the exact
   revision that was reviewed.
3. **Can ask a model to plan.** This is optional and never automatic. The owner picks an eligible
   model, reviews the exact text, destination and maximum charge, and confirms one request.
4. **Connects the specialists.** Workspace evidence, public research, cited synthesis and the coding
   goal are prepared from earlier steps. No copying between screens is needed.
5. **Keeps approvals separate.** Research, synthesis, coding execution (R3) and patch application
   each keep their own review. Completing one never approves another.
6. **Answers follow-ups from records.** "Continue the previous task", "Explain what you changed",
   "Run the remaining tests", "Use the research results from earlier", "Review the proposed patch
   again" and "What tasks are still pending?" resolve to stored workflows. If more than one matches,
   the assistant asks which one.

## Architecture

| Part | Responsibility |
| --- | --- |
| `api/planning.py` | Deterministic classification, workflow model, routing and state settlement |
| `api/plan_contract.py` | Planning prompt and strict validation of model-proposed and owner-edited plans |
| `api/recommendations.py` | Explained, ranked destinations. It never selects or runs one |
| `api/coordinator.py` | Previews, planning, follow-ups, handoffs, evidence checks and step execution |
| `api/workflow_routes.py` | Authenticated routes. Existing specialist routes accept a workflow ID |
| Angular `workflow*.component.ts` | Plan, editor, review and continuation inside Chat, Tasks and Approvals |
| Angular `coding-task.component.ts` | One coding review shared by Chat and the Coding screen |

Existing ModelGateway, ExecutionGate, consent, budget ledger, retrieval, research, synthesis and
`CodingWorkflowManager` paths are reused. See
[ADR 0016](../adr/0016-user-driven-workflow-coordination.md#amendment-p3-05e-2026-12-23).

**Dependencies added:** none. **Database changes:** none. No migration was added or edited. A
read-only check found the owner database at current schema v5, so no migration authorization is
needed. Workflow state stays in the existing 32 KiB snapshot. Evidence text is not stored there,
only references and hashes.

### Changed files

23 files changed and 11 were added.

- **Backend** (`src/ai_assistant/`): `api/coordinator.py`, `planning.py`, `services.py`,
  `workflow_routes.py`, `workflow_store.py`, `runtime/hardware.py`; new `api/plan_contract.py` and
  `api/recommendations.py`.
- **Frontend** (`frontend/src/`): `core/api/workflows.ts` and its spec, `conversation.store.ts` and
  its spec, `research.store.ts`, the chat, coding, research and workflow components,
  `styles/_features.scss`; new coding-task, workflow-editor and workflow-review components and
  `workflow-planning.spec.ts`.
- **Tests**: `test_coordinator_p305.py`, `test_chat_admission_browser.py`; new
  `test_plan_contract.py`, `test_orchestration_p305e.py`, `test_orchestration_browser_p305e.py` and
  `orchestration_fixture.py`.
- **Documents**: README, roadmap, ADR 0016, API contracts, API inventory and this report.

### Plan contract

A model may propose at most 6 steps from the actions that the request already allows. The reply is
rejected, and the current plan kept, if it contains:

- unknown fields, repeated keys, prose around the JSON or more than 8,192 characters;
- an action, specialist or workspace that is not allowed or available;
- cyclic, forward, repeated or missing dependencies;
- commands, URLs, file locations outside scope, hashes or claimed results;
- evidence that no earlier step collects;
- costs or deadlines above the server's limits.

Permissions, limits and verification rules are always rebuilt by the server.

## Defects found and fixed

| Defect | Correction |
| --- | --- |
| A finished cloud reply could briefly disappear or never show as saved. This was the intermittent "saved reply" failure recorded in the Studio v3.1 report. | Streaming text is shown only while its turn is active, older refresh responses are discarded, and a turn that ends without a reply reports its real failure. No sleep or retry was added. |
| The first planning request returned 500 because its request key used an invalid character. | Key format corrected and covered by tests. |
| A step's review could stay stale after Refresh. | The review now follows every plan update. |
| The plan editor made the whole page scroll. | Layout contained, with a browser assertion. |
| The admission browser fixture could read its request counter while it was being rewritten. | The counter is now append-only. This was a test defect. |

## Verification

Labels: **real** means the actual component ran. **Simulated** means provider, search or
coding-agent output came from a local fixture.

### Static checks and frontend

| Command | Result |
| --- | --- |
| `ruff check src tests` | PASS |
| `ruff format --check src tests` | PASS, 195 files |
| `mypy` | PASS, 125 source files |
| `uv lock --check --offline` | PASS, 93 packages |
| `git diff --check` | PASS |
| `npm run typecheck` | PASS |
| `npm test -- --watch=false` | PASS, 57 tests in 19 files |
| `npm run build` | PASS, 473.76 kB initial, 117.78 kB transfer |

### Backend and regression

The regression ran as separate `python -m pytest` groups in parallel, not as one full-suite command.

| Group | Result |
| --- | --- |
| Plan contract, orchestration, coordinator, ownership | 94 passed |
| Unit, Angular integration, launch, portability, policy | 262 passed, 1 skipped |
| Retrieval, storage, task lifecycle, P2, voice, orchestration | 194 passed, 1 skipped |
| Admission, HTTP and unified chat, lifecycle, DeepSeek | 117 passed |
| Synthesis, research, account, hybrid | 82 passed, 3 skipped |
| Gateway, Direct, Ollama, billing, live-chat fixtures | 97 passed, 17 skipped |
| Desktop, LPAC, WFP removal, policy verifier, speech host | 158 passed |
| P1 acceptance, direct qualification, hardware, isolation | 88 passed |
| Tool paths, Git broker, fixtures, P1-07 runtime | 79 passed, 5 skipped |
| Coding P3-04A, P3-04C and Codex P3-04B | 27 passed, 13 skipped, **2 failed**; see below |

Some groups overlap, so these counts must not be added together.

**Failures seen, and their disposition**

- Two Codex broker tests hit local read timeouts while four groups ran in parallel. The Codex file
  then passed alone (9 passed, 7 skipped).
- `test_live_streaming_cancellation_suppresses_late_deltas_and_retains_hold` failed once under
  parallel load. It allows a fixed 150 ms for text delivery before Stop, and undelivered text is
  deliberately dropped after Stop. It passed 6 of 6 repeats alone. The streaming code was not changed.
- `test_submission[hybrid]` failed once because of the fixture counter defect above. All three modes
  passed after the correction.

### Real Chromium against the production bundle

FastAPI, SQLite, sessions, consent, budget, approvals, retrieval, patch application and rollback
were real. Provider, search and coding-agent output was simulated.

| Suite (`P104_RUN_BROWSER_FIXTURE=1`) | Result |
| --- | --- |
| `test_orchestration_browser_p305e.py` | 3 passed (29.5 s, 43.2 s and 48.2 s) |
| `test_chat_admission_browser.py` (cloud, hybrid, mock) | 3 passed |
| `test_studio_workflows.py` | 1 passed |
| `test_browser_chat.py` | 4 passed |
| `test_live_browser_chat.py` | 38 of 39 passed, then the remaining test 6 of 6 alone |
| `test_local_ollama_chat.py` | 12 passed |
| `test_local_launcher.py`, PowerShell 5.1 and 7 | 16 passed, 2 blocked |

The new P3-05E tests recorded zero CSP violations and zero unexpected console errors. One expected
409 is asserted.

| # | Scenario | Result |
| --- | --- | --- |
| 1 | Mock conversation | PASS — Offline verified |
| 2 | Cloud conversation with consent | PASS — Offline verified, simulated provider |
| 3 | Auto conversation | PASS — Offline verified |
| 4 | Action health workflow | PASS — Offline verified |
| 5 | Multi-turn conversation | PASS — Offline verified |
| 6 | Workspace analysis | PASS — Offline verified, real local retrieval |
| 7 | Research, then synthesis | PASS — Offline verified, simulated search and provider |
| 8 | Model-assisted plan review | PASS — Offline verified, simulated provider |
| 9 | Workspace, research and coding combined | PASS — Offline verified, simulated specialists |
| 10 | Coding execution rejected | PASS — Offline verified |
| 11 | Coding verification and patch review | PASS — Offline verified, simulated agent |
| 12 | Separate patch application and rollback | PASS — Offline verified, real files in a disposable workspace |
| 13 | Continue a previous workflow | PASS — Offline verified |
| 14 | Cancellation and Emergency Stop | PASS — Offline verified |
| 15 | Unavailable provider, no fallback | PASS — Offline verified |
| 16 | Session and workflow history after restart | PASS — Offline verified |

### Blocked or not tested

| Item | Status |
| --- | --- |
| Two launcher tests and two older browser tests that need port 8000 | BLOCKED. The owner's running instance was left alone. |
| Tests that use the pinned Codex runtime (13 skipped) | BLOCKED on this computer. Codex, or its policy enforcer, is not installed here. |
| Live model planning and live connected workflows | NOT TESTED. Needs authorization. |
| Quality of plans from a real model | NOT TESTED |
| Idle CPU, memory and low-specification performance | NOT TESTED |
| Single uninterrupted full-suite run | Deferred to P3-06 |

## Portability

No path, user name, SID, database location or firewall value was added to source. `ap-status` and
`ap-doctor` were run read-only and worked. `ap-status` ran under PowerShell 5.1 and 7, `ap-doctor`
under 5.1. Launch scripts were not changed. Commissioning remains specific to each computer.

## Security guarantees kept

- Loopback only, authenticated owner sessions and strict CSP.
- A plan is only a proposal. Model output cannot grant permission, raise a limit or run a command.
- Every cloud request needs review of its exact content and destination, and consent is used once.
- An unavailable destination is reported. Nothing is substituted or retried.
- Evidence is checked again before each handoff. Changed or expired evidence stops the workflow.
- Text derived from sources flagged for prompt injection is not passed to a specialist.
- Planning exchanges never enter later chat context.
- Restart interrupts open work. Approvals are not reused and nothing resumes by itself.
- Emergency Stop blocks planning, steps and handoffs. An unconfirmed charge stays reserved.
- The $27 operating ceiling and $3 protected reserve are unchanged.

## Limitations

- Rules recognize common wording. An unclear request asks for clarification or can use model planning.
- DeepSeek Flash accepts at most 1,792 bytes per request here. Long objectives need shortening, and
  synthesis uses only the evidence that fits.
- Collected evidence is held in memory for 10 minutes and is lost at restart.
- Steps run one at a time. Parallel execution is not implemented.
- Disposable coding copies, full diffs and rollback handles are unavailable after a restart.
- A server started before this change must be restarted to match the new frontend bundle.

## Proposed live qualification — not authorized

All content is synthetic and public. Each request still needs its own confirmation in the Studio.
There are no automatic retries, and a failed item stops the run.

| Item | Limits | Maximum spend |
| --- | --- | --- |
| **A. Structured planning** with DeepSeek `deepseek-flash`, no reasoning | 1 request, 2,048 input and 512 output tokens, 90 s | $0.001229 |
| **B. Research, then synthesis** (optional) | 1 Tavily search and up to 3 page reads in 60 s, then 1 DeepSeek request with the limits of A | 1 free credit and $0.001229 |
| **C. Coordinated coding task** with commissioned Codex in a disposable workspace | Up to 4 model requests, 60 s execution, independent `unittest` | $0.050000 |
| **Total** | | **$0.052458 and 1 credit** |

The DeepSeek bound is 2,048 × $0.30 plus 512 × $1.20 per million tokens, rounded up. That reviewed
tariff expires on **2027-01-01 00:00 UTC**. After that, A and B fail closed until prices are verified again.

**Preconditions**

- A and B: restart the Studio in cloud mode (`ap-clp`). It was running in local mode.
- C: run only on a computer where Codex is already commissioned. It cannot run on this one. Copying
  an attestation from another computer is not permitted, and commissioning here would need separate
  authorization.

**Pass criteria**

- A: the reply passes the plan contract, or is rejected with the current plan unchanged. Only an
  accepted plan qualifies model planning.
- B: every citation matches collected evidence.
- C: tests pass, only expected files change, and the source workspace is unchanged. The patch is
  reviewed and then rejected by default.
- All: request count, tokens and settled cost are within the limits, with zero open or uncertain
  reservations.

## P3-06 readiness

**PARTIAL.** Offline orchestration is ready. P3-06 still needs the live qualification above, one
uninterrupted full regression with port 8000 free, the Codex tests on a commissioned computer, and
performance measurements.
