# Phase 4 Stage 7 — What is proven, and what is still missing

**Status (2027-01-01): ACCEPTED by the owner, with invented data only.** The short run of the last phone test passed
(`phone-test-20270101-085142.json`, SHA-256 `5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`). The earlier failed run
(`phone-test-20270101-021831.json`) stays in the record: [details](P4_STAGE6.md#the-run-of-2027-01-01-and-the-short-run). Remote access stays OFF for
real data, the gateway was removed in the rollback check, and the ordinary Studio stays at Stage 4. Tests and checklist:
[P4_IMPLEMENTATION_PLAN.md](P4_IMPLEMENTATION_PLAN.md#security-tests).

Owner decision (2027-01-01, verbatim):

> "Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."

| Word | Meaning |
| --- | --- |
| **PROVEN** | Shown on the real phone, or, where no phone is involved, on this laptop with the real parts |
| **PROVEN ONLY SIMULATED** | Shown with the real core, gateway code and pipe, but with a software phone, a simulated Tailscale or a test clock |
| **NOT RUN (accepted)** | Not run on the real hardware; the owner explicitly accepted this for invented-data acceptance ([your steps](#your-steps)) |
| **NOT RUN** | Not run; not marked passed or proven |
| **OPEN** | No evidence yet, or a decision is missing before real data is allowed |

**Final program (`cd0a0f8`):** the short run `S6` (`phone-test-20270101-085142.json`) ran on the final program of Phase 4 and passed (`PASSED, OWNER DECISIONS NEEDED`). It reused 32 passed phone steps from the earlier failed run `phone-test-20270101-021831.json` (same program digests; kept in the record as FAILED) and left out step L (`applied`, `rolled_back`) from `S5` (`phone-test-20261230-004143.json`, same code digests for apply/rollback). Earlier runs `S2`–`S5` remain in the record for steps not repeated in `S6`.

Results of the real phone, in `artifacts/p4-stage2`:

| Short name | File | SHA-256 | What |
| --- | --- | --- | --- |
| S2 | `phone-test-20261227-232214.json`, with `…-135942.json` for the stream and the screen lock | – | Stage 2, passed |
| S3 | `phone-test-20261228-102357.json` | `264e27fb…1eda2` | Stage 3, passed |
| S4 | `phone-test-20261229-014520.json` | `5b2e79f3…2488ac` | Stage 4, passed |
| S5 | `phone-test-20261230-004143.json` | `ed3b3eadf9d622997427ce6b2691674e81b354e76bd1ffafa9be6720c34b9b7f` | Stage 5, passed |
| S6-fail | `phone-test-20270101-021831.json` | `de3bbed5c1bf27dd54c2fbb38777947f96692bf78d2130f8ee72e769fd4a2060` | Stages 6 and 7, **FAILED** (`serve_command_ended` 2.27 s; kept in the record) |
| S6 | `phone-test-20270101-085142.json` | `5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5` | Stages 6 and 7 short run, **PASSED, OWNER DECISIONS NEEDED** (accepted 2027-01-01) |

## The accepted short run (2027-01-01)

- **File:** `artifacts/p4-stage2/phone-test-20270101-085142.json`
- **SHA-256:** `5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`
- **Outcome:** `PASSED, OWNER DECISIONS NEEDED` (`dry_run: false`, commit `cd0a0f86ff9c42c2ff397b2537bbc26ceb12f685`, clean `git_status`, `stage: 5` in the disposable test environment, `ordinary_studio: passed, production() is at Stage 4`).
- **Codex digest and real databases:** unchanged before and after (`6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`; `assistant.db` `ok 88a5c489…db6abd`, `assistant.db.owner.db` `ok ba4d53d9…8b41d5`).
- **Measured times:**
  - Phone removal stream close (`revoked`): **0.06 s** (limit 2.0 s)
  - Serve gone after turning remote off (`turned_off`): **0.4 s**
  - Serve gone after gateway stopped (`gateway_stopped`): **0.21 s**
  - PowerShell startup/lookup before `Stop-Process` (`powershell_before_stop_process`): **0.58 s**
  - Serve gone after Serve command ended (`serve_command_ended`): **0.14 s** (limit 2.0 s)
  - Serve gone after core ended (`core_ended`): **0.12 s** (limit 2.0 s)
  - Serve gone at time limit (`time_limit`): **0.22 s** (limit 2.0 s)
- **Ran fresh and passed in `S6`:** read-only check, gateway probe, Stage 1 lifecycle checks, Tailscale policy (only this phone, only TCP 443), Shields Up, valid HTTPS certificate, forged requests refused (`400`, `400`, `403`), Tailscale three checks (two-step sign-in, device approval, only two machines — all `"yes, the owner looked"`), installed app (own window without address bar), icon, pairing, sign-in over Tailscale relay, 20 `LAPTOP_ONLY` operations refused (including `coding.apply` and `coding.rollback`), phone removal during a run (`revoked` 0.06 s, laptop run continued, all 66 operations refused: 20 `LAPTOP_ONLY` + 46 `UNAUTHORIZED`), "Laptop offline" after remote off, app removed, all five Serve-gone timings above, `off_after_restart`, and closing checks (gateway stopped, Serve empty, Shields Up on, policy closed, no process/folder/invented keys left, real databases unchanged, `production()` at Stage 4).
- **Taken from `phone-test-20270101-021831.json` (SHA-256 `de3bbed5…4a2060`, FAILED in `serve_command_ended`, preserved in the record — 32 steps, D to K, M to O, back button, dark mode):** `cloud_message_and_stop`, `cloud_review`, `stop_reply`, `search`, `summary`, `price`, `summary_text`, `signed_out_during_a_step`, `signed_in_again`, `approved_task`, `approved_on_phone`, `rejected_task`, `reject_without_fingerprint`, `laptop_first`, `laptop_first_on_phone`, `back_closes_the_stop_question`, `back_closes_the_task`, `back_button`, `dark_mode`, `coding_run`, `coding_progress`, `same_change`, `no_apply_on_phone`, `plan`, `plan_on_phone`, `flight_mode`, `proposal_once`, `lost_connection`, `stop_source`, `emergency_stop` (ended in 0.02 s in `021831`), `emergency_stop_confirmed`, `emergency_stop_reset`. **Known caveat (`not_known`):** in `021831` the owner was not sure which icon was meant, so it is not known whether those 32 steps ran in the installed app or in Chrome.
- **Taken from `phone-test-20261230-004143.json` (SHA-256 `ed3b3ead…4b9b7f`, Stage 5 PASSED — 2 steps, step L):** `applied`, `rolled_back` (`NOT RUN AGAIN`; apply/rollback program parts verified identical by digest).
- **Not run / not measured in `S6`:** `old_keys_after_removal` (`NOT MEASURED HERE`; simulated only), `second_device` (`NOT RUN`), `power_cut` (`NOT RUN`), `battery_day` (`NOT RUN`).

The test names below are in `tests/integration`.

## T01 to T17

| ID | Evidence | Real phone or simulated | Result |
| --- | --- | --- | --- |
| T01 Unlocked phone | Fingerprint for spend, code and approval: S5, S6-fail (reused in S6); revoke in 0.06 s (S6) and 0.17 s (S5). Idle limit: `test_real_idle_limit_and_the_end_of_the_period` | Real phone, except the idle limit | **PROVEN**; the idle limit **PROVEN ONLY SIMULATED** |
| T02 Copied cookie | `test_real_copied_cookie_missing_binding_and_replay`. In S2 to S6 the old keys were "not measured" | Simulated | **PROVEN ONLY SIMULATED** |
| T03 Extra device | `test_real_second_phone_is_refused`, `test_real_wrong_tailscale_user_is_refused_even_with_every_other_proof`. Device approval at Tailscale: `"yes, the owner looked"` in S6 | Device approval real (S6); extra device simulated | Device approval **PROVEN**; extra device **PROVEN ONLY SIMULATED**; second device **NOT RUN (accepted)** |
| T04 Ports | From the phone, 8000, 8444 and 11434 did not open: S2 (not repeated). 445, 139 and 49871 only by the delivered Tailscale rules: this phone, TCP 443, nothing else, S2 to S6 | Real phone; second device not run | **PROVEN** for the phone; second device **NOT RUN (accepted)** |
| T05 Local program | `test_real_owner_process_cannot_open_the_production_pipe`, `test_real_wrong_process_or_account_is_refused`, `test_real_wrong_tailscale_user_is_refused_even_with_every_other_proof` | No phone needed. Real Windows pipe, test gateway | **PROVEN** |
| T06 Payloads in texts | `test_real_chrome_stage3_and_stage4_offline_xss_and_a11y`, `test_no_private_data_in_allowed_fields`, `test_unsafe_changes_are_not_shown_and_not_shortened`. Storage on the joined page: `test_real_chrome_research_coding_and_workflow`, `test_real_chrome_starts_and_approves_a_task`, `test_real_chrome_can_install_the_page_and_stores_no_chat` | Simulated: real Chrome on the laptop | **PROVEN ONLY SIMULATED** |
| T07 Other website | Wrong origin refused with 403: S2 to S6. Missing CSRF value: `test_real_http_checks` and `test_real_copied_cookie_missing_binding_and_replay` | Origin through the real address, sent by the laptop; the rest simulated | **PROVEN** for the origin; CSRF **PROVEN ONLY SIMULATED** |
| T08 Repeated requests | One lost message (S4, not repeated) and one lost proposal (S5; S6-fail reused in S6) exist exactly once. Repeated, reordered, old: `test_real_copied_cookie_missing_binding_and_replay`, `test_repeat_and_stop_during_claimed_phone_task`, `test_real_stage4_chat_rules_streaming_and_20_forced_disconnects` | Real phone; the rest simulated | **PROVEN ONLY SIMULATED** as a whole |
| T09 Same moment | Laptop first, phone too late: S5 (second try) and S6-fail (reused in S6). `test_fifty_races_for_one_approval`, `test_fifty_races_for_one_coding_approval` | Real phone; the 50 races simulated | **PROVEN ONLY SIMULATED** for the races |
| T10 Other names | IP address refused with 400: S2 to S6. Other names and `localhost`: `test_real_http_checks` | Through the real address, sent by the laptop; the rest simulated | **PROVEN** for the IP address; the rest **PROVEN ONLY SIMULATED** |
| T11 Hostile gateway | `test_real_hostile_gateway_cannot_invent_anything`, `test_real_protocol_attack_closes_the_pipe_and_turns_off`, `test_real_core_refuses_when_the_gateway_would_allow` | No phone needed. The test asks for a test gateway | **PROVEN** |
| T12 100 failed sign-ins | `test_real_100_failed_sign_ins_never_touch_the_laptop_sign_in` | Simulated | **PROVEN ONLY SIMULATED** |
| T13 Funnel | Header refused with 400 by the installed gateway: S2 to S6. Funnel setting: `test_sim_every_unsafe_tailscale_setting_is_refused`. Funnel was never turned on, as planned | Header real; setting simulated | **PROVEN** for the header; the setting **PROVEN ONLY SIMULATED** |
| T14 Restart, lost laptop, disk | Windows restart on 2026-12-28, remote was off (not repeated): [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md#2-windows-restart-while-remote-is-on). Studio restart: S2 to S6. **Disk encryption: OFF on C: and D:** (Windows, read on 2026-12-30; owner accepted that risk on 2027-01-01). Lost laptop rehearsal: PARTLY DONE (found how to remove a device on the Tailscale page; other pages NOT CHECKED, accepted by owner on 2027-01-01) | Real laptop | Restart **PROVEN**; BitLocker **OFF (risk accepted; OPEN before real data)**; lost laptop **PARTLY DONE** (Tailscale checked; other pages **NOT CHECKED**, accepted) |
| T15 Order of Serve | Off (0.4 s), gateway ended (0.21 s), Serve command ended (0.14 s), core ended (0.12 s), time limit (0.22 s) in S6 (and S2–S5). Port taken, leftover setting, Serve that cannot be turned off: `test_real_program_that_takes_the_port_after_a_crash_is_reported`, `test_sim_leftover_background_setting_is_removed_at_start`, `test_real_publishing_that_cannot_be_disabled_keeps_the_port` | Real Serve and gateway; the last three simulated | **PROVEN** for the five ends; the last three **PROVEN ONLY SIMULATED**; power cut **NOT RUN (accepted)** |
| T16 Gateway account | The measurement in S2 to S6 with the real service account: no unexpected connection, digest `6252f5e2…9377` unchanged. DNS and file sharing are recorded, 23 lines in S2 and 24 since then (including S6) | Real Windows service, no phone needed | **PROVEN**. DNS and file sharing are possible, and accepted **for invented data only**: for real data **OPEN** |
| T17 Time and restart | Warnings at 30 and 5 minutes: S3 (not repeated). End on time: S2 to S6 (0.22 s in S6). Work goes on after the phone is gone: S5, S6. Expiry after sleep, no work that outlasts the period, stop refused after the end, phone work cancelled after a restart: `test_sim_period_ends_on_either_clock_and_never_grows`, `test_sim_work_that_could_outlast_the_period_is_refused`, `test_real_expiry_with_a_test_clock`, `test_a_restart_cancels_only_phone_work_that_had_not_begun` | Real phone for the first three; the rest simulated | **PROVEN** for the first three; the rest **PROVEN ONLY SIMULATED** |

## Open points of the acceptance checklist

| Point | Evidence | Real phone or simulated | Result |
| --- | --- | --- | --- |
| No public address; no Funnel | Serve is published only inside the Tailscale network, no port forwarding, Funnel refused: the check and the live test of S2 to S6 | Real | **PROVEN** |
| MFA and device approval on; only this laptop and this phone | Checked by the owner in S6 (`phone-test-20270101-085142.json`): two-step sign-in, device approval and only two machines all `"yes, the owner looked"` | Real | **PROVEN** |
| Only the paired phone, only TCP 443 | Delivered rules S2 to S6, closed ports S2. A second device was not run | Real phone; second device simulated | **PROVEN** for the phone; second device **NOT RUN (accepted)** |
| No Serve setting after off, expiry, crash or power loss | T15 (S6: 0.4, 0.21, 0.14, 0.12 and 0.22 s) | Real, without the power cut | **PROVEN** for off, expiry and crash; power cut **NOT RUN (accepted)** |
| Phone approvals: same details, once, expire, first decision wins | Same change on both, one action, laptop first: S5 and S6-fail (reused in S6). Approval that ran out, for tasks and coding: `test_sim_an_owner_who_reads_slowly_repeats_the_step` | Real phone; expiry simulated | **PROVEN**; expiry **PROVEN ONLY SIMULATED** |
| 20 disconnects, nothing twice | `test_real_stage4_chat_rules_streaming_and_20_forced_disconnects`; one message (S4, not repeated) and one proposal (S5; S6-fail reused in S6) on the real phone | 20 simulated, real phone for 1 message + 1 proposal | **PROVEN ONLY SIMULATED** |
| The phone stores no chat, approval or reply | T06, on the joined page and in the installed app | Simulated: real Chrome on the laptop | **PROVEN ONLY SIMULATED** |
| Remote failures cannot lock the owner out | `test_real_100_failed_sign_ins_never_touch_the_laptop_sign_in`, `test_real_laptop_message_works_while_remote_is_being_turned_on`, `test_real_a_database_failure_does_not_prevent_turning_off` | Simulated | **PROVEN ONLY SIMULATED** |
| T01–T17 | Table above | Mixed | **ACCEPTED WITH LIMITS** (invented data only; unperformed owner checks recorded `NOT RUN (accepted)`) |
| Rollback rehearsed | On 2027-01-01 on the final gateway: `Remove-RemoteGateway.ps1` removed the gateway, Codex digest stayed unchanged (`True`, `6252f5e2…9377`), an old chat opens in Studio, and **Settings**, **Remote access** says "Not installed" | Real laptop | **PROVEN** |

**Still open before real data is allowed (not accepted for real data):**

1. DNS and file sharing risks (`Dnscache` DNS and kernel SMB transport).
2. Real API keys with Stage 5 ([ADR-0011](../adr/0011-hardened-central-hybrid.md)).
3. The second device test (`NOT RUN`).
4. Disk encryption (BitLocker is off on C: and D:).
5. One real coding run (with Codex, started and approved on the phone).
6. One real search with a summary.
7. Two days of battery use (`NOT RUN`).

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

The run of 2027-01-01 (`phone-test-20270101-021831.json`) wrote "No" for two-step sign-in. The owner looked again later and in the short run
`phone-test-20270101-085142.json` all three answers were recorded as `"yes, the owner looked"`.

- [x] All three are "Yes". Date: 2027-01-01

### 2. The last phone test, about 30 minutes as a short run

[REMOTE_SETUP.md, step 8, the short run](REMOTE_SETUP.md#the-short-run-of-the-last-phone-test). Completed as a short run on 2027-01-01; accepted by the owner.

- [x] Passed (short run). File: `artifacts/p4-stage2/phone-test-20270101-085142.json` (SHA-256 `5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`)

### 3. Rollback rehearsal, 5 minutes, administrator window

Do it after step 2 and only after you have accepted its result, because it removes the gateway.

1. As administrator: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Remove-RemoteGateway.ps1`. It must **not** end with
   "STILL PRESENT" or "NOT PROVEN".
2. In a normal window in `D:\AI-Assistant`, read the Codex digest with the command in [P4_STAGE1.md](P4_STAGE1.md) (search for "Codex digest (read-only)").
   It must say `True` and `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`.
3. Start Studio and open an older chat. **Settings**, **Remote access** must say "Not installed".

The next phone test installs the gateway again by itself.

- [x] Passed (gateway removed, Codex digest unchanged: `True`, `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`; an old chat opens in Studio, and Remote access says "Not installed"). Date: 2027-01-01

### 4. Lost laptop, 5 minutes, without the laptop

A rehearsal: open each page on the phone and find the button, but **do not press it**.

1. <https://login.tailscale.com/admin/machines>: the laptop, **Remove**. It cuts the private network.
2. The pages for API keys at your AI providers and at Tavily: the button that deletes a key.
3. <https://myaccount.google.com/device-activity>: sign the laptop out.
4. <https://account.microsoft.com/devices>, if Windows uses a Microsoft account: the laptop is in the list.

The same for a lost **phone** is in [REMOTE_SETUP.md](REMOTE_SETUP.md#lost-or-stolen-phone).

- [ ] I found every button. Date:
- [x] PARTLY DONE: found how to remove a device on the Tailscale page; the other pages were NOT CHECKED, and I accept this. Date: 2027-01-01

### 5. Second device, 15 minutes, or accept it as not run

You accepted this for Stage 2. The final acceptance needs your answer again. It needs an extra phone or tablet of yours, and it must run on invented data. So
start the phone test a second time, answer its three questions about Tailscale, and do check 1 of [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md#1-second-device) from its point 1 on while the window shows step A. Then press Ctrl+C.

- [ ] Passed. Date:
- [x] NOT RUN, I accept this. Date: 2027-01-01

### 6. Power cut, 15 minutes, or accept it as not run

After a power cut nothing can clean up. The setting of Serve belongs to a running command and is not saved, so nothing is expected to stay.

Never do this while Windows encrypts the disk.

1. Save and close all other work. Start the phone test a second time and answer its three questions about Tailscale.
2. When the window shows step A, remote is on. Hold the power button until the laptop is off.
3. Start the laptop, sign in, and **before anything else** run in a normal window: `& 'C:\Program Files\Tailscale\tailscale.exe' serve status --json`. It must
   say `{}`.
4. Start the script again. It first finishes the old run and asks for the closed policy. When it begins a new test, press Ctrl+C.

- [ ] Passed. Date:
- [x] NOT RUN, I accept this. Date: 2027-01-01

### 7. Disk encryption, 5 minutes and a decision

On 2026-12-30 Windows says that **C: and D: are not encrypted**. Whoever has the laptop can read the chats, the database and the keys from the disk, without
your password. Remote access does not change this risk, but Stage 7 has to record it.

**Recommendation: turn it on.** Do it last: encrypting takes hours in the background, and the power must never be cut
meanwhile. Keep the charger connected until Windows says that it is on.

1. Save the recovery key **outside** the laptop when Windows asks, for example printed. Without it, your data can be lost.
2. Start menu, **Manage BitLocker**, **Turn on BitLocker** for C:, then for D:.
3. Read the Codex digest again as in step 3.

- [ ] It is on. Date:
- [x] It stays off, and I accept that risk. Date: 2027-01-01

**STAGE 7 AND PHASE 4: ACCEPTED (owner, 2027-01-01), WITH INVENTED DATA ONLY. REMOTE ACCESS STAYS OFF FOR REAL DATA. ORDINARY STUDIO STAYS AT STAGE 4.**
