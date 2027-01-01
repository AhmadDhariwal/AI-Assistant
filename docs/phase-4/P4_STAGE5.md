# Phase 4 Stage 5 — Accepted for the phone test, locked in the ordinary Studio

**Status (2026-12-30): ACCEPTED by the owner, for the phone test with invented data only.** The ordinary Studio stays at Stage 4: a
[lock in the code](#the-lock) keeps it there, with or without keys. `ENABLED_STAGE = 5`, `STAGE_5_LOCKED = True` and `DONE_FIXES` are unchanged. The
owner has not decided about real keys ([ADR-0011](../adr/0011-hardened-central-hybrid.md)).

Owner decision (2026-12-30, verbatim):

> Stage 5: "I ACCEPT IT, for the phone test with invented data only. My ordinary Studio stays at Stage 4."

## Stage 5 is accepted (2026-12-30)

**Evidence:** `artifacts/p4-stage2/phone-test-20261230-004143.json`, SHA-256
`ed3b3eadf9d622997427ce6b2691674e81b354e76bd1ffafa9be6720c34b9b7f`. Outcome: `PASSED, OWNER DECISIONS NEEDED`, commit `8640d79` without local
changes. The run began at 00:41 and ended at 01:18 on 2026-12-30. The field `reason` says "Interrupted.". That is its starting value; `stopped_at` is empty.

| Step on the real phone | Result |
| --- | --- |
| Check, gateway, lifecycle, policy, Shields Up, live test | All passed |
| Pairing, sign-in, valid certificate | Passed, through a Tailscale relay |
| Cloud message with a growing reply, and a reply that was stopped | Passed |
| Search, summary, price before the fingerprint | Passed |
| Sign-out while a task runs | Passed. The running step finished, the next one never started, no unused approval was left |
| Task approved, task rejected | Passed. One action exactly once; no action and no fingerprint for "Reject" |
| Laptop decides first, phone presses "Approve" too late (step J) | **Passed at the second try.** At the first, the laptop had not seen a late "Approve" with a fingerprint, so it did not count |
| Coding run with progress, the same change on phone and laptop, no button to apply it on the phone | Passed |
| Apply and roll back on the laptop | Passed. The demo file had exactly the change, then exactly the old content |
| 20 operations that only the laptop may do | Refused by the core and by the gateway |
| Plan with a changed step | Passed |
| Flight mode during a coding proposal | Passed. The laptop has exactly one proposal |
| Emergency Stop from the phone during a run | Passed. The run ended after 0.03 s, no approval stayed open, only the laptop could reset it |
| Phone removed during a run | Passed. Stream closed after 0.17 s, the run of the laptop went on, all 66 operations refused (20 `LAPTOP_ONLY`, 46 `UNAUTHORIZED`) |
| Serve gone after: off, gateway ended, Serve command ended, core ended, time limit | 0.47, 0.28, 1.39, 0.22 and 0.44 s |
| Remote off after a restart of Studio | Passed |
| End of the test | No program left, disposable folder and invented keys gone, `production()` at Stage 4 |
| Both real databases and the Codex digest, before and after | The same. Digest `6252f5e2…9377` |

| Real | Simulated |
| --- | --- |
| Phone, fingerprint, Tailscale, gateway, Studio, database, approvals, and the patch in a disposable demo project | Coding agent, search, web pages, AI provider, and the action of a task (a lamp in memory) |

**Not run:** second device, power cut, two days of battery. **Not measured on the phone:** its old keys after the removal. Only the software phone shows
that they are refused.

**The other real result between this one and the Stage 4 result:** `phone-test-20261230-002025.json`, SHA-256
`8db9308fd7df22891da2ae66b94cb60ed6b2ff835b316c5f9b5415f23df43c2a`, started 20 minutes earlier with the same program and the same test scripts. It
**FAILED** in step J: "The action ran although the laptop had rejected it." All proofs after the end passed, and the digest and the databases were the same.

- **What is known:** the test counted the actions of *all* tasks. Studio cannot use a rejected approval: only an approved one can be used, and a decision is
  final. If the owner starts and approves a second "Lamp three" at that moment, the old test prints exactly this sentence. A rehearsal shows it.
- **What is not known:** whether that happened. The disposable database is gone, so the cause is **not proven**.
- **What changed:** the test now asks Studio to which task and approval each action belongs. An action of the rejected task, or one that nobody can
  explain, still fails the test. An action of another task with its own approval only repeats the step.

There is also one dry run in between (`phone-test-dry-run-20261229-235355.json`). It proves nothing about the phone.

### File sharing and DNS, compared with the decision

Compared with the 23 lines of `phone-test-20261227-232214.json`, on which the decision in [P4_STAGE2.md](P4_STAGE2.md) rests:

- **New, one line:** "Windows DNS lookup (Dnscache) answered example.com for the account. This risk is not automatically waived." It is the 24th line. The
  decision already names this risk from other runs, and the accepted Stage 4 result has the same line.
- **File sharing: nothing new.** All 23 lines are the same.

Compared with the Stage 4 result and with the failed run, no line is new and none is gone.

### Still open, not accepted

- Real API keys with Stage 5 ([ADR-0011](../adr/0011-hardened-central-hybrid.md)).
- One real coding run with Codex, started and approved on the phone.
- One real search with a summary.

### Interrupted work on the company laptop (2026-12-29)

Before the phone test, the last check of this work was also started on the company laptop. **There was no complete clean run there, in three attempts.** So
nothing from there counts as evidence. Two things from it were looked at on 2026-12-30:

- **42 tests failed when they were started from PowerShell 7.** The variable `PSModulePath` of PowerShell 7 reached Windows PowerShell 5.1, which then did not find
  `Get-FileHash`. Fixed for all tests ([conftest.py](../../tests/conftest.py)) and in the two scripts that start PowerShell from Python.
- **Error 500 once, when a coding task was created.** The cause is **not known**, and there is no log of it here. In the code, every expected error of this step
  has its own code: refused input, conflict, active stop, budget, search, and an unreadable database (503). So it was an error of a kind that nobody
  expected. The page treats it as "not known" and does not send again. The rehearsals write down the reason of each 500, so a next one would be
  explained. No fix was guessed.

## Earlier decisions

Owner decision (2026-12-29, verbatim):

> Stage 5 may be turned on only for the phone test, with invented data and invented keys, in the disposable test
> environment. In the ordinary Studio it stays off, also without any key. The decision about real keys (ADR-0011) is
> still open.

Earlier owner decisions (2026-12-29, verbatim):

- Stage 4: I ACCEPT IT
- DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES
- API keys stay in the laptop's core for Stage 5, with low spending limits at the providers: NOT DECIDED YET

The work was done on branch `feature/P4-stage5`, base `c054d58`, while the stage was 3. It was committed as `ba0600f` and merged into
`feature/P4` as `aa6efdd`. What the merge changed, the stop of HTTPS requests and the newest test totals:
[P4_FIXES.md](P4_FIXES.md#6-f7--a-stop-did-not-end-an-https-request-2026-12-29). No real phone, Tailscale,
gateway installation, administrator step, paid AI request, Tavily credit, real database, `.env` file or key was used.

## What is joined

| Part | Result |
| --- | --- |
| Operations | All 28 handlers are attached in the same call as Stages 3 and 4 ([app.py](../../src/ai_assistant/api/app.py)). Only the permission table keeps them closed, in the gateway and again in the core. |
| Sign-in | Each call asks again directly before it takes effect whether the phone is still signed in, the remote period is still running and the phone is still paired. |
| Linked workflow steps | Laptop and phone use the same three functions ([linked_actions.py](../../src/ai_assistant/api/linked_actions.py)). |
| Permission rows | Only these changed: cursor (22), reject without fingerprint (20), workflow in the query (34, 36). Gateway and core read the same table. |
| One fingerprint for two steps | The second step is covered only by what the first one really returned: same phone, session, chat, revision, workflow, limits, price and digest, once, within 60 seconds of the scan. Everything else needs a new fingerprint ([confirmations.py](../../src/ai_assistant/remote/confirmations.py)). |
| Phone page | The six components are connected by four containers in [work/](../../frontend/src/phone/work/). The browser loads them only when the laptop reports Stage 5. |

**Stays on the laptop at every stage:** apply or roll back a patch, delete, reconcile, reset Emergency Stop.
No new dependency, database change, service or port.

### What happens when the session ends

The owner decided on 2026-12-28: "Keep ADR-0017".

| | Sign-out, phone removed, end of the period | Emergency Stop |
| --- | --- | --- |
| Step that is running | Finishes on the laptop, with its own time limit and budget | Ends |
| Next step, waiting call | Refused | Refused |
| Approvals given but not used, fingerprints | Deleted | Deleted |
| Pending approvals | Wait for the laptop | As on the laptop today |
| Streams | Closed within 2 seconds | Closed |
| Phone page | Cleared, also during a fingerprint | Shows the stop |

After a restart of the laptop, work that the phone started and that had not begun is cancelled, as ADR-0017 says. This includes a task that
waits for an approval, and that approval ends with it. The mark "started by the phone" goes when the laptop approves the task. Tasks have one
step today. If they get several, a task whose first step has run would keep the mark, and this rule must be looked at again.

## Differences between the handoff and today's code

The code and the plan won in each case.

| # | The handoff said | Today | What was done |
| --- | --- | --- | --- |
| 1 | Base `3fb262d`, Stage 2, only C1 done, all 66 operations refused | Stage 3, C1–C4 done, 11 of 66 open. Since the merge: Stage 4, 18 of 66 open | Test of the closed state updated, both times |
| 2 | Handlers build their own remote principal | Only `link.py` may create one | The handler compares, and creates none |
| 3 | `link.py` must clean up a stream that fails to open | Already done | Nothing |
| 4 | Checks before each call are enough | Since the Stage 4 review, the check comes directly before the effect, inside the service | Added to every Stage 5 service call, also after slow steps |
| 5 | Model planning sends its message without that check | `submit_message` has it now | `run_planning` passes it on |
| 6 | – | Phone chat streams have their own places, coding streams did not | Coding streams have them too, so the phone cannot take the laptop's |
| 7 | Workflow steps show `result` | Since 2026-12-28 the phone gets no such free text | Removed |
| 8 | – | Decide and cancel, and the workflow actions that read a coding step, checked the coding agent on the event loop. That is long enough for the gateway to lose the connection | In a thread, for the phone only (extended to the laptop in [follow-up fixes](#follow-up-fixes-on-top-of-stage-5-2026-12-28)) |
| 9 | – | A web search blocks the event loop of the core | The phone's search has its own thread; laptop search was moved off the event loop too in [follow-up fixes](#follow-up-fixes-on-top-of-stage-5-2026-12-28) |
| 10 | – | No mark for work that the phone started, but ADR-0017 needs one after a restart | Mark in the existing evidence of the task. No database change |
| 11 | – | Errors of a search were unknown to the phone (500) | Same codes as on the laptop |
| 12 | – | Emergency Stop did not delete approved searches | It deletes those of the phone |
| 13 | Row 20 may get the reject rule | The plan had no such exception. The task orders it | Added, and noted in the [plan](P4_IMPLEMENTATION_PLAN.md) |
| 14 | Unsafe text filter | It took the operator `//` in a diff for a path, so nearly every change was "laptop only" | `// ` with a space is allowed, `//server` is still blocked. All invisible and direction-changing characters are blocked too |
| 15 | No stylesheet change needed | The page's security policy forbids styles inside components | Moved to [styles.scss](../../frontend/src/phone/styles.scss) |
| 16 | Extend `coding.read` | `workflows.read` also lacked the instructions and limits that the owner reviews before a start | Both extended, only from Stage 5: complete, or "laptop only" |
| 17 | – | A plan edit needs the order of the steps, which no reply had | `depends_on` added |
| 18 | `coding.proposals` shows waiting proposals | It lists only tasks with finished changes | The page uses `coding.list` and `coding.read` |
| 19 | – | Work longer than 30 seconds answers 504 but goes on | The page says "not known", reloads, and never sends it again |
| 20 | Fingerprint for 60 seconds | It counts running time, so setting the clock back does not extend it. The new second step uses the same | Checked, nothing to do |
| 21 | Line references | The handoff names functions, and all still exist. The line numbers in the plan's table were already about 30 to 45 lines off before this task | Not changed |
| 22 | 28 rows | Same names, numbers and decisions | Nothing |
| 23 | – | The page alone kept a plan that is "laptop only" from being started | The core refuses the start as well |
| 24 | – | The wrong price of a summary was refused only after its approval had been stored | Refused before anything is stored |
| 25 | – | The credential check took 17 seconds for a crafted line of spaces and stopped the whole core | Pattern changed. It finds the same text, compared on about 504,000 samples |
| 26 | – | A diff over 32,768 characters is cut on the laptop, with a mark that the filter did not know | Such a change is "laptop only" |
| 27 | – | `llm/gateway.py`: mock replies now end after 5 seconds | No effect on Stage 5 |

## Proof

| Check | Result |
| --- | --- |
| At Stage 4, where the lock holds the ordinary Studio: exactly the 18 operations of Stages 3 and 4 are open, 48 are refused. All 28 of Stage 5 are refused by the gateway, and by the core alone behind a wrong gateway | Passed |
| At Stage 5, with the switches as they are in the code: exactly 46 of 66 are open and exactly the 20 "laptop only" ones are refused, by the gateway and by the core alone | Passed |
| All 28 work through the real gateway code, with a software phone and mock providers | Passed |
| 50 races between phone and laptop through both real routes | Passed, exactly one decision each |
| Expired, changed, reused, reordered and foreign approvals; wrong price, digest, workflow, chat, phone, session | Refused |
| Sign-out, new sign-in, removal, remote off, end of the period and Emergency Stop during a task, a search and a coding stream | Passed, streams close within 2 seconds |
| Sign-in that ends in the last moment before each effect | Nothing changes |
| Coding stream: lost connection, cursor, 409, reader limit | Passed |
| Secrets, absolute paths, invisible characters, shortened changes | "Review on the laptop", never shortened |
| Phone page at 360 px in real Chrome | 3 tests passed |
| Laptop routes | Their existing tests are unchanged and pass |
| Fresh reviewer, whole diff, then a second look at the fixes | 0 Critical, 0 High, 4 Medium, 8 Low. All Medium and 7 Low fixed. The eighth is the restart rule above, kept because ADR-0017 orders it. The last Medium (row 25) and Low (row 26) were subsequently reviewed and passed; see [P4_FIXES.md](P4_FIXES.md) |

**Full run on 2026-12-29, after the merge, on the laptop with `vendor/`**

| Check | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| Python, all 2,653 tests in one run, browser tests on (39 minutes) | 2,651 | 0 | 2 |
| Angular (50 files) | 241 | 0 | 0 |

The two skipped tests:

- `test_consent_session_c3.py:201`: this case cannot happen. The evidence lasts ten minutes and always ends before the sign-in.
- `test_real_git_broker.py:42`: it tests a missing Git. Git for Windows is installed here.

The 49 tests that failed on the other laptop because of missing programs in `vendor/` passed here. Type check, both builds, Ruff, mypy (159 files)
and the lock check passed. Details: [P4_FIXES.md](P4_FIXES.md#8-review-and-full-run-2026-12-29).

**Full runs on 2026-12-28, before the merge, on the other laptop**

| | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| Python, one full run (2,551 tests, four parts at the same time) | 2,465 | 56 | 30 |
| Python, after 7 of the 56 were run again alone | 2,472 | 49 | 30 |
| Angular (50 files) | 235 | 0 | 0 |

- The 7 failed only under the load of the four parts, and all passed alone: three rehearsals of the phone test, two older browser tests, the host
  profile test and the new coding stream test. In the last one, the test looked one step too early. That line of the test was changed after the full run.
- The other 49 need programs from `vendor/`, which is not in this folder. They fail on the unchanged base as well, see below.
- Ruff, mypy (159 files), type check and build: no errors. Two notes are older than this task: the styles of the laptop page are 2.5 kB over
  their warning limit, and `scripts/build_codex_policy_enforcer.py` is not formatted.
- `test_sidebar_and_chat_deletion` passed in this run, but failed intermittently in others (also on the unchanged base) due to three Angular page race conditions in `ConversationStore` and `AppShellComponent`. Fixed and verified 10/10 alone; see [P4_FIXES.md](P4_FIXES.md).

## Not run

This table is the record of 2026-12-28, for the other laptop. For this laptop see the run above.

| Test | Reason |
| --- | --- |
| Real phone, Tailscale, installed gateway | Not allowed in this task. Needs the personal laptop |
| 44 tests in `test_coding_approval_reads_c1.py` (failed) | The pinned Codex CLI (`vendor/codex`) is not in this folder. The same tests fail on the unchanged base |
| 5 tests of the Windows sandbox, the voice host and the voice setup (failed): `test_codex_p304b.py`, `test_hybrid_os_boundary.py`, `test_native_sapi_host.py`, `test_policy_verifier_executable.py`, `test_voice_conversation.py` | Compiler, voice programs and voice model from `vendor/` are missing. They fail on the unchanged base as well |
| 19 skipped | Codex CLI, its enforcer or the Windows SDK is missing |
| 5 skipped | Windows does not allow this account to create symbolic links |
| 3 skipped | Voice host or `DirectWorker.exe` is not built here |
| 1 skipped | Tailscale is not installed |
| 1 skipped | A commit that the test compares with is not in this copy |
| 1 skipped | Does not apply: evidence always ends before the sign-in |

**Only the personal laptop can prove:**

- the restricted gateway account with the new table, and the Codex attestation before and after;
- a real coding run with the installed Codex CLI, started and approved from the phone;
- fingerprint, network change, sleep and screen reader on the real phone;
- Emergency Stop from the phone during a real coding run, and a restart of Windows with waiting phone work;
- one real search and one real summary with a spending limit, only with separate approval.

## The lock

`production()` in [controller.py](../../src/ai_assistant/remote/controller.py) is the only constructor of remote access in Studio. It uses at most
Stage 4 while `STAGE_5_LOCKED` is `True`, whatever `ENABLED_STAGE` says. No request, setting, environment variable or start option changes this.

- **Another version of the gateway does not help.** The installed gateway has its own copy of `ENABLED_STAGE` and says 5. The core decides: it reports
  Stage 4 to the phone and refuses all 28 operations, also behind that gateway.
- **Only the phone test goes past it.** Its own process changes the constant in memory, for one start, and only for a database inside its disposable
  folder ([remote_phone_core.py](../../scripts/remote_phone_core.py)). It refuses to start if the folder, the working folder or one of the
  invented keys is not the expected one, or if a real key name is in its environment.
- **What it does not protect against:** somebody who can change the code of Studio on this laptop.

**The lock ends** with a reviewed change of this one constant, after the owner's decision about real keys. The phone test has passed, but the owner
accepted Stage 5 for that test only.

| Proof ([test_remote_stage5_lock.py](../../tests/integration/test_remote_stage5_lock.py)) | Result |
| --- | --- |
| `production()` without keys, with invented keys, and with invented variables that look like switches | Stage 4 |
| The real start of Studio behind a gateway at Stage 5, without and with invented keys | Exactly 18 operations open |
| The same without the lock | 46 open, so the test would notice a missing lock |

## The switches in the code

[constants.py](../../src/ai_assistant/remote/constants.py): `ENABLED_STAGE = 5`. `DONE_FIXES` did not change. These seven test lines said that Stage 5
is closed, and changed in the same step. The list was complete.

| File in `tests/integration` | New |
| --- | --- |
| `test_remote_permissions.py`, `test_remote_integration.py` | `== (5, frozenset(…))` |
| `test_remote_integration.py`, `test_remote_stage5.py`, `test_remote_stage5_joined.py` | The test of the closed state names `stage=4` itself |
| `test_remote_stage5_joined.py` | `ENABLED_STAGE == 5`, and `[4, 5]` for the gateway |

The gateway has its own copy of the stage and the page. The owner script installs it again before the phone test.

**Back:** set the line back to 4 and install the gateway again. Pending approvals stay on the laptop.

## The phone test

This describes the test that passed on 2026-12-30. The last phone test added Stage 6 and passed as a short run on 2027-01-01: [P4_STAGE6.md](P4_STAGE6.md#the-accepted-short-run-2027-01-01) and [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md).

[Start-RemotePhoneTest.ps1](../../scripts/Start-RemotePhoneTest.ps1) runs it. The part with the phone takes about 45 minutes, the whole script about an hour.

| Real | Simulated |
| --- | --- |
| Phone, fingerprint, Tailscale, gateway, Studio, database, approvals, and the patch in a disposable demo project | Coding agent, search, web pages, AI provider, and the action of a task (a lamp in memory) |

The simulation is loaded only in the process that the phone test starts. That process cannot look up another computer's name or connect to another
computer from Python. It uses the real time. If a reviewed price is not valid on the day of the test, the read-only check says so and nothing starts.
At the end, also after a failure, the test proves: remote is off, no program of the test runs, the disposable folder and its invented keys are gone, the
real databases are unchanged, and `production()` is at Stage 4.

**It does not prove** one real coding run with Codex, and one real search with a summary. Each needs a separate approval by the owner.

## A check of the search account during Emergency Stop (2026-12-29)

The check of the search account stored its answer even if Emergency Stop was pressed while it waited. Now Studio remembers the generation of Emergency Stop
before the request. It stores the answer only if that is still the same and no stop is active, in one step with the audit entry. A stop that was already
reset counts too. The request itself may still take up to 10 seconds. Proof:
[test_search_account_after_stop.py](../../tests/integration/test_search_account_after_stop.py).

## The API key decision

The gateway never has a key in either option. The question is what happens if a message from the phone finds a
flaw in the core that runs foreign code.

| | A. Keys stay in the core, low spending limits | B. Separate process for the keys first |
| --- | --- | --- |
| After such a flaw | The attacker can read the keys and use them elsewhere. The limits in Studio do not apply there; only limits at the provider do | The attacker cannot read the keys, but can still ask the process for paid requests, up to its own limits |
| What limits the damage | Limits and alerts at each provider, separate keys for Studio only, quick replacement of a key | The limits in the process, which must check price, destination and budget itself |
| What does not change | Strict pipe parsing, network block, fingerprint for each cloud request | The same |
| New risks | None | New process, new authenticated channel, and more ways for a request, a cancellation or the bill to go wrong |
| Work | ADR amendment, set the limits at the providers, one check of the settings | New stage: process, channel, cancellation, billing, Emergency Stop, setup and removal, tests, review, phone test |
| Effort (relative sizes of the [plan](P4_IMPLEMENTATION_PLAN.md#effort), no dates) | S, mostly the owner's own steps. Stage 5 stays L | XL together with Stage 5 |
| Real keys with Stage 5 | After the amendment | After the new stage is accepted |
| Fulfils ADR-0011 | No. The owner accepts the remaining risk in writing, as for Stages 2–4 | Yes |

Both are possible with the code as it is now. A can be followed by B later.

**Owner, 2026-12-29:** NOT DECIDED YET. So the ordinary Studio stays at Stage 4 ([the lock](#the-lock)). Only the phone test with invented keys may use
Stage 5 ([amendment](../adr/0017-phase4-remote-access.md#stage-5-only-for-the-phone-test-2026-12-29)).

## Follow-up fixes on top of Stage 5 (2026-12-28)

This is the record of 2026-12-28, when `ENABLED_STAGE` was 3 on this branch. `DONE_FIXES` was unchanged and Stage 5 was switched off. No new dependency, database change, service or port was added.

| Fix | What changed | Proof |
| --- | --- | --- |
| Non-blocking laptop public research, workspace retrieval, coding eligibility, and workflow projection | `Services.execute_public_research` ([services.py](../../src/ai_assistant/api/services.py)) runs public research in a dedicated daemon thread for both laptop and phone, with a 0.5 s `RESEARCH_STOP_GRACE_SECONDS` window on Emergency Stop, cancel, or shutdown before abandoning a still-blocked search (avoiding hangs in `asyncio`'s default executor on shutdown). `PinnedIpNetworkBackend` / `PinnedIpHttpTransport` ([network.py](../../src/ai_assistant/retrieval/network.py)) track active TCP sockets and abort them on cancel (at that time HTTP only; HTTPS since 2026-12-29, see [P4_FIXES.md](P4_FIXES.md#6-f7--a-stop-did-not-end-an-https-request-2026-12-29)) (including mid-body via `_IterStream` exception translation), and `GuardedHttpFetcher` rechecks cancellation before redirect hops. `TavilySearchAdapter` ([tavily.py](../../src/ai_assistant/retrieval/tavily.py)), `ResearchOrchestrator` ([research.py](../../src/ai_assistant/retrieval/research.py)), and `AdmittedLiveResearchLease` ([admission.py](../../src/ai_assistant/retrieval/admission.py)) prevent post-stop work and atomically record settled vs uncertain Tavily credits. `RetrievalOrchestrator.answer` ([orchestrator.py](../../src/ai_assistant/retrieval/orchestrator.py)) runs synchronous `retrieve(...)` via `asyncio.to_thread`; `CodingWorkflowManager._eligibility` ([workflow.py](../../src/ai_assistant/coding/workflow.py)) and `Coordinator._projected` ([coordinator.py](../../src/ai_assistant/api/coordinator.py)) run off the event loop for the laptop as well. | 11 passed in [test_research_nonblocking_stop.py](../../tests/integration/test_research_nonblocking_stop.py) (Emergency Stop <1 s during held search, held page fetch, redirect hop, mid-body cancel, real loopback socket cancel pre-header and mid-body, prompt Uvicorn shutdown + late exit after DB close, non-blocking laptop sign-out, concurrent single-use approval replay refusal, non-blocking `/retrieve`, and off-loop `_eligibility`/`_projected`). |
| Slow text patterns in core (`adapters.py` stream tail and `privacy.py` e-mail) | `_STREAM_SUSPICIOUS_TAIL` in [adapters.py](../../src/ai_assistant/llm/adapters.py) now uses unambiguous possessive quantifiers without two adjacent `\s*` around an optional quote, and `_safe_stream_flush_index` skips tail scanning when `limit == 0`. `_EMAIL` in [privacy.py](../../src/ai_assistant/llm/privacy.py) is replaced by `_contains_email`, an `@`-anchored linear-time scanner matching the same strings as `\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b`. | 53 passed in [test_privacy_and_stream_patterns.py](../../tests/unit/test_privacy_and_stream_patterns.py): positive/negative boundaries, differential equivalence against the legacy regexes (zero mismatches across 265,552 stream-tail and 200,047 e-mail probe samples during development, plus 15,000+ / 25,000+ randomized cases in CI), and 40,000-character adversarial inputs well under 0.5 s. |

**Checks on the follow-up changes (2026-12-28, offline)**

| Check | Result |
| --- | --- |
| `tests/unit` + research, retrieval, model gateway, and live browser chat suites | 602 passed, 0 failed, 17 skipped |
| `test_idempotency_c4.py`, `test_research_nonblocking_stop.py`, `test_retrieval.py`, `test_external_retrieval.py`, `test_research_synthesis.py` (re-run after moving `retrieve` into `RetrievalOrchestrator.answer`) | 115 passed, 0 failed, 2 skipped |
| Coordinator, orchestration, coding workflow, C2–C3, and Stage 5 remote suites (`test_coordinator_p305.py`, `test_orchestration_p305e.py`, `test_coding_workflow_p304c.py`, `test_coding_stream_c2.py`, `test_consent_session_c3.py`, `test_remote_permissions.py`, `test_remote_stage5.py`, `test_remote_stage5_joined.py`, `test_remote_stage5_fingerprint.py`, `test_remote_integration.py`, plus `test_idempotency_c4.py` re-run above) | Passed (0 failed after the `RetrievalOrchestrator.answer` fix; 7 skipped where Codex CLI / `vendor/` or impossible expiry applies) |
| `ruff check`, `ruff format --check` (all changed/new files), `mypy src` (159 files), `uv lock --check --offline` | Passed, 0 errors |

A subsequent fresh-reviewer audit of `68206c3..HEAD` identified and fixed 6 additional findings (2 High, 4 Medium), verified the two previously unreviewed Stage 5 fixes (rows 25–26), fixed the Angular chat-deletion race conditions (10/10 browser runs), and fixed Angular spec global-stub leaks and fake-timer synchronization (5/5 targeted, 3/3 full Angular runs). Full cause, change, failing-first proof, and verification results are recorded in [P4_FIXES.md](P4_FIXES.md).

## Risks and limits

- **Fixed on 2026-12-28 (was "Found on the laptop, not changed"):** laptop web searches, workspace retrieval, coding eligibility, and workflow projection now run off the event loop and no longer block Emergency Stop, sign-out, or shutdown (see [Follow-up fixes](#follow-up-fixes-on-top-of-stage-5-2026-12-28)).
- A connection that the phone loses without a word is noticed after about 20 to 30 seconds. Until then its stream keeps its place.
- The phone does not allow an approval that has expired by its own clock. If the phone's clock is wrong by minutes, decide on
  the laptop.
- No filter can prove that free text contains no secret. Doubtful text is therefore shown on the laptop only.
- `coding.prepare` and `coding.proposals` work and are tested, but have no own button. Creating a proposal does the same check, and
  `coding.read` shows the same changes.
- **Fixed on 2026-12-28 (was "Found in the core, not changed"):** the streamed cloud answer tail check ([adapters.py](../../src/ai_assistant/llm/adapters.py)) and the e-mail address detector ([privacy.py](../../src/ai_assistant/llm/privacy.py)) now run in linear time on long adversarial inputs (see [Follow-up fixes](#follow-up-fixes-on-top-of-stage-5-2026-12-28)).
- Joined emoji, for example families, and text in scripts that need invisible joiners are "laptop only".

**STAGE 5: ACCEPTED FOR THE PHONE TEST WITH INVENTED DATA ONLY. LOCKED IN THE ORDINARY STUDIO**
