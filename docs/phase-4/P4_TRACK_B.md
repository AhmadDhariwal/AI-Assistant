# Phase 4, Track B: fixes C2, C3 and C4

**Status: READY FOR INTEGRATION** (reasons at the end). Branch `feature/P4-B`, from `2d0b343`.
Nothing is committed. The signatures below are fixed for Track C.

## Signatures for Track C

`*` marks keyword-only arguments. The phone passes its own session key and its own `active`.

| Method | Signature |
| --- | --- |
| Session key, laptop only ([auth.py](../../src/ai_assistant/api/auth.py)) | `OwnerAuth.session_key(principal) -> str` |
| New chat | `Services.create_chat(owner, title, *, key: str \| None = None)` |
| Chat consent | `Services.request_live_consent(owner, chat_id, body, *, session: str)` |
| Send a message | `Services.submit_message(owner, chat_id, key: str, body, *, session: str, planning=False)` |
| Research approval | `Services.authorize_public_research(owner, chat_id, body, *, session: str)` |
| Run research | `Services.execute_public_research(owner, chat_id, body, *, session: str)` |
| Synthesis consent | `Services.request_research_synthesis_consent(owner, chat_id, body, *, session: str)` |
| Run synthesis | `Services.execute_research_synthesis(owner, chat_id, body, *, session: str)` |
| Model planning | `Coordinator.run_planning(principal, identifier, body, *, session: str)` |
| Workspace search | `Services.run_workspace_retrieval(owner, chat_id, body, *, key: str \| None = None)` |
| Tavily account check | `Services.verify_tavily_account(owner, *, key: str \| None = None)` |
| Coding proposal | `Services.create_coding_task(owner, body, *, key: str \| None = None, workflow_id: UUID \| None = None)` |
| Planner task (unchanged) | `Services.submit_task(owner, body, key: str \| None)` |
| Coding stream | `Services.subscribe_coding_events(owner, task_id, *, active: Callable[[], bool], after: int \| None = None) -> AsyncIterator[bytes]` |

Notes for Track C:

- `OwnerAuth.session_key` refuses an ended sign-in and every remote principal. Build
  `phone:<device.id>:<device.session>` from the device record, at the moment of use.
- Call `subscribe_coding_events` on the event loop. It raises 404, 409 or 429 before the first byte.
  The result also has `aclose()`. A stream that is dropped without being read gives its place back.
- `coding.events` in `remote/permissions.py` has no position parameter. The phone needs one to resume.
- `Coordinator.check` uses `OwnerAuth.active`, which is false for a phone. Until that is changed, a phone
  cannot use `run_planning`, `advance`, `claim` or `refresh_evidence`.
- For a proposal inside a workflow, the route wraps `claim` in
  `Services.coding_request(owner, body, key, workflow_id)`, which returns the earlier task on a repeat.

## What changed

### C2: coding event stream

- The stream checks `active()` before every event and every 0.1 seconds while idle.
- It ends cleanly after 120 seconds, sends a heartbeat every 10 seconds, and ends with the run.
- Events are numbered. `Last-Event-ID` or `cursor` = N continues at N+1. The last 64 are kept.
- If N is gone or unknown, or only history is left after a restart: 409 `STREAM_RESYNC_REQUIRED`. A
  reader that falls behind gets the chat stream's `event: error` frame.
- Limits: 2 streams per task and 8 in total (429 `STREAM_LIMIT`). The run never waits for a reader. A
  client that takes no data for one second is dropped.
- The code is in [events.py](../../src/ai_assistant/api/events.py) and shares the chat stream's limits,
  errors and send timeout. The event format is unchanged.
- The Studio Coding page now resumes after a clean end. Before, it would have stopped after 120 seconds.

### C3: consent belongs to the sign-in

- Chat, research and synthesis consents store the session key. The server creates it.
- Another session gets the same answer as for an unknown consent, before any expiry or single-use step,
  so the consent stays usable for its owner.
- Keys are never reused: pairing numbers only rise while the core runs, consents are lost at restart,
  and account device numbers are never reused.
- Planning creates and uses its consent inside one confirmed request, with that request's session. The
  sign-in is checked again just before sending, so an ended sign-in does not use up the consent.
- The audit entry is written before the consent is stored. If it cannot be written, there is no consent.

### C4: repeated requests

| Route | Result of a repeat |
| --- | --- |
| `POST /conversations` | The same chat. Other content: 409 |
| `POST /coding/tasks`, also with `workflow_id` | The same proposal. Other content: 409 |
| `POST /tasks` | Unchanged. The remote table already requires the key |
| `POST /conversations/{id}/retrieve` | The first result. Other content: 409 |
| `…/consent`, `…/research/authorize`, `…/synthesize/consent` | The open approval of the same session and content, with its first expiry |
| `POST /research/verify-account` | The first result, without a second call |
| `POST /workflows/{id}/evidence/refresh` | At most 10 a minute, then 429 |
| All other rows | Unchanged |

**Database: schema v5, no migration.**

- *Chat:* the ID is derived from the owner and the key. The creation audit event keeps a digest of owner,
  key and title. **A deleted chat keeps its empty row**, so its ID stays used and a repeat gets 404
  `CONVERSATION_DELETED`. A restore writes those rows again, also for a chat that is not in the backup.
- *Coding:* the key is in the existing unique `tasks` column. Task, step, approval and history are now
  saved in one transaction, so a failed proposal leaves nothing behind. If the link to a workflow could not
  be saved, a repeat adds it.

Behaviour to know:

- A repeated chat or proposal shows its **current** state. After a restart a proposal is closed, and the
  repeat says so.
- A search repeated after a restart gets 409 `REQUEST_ALREADY_PROCESSED`, because its citations were never
  stored. The client reloads the chat.
- The account check is remembered in memory only. A repeat after a restart makes one more free call.
- Studio makes a key for each action. It repeats a request once, with the same key, only if the reply was
  lost.

## Proof that the tests failed before

The first 78 Python tests ran on the unfixed code: **65 failed, 12 passed, 1 skipped**.

| File | Failed | Passed |
| --- | --- | --- |
| [test_coding_stream_c2.py](../../tests/integration/test_coding_stream_c2.py) | 20 | 2 |
| [test_consent_session_c3.py](../../tests/integration/test_consent_session_c3.py) | 23 | 4 |
| [test_idempotency_c4.py](../../tests/integration/test_idempotency_c4.py) | 22 | 6 |

- 13 of the 65 failed only because a new method argument or setting did not exist. They test the interface,
  not the old defect. The other 52 show wrong behaviour.
- The 12 that passed protect behaviour that must not change.
- One C4 test was corrected later: it expected 404 for an unknown workspace, and the existing answer is 403.
- Skipped: synthesis with an expired sign-in. Its evidence ends before the sign-in does.
- [repeat-requests.spec.ts](../../frontend/src/app/core/state/repeat-requests.spec.ts) on the unfixed Studio:
  **6 failed, 1 passed**.
- After the review, 7 Python tests and 2 Studio tests were added. Before those fixes, 6 of the 7 and both
  Studio tests failed. The seventh shows that research approval already wrote its audit entry first.

## Test results

One full run on 2026-12-26, all 94 Python files in two parallel parts. Track C started its own full run at
the same time, so the machine was busy.

| Check | Result |
| --- | --- |
| Python | **1,867 passed, 52 failed, 24 skipped** (1,943 tests) |
| Angular tests | **126 passed**, 0 failed, 0 skipped |
| Type check and build (Studio and phone) | Passed. The build warns about the stylesheet size; no style was changed |
| `ruff check`, mypy | Passed |
| `ruff format --check` | 1 file: `scripts/build_codex_policy_enforcer.py`, unchanged from `2d0b343` |

The 52 failures:

| Tests | Cause | Now |
| --- | --- | --- |
| 44 in `test_coding_approval_reads_c1.py` | No Codex in this folder | All 44 pass with a test-only stand-in for the two Codex files (not in the repository). They also fail without Codex on `2d0b343` |
| 3 in `test_browser_chat.py` | **Caused by Track B.** The fixture replaces `submit_message` and did not accept `session` | Fixture corrected. The whole file passes: 4 passed |
| 4 in `test_codex_p304b.py`, `test_hybrid_os_boundary.py`, `test_native_sapi_host.py`, `test_policy_verifier_executable.py` | Compiled programs from `vendor/` are missing | Open here. The same 4 fail on `2d0b343` |
| 1 in `test_remote_phone_script.py`, step `Administrator` | The simulated step read the compiled files of the laptop, and this folder has none. So it stopped too early | **Fixed at the integration.** The test now uses files of its own; see [P4_INTEGRATION.md](P4_INTEGRATION.md) |

The full run was not repeated after the fixture correction, because only that test file changed.

The 24 skipped tests:

- 18 need Codex or its policy enforcer: 6 in `test_codex_p304b.py`, 12 in `test_coding_workflow_p304c.py`.
- 3 need other compiled programs: 2 in `test_native_sapi_host.py`, 1 in `test_policy_verifier_executable.py`.
- 3 have other reasons: no Windows SDK, Git is in Program Files, and the synthesis case described above.
- No test was skipped because of the gateway.

**Run the 44 + 4 failed and 21 skipped tests again in the main folder, where Codex and `vendor/` exist.**

## Review

A fresh reviewer read the whole diff: **no Critical, no High, 2 Medium, 6 Low**. Each fix has a test that
failed before it.

| Finding | Result |
| --- | --- |
| Medium: a consent could exist without its audit entry after a failed write | Fixed. The audit entry is written first |
| Medium: planning still used its consent if the sign-in ended during the request | Fixed. The sign-in is checked again just before sending |
| Low: stream stayed open if the last event could not be saved | Fixed |
| Low: a repeat did not link the proposal to its workflow after a failed save | Fixed |
| Low: a failed search was reported as "already done" | Fixed. It keeps the 409 with a correct message |
| Low: the Coding page could switch back to an older task | Fixed |
| Low: the Coding page stopped silently after a failed reload | Fixed. It shows the existing error |
| Low: a reused consent can be close to its expiry | Not changed. The first expiry must stay. **Track C: after 410, ask the owner again** |

The reviewer read the version before these fixes. The fixes themselves had no second review.

## Changed files

| File | Change |
| --- | --- |
| `src/ai_assistant/api/idempotency.py` (new) | Request digest and one lock per key |
| `src/ai_assistant/api/auth.py` | `session_key` |
| `src/ai_assistant/api/events.py` | Coding stream; named limits, also used by the chat stream |
| `src/ai_assistant/api/coordinator.py` | Session for planning, refresh limit, proposal link |
| `src/ai_assistant/api/workflow_routes.py` | Session and key passed on |
| `src/ai_assistant/api/app.py`, `services.py` | See below |
| `src/ai_assistant/coding/workflow.py` | Numbered events, keyed proposals, one transaction |
| `src/ai_assistant/storage/conversations.py` | `create_once` |
| `frontend/src/app/core/api/action-key.ts` (new), `api-client.service.ts` | Key for each action |
| `frontend/src/app/core/state/coding.store.ts`, `conversation.store.ts`, `research.store.ts` | Use the key; resume the coding stream |
| `frontend/src/app/core/state/repeat-requests.spec.ts` (new) | Studio tests |
| `tests/integration/test_coding_stream_c2.py`, `test_consent_session_c3.py`, `test_idempotency_c4.py` (new) | Python tests |
| `tests/integration/test_browser_chat.py`, `test_direct_chat_app.py`, `test_voice_conversation.py` | Only the new `session` argument |
| `docs/phase-4/P4_TRACK_B.md` (new) | This report |

Changed lines in the shared files, numbered as in the new version. Pure deletions are not listed.

- `app.py`: 33-40, 508, 761-771, 805-808, 869-871, 874-879, 883, 885-887, 893-895, 910-912, 1127-1129
- `services.py`: 12-13, 21, 27-28, 109, 230-231, 267-273, 278, 294, 499, 1054-1056, 1487-1489, 1803-1817, 1875-1934, 1954, 2098-2099, 2169-2185, 2206-2228, 2234-2235, 2255, 2758-2759, 2849, 2851, 2860, 2863-2873, 2875-2895, 2898, 2910, 2922, 2932, 2990-2991, 3119, 3361, 3364-3373, 3495-3496, 3527-3540, 3564-3567, 3905, 3912, 3914, 3921, 3925-3935, 3937-3952, 3955, 3962, 3971, 3989, 4067, 4232
- `api-client.service.ts`: 67-70, 164-169, 210-219, 261-265, 267, 326, 331, 337-342

## For DONE_FIXES after review

**Done on 2026-12-27**, see [P4_INTEGRATION.md](P4_INTEGRATION.md): C2, C3 and C4 are in `DONE_FIXES`, after the tests and
the reviews of the joined code. In Track B itself, nothing was added. These fixes turn on nothing
for the phone.

## Verdict

**READY FOR INTEGRATION**

- C2, C3 and C4 are fixed, and each fix has tests that failed before.
- The review found nothing Critical or High.
- No open failure comes from Track B. Five remain in this folder: 4 for missing programs and 1 for Track A.
- After merging, run the tests that need Codex and `vendor/` in the main folder.
