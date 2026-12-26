# Phase 4 Stage 1 — Remote gateway

**Status: STAGE 1 ACCEPTED — READY FOR STAGE 2 (owner, 2026-12-26; provisional residual-risk
acceptance for controlled Phase 4 development and synthetic connectivity testing only).**
Reassess the residual DNS Client and kernel SMB exposures before production remote access to
sensitive data. *(Note, 2026-12-26: this file describes Stage 1. Tailscale 1.106.6 was installed later the
same day, and Stage 2 is in [P4_STAGE2.md](P4_STAGE2.md). The Codex digest did not change.)* At the end of
Stage 1, Stage 2 had **not** started; Tailscale was **not** installed; remote access was
**OFF**. The design is [ADR-0017](../adr/0017-phase4-remote-access.md); the stages are in the
[plan](P4_IMPLEMENTATION_PLAN.md). Stage 1A built and tested without administrator rights. Stage 1B
installed, hardened, and qualified the real Windows service below.

## Progress

- [x] Part 0: acceptance recorded
- [x] Part 1: questions settled by experiment
- [x] Part 2: build
- [x] Part 3: tests
- [x] Part 4: self-review
- [x] Final report
- [x] Fixes before installation (2026-12-26)
- [x] Stage 1B: setup on the laptop (owner)

## Part 1 answers

Every result below was run on `DESKTOP-3COFRHD` on 2026-12-26 from the owner's normal, non-administrator
account, unless it says UNKNOWN.

### a. Python runtime

**Answer.** The gateway gets its own copy of CPython 3.12.16 in its own folder, with a `._pth` file that
fixes the search path. It uses the Python standard library plus one package, `h11` 0.16.0, which is
already in `uv.lock`. It cannot use the project's `.venv`, because that starts a Python inside the
owner's profile. The staging script writes a list of SHA-256 values for every file, and the installer
checks them after copying.

**Evidence.**
- `.venv\pyvenv.cfg` points to `C:\Users\Ahmad\AppData\Roaming\uv\python\...`. The project folder allows
  only Administrators, SYSTEM and the owner.
- `uv pip install --offline --require-hashes` accepted `h11` with the hash from `uv.lock` and refused a
  changed hash. No download was made.
- `uv.lock` does not contain a hash for Python itself. The file list records what was staged; the
  original download was checked by `uv` when it was installed.

### b. Windows service

**Answer.** `ctypes` calls the Windows service functions directly. `pywin32` is not needed. The gateway
uses threads, not `asyncio`.

**Evidence.**
- `StartServiceCtrlDispatcherW` called through `ctypes` outside a service returned error 1063, the
  documented result. Running as a real service is UNKNOWN until 1B.
- Creating an `asyncio` loop on Windows connected to `127.0.0.1`. The network block would refuse that
  connection, so an `asyncio` gateway could not start.

### c. Peer identity

**Answer: how the core proves the gateway.** All of these must hold:
1. The pipe's permission list contains one entry: the service's own SID,
   `S-1-5-80-737881787-681405374-4183304525-80416743-1599490188`. It is calculated from the service name,
   so there is no setting to change.
2. The process at the other end of the pipe is the process Windows reports for that service, checked
   before and after step 3.
3. After the first bytes arrive, the core briefly takes the client's identity and reads its SID. It must
   be the service SID.

**Answer: how the gateway proves the core.** It reads the owner recorded on the pipe itself. That needs
only `READ_CONTROL` on the pipe, not access to the owner's process. Windows lets only the owner or an
administrator put the owner's SID there. The expected SID is in a file in the gateway folder that only
administrators can write.

**Evidence.**
- With the service-only permission list, a normal program running as the owner was refused (error 5).
- The core read the client's SID through the pipe. The client allowed identification only. A client that
  hid its identity was refused (error 1347).
- The client read the pipe's owner correctly. Creating a pipe with someone else as owner failed
  (error 1307).
- `OpenProcess` was refused for four Windows services, but their process IDs were readable. This is why
  the check uses the pipe and not the process.
- UNKNOWN until 1B: reading the SID of a real service account from the owner's account.

### d. One pipe, many requests

**Answer.** The remote pipe has its own code and does not change
[ipc.py](../../src/ai_assistant/desktop/ipc.py).

| Topic | Rule |
| --- | --- |
| Frame | 4-byte length, then strict JSON, at most 64 KiB. Each direction counts from 1. A repeated, missing or reordered number closes the pipe. |
| Request ID | Chosen by the gateway, always rising. A reused ID closes the pipe. |
| Large replies | 40 KiB pieces, numbered. At most 2 MiB in total. |
| Backpressure | The core may send 4 pieces, then waits until the gateway has passed one to the phone. After 10 seconds without progress it drops that request only. |
| Order | Two outgoing queues. Heartbeats, errors and Emergency Stop replies always go before other data, so they wait for at most one frame. |
| Emergency Stop | Has its own connections in the gateway and its own worker in the core. |
| Heartbeat | Every 0.5 s. After 2.5 s without one, the gateway refuses everything. After 5 s, the core turns remote off. Time asleep is not counted. |
| Cancel | Either side can end one request without affecting others. |

Reading and writing use separate threads, so a blocked write cannot stop an incoming Emergency Stop.

### e. Network block (WFP)

**Answer.** Own provider, own sublayer, two filters, both blocks: outgoing IPv4 and IPv6 for the service
SID. Sublayer weight `0x4A17`. No permits and no "hard" flag.

**Evidence.**
- The Codex sublayer is at `0xFFFC`. Its installer accepts `0xFF00`–`0xFFFE` and refuses if a **higher**
  sublayer has filters of this kind. `0x4A17` is below the whole range, so a Codex reinstall is not
  affected.
- Read-only Codex check before any change: verified, digest
  `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`. 1B must get the same digest.
- The user condition was tested with the Windows access check: it matched the account it named and no
  other.
- UNKNOWN until 1B: the filter working in the real firewall.

### f. The 12-hour clock

`QueryInterruptTime` counts sleep. This laptop showed 350.66 hours since start, of which 116.79 awake.
Remote ends when this clock or the normal clock reaches the limit, whichever is first. Changing the
Windows time can therefore only shorten the period.

## Part 2: what was built

| Part | Where |
| --- | --- |
| Permission table (66 rows), identity rules, limits, pipe, on/off control | [remote/](../../src/ai_assistant/remote/) |
| Gateway process | [gateway/](../../src/ai_assistant/gateway/) |
| Laptop control | [remote-access/](../../frontend/src/app/features/settings/remote-access/), `GET /api/v1/remote`, `POST /api/v1/remote/power` |
| Setup, removal, account check | [Install](../../scripts/Install-RemoteGateway.ps1), [Remove](../../scripts/Remove-RemoteGateway.ps1), [Test account](../../scripts/Test-RemoteGatewayAccount.ps1) |
| Staging script and network helper | [build_remote_gateway.py](../../scripts/build_remote_gateway.py), [Program.cs](../../native/remote-policy-enforcer/Program.cs) |

### Design choices

- The core creates a new random pipe name for every start and passes it to the service.
- A phone request becomes channel `remote` only in [link.py](../../src/ai_assistant/remote/link.py). Every
  route on port 8000 refuses that channel.
- Without a device, the status answer is only `{"connected":true}`. The time left is shown at the laptop.
- Only the process that owns port 8000 controls the service.
- Turning on fails unless the gateway proves that it cannot reach port 8000 over IPv4 and IPv6. A closed
  port does not count as proof.
- If the core stops, the gateway refuses everything, keeps its port for 30 seconds, then ends.
- Host and Origin are loopback values. Stage 2 replaces them with the private-network name.
- Setup adds the network block before the service, and removal takes it away after the service. The
  gateway never exists without its block.
- A repeat setup run only checks. To update, remove first and then install.
- Staging, setup and removal have no option that changes an identity, port or stage.

## Part 3: test results (2026-12-26)

REAL WINDOWS means real pipes, processes, ports, clocks and scripts, run as the owner's normal account.
**The owner's account stood in for the service account, except where the test uses the real service SID.**

| Tests | REAL WINDOWS | SIMULATED | Failed |
| --- | --- | --- | --- |
| Permissions (all 66 rows at every stage) | 0 | 109 | 0 |
| Pipe | 19 | 18 | 0 |
| Gateway and Emergency Stop | 9 | 0 | 0 |
| On, off, expiry, crash, hang | 13 | 2 | 0 |
| Setup tools, runtime, service wrapper, remote off | 12 | 5 | 0 |
| **Total: 187 passed** | **53** | **134** | **0** |

| Regression | Result |
| --- | --- |
| Full offline suite, once, including the 187 above | 1,607 passed, 0 failed, 56 skipped |
| Browser and launcher tests from those 56, with the local fixture on | 51 passed |
| Angular tests (backend simulated) | 102 passed, 4 of them new |
| Angular build and type check | Passed. Warning: global styles are 2 kB over their budget; this change adds no styles. |
| Ruff and mypy | Clean |
| Format | Clean for every changed file. One older, unchanged file is not formatted: `scripts/build_codex_policy_enforcer.py`. |
| Codex attestation, read-only | Verified, same digest as before |

**NOT RUN**

- 4 tests that need port 8000, which the running assistant was using: `test_ui_retrieval_research.py:578`,
  `test_research_synthesis.py:703`, and `test_local_launcher.py:325` (2 cases).
- 1 test that does not apply to this laptop (Git location).
- Real setup, repeat setup, rollback after a failed setup, and removal. Only `-WhatIf` ran. The setup
  script's folder and file checks also ran on an ordinary test folder.
- The gateway as a real service, the network block in the real firewall, and what the service account can
  open. These are Stage 1B.

## Part 4: self-review

### Fixed

| Severity | Finding | Fix |
| --- | --- | --- |
| High | Four slow connections could hold every place reserved for Emergency Stop. | A place counts as used only while a complete request is being answered. A test fails on the old code. |
| High | A busy core could delay turning remote off, because both used the same worker threads. | The remote control has its own threads. |
| Medium | One 9,000-byte header block passed the 8 KiB limit. | The total size is checked. |
| Medium | A gateway that ignores the stop request would have blocked removal. | Removal ends the process after 15 seconds. |

### Open, with reasons

| Severity | Finding | Reason |
| --- | --- | --- |
| Medium | Windows may look up internet names for the blocked account through its own DNS service. A taken-over gateway could leak small amounts of data. | UNKNOWN until 1B, which tests it. Blocking it means changing a shared Windows service. |
| Medium | A program running as the owner could start the gateway with its own pipe. | It would already have the owner's files. ADR-0017 does not protect against that. |
| Low | A local program can use up the gateway's general limits, so the phone gets "try later". | Emergency Stop has its own places. A very fast flood of new connections could still delay it. |
| Low | A taken-over gateway could listen on other addresses. | The block covers outgoing connections only, as the ADR says. Windows Firewall blocks incoming programs by default (ASSUMED). |
| Low | The service account can create files in the root of `D:\`, because Windows allows that for all accounts. | No project file is affected. Changing drive permissions is outside this stage. |
| Low | `uv.lock` has no hash for Python itself. | The staged files are listed with hashes and checked after copying. |
| Low | If the service also fails to stop, a later status check can replace the "port was taken" warning. | The event stays in the audit log and the phone stays revoked. |
| Info | Emergency Stop at the laptop does not turn remote off. | The ADR does not ask for it. The owner can decide in Stage 3. |

## Fixes before installation (2026-12-26)

| # | Problem | Fix |
| --- | --- | --- |
| 1 | **Blocker.** Python turns Windows error 10013 into `errno` 13. The gateway read `errno`, so a working network block was reported as "error" and remote access could never turn on. | [probe.py](../../src/ai_assistant/gateway/probe.py) reads `winerror`. The new test failed on the old code. Only 10013 counts as blocked; 10061, a timeout and an open port do not. |
| 1 | The same kind of mistake in the account check: a file that was only locked (error 32) was reported as "denied". | [The probe](../../scripts/remote_account_probe.py) opens files through Windows directly and uses the raw code. No other case was found in the remote and gateway code. |
| 2 | "Access denied" from `\\127.0.0.1\C$` was reported as "denied", although the file server had answered. | Results are OPENED, REACHED, NOT REACHED or INCONCLUSIVE, with the raw code. OPENED fails. REACHED and INCONCLUSIVE need an owner decision and are never a pass. NOT REACHED counts only if file sharing is running on the laptop. |
| 3 | Missing files were skipped without a word. | Each one is listed as NOT TESTED. The project folder, data folder, `.env`, main database and owner vault are required; if one is missing, the result is INCOMPLETE. |
| 4 | Windows does not start a new scheduled task on battery power by default. | The temporary task may start and continue on battery. |
| 5 | A failed clean-up hid the original setup error. | Both are shown, the original first. |
| 5 | Removal stopped if setup was interrupted before the network helper was copied. | See below. |

**Removal after an interrupted setup.** Setup writes `verified.sha256` only after it has checked every
copied file. Removal runs the installed helper only if that file exists, the file list and helper still
match it, and only SYSTEM and Administrators can change them. Otherwise it reads Windows' own list with
`netsh wfp show state`, which changes nothing. If that list does not prove that the block is gone,
removal still deletes the service and folder, then ends with an error: "STILL PRESENT" or "NOT PROVEN to
be gone". To recover, run setup completely and then removal again.

**New limits**

- The format of the `netsh` list was not seen on this laptop, because the command needs administrator
  rights. An unexpected format gives "NOT PROVEN", never a false "gone".
- The account check uses the default database location. If `.env` moves the database, the result is
  INCOMPLETE, or an old file is tested. The script does not read `.env`.
- The new scripts ran only with `-WhatIf`. Their decisions were tested on temporary folders and with
  made-up results.

**Tests after these fixes:** 208 remote tests passed, 0 failed: 57 REAL WINDOWS and 151 SIMULATED. These
replace the 187 in Part 3. Ruff, format of the changed files and mypy are clean. The syntax check and
`-WhatIf` of all three scripts passed on PowerShell 5.1 and 7. The full suite was not repeated.

## Differences from the ADR, plan and work order

- `ipc.py` and `config.py` were not changed, although the plan listed them. The remote pipe has its own
  code, and there is no setting to weaken.
- The laptop control adds two routes, so the application now has 68 API operations. The 66 rows are
  unchanged. Both new routes are laptop only, and a test names them.
- Added: the core turns remote off after 5 seconds of silence from the gateway.
- A core that hangs briefly and recovers does not turn remote off. The gateway refuses requests meanwhile.
- "Cancel phone-started work after a restart" waits for Stage 4, because no such work can exist yet.
- Added for 1B: a script that proves what the service account cannot do.

## Stage 1B steps

Start only after Stage 1A is accepted. "Admin" means PowerShell opened with **Run as administrator** from
the owner's own account.

| # | Step | Admin |
| --- | --- | --- |
| 1 | Record the Codex digest with the command below. | No |
| 2 | `.venv\Scripts\python.exe scripts\build_remote_gateway.py` and keep the printed `ManifestSha256`. If `vendor\remote-gateway` exists, see below first. | No |
| 3 | `.\scripts\Install-RemoteGateway.ps1 -WhatIf`, then read the list. | No |
| 4 | `.\scripts\Install-RemoteGateway.ps1 -ManifestSha256 <value>` | **Yes** |
| 5 | Run step 4 again. Expected: "Already installed and correct." | **Yes** |
| 6 | `.\scripts\Test-RemoteGatewayAccount.ps1` with the assistant and Ollama running. Expected: PASSED. **FAILED or INCOMPLETE: roll back or correct it, and do not continue. OWNER DECISION NEEDED: stop until the owner decides about file sharing.** | **Yes** |
| 7 | `sc.exe config AIAssistantRemoteGateway start= demand`. Expected: error 5, access denied. | No |
| 8 | Record the Codex digest again. **If it changed, roll back and stop.** | No |
| 9 | Build the frontend (`npm run build` in `frontend`), restart the assistant, then turn remote on and off in Studio settings. | No |
| 10 | Restart the assistant while remote is on. Expected: off, and nothing on port 8444. | No |
| 11 | Run the 4 port-8000 tests with the assistant stopped. | No |

**If `vendor\remote-gateway` already exists,** it holds older code and must not be installed. The build
script never deletes or overwrites it. Move it aside, then run step 2:

```powershell
Rename-Item vendor\remote-gateway "remote-gateway.old-$(Get-Date -Format yyyyMMdd-HHmmss)"
```

Use only the new `ManifestSha256`; any earlier value is invalid. Delete the old folder after setup has
passed. On 2026-12-26 the folder did not exist.

**Rollback:** `.\scripts\Remove-RemoteGateway.ps1` (**admin**), then record the Codex digest again. It is
safe to repeat, also after an interrupted setup. A failed setup runs it automatically. If it ends with
"STILL PRESENT" or "NOT PROVEN", the rollback is not complete.

Codex digest (read-only):

```powershell
.venv\Scripts\python.exe -c "from pathlib import Path; from ai_assistant.coding.codex_sandbox import verify_codex_runtime_attestation as v; r = v(repo_root=Path.cwd(), codex_exe=Path.cwd()/'vendor/codex/rust-v0.179.0/codex.exe', enforcer_exe=Path.cwd()/'vendor/codex-policy-enforcer/CodexPolicyEnforcer.exe'); print(r.eligible, r.wfp_policy_digest)"
```

## Stage 1B: Real-Windows Hardening, Qualification, and Closure (2026-12-26)

### 1. Checkpoint 1 forensics and Option 1 hardening

- **Checkpoint 1 (old Virtual Service Account, `2026-12-26T06:33Z`, preserved in
  `artifacts/p4-stage1b/admin-qualification.json`):** direct protected files and all tested direct
  TCP connections failed/blocked, and zero SMB privilege escalation occurred (`.env` and synthetic
  `.env`-ACL canary returned `REACHED 5`). However, the old virtual service account opened all 5
  default shares (`C$`, `D$`, `ADMIN$`, `Users`, `IPC$`) and `gateway.json` SMB read via machine
  credentials, and `D:\` root was writable.
- **Option 1 hardening (owner-approved):** switched `AIAssistantRemoteGateway` to
  **`NT AUTHORITY\LocalService` + `SERVICE_SID_TYPE_RESTRICTED`** (`ServiceSidType = 3`,
  `S-1-5-80-737881787-681405374-4183304525-80416743-1599490188` + `S-1-5-33`,
  `SeChangeNotifyPrivilege` only, anonymous SMB credentials). Folder ACL, pipe DACL, WFP filters,
  and service DACL remain strictly scoped to the per-service SID (**zero** broadening to other
  `LocalService` processes). `winpipe.py` resolves `LocalService` callers to the per-service SID
  only when `S-1-5-33` and exactly one enabled, non-deny-only `S-1-5-80-<5 parts>` SID are present
  in both `TokenGroups` and `TokenRestrictedSids`.

### 2. Independent security review and remediations

Fresh-context `gsd-code-reviewer` audit verdict: **`CONDITIONAL PASS` (`0` Critical, `0` High, `3`
Medium, `7` Low, `7` Info)** — verified zero ACL/DACL/WFP broadening, Codex digest unchanged, and
non-waived residual DNS/SMB reporting.

| Finding | Status | Fix |
| --- | --- | --- |
| **M-01** — Missing Win32 token buffer bounds check before `from_address()` | **FIXED** | Added `_check_token_buffer_bounds()` / `_check_buffer_bounds()`, length & null-SID checks in [winpipe.py](../../src/ai_assistant/remote/winpipe.py) and [remote_account_probe.py](../../scripts/remote_account_probe.py). |
| **M-02** — Optional `-ProbeSha256` pinning | **FIXED** | Made `-ProbeSha256` mandatory whenever not `-WhatIf` (including `-Mode AdminProbe`) in [Test-RemoteGatewayAccount.ps1](../../scripts/Test-RemoteGatewayAccount.ps1) and [Invoke-RemoteGatewayQualification.ps1](../../scripts/Invoke-RemoteGatewayQualification.ps1). |
| **M-03** — Top-level-only reparse check before recursive deletion | **FIXED** | Added non-following `Assert-NoReparseInTree` before `Remove-Item -Recurse` in `Test-RemoteGatewayAccount.ps1`, [Install-RemoteGateway.ps1](../../scripts/Install-RemoteGateway.ps1), and [Remove-RemoteGateway.ps1](../../scripts/Remove-RemoteGateway.ps1) (and before copying each `$StagePath` item). |
| **L-01..L-06, I-05** — Related hardening | **FIXED** | `ERROR_INSUFFICIENT_BUFFER` (`122`) retry handling (L-01); deny-only filter on `TokenRestrictedSids` (L-02); bounded async stdout/stderr drain + `WaitForExit(5000)` + `Dispose()` (L-03); `GetFullPath()` + `Assert-NoReparseInParents` on sibling scripts and reports (L-04); admin-only fixed `git.exe` path & `%SystemRoot%\System32` paths for `icacls.exe`/`sc.exe` (L-05); random `secrets.token_urlsafe(32)` disposable token (L-06); explicit `--remote-debugging-address=127.0.0.1` for Chrome CDP (I-05). |
| **L-07, I-01..I-04, I-06..I-07** — Hygiene/notes | **DOCUMENTED** | Scoped single-file `-ExecutionPolicy Bypass` (L-07); explicit residual-risk notes, `owner-lifecycle.json` metadata notes, and `LocalService` IL / capability SID documentation. |

### 3. Final real-Windows qualification (post-hardening)

- **`ReinstallAndProbe` (`2026-12-26T09:08:44Z`, `artifacts/p4-stage1b/admin-reinstall-qualification.json` & `account-probe-option1.json`):**
  - Staged manifest: `ManifestSha256 64350F15F3B8D02D82AC1686B8143CB1DA03890A2B8F712F8F4F6741E1D08E0E` (`479` files, `17.0` MB).
  - Probe hash: `ProbeSha256 BB142CF062E80713A608B15B56A9D44D796345C10DF43AB1E062E5EE5E5CC0DC`.
  - Rollback verified -> Codex digest unchanged -> Option 1 installed (`NT AUTHORITY\LocalService`, `ServiceSidType = 3`) -> repeat-install idempotency (`Already installed and correct.`) -> WFP verified (`verified: true, filters: 2`) -> probe `0` failures, `0` untested, `23` owner-decision items, `0` unrelated service drifts, `ServiceStopped=true`, `ImageRestored=true`, `CheckFolderRemoved=true`, probe exit `2` (solely for provisional DNS/SMB below).
  - Real probe token: `is_restricted=true`, `is_write_restricted=true`, `is_elevated=false`, `SeChangeNotifyPrivilege` only, `restricted_sids` contains only `SERVICE_SID`, `S-1-1-0`, LogonSessionId, and `S-1-5-33`.
  - Direct files (`7`), `installed_write`, `write_restriction_checks` (`d_root_create`, `localservice_profile_create`), and synthetic direct canary checks: **all `denied`**.
  - All `5` SMB shares (`C$`, `D$`, `ADMIN$`, `Users`, `IPC$`), `10` indirect UNC paths, `installed_smb_write`, `smb_credential_proof` (`gateway.json`), `synthetic_share`, and `3` synthetic SMB checks: **all `REACHED 5` (Access Denied, anonymous only)**.
  - All `10` direct TCP connections (incl. TCP `445` v4/v6 and live reachable ephemeral loopback listeners `127.0.0.1:52829` / `::1:52830`): **all `blocked` (`WSAEACCES 10013`)**.
- **`OwnerLifecycle` (`2026-12-26T09:10:42Z`, `artifacts/p4-stage1b/owner-lifecycle.json`):**
  - `sc.exe config AIAssistantRemoteGateway start= demand` under normal owner exited **`5` (Access is denied)**.
  - Against the real installed hardened gateway (disposable DB, mock mode): `initial_off`, `api_enable` (real Option 1 named-pipe auth + 5 remote denied checks incl. forged Tailscale header), `api_disable`, `studio_ui` (real headless Chromium Angular UI, `0` CSP violations, `0` console errors), `gateway_crash`, `graceful_shutdown_and_restart_off`, `core_abrupt_crash` (`503 REMOTE_OFF` hold then clean exit), `real_expiry` (shortened 3s period -> `"The 12-hour limit was reached."`), `no_lingering_pipes_or_listeners` — **all passed (`exit 0`)**.
  - Codex digest unchanged before and after (`6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, `eligible=true`, `7` filters, weight `65532`).

### 4. Host SMB / anonymous-share audit (read-only)

- Present shares: `ADMIN$` (`C:\WINDOWS`), `C$` (`C:\`), `D$` (`D:\`), `IPC$`, `Users` (`C:\Users`). **Zero custom shares; zero anonymous/guest/null-session share ACLs.**
- `ADMIN$`, `C$`, `D$`, `IPC$`: `Administrators`, `Backup Operators`, `INTERACTIVE` only. `Users`: `Administrators` and `Everyone` (`EveryoneIncludesAnonymous = 0`, excluding anonymous callers).
- `LanmanServer\Parameters`: `NullSessionShares` empty, `NullSessionPipes = {}`, `RestrictNullSessAccess = 1`.
- `Control\Lsa`: `RestrictAnonymous = 0` (Windows default), `RestrictAnonymousSAM = 1`, `EveryoneIncludesAnonymous = 0`.
- Unrelated Windows services (`EventLog`, `Dnscache`, `LanmanServer`, `LanmanWorkstation`, `BFE`, `MpsSvc`, `W32Time`) remained running with `0` drifts.

### 5. Automated regression & static checks

- **Preserved full consolidated suite (before M-01..M-03 hardening, not repeated unnecessarily):**
  - `uv run python -m pytest -rs` (`P104_RUN_BROWSER_FIXTURE=1`, live dispatch unset): **`1,692 passed, 0 failed, 1 skipped`** (`1120.35s`; single skip `tests\integration\test_real_git_broker.py:42: System Git for Windows is installed in Program Files.`).
  - 4 port-8000 tests: **`4 passed, 0 failed, 0 skipped`** (`43.97s`).
  - Angular: `npm run typecheck` (`0`), `npm test` (**`44` files, `102 passed`** in `12.25s`).
- **Post-hardening verification (after M-01..M-03 & L-01..L-06/I-05):**
  - `uv lock --check --offline` (`0`, `93` packages), `ruff check` (`0`), `ruff format --check` (`0`, `250` files), `mypy` (`0`, `152` source files).
  - Focused remote & stdin-policy suite: **`221 passed, 0 failed, 0 skipped`** (`231.48s`; includes real-Windows child junction test, token buffer bounds tests, deny-only `TokenRestrictedSids` test, and mandatory `-ProbeSha256` contract test).

### 6. Protected state & deferred operational notes

- `data/assistant.db` (`mode=ro`): schema `user_version = 5`, `integrity_check = ["ok"]`, `foreign_key_check = 0`, `36 SETTLED`, `model_usage` sum **`10,107` µUSD**, `budget_month_holds = 0`, `stop_latched = 0`, `billing_review_pending = 0`.
- `data/assistant.db.owner.db` (`mode=ro`): `28,672` B, SHA-256 `ba4d53d9b0fe0df1196280e1fa0440c0cbee1ec01f5a2551326cbf15368b41d5`, `integrity_check = ["ok"]`.
- `AIAssistantRemoteGateway`: `Stopped`, `NT AUTHORITY\LocalService`, `ServiceSidType = 3`, restored `ImagePath`, check folder absent, ports `8000`/`8444`/`49871` free (`0` listeners), `0` `ai-assistant-remote-` named pipes, `Tailscale` not installed *(installed later)*.
- **Provisional residual-risk acceptance (owner, 2026-12-26):**
  1. Windows DNS Client (`Dnscache` ALPC) answered `example.com` (`synthetic_dns = error 11001`).
  2. Kernel SMB transport (`mrxsmb.sys` PID `4` → local `LanmanServer`) returned `REACHED 5` (Access Denied, anonymous only, zero shares opened).
  Both are provisionally accepted **for controlled Phase 4 development and synthetic connectivity testing only** and **must be reassessed before production remote access to sensitive data**.
- **Non-blocking operational notes:**
  - Standard Windows `LocalService` tokens carry `System Mandatory Level (S-1-16-16384)` as IL label even under `SERVICE_SID_TYPE_RESTRICTED`; access is bounded by DACLs, Restricting SIDs (`SERVICE_SID`, `S-1-5-33`, `S-1-1-0`, LogonSessionId), and `SeChangeNotifyPrivilege` only.
  - Legacy virtual-account profile `C:\WINDOWS\ServiceProfiles\AIAssistantRemoteGateway` (`S-1-5-80-737881787-...`) remains loaded/locked by Windows `profsvc` until a normal reboot; its registry hive was **not** forcibly unloaded. It is inert, ACL-protected, and unused by `LocalService`.

### 7. Updated Stage 1 decision

**`STAGE 1 ACCEPTED — READY FOR STAGE 2`** (Stage 2 not started; remote access remains OFF; Tailscale not installed at that time; changes ready for owner review and commit authorization).
