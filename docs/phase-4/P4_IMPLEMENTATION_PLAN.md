# Phase 4 implementation plan

**Status: ACCEPTED (owner, 2026-12-26) together with
[ADR-0017](../adr/0017-phase4-remote-access.md). Phase 4 (Stages 0 through 7) is ACCEPTED (owner,
2027-01-01), with invented data only. Owner decision (2027-01-01, verbatim):
`"Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."`
Stage 2 (2026-12-28): `phone-test-20261227-232214.json` PASSED with `-Continue` from
`phone-test-20261227-135942.json`, physical Windows restart PASSED. Stage 3 (2026-12-28):
`phone-test-20261228-091617.json` and `phone-test-20261228-102357.json` PASSED; owner decisions
verbatim: `Laptop asleep, phone opened again: passed`; `Date of that check: 2026-12-28`;
`Stage 3: I ACCEPT IT`; `DNS and file sharing risks: stay accepted for Stage 4 tests with invented data only: YES`.
Stage 4 (2026-12-29): `phone-test-20261229-014520.json` PASSED, owner decision verbatim:
`Stage 4: I ACCEPT IT`. Stage 5 (2026-12-30): `phone-test-20261230-004143.json` PASSED, owner decision
verbatim: `Stage 5: "I ACCEPT IT, for the phone test with invented data only. My ordinary Studio stays at Stage 4."`
(`ENABLED_STAGE = 5`, a lock keeps the ordinary Studio at Stage 4). Stages 6 and 7 (2027-01-01): short run
`phone-test-20270101-085142.json` (SHA-256 `5f9af9c3…42a5`) PASSED (reusing 32 steps from failed
`phone-test-20270101-021831.json` and step L from `phone-test-20261230-004143.json`); Tailscale two-step
sign-in, device approval and only two machines all yes; rollback passed (gateway removed, Codex digest
unchanged `6252f5e2…9377`, old chat opens in Studio, Remote access says "Not installed"); lost laptop
rehearsal `PARTLY DONE` (Tailscale page checked; other pages `NOT CHECKED`, accepted by owner); second
device and power cut `NOT RUN` (accepted by owner); BitLocker stays off (risk accepted). Still open before real data
is allowed: DNS and file sharing risks, real API keys with Stage 5, second device test, disk encryption,
one real coding run, one real search with a summary, and two days of battery use. Remote access is OFF.
See [P4_STAGE1.md](P4_STAGE1.md), [P4_STAGE2.md](P4_STAGE2.md), [P4_STAGE3.md](P4_STAGE3.md),
[P4_INTEGRATION.md](P4_INTEGRATION.md), [P4_STAGE5.md](P4_STAGE5.md), [P4_STAGE6.md](P4_STAGE6.md),
[P4_ACCEPTANCE.md](P4_ACCEPTANCE.md) and [P4_ACCEPTANCE_LIST.md](P4_ACCEPTANCE_LIST.md).** The ADR holds the reasons, design and threat
model. This plan holds the permissions, stages, tests, effort and acceptance checklist. Labels
VERIFIED, ASSUMED and UNKNOWN have the same meaning as in the ADR.

## Route permissions

VERIFIED on 2026-12-25 from the running application in memory and a separate scan of the source:
**88 registrations = 66 API operations on 61 paths (21 reads, 45 writes) + 22 page, asset and health
registrations.**

| Decision | Count | Stage 3 | Stage 4 | Stage 5 |
| --- | --- | --- | --- | --- |
| ALLOWED | 35 | 11 | 5 | 19 |
| ALLOWED WITH FRESH CONFIRMATION | 11 | 0 | 2 | 9 |
| LAPTOP ONLY | 20 | – | – | – |
| **Total** | **66** | | | |

Rules:

- Added in Stage 1A (2026-12-26): two laptop-only routes, `GET /remote` and `POST /remote/power`, show and
  switch remote access. They make 68 API operations. The 66 rows below are unchanged.
- Added in Stage 2 (2026-12-26): three more laptop-only routes, `POST /remote/pairing`,
  `POST /remote/pairing/decision` and `POST /remote/phone/revoke`. They make 71 API operations.
- Added with Computer Control (ADR-0018, ADR-0019, 2027-01-01): four laptop-only routes, `GET /computer`,
  `POST /computer/settings`, `POST /computer/commands` and `GET /computer/commands/{task_id}`. They make 75 API
  operations. The phone has no name and no path for them, also not through the gateway.
- A route not listed is denied. A test compares this table with the application and fails when a route
  is added, removed or renamed.
- The gateway does not forward these URLs. Each row is a typed operation, and the core checks it again.
- "Stage" is the first stage that may enable the route. Until then it is denied.
- Paths below omit `/api/v1`.
- One fresh confirmation covers one consent and the single request bound to it. It is never reused.
- Task start (row 50) and message sending are separate. The core refuses `/task` text sent as a
  message from the phone.

| # | Method and route | Code | Decision | Stage | Reason |
| --- | --- | --- | --- | --- | --- |
| 1 | `POST /account/activity` | [account_routes.py:82](../../src/ai_assistant/api/account_routes.py#L82) | LAPTOP ONLY | - | Extends a laptop session. The phone has its own session. |
| 2 | `GET /account/devices` | [account_routes.py:87](../../src/ai_assistant/api/account_routes.py#L87) | LAPTOP ONLY | - | Lists laptop sign-ins. |
| 3 | `POST /account/enroll` | [account_routes.py:64](../../src/ai_assistant/api/account_routes.py#L64) | LAPTOP ONLY | - | Owner enrolment. |
| 4 | `POST /account/login` | [account_routes.py:58](../../src/ai_assistant/api/account_routes.py#L58) | LAPTOP ONLY | - | Password entry. Shares the owner lockout. |
| 5 | `POST /account/password` | [account_routes.py:100](../../src/ai_assistant/api/account_routes.py#L100) | LAPTOP ONLY | - | Password change. |
| 6 | `POST /account/recover` | [account_routes.py:64](../../src/ai_assistant/api/account_routes.py#L64) | LAPTOP ONLY | - | Recovery. |
| 7 | `POST /account/revoke` | [account_routes.py:91](../../src/ai_assistant/api/account_routes.py#L91) | LAPTOP ONLY | - | Could sign the laptop out. The phone gets a separate sign-out for itself only. |
| 8 | `GET /approvals` | [app.py:681](../../src/ai_assistant/api/app.py#L681) | ALLOWED | 5 | Blocked until fix C1: this read revokes pending coding approvals. |
| 9 | `POST /approvals/{approval_id}/decision` | [app.py:691](../../src/ai_assistant/api/app.py#L691) | ALLOWED WITH FRESH CONFIRMATION | 5 | Single use, bound to fingerprint and version. Rejecting needs no fingerprint scan. |
| 10 | `POST /auth/pairings` | [app.py:618](../../src/ai_assistant/api/app.py#L618) | LAPTOP ONLY | - | Issues pairing codes. Native credential only. |
| 11 | `POST /auth/session` | [app.py:623](../../src/ai_assistant/api/app.py#L623) | LAPTOP ONLY | - | Laptop browser pairing. |
| 12 | `POST /auth/session/revoke` | [app.py:631](../../src/ai_assistant/api/app.py#L631) | LAPTOP ONLY | - | Ends a laptop session. |
| 13 | `GET /coding/agents` | [app.py:711](../../src/ai_assistant/api/app.py#L711) | ALLOWED | 5 | Needed to propose coding work. Starts an attestation check, so rate limited. |
| 14 | `POST /coding/prepare` | [app.py:715](../../src/ai_assistant/api/app.py#L715) | ALLOWED | 5 | Preview only. Runs nothing. |
| 15 | `GET /coding/proposals` | [app.py:719](../../src/ai_assistant/api/app.py#L719) | ALLOWED | 5 | Changed paths and test results. Starts an attestation check. |
| 16 | `GET /coding/tasks` | [app.py:723](../../src/ai_assistant/api/app.py#L723) | ALLOWED | 3 | Task status. |
| 17 | `POST /coding/tasks` | [workflow_routes.py:101](../../src/ai_assistant/api/workflow_routes.py#L101) | ALLOWED | 5 | Creates a proposal only. Running it needs the approval below. Needs fix C4. |
| 18 | `GET /coding/tasks/{task_id}` | [app.py:727](../../src/ai_assistant/api/app.py#L727) | ALLOWED | 3 | Stage 3 returns a status summary. The full diff and approval details arrive in Stage 5. |
| 19 | `POST /coding/tasks/{task_id}/apply` | [app.py:756](../../src/ai_assistant/api/app.py#L756) | LAPTOP ONLY | - | Changes real project files. Version 1 rule. |
| 20 | `POST /coding/tasks/{task_id}/approve` | [app.py:731](../../src/ai_assistant/api/app.py#L731) | ALLOWED WITH FRESH CONFIRMATION | 5 | Runs code and spends money. Rejecting needs no fingerprint scan (owner's task of 2026-12-28, as in row 9). |
| 21 | `POST /coding/tasks/{task_id}/cancel` | [app.py:752](../../src/ai_assistant/api/app.py#L752) | ALLOWED | 5 | Only stops work. |
| 22 | `GET /coding/tasks/{task_id}/events` | [app.py:742](../../src/ai_assistant/api/app.py#L742) | ALLOWED | 5 | Blocked until fix C2: this stream ignores sign-out. |
| 23 | `POST /coding/tasks/{task_id}/rollback` | [app.py:762](../../src/ai_assistant/api/app.py#L762) | LAPTOP ONLY | - | Changes real project files. Version 1 rule. |
| 24 | `GET /conversations` | [app.py:786](../../src/ai_assistant/api/app.py#L786) | ALLOWED | 3 | Read chats. |
| 25 | `POST /conversations` | [app.py:782](../../src/ai_assistant/api/app.py#L782) | ALLOWED | 4 | Needs fix C4: a retry creates a second chat. |
| 26 | `GET /conversations/{conversation_id}` | [app.py:794](../../src/ai_assistant/api/app.py#L794) | ALLOWED | 3 | Read a chat. |
| 27 | `PATCH /conversations/{conversation_id}` | [app.py:803](../../src/ai_assistant/api/app.py#L803) | ALLOWED | 4 | Rename. Protected by revision. |
| 28 | `POST /conversations/{conversation_id}/consent` | [app.py:841](../../src/ai_assistant/api/app.py#L841) | ALLOWED WITH FRESH CONFIRMATION | 4 | Authorizes cloud spend and data leaving the laptop. |
| 29 | `POST /conversations/{conversation_id}/consent/review` | [app.py:835](../../src/ai_assistant/api/app.py#L835) | ALLOWED | 4 | Shows exactly what would be sent. Sends nothing. |
| 30 | `POST /conversations/{conversation_id}/deletion` | [app.py:820](../../src/ai_assistant/api/app.py#L820) | LAPTOP ONLY | - | Chat deletion. Version 1 rule. |
| 31 | `POST /conversations/{conversation_id}/deletion/review` | [app.py:809](../../src/ai_assistant/api/app.py#L809) | LAPTOP ONLY | - | Issues a deletion approval. |
| 32 | `POST /conversations/{conversation_id}/messages` | [app.py:1078](../../src/ai_assistant/api/app.py#L1078) | ALLOWED WITH FRESH CONFIRMATION | 4 | Covered by the scan given for its consent. No scan for local or mock replies. Core forces conversation mode, so `/task` cannot start work, and refuses voice leases. |
| 33 | `POST /conversations/{conversation_id}/research` | [workflow_routes.py:127](../../src/ai_assistant/api/workflow_routes.py#L127) | ALLOWED WITH FRESH CONFIRMATION | 5 | Contacts new destinations. Covered by the scan given when authorizing. |
| 34 | `POST /conversations/{conversation_id}/research/authorize` | [app.py:857](../../src/ai_assistant/api/app.py#L857) | ALLOWED WITH FRESH CONFIRMATION | 5 | Approves new destinations. |
| 35 | `POST /conversations/{conversation_id}/research/synthesize` | [workflow_routes.py:158](../../src/ai_assistant/api/workflow_routes.py#L158) | ALLOWED WITH FRESH CONFIRMATION | 5 | Cloud spend. Covered by the scan given for its consent. |
| 36 | `POST /conversations/{conversation_id}/research/synthesize/consent` | [app.py:869](../../src/ai_assistant/api/app.py#L869) | ALLOWED WITH FRESH CONFIRMATION | 5 | Authorizes cloud spend and data leaving the laptop. |
| 37 | `POST /conversations/{conversation_id}/research/synthesize/selection` | [app.py:863](../../src/ai_assistant/api/app.py#L863) | ALLOWED | 5 | Chooses sources. Sends nothing. |
| 38 | `POST /conversations/{conversation_id}/retrieve` | [app.py:851](../../src/ai_assistant/api/app.py#L851) | ALLOWED | 5 | Reads workspace files into a chat. Needs fix C4. |
| 39 | `POST /conversations/{conversation_id}/stop` | [app.py:1177](../../src/ai_assistant/api/app.py#L1177) | ALLOWED | 4 | Only stops a reply. |
| 40 | `GET /conversations/{conversation_id}/turns/{turn_id}/events` | [app.py:1198](../../src/ai_assistant/api/app.py#L1198) | ALLOWED | 4 | Reply stream. Checks sign-out continuously. |
| 41 | `POST /conversations/{conversation_id}/voice/capture` | [app.py:1048](../../src/ai_assistant/api/app.py#L1048) | LAPTOP ONLY | - | Opens the laptop microphone. |
| 42 | `POST /conversations/{conversation_id}/voice/speak` | [app.py:1068](../../src/ai_assistant/api/app.py#L1068) | LAPTOP ONLY | - | Plays through the laptop speaker. |
| 43 | `GET /conversations/{conversation_id}/voice/{lease_id}` | [app.py:1056](../../src/ai_assistant/api/app.py#L1056) | LAPTOP ONLY | - | Laptop microphone state. |
| 44 | `POST /conversations/{conversation_id}/voice/{lease_id}/command` | [app.py:1061](../../src/ai_assistant/api/app.py#L1061) | LAPTOP ONLY | - | Controls the laptop microphone. |
| 45 | `POST /research/verify-account` | [app.py:847](../../src/ai_assistant/api/app.py#L847) | ALLOWED WITH FRESH CONFIRMATION | 5 | Contacts Tavily using a laptop key. |
| 46 | `POST /system/emergency-stop` | [app.py:766](../../src/ai_assistant/api/app.py#L766) | ALLOWED | 3 | **Activate only.** Reset is LAPTOP ONLY and is refused by the core. |
| 47 | `GET /system/environment` | [app.py:699](../../src/ai_assistant/api/app.py#L699) | LAPTOP ONLY | - | Hardware and setup details. Not needed remotely. |
| 48 | `GET /system/status` | [app.py:695](../../src/ai_assistant/api/app.py#L695) | ALLOWED | 3 | Reduced view: stop state, queue and budget. |
| 49 | `GET /tasks` | [app.py:651](../../src/ai_assistant/api/app.py#L651) | ALLOWED | 3 | Task status. |
| 50 | `POST /tasks` | [app.py:642](../../src/ai_assistant/api/app.py#L642) | ALLOWED | 5 | Starts a planner task on the offline route. Remote calls must carry an idempotency key. |
| 51 | `GET /tasks/{task_id}` | [app.py:660](../../src/ai_assistant/api/app.py#L660) | ALLOWED | 3 | Task status. |
| 52 | `GET /tasks/{task_id}/audit` | [app.py:672](../../src/ai_assistant/api/app.py#L672) | ALLOWED | 3 | Event codes only. |
| 53 | `POST /tasks/{task_id}/cancel` | [app.py:664](../../src/ai_assistant/api/app.py#L664) | ALLOWED | 5 | Only stops work. |
| 54 | `POST /tasks/{task_id}/resume` | [app.py:668](../../src/ai_assistant/api/app.py#L668) | ALLOWED WITH FRESH CONFIRMATION | 5 | Answer and retry only. Declaring an uncertain outcome (reconcile) is LAPTOP ONLY. |
| 55 | `GET /voice` | [app.py:894](../../src/ai_assistant/api/app.py#L894) | LAPTOP ONLY | - | Laptop voice hardware state. |
| 56 | `GET /workflows` | [workflow_routes.py:58](../../src/ai_assistant/api/workflow_routes.py#L58) | ALLOWED | 3 | Workflow status. Can write a refreshed status. |
| 57 | `POST /workflows` | [workflow_routes.py:54](../../src/ai_assistant/api/workflow_routes.py#L54) | ALLOWED | 5 | Creates a plan preview. Request ID prevents repeats. |
| 58 | `GET /workflows/{identifier}` | [workflow_routes.py:65](../../src/ai_assistant/api/workflow_routes.py#L65) | ALLOWED | 3 | Workflow status. Can write a refreshed status. |
| 59 | `POST /workflows/{identifier}/advance` | [workflow_routes.py:93](../../src/ai_assistant/api/workflow_routes.py#L93) | ALLOWED | 5 | Runs local read-only steps, then waits for separate approvals. |
| 60 | `POST /workflows/{identifier}/cancel` | [workflow_routes.py:97](../../src/ai_assistant/api/workflow_routes.py#L97) | ALLOWED | 5 | Only stops work. |
| 61 | `POST /workflows/{identifier}/edit` | [workflow_routes.py:77](../../src/ai_assistant/api/workflow_routes.py#L77) | ALLOWED | 5 | Changes a plan that has not started. |
| 62 | `POST /workflows/{identifier}/evidence/refresh` | [workflow_routes.py:89](../../src/ai_assistant/api/workflow_routes.py#L89) | ALLOWED | 5 | Repeats free local reads. |
| 63 | `GET /workflows/{identifier}/handoff` | [workflow_routes.py:85](../../src/ai_assistant/api/workflow_routes.py#L85) | ALLOWED | 5 | Details for the next approval. Can write a joined-evidence reference. |
| 64 | `POST /workflows/{identifier}/planning` | [workflow_routes.py:73](../../src/ai_assistant/api/workflow_routes.py#L73) | ALLOWED WITH FRESH CONFIRMATION | 5 | Cloud spend. |
| 65 | `POST /workflows/{identifier}/planning/review` | [workflow_routes.py:69](../../src/ai_assistant/api/workflow_routes.py#L69) | ALLOWED | 5 | Shows the exact request. Sends nothing. |
| 66 | `GET /workflows/{identifier}/recommendations` | [workflow_routes.py:81](../../src/ai_assistant/api/workflow_routes.py#L81) | ALLOWED | 5 | Model suggestions. Selects nothing. |

The 22 page, asset and health registrations are all denied: `/`, `/health`, two legacy assets, seven
Studio pages (GET and HEAD), fonts and other assets. The gateway serves its own small phone bundle.

New operations are added for the phone only: pair, sign in, confirm, sign out this phone, and
connection status with the time left. They exist on the gateway pipe, not on port 8000. Stage 2 built
`remote.pair_start`, `pair_finish`, `pair_check`, `sign_in_start`, `sign_in`, `sign_out`, `session` and
`test_stream`. `remote.confirm` is listed but stays denied until Stage 4. Turning remote on or off, pairing
codes and revoking a phone are new laptop-only controls.

## Fixes needed first

These are problems in today's code. Each lands with tests before the stage that needs it.

| ID | Fix | Needed by |
| --- | --- | --- |
| C1 | **FIXED and ACCEPTED (owner, 2026-12-26).** Reading approvals no longer revokes coding approvals. The server now identifies them by the stored task owner. The general approval route refuses them without cancelling, and an overdue one expires together with its task. Tested for execution and apply approvals: page refresh, opening Tasks, task details or Approvals, changing the filter, and deciding a different approval ([tests](../../tests/integration/test_coding_approval_reads_c1.py), 44 passed). Full offline suite: 1,420 passed, 0 failed, 56 skipped. 51 of the skipped tests then passed with the browser fixture on. 4 were not run because port 8000 was busy, and 1 does not apply to this laptop. | **Before Stage 1 starts** |
| C2 | **FIXED (2026-12-27), tested and reviewed.** The coding event stream rechecks the sign-in and has a deadline, a cursor and a subscriber limit. | Stage 5 |
| C3 | **FIXED (2026-12-27), tested and reviewed.** Chat, research and planning consents belong to the sign-in that asked. | Stage 4 |
| C4 | **FIXED (2026-12-27), tested and reviewed.** Repeated writes are safe (next table). Details of C2 to C4: [P4_TRACK_B.md](P4_TRACK_B.md) and [P4_INTEGRATION.md](P4_INTEGRATION.md). | Stage 4 for chats, Stage 5 for the rest |

### Write routes without idempotency today

VERIFIED by reading each handler; the new-chat case was also probed (two requests, two chats).

| Route | Effect of a repeat | Action |
| --- | --- | --- |
| `POST /conversations` | Second chat | Add a key |
| `POST /coding/tasks` | Second proposal | Add a key |
| `POST /tasks` | Second task when the optional key is missing | Require the key remotely |
| `POST /conversations/{id}/retrieve` | Repeats the search. The revision check stops most repeats. | Add a key |
| `POST /conversations/{id}/consent`, `…/research/authorize`, `…/research/synthesize/consent` | Another unused approval | Reuse the open one for the same device and content |
| `POST /research/verify-account` | Another outside call | Add a key |
| `POST /workflows/{id}/evidence/refresh` | Repeats a free local read | Limit rate |
| `POST /tasks/{id}/resume` | Refused by the version check | Phone reloads the state |
| `POST /coding/prepare`, consent and planning reviews | No lasting work | None |
| `POST /auth/pairings`, `/account/login`, voice capture, speak and command | New code, session or audio action | Laptop only; none |

The remaining writes have a key or request ID, work once only, or have the same result when repeated.
After a lost reply, the phone reloads the state instead of sending a decision again.

## Stages

Order change: each stage tests its own security instead of leaving that to Stage 7, and Stage 2 begins
by testing Tailscale against Codex attestation, because a failure there would change the transport. The
offline page moves to Stage 3 so that "Laptop offline" works from the first usable version. Emergency
Stop is proven in Stage 3, before Stage 4 can start any remote work.

**Every stage must also pass:** full offline test suite, lint and types; the laptop works with remote
off; no gateway process, pipe, port or Serve setting exists while remote is off; port 8000 still rejects non-loopback
hosts; no paid call without its own approval; $27 ceiling and $3 reserve unchanged. File names marked
"new" are proposals.

### Stage 1 — Gateway and permissions, loopback only

| | |
| --- | --- |
| Status | **ACCEPTED — READY FOR STAGE 2 (2026-12-26).** Provisional acceptance of residual `Dnscache` DNS and anonymous kernel SMB transport for controlled Phase 4 dev/synthetic testing only; reassess before production remote access to sensitive data. |
| Gate | C1 is fixed, tested and accepted as its own change. |
| Scope | Remote channel, permission table, gateway, pipe, limits, network block, off switch, 12-hour clock. Option 1 restricted `LocalService` identity (`SERVICE_SID_TYPE_RESTRICTED`), M-01..M-03 and L-01..L-06/I-05 hardened. No Tailscale. |
| Files | New: `src/ai_assistant/remote/`, `src/ai_assistant/gateway/`, `native/remote-policy-enforcer/`, `scripts/build_remote_gateway.py`, `scripts/Install-RemoteGateway.ps1`, `scripts/Remove-RemoteGateway.ps1`, `scripts/Test-RemoteGatewayAccount.ps1`, `scripts/Invoke-RemoteGatewayQualification.ps1`, `scripts/remote_account_probe.py`, `scripts/remote_lifecycle_qual.py`. Changed: [auth.py](../../src/ai_assistant/api/auth.py), [app.py](../../src/ai_assistant/api/app.py), [listener.py](../../src/ai_assistant/api/listener.py), [winpipe.py](../../src/ai_assistant/remote/winpipe.py). |
| Tests | T05, T11, T16, and T17 without a phone. Table matches the application. Every denied operation is refused by both gateway and core. Malformed and oversized frames. |
| Exit | All 66 rows tested. The gateway account cannot open the database, vault, `.env` or key files, and cannot connect to any address. Codex attestation digest is identical before and after setup. The owner can start and stop the service without an administrator prompt but cannot change its configuration. Remote is off after restart. |
| Owner action | Approve one administrator setup: service, folder, network block and start/stop permission. |
| Rollback | Remove the service, network block and folder, then confirm Codex attestation. Keep the setting off. **If attestation changes, roll back and stop.** |

### Stage 2 — Transport, pairing and revocation on the real phone

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2026-12-28)** after the test with the real phone. The second-device test and the power cut were NOT RUN, and the battery check is not finished. Results, evidence, test limits and the decisions about DNS, file sharing and WebDAV: [P4_STAGE2.md](P4_STAGE2.md). Steps for the owner: [REMOTE_SETUP.md](REMOTE_SETUP.md). |
| Scope | 2a: install Tailscale and prove that Codex attestation is unchanged. 2b: private-network policy, foreground Serve with its on and off order, passkey, device key, pairing, sessions, revoke. The phone sees only a "connected" page. |
| Files | New: remote device store, pairing screen in laptop settings, phone sign-in page, `scripts/Start-RemotePhoneTest.ps1`, `scripts/remote_phone_qual.py`, `docs/phase-4/REMOTE_SETUP.md`. Changed: `pyproject.toml`, `uv.lock` (`cryptography`). |
| Tests | T01–T04, T07, T08, T10, T12, T13, T15, and T16 again with Tailscale running. Mobile data, sleep and wake, battery and 10-minute stream tests. |
| Exit | 2a: attestation digest identical before and after. 2b: only the paired phone connects, only to TCP 443; an open stream closes within 2 seconds of revocation; no Serve setting remains after off, expiry, core crash or power loss. |
| Owner action | Create the Tailscale account with MFA, turn on device approval, name the laptop `studio`, and approve only this laptop and this phone. The company laptop never joins. |
| Rollback | ADR rollback steps. **If attestation changes, uninstall and stop.** |

### Stage 3 — Read-only view and Emergency Stop

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2026-12-28).** Phone tests passed (`phone-test-20261228-091617.json`, `phone-test-20261228-102357.json`). Owner decisions (verbatim): `Laptop asleep, phone opened again: passed`; `Date of that check: 2026-12-28`; `Stage 3: I ACCEPT IT`; `DNS and file sharing risks: stay accepted for Stage 4 tests with invented data only: YES`. Unperformed checks remain `NOT RUN` (second device, power cut, two days of battery). Synthetic data only: [P4_STAGE3.md](P4_STAGE3.md). |
| Scope | Chats, task and workflow status, reduced system status, Emergency Stop, time left with warnings, offline page. |
| Files | New: phone entry in [frontend](../../frontend/), offline service worker. Changed: core remote operations. |
| Tests | T06, T17. Emergency Stop: from the phone during a running mock task, twice in a row, with an expired session, and while other limits are reached. Reset refused. Nothing but the app shell stored on the phone. |
| Exit | On mobile data, Emergency Stop takes effect within 3 seconds of reaching the laptop. "Laptop offline" appears after a cold open with the laptop asleep. |
| Rollback | Disable Stage 3 operations. |

### Stage 4 — Messages, streaming and reconnect

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2026-12-29).** Phone test `phone-test-20261229-014520.json` passed. Owner decisions (verbatim): `Stage 4: I ACCEPT IT`; `DNS and file sharing risks stay accepted for Stage 5 tests with invented data only: YES`. Of the exit row below, the real phone showed one lost connection with the message exactly once. The 20 disconnects and the cloud provider were **simulated**, no local model was used, and no live message was sent. Details and known limit: [P4_INTEGRATION.md](P4_INTEGRATION.md#stage-4-is-accepted-2026-12-29). Remote access is OFF. |
| Scope | C3, C4 for chats. New chat, rename, send, stop, stream, resume. Passkey for cloud messages. |
| Files | [services.py](../../src/ai_assistant/api/services.py), [events.py](../../src/ai_assistant/api/events.py), phone chat page. |
| Tests | T08. Connection dropped before, during and after a send gives exactly one message. Another device cannot use the consent. `/task` and voice leases refused. Budget refusal looks the same as on the laptop. |
| Exit | 20 forced disconnects with no duplicate or lost message. Mock and local models first; one capped live message only with separate approval. |
| Rollback | Disable Stage 4 operations. Stage 3 keeps working. |

### Stage 5 — Start tasks, approve and reject

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2026-12-30), for the phone test with invented data only.** Phone test `phone-test-20261230-004143.json` passed. Owner decision (verbatim): `Stage 5: "I ACCEPT IT, for the phone test with invented data only. My ordinary Studio stays at Stage 4."` The coding agent, the search, the AI provider and the action of a task were **simulated**. Of the exit row below, the 50 races were tested only with the software phone; on the real phone, the laptop decided first once. Still open, not accepted: real API keys (ADR-0011), one real coding run with Codex, one real search with a summary. Details: [P4_STAGE5.md](P4_STAGE5.md#stage-5-is-accepted-2026-12-30). |
| Gate | **Owner decision on the ADR-0011 cloud-credential process.** If it is built, it is its own stage first. Owner, 2026-12-29 (verbatim): `API keys stay in the laptop's core for Stage 5, with low spending limits at the providers: NOT DECIDED YET`. So the gate stays closed for real keys, and `STAGE_5_LOCKED` in [controller.py](../../src/ai_assistant/remote/controller.py) keeps the ordinary Studio at Stage 4. Owner, 2026-12-29 (verbatim): `Stage 5 may be turned on only for the phone test, with invented data and invented keys, in the disposable test environment. In the ordinary Studio it stays off, also without any key. The decision about real keys (ADR-0011) is still open.` See the [amendment](../adr/0017-phase4-remote-access.md#stage-5-only-for-the-phone-test-2026-12-29). |
| Scope | C2, rest of C4. Tasks, coding proposals, research, workflows, approvals with full details. |
| Files | [approvals.py](../../src/ai_assistant/tools/approvals.py), [workflow.py](../../src/ai_assistant/coding/workflow.py), [workflow_routes.py](../../src/ai_assistant/api/workflow_routes.py), phone approval pages. |
| Tests | T09, T17 with real tasks. Phone and laptop show the same fields. Expired, changed, reused and rejected approvals. Apply, rollback and deletion refused. Emergency Stop during a phone-started task. |
| Exit | 50 phone and laptop races each give one decision. The full coding flow works with the patch applied on the laptop. |
| Rollback | Disable Stage 5 operations. Pending approvals stay on the laptop. |

### Stage 6 — Installable app, then notifications and phone voice if approved

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2027-01-01), with invented data only.** Short run `phone-test-20270101-085142.json` (SHA-256 `5f9af9c3…42a5`) passed (app installed in its own window without address bar, icon, pairing, sign-in, revocation 0.06 s, "Laptop offline", app removed; 32 steps reused from failed `phone-test-20270101-021831.json` with `not_known` app-vs-Chrome caveat; step L from `phone-test-20261230-004143.json`; later-update check #10 `NOT RUN`). The owner allowed on 2026-12-28 that Chrome sends the data of the app installation to Google. No notifications and no phone voice. Remote access stays off for real data; ordinary Studio stays at Stage 4. Details: [P4_STAGE6.md](P4_STAGE6.md). |
| Scope | Manifest and icon. Notifications and phone voice each need their own owner decision first. |
| Files | Phone manifest, gateway security policy. The policy on port 8000 does not change. |
| Tests | T06 again. Install, update and remove. No API reply stored. If approved: notification has no content; phone audio follows existing retention rules. |
| Exit | Installed app passes all Stage 3–5 phone checks. |
| Rollback | Remove the manifest. The browser page keeps working. |

### Stage 7 — Security tests on the real phone and final acceptance

| | |
| --- | --- |
| Status | **ACCEPTED (owner, 2027-01-01), with invented data only.** Owner decision (verbatim): `"Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."` Short run `phone-test-20270101-085142.json` (SHA-256 `5f9af9c3…42a5`) passed (`revoked` 0.06 s; Serve gone 0.4, 0.21, 0.14, 0.12 and 0.22 s; `powershell_before_stop_process` 0.58 s); Tailscale two-step sign-in, device approval and only two machines all yes; rollback passed (gateway removed, Codex digest unchanged `6252f5e2…9377`, old chat opens in Studio, Remote access says "Not installed"); lost laptop rehearsal `PARTLY DONE` (Tailscale page checked; other pages `NOT CHECKED`, accepted by owner); second device and power cut `NOT RUN` (accepted by owner); BitLocker stays off (risk accepted). Still open before real data is allowed: DNS and file sharing risks, real API keys with Stage 5, second device test, disk encryption, one real coding run, one real search with a summary, and two days of battery use. Full record: [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md). |
| Scope | All tests T01–T17 on the final build, rollback rehearsal, documents. |
| Files | New: `docs/phase-4/P4_ACCEPTANCE.md`. Updated: requirements, threat model, roadmap. |
| Exit | Acceptance checklist complete. No open high or critical finding. |
| Rollback | Remote stays off. |

## Security tests

| ID | Test |
| --- | --- |
| T01 | Unlocked phone: idle limit ends the session; spend, code and approval ask for the passkey; revoke works. |
| T02 | Copied cookie without the device key is refused. |
| T03 | An extra device with the owner's Tailscale login is refused by device approval. After it is approved on purpose for the test, it is still refused by our passkey and device-key checks. This also stands in for a device added by a compromised control plane. A false `studio` machine cannot be tested safely and stays an accepted risk. |
| T04 | From a second device on the network, all ports fail. From the phone, all ports except 443 fail. |
| T05 | A normal local program cannot open the pipe or gain access with forged `Tailscale-User-Login`. |
| T06 | Script payloads in chat, web results, file names, diffs and errors do not run on the phone. |
| T07 | Requests from another website, or with a wrong origin or missing CSRF value, are refused. |
| T08 | Repeated, reordered and old requests have no second effect. |
| T09 | Phone and laptop decide at the same moment: one wins, the other sees the result. |
| T10 | Any other host name, IP address or `localhost` is refused by the gateway. |
| T11 | A test gateway sending invented operations, devices or approvals is refused by the core. |
| T12 | 100 failed remote sign-ins do not stop or slow laptop sign-in. |
| T13 | A request with the Funnel header is refused, and remote will not start when Funnel is configured. Funnel is never actually enabled. |
| T14 | After restart, remote is off. The lost-laptop steps are rehearsed. Disk encryption state is recorded. |
| T15 | Serve is enabled only after the gateway check, and disabled before the gateway stops. Repeated for off, expiry and core shutdown. End the gateway, the core and the Serve command by force; cut power once; plant a leftover background Serve setting before core start. While remote is on, another program cannot take the port. After a gateway crash, Serve is gone within 2 seconds, and a test program that takes the port triggers the warning and phone revocation. If Serve cannot be disabled, the gateway keeps the port and refuses everything. |
| T16 | From the gateway account, connections to 11434, 8000, the Codex broker port (49871) and one outside address all fail, on IPv4 and IPv6. A test listener is running on each local port, so a refusal proves the block. The same connections from the owner's account succeed. The gateway account cannot change Serve. DNS and file sharing attempts are recorded. The Codex attestation digest is unchanged. |
| T17 | With a shortened test clock: warnings appear at 30 and 5 minutes; remote ends on time, including after sleep; running work continues; phone Emergency Stop is refused after expiry and laptop Emergency Stop works; the phone cannot start work that could outlast the period or extend the time. After a core restart and a Windows reboot, remote stays off and phone-started work that had not begun is cancelled. |

## Effort

Relative size only (ASSUMED). There is no measured basis for dates.

| Stage | Size | Main reason |
| --- | --- | --- |
| 1 | L | Service account, network block, pipe security, full permission tests |
| 2 | L | Passkey, pairing, Serve order and crash tests, real phone and attestation tests |
| 3 | M | New phone view, mostly existing data |
| 4 | M | Retry safety and reconnect |
| 5 | L | Two approval formats, race tests. XL if the credential process is built. |
| 6 | S | M or L if notifications or voice are approved |
| 7 | M | Real-phone testing |

## Acceptance checklist

The full evidence, simulated parts and accepted `NOT RUN` items are in [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md). Unchecked items below remain partially simulated or `NOT RUN` as noted (never marked proven where not run).

- [x] C1 was fixed before Stage 1.
- [x] Owner accepted ADR-0017 in writing, including the ADR-0011 decision for Stages 2–4. Stage 5 was accepted on 2026-12-30 for the phone test with invented data only, and Phase 4 was accepted on 2027-01-01 with invented data only; real API keys with Stage 5 still need a decision.
- [x] All 66 API operations match the table; unlisted operations are denied. *(71 total including the 5 laptop-only remote control routes. Since 2027-01-01: 75, with the 4 laptop-only computer control routes.)*
- [x] Remote is off after every start, and the laptop passes its full tests with remote off. *(Preserved `1,692/0/1` + post-hardening focused `221/0/0` + real-Windows `OwnerLifecycle` + final build `2,763/0/2`.)*
- [x] No public address reaches the laptop; Funnel is absent. *(Proven in S2–S6, `phone-test-20270101-085142.json`.)*
- [x] MFA and device approval are on. Only this laptop and this phone are approved. *(Owner verified all three "yes" in `phone-test-20270101-085142.json`.)*
- [ ] Only the paired phone reaches the gateway, and only on TCP 443. *(Proven for the paired phone in S2–S6; second-device test `NOT RUN`, accepted by owner on 2027-01-01; simulated only.)*
- [ ] No Serve setting remains after off, expiry, crash or power loss. *(Proven in `phone-test-20270101-085142.json` for off `0.4 s`, gateway crash `0.21 s`, Serve end `0.14 s`, core crash `0.12 s`, expiry `0.22 s`; power cut `NOT RUN`, accepted by owner on 2027-01-01.)*
- [x] The gateway account cannot read keys, database, vault or `.env`, and cannot open any direct network connection. *(Stage 1B real Windows and S2–S6; residual `Dnscache` DNS and anonymous kernel SMB transport accepted for invented data only — open before real data is allowed.)*
- [x] Codex attestation passes with the same digest, with the network block installed and Tailscale
      connected. *(`6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, unchanged in S2–S6 and after rollback.)*
- [x] Phone Emergency Stop works before any remote work is enabled; reset is laptop only. *(Verified on real phone in accepted Stage 3, `phone-test-20261228-102357.json`, and Stage 5 / `021831`.)*
- [x] The phone shows the time left and warns that remote Emergency Stop ends with it. Time is never
      extended silently. *(Verified on real phone in accepted Stage 3, `phone-test-20261228-102357.json`.)*
- [ ] Phone approvals show the same details, work once and expire; the first decision wins. *(Same details, once and laptop-first proven on real phone in S5 / `021831`; expiry proven simulated only.)*
- [x] Revoking the phone closes open streams within 2 seconds. *(0.06 s in `phone-test-20270101-085142.json`, 0.17 s in S5, 0.55 s in S4.)*
- [ ] 20 forced disconnects cause no duplicate message, task or approval. *(20 disconnects simulated only; on the real phone, one lost message in S4 and one lost proposal in S5 / `021831`.)*
- [ ] The phone stores no chat text, approvals or API replies. *(Proven simulated in real Chrome on the laptop, including installed app.)*
- [ ] Remote failures cannot lock the owner out of the laptop. *(Proven simulated only.)*
- [ ] T01–T17 pass, on the real phone where a phone is involved. *(Accepted with limits on 2027-01-01 for invented data only; lost laptop rehearsal `PARTLY DONE` — Tailscale checked, other pages `NOT CHECKED` and accepted; second device and power cut `NOT RUN` and accepted by owner; BitLocker off and accepted; see [P4_ACCEPTANCE.md](P4_ACCEPTANCE.md).)*
- [x] $27 ceiling and $3 reserve unchanged; no new paid service.
- [x] Rollback rehearsed; laptop and Codex work afterwards. *(Passed on 2027-01-01: `Remove-RemoteGateway.ps1` removed the gateway, Codex digest stayed unchanged `6252f5e2…9377`, an old chat opens in Studio, and Remote access says "Not installed".)*

**Still open before real data is allowed:** DNS and file sharing risks, real API keys with Stage 5, the second device test, disk encryption (BitLocker), one real coding run, one real search with a summary, and two days of battery use.
