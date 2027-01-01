# Phase 4 Stage 3 — Read-only view and Emergency Stop

**Status (2026-12-28): ACCEPTED (owner, 2026-12-28).** Both phone tests passed, and the owner
completed the sleeping-laptop check and accepted Stage 3. Remote access is OFF. Stage 4 was
accepted on 2026-12-29 ([P4_INTEGRATION.md](P4_INTEGRATION.md#stage-4-is-accepted-2026-12-29)).

Only invented data was used. No paid AI request was made.

## The passed phone tests

Both have the outcome `PASSED, OWNER DECISIONS NEEDED`. The files are in `artifacts/p4-stage2/`.

| File | SHA-256 | What it covers |
| --- | --- | --- |
| `phone-test-20261228-091617.json` | `234a5819c95518c6421b9893a0e831b0d0a108ac4b6ad716d34bb117a9600d94` | The fix for Emergency Stop |
| `phone-test-20261228-102357.json` | `264e27fb724cda9d39e36a402f7742bd2481ee9e8c52f55098f550bdb9c1eda2` | **The final code**, with everything in [Changed after the first pass](#changed-after-the-first-pass) |

The second file holds a digest of the whole program (`tested_program`, `3eb86606…2772be`). It is the same as the program in the
project folder after the test. The first value in each row of times is from the first test, the second from the final one.

| Check | Result in both |
| --- | --- |
| Pairing, passkey sign-in, HTTPS certificate, forged requests | Passed. Forged requests were refused with 400, 400 and 403 |
| Chats, tasks, coding, flows and status open. No field to write in, no "New chat" | Passed, seen by the owner |
| On mobile data, Wi-Fi off | Passed. The connection went through a Tailscale relay |
| Emergency Stop while a reply runs: signed in, again, and signed out | Passed. The work ended after 0.0, 0.02 and 0.02 s, and after 0.03, 0.02 and 0.01 s. The limit is 3 s |
| The phone confirms each of them in less than 3 s, and offers no reset | Passed, seen by the owner |
| Time warning, red warning, "Laptop offline" after remote was turned off | Passed, seen by the owner |
| Serve gone after: off, gateway ended, Serve command ended, core ended | 0.33, 0.12, 0.61 and 0.11 s, and 0.59, 0.28, 1.51 and 0.31 s |
| Remote is off after a restart of Studio | Passed |
| Closing: gateway stopped, Serve empty, Shields Up on, policy closed | Passed |
| Both real databases, before and after | Same SHA-256, integrity `ok` |
| Codex attestation, before and after | Same: `6252f5e2…9377` |
| Gateway account: direct reads of the project, `.env`, databases and Codex sign-in | All denied, 0 failures |

**Not run:** second device (the owner accepted this for Stage 2), power cut, two days of battery.

**What these tests cannot show:** the clock of the laptop was not set back during them. That fix has only automated tests.

## The failed test before it

`phone-test-20261228-082747.json`: "Timed out: the running work to end". It stays as it is. It is not a pass.

| | Failed 08:27 | Passed 09:16 |
| --- | --- | --- |
| Gateway manifest, phone page, `remote`, `gateway`, policy form | the same digests | the same digests |
| Commit | `ceb6716` with changes | `f5ea6de` with the six changed files of the fix |
| Emergency Stop | The stop arrived. The work never ended | The work ended at once, three times |
| Everything after Step E | Not run | Passed |

Two more runs, `phone-test-20261228-091038.json` and `phone-test-20261228-101831.json`, were interrupted before the pairing. They
say nothing about Emergency Stop. `phone-test-20261228-081503.json` stopped at the administrator step.

### Root cause (proven)

It was not the owner, and not Tailscale. The stop arrived and was stored.

1. A mock reply has a time limit of 5 seconds in Studio. When it ran out, the error was not handled. The job ended, but the
   reply stayed marked as running.
2. Emergency Stop marked it as "stop requested". Only the job can finish that, and there was no job any more. So the reply
   stayed open, and the laptop also refused the reset.
3. The test script expected a reply of 100 seconds, which this limit made impossible. The rehearsal always pressed within
   5 seconds, so it did not find this.

Reproduced with the software phone and the real gateway: a press after 1 or 4 s worked, after 6 or 12 s it failed like the live
test.

### What was changed

| File | Change |
| --- | --- |
| [gateway.py](../../src/ai_assistant/llm/gateway.py) | The end of the time limit is reported like in the other kinds of replies. The limit in Studio is still 5 s |
| [services.py](../../src/ai_assistant/api/services.py) | No job can end and leave its reply open. An unexpected error is recorded as failed |
| [remote_phone_core.py](../../scripts/remote_phone_core.py) | Only in the disposable test Studio, the mock reply may run for 150 s. So it still runs when the owner presses |
| [remote_phone_qual.py](../../scripts/remote_phone_qual.py) | A stop counts only if the reply that was running was cut off. A reply that ended by itself or failed is no pass |

The limit for Emergency Stop (3 s) and the time the script waits (10 s) were not changed.

### Changed after the first pass

Found by the independent review, tested, and covered by the second phone test:

- **Emergency Stop failed if Windows had set its clock back** since the last change in a running chat or task. The phone got
  `STATE_CONFLICT`, and the work went on. This defect is older than Phase 4. Stopping, cleaning up and the reset now work
  ([conversations.py](../../src/ai_assistant/domain/conversations.py), [tasks.py](../../src/ai_assistant/domain/tasks.py)).
- The time limit is measured from its exact end.
- Each result names the whole program and the test scripts by digest.

## The time limit of "-0.53 s"

The first passed result says `time_limit: passed, Serve gone after -0.53 s`. Serve did **not** end early. The script knew the remaining time
only in whole seconds, rounded down, and added one second. Its zero point was therefore up to about 1 second after the real end. The
real value is between 0 and about 0.5 s after the end. Remote turns off only when no time is left, and Studio gave the
12-hour limit as the reason. The allowed time is 2 s.

The script now uses the exact end. The second test shows 0.23 s.

## Risks that stay

- **DNS and Windows file sharing (SMB):** the gateway account can still reach both, as the result says. The owner accepted this
  on 2026-12-28 **temporarily, for controlled Stage 3 and Stage 4 tests with invented data only**. This is not a permanent
  waiver. It must be decided again before real data is used from the phone. On 2026-12-29 the owner extended it (verbatim):
  "DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES".
- **Do not turn remote on in the real Studio.** With the installed gateway, a paired phone would show real chats.
- If Windows sets its clock back while a **cloud** reply runs, the answer is lost, although it was paid. The reserved amount
  stays reserved until Studio restarts. Nothing is sent twice. New messages in that chat are refused until the clock has caught up.
- The audit list does not show whether Emergency Stop came from the phone or the laptop. **Closed on 2026-12-30:**
  [P4_INTEGRATION.md](P4_INTEGRATION.md#who-pressed-emergency-stop-2026-12-30).

## What is still open

**"Laptop offline" with the laptop asleep.** The plan asks for a cold open while the laptop sleeps. The phone test closed Chrome
and opened the page again while remote was **off**. For the phone this looks the same: nothing answers. A Chrome test with a
silent laptop also passed. But a sleeping laptop was not tested.

The check takes about 3 minutes. Remote stays off, the policy stays closed, and no script runs:

1. On the laptop: **Start, Power, Sleep**. Wait 30 seconds.
2. On the phone: turn Wi-Fi off. Tailscale stays on. Remove Chrome from the recent apps.
3. Open Chrome and open `https://studio.tail7a1eab.ts.net`. Wait up to 60 seconds.
4. **"Laptop offline" is a pass.** Chrome's own error page is not, unless you have deleted Chrome's data since the phone test.

- [x] Passed
- [ ] Failed. What happened:
- [ ] NOT RUN. I accept the test with remote turned off instead.

Date: 2026-12-28

Then the owner decides:

- [x] **I accept Stage 3.** The DNS and file sharing risks stay accepted only for tests with invented data.

Date: 2026-12-28

## Owner decisions (2026-12-28, verbatim)

- Laptop asleep, phone opened again: passed
- Date of that check: 2026-12-28
- Stage 3: I ACCEPT IT
- DNS and file sharing risks: stay accepted for Stage 4 tests with invented data only: YES

Unperformed checks remain `NOT RUN` (second device — owner waiver recorded in Stage 2; power cut; two days of battery).
