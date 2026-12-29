# Phase 4 Stage 2 — Private transport, phone pairing and revocation

**Status: ACCEPTED (owner, 2026-12-28).** Stage 2 real-phone qualification passed in
`artifacts/p4-stage2/phone-test-20261227-232214.json`
(SHA-256 `fbf506cb81b3b735cad5b02022eaa7195692929a490f865a8c6127160ab916fb`), with validated `-Continue` evidence
(`stream` 600 s, `stream_counted`, `screen_lock`) from `phone-test-20261227-135942.json`
(SHA-256 `4123399d8fbaa7d632d9d911e28ad2268a633da550ab299430216981a44d12f9`). Earlier failed reports remain
preserved under `artifacts/p4-stage2/`.

What the two files say exactly: `232214` has the outcome `PASSED, OWNER DECISIONS NEEDED`. `135942` has the outcome
`FAILED` (at a later question, about port 8000). Only its passed stream, stream count and screen lock are used.

Two more live runs failed between them, with the same gateway manifest as the passed run:

- `phone-test-20261227-164518.json`: "The laptop still has a paired phone after the removal." Directly after the removal, the
  laptop had no phone, session or stream, and all 66 operations were refused. Only the last check failed. That check also fails
  when a new pairing code is open. **The cause is not proven.** The check passed in `232214`.
- `phone-test-20261227-225432.json`: the answer for port 8000 was "Yes, a page opened". The owner's own words in it are "This
  site can't be reached", and the laptop saw no connection from the phone to one of the six closed ports.

Owner decisions recorded on 2026-12-28:
- **DNS risk (Stages 3 and 4):** **ACCEPTED temporarily for controlled Stage 3 and Stage 4 testing with
  synthetic data only.** Reassess before production remote access to sensitive owner data. (In `232214`, the
  hotspot probe timed out on DNS; earlier online runs confirmed `Dnscache` answers lookups.)
- **Residual file-sharing (SMB) risk after network hardening (Stages 3 and 4):** **ACCEPTED temporarily for
  controlled Stage 3 and Stage 4 testing with synthetic data only.** Reassess before production remote access
  to sensitive owner data.
- **Both risks, extended on 2026-12-29 (verbatim):** "DNS and file sharing risks stay accepted for Stage 5 tests with invented
  data only: YES". The lines of the Stage 4 result compared with this decision:
  [P4_INTEGRATION.md](P4_INTEGRATION.md#file-sharing-and-dns-compared-with-the-decision).
- **Second-device test:** **NOT RUN, I ACCEPT THIS** (explicit owner waiver; not marked passed).
- **Physical Windows restart check:** **PASSED** (`2026-12-28 00:38:21 +05:00` while remote access was on;
  `tailscale serve status --json` = `{}`, `AIAssistantRemoteGateway` = `STOPPED`, Shields Up on, ACL closed,
  and `Set-RemoteNetworkHardening.ps1 -Apply` re-applied after Tailscale recreated its adapter).
- **Power cut (optional):** NOT RUN. **2-day battery check:** Not finished yet.

The design is [ADR-0017](../adr/0017-phase4-remote-access.md). The owner's steps are in
[REMOTE_SETUP.md](REMOTE_SETUP.md), and the manual checklist is in
[P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md). **Stages 3 and 4 are accepted too ([P4_STAGE3.md](P4_STAGE3.md),
[P4_INTEGRATION.md](P4_INTEGRATION.md#stage-4-is-accepted-2026-12-29)).** Remote access stays **OFF** until turned on at the laptop.

**Everything below is the record of 2026-12-26 and 2026-12-27, when Stage 2 was the enabled stage.** The current status is above.

**Changed on 2026-12-27:** the code of Stages 3 and 4 is now in the same program, but **off**. For Stage 2 this changes
three things: the page says "Laptop offline" when remote is off, no Emergency Stop button is shown, and remote needs
about 3 seconds more to turn on. The newest test totals are in [P4_INTEGRATION.md](P4_INTEGRATION.md#test-results).
The numbers below belong to 2026-12-26.

## What was built

| Part | Result |
| --- | --- |
| Serve control ([serve.py](../../src/ai_assistant/remote/serve.py)) | Foreground `tailscale serve --https=443 http://127.0.0.1:8444` in a Windows job. The program is called by its full path, its signature is checked, and it cannot be replaced while it is used. Order as in the ADR. Refuses Funnel, an exit node, subnet routes, userspace networking, a changed laptop name, Shields Up and unknown Serve settings, and Studio shows the reason. |
| Pairing ([phones.py](../../src/ai_assistant/remote/phones.py), [webauthn.py](../../src/ai_assistant/remote/webauthn.py)) | Laptop only. One-time code, 60 seconds, as a QR code. Passkey with user verification and a device key that cannot be exported. The owner compares a number on the laptop. One phone. |
| Sessions | Cookie `__Host-studio-remote` (Secure, HttpOnly, SameSite=Strict) and a CSRF value. Writes and stream starts are signed with a rising counter. 30 minutes idle, never past the 12-hour end. Background refreshes do not extend it. |
| Revocation | New requests fail at once. The open stream is closed by the core and the gateway. |
| Storage | New file `<database>.remote.db`. The owner vault and the main database keep their format. Audit events go into the existing audit list, without secrets. |
| Phone page ([frontend/src/phone](../../frontend/src/phone)) | Pair, sign in, sign out, "Connected" with the time left, and a synthetic test stream. Served from the gateway's memory with Studio's unchanged CSP. |
| Studio screen | Settings, Remote access: on and off, time left, pair, compare the number, phone status, remove phone, and the reason when it is unavailable. |
| Owner script ([Start-RemotePhoneTest.ps1](../../scripts/Start-RemotePhoneTest.ps1)) | One run with a read-only check, and an end part that always restores. |
| Dependency | `cryptography` is now a direct dependency (51.0.1, already in `uv.lock`). It checks the signatures. The QR code and the passkey parsing are small own modules. Nothing else was added. |

All 66 existing operations stay denied from the phone, in the core and in the gateway. The five laptop
controls (`/remote`, `/remote/power`, `/remote/pairing`, `/remote/pairing/decision`,
`/remote/phone/revoke`) do not exist on the phone's channel.

## Checks

Final run on the finished code (2026-12-26), in parts on this laptop, with real Chrome tests on:

| Check | Result |
| --- | --- |
| Python tests | **1,857 passed, 0 failed, 1 skipped.** One test checks a laptop without Git for Windows, which is installed here. |
| of these, remote access | Gateway, pipe, permissions, lifecycle, phones, Serve and browser: 277. The setup, owner script and live-test rehearsal tests are in the other parts. |
| Ruff check, mypy | Passed. mypy: 155 files. |
| Ruff format | Passed for every file of this stage. One older file, `scripts/build_codex_policy_enforcer.py`, was already not formatted. It belongs to the Codex setup and was left alone. |
| `uv lock --check` | Passed, offline |
| Angular | 45 files, 117 tests passed. Type check and both production builds passed, with one warning: the shared styles are 77.5 kB and the warning level is 75 kB. |
| Owner script, Windows PowerShell 5.1 | Parse check (also in PowerShell 7), dry run with the real read-only check, a simulated failure at every step, a real Ctrl+C, a closed window, a damaged file after a power cut, and a second run |

**One repeat.** In the final run, one older Chrome test, `test_sidebar_and_chat_deletion`, timed out while three
parts ran at the same time. Its whole part then passed alone (351 tests), and the test passed three more times.
The number above counts the repeated part.

**One older test was changed.** `test_shared_admission_cancellation_and_release` waited at most 3 seconds for a
library that needs 3.1 to 3.3 seconds to load here. It fails the same way on the committed code when it runs
first. The limit only guards against hanging, and is now 9 seconds.

**Not done yet, by design:** `tailscale serve` was never started on this laptop, Shields Up was never off, and the
gateway with the Stage 2 code has not run as the real Windows service. The owner script does this.

### Security tests from the plan

"Simulated" means a software phone and a simulated Tailscale with the production core, gateway code and
pipe. It is **never** a real-phone result.

| ID | Without a phone | Still NOT RUN, and why |
| --- | --- | --- |
| T01 | Passed (simulated): idle limit, revoke | Real phone |
| T02 | Passed (simulated): copied cookie without the device key | Real phone's cookie. The owner script does not copy it. |
| T03 | Passed (simulated): a second phone, another passkey, another sign-in name | Needs a second device in the private network |
| T04 | Policy tests for 443, 8000, 8444, 445, 139, 11434 and 49871 (Codex broker) are in the policy text. The script compares the rules that arrived. | From the phone: 443, 8000, 8444 and 11434 are opened in the phone test. 445, 139 and 49871: only by the packet rules, see [Port checks](#port-checks). From a second device: [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md). |
| T07 | Passed: wrong origin, missing CSRF value, another website | – |
| T08 | Passed: repeated, reordered, old | – |
| T10 | Passed: other names, addresses, `localhost` | Through the real Serve, in the owner script |
| T12 | Passed: 100 failed phone sign-ins, laptop sign-in unchanged | – |
| T13 | Passed (simulated): Funnel header and Funnel setting | – |
| T15 | Passed (simulated): off, expiry, core end, gateway crash, end of the Serve command, leftover background setting, port taken | The same with the real Serve is in the owner script. Power cut: needs the power button. |
| T16 | Codex digest unchanged with Tailscale running. As the owner: DNS, file sharing and WebDAV measured. | As the gateway account: needs administrator rights, so it is in the owner script |
| Other | Chrome on the laptop with a virtual passkey: pairing, sign-in, stream, layouts of 360, 412 and 915 pixels, contrast, CSP, console | Mobile data, 10-minute stream, screen lock (in the owner script). Two days of battery use: owner. |

## Security review

A fresh reviewer that wrote none of the code read the whole change on 2026-12-26. **0 Critical, 0 High,
2 Medium, 7 Low, 3 Info.** It found no way around pairing, sign-in, the device key, replay protection or the
66 denials. All Medium and Low findings were fixed and tested again, except the part of L7 that is a stated
limit.

| ID | Finding | Result |
| --- | --- | --- |
| M1 | If the phone's row could not be deleted, for example on a full disk, the phone was out only until the next start. One message said it was revoked although it was not. | **Fixed.** The whole file is deleted instead. If that fails too, Studio keeps warning and trying, and remote cannot be turned on. |
| M2 | In the owner script, the danger message came after up to 30 minutes, and vanished in the window that opens after a closed test window. | **Fixed.** It is shown first, and that window stays open. |
| L1 | A gateway crash while remote was starting skipped the check for another program on the port. | **Fixed** |
| L2 | A damaged notes file after a power cut stopped the script before it restored anything. | **Fixed.** Restoring comes first. |
| L3 | A policy that was not closed was not noticed by the next run. | **Fixed** in the read-only check |
| L4 | An unknown answer from Tailscale counted as a closed policy. | **Fixed** |
| L5 | Open owner decisions were shown as "passed". | **Fixed.** The result says `PASSED, OWNER DECISIONS NEEDED` and lists them. |
| L6 | The live check of a forged Funnel header would also have passed without the refusal. | **Fixed.** It needs the exact refusal. |
| L7 | The administrator part trusts files that the owner's account can change. | **Partly fixed:** the report folder is fixed and may not be a link. The rest is a stated limit, see below. |
| I1 | A test for laptop sign-in during 100 failed phone sign-ins was too weak. | **Fixed** |
| I2 | A program on the laptop can use up the phone's sign-in attempts, so the phone has to wait. Laptop sign-in and Emergency Stop are not affected. | Accepted |
| I3 | A gateway that is already taken over during pairing could pair its own keys. | Accepted in the ADR. After such a suspicion, also remove the phone. Added to [REMOTE_SETUP.md](REMOTE_SETUP.md). |

Two more defects came from the full test runs, both in what Studio shows: when Serve could not be confirmed
off, a second automatic turn-off could briefly hide the reason; and for a moment Studio could show "off"
without the reason. **Both fixed.**

## Codex, ledger and databases

| Item | Before | After |
| --- | --- | --- |
| Codex attestation digest | `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377` | The same |
| `data/assistant.db` SHA-256 | `696134ebe9b76161daa8f273892ea4a1de7c576fcb88798657b2e984d6102d80` | The same |
| `data/assistant.db.owner.db` SHA-256 | `ba4d53d9b0fe0df1196280e1fa0440c0cbee1ec01f5a2551326cbf15368b41d5` | The same |

The files are byte-for-byte the same, so all ledger rows, the $27 ceiling and the $3 reserve are too. Paid AI
requests: 0. Tavily credits: 0.

## Network policy

The script fills in the phone's address and copies the text. With the example address `100.99.1.2`:

```json
{
  "hosts": {
    "phone": "100.99.1.2",
    "studio-laptop": "100.116.244.29"
  },
  "acls": [
    {
      "action": "accept",
      "src": ["phone"],
      "proto": "tcp",
      "dst": ["studio-laptop:443"]
    }
  ],
  "tests": [
    {
      "src": "phone",
      "proto": "tcp",
      "accept": ["studio-laptop:443"],
      "deny": [
        "studio-laptop:8000",
        "studio-laptop:8444",
        "studio-laptop:445",
        "studio-laptop:139",
        "studio-laptop:11434",
        "studio-laptop:49871"
      ]
    }
  ]
}
```

Rollback text, always exactly: `{"acls": []}`. The syntax was checked against Tailscale's documentation on
2026-12-26. `acls` is the older form, which Tailscale keeps supporting. It is used because the rollback text
uses it too.

### Port checks

- **Measured by the laptop, directly before and after step F** (since 2026-12-27, for 8000, 8444, 445, 139, 11434 and
  49871): every program that listens, with its address; port forwarding, which must be empty; and the packet rules.
  8000, 8444, 11434 and 49871 may listen only on 127.0.0.1 or ::1. During step F the laptop looks ten times a second
  for a connection from the phone to one of the six ports. Any of them is a failure. The results are in the result
  file under `ports_before_step_f`, `ports_after_step_f` and `phone_connections`.
- **On the phone (step F):** the pages for 8000, 8444 and 11434 must not open, one after the other.
  This does not prove the policy: all three listen only inside the laptop (127.0.0.1), so their pages would fail with
  an open policy too. **For every port, the evidence for the policy is the packet rules below.**
- **445 and 139 are not opened on the phone, because a failed page would prove nothing.** Measured with Chrome
  159 on this laptop: Chrome refuses 139 itself (`ERR_UNSAFE_PORT`). It does not refuse 445, but Windows resets a
  web request there (`ERR_CONNECTION_RESET`), so the page fails although the port is open.
- 49871, the Codex broker, also listens only inside the laptop and is not a web page.
- **Evidence for 445, 139 and 49871:** the packet rules that arrived on this laptop. The command `delivered`
  checks them twice, the second time directly before Shields Up goes off: one Android phone, only TCP, only
  port 443. The result file says this under `port_evidence`.
- **Tailscale's own ping can still work.** Tailscale answers it itself. It is not a TCP connection to a program,
  so an answer does not mean that a port is open.

## DNS, file sharing and WebDAV

**Decided on 2026-12-28, and the hardening script has been applied; see the owner decisions at the top.** The text below is the record of 2026-12-26.

Nothing was changed. "Attacker" means someone who has taken over the gateway process. To get there, they
must first control the paired phone or its private-network address, because nothing else may connect. In
Stage 2 the gateway sees only sign-in values and the time left. **From Stage 3 on it sees everything that the
phone shows, so the question is how such an attacker could get that text out.**

Measured on 2026-12-26 with Tailscale running, as the owner: Windows answers name lookups; it does not
resolve the Tailscale name, because Tailscale's DNS is off. Ports 445 and 139 listen on the Tailscale address.
Windows Firewall allows file sharing on Private networks, and the Tailscale adapter is one. `WebClient` was
running, and opening `\\127.0.0.1@<port>\x` made it send an HTTP request to that loopback port. The same
measurements **as the gateway account need administrator rights and are part of the owner script.**

| | What the attacker could really do | Smallest fix | What it could break | Recommendation |
| --- | --- | --- | --- | --- |
| **DNS** | Send small pieces of text to the internet, hidden in the names it looks up, and receive small answers. Slow, but enough for chat text. No access to files or programs. | None is small. The shared Windows DNS service sends the lookups, not the gateway. A block for one account needs an unproven Windows filter, or a gateway in an AppContainer without network rights. | An AppContainer could break the gateway's port and its pipe. Changing the DNS service breaks the internet for the whole laptop. | **Accept** for Stages 3 and 4. Decide again before Stage 5. |
| **File sharing (SMB)** | Contact file servers on the laptop, at home, in the private network and on the internet, without a name or password. The laptop's own shares refused it. Text can leave in the names it asks for. | Two outgoing Windows Firewall rules: block TCP 445 and 139 to internet addresses. Also take "File and Printer Sharing" and "Client for Microsoft Networks" off the Tailscale adapter. | Network drives on the internet, such as Azure Files. File sharing through Tailscale. Printers and drives at home keep working. | **Fix before Stage 3** |
| **WebDAV (new)** | Make Windows send web requests for it, to any website and to programs on this laptop, although its own connections are blocked. This is the fastest way out. Studio's core still asks for sign-in. Ollama has no sign-in; starting a model needs a kind of request that WebDAV does not send (reasoned, not tested). | Turn the Windows service `WebClient` off and set it to Disabled. | Folders opened as `https://` drives in Explorer, such as old SharePoint views. OneDrive and browsers do not use it. | **Fix before Stage 3** |

**One script for both fixes:** [Set-RemoteNetworkHardening.ps1](../../scripts/Set-RemoteNetworkHardening.ps1). Without
a switch it only reads. On 2026-12-26 it found no network drive and no network printer that would stop
working. `-Apply` and `-Undo` were tested only with simulated Windows commands and **were never run on this
laptop.** The state from before is saved in `C:\Program Files\AI-Assistant Network Hardening`, where only
administrators can write.

Three limits were found while it was written and reviewed:

- **The adapter settings do not last.** Tailscale deletes its network adapter and makes a new one at every start
  (seen here: the adapter is as old as the running Tailscale program). After a restart of Windows or Tailscale,
  expect the two adapter settings to be on again. The firewall rules and WebDAV stay as they were set. Run the
  check after a restart, and `-Apply` again if needed.
- **What the adapter change closes was not tested.** The script checks the two settings, not the ports. Port 139
  belongs to another Windows setting (NetBIOS) and may stay open on the Tailscale address. To see it, run
  `netstat -ano | findstr "100.116.244.29:139 :445"` before and after `-Apply`. With Shields Up on, or with the
  policy above, no device reaches these ports in either case.
- **File sharing becomes smaller, but is not closed.** Windows 11 24H2 and later can also use file sharing over
  [QUIC](https://learn.microsoft.com/en-us/windows-server/storage/file-server/smb-over-quic) (UDP 443), which is on
  here, and over [other ports](https://techcommunity.microsoft.com/blog/filecab/smb-alternative-ports-now-supported-in-windows-insider/3974509).
  The two rules do not block that. Whether the gateway account can really use it was **not tested**. Windows has
  a setting for each. They are not in the script, because they were not part of the recommendation. This is one
  more decision for the owner before Stage 3.

The same adapter change is also useful by itself: today, while Shields Up is off, the tailnet policy is the
only thing that keeps port 445 closed.

## Everyday use after acceptance (recommendation, the owner decides)

1. **Policy:** leave the one permission in place. It opens nothing while remote is off, because nothing
   listens on port 443.
2. **Shields Up:** keep it on, and turn it off only for the hours in which you use the phone. Studio refuses to
   start remote while it is on and says so. Leaving it off all the time is not recommended, because the
   adapter settings above come back after a restart.
3. If you do not use remote for some weeks: Shields Up on, and policy `{"acls": []}`.

## Remaining risks

- A false `studio` page made by a compromised Tailscale control plane (accepted in the ADR).
- A gap of up to 2 seconds after a gateway crash (accepted in the ADR). If another program takes the port,
  the phone is removed and the owner is warned.
- A program that runs as the owner can change Serve, Shields Up and the scripts. The administrator part of the
  owner script and the hardening script start from the project folder, which such a program could change. This
  is outside the boundary in ADR-0017, like the Stage 1 setup. An administrator-protected copy was
  considered and not built: the first administrator step would still start from this folder. **Stated limit,
  for the owner's decision.** The checksums that the script passes on protect against mistakes, not
  against such a program.
- The installed gateway is still the Stage 1 version. Studio refuses to use it for Stage 2 until the owner
  script has updated it. The updated service has therefore not run on the real service account yet.
- After a power cut during the test, Shields Up stays off until the script is started again. The policy still
  allows only the phone, and nothing listens on port 443.

## Changes after the outside review (2026-12-26)

An outside reviewer read the pairing, session, Serve, gateway and owner-script code of commit `2d0b343` and found
nothing Critical or High. These changes followed. `src/` and `frontend/` did not change.

| Change | Result |
| --- | --- |
| A closed policy that was not confirmed was forgotten | The next run now comes back to this step before anything else, says what to paste, and starts no new test until the policy is closed. Then it goes on normally. |
| A missing report still counted as passed | A pass now needs four good reports: the live test, the Stage 1 checks, the account probe and the gateway report of the mode that ran. A missing, unreadable, incomplete or failed one gives `FAILED` and is named. |
| Port checks | See [Port checks](#port-checks) |
| [Set-RemoteNetworkHardening.ps1](../../scripts/Set-RemoteNetworkHardening.ps1) | New. Prepared, not run. |
| [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md) | New |

**Checks (2026-12-26, simulated, on the finished code):** 92 tests passed, 0 failed: owner script 57, hardening script 28,
rehearsal of the live test 7. Both scripts parse in Windows PowerShell 5.1 with 0 errors. Ruff and mypy (155 files)
passed. The dry run passed in a temporary copy that ignored one message, "Studio is running", because the owner was
using Studio then. The real script correctly refused to start. No full regression was run, because `src/` did not
change.

**Failures on the way:** the four rehearsal tests failed once, when they ran at the same time as three other test
groups and the reviewer. Studio's core then needed more than its 20 seconds to start. Alone, they passed. Do not run
them next to other heavy work.

### Review of these changes

A fresh reviewer that wrote none of it read the change: 0 Critical, 1 High, 3 Medium, 9 Low, 4 Info. The High, all
Medium and all Low findings were fixed. The fixes were tested, but not reviewed again.

| ID | Finding | Result |
| --- | --- | --- |
| H1 | A new hint could say "connecting Tailscale is safe now" although Shields Up was off. | **Fixed.** It says so only when Serve is empty and Shields Up is on. Otherwise it repeats the danger text. |
| M1 | After an unsafe second end part, the last lines spoke only about the policy. | **Fixed** |
| M2 | An empty or damaged marker file stopped the script before it restored anything. | **Fixed.** It restores, and treats the policy as open. |
| M3 | The acceptance list left Shields Up off during the two days of battery use. | **Fixed.** Closing comes directly after check 3. |
| L1 | A second window could replace a good result with `FAILED`. | **Fixed.** It waits and says so. A later end part gets its own result file. |
| L2 | A later end part could pass without comparing the databases. | **Fixed.** A later end part never turns a run into a pass. |
| L3, L4 | When the Codex rollback had removed Tailscale, the owner script and `-Undo` could never finish. | **Fixed** |
| L5 to L9 | The documents claimed too much about step F, the second device and the adapter settings. | **Fixed** |
| I1 | The result check accepted a value that is not text. | **Fixed** |
| I2 | A closed policy can be confirmed in the seconds before a just-saved open policy arrives. | Accepted. The read-only check of the next run refuses an open policy, and Shields Up is on. |
| I3 | Closing the window in the first seconds of a later end part leaves things as they were until the next start. | Accepted |
| I4 | The hardening script says only "CHECK" for some rare server names. | Accepted |

## Commands for the owner, in this order

1. Look at the hardening. Normal PowerShell window, changes nothing:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1
   ```

2. Only if you agree with it. PowerShell window **as administrator**. `-Undo` instead of `-Apply` puts everything back:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Set-RemoteNetworkHardening.ps1 -Apply
   ```

3. The phone test. **Normal** PowerShell window:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
   ```

Step 2 before step 3 is better: the phone test then also measures what the gateway account can still reach.
