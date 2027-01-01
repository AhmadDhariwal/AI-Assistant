# P3-UX-04 · Studio v2 everyday access

Scope follows [P3-04C](../phase-3/P3_04C_ACCEPTANCE.md) and [ADR 0015](../adr/0015-studio-owner-sessions.md). Use an existing provisioned Windows checkout with an up-to-date Angular production build. If the UI falls back to legacy pairing, rebuild the frontend before using owner accounts.

## Commands

From the project directory, use the portable entry point. From elsewhere, use PowerShell's call operator with the quoted absolute script path.

```powershell
.\scripts\Studio.ps1 ap-help
.\scripts\Studio.ps1 ap-setup
.\scripts\Studio.ps1 mp
# In another terminal in the checkout
.\scripts\Studio.ps1 ap-status
.\scripts\Studio.ps1 ap-status -Models
.\scripts\Studio.ps1 ap-stop
```

| Command | Behavior |
| --- | --- |
| lp | Local Direct launcher with production admission. Missing or blocked runtimes stay unavailable. |
| clp | Live cloud launcher. Existing verified configuration and destination consent apply. |
| hp | Unified launcher with the explicit hybrid profile. No automatic fallback. |
| mp | Offline mock. Separate protected data/studio-mock.db and owner enrollment. |
| ap-status | Managed mode and health. Add -Models to open authenticated Settings → Models & Providers. |
| ap-stop | Signal the managed launcher in this Windows session to follow its existing shutdown path. Check the launcher for completion. |
| ap-setup | Read-only provisioning plan. |
| ap-help | Show the command reference. |

Use `-PlanOnly` on a mode to inspect routing and `-NoBrowser` to skip browser startup. The existing standalone scripts also accept `stop` at their prompt. No PID-based stop of unrelated listeners is performed. Use one launcher at a time. The managed instance guard spans checkouts in the same Windows logon session.

## Optional shortcuts and rollback

```powershell
Import-Module .\scripts\Studio.psm1 -NoClobber -DisableNameChecking
Get-Command -Module Studio
ap-mp
# After stopping
Remove-Module Studio
```

Import is session-only. Conflicting names are skipped. In Windows PowerShell, lp, clp and mp can already be aliases. Use ap-lp, ap-clp, ap-hp or ap-mp when available, or the portable script. No profile was changed. Persistent installation requires separate explicit approval. Closing the shell or removing the module removes the shortcuts. To revert the application, revoke all sessions, stop Studio and use the earlier build. Preserve the protected owner sidecar. It is independent of application migration checksums and ledger backups.

## Owner workflow

1. Open http://127.0.0.1:8000/ from the trusted launcher. Choose **Create owner account**. Type `pair` in its terminal and enter the one-use code within 60 seconds. Choose a password of 15–256 characters.
2. Sign in with the password on subsequent visits. Standard sessions expire after eight idle hours or 24 hours overall. **Remember this device** allows up to seven days. Use only on a private Windows account. A browser profile holds one current Studio cookie. Switching databases may require signing in again.
3. Use **Settings → Owner account & devices** to identify sessions by creation time, revoke individual devices, sign out everywhere or change the password. For a forgotten password choose **Recover account** and request a fresh launcher pairing code. Both password replacement paths invalidate prior sessions.
4. Use **Sign out** for the current device. Previously approved work can continue within existing gates. Use **Emergency Stop** before leaving when work must halt. After a network failure, verify session revocation in Settings.

## Acceptance on Windows

- `npm run build`, `npm run typecheck` and `npm test` in frontend succeeded. Production bundle 430.57 kB initial. 24 tests passed across 12 files.
- `.venv\Scripts\python.exe -m pytest tests/integration/test_http_chat.py -q` passed 61 tests, including legacy bearer rotation, expiry and active SSE revocation.
- With `$env:P104_RUN_BROWSER_FIXTURE='1'` scoped to the test process, the account suite passed 3 tests covering password validation, throttling, CSRF, replay, recovery, device removal, sign-out, protected NTFS vault restart, idle and absolute expiry, and actual Chromium enrollment, remembered reload, logout and login. The isolated Chrome profile used HTTP loopback with the fixture's port mapping and a mock provider.
- Both launcher tests passed. PowerShell routing, conflict preservation, duplicate detection, graceful stop signaling and module removal ran in a path containing spaces. A managed mock launch correctly failed on occupied port 8000. A disposable checkout with port-zero binding then passed actual mock startup, health, isolated database creation and graceful stdin shutdown. The existing listener was left running.
- Reproduce with `$env:P104_RUN_BROWSER_FIXTURE='1'` in a disposable PowerShell session followed by `.venv\Scripts\python.exe -m pytest tests/integration/test_studio_account.py tests/integration/test_studio_launch.py -q`. Use a session without an active managed launcher.
- Ruff passed for the API and focused tests. Mypy passed for all 12 API files. No new dependency, SQLite ledger migration, provider qualification, paid request, Codex commissioning or profile installation. Live cloud, hybrid and Direct launches were checked by routing only. PIN and Windows Hello remain deferred.
