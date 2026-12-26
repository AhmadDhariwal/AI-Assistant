# Phase 4 Stage 2 — Private transport, phone pairing and revocation

**Status: READY FOR OWNER QUALIFICATION (2026-12-26). Not accepted yet: the test with the real phone is open.**
Remote access is **OFF**. Nothing was changed in Tailscale, the network policy, Windows services or the
real databases while this was built. The design is [ADR-0017](../adr/0017-phase4-remote-access.md). The
owner's steps are in [REMOTE_SETUP.md](REMOTE_SETUP.md). **Stage 3 stays BLOCKED** until the owner decides on
[DNS, file sharing and WebDAV](#dns-file-sharing-and-webdav).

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
| T04 | Policy tests for 443, 8000, 8444, 445, 11434 are in the policy text. The script compares the rules that arrived. | All ports from the phone and from a second device. The script checks 443 and 8000 from the phone. |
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
        "studio-laptop:11434"
      ]
    }
  ]
}
```

Rollback text, always exactly: `{"acls": []}`. The syntax was checked against Tailscale's documentation on
2026-12-26. `acls` is the older form, which Tailscale keeps supporting. It is used because the rollback text
uses it too.

## DNS, file sharing and WebDAV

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

The same adapter change is also useful by itself: today, while Shields Up is off, the tailnet policy is the
only thing that keeps port 445 closed.

## Everyday use after acceptance (recommendation, the owner decides)

1. **Policy:** leave the one permission in place. It opens nothing while remote is off, because nothing
   listens on port 443.
2. **Shields Up:** keep it on, and turn it off only for the hours in which you use the phone. Studio refuses to
   start remote while it is on and says so. If you make the file-sharing change above, leaving Shields Up off
   all the time is acceptable, and is easier.
3. If you do not use remote for some weeks: Shields Up on, and policy `{"acls": []}`.

## Remaining risks

- A false `studio` page made by a compromised Tailscale control plane (accepted in the ADR).
- A gap of up to 2 seconds after a gateway crash (accepted in the ADR). If another program takes the port,
  the phone is removed and the owner is warned.
- A program that runs as the owner can change Serve, Shields Up and the scripts. The administrator part of the
  owner script starts from the project folder, which such a program could change. This is outside the
  boundary, like the Stage 1 setup. The checksums that the script passes on protect against mistakes, not
  against such a program.
- The installed gateway is still the Stage 1 version. Studio refuses to use it for Stage 2 until the owner
  script has updated it. The updated service has therefore not run on the real service account yet.
- After a power cut during the test, Shields Up stays off until the script is started again. The policy still
  allows only the phone, and nothing listens on port 443.

## One command for the owner

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1
```
