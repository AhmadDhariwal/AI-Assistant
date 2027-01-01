# Phase 4 Stage 2: manual checks

For the owner. These are the checks that no script can do. Do them **after** the phone test of Stage 2 has passed.
They are step 4 of [REMOTE_SETUP.md](REMOTE_SETUP.md). Mark one box for each check.

Never use the company laptop for any of them.

**Since 2026-12-28: do not do checks 1 to 3 now.** They turn remote on in your own Studio, and with the Stage 3/4 gateway the phone
would show your real chats. Wait until you have decided again about the DNS and file sharing risks for real data.

| Check | Time | Blocks Stage 3? |
| --- | --- | --- |
| [1. Second device](#1-second-device) | 15 minutes | Yes, until it passed or you accepted that it was not run |
| [2. Windows restart](#2-windows-restart-while-remote-is-on) | 10 minutes | Yes |
| [3. Power cut](#3-power-cut-optional) | 10 minutes | No. You decide whether to do it. |
| [4. Battery](#4-battery) | 2 days of normal use | No |

## Prepare checks 1 to 3

The phone test closes everything at its end, so open it again. Use a normal PowerShell window.

**From step 3 on, Shields Up is off. If you stop at any point, do
[Close everything again](#close-everything-again).**

1. Print the policy. Put your phone's address in place of `100.x.y.z`:

   ```powershell
   cd D:\AI-Assistant
   .venv\Scripts\python.exe scripts\remote_phone_qual.py policy --phone 100.x.y.z
   ```

   Paste the text at <https://login.tailscale.com/admin/acls/file> and press **Save**.
2. Check that it has arrived. The answer must be `ok`:

   ```powershell
   .venv\Scripts\python.exe scripts\remote_phone_qual.py delivered --phone 100.x.y.z
   ```

3. Only after `ok`:

   ```powershell
   & 'C:\Program Files\Tailscale\tailscale.exe' set --shields-up=false
   ```

4. Start Studio. **Settings**, **Remote access**, **Turn on for 12 hours**. For check 1, also pair the phone.

## 1. Second device

It must be an extra phone or tablet that is yours. If you have none, mark NOT RUN.

1. Install Tailscale on the second device, sign in with the same account, and approve it at
   <https://login.tailscale.com/admin/machines>. Do not change the policy.
2. On your phone, open `https://studio.tail7a1eab.ts.net`. It must work. This shows that remote is really on.
3. On the second device, Tailscale must say **Connected**, and no other VPN may be on. Without this, the next step
   proves nothing.
4. On the second device, open `https://studio.tail7a1eab.ts.net` and then `https://100.116.244.29`. **Neither may
   load.** A certificate warning at the second address counts as failed, because the laptop has then answered.
5. Remove the second device at <https://login.tailscale.com/admin/machines>.

- [ ] Passed
- [ ] Failed. What happened:
- [x] NOT RUN, I have no second device. **I accept this.** Then only the simulated test shows that a second
  device is refused.

Date: 2026-12-28 (explicit owner waiver; NOT RUN, not marked passed)

## 2. Windows restart while remote is on

1. Save your work. Studio must show that remote is **on**.
2. Restart Windows with Start, Power, **Restart**. Do not turn remote off first.
3. Sign in. **Before you start Studio**, open PowerShell and run:

   ```powershell
   & 'C:\Program Files\Tailscale\tailscale.exe' serve status --json
   sc.exe query AIAssistantRemoteGateway
   ```

   The first answer must be `{}`. The second must say `STOPPED`.
4. Start Studio. **Settings**, **Remote access** must show that remote is **off**.
5. On the phone, `https://studio.tail7a1eab.ts.net` must say **"Laptop offline"**.
6. Run the check of the network fix now. It only reads:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1
   ```

   Write down whether the two lines "Tailscale adapter" say `on` or `off`: `on` (expected after reboot; re-applied `Set-RemoteNetworkHardening.ps1 -Apply` as Administrator and verified both `off`).

   If they say `on`, do step 2 of [REMOTE_SETUP.md](REMOTE_SETUP.md#step-2-network-fix) again.

- [x] Passed
- [ ] Failed. What happened:

Date: 2026-12-28 (physical restart `2026-12-28 00:38:21 +05:00`; `tailscale serve status --json` = `{}`, `AIAssistantRemoteGateway` = `STOPPED`, Shields Up on, ACL closed; `Set-RemoteNetworkHardening.ps1 -Apply` re-applied and verified all 6 items clean)

## 3. Power cut (optional)

**What it adds to the restart:** at a restart, Windows tells every program to end, so Tailscale and Studio can
clean up. After a power cut nothing can clean up. It shows that nothing about remote stays saved on the disk.
The phone test already ends Studio by force and checks that Serve is gone. The Serve setting also belongs to a
running command and is not saved. So the power cut mostly repeats what is known.

**What it can cost:** everything that is not saved, in every program. In rare cases a damaged file.

**Recommendation:** skip it if check 2 passed.

1. Save and close all work in every program except Studio. Remote must be **on**.
2. Hold the power button until the laptop is off. Pulling the plug is not enough, because of the battery.
3. Start the laptop and do steps 3 to 5 of check 2.
4. In Studio, open an older chat. It must still be there.

- [ ] Passed
- [ ] Failed. What happened:
- [x] NOT RUN. **I accept this.**

Date: 2027-01-01 (explicit owner decision on 2027-01-01; NOT RUN, not marked passed)

## Close everything again

Do this after checks 1 to 3, also if one failed, and **before** the two days of check 4:

1. In Studio: **Settings**, **Remote access**, **Turn off**.
2. Turn Shields Up on:

   ```powershell
   & 'C:\Program Files\Tailscale\tailscale.exe' set --shields-up=true
   ```

3. For daily use, the policy for the phone may stay. If you will not use remote for some weeks, paste exactly
   `{"acls": []}` at <https://login.tailscale.com/admin/acls/file> and save. **Never save `{}` or an empty page.**

## 4. Battery

1. Use the phone normally for two days, with Tailscale on. Do not turn on battery saving for Tailscale.
2. At the end of each day: Android **Settings**, **Battery**, **Battery usage**. Write down the share of Tailscale.

| Day | Date | Tailscale, % of the battery | Battery at the end of the day, normal or worse? |
| --- | --- | --- | --- |
| 1 | | | |
| 2 | | | |

- [ ] Acceptable
- [ ] Not acceptable. What happened:
- [x] Not finished yet

## 5. Stage 3 closure — sleeping-laptop check and owner decisions (2026-12-28)

Owner decisions (verbatim):

- Laptop asleep, phone opened again: passed
- Date of that check: 2026-12-28
- Stage 3: I ACCEPT IT
- DNS and file sharing risks: stay accepted for Stage 4 tests with invented data only: YES

Checks not run above (1. Second device, 3. Power cut, 4. Battery) remain `NOT RUN` / not finished.

## 6. Stage 4 closure (2026-12-29)

The Stage 4 phone test passed (`artifacts/p4-stage2/phone-test-20261229-014520.json`). What it shows and what was only
simulated: [P4_INTEGRATION.md](P4_INTEGRATION.md#stage-4-is-accepted-2026-12-29).

Owner decisions (verbatim):

- Stage 4: I ACCEPT IT
- DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES
- API keys stay in the laptop's core for Stage 5, with low spending limits at the providers: NOT DECIDED YET

The checks named in section 5 are still `NOT RUN` / not finished.

## 7. Stage 5 closure (2026-12-30)

The Stage 5 phone test passed (`artifacts/p4-stage2/phone-test-20261230-004143.json`). What it shows and what was only
simulated: [P4_STAGE5.md](P4_STAGE5.md#stage-5-is-accepted-2026-12-30).

Owner decision (verbatim):

> Stage 5: "I ACCEPT IT, for the phone test with invented data only. My ordinary Studio stays at Stage 4."

Still open, not accepted: real API keys with Stage 5 (ADR-0011), one real coding run with Codex, one real search with a summary.
The checks named in section 5 are still `NOT RUN` / not finished.

## 8. Stages 6 and 7, and Phase 4 closure (2027-01-01)

The short run of the last phone test passed (`artifacts/p4-stage2/phone-test-20270101-085142.json`, SHA-256
`5f9af9c3c4ba7cac9cc6ce8e3127db5c7d1449dd3d29788e90794ac0440442a5`; reusing 32 steps from failed
`phone-test-20270101-021831.json`, preserved in the record, and step L from `phone-test-20261230-004143.json`).
Tailscale two-step sign-in, device approval and only two machines were all yes. Rollback passed on 2027-01-01:
gateway removed, Codex digest unchanged (`True`, `6252f5e2…9377`), an old chat opens in Studio, and Remote access
says "Not installed". Full record:
[P4_ACCEPTANCE.md](P4_ACCEPTANCE.md) and [P4_STAGE6.md](P4_STAGE6.md).

Owner decision (2027-01-01, verbatim):

> "Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."

Lost laptop rehearsal: `PARTLY DONE` (found how to remove a device on the Tailscale page; the other pages were
`NOT CHECKED`, accepted by the owner on 2027-01-01). `NOT RUN`, accepted by the owner on 2027-01-01: second device,
power cut. BitLocker stays off on C: and D:, and the owner accepts that risk. Two days of battery use
remain `NOT RUN` / not finished.

Still open before real data is allowed: DNS and file sharing risks, real API keys with Stage 5 (ADR-0011), the second
device test, disk encryption, one real coding run, one real search with a summary, and two days of battery use.
