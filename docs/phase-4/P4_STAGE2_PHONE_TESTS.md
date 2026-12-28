# Phase 4 Stage 2: the three phone tests and the short run

For the owner and for the next reviewer. Date: 2026-12-27. Program under test: commit `62bf131`. Only scripts, their
tests and documents were changed after it.

**Later: the short run `phone-test-20261227-232214.json` passed, and the owner accepted Stage 2 on 2026-12-28
([P4_STAGE2.md](P4_STAGE2.md)). The text below is the record from before that run.**

**Result so far: no defect in the program was found. The Stage 2 phone test has not passed yet.** Two of the three stops
came from an answer to a question. These questions were unclear, and the laptop measured too little to settle them.

## The three runs

Result files in `artifacts\p4-stage2`: `phone-test-20261227-122626.json` (run 1), `-133052.json` (run 2) and
`-135942.json` (run 3). Their run folders were removed by the script at the end, as planned. Each result file holds all four
reports.

| Step | Run 1 | Run 2 | Run 3 |
| --- | --- | --- | --- |
| Read-only check, gateway measurements, Stage 1 checks, policy, Shields Up off | Passed | Passed | Passed |
| Off at the start, published, certificate, forged requests refused | Passed | Passed | Passed |
| A, B: pairing (through a Tailscale relay) | Passed | Passed | Passed |
| C: sign-in | Passed | Passed | Passed |
| D: stream for 600 seconds | **FAILED** after 35 s | Passed, 600 s | Passed, 600 s |
| D: number still rising | Not reached | Passed | Passed |
| E: screen lock | Not reached | Passed | Passed |
| F: port 8000 | Not reached | Passed | **FAILED**, answer "no" |
| F: ports 8444 and 11434 | Not reached | Passed | Not reached |
| G: removal, stream closed | Not reached | Passed, after 0.14 s | Not reached |
| H: "The session has ended" | Not reached | Passed | Not reached |
| H: "The laptop has removed this phone" | Not reached | **FAILED**, answer "no" | Not reached |
| "Laptop offline", end on the laptop | Not reached | Not reached | Not reached |
| Closing part: gateway stopped, Serve empty, Shields Up on, closed policy, Codex and databases unchanged | Passed | Passed | Passed |

**The order confirms the ports of run 2.** The steps run in a fixed order in the code, and the removal comes after step F.
Run 2 reached the removal, and its report holds `port_8000_closed`, `port_8444_closed` and `port_11434_closed` before
`revoked`. So all three port questions passed in run 2.

**The program was the same in all three runs.** Each report names the gateway manifest `34e66be6841f…` and the commit
`62bf131` without other changes. The manifest lists the five page files with their hashes, so the phone page was also the
same (`main-UCGRDEZF.js`, `1da81904f1bf…`).

Two more runs on that day ended before the phone was used. `-122544` stopped in the administrator part. `-132949`
stopped there because one check of the gateway account got the network error 10051 for an invented IPv6 address.

## Why each run stopped

The lines "What I saw on the phone" were empty in the request. They count as unknown.

| Run | Exact reason in the report | Cause | Proven? |
| --- | --- | --- | --- |
| 1 | "The stream was interrupted 565 seconds too early." | The laptop did not see exactly one open stream any more, 35 seconds after the start. | **Proven** |
| 1 | | Why: the phone's connection was cut, the screen went off, or Chrome was in the background. The report does not say which. | Not proven |
| 2 | "The owner answered no: Does it say 'The laptop has removed this phone'?" | The phone shows this text only after **Sign in with passkey** was pressed and the laptop has answered. | **Proven** with the software phone and with real Chrome |
| 2 | | The question was answered before the button was pressed or before the answer came. | Likely. What the phone showed is unknown |
| 3 | "The owner answered no: Does the page with :8000 FAIL to open?" | The question was a double negative. "No" means "a page opened". | **Proven** from the code |
| 3 | | Tailscale throws a blocked request away without an answer, so Chrome showed a blank or loading page. Or the old Studio page was still visible, or Chrome opened the address without `:8000`. | Likely, not proven |
| 3 | | Port 8000 was really open. | Very unlikely, see below. The run did not measure it |

## Are the ports really closed?

Checked read-only on this laptop on 2026-12-27, with Studio closed:

| Port | Who listens | Address | Protected by |
| --- | --- | --- | --- |
| 8000 Studio | Nobody (Studio was closed) | In the rehearsal: only 127.0.0.1 | Address and policy |
| 8444 gateway | Nobody (remote is off) | In the rehearsal: only 127.0.0.1 | Address and policy |
| 11434 Ollama | `ollama.exe` | Only 127.0.0.1 | Address and policy |
| 49871 Codex broker | Nobody | - | Address and policy |
| 445 file sharing | Windows (System) | 0.0.0.0 and :: | Policy, and Shields Up outside the test |
| 139 file sharing | Windows (System) | 100.116.244.29, 10.91.26.123, 172.24.208.1 | Policy, and Shields Up outside the test |

- **Port forwarding:** none.
- **Policy now:** closed. No rule lets another device in. Shields Up is on, and Serve is empty.
- **Dropped packets:** Tailscale 1.106.6 can show them. It had thrown away 154 packets because of the policy since it
  started. This fits a phone that knocked at closed ports. It does not say which port or when, so it is only extra
  evidence.

## The two texts after a removal

| Moment | Text on the phone |
| --- | --- |
| Directly after the removal | "The session has ended. Sign in again." |
| After **Sign in with passkey** and the answer of the laptop | "The laptop has removed this phone. Pair it again from the laptop." |

Confirmed in two ways: the software phone gets `NOT_PAIRED` only as the answer to a new sign-in, and the existing Chrome
test `test_real_chrome_pairs_signs_in_streams_and_is_revoked` sees the two texts in this order.

### One text to change in Stage 3

**Changed on 2026-12-28, together with turning on Stage 3.** The record of 2026-12-27:

Directly after the removal the page also says "This phone is paired. Use your passkey to sign in." This is misleading. The
phone cannot know it before it asks the laptop. It is not a security problem: the laptop refuses the phone. It is written
down in [P4_INTEGRATION.md](P4_INTEGRATION.md#how-stage-3-and-stage-4-are-turned-on) and **not changed now**, because a changed
page would make the passed steps invalid.

## What the script does now

**Step F is measured.** Directly before and after the three pages, the laptop records for all six ports every listener
with its program and address, port forwarding, the packet rules and the number of dropped packets. While the owner opens the
pages, it looks ten times a second for a connection from the phone, IPv4 and IPv6. A wrong listener, any forwarding, a
wider policy, or any connection is a failure, whatever the owner answers. A connection that begins and ends between two
looks could be missed. The listeners and the packet rules do not have this gap.

**The removal is measured** through the real published address, directly after it:

| Check | In the real test | In the rehearsal |
| --- | --- | --- |
| No paired phone, no session, no stream on the laptop | Yes | Yes |
| New sign-in start refused with `NOT_PAIRED` | Yes | Yes |
| All 66 operations refused | Yes | Yes |
| Old session, old device key, repeated earlier request refused | **No.** Only the phone has these keys, and it never gives them away. The result says `NOT MEASURED HERE` | Yes, with the software phone |

**The questions** have numbered answers, no double negatives, and say what to do, how long to wait and what is good. This
is so for Stages 2, 3 and 4. "Not sure" repeats the step. One wrong key for each question can be corrected. Before the test
ends because of an answer, the owner can write what the phone shows, and this is saved.

**A page at another address does not end the test.** When the owner answers "Yes, a page opened", the script first asks which
address the address bar shows. Only a page at the address with the number is a failure.

**Wrong listeners and port forwarding are also found at the start,** in the read-only check, before anything is changed.

**The short run** (`-Continue`) takes only the 10-minute stream, with its question about the rising number, and the screen
lock from an earlier result.

### What was compared for the short run

The three results of today have no digests of the source. So the script compared, and it prints this list itself:

| Part | Compared with | Result |
| --- | --- | --- |
| Gateway manifest | SHA-256 in the earlier result | Same, `34e66be6841f…` |
| Installed gateway, 484 files | This manifest | Same, byte for byte |
| Phone page | The installed gateway and its manifest | Same, byte for byte |
| `src/ai_assistant/gateway` | The installed gateway | Same, byte for byte |
| `src/ai_assistant/remote`, 21 files | Commit `62bf131` | Same. `confirmations.py`, `permissions.py` and `phones.py` have Windows line endings here and Unix line endings in Git. Nothing else differs |
| Form of the policy and the check of the arrived rules | The code in commit `62bf131` | Same text |

New results also save digests of all five parts. Then no comparison with Git is needed.

The script chooses the newest result that counts. Today this is `phone-test-20261227-135942.json` (run 3), SHA-256
`4123399d8fbaa7d632d9d911e28ad2268a633da550ab299430216981a44d12f9`. It can be used until 14:01 on 2027-01-03. A short run never
counts as the source for another short run.

## Review

A fresh reviewer read the whole diff. No Critical and no High finding. The four Medium and nearly all Low findings are fixed,
each with a test. A second look at the fixes found three more Low points, which are fixed too.

| Finding | Fix |
| --- | --- |
| Medium: a mistyped address in step F and an honest "a page opened" ended the run | The address bar decides. Another address repeats the step |
| Medium: "Laptop offline" was a dead end in step H | Steps E, G and H and the first question after the removal name **Try again** |
| Medium: one slow answer of Tailscale ended step F | A missing answer is asked for up to five times. A wrong rule still fails at once |
| Medium: the test stream ends by itself after 15 minutes, so a late answer to step D failed | It is recognised, and the stream is started again |
| Low: "no stream" after the removal was partly inferred | Windows' connections are checked too |
| Low: wrong listeners were found only in step F | The read-only check at the start looks as well |
| Low: an unreadable table hid other problems, a possible error in the report of the watch, a silent minute after the removal | Fixed |
| Low, accepted: a long pause of the watch is no failure | The longest pause is saved in the result |

## Tests

Final run on 2026-12-27 on this laptop. Phone, Tailscale and the answers of the owner are simulated, except where it says
"real". No real phone test, no administrator step, no paid request and no Tavily credit was used.

| Check | Result |
| --- | --- |
| Rehearsal of the live test, Stages 2, 3 and 4 (`test_remote_phone_qual.py`) | 24 passed. Complete runs of each stage, "not sure" at every question of each stage, three bad answers, and the short run |
| Measurements, answers, removal, reasons to refuse `-Continue` (`test_remote_phone_evidence.py`, new) | 90 passed |
| Owner script on PowerShell 5.1 (`test_remote_phone_script.py`) | 67 passed, 6 of them new |
| Neighbours: Serve, hardening and setup scripts | 109 passed |
| Existing test with real Chrome (`test_remote_browser.py`) | 2 passed |
| Parse check | No errors in PowerShell 5.1 and 7 |
| Dry run with the real read-only check, with and without `-Continue` | Both passed. `-Continue` chose run 3 |
| Ruff, format of the changed Python files, mypy | Passed. mypy: 159 files, and the two phone test scripts |

**Total: 292 passed, 0 failed.** Before this change, the two older files had 81 tests, all passed. The rest of the test suite was
not run, because `src/`, `frontend/` and `native/` were not changed.

Two rehearsal runs failed on the way. Both times the simulated phone or owner was faster than a person and met a real limit
of the program (ten writes or ten Emergency Stops a minute, a few sign-ins to Studio a minute). The rehearsal now keeps
to these limits. The limits were not changed.

**Not proven here:** "Laptop offline" and the end on the laptop have never been reached with the real phone. The new
measurements ran with real Windows tables and with the simulated Tailscale, but not yet during a real phone test.

## Next step

Close Studio and Codex. In a normal PowerShell window, before 14:00 on 2027-01-03:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AI-Assistant\scripts\Start-RemotePhoneTest.ps1 -Continue
```

**READY FOR THE SHORT PHONE TEST**
