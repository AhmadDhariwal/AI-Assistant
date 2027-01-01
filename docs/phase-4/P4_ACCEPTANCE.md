# Phase 4 Stage 7 — What is proven, and what is still missing

**Status (2027-01-01): PREPARED, NOT ACCEPTED.** The last phone test ran once and FAILED in the part of the laptop: [why, and the short run](P4_STAGE6.md#the-run-of-2027-01-01-and-the-short-run). Nothing here is accepted by this document. Tests and checklist:
[P4_IMPLEMENTATION_PLAN.md](P4_IMPLEMENTATION_PLAN.md#security-tests). Remote access is OFF, and the ordinary Studio stays at Stage 4.

| Word | Meaning |
| --- | --- |
| **PROVEN** | Shown on the real phone, or, where no phone is involved, on this laptop with the real parts |
| **PROVEN ONLY SIMULATED** | Shown with the real core, gateway code and pipe, but with a software phone, a simulated Tailscale or a test clock |
| **OWNER STEP** | Only you can do it: [your steps](#your-steps) |
| **OPEN** | No evidence yet, or a decision is missing |

**The program changed after the last real phone test** (`8640d79`): Stage 6 and the fixes of 2026-12-30. So every real-phone result below is for the
program before that. The [last phone test](P4_STAGE6.md#the-last-phone-test) repeats them on the final program, except those marked "not repeated". It also
leaves out one step, applying and rolling back a change on the laptop, because its program parts are the same.

Results of the real phone, in `artifacts/p4-stage2`:

| Short name | File | What |
| --- | --- | --- |
| S2 | `phone-test-20261227-232214.json`, with `…-135942.json` for the stream and the screen lock | Stage 2, passed |
| S3 | `phone-test-20261228-102357.json` | Stage 3, passed |
| S4 | `phone-test-20261229-014520.json` | Stage 4, passed |
| S5 | `phone-test-20261230-004143.json` | Stage 5, passed |

The test names below are in `tests/integration`.

## T01 to T17

| ID | Evidence | Real phone or simulated | Result |
| --- | --- | --- | --- |
| T01 Unlocked phone | Fingerprint for spend, code and approval, and revoke in 0.17 s: S5. Idle limit: `test_real_idle_limit_and_the_end_of_the_period` | Real phone, except the idle limit | **PROVEN**; the idle limit **PROVEN ONLY SIMULATED** |
| T02 Copied cookie | `test_real_copied_cookie_missing_binding_and_replay`. In S2 to S5 the old keys were "not measured" | Simulated | **PROVEN ONLY SIMULATED** |
| T03 Extra device | `test_real_second_phone_is_refused`, `test_real_wrong_tailscale_user_is_refused_even_with_every_other_proof`. Device approval at Tailscale was never recorded | Simulated | **PROVEN ONLY SIMULATED**; device approval and second device: **OWNER STEP** 1 and 5 |
| T04 Ports | From the phone, 8000, 8444 and 11434 did not open: S2 (not repeated). 445, 139 and 49871 only by the delivered Tailscale rules: this phone, TCP 443, nothing else, S2 to S5 | Real phone; second device not run | **PROVEN** for the phone; second device **OWNER STEP** 5 |
| T05 Local program | `test_real_owner_process_cannot_open_the_production_pipe`, `test_real_wrong_process_or_account_is_refused`, `test_real_wrong_tailscale_user_is_refused_even_with_every_other_proof` | No phone needed. Real Windows pipe, test gateway | **PROVEN** |
| T06 Payloads in texts | `test_real_chrome_stage3_and_stage4_offline_xss_and_a11y`, `test_no_private_data_in_allowed_fields`, `test_unsafe_changes_are_not_shown_and_not_shortened`. Storage on the joined page: `test_real_chrome_research_coding_and_workflow`, `test_real_chrome_starts_and_approves_a_task`, `test_real_chrome_can_install_the_page_and_stores_no_chat` | Simulated: real Chrome on the laptop | **PROVEN ONLY SIMULATED** |
| T07 Other website | Wrong origin refused with 403: S2 to S5. Missing CSRF value: `test_real_http_checks` and `test_real_copied_cookie_missing_binding_and_replay` | Origin through the real address, sent by the laptop; the rest simulated | **PROVEN** for the origin; CSRF **PROVEN ONLY SIMULATED** |
| T08 Repeated requests | One lost message (S4, not repeated) and one lost proposal (S5) exist exactly once. Repeated, reordered, old: `test_real_copied_cookie_missing_binding_and_replay`, `test_repeat_and_stop_during_claimed_phone_task`, `test_real_stage4_chat_rules_streaming_and_20_forced_disconnects` | Real phone twice; the rest simulated | **PROVEN ONLY SIMULATED** as a whole |
| T09 Same moment | Laptop first, phone too late: S5, second try. `test_fifty_races_for_one_approval`, `test_fifty_races_for_one_coding_approval` | Real phone once; the 50 races simulated | **PROVEN ONLY SIMULATED** for the races |
| T10 Other names | IP address refused with 400: S2 to S5. Other names and `localhost`: `test_real_http_checks` | Through the real address, sent by the laptop; the rest simulated | **PROVEN** for the IP address; the rest **PROVEN ONLY SIMULATED** |
| T11 Hostile gateway | `test_real_hostile_gateway_cannot_invent_anything`, `test_real_protocol_attack_closes_the_pipe_and_turns_off`, `test_real_core_refuses_when_the_gateway_would_allow` | No phone needed. The test asks for a test gateway | **PROVEN** |
| T12 100 failed sign-ins | `test_real_100_failed_sign_ins_never_touch_the_laptop_sign_in` | Simulated | **PROVEN ONLY SIMULATED** |
| T13 Funnel | Header refused with 400 by the installed gateway: S2 to S5. Funnel setting: `test_sim_every_unsafe_tailscale_setting_is_refused`. Funnel was never turned on, as planned | Header real; setting simulated | **PROVEN** for the header; the setting **PROVEN ONLY SIMULATED** |
| T14 Restart, lost laptop, disk | Windows restart on 2026-12-28, remote was off (not repeated): [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md#2-windows-restart-while-remote-is-on). Studio restart: S2 to S5. **Disk encryption: OFF on C: and D:** (Windows, read on 2026-12-30) | Real laptop | Restart **PROVEN**; disk state recorded, decision **OWNER STEP** 7; lost laptop **OWNER STEP** 4 |
| T15 Order of Serve | Off, gateway ended, Serve command ended, core ended, time limit, each at most 1.51 s: S2 to S5. Port taken, leftover setting, Serve that cannot be turned off: `test_real_program_that_takes_the_port_after_a_crash_is_reported`, `test_sim_leftover_background_setting_is_removed_at_start`, `test_real_publishing_that_cannot_be_disabled_keeps_the_port` | Real Serve and gateway; the last three simulated | **PROVEN** for the five ends; the last three **PROVEN ONLY SIMULATED**; power cut **OWNER STEP** 6 |
| T16 Gateway account | The measurement in S2 to S5 with the real service account: no unexpected connection, digest `6252f5e2…9377` unchanged. DNS and file sharing are recorded, 23 lines in S2 and 24 since then | Real Windows service, no phone needed | **PROVEN**. DNS and file sharing are possible, and accepted **for invented data only**: for real data **OPEN** |
| T17 Time and restart | Warnings at 30 and 5 minutes: S3 (not repeated). End on time: S2 to S5. Work goes on after the phone is gone: S5. Expiry after sleep, no work that outlasts the period, stop refused after the end, phone work cancelled after a restart: `test_sim_period_ends_on_either_clock_and_never_grows`, `test_sim_work_that_could_outlast_the_period_is_refused`, `test_real_expiry_with_a_test_clock`, `test_a_restart_cancels_only_phone_work_that_had_not_begun` | Real phone for the first three; the rest simulated | **PROVEN** for the first three; the rest **PROVEN ONLY SIMULATED** |

## Open points of the acceptance checklist

| Point | Evidence | Real phone or simulated | Result |
| --- | --- | --- | --- |
| No public address; no Funnel | Serve is published only inside the Tailscale network, no port forwarding, Funnel refused: the check and the live test of S2 to S5 | Real | **PROVEN** |
| MFA and device approval on; only this laptop and this phone | None. The last phone test asks for it | – | **OWNER STEP** 1 |
| Only the paired phone, only TCP 443 | Delivered rules S2 to S5, closed ports S2. A second device was not run | Real phone; second device simulated | **PROVEN** for the phone; second device **OWNER STEP** 5 |
| No Serve setting after off, expiry, crash or power loss | T15 | Real, without the power cut | **PROVEN** for off, expiry and crash; power loss **OWNER STEP** 6 |
| Phone approvals: same details, once, expire, first decision wins | Same change on both, one action, laptop first: S5. Approval that ran out, for tasks and coding: `test_sim_an_owner_who_reads_slowly_repeats_the_step` | Real phone; expiry simulated | **PROVEN**; expiry **PROVEN ONLY SIMULATED** |
| 20 disconnects, nothing twice | `test_real_stage4_chat_rules_streaming_and_20_forced_disconnects`; one message (S4, not repeated) and one proposal (S5) on the real phone | 20 simulated, 2 real | **PROVEN ONLY SIMULATED** |
| The phone stores no chat, approval or reply | T06, now on the joined page and in the installed app | Simulated: real Chrome on the laptop | **PROVEN ONLY SIMULATED** |
| Remote failures cannot lock the owner out | `test_real_100_failed_sign_ins_never_touch_the_laptop_sign_in`, `test_real_laptop_message_works_while_remote_is_being_turned_on`, `test_real_a_database_failure_does_not_prevent_turning_off` | Simulated | **PROVEN ONLY SIMULATED** |
| T01–T17 | Table above | Mixed | **OPEN** until your steps are done or accepted as not run |
| Rollback rehearsed | Removal and unchanged digest on 2026-12-26 with the first gateway: [P4_STAGE1.md](P4_STAGE1.md). Not with the final one | Real, but an old gateway | **OWNER STEP** 3 |

**Outside this acceptance, still open:** real API keys with Stage 5 (ADR-0011), one real coding run with Codex, one real search with a summary, real chats
on the phone (DNS and file sharing), two days of battery use.

## Tests of the final program

On 2026-12-30, on this laptop, after the last change of the program. Nothing here is a result of the real phone.

| Check | Result |
| --- | --- |
| All Python tests in one run, with the browser tests and the real installation of the app (1 hour 36 minutes) | 2,763 passed, 0 failed, 2 skipped |
| All Angular tests (50 files) | 260 passed, 0 failed |
| Both builds, type check, Ruff, mypy (161 files), lock check | Passed. Two notes about size: phone page 252.75 kB (250), styles of Studio 77.53 kB (75) |
| `Start-RemotePhoneTest.ps1 -DryRun` | Passed |
| Codex digest | `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, unchanged |

- **Skipped:** `test_consent_session_c3.py:201`, a case that cannot happen; `test_real_git_broker.py:42`, which tests a missing Git.
- The first start of the Python run ended before any test, because it was started as `pytest`. `test_provision_runtime.py` needs `python -m pytest`. This is
  older than this work.
- One script is not formatted, `scripts/build_codex_policy_enforcer.py`. This is older too.

**Review:** a fresh reviewer read `git diff 8640d79`, with the merge: **0 Critical, 2 High, 7 Medium, 8 Low**. A second look at the fixes found 2 High, both only
in new rehearsals, and 5 Low. All High and Medium findings are fixed and tested. One Low is left: if the session ends while a cloud message
is confirmed, the page can say "The review was closed" instead of "The session has ended". The message is not sent in either case. The small
fixes after the second look were tested, but not read by the reviewer again.

| The most important findings | Fix |
| --- | --- |
| High: the changed phone test excused a used action that ran a second time | Each action counts once. A repeated one fails the test |
| High: a new rehearsal used a wrong address, so it could not pass | Corrected |
| Medium: Back did not stop a decision that still waited behind another request | It is asked again directly before each request leaves. Three tests fail without the fix |
| Medium: if Back stopped or cancelled something, the phone test blamed the owner | The test asks. "Only the back button" ends it as FAILED |
| Medium: the owner could be stuck in an app that was open during the pairing | The page looks again when it comes to the front |

## Your steps

Do them in this order. Steps 1 and 2 are one run of the script.

### 1. Tailscale account, 2 minutes, inside the phone test

The script asks three questions at the start and writes down your answers: two-step sign-in, **Manually approve new devices**, and only two machines.
If one answer is "No", change it **after** the test:

- Two-step sign-in: in the account with which you sign in to Tailscale, for example at <https://myaccount.google.com/security>.
- Device approval: <https://login.tailscale.com/admin/settings/device-management>.
- Machines: remove what you do not know at <https://login.tailscale.com/admin/machines>.

The run of 2027-01-01 wrote "No" for two-step sign-in. The owner looked again later: it is on. The next run asks all three questions again.

- [ ] All three are "Yes". Date:

### 2. The last phone test, about 30 minutes as a short run

[REMOTE_SETUP.md, step 8, the short run](REMOTE_SETUP.md#the-short-run-of-the-last-phone-test). Until 2027-01-08, 02:21. After that, the whole
test takes 50 to 60 minutes.

- [ ] Passed. File:

### 3. Rollback rehearsal, 5 minutes, administrator window

Do it after step 2 and only after you have accepted its result, because it removes the gateway.

1. As administrator: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Remove-RemoteGateway.ps1`. It must **not** end with
   "STILL PRESENT" or "NOT PROVEN".
2. In a normal window in `D:\AI-Assistant`, read the Codex digest with the command in [P4_STAGE1.md](P4_STAGE1.md) (search for "Codex digest (read-only)").
   It must say `True` and `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`.
3. Start Studio and open an older chat. **Settings**, **Remote access** must say that remote is not available.

The next phone test installs the gateway again by itself.

- [ ] Passed. Date:

### 4. Lost laptop, 5 minutes, without the laptop

A rehearsal: open each page on the phone and find the button, but **do not press it**.

1. <https://login.tailscale.com/admin/machines>: the laptop, **Remove**. It cuts the private network.
2. The pages for API keys at your AI providers and at Tavily: the button that deletes a key.
3. <https://myaccount.google.com/device-activity>: sign the laptop out.
4. <https://account.microsoft.com/devices>, if Windows uses a Microsoft account: the laptop is in the list.

The same for a lost **phone** is in [REMOTE_SETUP.md](REMOTE_SETUP.md#lost-or-stolen-phone).

- [ ] I found every button. Date:

### 5. Second device, 15 minutes, or accept it as not run

You accepted this for Stage 2. The final acceptance needs your answer again. It needs an extra phone or tablet of yours, and it must run on invented data. So
start the phone test a second time, answer its three questions about Tailscale, and do check 1 of [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md#1-second-device) from its point 1 on while the window shows step A. Then press Ctrl+C.

- [ ] Passed. Date:
- [ ] NOT RUN, I accept this. Date:

### 6. Power cut, 15 minutes, or accept it as not run

After a power cut nothing can clean up. The setting of Serve belongs to a running command and is not saved, so nothing is expected to stay.

Never do this while Windows encrypts the disk.

1. Save and close all other work. Start the phone test a second time and answer its three questions about Tailscale.
2. When the window shows step A, remote is on. Hold the power button until the laptop is off.
3. Start the laptop, sign in, and **before anything else** run in a normal window: `& 'C:\Program Files\Tailscale\tailscale.exe' serve status --json`. It must
   say `{}`.
4. Start the script again. It first finishes the old run and asks for the closed policy. When it begins a new test, press Ctrl+C.

- [ ] Passed. Date:
- [ ] NOT RUN, I accept this. Date:

### 7. Disk encryption, 5 minutes and a decision

On 2026-12-30 Windows says that **C: and D: are not encrypted**. Whoever has the laptop can read the chats, the database and the keys from the disk, without
your password. Remote access does not change this risk, but Stage 7 has to record it.

**Recommendation: turn it on.** Do it last: encrypting takes hours in the background, and the power must never be cut
meanwhile. Keep the charger connected until Windows says that it is on.

1. Save the recovery key **outside** the laptop when Windows asks, for example printed. Without it, your data can be lost.
2. Start menu, **Manage BitLocker**, **Turn on BitLocker** for C:, then for D:.
3. Read the Codex digest again as in step 3.

- [ ] It is on. Date:
- [ ] It stays off, and I accept that risk. Date:

**STAGE 7: PREPARED, NOT ACCEPTED**
