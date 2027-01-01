# P3-05 — Intelligent coordination offline acceptance

Baseline HEAD is 6c41d47134ca8b584cd2375d4e7ec0aa0ee6bbab, feature/P2. The pre-existing 22 staged P3-UX-04 files were preserved. All new package edits are unstaged. The real owner database, active instance, credentials and commissioning policies were excluded.

## What the application supports

In Auto mode, enter a request such as “Check system health” or “Find the authentication implementation in my workspace.” Review the bounded plan and start it. Workspace results identify verified source paths, line spans and hashes. Complex requests preview dependent actions and hand off to Research or Coding. Destination consent, R3 execution approval and independent patch application approval remain in their established screens.

The workflow panel appears in Chat, Tasks and Approvals. It shows actual step state, evidence references, selected destination, expected verification and cost cap. Refresh retrieves durable history. Select the previous workflow for a follow-up. Ambiguous references require clarification. A restart retains history and interrupts pending work. Continue opens that record and requires a fresh proposal for further execution.

For a complex plan, “Draft model review” places a constrained JSON planning prompt in Conversation mode with history disabled. The selected eligible model runs through the existing consent and ModelGateway path when the user sends it. “Check model suggestion” accepts only a completed same-conversation response from the selected destination, with a strict allowlisted dependency graph. Offline mock replies are not intelligent planning qualification.

## Reused boundaries and changes

Reused ModelGateway, ExecutionGate, budget ledger, RetrievalOrchestrator, public research and synthesis, CodingWorkflowManager, owner sessions, path validation and approval managers. Added planning/coordinator/workflow_store/workflow_routes, migration 0005, Angular workflow contracts/panel and integration across existing screens. No dependency, service or infrastructure was added. See ADR 0016.

The coordinator uses sequential dependent steps, deadline and cancellation checks, idempotency fingerprints and optimistic revisions. Failed prerequisites stop dependent work. Read-only inspection does not initialize a model. Provider eligibility remains manual, with explicit unavailable explanations. No cloud or mock fallback.

## Verified results

- PASS — Offline verified. Ruff check and format check passed for all 186 Python files. Mypy passed all 120 source modules. Offline uv lock verification resolved 93 packages.
- PASS — Offline verified. Angular production build, typecheck and 27 tests in 13 files passed.
- PASS — Offline verified. Ownership plus existing HTTP suite passed 65 tests. Coordinator suite passed 10 tests.
- PASS — Real browser verified. Actual Angular production build and FastAPI with isolated Chromium passed owner enrollment, remembered session after restart, deterministic research with citations, mock synthesis, coding rejection without start, running cancellation, patch rejection, separate application and byte-verified rollback in a disposable workspace, health planning, workspace planning, and durable Emergency Stop across restart.
- Chromium measurements from the isolated fixture were 17.94 and 18.53 seconds to the authenticated shell, 0.75 seconds for the health workflow, 5.78 and 1.20 seconds for shutdown, server peak working sets 121.13 and 115.03 MiB, and process CPU totals 32.81 and 9.70 seconds. These include fixture work. They are not steady-state idle CPU measurements.
- Consolidated command was `P104_RUN_BROWSER_FIXTURE=1 python -m pytest -q --tb=short` using the existing virtual environment. Result was **1,081 passed, 10 failed, 3 skipped in 1,178.91 seconds**. The captured report is artifacts/p305-regression.txt.
- Eight initial failures were resolved and verified by focused retests. Four coding failures were corrected by explicit UTF-8 decoding, and the six-test coding suite passed in 124.55 seconds. A coordinator test needed a refreshed session to distinguish its workflow deadline from the shorter legacy bearer expiry. Two Studio fixture failures were isolated from the active instance by unique fixture event names. The read-only enforcer plan test passed after restoring the Windows PowerShell module path in that test process. The three launcher/enforcer retests passed in 34.91 seconds.
- **BLOCKED** — Two existing standalone launcher tests require free port 8000 for PowerShell 5.1 and PowerShell 7. The owner instance occupies that port. It was deliberately preserved. Isolated managed mock startup, graceful shutdown, duplicate handling and rollback passed. A fresh full-suite green result is not claimed.

## Scenario coverage

| Scenario | Result and scope |
| --- | --- |
| 1 Health | PASS — Real browser, deterministic service |
| 2 Workspace authentication search | PASS — Real browser and actual local retrieval |
| 3 Research and cited synthesis | PASS — Real browser with deterministic research adapters and mock synthesis |
| 4 Combined inspect, research, fix and tests | PARTIAL — Plan and handoff integration implemented, individual specialists verified |
| 5 Continue previous task | PARTIAL — Durable history and reference resolution tested, fresh proposals required after interruption |
| 6 Cancellation | PASS — Offline browser simulated coding run cancelled |
| 7 Emergency Stop | PASS — Real browser, latch survived restart |
| 8 Unavailable local model | PASS — Offline API rejects unavailable destination, no fallback |
| 9 Reject execution | PASS — Browser, simulated coding runner never started |
| 10 Reject patch | PASS — Browser, original bytes unchanged |
| 11 Apply and rollback | PASS — Browser, disposable fixture, independent approval |
| 12 Owner session and history | PASS — Browser remembered session and history across restart, sign-out blocked subsequent access |

## Limitations and readiness

PARTIAL. Natural-language recognition is bounded deterministic classification with optional explicit model review. It does not yet autonomously resolve arbitrary requests. Model review requires an actual eligible destination and valid JSON. Specialist handoffs require user review in existing screens. Parallel read execution is deferred. Selected running workflows refresh every four seconds. Other history updates require explicit refresh. Automatic resumption, historical diff reconstruction, remembered artifact handles, automatic routing and platform authentication remain unavailable.

NOT TESTED. Live planning or new live delegation under this package. No paid request or Tavily credit was consumed. Real coding and research commissioning was not repeated. Lower-specification machine benchmarks and steady-state idle CPU profiling remain open. P3-06 production readiness remains gated on these limitations and a separately approved live qualification.

## Minimal future live proposal

Use the existing DeepSeek deepseek-flash nonthinking profile for one JSON planning request, maximum 2,048 input and 512 output tokens, 30-second deadline, cap 1,000 micro-USD. Use deterministic public research evidence first. A later separate approval can authorize one Tavily query with one credit and two static HTTPS reads. No current authorization covers it.

Use the commissioned Codex adapter and existing gpt-6-luna tariff for one disposable pricing task, maximum three broker requests, aggregate 20,000 input and 1,000 output tokens, 60-second execution and 30-second verification, cap 50,000 micro-USD. Aggregate proposed monetary ceiling is 51,000 micro-USD ($0.051). Enforce those aggregate limits in the qualification runner before authorization. Request fresh destination consent, single-use R3 execution approval and independent patch approval. Default live proposal rejects application after diff review. Record attestation, request counts, token usage, settled cost, zero uncertain holds, passing tests, file hashes and unchanged source workspace. Never reuse previous approval identifiers.
