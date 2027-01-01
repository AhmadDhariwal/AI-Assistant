# Remote access: setup and test

For the owner. Personal laptop and Android phone only. The company laptop never joins.

Remote access is **off** until you turn it on in Studio, and off again after 12 hours or a restart.

## The list, in this order

| Step | What | Where | Time |
| --- | --- | --- | --- |
| 1 | [Restart Windows and look at the network settings](#step-1-restart-and-look) | Normal window | 5 minutes |
| 2 | [Network fix](#step-2-network-fix) | **Administrator** window | 5 minutes |
| 3 | [Phone test of Stage 2](#step-3-phone-test-of-stage-2) | Normal window | 45 minutes, or about 30 as a [short run](#the-short-run) |
| 4 | [Manual checks](#step-4-manual-checks) | [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md) | 40 minutes, and 2 days for the battery |
| 5 | [Stage 3: read and Emergency Stop](#step-5-stage-3) | Normal window | 45 minutes |
| 6 | [Stage 4: chat](#step-6-stage-4) | Normal window | 45 minutes |
| 7 | [Stage 5: tasks, approvals, coding](P4_STAGE5.md#stage-5-is-accepted-2026-12-30) | Normal window | 40 minutes |
| 8 | [**The last phone test:** Stages 6 and 7, in the installed app](#step-8-the-last-phone-test) | Normal window | 50 to 60 minutes |

**Where you are (2027-01-01):** Phase 4 (Stages 0 to 7) is **ACCEPTED with invented data only** (`"Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."`). Step 8 passed as a short run (`phone-test-20270101-085142.json`, SHA-256 `5f9af9c3…42a5`; failed `phone-test-20270101-021831.json` stays in the record). Tailscale two-step sign-in, device approval and only two machines are all yes. Rollback passed (gateway removed, Codex digest unchanged `6252f5e2…9377`, an old chat opens in Studio, and Remote access says "Not installed"). Lost laptop rehearsal is `PARTLY DONE` (Tailscale page checked; other pages `NOT CHECKED` and accepted); second device and power cut are `NOT RUN` and accepted; BitLocker stays off and that risk is accepted. **Remote access stays OFF for real data, and your ordinary Studio stays at Stage 4.** Still open before real data is allowed: DNS and file sharing risks, real API keys with Stage 5, the second device test, disk encryption, one real coding run, one real search with a summary, and two days of battery use. See [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md). After a restart of Windows or Tailscale, do step 1 again before any future remote test.

Do not start a step before the one above it is finished. The two days of battery use in step 4 do not have to
wait: they can run during steps 5 and 6.

### Step 1: restart and look

Restart Windows and sign in. Then open a **normal** PowerShell window. This only reads:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1
```

It shows what step 2 will change and what could stop working. Read that part. The restart comes first, because
Tailscale makes its network adapter new at every start. So you see the settings as they are after a normal start.

### Step 2: network fix

This closes the WebDAV way out and makes the file sharing way out smaller, in case someone takes over the
gateway. Why, and what it does not do: [P4_STAGE2.md](P4_STAGE2.md#dns-file-sharing-and-webdav).

1. Open PowerShell **as administrator** (Start, type PowerShell, right-click, "Run as administrator"):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1 -Apply
   ```

2. Run the command of step 1 again in the normal window. WebClient must be `Disabled` and `off`, both firewall
   rules `present`, and both lines "Tailscale adapter" `off`.

To put everything back later, in the administrator window:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1 -Undo
```

**After every later restart of Windows or Tailscale, do step 1 again.** If the two lines "Tailscale adapter" say
`on`, do step 2 again. This is expected.

### Step 3: phone test of Stage 2

**Before you start**

1. Close Studio and every other program that works on this project, such as Codex. Save your work. **Connect the
   laptop to its charger and leave it open.** On battery, Windows goes to sleep after one hour without input, and
   that ends the test.
2. Have ready: the phone (charged, mobile data on, screen lock on), your Tailscale sign-in, and about
   45 minutes.
3. On the phone, turn off every other VPN app. **Android allows only one VPN. Another VPN app on the
   phone stops Tailscale.** This includes work, privacy and ad-blocking VPNs.

**Look first, if you want.** This shows every step and changes nothing:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1 -DryRun
```

#### The short run

This is the record of Stage 2:
the 10-minute stream and the screen lock passed on 2026-12-27. They did not have to be repeated within 7 days:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1 -Continue
```

- It takes **only** these two steps from the earlier result, and names that file and its SHA-256. Everything else
  runs again: the read-only check, the gateway measurements, pairing, sign-in, the closed ports, the removal,
  "Laptop offline" and the end on the laptop.
- It first proves that the gateway, the phone page, the remote code and the form of the network policy are the same as
  in that run. If it cannot prove this, it says why and runs all steps. You do not have to do anything then.
- Do not change or delete the files in `artifacts\p4-stage2`.

#### The test, in one run

The steps are the same with and without `-Continue`.

1. Open a **normal** PowerShell window, not as administrator:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

   It first says which stage it tests. The code decides this, not the command.
2. Windows asks once for administrator rights. Choose **Yes**. A second window updates the gateway for a
   few minutes and then closes.
3. The script asks for the phone. On the phone, install **Tailscale** from the Play Store and sign in with
   the same account as on the laptop.
4. On the laptop, open <https://login.tailscale.com/admin/machines> and approve the phone. Read its address
   there. It starts with `100.`
5. Type that address in the script. This is the only value you type.
6. Open <https://login.tailscale.com/admin/acls/file>. Delete all the text, paste, and press **Save**. The
   script has already copied the right text. It goes on by itself when the policy has arrived.
7. Follow the steps in the window, from A to the last one. They take about 25 minutes, or 10 in the short run. Without
   `-Continue`, one stream runs for 10 minutes on mobile data. See [The questions](#the-questions) below.
8. At the end the script copies the closed policy. Paste and save it on the same page. The text must be
   exactly:

   ```json
   {"acls": []}
   ```

   **Never save `{}` or an empty page. Tailscale then allows everything.**
9. Read the result in the window. `PASSED, OWNER DECISIONS NEEDED` is the expected good result: it lists the
   open decisions about DNS, file sharing and WebDAV. The result file is in `artifacts\p4-stage2`, for every stage.

#### The questions

- **You answer with a number and Enter.** Each question says what to do, how long to wait, and what a good result is.
- **"Not sure" is always allowed.** It shows the step again and never ends the test.
- **A wrong key can be corrected once.** Before a bad answer ends the test, the script asks whether it is right.
- **"Laptop offline" during steps E, G and H:** press **Try again** on the phone, and then go on with the step.
- If the test ends because of your answer, write in a few words what the phone shows. This is saved in the result.

**Step F, the closed ports.** You open three addresses, each in a **new tab**, with `http://` at the start and the number
at the end, for example `http://studio.tail7a1eab.ts.net:8000`. Do not tap the Studio page that Chrome offers while
you type. Wait up to 60 seconds. **A blank page, endless loading or an error is GOOD.** Tailscale throws blocked
requests away without an answer, so Chrome can load for a long time. The laptop measures the ports itself at the same
time: which programs listen, port forwarding, the network policy, and any connection from the phone. If a page does open,
the script asks for the address in the address bar. The normal Studio page without the number proves nothing, and the
step comes again. A page at the address **with** the number ends the test.

**Step H, the removed phone.** There are two questions, because the phone shows two texts:

1. Directly after the removal: "The session has ended. Sign in again."
2. Press **Sign in with passkey** and wait for the answer. Press Enter on the laptop only after that. Now it says "The
   laptop has removed this phone. Pair it again from the laptop."

### Step 4: manual checks

Do the checks in [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md): second device, Windows restart, power cut
(optional) and battery. Every command is there.

### Step 5: Stage 3

Chats, tasks and status can be read on the phone, and Emergency Stop works from it.

1. **Stage 3 is already turned on in the code** (2026-12-28,
   [what was changed](P4_INTEGRATION.md#stage-3-is-turned-on-2026-12-28)). It does nothing while remote is
   off. **Do not turn remote on in your own Studio, before or after this test:** the phone would show your real chats, and
   only invented data is allowed now. The test uses its own empty Studio. Prepare the laptop and the phone as in [step 3](#step-3-phone-test-of-stage-2), "Before you start". On the phone,
   the old pairing does not matter: the test pairs the phone again.
2. **Check the laptop's network.** It needs an IPv6 route, or the administrator step fails with
   `2001:db8::1 port 443 = error 10051`. This stopped eight Stage 2 runs. Without a route, the script cannot prove that the
   gateway's IPv6 connections are blocked. In a normal PowerShell window (reads only):

   ```powershell
   Get-NetRoute -DestinationPrefix '::/0' -ErrorAction SilentlyContinue
   ```

   At least one line must appear. If nothing appears, use another network, for example the phone's own hotspot over mobile
   data, and check again. Then stay on that network until the test has ended.
3. **Check the network fix** as in [step 1](#step-1-restart-and-look). Both lines "Tailscale adapter" must say `off`. If they
   say `on`, do [step 2](#step-2-network-fix) again.
4. The phone page is already built. Build it again only if the script says that the page is older than its source:

   ```powershell
   npm --prefix D:\AI-Assistant\frontend run build
   ```

5. Run the same script as in step 3, **without** `-Continue`: Stage 3 has no short run. It installs the changed
   gateway and says "This is the phone test of Stage 3":

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

   On the phone you read invented chats, press Emergency Stop three times (once without being signed in), see the
   time warning, and open the page while remote is off.

   **Passed and accepted on 2026-12-28.** Do not repeat it. Details: [P4_STAGE3.md](P4_STAGE3.md).

### Step 6: Stage 4

**Passed and accepted on 2026-12-29.** Do not repeat it. Details: [P4_INTEGRATION.md](P4_INTEGRATION.md#stage-4-is-accepted-2026-12-29).

Writing chats on the phone, and cloud messages with your fingerprint. Before it, check the network (point 2 of step 5) and
the network fix (point 3 of step 5) again.

1. First you accept Stage 3. Then Stage 4 is turned on with a small code change
   ([which one](P4_INTEGRATION.md#how-stage-3-and-stage-4-are-turned-on)). Then build:

   ```powershell
   npm --prefix D:\AI-Assistant\frontend run build
   ```

2. The same test. It now says "This is the phone test of Stage 4":

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

   It installs the changed gateway, so Windows asks for administrator rights once. Pair the phone again. Then:

   - send one cloud message with your fingerprint, after reading the model and the price limit,
   - make a new chat, rename it, watch a reply grow, and stop another one with **Stop reply** (not with Emergency Stop),
   - turn flight mode on directly after **Send**, and see that the message is there exactly once,
   - see that the phone is signed out when the laptop removes it.

   The cloud provider in this test is **simulated**. Nothing is sent to a provider and nothing is paid.
3. **A real cloud message is not part of this test.** It costs money and needs your separate approval.

### Step 8: the last phone test

**Passed as a short run and accepted on 2027-01-01** (`artifacts/p4-stage2/phone-test-20270101-085142.json`, SHA-256 `5f9af9c3…42a5`). Do not repeat it. Details and final acceptance record: [P4_STAGE6.md](P4_STAGE6.md#the-accepted-short-run-2027-01-01) and [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md).

It is the Stage 5 test once more, but in the installed app, on the final program of Phase 4.

1. Check the network (point 2 of step 5) and the network fix (point 3 of step 5).
2. Have at hand: the phone with Chrome and Tailscale, mobile data, and the browser in which you are signed in to Tailscale.
3. In a **normal** PowerShell window:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

   The gateway changed, so Windows asks for administrator rights once.
4. Follow the window. What is new, compared with your last test:

   | When | What | Time |
   | --- | --- | --- |
   | Before step A | Three looks on the Tailscale website: two-step sign-in, device approval, machines | 2 minutes |
   | Step A | Install the page as an app in Chrome, look at the icon, open it | 3 minutes |
   | After step J | Back button with the Emergency Stop question and in an open task; dark mode | 4 minutes |
   | Last step | Open the app while remote is off, then remove the app | 2 minutes |

   Step L (apply and roll back on the laptop) is left out, because it passed and its program parts are the same.
5. **If Chrome makes only a shortcut:** choose that answer. It is no defect of Studio, and the test goes on in Chrome.

#### Which icon is meant?

**The icon is "Studio" on the home screen or in the list of all apps, between your other apps.** The small picture that Chrome
shows next to the address or in its list of tabs is not meant.

- In Chrome there is always an address bar, also after you scanned the QR code. **This is normal.**
- The test asks about the address bar only after you have opened Studio from its icon.

#### The short run of the last phone test

The run of 2027-01-01 failed only in the part of the laptop. Its steps D to O do not have to be repeated **until 2027-01-08, 02:21**
(Pakistan time):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1 -Continue
```

- **You do:** on the laptop, answer the three questions about Tailscale. Then on the phone: install the app, look at the icon, pair, sign in inside the app, watch one
  run while the laptop removes the phone, "Laptop offline", remove the app. This takes about 15 minutes, plus the start of the script.
- The script first proves that the gateway, the phone page and the program are the same as in that run. If it cannot, it says why, and
  **all** steps run. Then plan 45 minutes.
- Do not change or delete `artifacts\p4-stage2\phone-test-20270101-021831.json`. The script only reads it.
- Do not build the phone page again before the test, and change nothing in `src` or `frontend`.

What was used again and why: [P4_STAGE6.md](P4_STAGE6.md#the-run-of-2027-01-01-and-the-short-run).

The completed short run and recorded Stage 7 owner decisions are in [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md#your-steps).

## If the phone test stops

**If something goes wrong:** you do not have to do anything special. After an error, Ctrl+C or a closed
window, the script turns remote off, confirms that Tailscale Serve is empty and turns Shields Up on. Then
it asks for the closed policy. After a power cut, start the script again. It first finishes the old run.

**If the closed policy was not confirmed:** paste `{"acls": []}` on the policy page, save it, and start the script
again. It checks this first and starts no new test before. Connect Tailscale only if the script says that this is
safe now. If it says `DANGER`, leave Tailscale off.

**If it says `FAILED` and names a report:** that part did not finish or did not pass. Start the script again. If it
happens twice, report the result file.

**If it says that the phone page is older than its source:** build it again with
`npm --prefix D:\AI-Assistant\frontend run build`, then start the script again.

**If it says that the Codex attestation changed:** choose Yes for administrator rights. The script removes
the gateway and Tailscale. Do not use Codex until this was checked.

## Pair a phone later

**Not yet.** Remote access stays OFF for real data (owner decision, 2027-01-01), and the gateway was removed in the rollback check. Do not install the gateway for your own Studio or turn remote access on for real data until the open points in [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md) are resolved (DNS and file sharing risks, real API keys with Stage 5, second device test, disk encryption, one real coding run, one real search with a summary, and two days of battery use). Your own Studio stays at Stage 4.

**After that, pair the phone again after every phone test.** The test uses its own empty Studio with invented chats, and the
phone keeps only one pairing. If your own Studio still shows the phone, press **Remove phone** first.

1. In Studio on the laptop: **Settings**, **Remote access**, **Turn on for 12 hours**, then **Pair a phone**.
2. Scan the code with the phone's camera and open it in Chrome. The code works for 60 seconds.
3. Press **Create passkey** and use your fingerprint, face or screen lock.
4. Compare the two numbers. Confirm on the laptop only if they are the same.
5. On the phone, press **Sign in with passkey**.

The address is always `https://studio.tail7a1eab.ts.net`. Do not rename the laptop in Tailscale. The
passkey belongs to that name.

## Lost or stolen phone

Do these at once, in this order:

1. On the laptop: Studio, **Settings**, **Remote access**, **Turn off**, then **Remove phone**.
2. Open <https://login.tailscale.com/admin/machines> from any computer and remove the phone.
3. Paste `{"acls": []}` at <https://login.tailscale.com/admin/acls/file> and save.
4. Sign the phone out of your Google account at <https://myaccount.google.com/device-activity>. The passkey
   can be stored there.
5. Lock or erase the phone at <https://www.google.com/android/find>.

If you are away from the laptop, start with step 2. It cuts the connection.

If you think that someone took over the gateway, also remove the phone in Studio and pair it again after the
gateway was installed again.

## If the phone does not connect

| What you see | What to do |
| --- | --- |
| The page does not load | Turn Tailscale on. Check for another VPN app. Check that remote is on in Studio. |
| "Laptop offline" | The laptop sleeps, is off, or remote has ended. Turn it on at the laptop, then press **Try again**. |
| "This phone is not paired" | Pair it again. This also happens after you clear Chrome's site data. |
| Studio says remote is unavailable | Read the reason in Studio. It names the setting that has to change. |
