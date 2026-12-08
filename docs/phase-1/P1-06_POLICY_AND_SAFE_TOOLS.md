# P1-06 policy, approvals, and safe tool candidates

The registry fixes tool IDs, versions, risk, argument and result schemas, and candidate limits. Direct skills and provider output remain proposals. Policy evaluates the exact stored task, step, owner, revision, arguments and current trusted scope. A scoped grant binds the argument digest and pinned identities to one task and step revision. The scope and grant come from trusted application code.

The approval manager uses the existing SQLite records. It commits the canonical immutable snapshot, SHA-256 fingerprint and audit event together. The authenticated decision repeats the fingerprint and step version. The approval route can make the task ready or block it under the existing lifecycle. Expiry and drift remove actionability. A future shared gate can use the writer-scoped consume primitive, which writes the unique intent and consumes the exact matching approval in one transaction. The primitive launches nothing.

The Windows filesystem candidate opens each component relative to its retained parent handle. It denies reparses, non-NTFS roots, incompatible file types, ambiguous names and multiply linked files. Reads and directory enumeration use the validated handles. The verifier reopens through the pinned root and checks the evidence independently. Runtime workspace access remains disabled pending independent enrollment and evidence that alias changes cannot escape the boundary throughout the operation.

Git status has a fixed command, verified metadata contract, clean child environment, and independent pre- and postcondition checks. The broker interface requires OS-enforced offline and read-only containment. Mocked broker tests cover path, configuration, output, writes and isolation denials. No production broker is enrolled. Git status and the separately gated Git diff remain disabled.

The launcher, storage and model fixtures stay offline. Runtime dispatch, cancellation ordering and execution registration remain owned by P1-07.

## P1-06.1 Windows acceptance evidence

The dedicated symlink run sets `P106_REQUIRE_SYMLINKS=1` and treats fixture-creation denial as failure. File and directory escapes, in-root file and directory links, and dangling links each require an actual symbolic link with the Windows symlink reparse tag. On this runner all five fixture creations failed with WinError 1314. The process token lacks SeCreateSymbolicLinkPrivilege and the AllowDevelopmentWithoutDevLicense setting is 0. No Windows security settings were changed.

The owner can run the strict fixture command from an elevated PowerShell session whose token includes SeCreateSymbolicLinkPrivilege. Alternatively, an owner-enabled Developer Mode session can permit Python's unprivileged symbolic-link creation. The following command verifies the actual privilege outcome without skipping missing fixtures.

```powershell
Set-Location 'D:\AI-Assistant'
$env:P106_REQUIRE_SYMLINKS = '1'
& .\.venv\Scripts\python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short tests/integration/test_windows_tool_paths.py
Remove-Item Env:P106_REQUIRE_SYMLINKS
```

The junction fixture now verifies the mount-point reparse tag before exercising the guard. The concurrent replacement test attempts to rename the opened file's parent from another thread at the ReadFile boundary. The guard retains its parent and file handles throughout that attempt. Existing hard-link, pinned-root identity, read, listing, and independent-verifier tests remain applicable.

The real Git process candidate runs only against temporary acceptance repositories. It pins read handles for the complete bounded fixture tree, validates literal Git metadata and reviewed config, checks a fixed Git for Windows executable digest, builds a fresh environment, and executes fixed status or metadata-only diff arguments with shell=False. Diff requires its own explicit fixture authorization. Time and output are bounded. SHA-256 evidence includes repository contents, identities, file creation/write/change timestamps and attributes before and after the operation. Index and config are included.

Twelve real-process tests passed for status, independently selected diff, injected environment, rejected config and external metadata, invalid roots and operations, timeout, output overflow, and repository integrity. This evidence covers the process candidate. It does not establish the required OS-enforced network denial, host-read containment, or contained child-process boundary. The runtime attestation remains false. No runtime broker is enrolled.

Filesystem acceptance remains blocked by the five unexecuted symlink-guard cases. Git status and Git diff acceptance remain independently blocked by OS isolation evidence. All three runtime capabilities remain disabled. The P1-07 execution gate remains unstarted.

The final strict filesystem run returned exit 1 with 38 passed and five failures at symlink creation. The real Git suite returned exit 0 with 12 passed. The complete offline regression, including Chromium, returned exit 0 with 270 passed and five explicitly reported symlink skips. These skips provide no symlink-isolation evidence. Ruff, formatting, mypy over 43 source files, offline lock verification and staged/unstaged whitespace checks returned exit 0.

## P1-06.2 LPAC implementation and blocked verification

The LPAC candidate uses a unique temporary AppContainer profile, zero network capabilities, the ALL_APPLICATION_PACKAGES opt-out, a child-process restriction, and a kill-on-close Job Object limited to one process. Creation is suspended. The launcher checks the actual AppContainer token and package SID, then uses AccessCheck to verify that an owner plus ALL APPLICATION PACKAGES descriptor denies file-read access to the actual child token. It assigns the Job before resuming. Only temporary runtime copies and disposable repository ACLs receive package read/execute grants. Profile and fixture cleanup run on failure. No machine policy, installed-runtime ACL, production workspace, or registry setting is changed.

The implementation follows Microsoft's [AppContainer and LPAC launch procedure](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer). Environment and command controls remain part of the existing Git candidate. The LPAC wrapper uses fixed staged Git runtime files and preserves separate status and diff selection. Runtime attestation remains false.

Actual host evidence showed successful temporary profile creation and deletion. AppContainer token, package SID, and effective ALL APPLICATION PACKAGES denial checks succeeded. A diagnostic GetTokenInformation class 46 query failed with Win32 error 87 (ERROR_INVALID_PARAMETER), so the implementation uses the supported AccessCheck operation to verify effective denial. Git status and diff then both exited with 0xC0000142 (STATUS_DLL_INIT_FAILED). Fixed whoami.exe and hostname.exe diagnostics observed the same exit. A fixed native probe compiled with the existing 32-bit compiler failed process creation with Win32 error 623 (illegal system DLL relocation). These observations do not identify the underlying DLL dependency or establish that the host generally lacks LPAC support.

No successful isolated Git status or diff result is claimed. Adversarial host-read, repository-write, outbound-network and executable-launch verification remains blocked behind successful native startup and token verification. A profile, token attribute, clean environment, or normal Git result cannot substitute for that evidence.

Run the strict LPAC acceptance selector from the existing Python environment to reproduce the host limitation. It reports failures for blocked native acceptance.

```powershell
Set-Location 'D:\AI-Assistant'
$env:P106_REQUIRE_LPAC = '1'
& .\.venv\Scripts\python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short tests/integration/test_windows_lpac.py
Remove-Item Env:P106_REQUIRE_LPAC
```

The normal regression reports these blocked cases as skips. Status and diff each remain disabled pending their own complete OS isolation evidence. The earlier filesystem symlink acceptance gap also remains open. P1-07 remains unstarted.

Final P1-06.2 results were two failed and one passed in strict LPAC acceptance (exit 1), and 271 passed with seven reported skips in the full offline regression including Chromium (exit 0). Two skips are LPAC DLL initialization failures and five are symlink fixture privilege failures. Repository content, identities and relevant metadata matched after the failed isolated launches. Ruff, formatting, mypy over 44 source files, offline lock verification and Git whitespace checks passed. The separate raw Git process candidate tests remain covered by the full regression. They do not satisfy either LPAC activation gate.

## P1-06.3 LPAC resolution and remaining symlink gate

Kernel-level Win32 Debug API tracing (`DllMain` breakpoint inspection) and flag bisection proved that `0xC0000142` (`STATUS_DLL_INIT_FAILED`) in `windows_lpac.py` had two compounding causes:

1. `CREATE_NO_WINDOW` (`0x08000000`) causes console-subsystem initialization inside `KernelBase.dll` to spawn `conhost.exe`, which fails under `PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 1` (`CHILD_PROCESS_RESTRICTED`) and `JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 1`.
2. `user32.dll` (statically imported by `git.exe`) returned `FALSE` during `DllMain` because the inherited desktop DACL granted `AC`/`S-1-15-2-2` only `0x00020141` (omitting `DESKTOP_WRITEOBJECTS`), and LPAC intentionally opts out of `ALL APPLICATION PACKAGES`.

The minimal secure correction in `windows_lpac.py` replaces `CREATE_NO_WINDOW` with `DETACHED_PROCESS` (`0x00000008`), binds each launch to a per-run private empty desktop created via `CreateDesktopW` whose DACL grants the unique AppContainer SID only `0x00020081` (`READ_CONTROL | DESKTOP_WRITEOBJECTS | DESKTOP_READOBJECTS`, no `DESKTOP_CREATEWINDOW`, no `DESKTOP_SWITCHDESKTOP`, no `AC` grant), and separates/drains stdout and stderr pipes cleanly until write-ends close. Zero network capabilities, LPAC `ALL APPLICATION PACKAGES` opt-out, read-only fixture ACLs, child-process restriction, and the kill-on-close Job Object remain intact.

Strict LPAC acceptance (`P106_REQUIRE_LPAC=1`) now passes end to end for Git `status`, Git `diff`, unauthorized host reads (including `ALL APPLICATION PACKAGES`-readable sentinels), repository write denial and SHA-256 integrity, OS-enforced TCP network denial, OS-enforced child-process denial, malicious config and junction rejection, timeout/output caps, and concurrent repository replacement attempts. Runtime Git `status`, `diff`, and workspace filesystem tools remain disabled (`attest_read_only_offline()` remains `False` pending P1-07/enrollment).

The filesystem symlink acceptance gate remains **BLOCKED** at `WinError 1314` (`ERROR_PRIVILEGE_NOT_HELD`): the host token lacks `SeCreateSymbolicLinkPrivilege` (`BUILTIN\Administrators` is deny-only) and `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock\AllowDevelopmentWithoutDevLicense` is `0` (Developer Mode disabled). To clear this final gate without weakening tests, the owner must either enable Windows Developer Mode or run the strict symlink suite from an elevated PowerShell session with `SeCreateSymbolicLinkPrivilege`. P1-07 remains unstarted.
