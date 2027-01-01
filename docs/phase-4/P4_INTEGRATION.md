# Phase 4: Tracks A, B and C joined

**Current status (2027-01-01): Phase 4 (Stages 0 through 7) is ACCEPTED by the owner, with invented data only.** Stage 2 ([P4_STAGE2.md](P4_STAGE2.md)), Stage 3 ([P4_STAGE3.md](P4_STAGE3.md)) and Stage 4
([below](#stage-4-is-accepted-2026-12-29)) are ACCEPTED; Stage 5 is ACCEPTED for the phone test with invented data only ([P4_STAGE5.md](P4_STAGE5.md#stage-5-is-accepted-2026-12-30)); Stages 6 and 7 are ACCEPTED with invented data only ([P4_STAGE6.md](P4_STAGE6.md), [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md)). `ENABLED_STAGE = 5`, but a lock keeps the ordinary Studio at Stage 4. Remote access stays **OFF** for real data. From the phone, 18 of the 66 laptop operations can be
used after a sign-in (the 11 of Stage 3 plus the 7 chat operations of Stage 4). The other 48 stay refused.

Owner decision closing Phase 4 (2027-01-01, verbatim):

> "Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."

Owner decision on Stage 5 (2026-12-30, verbatim):

> Stage 5: "I ACCEPT IT, for the phone test with invented data only. My ordinary Studio stays at Stage 4."

Owner decisions closing Stage 3 (2026-12-28, verbatim):

- Laptop asleep, phone opened again: passed
- Date of that check: 2026-12-28
- Stage 3: I ACCEPT IT
- DNS and file sharing risks: stay accepted for Stage 4 tests with invented data only: YES

Unperformed checks remain `NOT RUN` (second device waiver from Stage 2, power cut, two days of battery).
What was changed and checked for Stage 3: [Stage 3 is turned on](#stage-3-is-turned-on-2026-12-28).

## Stage 4 is accepted (2026-12-29)

Owner decisions (2026-12-29, verbatim):

- Stage 4: I ACCEPT IT
- DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES
- API keys stay in the laptop's core for Stage 5, with low spending limits at the providers: NOT DECIDED YET

**Evidence:** `artifacts/p4-stage2/phone-test-20261229-014520.json`, SHA-256
`5b2e79f380176f1a599799a4dcb3415deb35ec9d15601fe40bece97ba22488ac`. Outcome: `PASSED, OWNER DECISIONS NEEDED`. The field
`reason` says "Interrupted.". That is its starting value, it is the same in every passed run, and `stopped_at` is empty.

The test ran on commit `724131b` without local changes. The code of Stage 5 was merged after it. The merged program passed its own
phone test on 2026-12-30 ([P4_STAGE5.md](P4_STAGE5.md#stage-5-is-accepted-2026-12-30)).

| Step on the real phone | Result |
| --- | --- |
| Check, gateway, lifecycle, policy (only this phone, only TCP 443), Shields Up, live test | All passed |
| Pairing, sign-in, valid HTTPS certificate | Passed, through a Tailscale relay |
| Forged Funnel header, other host name, other website | Refused with 400, 400 and 403 |
| Cloud message: review, fingerprint, reply | Passed. One message, one **simulated** request, nothing paid |
| New chat and rename, live reply | Passed, mock model |
| Stop reply | Passed. The laptop ended the running reply |
| Flight mode during a send | Passed. The laptop has the message exactly once |
| Phone removed during a reply | Passed. Stream closed after 0.55 s |
| After the removal | All 66 operations refused: 20 `LAPTOP_ONLY`, 28 `NOT_ENABLED`, 18 `UNAUTHORIZED` |
| Serve gone after: off, gateway ended, Serve command ended, core ended, time limit | 0.41, 0.25, 0.97, 0.11 and 0.23 s |
| Remote is off after a restart of Studio | Passed |
| Closing | Gateway stopped, Serve empty, Shields Up on, policy closed |
| Codex digest, before and after | The same: `6252f5e2…9377` |
| Both real databases, before and after | The same SHA-256, `ok` |

**Not run:** second device, power cut, two days of battery. **Not measured on the phone:** its old session, old device key and a
repeated request after the removal. Only the software phone shows that they are refused.

### The exit conditions of the plan

| Exit | Real phone | Only simulated |
| --- | --- | --- |
| 20 forced disconnects, no duplicate or lost message | One lost connection (flight mode), message exactly once. The script allows three tries, and the result does not say how many were needed | **The 20 disconnects.** Software phone, real gateway code (`test_real_stage4_chat_rules_streaming_and_20_forced_disconnects`) |
| Mock and local models first | Mock model. **No local model was used** | – |
| One capped live message only with separate approval | **Not sent.** There was no approval for one | The cloud provider in the test |

A consent of another device, `/task`, voice leases and an empty budget were also tested only with the software phone.

### File sharing and DNS, compared with the decision

`REACHED 5` means that Windows answered "access denied": the file server can be reached, and it refused.

Compared with the 23 lines of `phone-test-20261227-232214.json`, on which the decision in [P4_STAGE2.md](P4_STAGE2.md) rests:

- **New, one line:** "Windows DNS lookup (Dnscache) answered example.com for the account." In that earlier run the lookup timed out.
  The decision already names this risk, from other runs.
- **File sharing: nothing new.** All 23 lines are the same.
- Two other DNS values changed from "timeout" to error 11001 (name not found): the invented name and the Tailscale name.

Compared with the two accepted Stage 3 runs, no line is new.

### Known limit

A stopped reply without saved text has no lasting mark after the chat is opened again.

The rest of this document is the record of 2026-12-27, when `ENABLED_STAGE` was still 2 and no stage was accepted. Its
status then: **INTEGRATED, READY FOR THE STAGE 2 PHONE TEST.**

No administrator step, no `-Apply`, no Tailscale change, no real phone, no paid AI request and no Tavily credit
was used. No dependency was added.

## Who pressed Emergency Stop (2026-12-30)

The existing audit entry of a stop now also says where it came from: `source:laptop`, `source:phone` or `source:unknown`. The same holds for a
reset, which only the laptop can do.

- **No database change.** The text goes into the field `evidence_refs`, which every audit entry has. Older entries stay as they are.
- **It cannot delay or prevent a stop.** It is the same single write as before, and nothing is looked up. A missing or strange source is stored as
  `source:unknown`, and the stop works.
- **Limit:** pressing it again while Studio is already stopped writes no second entry, as before. So the entry names who was first.

Tests: `test_stop_records_who_pressed_and_never_needs_it` ([test_p107_runtime.py](../../tests/integration/test_p107_runtime.py)) and the phone's stop in
[test_remote_stage3_4.py](../../tests/integration/test_remote_stage3_4.py). The last phone test reads the entry after the owner has pressed the button.

## Stage 3 is turned on (2026-12-28)

**The change:** `ENABLED_STAGE = 3` and the test changes listed [below](#how-stage-3-and-stage-4-are-turned-on), and the corrected
text on the phone page. Stage 4 was not touched. Nothing was committed or pushed. No administrator step, no real phone, no
paid request and no Tavily credit was used, and Stage 2 was not repeated.

**What the phone can do after a sign-in**, checked in the permission table and through the real gateway code with the laptop's own
handlers (`test_real_stage_3_only_reads_and_stops_with_the_wiring`, new):

| Operations | Result |
| --- | --- |
| `chats.list`, `chats.read`, `tasks.list`, `tasks.read`, `tasks.audit`, `coding.list`, `coding.read`, `workflows.list`, `workflows.read`, `system.status` | Allowed, reading |
| `system.stop` | Allowed, only to activate. It also works without a session, with the phone's key. Reset is refused with `LAPTOP_ONLY` |
| The other 55, and `remote.confirm_start`, `remote.confirm`, `remote.models` | Refused with `NOT_ENABLED` or `LAPTOP_ONLY` |

**Found by the full test run and fixed:**

- Three tests of the short run (`-Continue`) assumed Stage 2. The list below did not name them. They now say so, and a new test
  shows that a good Stage 2 result allows no short run at Stage 3 or 4. The program was right.
- One rehearsal failed at its end. Two commands of the **simulated** Tailscale met in the same moment. Reproduced (1 of 419
  questions) and fixed (0 of 623).
- The same failure showed a weakness of the owner script: one missing answer of the real Tailscale would have ended the whole
  test in its last steps. While it waits for Serve to end, it now asks
  again. A pass still needs a confirmed empty Serve within the same time limit as before.

**Independent review** by a fresh reviewer that wrote none of it, with a second look at the changes made afterwards (3 Low, all about
words in documents, corrected): 0 Critical, 0 High, 2 Medium, 5 Low, 5 Info. No defect in the
program that speaks against the phone test. Both Medium findings were in documents and are corrected: the setup guide told the
owner to pair the phone with the real Studio after each test, and two failed Stage 2 runs were not explained. Three Low findings stay open:

- The audit list does not show whether Emergency Stop came from the phone or the laptop. For later; not needed for the test.
  **Closed on 2026-12-30:** [who pressed Emergency Stop](#who-pressed-emergency-stop-2026-12-30).
- The restart check in [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md) is marked as passed by the owner, but two of its steps are not written
  down: Studio showed remote off, and the phone said "Laptop offline". Only the owner can add them.
- The script does not check the network fix itself. The owner does it before the test ([REMOTE_SETUP.md](REMOTE_SETUP.md#step-5-stage-3)).

**The test needs a network with an IPv6 route.** Without one, the administrator step fails with error 10051. This stopped eight
Stage 2 runs. The check was not made weaker. How to look first: [REMOTE_SETUP.md](REMOTE_SETUP.md#step-5-stage-3).

**Limits of the Stage 3 phone test:** it does not remove the phone, so it does not show the removal again. "A running mock task" is a
slow mock reply.

| Check (2026-12-28, browser tests on) | Result |
| --- | --- |
| Python, in parts | **2185 passed, 0 failed, 2 skipped** (the same two as [below](#test-results)). Each file counts with its last run |
| Angular | 199 passed. Type check and both production builds passed, with the known warning about the style size |
| Ruff, mypy (159 files), lock check | Passed. `ruff format` still names only the older `scripts/build_codex_policy_enforcer.py` |
| Dry run of the owner script with the real read-only check | Passed on the final files, says Stage 3: `phone-test-dry-run-20261228-081309.json` |
| Stage 2 evidence and the databases, SHA-256 before and after | All 25 files the same |

The rehearsal of the live test (24 tests) ran three times. The first run had the failure above. In the second, Windows went to sleep
on battery at 02:06:07 in the middle of a test (Windows event log). The third was complete and passed.

**After this test, do not turn remote on in the real Studio.** The Stage 3 gateway stays installed and would show real chats.
Only invented data is allowed until the owner decides again.

## Stage 4 is prepared (2026-12-28)

This section is the record from before Stage 4 was turned on. `ENABLED_STAGE` was still 3, and nothing of Stage 4 could be reached from the phone.

| Point | Enforced by | Tests |
| --- | --- | --- |
| New chat, rename, send | [chatting.py](../../src/ai_assistant/remote/chatting.py), [permissions.py](../../src/ai_assistant/remote/permissions.py) | `test_real_stage4_chat_rules_streaming_and_20_forced_disconnects` |
| Streaming, stop one reply | `chats.events`, `chats.stop` | `test_real_mock_reply_is_live_and_can_be_stopped` and the stream tests of the review |
| Sign-in and its end | [phones.py](../../src/ai_assistant/remote/phones.py), checked again directly before each write | `test_remote_phones.py`, `test_real_other_writes_that_still_wait_are_refused_too` |
| Removing the phone, reconnect | `revoke_all`. Open streams close within 2 s | `test_real_open_streams_close_within_two_seconds`, `test_real_chrome_lost_messages_long_replies_and_long_chats` |
| One tap, one message | The key is stored with the message | `test_idempotency_c4.py`, 20 forced disconnects, **new:** `test_real_the_same_message_after_a_restart_is_not_sent_again` |
| Emergency Stop | The database refuses all new work | **New:** `test_real_stop_ends_a_reply_that_the_phone_started`, `test_real_stop_works_after_the_clock_was_set_back` |
| Cloud consent and price limit | [confirmations.py](../../src/ai_assistant/remote/confirmations.py): one fingerprint for one exact text, model and price, 60 s | `test_consent_session_c3.py`, `test_real_old_consent_is_answered_with_410`, **new:** `test_real_an_empty_budget_refuses_the_phone_like_the_laptop` (at the review) |
| Everything else is refused | Gateway and laptop, each with the same table | `test_remote_permissions.py`, `test_real_gateway_refuses_strangers_at_every_stage` |

**Corrected for the Stage 4 phone test:**

- The live reply of 15 seconds and the stopped reply of 100 seconds were not possible with the mock reply's limit of 5 seconds. The
  test would have failed at Step F. Now the disposable test Studio allows them ([details](P4_STAGE3.md#root-cause-proven)).
- The question after "Stop reply" said that the words stay. The words of a stopped mock reply disappear. The question now says so,
  and "Not sure" repeats the step.
- "Stop reply" counts only if the laptop has cut off a running reply. A press on Emergency Stop by mistake is reset, and the step
  is repeated.

**Review** by a fresh reviewer: 0 Critical, 0 High, 2 Medium, 6 Low. After the fixes, the second look found 0 Critical, 0 High,
0 Medium and 5 Low. The two Medium findings are closed: the question above, and the cleanup after a clock change. Left open, all Low:

- A cloud reply that was stopped looks like a complete one on the phone. Proposal: mark it together with the change for Stage 4.
  **Done with that change:** "Stopped" and "Failed". What is left: [Known limit](#known-limit).
- The laptop cannot measure that flight mode was on. The owner answers this. "Exactly one message" is measured.
- A cloud answer is lost if Windows sets the clock back while it runs ([risks](P4_STAGE3.md#risks-that-stay)).
- The budget test covers the review of a message, not a budget that runs out between the consent and the message. The reviewer
  tried that case by hand: refused, no provider call.
- The restart test ends Studio normally, not with a crash.

| Check (2026-12-28, final code, browser tests on) | Result |
| --- | --- |
| Python, in parts | **2201 passed, 0 failed, 2 skipped** (the same two as [below](#test-results)). Each test counts with its last run |
| Stage 4 turned on in a copy (permissions, Stages 3 and 4, wiring, gateway, phones) | 241 passed |
| Angular | 199 passed. Type check and both production builds passed. The built phone page is identical to the one in the phone tests |
| Ruff, mypy (159 files), lock check | Passed. `ruff format` still names only the older `scripts/build_codex_policy_enforcer.py` |

One rehearsal failed in the full run: "Not sure" after "Stop reply" now sends another message, and the rehearsal, which answers without a
pause, reached the real limit of 10 writes in a minute. The rehearsal now waits, like before its cloud step, and passed.

## What was connected

| Part | Now |
| --- | --- |
| Phone handlers ([app.py](../../src/ai_assistant/api/app.py)) | The 11 handlers of Stage 3 and the 8 of Stage 4 are attached to the `RemoteController` once, before it starts. They use the laptop's own services, coordinator and event hub. `reap_voice` is passed too, so an Emergency Stop from the phone also ends voice work. |
| Track B's real services | `TrackBStandInServices` is gone. Track C's tests run against the real `Services`. The check that refuses with 503 when a method or argument is missing stays, and has its own test. |
| End of a session | Tested with the real parts for sign-out, a new sign-in, revocation and remote off: an unused consent and an unused fingerprint confirmation can never be used afterwards. The same is true for a request that was already allowed but still waits (see H1 below). |
| `DONE_FIXES` | `C1`, `C2`, `C3`, `C4`. Added after the tests and the reviews. This opens nothing: every one of the 66 operations is still refused, tested through the real gateway. |

## Defects and their tests

Each test failed on the old code first.

| Defect | Fix | Test |
| --- | --- | --- |
| The owner script asked for "Not connected", but the page says "Laptop offline" | Question, [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md) and [REMOTE_SETUP.md](REMOTE_SETUP.md) corrected. A test now compares **every** quoted name and button in the script with the real pages | `test_sim_the_old_question_for_a_phone_that_is_off_is_found_by_this_check`, and in each rehearsal |
| Emergency Stop shown before it works | Shown only after the laptop said that Stage 3 is on. Remembered on the phone, removed with the phone | "Emergency Stop button" (6 page tests), Chrome |
| Long chats showed the oldest 50 messages | Newest 50 first, with "Load older messages". The 66 table rows are unchanged | `test_real_newest_messages_come_first_and_older_ones_page_by_page`, 3 page tests |
| A lost message could look sent | The page looks for the message itself. If it is not there, the text stays and the page says so | "A message whose result is not known" (4 page tests), Chrome with a cut connection |
| A reply longer than 2 minutes or 256 KiB stopped | The page goes on from the last position while the reply runs | "goes on after the stream limit…", "starts again at the oldest kept part…" |
| The first cloud message could turn remote off | All provider modules are loaded on another thread before remote says "on" | `test_real_first_message_keeps_the_heartbeat` (5 providers, fresh process). Longest gap: 0.04 to 0.16 s, limit 1 s |
| Emergency Stop waited for the shared threads and the hub | Own threads, and it no longer waits for the hub | `test_real_stop_works_with_a_full_pool_and_a_message_being_saved`, `test_real_stop_right_after_a_save_ends_that_message` |
| Track C, L5 (no mock entry in the model list) | No change needed: mock and other models can never be on together | `test_sim_the_mock_and_other_models_are_never_on_together` |
| Track C, L6 | Request keys only from the secure random source, a lost message is remembered per chat, a review closes when the text changes, Emergency Stop is there while the page loads, the end time follows the laptop | Page tests with these names |
| Step `Administrator` of the script test | The step read the compiled files of this laptop. Folders B and C have none, so the simulated step stopped too early. It now uses files of its own | `test_sim_failure_at_every_step_restores_everything[Administrator]` |
| After 410 for an old consent | The page shows the review again and asks for a new fingerprint | `test_real_old_consent_is_answered_with_410`, "shows the review again after a 410…" (2 page tests) |

Two more were found while testing:

- An open chat was not loaded again after a reconnect. A sent message stayed invisible.
- The live reply of the mock model could not be stopped, because the answer to "Send" waited for the whole reply.

## Review

Two fresh reviewers that wrote none of the code read the whole change since `2d0b343`, including the fixes that the
three tracks made after their own reviews. **0 Critical, 2 High, 6 Medium, 15 Low.** Nothing of it could be reached
while the stage is 2. All were fixed, and each fix has a test that fails without it.

### Laptop part

| ID | Finding | Fix |
| --- | --- | --- |
| H1 High | A paid message that was allowed, but still waited for the hub, was sent after sign-out, a new sign-in, revocation or remote off | The sign-in is checked again directly before the consent is used. Other writes that still wait are refused too |
| H2 High | A slow or busy phone could hold back the **laptop's** Emergency Stop for 10 seconds or more | The phone never keeps the hub while it reads, and its work has own threads |
| M1 Medium | Refused and cancelled live replies did not give their places back. In the end, the laptop got none | Every place comes back, also after two cancels at the same moment |
| M2 Medium | Workflows showed file paths and fingerprints of files to the phone | `result` and `reason` are no longer sent |
| L1 Low | 25 modules still loaded during the first message. The OpenAI Responses interface alone needed 0.9 to 1.9 s, because the library builds its checks on first use | Both are done before "on" |
| L2 Low | Two streams of the phone used up the laptop's places for that chat | The phone has places of its own |

### Phone page and owner script

| ID | Finding | Fix |
| --- | --- | --- |
| M1 Medium | No request had a time limit. With a sleeping laptop, "Laptop offline" could come minutes late, and a correct phone would fail the last question | The saved page comes after 5 s, "Laptop offline" 10 s later. Emergency Stop says "NOT confirmed" after 10 s. Tested in Chrome with a laptop that stays silent |
| M2 Medium | The page could show another model than the one it used | Fixed |
| M3 Medium | Text could be lost, or appear in another chat, while a message was on its way | Each chat keeps its own text |
| M4 Medium | A late review could be confirmed in another chat | A review belongs to its chat |
| L1–L5, L7, L8 | Answers in another order: a wrong "was not sent", an old copy after a rename, the wrong chat, a false sign-out after Emergency Stop, private text that stayed after the end, two new chats after a lost answer | Fixed |
| L6 | Text that was not sent was erased when the session ended by itself | It stays in the memory of the open page until the next sign-in. **Sign out** and removing the phone still erase it. The page now shows the time without activity |
| L9–L12 | The script accepted "stream closed" without a stream, lost its own sign-in after 15 quiet minutes, and waited 15 silent minutes after small mistakes | Fixed. Two steps can be repeated |
| L13 | One test title claimed too much | Corrected |

One more trap was found while testing the fixes: the script wanted **exactly one** open stream. An old connection that
was still open would have stopped the test for 15 minutes.

### Second look at the fixes

The same reviewers checked every fix. All findings above were closed, but the fixes had brought new ones:
**0 Critical, 0 High, 2 Medium, 12 Low.** All are fixed.

Laptop part:

| ID | Finding | Fix |
| --- | --- | --- |
| N1 Medium | **Caused by the fix of L1.** If the laptop sent its first cloud message in the same tenths of a second in which remote was turned on, two threads loaded the same library. It stayed half loaded, and chat with that provider failed until Studio restarted. No money was spent. This could happen on the laptop already at Stage 2 | The libraries are loaded in one place only, one after another, and never by the message itself. `test_real_laptop_message_works_while_remote_is_being_turned_on`: 9 fresh processes. Without the fix, 9 of 12 failed |
| N2 Medium | The details of a coding task showed the last message of the coding agent. It usually names the changed files | `summary` is no longer sent. The page shows status, number of files, verification and cost |
| N3 Low | A session that ended in the same moment in which a message was saved: the message was sent, but the phone was told "session ended" | A message that was accepted completes, like other running work. The page now looks for it before it can be sent again |
| N4 Low | Turning off counted for waiting messages only after a thread was free | It counts at once |
| N5 Low | A waiting "Stop reply" still worked after the session had ended | It is refused |
| N6 Low | Two fixes had no test that failed without them | Two new tests. Each fix was taken out in a copy, and its test failed |

Phone page and owner script:

| ID | Finding | Fix |
| --- | --- | --- |
| 1 Low | The session can end after the laptop has stored a message, but before its answer leaves. The page then took the message for refused | The result counts as open. The page looks for the message first |
| 2 Low | "Stop reply" jumped back to the old chat when another one was open | It stays in the open chat |
| 3 Low | The page closed a chat although a request had just given the session more time | It hides everything and asks the laptop first |
| 4 Low | **Sign out** kept text or the session on the phone when the laptop did not answer | The phone always forgets both at once, and says so if the laptop did not confirm |
| 5 Low | Text that the owner had deleted came back at each refresh while a result was open | It comes back only when the chat is opened, or after **Check status** |
| 6 Low | After a lost answer, "New chat" could open the same chat again | Fixed |
| 7 Low | The 10-minute stream check could pass with a stream that was cut and started again | It now demands exactly one stream all the time |
| 8 Low | One test could never fail | Corrected, and proven with a fault that was put in for one run |

### Third look

The last fixes were checked once more. There was no Critical, High or Medium finding, and no reason against adding
C2, C3 and C4 to `DONE_FIXES`. Three Low problems were left, and all are fixed and tested:

- The text of a lost message could stay on the screen after the end of the session.
- A page that was still loading during **Sign out** could keep a chat in its memory.
- A workflow adds a model's summary to the goal of a coding task. The phone now shows only the owner's own words.

These three small fixes, and the later fix of the owner script (see [Test results](#test-results)), were tested, but no
reviewer has read them.

In all three rounds together: **0 Critical, 2 High, 8 Medium, 30 Low.** Nothing is open.

## One phone test for each stage

[Start-RemotePhoneTest.ps1](../../scripts/Start-RemotePhoneTest.ps1) reads `ENABLED_STAGE` and runs the steps for that
stage. All protections are the same: read-only check first, guard, closing part, four needed reports, disposable
database, invented chats only. It refuses to start when the phone page is older than its source.

| Stage | Steps | Rehearsed with the software phone |
| --- | --- | --- |
| 2 | As before | Passed |
| 3 | Read chats, tasks, coding and status. Emergency Stop three times: during a running mock reply, again, and signed out. No reset on the phone. Time warning. "Laptop offline" | Passed |
| 4 | Cloud review and fingerprint with a **simulated** provider. New chat, rename, live reply, stop. Flight mode during a send, then exactly one message. Revoke during a reply | Passed |

Two limits:

- "A running mock task" in Stage 3 is a slow mock **reply**. The disposable Studio has no worker that runs tasks.
- In Stage 4 the laptop starts twice, because mock and cloud models can never be on together. The owner signs in twice.

**A real cloud message is not included.** It costs money and needs a separate approval.

## How Stage 3 and Stage 4 are turned on

These are later, reviewed changes. **The change for Stage 3 was made on 2026-12-28. The change for Stage 4 was made on 2026-12-28 after Stage 3 was accepted. Stage 4 was accepted on 2026-12-29.** On
2026-12-27 both were tried in a copy that was deleted again. There, with the final code, 231 tests passed for each stage.

**Stage 3**, after the Stage 2 phone test and the manual checks passed. Four files, and nothing else:

[constants.py](../../src/ai_assistant/remote/constants.py), line 19 (this one line turns the stage on):

```diff
-ENABLED_STAGE = 2
+ENABLED_STAGE = 3
```

**One small text to correct with this change** (found in the Stage 2 phone tests, corrected on 2026-12-28). After the laptop has
removed the phone, [phone.component.html](../../frontend/src/phone/phone.component.html), line 55, still said "This phone is
paired. Use your passkey to sign in." The phone cannot know this before it asks the laptop. Proposal: "Use your passkey to
sign in. The laptop then checks whether this phone is still paired." This is a fifth file, and its tests looked for the old
text. Details: [P4_STAGE2_PHONE_TESTS.md](P4_STAGE2_PHONE_TESTS.md#one-text-to-change-in-stage-3).

[test_remote_permissions.py](../../tests/integration/test_remote_permissions.py),
`test_sim_production_constants_enable_only_the_phone_operations`:

```diff
-    assert (ENABLED_STAGE, DONE_FIXES) == (2, frozenset({"C1", "C2", "C3", "C4"}))
+    assert (ENABLED_STAGE, DONE_FIXES) == (3, frozenset({"C1", "C2", "C3", "C4"}))
...
-        assert code == ("LAPTOP_ONLY" if operation.decision is Decision.LAPTOP else "NOT_ENABLED")
+        if operation.decision is Decision.LAPTOP:
+            assert code == "LAPTOP_ONLY"
+        else:  # No phone is paired in this test, so an enabled operation says UNAUTHORIZED.
+            enabled = operation.stage is not None and operation.stage <= ENABLED_STAGE
+            assert code == ("UNAUTHORIZED" if enabled else "NOT_ENABLED")
```

[test_remote_stage3_4.py](../../tests/integration/test_remote_stage3_4.py),
`test_sim_permission_counts_at_stages_2_3_and_4` (and remove the import of `ENABLED_STAGE`, which is then unused):

```diff
-        (ENABLED_STAGE, DONE_FIXES, set()),
+        (2, DONE_FIXES, set()),
```

[test_remote_integration.py](../../tests/integration/test_remote_integration.py),
`test_real_production_stage_still_refuses_everything_with_the_wiring` (and remove the same import):

```diff
-            monkeypatch, database, make_settings(), stage=ENABLED_STAGE, fixes=DONE_FIXES
+            monkeypatch, database, make_settings(), stage=2, fixes=DONE_FIXES
```

**Stage 4**, after Stage 3 was accepted. Two files. Tried again on 2026-12-28 in a copy with the final code: 241 tests passed.

[constants.py](../../src/ai_assistant/remote/constants.py), line 19:

```diff
-ENABLED_STAGE = 3
+ENABLED_STAGE = 4
```

[test_remote_permissions.py](../../tests/integration/test_remote_permissions.py), the same test:

```diff
-    assert (ENABLED_STAGE, DONE_FIXES) == (3, frozenset({"C1", "C2", "C3", "C4"}))
+    assert (ENABLED_STAGE, DONE_FIXES) == (4, frozenset({"C1", "C2", "C3", "C4"}))
...
-    assert refusal(core, Call("remote.confirm", {}, {}, {})) == "NOT_ENABLED"
+    assert refusal(core, Call("remote.confirm", {}, {}, {})) == "UNAUTHORIZED"
```

Without the test changes, exactly these three tests fail. With them, all tests of the remote permissions, Stages 3
and 4, the wiring, the gateway and the phones passed in the copy.

After each change:

1. Run these test files and the full suite.
2. Build the page: `npm --prefix D:\AI-Assistant\frontend run build`
3. Run the owner script. It installs the gateway again. The gateway has its own copy of the stage, so without
   this step it keeps refusing.

## Test results

Run on 2026-12-27 in `D:\AI-Assistant`, with the browser tests on.

| Check | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| Python, part A (ports, processes, Chrome, Windows) | 1204 | 0 | 2 |
| Python, part B (the rest) | 796 | 0 | 0 |
| Rehearsals of the live phone test, Stages 2, 3 and 4 | 20 | 0 | 0 |
| Tests of the owner script | 61 | 0 | 0 |
| **Python together** | **2081** | **0** | **2** |
| Angular | 199 | 0 | 0 |

The two skipped tests:

- `test_consent_session_c3.py:201`: this case cannot happen. The evidence lasts ten minutes and always ends before the
  sign-in.
- `test_real_git_broker.py:42`: it tests a missing Git. Git is installed in Program Files here.

Type check, both builds, Ruff, mypy (159 files) and the lock check passed. The laptop build shows one warning: its
styles are 2.54 kB over the size budget. `ruff format` names one older file, `scripts/build_codex_policy_enforcer.py`,
which was not changed. The dry run of the owner script passed for Stage 2. In the script tests, Stages 3 and 4 passed
as simulated runs too.

**Two runs failed first:**

- The Stage 4 rehearsal failed once in the full run. In the flight mode step, the script asked for the next try while
  the reply to the first one was still running, and the laptop refused it with 409. The script now waits for that reply.
  The rehearsal now always creates this situation. Both files were then run again completely; the table shows that run.
- One repeat broke because Windows went to sleep at 08:38:56 (Windows event log). On battery it sleeps after one hour
  without input. [REMOTE_SETUP.md](REMOTE_SETUP.md) now says: connect the charger.

The Codex app, Ollama and several Node programs were open during the run. They were not started by this work, so they
were not closed. Studio was closed, and ports 8000, 8444 and 49871 were free.

## Codex, databases and ledger

- Codex digest: `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, unchanged and valid.
- `data/assistant.db` (with the ledger), `assistant.db.owner.db` and `studio-mock.db`: the same SHA-256 values as before
  this work, integrity ok. Opened read-only. An older test reads the real ledger read-only, which gives the helper file
  `assistant.db-shm` a new time stamp.

## Changed files

New:

- `docs/phase-4/P4_INTEGRATION.md`
- `frontend/src/phone/phone-integration.spec.ts`
- `scripts/remote_phone_core.py`
- `tests/integration/first_cloud_message.py`
- `tests/integration/test_remote_integration.py`
- `tests/integration/test_remote_integration_browser.py`
- `tests/integration/test_remote_integration_review.py`

Changed:

- `docs/08_ROADMAP_AND_GATES.md`
- `docs/phase-4/P4_ACCEPTANCE_LIST.md`
- `docs/phase-4/P4_IMPLEMENTATION_PLAN.md`
- `docs/phase-4/P4_STAGE2.md`
- `docs/phase-4/P4_STAGE3_4_OFFLINE.md`
- `docs/phase-4/P4_TRACK_B.md`
- `docs/phase-4/REMOTE_SETUP.md`
- `frontend/src/phone/client.ts`
- `frontend/src/phone/device.ts`
- `frontend/src/phone/models.ts`
- `frontend/src/phone/phone-stage3-4.spec.ts`
- `frontend/src/phone/phone.component.html`
- `frontend/src/phone/phone.component.spec.ts`
- `frontend/src/phone/phone.component.ts`
- `frontend/src/phone/sw.js`
- `scripts/Start-RemotePhoneTest.ps1`
- `scripts/remote_lifecycle_qual.py`
- `scripts/remote_phone_qual.py`
- `src/ai_assistant/api/app.py`
- `src/ai_assistant/api/coordinator.py`
- `src/ai_assistant/api/events.py`
- `src/ai_assistant/api/services.py`
- `src/ai_assistant/llm/adapters.py`
- `src/ai_assistant/remote/authority.py`
- `src/ai_assistant/remote/chatting.py`
- `src/ai_assistant/remote/constants.py`
- `src/ai_assistant/remote/controller.py`
- `src/ai_assistant/remote/link.py`
- `src/ai_assistant/remote/reading.py`
- `tests/integration/rehearsal_core.py`
- `tests/integration/test_remote_browser.py`
- `tests/integration/test_remote_permissions.py`
- `tests/integration/test_remote_phone_qual.py`
- `tests/integration/test_remote_phone_script.py`
- `tests/integration/test_remote_stage3_4.py`
- `tests/integration/test_remote_stage3_4_browser.py`

## What remains

- The owner's steps below. Everything about a **real** phone, mobile data, the real Tailscale Serve and the real
  Windows service with this code is still NOT RUN.
- The first real `-Apply` of the network fix. It was tested on a simulated Windows only.
- The decisions about DNS, file sharing and WebDAV ([P4_STAGE2.md](P4_STAGE2.md#dns-file-sharing-and-webdav)).
- A closed connection is noticed after 15 to 30 seconds while a reply is silent. After two quick reconnects in that
  time, the phone can say "Another stream is already open". Nothing is lost, and **Refresh** helps.

## Your commands, in order

The full list with explanations is in [REMOTE_SETUP.md](REMOTE_SETUP.md).

1. Restart Windows. Then in a normal PowerShell window (reads only):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1
   ```

2. In a PowerShell window **as administrator**:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1 -Apply
   ```

   Then repeat command 1 in the normal window.

3. Close Studio and Codex. In a normal window, the Stage 2 phone test:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

4. The manual checks in [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md).
5. Ask for the Stage 3 change. Then:

   ```powershell
   npm --prefix D:\AI-Assistant\frontend run build
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

6. After Stage 3 passed, ask for the Stage 4 change. Then the same two commands again.

## Verdict

**INTEGRATED, READY FOR THE STAGE 2 PHONE TEST**
