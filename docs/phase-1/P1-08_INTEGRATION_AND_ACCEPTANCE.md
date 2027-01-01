# P1-08 integration and final Phase 1 acceptance

Acceptance date: 2026-12-11. Repository: `D:\AI-Assistant`, branch `feature/P1`.
Scope: the [P1-08 prompt](../../prompts/phase-1/P1-08_INTEGRATION_AND_ACCEPTANCE.md),
[backlog](P1_IMPLEMENTATION_BACKLOG.md), [test strategy](../07_TEST_STRATEGY.md) and
[Phase 1 gate](../08_ROADMAP_AND_GATES.md#later-gates).

## Implementation and evidence boundaries

The existing P1-01 through P1-07 implementations were retained. Before editing, the complete
strict offline suite passed **307 tests, zero failures and zero skips**. The existing
`tests/integration/fixture_process.py` compatibility change was present at entry and was not
modified by P1-08. Historical P1-06 reports describe earlier host limitations; current strict
fixture results in this report are the evidence for this acceptance run.

P1-08 adds fourteen regression cases and strengthens `llm/live_harness.py`:

- Each provider/test pair has an independent result. The matrix rejects missing, duplicate or
  extra entries. Unexecuted, blocked and failed results require a sanitized reason.
- A live PASS requires scoped, settled live-attempt evidence and cannot be produced by changing
  the status of successful mock evidence. Executed evidence carries destination/model, run and
  authorization references, attempt IDs, provider request IDs when available, usage, settlement
  and integer micro-USD amounts. Uncertain delivery can record unavailable usage and its retained
  hold; it cannot become PASS or a fabricated settled usage record.
- The mock harness accepts the existing lifecycle revision check. Its six integrated cases
  start a real conversation turn in a temporary database, pass through that database's shared
  execution gate, observe a durable SENDING reservation before transport, and settle through the
  existing ledger. Stale/ineligible turns cannot send or reserve funds.
- LIVE-01 mocks validate a typed plan. LIVE-02 mocks validate a proposal and separately account
  for the synthetic tool-result continuation. LIVE-03 mocks validate usage and settlement.
  Each mock response records 30 total tokens and 48 micro-USD; LIVE-02 records two attempts.
  These are synthetic fixture measurements, not provider usage or a pricing recommendation.

No second ledger, conversation store, orchestrator or execution gate was introduced. No task
state, approval-consumption rule, architecture, ADR, dependency or deadline was changed.

## Integrated acceptance

| Contract | Evidence exercised by the offline suites |
| --- | --- |
| AUTH-01/02, AUTH-PAIR-01/02, CHAT-03 | Native pairing, one-use/expired codes, sessions and revocation, strict Host/Origin/marker checks, CSP, inert content rendering and real disposable Chromium. |
| API-01/02, CHAT-01/02 | Revision checks, exact idempotent replay, conflicting keys, persistence, stream recovery and explicit once-only task handoff. |
| APP-01/02, INT-01, ROUTE-01 | Immutable approval snapshots, expiration/revocation, typed proposals, deterministic metadata execution, separate verification and denial of disabled tools. |
| EXEC-01/02, CANCEL-01/02 | Both dispatch/stop orderings, suppression of late deltas, separate turn stop/task cancellation, cleanup before completion, durable emergency latch and guarded reset. |
| REC-01 | Original committed evidence and attempt reused only for verification; no new intent, execution attempt, approval consumption or action replay. Ambiguous effects and unconfirmed cleanup remain quarantined across restart. |
| DB-01/02/03 | Temporary SQLite migrations, WAL/PRAGMAs, process ownership, concurrency, durability, backup and guarded restore. |
| COST-01/02 | Shared 27,000,000 micro-USD admission ceiling, protected 3,000,000 micro-USD reserve, separate retry reservations, idempotent settlement, rollover and uncertain holds. |
| PRIV-01/02, PROV-01 | Seven classifications, scoped destination grants, bounded requests, current pricing, schema/usage validation, secret redaction, no unauthorized fallback and offline SDK transports. |
| SEC-WS-01–15 | Disposable Windows path, reparse, hard-link and symlink fixtures; fixed read-only Git candidates, LPAC host-read/write/network/child-process denial, bounded output/time and repository integrity. |

Security fixtures qualify their tested disposable boundaries. They do not enroll the owner's
workspace or activate production filesystem/Git tools. The default runtime task catalog remains
the deterministic `system_health` and `project_metadata` fixtures. The Windows Job Object tests
exercise observed child-tree cleanup without adding a shell tool.

## Live provider results

No separate live-run authorization or reviewed live destination/model/pricing profile was supplied
for this run. Credential presence was not inspected. The installed transport paths remain
mock-only, and real provider enablement remains rejected. No provider request was made and no
real charge or usage was incurred. Offline opt-in/CI-denial tests do not qualify live behavior.

| Provider | Test | Result | Missing prerequisite / reason | Actual evidence, usage and settlement |
| --- | --- | --- | --- | --- |
| OpenAI | LIVE-01 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live request ID, response, usage or settlement. |
| OpenAI | LIVE-02 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live proposal/continuation, request ID, usage or settlement. |
| OpenAI | LIVE-03 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live reservation, request ID, usage or settlement. |
| Gemini | LIVE-01 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live request ID, response, usage or settlement. |
| Gemini | LIVE-02 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live proposal/continuation, request ID, usage or settlement. |
| Gemini | LIVE-03 | NOT RUN | Separate authorized live run and reviewed destination profile absent; live transport disabled. | No live reservation, request ID, usage or settlement. |

Before a future live qualification, review the actual network transport and integrated admission
path, then require separate owner opt-in for each reviewed destination and test run. Use only
synthetic/public input; freeze finite input/output tokens, request/retry counts, deadline and run
spending, use the shared ledger and independent destination egress grants, and retain ambiguous
charges. Keep SDK retries disabled. Record sanitized results, actual provider request IDs where
available, actual usage and settlement separately for all six rows. CI and ordinary tests remain
permanently offline; no credential, selector or authorization can enable live CI calls.

## Local inference and remaining Phase 0B-5 gates

| Gate | Status | Evidence / enablement boundary |
| --- | --- | --- |
| LOCAL-NET-01 | BLOCKED | No exact enrolled Ollama process/artifact boundary or qualifying OS network evidence. Git LPAC evidence does not qualify inference. |
| LOCAL-NET-02 | BLOCKED | Mock endpoint/tag/proxy/redirect denials pass; real profile tamper, policy drift, restart and quarantine evidence absent. |
| HW-01 | NOT RUN | Separate provisioning/benchmark authorization, qualifying LOCAL-NET evidence, enrolled candidates and frozen owner-approved thresholds absent. |
| AUTH-PAIR | Covered by strict offline regression | Native credential isolation, browser origin, session, expiration and replay requirements remain mandatory. |
| CANCEL | Covered by strict offline regression | Stop orderings, quiescence, child-tree cleanup, restart and uncertain billing are exercised with controlled fixtures. |
| AGENT-ISO | Deferred, disabled | Specialist coding-agent isolation belongs to Phase 3; P1-08 does not enable a launcher. |
| RETRIEVE | Deferred, disabled | Retrieval destinations and authenticated browser adapters remain independently gated in Phase 3. |
| REMOTE-GATE | Deferred, disabled | Phase 4 remains blocked on an owner-accepted transport ADR. |

The seven Phase 0B-5 findings remain intact: inference isolation, browser pairing, cancellation,
coding-agent isolation, retrieval, remote transport and hardware qualification. See the
[canonical review matrix](../07_TEST_STRATEGY.md#review-findings-tests).

LOCAL-01 has mock-only evidence. Before any real local inference, use the exact inference identity
and children to demonstrate permitted gateway loopback access and denied reachable external,
LAN, DNS, IPv4/IPv6 and relay sinks; test artifact and policy changes, redirects, proxies and
cloud tags. Provisioning and HW-01 require their own authorization. Follow the
[HW-01 protocol](../07_TEST_STRATEGY.md#hw-01-reproducibility-and-selection): freeze owner-approved
workloads/thresholds before scoring, record artifact/runtime and host configuration, cold/warm
samples, latency, resource use, correctness, concurrency impact and failed runs. No threshold or
model selection is invented here. Real inference stays disabled; one-resident-model and
one-active-inference limits, the pinned loopback endpoint and no-cloud-fallback rules remain.

## Reproduction and validation record

Use the existing locked environment from the repository root. These settings require the real
Windows fixtures and prevent missing LPAC/symlink evidence from being reported as a passing skip:

```powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
$env:P106_REQUIRE_LPAC='1'
$env:P106_REQUIRE_SYMLINKS='1'
$env:UV_OFFLINE='1'
$env:UV_NO_ENV_FILE='1'
$env:PYTHONDONTWRITEBYTECODE='1'
.venv/Scripts/python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short -ra -o asyncio_default_fixture_loop_scope=function
```

| Command / check | Actual result | Exit |
| --- | --- | --- |
| Strict baseline, command above before implementation | 307 passed in 350.47 seconds; zero failures/skips | 0 |
| `.venv/Scripts/python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short -o asyncio_default_fixture_loop_scope=function tests/integration/test_p108_acceptance.py tests/integration/test_model_gateway.py` | 49 passed in 32.44 seconds | 0 |
| Final strict regression, command above | 321 passed in 244.32 seconds; zero failures/skips, including Chromium, LPAC and symlinks | 0 |
| `.venv/Scripts/ruff.exe check --no-cache src tests` | All checks passed | 0 |
| `.venv/Scripts/ruff.exe format --check src tests` | 67 files already formatted | 0 |
| `.venv/Scripts/mypy.exe --no-incremental --cache-dir $p108MypyCache --show-traceback` with a unique temporary cache directory | No issues in 51 source files | 0 |
| `node --check src/ai_assistant/api/web/chat.js` | No syntax errors | 0 |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` with `UV_NO_ENV_FILE=1`, `UV_OFFLINE=1`, `UV_PYTHON_DOWNLOADS=never` | Resolved 92 locked packages without downloads or installs | 0 |
| `git diff --check` and `git diff --cached --check` | Both passed; only Git's existing LF-to-CRLF advisory on the modified Python file | 0 each |
| Offline stdin Python check using `.venv/Scripts/python.exe -I -B -` | Six local links/anchors, six distinct result rows, all eight ordered packages/prompts and new-file whitespace valid | 0 |
| `git diff HEAD --exit-code -- docs/adr docs/07_TEST_STRATEGY.md docs/09_COST_AND_DEPENDENCY_POLICY.md docs/phase-1/P1_IMPLEMENTATION_BACKLOG.md pyproject.toml uv.lock` | No changes to ADR decisions, canonical gates, budget, package order or dependencies | 0 |

An initial mypy invocation using `--cache-dir=NUL` returned exit 1 with an internal tool error;
the temporary-cache invocation above is the final check. An initial sandboxed
`uv lock --check --offline` returned exit 1 because interpreter-cache persistence was denied.
The successful offline no-cache rerun required running outside that cache sandbox and did not
install, download, upgrade or alter dependencies. Test deadlines and security assertions were
not relaxed.

The temporary mypy cache was selected with:

```powershell
$p108MypyCache = Join-Path ([IO.Path]::GetTempPath()) ('p108-mypy-' + [guid]::NewGuid().ToString('N'))
```

## Git integrity and verdict

Opening HEAD: `627e7b6ab148c172b458c0ef6ec82e3ec07217e3`, branch `feature/P1`.
Opening index SHA-256:
`0877A94CCC6E178759CB8686133A705097627889BB6B8EFE552377F0F999DE3D`.
Opening status contained only the unstaged `tests/integration/fixture_process.py` modification;
there were no staged or untracked files. Its SHA-256 was
`F92D821DF75B4B0C1B9CCF32B147BA3944E45B3C81999AD1B09E664FA73A6427` and remains protected.

P1-08 changes only:

- `src/ai_assistant/llm/live_harness.py` — evidence invariants, complete result matrix and lifecycle revision forwarding.
- `tests/integration/test_p108_acceptance.py` — fourteen offline integration/reporting cases.
- `docs/phase-1/P1-08_INTEGRATION_AND_ACCEPTANCE.md` — this acceptance record.

Closing root, HEAD, branch, index SHA-256 and compatibility-fixture SHA-256 exactly match the
opening values above. `git diff --cached --name-status` remains empty. Closing status is:

```text
 M src/ai_assistant/llm/live_harness.py
 M tests/integration/fixture_process.py
?? docs/phase-1/P1-08_INTEGRATION_AND_ACCEPTANCE.md
?? tests/integration/test_p108_acceptance.py
```

Both staged and unstaged dependency/lockfile diffs are empty. Complete tracked diffs and new file
contents were inspected. All P1-08 work remains unstaged; the pre-existing fixture change remains
unchanged. No staging, unstaging, commit, push, protected data access, provider call, model
provisioning or Phase 2 work occurred.

**Final verdict: PASS WITH BLOCKERS.** Offline integration acceptance passes, including all 321
strict regression cases. Real provider qualification is NOT RUN in all six rows. Live transport
enablement and its actual-profile evidence remain open. LOCAL-NET-01/02 and HW-01 prerequisites
and evidence are absent, so real local inference remains disabled. Production workspace/Git
adapters remain disabled pending enrollment. These are capability gates, not skipped passing
tests or authorization to start a later phase. Stop after P1-08.
