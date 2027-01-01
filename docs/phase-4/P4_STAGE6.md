# Phase 4 Stage 6 — Installable phone app

**Status (2027-01-01): ACCEPTED by the owner, with invented data only.** The short run of the last phone test passed
(`phone-test-20270101-085142.json`, SHA-256 `5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`):
[results](#the-accepted-short-run-2027-01-01). The earlier failed run (`phone-test-20270101-021831.json`) stays in the record.
The owner merged branch `feature/P4-stage6` into `feature/P4` as `e3d02de`. What the join changed: [Joined with Stage 5](#joined-with-stage-5-2026-12-30).
`ENABLED_STAGE`, permissions, sign-in, dependencies and the policy of port 8000 are unchanged. Remote access stays OFF for real data, and the ordinary Studio stays at Stage 4.
Notifications, phone voice, sending while offline, saved chats and background sync are not part of it.

Owner decision (2027-01-01, verbatim):

> "Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."

## What you get

Chrome can install the phone page as the app "Studio". It opens in its own window without the address bar.
It is the same page with the same rules: the same pairing, its own sign-in, and nothing but the page's own files saved.

## Your decision: may Chrome send this to Google?

**Decided: yes.** On 2026-12-28 the owner allowed that Chrome sends the data of the app installation to Google, as described here.

**What Chrome on Android sends.** To install a web app, Chrome asks a Google server (`webapk.googleapis.com`) to
build a small Android app, a WebAPK. The request holds:

- the address of the manifest, so also our private address `studio.….ts.net`;
- the content of the manifest: name, short name, start address, scope, colors, display mode;
- the icons: their addresses, hashes and the pictures;
- Chrome's package name and version, the Android version and the processor type.

Chrome sends it without cookies, and Chrome has no setting that turns it off. As with every request, Google also sees the
phone's internet address. The request has no field for page content, chats, the pairing or the passkey. The same data goes
out again when the name, the colors or the icons change: Chrome compares them at most once a day, when the app is opened.
The finished app is installed through Google Play, so Google can connect it with the phone.

**Does it work when the address is reachable only through Tailscale?** Probably yes, but no official page promises it.
Chrome on the phone reads the manifest and the icons itself, through Tailscale, and puts them into the request. So the
Google server does not have to open our address. If Google refuses, Chrome adds a normal shortcut instead of the app.
Only the real phone can show which of the two happens (phone check 1).

**Recommendation: allow it.** The only private detail is the address. It is already public in the certificate logs, which
[ADR-0017](../adr/0017-phase4-remote-access.md) accepts, and it cannot be opened without your Tailscale network.
**If you do not want it:** do not choose "Install". The page in the browser can do the same.

Sources, read 2026-12-28:
[list of the sent data and the switch-off note, `webapk_installer.cc`](https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/android/webapk/webapk_installer.cc),
[every field, `webapk.proto`](https://chromium.googlesource.com/chromium/src/+/main/components/webapk/webapk.proto),
[icons inside the request, `webapk_proto_builder.cc`](https://chromium.googlesource.com/chromium/src/+/main/components/webapps/browser/android/webapk/webapk_proto_builder.cc),
[shortcut after a failure, `webapk_install_service.cc`](https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/android/webapk/webapk_install_service.cc),
[how WebAPKs work, Chromium](https://chromium.googlesource.com/chromium/src/+/main/components/webapps/docs/android_architecture.md),
[WebAPKs on Android, web.dev](https://web.dev/articles/webapks),
[daily check, Chrome for Developers](https://developer.chrome.com/blog/webapk-update-frequency).
The Chrome Privacy Whitepaper does not mention WebAPK. The answer about Tailscale is a conclusion from the source code.

## Joined with Stage 5 (2026-12-30)

`phone.component.ts` holds both sides: the Android back button of Stage 6 and the pages of Stage 5.

**Back closes one thing at a time, and never sends or decides anything.** The order:

1. the question of Emergency Stop,
2. an open research review, an open plan before its start, or the change of a plan,
3. the review of a cloud message, or the renaming of a chat,
4. the open chat, task with its approval, coding task or plan,
5. in a list, Back leaves the app.

- **Closed means closed.** If Back closes a review while its fingerprint is asked, while the request still waits behind another one, or while the page is
  loading, nothing more is sent, and a late answer does not open the closed page again. The page says "Closed. Nothing more was sent."
- What the phone had already sent stays sent. Back does not take it back, and does not stop running work.
- Chrome allows a page to catch Back only after a tap. After two presses without a tap in between, Back can leave the app. Nothing is lost then either.

**T06 again on the joined page:** after a search, a summary, a coding run, a plan, a task with its approval and the sign-out, only the page's own files are
stored on the phone. Nothing is in the databases or in the storage of the page, except the session while signed in, and its device key.

**Installation, update and removal** ran again in real Chrome with the real gateway code, on the joined page.

| Test | What |
| --- | --- |
| [phone-stage5.spec.ts](../../frontend/src/phone/phone-stage5.spec.ts), "The Android back button with the Stage 5 pages" | The order, no request after Back, late answers |
| [test_remote_stage5_browser.py](../../tests/integration/test_remote_stage5_browser.py) | Back in a real Chrome in each open page, with the count of what was sent; T06 |
| [test_remote_stage6.py](../../tests/integration/test_remote_stage6.py) | Manifest, icons, installation, update, removal; T06 |

The start of the phone page is now 252.75 kB. The build warns at 250 kB and would fail at 300 kB. This is only a note.

## The last phone test

One run for Stages 6 and 7. How to start it: [REMOTE_SETUP.md, step 8](REMOTE_SETUP.md#step-8-the-last-phone-test). Times marked * are estimates; the
part from the start of remote access to the end took 33 minutes on 2026-12-30.

| Part | What | Time |
| --- | --- | --- |
| Script | Check, gateway (one administrator question), policy | 10 to 15 minutes * |
| Start | Three looks at Tailscale | 2 minutes * |
| A | Mobile data. Open the page in Chrome, install the app, look at the icon, open it: own window, no address bar | 3 minutes * |
| B, C | Pair, and sign in inside the app | 2 minutes * |
| D to J | Messages, search, summary, sign-out, tasks, "laptop first" | 15 minutes * |
| Extra 1 | Back with the Emergency Stop question open, and in an open task | 2 minutes * |
| Extra 2 | Dark mode, also sideways | 1 to 2 minutes * |
| K, M, N | Coding, plan, lost connection | 9 minutes * |
| L | **Left out**, see below | 0 |
| O, P, Q | Emergency Stop, removal of the phone | 5 minutes * |
| Last | Remote off: the app shows "Laptop offline". Then remove the app | 2 minutes * |
| Script | Ends by force, restart of Studio, time limit, everything closed | 3 to 5 minutes * |

- **Only a shortcut?** Then Google did not build the app. That is no defect of Studio. The test writes it down and goes on in Chrome.
- **"Not sure" is always allowed** and repeats the step.
- **A defect of the icon, the back button or dark mode** does not end the test at once. The other steps still run, and the result is FAILED at the end. So
  one run shows all defects. If Back stops, sends or decides something, the test ends right after these two questions.
- **Step L (apply and roll back on the laptop) is left out.** It passed on 2026-12-30, and its program parts are the same as in `8640d79`:
  the folders `coding`, `domain`, `storage` and `tools` of `src/ai_assistant`, the Studio window (`frontend/src/app`), and the four functions for apply and rollback in `services.py` and `app.py`. The script
  compares them itself before it leaves the step out. If anything differs, the step runs. No other step is left out, because the phone page and the
  gateway changed.

### The run of 2027-01-01, and the short run

Result: `phone-test-20270101-021831.json`, **FAILED** (SHA-256 `de3bbed5c1bf27dd54c2fbb38777947f96692bf78d2130f8ee72e769fd4a2060`). It stays as it is.

- **Why it failed:** `serve_command_ended: Serve was gone only after 2.27 seconds`, and the limit is 2.0. The steps `core_ended`, `off_after_restart` and
  `time_limit` did not run.
- **Not reliable:** `installed_app`, `icon`, `off_on_phone` and `app_removed`. The owner was not sure which icon was meant.
- **Wrong:** `tailscale_two_step_sign_in` says "No". The owner looked again later: it is **on**.

**The measurement.** The clock started before PowerShell was started, and PowerShell first searches for the program. On this laptop that
takes 0.45 to 0.93 seconds when nothing else runs. In the five earlier results, this step was 0.5 to 1.2 seconds slower than "gateway stopped".
How long the removal itself took on 2027-01-01 is not known. Only the next run shows it.

| Step | Mistake | Now |
| --- | --- | --- |
| Serve command ended | Start of PowerShell and its search counted | The clock starts directly before `Stop-Process`. PowerShell and Python read the same counter of Windows. If this moment is not known, the step fails |
| Gateway stopped | Start of `sc.exe` counted, a small part | The test asks Windows itself, without another program |
| Core ended, time limit | No | Unchanged |

The limit is still 2.0 seconds. The result has all times under `seconds_measured`, also when a step fails. The time of PowerShell is
`powershell_before_stop_process`. What still counts although it is not part of the removal: the end of PowerShell, the question to Tailscale, and the wait until
Windows says that the gateway service has stopped. All three can only make a result worse, never better.

**The short run** (owner, 2027-01-01: the passed phone steps of this one result may be used again, because the failure was in the laptop part).
Command: [REMOTE_SETUP.md](REMOTE_SETUP.md#the-short-run-of-the-last-phone-test).

| | Steps |
| --- | --- |
| **Used again** | D to K, M to O, the back button and dark mode |
| **Left out as before** | L, from `phone-test-20261230-004143.json`, with its own proof |
| **Always repeated** | Read-only check, gateway measurement, Stage 1 checks, policy, Shields Up; HTTPS address and forged requests; three questions about Tailscale; installing the app, icon, pairing, sign-in; the 20 operations that only the laptop may do; removal of the phone during a run (P, Q); "Laptop offline"; removing the app; the whole laptop part; the proofs that nothing is left |

It is possible only if all of this is proven, at the start and again directly before the live test:

- exactly this file with this SHA-256, at most 7 days old, from this laptop and this Windows account;
- the same manifest of the installed gateway, phone page, `remote`, `gateway` and form of the policy, and also the same whole `src/ai_assistant`,
  because coding, plans and tasks are outside of `remote`;
- step L can still be left out.

Otherwise all steps run. The new result names the file, its SHA-256 and each step under `earlier_run`, and each such step says `TAKEN FROM`.

**What the short run cannot show:** whether the back button, dark mode and steps D to O were done in the installed app or in Chrome on 2027-01-01, because
`installed_app` of that run is not reliable. The new result says this too, under `not_known`.

### The accepted short run (2027-01-01)

Result: `artifacts/p4-stage2/phone-test-20270101-085142.json`, **`PASSED, OWNER DECISIONS NEEDED`**, SHA-256
`5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`, commit `cd0a0f86ff9c42c2ff397b2537bbc26ceb12f685` (clean `git_status`). Accepted by the owner on 2027-01-01 with invented data only.

- **Ran fresh and passed:** read-only check, gateway probe, Stage 1 lifecycle checks, Tailscale policy (only this phone, only TCP 443), Shields Up, valid HTTPS certificate, forged requests refused (`400`, `400`, `403`), Tailscale three checks (two-step sign-in, device approval, only two machines — all yes), installed app (own window without address bar), icon, pairing, sign-in over Tailscale relay, 20 `LAPTOP_ONLY` operations refused, phone removal during a run (`revoked` 0.06 s, laptop run continued, 66 operations refused: 20 `LAPTOP_ONLY` + 46 `UNAUTHORIZED`), "Laptop offline" after remote off, app removed, `off_after_restart`, closing checks, Codex digest unchanged (`6252f5e2…9377`), real databases unchanged (`ok`), `production()` at Stage 4.
- **Measured times:** `revoked` **0.06 s**; `turned_off` **0.4 s**; `gateway_stopped` **0.21 s**; `powershell_before_stop_process` **0.58 s**; `serve_command_ended` **0.14 s**; `core_ended` **0.12 s**; `time_limit` **0.22 s**.
- **Taken from `phone-test-20270101-021831.json` (SHA-256 `de3bbed5…4a2060`, FAILED in `serve_command_ended`, preserved in the record — 32 steps):** `cloud_message_and_stop`, `cloud_review`, `stop_reply`, `search`, `summary`, `price`, `summary_text`, `signed_out_during_a_step`, `signed_in_again`, `approved_task`, `approved_on_phone`, `rejected_task`, `reject_without_fingerprint`, `laptop_first`, `laptop_first_on_phone`, `back_closes_the_stop_question`, `back_closes_the_task`, `back_button`, `dark_mode`, `coding_run`, `coding_progress`, `same_change`, `no_apply_on_phone`, `plan`, `plan_on_phone`, `flight_mode`, `proposal_once`, `lost_connection`, `stop_source`, `emergency_stop`, `emergency_stop_confirmed`, `emergency_stop_reset`. (`not_known`: it is not known whether these 32 steps ran in the installed app or in Chrome.)
- **Taken from `phone-test-20261230-004143.json` (SHA-256 `ed3b3ead…4b9b7f` — 2 steps, step L):** `applied`, `rolled_back` (`NOT RUN AGAIN`).
- **Not run / not measured:** `old_keys_after_removal` (`NOT MEASURED HERE`), `second_device` (`NOT RUN`), `power_cut` (`NOT RUN`), `battery_day` (`NOT RUN`).

## What was built

| File | Change |
| --- | --- |
| `frontend/src/phone/manifest.webmanifest` | New. `id`, `start_url` and `scope` are `/`, `standalone`, "Studio phone" / "Studio", the light page color. Nothing else |
| `frontend/src/phone/icon-192.png`, `icon-512.png`, `icon-maskable-512.png` | New. Drawn from `favicon.svg` with Chrome. In the maskable one the drawing is smaller and inside the safe circle |
| `frontend/src/phone/index.html` | Link to the manifest, dark theme, color of the status bar |
| `frontend/angular.json` | The phone build copies the four new files |
| `src/ai_assistant/gateway/server.py` | Exactly these four names, two media types, `manifest-src 'self'` |
| `frontend/src/phone/sw.js` | Fix for mixed versions |
| `frontend/src/phone/phone.component.ts` | Fix for the Android back button |
| `frontend/src/phone/phone-stage3-4.spec.ts` | Test of the back button |
| `tests/integration/test_remote_stage6.py` | New. 12 tests, 4 of them in real Chrome |
| `tests/integration/test_remote_setup.py` | The prepared gateway and its file list hold the whole page |
| `tests/integration/test_remote_browser.py` | Test helpers can hold a request back and pass extra switches to Chrome |

The build script did not need a change: it takes every file of the page. The list of saved shell files also follows by itself.

### Defects that a test showed, and their fixes

1. **Two versions were mixed during an update.** The old worker gave the saved manifest and icon to the new page. My first
   fix allowed the reverse: an old saved page with new icons. Now a page gets its manifest and icons from where it came from
   itself, the laptop or the saved shell. Scripts and styles were never mixed, because their names change with their content.
2. **The page was never dark.** It said that it supports dark, but always used the light colors. The earlier "dark" checks
   therefore tested the light page twice. Now it follows the phone, and the contrast check passes in real dark.
3. **Back left the app from an open chat.** Now Back closes the Emergency Stop question first, then the open chat, task,
   coding task or flow, exactly as the button on the page does. In a list, Back leaves the app. It uses
   [CloseWatcher](https://developer.mozilla.org/en-US/docs/Web/API/CloseWatcher); a browser without it behaves as before.

Checked and not changed: the notch and the navigation bar (the page does not ask for the area behind them, so Chrome keeps it
out), 360 px width, and a small window as with an open keyboard.

## Test results before the join (2026-12-28)

This is the record of the branch. The results of the joined program are in [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md#tests-of-the-final-program).

All on this laptop, 2026-12-28. No paid request, no real phone, no administrator step.

| Check | Result |
| --- | --- |
| Stage 6 tests, final code, with the real installation | **12 passed**, 0 failed |
| Angular, all tests, final code | **200 passed**, 0 failed (48 files) |
| Type check, Ruff (`src tests scripts`), mypy (157 files), both builds, final code | Passed. Phone page 219.10 kB, limit 250 kB. The Studio build has its old warning about the size of the styles |
| Gateway, remote page, setup and build tests, phone test script, two other browser files; one after another, final code | **119 passed, 2 failed**. Both failures are in `test_ui01_browser.py`, see below |
| Full Python run, one run in three parallel parts | **2130 passed, 55 failed, 31 skipped** |

After the full run, two small things from the review changed: one condition of the back button, and the cleanup of the
install test. The tests that they can affect ran again on the final code (rows 1 to 4). The full run was not repeated.

**The 55 failures of the full run:**

- **49 need tools that are not in this folder (NOT RUN in effect).** `vendor/` is missing here: 44 in
  `test_coding_approval_reads_c1.py` and 1 each in `test_codex_p304b.py`, `test_hybrid_os_boundary.py`,
  `test_native_sapi_host.py` and `test_policy_verifier_executable.py`. `test_voice_conversation.py` (1) misses `comtypes`.
- **5 were timeouts under load** (three parts at once). They passed when they ran one after another: 2 in
  `test_remote_integration_browser.py`, 2 in `test_local_ollama_chat.py`, 1 in `test_ui_retrieval_research.py`.
- **1 is an old problem of the Studio page on the laptop:** `test_sidebar_and_chat_deletion` in `test_ui01_browser.py`. It
  also fails on the untouched `9500d45`, 3 of 3 times. The other test of that file failed once with a timeout and passed in the
  full run and when the file ran alone.

**The 31 skipped tests:** 12 in `test_coding_workflow_p304c.py` and 7 in `test_codex_p304b.py` (Codex and build tools missing), 5 need the right to
create symbolic links, 2 need the SAPI host, 1 the direct worker, 1 Tailscale on the search path, 1 a commit that is not here, 1 skips
itself because of a time limit, and 1 is the installation test, which has its own switch (`STAGE6_INSTALL=1`) and passed separately.

What the Chrome tests show, with the real gateway code:

- Manifest and icons load without a policy error, and Chrome reports no installability error.
- The saved files are exactly the page's own files. There is no answer from `/v1/`, and no chat title, question, answer or
  draft in the cache, in the databases or in the storage, neither during use nor after sign-out (T06).
- Unknown names, other endings, `..` paths and added files are refused. A file changed after the start is not served, and
  setup refuses changed files.
- The app was really installed, opened in its own window, updated and removed. Afterwards the Start menu, the desktop and the
  list of installed programs were as before.

**Review:** a fresh reviewer read the changes twice. No High finding. Two Medium findings (the reverse version mix, and
possible leftovers of the install test) and the useful Low findings are fixed; the rest is under "Known limits".

## Real-phone checks (2027-01-01)

Results from `phone-test-20270101-085142.json` (short run, accepted 2027-01-01) and the steps it reused from `phone-test-20270101-021831.json` and `phone-test-20261230-004143.json`. Check 10 was **NOT RUN** (needs a later gateway update).

| # | Check | Expected | Result |
| --- | --- | --- | --- |
| 1 | Chrome menu, "Install app" (or "Add to home screen", then "Install") | The app "Studio" is in the app list. If there is only a shortcut that opens in a tab, Google refused the address: tell me | **Passed** (`085142`, installed app, own window without address bar) |
| 2 | Look at the icon | Robot on blue, nothing cut off | **Passed** (`085142`) |
| 3 | Open the app | Own window, no address bar. "Sign in", not "This phone is not paired" | **Passed** (`085142`) |
| 4 | Look at the top and the bottom, upright and sideways | Nothing under the notch, the clock or the navigation bar | Taken from `021831` (`dark_mode` sideways; `not_known` whether in app or Chrome) |
| 5 | Switch Android to dark and back | Page and status bar follow | Taken from `021831` (`not_known` whether in app or Chrome) |
| 6 | Tap a text field, if there is one in the enabled stage | Field and button can be reached above the keyboard | Exercised during chat/task steps in `021831` (`not_known` whether in app or Chrome) |
| 7 | Back in an open chat, then in the list; Back with the Emergency Stop question open | Closes the chat, then leaves the app; closes only the question | Taken from `021831` (`not_known` whether in app or Chrome) |
| 8 | Turn remote access off, open the app | "Laptop offline" | **Passed** (`085142`) |
| 9 | Scan a pairing code while the app is installed | The code is accepted, in the app or in Chrome | **Passed** (`085142`, pairing and sign-in inside the app) |
| 10 | After a later gateway update, open the app twice | New version. A new name or icon can take a day or more | **NOT RUN** (needs a later gateway update) |
| 11 | Remove the app | The page in Chrome still works. **The phone stays paired:** remove it on the laptop if you want that | **Passed** (`085142`, app removed after phone removal and remote off) |
| 12 | The phone checks of Stages 3 to 5 again, in the app | The plan asks for this. The tested program has changed, so the Stage 3 evidence does not cover this build | P and Q passed fresh in `085142`; D to K and M to O taken from `021831` (`not_known` whether in app or Chrome); L taken from `004143` |

## Known limits

- Chrome ends an idle worker after a while. If a saved old page is still open then, and Chrome asks for the manifest or an icon
  again, it can get the new one until the page is opened again. This affects only name, color or icon, never the program.
- If the gateway is replaced within the second in which the phone saves a new version, and only icons or the manifest differ,
  the saved copy can hold new ones next to the old page. The next opening repairs it. This was so before.
- The desktop install test checks that the app opens the new version. It does not check that Windows shows the new name.

## How to take it back

1. Before it is committed: remove the new files (manifest, three icons, `test_remote_stage6.py`, this report) and restore the others from `9500d45`. After it is joined: revert that one change.
2. **Build the page again first** (`npm run build` in `frontend`). The old gateway refuses a page folder that still has the new
   files, and the build script then stops with "Unexpected file in the phone page."
3. Prepare and install the gateway again, as in [REMOTE_SETUP.md](REMOTE_SETUP.md).
4. Remove the app from the phone. The page in the browser keeps working, and the pairing stays.

## Result

**STAGE 6: ACCEPTED (owner, 2027-01-01), WITH INVENTED DATA ONLY. REMOTE ACCESS STAYS OFF FOR REAL DATA. ORDINARY STUDIO STAYS AT STAGE 4.**
