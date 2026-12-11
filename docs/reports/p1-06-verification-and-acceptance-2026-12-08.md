# P1-06 — Windows Environment Inventory, Launcher Verification, Root-Cause Analysis, and Final Acceptance — 2026-12-08

**Verdict: PASS**

## 1. Executive Summary

A full technical audit and strict acceptance run of **P1-06 (`Policy, Approval and Safe Tools`)** and the Windows host environment on branch `feature/P1` at `HEAD` `9040aab3714123d6bcf5363421f28f50fc153cdb` completed with **284 passed, 0 failed, 0 skipped** tests across the complete strict suite (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`) and clean passes across `ruff`, `ruff format`, `mypy`, `uv lock --check --offline`, and Git whitespace checks.

Key findings:

- **Launcher skips explained and resolved (`14/14` PASS):** All 13 previously skipped tests in `tests/integration/test_local_launcher.py` (and both Chromium tests in `tests/integration/test_browser_chat.py`) skipped exclusively because the intentional opt-in environment variable `P104_RUN_BROWSER_FIXTURE=1` was unset — *not* due to missing PowerShell 7 or any launcher defect. With `P104_RUN_BROWSER_FIXTURE=1`, all 14 launcher tests passed across both Windows PowerShell `5.1.26100.9818` and PowerShell `7.7.0`.
- **Windows LPAC isolation verified (`9/9` PASS under `P106_REQUIRE_LPAC=1`):** Confirms the P1-06.3 fix (`_DETACHED_PROCESS` + private empty desktop via `CreateDesktopW` + separate/drained stdout/stderr pipes) passes native Git `status`, `diff`, unauthorized host-read denial (including `ALL APPLICATION PACKAGES`), read-only repository integrity, OS-enforced outbound network denial, child-process denial, malicious config/junction rejection, timeout/output bounds, and concurrent swap protection.
- **Windows NTFS & strict symlink gate cleared (`43/43` PASS under `P106_REQUIRE_SYMLINKS=1`):** With Windows Developer Mode enabled (`AllowDevelopmentWithoutDevLicense = 1`), all five strict symlink fixture tests (`file-outside`, `directory-outside`, `file-inside`, `directory-inside`, `dangling`) now create real NTFS `IO_REPARSE_TAG_SYMLINK` objects unprivileged and pass without `WinError 1314`.
- **Zero source-code defects discovered; strict runtime boundaries preserved:** No source, test, config, or lockfile edits were required. Application-level runtime Git and filesystem tools remain intentionally disabled (`PHASE_ONE` tools disabled, `LpacGitCandidate.attest_read_only_offline() -> False`, no runtime broker enrolled) pending P1-07 and separate owner authorization.

---

## 2. Previous Project Position & Git Preflight

- **Branch:** `feature/P1`
- **Historical reference from prior prompt:** `048b89c10feb497a095fd1373981dc7b785475b3` (`Implement the P1-05`)
- **Opening `HEAD` observed:** `9040aab3714123d6bcf5363421f28f50fc153cdb` (`Implement the P1-06`, authored `Tue Dec 8 09:00:55 2026 +0500`, 16 files changed, `+3535 / -4`)
- **Opening `.git/index` SHA-256:** `37BFEA43B3A80FD06155CCCE65A0774EE24A3BAC5B799906494F9F196F48C2C1`
- **Opening `git status --short`:** Clean working tree (0 staged, 0 unstaged, 0 untracked)
- **Prior recorded state (`docs/phase-1/P1-06_POLICY_AND_SAFE_TOOLS.md`):**
  - P1-06.3 had already resolved the LPAC `0xC0000142` (`STATUS_DLL_INIT_FAILED`) failure in `9040aab3714123d6bcf5363421f28f50fc153cdb`.
  - Symlink acceptance remained blocked at `WinError 1314` because `AllowDevelopmentWithoutDevLicense` was previously `0`.
  - The 13 launcher integration tests and 2 Chromium tests remained skipped in default test runs where `P104_RUN_BROWSER_FIXTURE` was unset, and PowerShell `7.7.0` had not yet been exercised live against `scripts/Start-LocalAssistant.ps1`.

---

## 3. Complete Installed Software & Windows Environment Inventory

### 3.1 Verified Host & Runtime Measurements

| Component | Exact Path / Registry Source | Verified Version / Value | Inherited `PATH` Discovery | Notes |
| --- | --- | --- | --- | --- |
| Windows OS (CIM) | `Win32_OperatingSystem` | `Microsoft Windows 11 Pro`, Version `10.0.26300`, Build `26300` | N/A | Registry `ProductName`: `Windows 10 Pro`; `DisplayVersion`: `26H2`; `CurrentBuildNumber`: `26300`; `UBR`: `9974` |
| Developer Mode | `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock\AllowDevelopmentWithoutDevLicense` | `1` (Enabled) | N/A | Permits unprivileged NTFS symlink creation |
| `uv` | `C:\Users\Ahmad\AppData\Local\Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.EXE` | `uv 0.13.13 (f213d1e48 2026-12-04 x86_64-pc-windows-msvc)` | **No** (`shutil.which("uv") == None`) | Present in Registry User `PATH`; requires shell/IDE restart or `$env:Path` refresh |
| Project `.venv` Python | `D:\AI-Assistant\.venv\Scripts\python.exe` | `Python 3.12.16` | N/A (venv) | uv-managed standalone interpreter |
| System Python | `C:\Program Files\Python312\python.EXE` | `Python 3.12.2` | Yes | `shutil.which("python")` |
| SQLite | Python `.venv` stdlib `sqlite3` module | `3.54.1` (`sqlite3_cli: None`) | **No** CLI binary | No standalone `sqlite3.exe` in inherited or registry `PATH`; stdlib SQLite provides runtime/test DB |
| Windows PowerShell 5.1 | `C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.EXE` | `5.1.26100.9818` | Yes | `shutil.which("powershell")` |
| PowerShell 7 | `C:\Users\Ahmad\AppData\Local\Microsoft\WindowsApps\pwsh.EXE` | `PowerShell 7.7.0` (`7.7.0`) | Yes | MSIX App Execution Alias; `shutil.which("pwsh")` and Python `subprocess.run` succeed |
| Git for Windows | `C:\Program Files\Git\cmd\git.EXE` | `git version 2.48.1.windows.1` | Yes | LPAC fixture stages `C:\Program Files\Git\mingw64\bin\git.exe` and `*.dll` |
| Chromium | `C:\Program Files\Google\Chrome\Application\chrome.exe` | `158.0.8127.108` | Direct path | Verified by 2 tests in `test_browser_chat.py` |

### 3.2 Virtual Environment Dependencies (`uv tree --depth 1`, 92 Resolved Packages)

- **Core:** `fastapi[standard] v0.165.2`, `pydantic-ai-slim[google, openai] v2.79.0`, `pydantic-settings v2.16.4`, `python-dotenv v1.2.4`
- **Dev:** `httpx v0.29.0`, `mypy v2.4.1`, `pytest v9.2.0`, `pytest-asyncio v1.5.0`, `ruff v0.17.6`

### 3.3 Five-Category Inventory Separation

| Category | Items Confirmed |
| --- | --- |
| **1. Downloaded / Installed** | `uv 0.13.13`, standalone `Python 3.12.16` (`.venv`), system `Python 3.12.2`, `PowerShell 7.7.0` (`WindowsApps\pwsh.EXE`), `Windows PowerShell 5.1.26100.9818`, `Git 2.48.1.windows.1`, `Chrome 158.0.8127.108`, stdlib `sqlite3 3.54.1`, and all 92 locked packages in `.venv` (`fastapi`, `pydantic-ai-slim[google,openai]`, `pydantic-settings`, `python-dotenv`, `httpx`, `mypy`, `pytest`, `pytest-asyncio`, `ruff`). No standalone `sqlite3.exe` CLI binary installed. |
| **2. Windows-Configured** | Windows Developer Mode enabled (`AllowDevelopmentWithoutDevLicense = 1`), unprivileged `IO_REPARSE_TAG_SYMLINK` creation active, NTFS case-insensitive directories verified, WinGet user `PATH` entry for `uv` configured in Registry (`HKCU\Environment\Path`), `WindowsApps\pwsh.EXE` app execution alias active in inherited `PATH`. |
| **3. Implemented in Source Code** | P1-01 config/bootstrap/redacted logging; P1-02 SQLite storage/migrations/process lock/ownership/ledger; P1-03 task & conversation domain lifecycles; P1-04 authenticated loopback FastAPI, SSE events, browser chat UI, `scripts/Start-LocalAssistant.ps1`; P1-05 offline `ModelGateway`, pricing, privacy/egress checks, live harness (offline by default); P1-06 tool `ToolRegistry`, `Policy`, `ApprovalManager`, `ApprovalControls`, `WindowsPathGuard`, `GitStatus`, fixture-only `WindowsGitCandidate`, fixture-only `WindowsLpac` & `LpacGitCandidate`. |
| **4. Verified by Automated Tests** | All **284/284** tests passing under strict opt-ins: unit config/bootstrap/packaging (57), SQLite storage/ownership/ledger (11), task & conversation lifecycles (17), HTTP chat & browser Chromium E2E (63), PS 5.1 & PS 7.7.0 launcher acceptance (14), model gateway/privacy/budget mocks (35), policy/approvals/mocked Git status (23), real Git fixture process bounds (12), strict Windows LPAC Git & OS containment (9), and strict NTFS handle/symlink/junction/hard-link guard (43). |
| **5. Not Yet Verified** | Runtime worker, orchestrator, shared serialized execution gate, startup recovery wiring, and emergency stop control (P1-07); production runtime workspace (`D:\AI-Assistant\workspace`) and `demo-project` broker enrollment (`attest_read_only_offline()` remains `False`, `scoped_fs_*` and `scoped_git_*` remain `enabled=False`); live OpenAI & Gemini `LIVE-01–03` (P1-08); real Ollama `LOCAL-NET-01/02` and `HW-01` benchmark; Phase 2+ UIA/voice/remote/memory features. |

---

## 4. Implemented Functionality & Application Integration Audit (Phase 4D)

Inspecting `src/` imports and wiring (`src/ai_assistant/api/services.py`, `src/ai_assistant/api/app.py`, `src/ai_assistant/tools/registry.py`, `src/ai_assistant/tools/windows_lpac.py`, `src/ai_assistant/tools/git_broker.py`) establishes a strict separation between **active runtime API controls** and **fixture-only security candidates**:

- **Active in FastAPI / Launcher runtime:**
  - `Start-LocalAssistant.ps1` launches `ai_assistant.api serve --shutdown-on-stdin` under `APP_ENV=test`, `DATABASE_URL=:memory:`, `DEFAULT_MODEL_PROVIDER=mock` with a freshly generated 256-bit `LOCAL_API_TOKEN`, verifies `/health`, issues a one-use pairing code via `ai_assistant.api pair`, and serves the loopback browser chat UI.
  - `Services` wires `ApprovalControls` (`src/ai_assistant/api/services.py`) for `GET /api/v1/approvals` and `POST /api/v1/approvals/{approval_id}/decision` backed by `ApprovalManager`, `TaskManager`, `ConversationManager`, and the offline mock `ModelGateway`.
- **Intentionally Disabled / Unwired in Runtime (P1-06 Security Boundary Preserved):**
  - In `PHASE_ONE` (`src/ai_assistant/tools/registry.py`), `scoped_fs_list`, `scoped_fs_read`, `scoped_git_status`, and `scoped_git_diff_names` all have `enabled=False` (default-deny: `Policy.evaluate()` returns `CAPABILITY_DISABLED`). Only `system_health` and `project_metadata` (`R0`, `boundary="none"`) are `enabled=True` in the registry, and there is no runtime tool dispatcher yet. `R2` and `R4` write capabilities do not exist and fail with `UNKNOWN_TOOL` / `CAPABILITY_DISABLED`.
  - None of `WindowsPathGuard`, `GitStatus`, `WindowsGitCandidate`, `WindowsLpac`, or `LpacGitCandidate` is imported anywhere under `src/ai_assistant/api/`.
  - `WindowsGitCandidate.attest_read_only_offline()` (inherited by `LpacGitCandidate`) hardcodes `return False`, and `require_runtime_broker()` raises `Denied("GIT_ISOLATION_REQUIRED")`.
  - Both `WindowsGitCandidate.exercise_fixture()` and `WindowsLpac.grant_read()` explicitly refuse paths outside `tempfile.gettempdir()` (`GIT_FIXTURE_ROOT_REQUIRED`, `LPAC_FIXTURE_PATH_REQUIRED`), preventing use against `D:\AI-Assistant\workspace` or the repository root.
  - `POST /api/v1/system/emergency-stop`, `price_check`, and `effect_evidence` remain `InertControls` (HTTP `503 STORAGE_UNAVAILABLE` / `409 EVIDENCE_UNVERIFIED`) until P1-07.

---

## 5. Exact Source Files Changed & Dependencies

- **Changed during this P1-06 audit:** Zero files modified under `src/`, `tests/`, `scripts/`, `pyproject.toml`, `uv.lock`, or existing `docs/`. Only this report was added:
  - Added: `docs/reports/p1-06-verification-and-acceptance-2026-12-08.md`
- **Dependencies:** No dependencies added, updated, or removed (`uv lock --check --offline` verified 92 locked packages cleanly).
- **Previously committed P1-06 baseline (`9040aab3714123d6bcf5363421f28f50fc153cdb`):**
  - `docs/phase-1/P1-06_POLICY_AND_SAFE_TOOLS.md`
  - `src/ai_assistant/api/services.py`, `src/ai_assistant/api/web/chat.js`, `src/ai_assistant/storage/repositories.py`
  - `src/ai_assistant/tools/__init__.py`, `approvals.py`, `git_broker.py`, `git_status.py`, `policy.py`, `registry.py`, `windows_lpac.py`, `windows_path.py`
  - `tests/integration/test_policy_and_approvals.py`, `test_real_git_broker.py`, `test_windows_lpac.py`, `test_windows_tool_paths.py`

---

## 6. Test Results and Exact Commands

To invoke `uv` from an existing shell whose inherited `PATH` predates WinGet's User `PATH` update, `$env:Path` was refreshed in-session from `Machine` and `User` registry values (`$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')`).

| Command & Opt-In Flags | Scope | Passed | Failed | Skipped | Exit | Duration / Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `uv run pytest tests/integration/test_local_launcher.py tests/integration/test_browser_chat.py -q -rs` (no opt-in) | Unset `P104_RUN_BROWSER_FIXTURE` baseline skip check | 1 | 0 | 15 | 0 | 0.66s (`13` skips in `test_local_launcher.py`, `2` in `test_browser_chat.py`) |
| `P104_RUN_BROWSER_FIXTURE=1`; `uv run pytest tests/integration/test_local_launcher.py -v -rs --tb=short` | Targeted PowerShell 5.1 & 7.7.0 launcher suite | 14 | 0 | 0 | 0 | 46.77s |
| `P106_REQUIRE_LPAC=1`; `uv run pytest tests/integration/test_windows_lpac.py -v -rs --tb=short` | Strict Windows LPAC & Git isolation suite | 9 | 0 | 0 | 0 | 8.78s |
| `P106_REQUIRE_SYMLINKS=1`; `uv run pytest tests/integration/test_windows_tool_paths.py -v -rs --tb=short` | Strict Windows NTFS & symlink guard suite | 43 | 0 | 0 | 0 | 0.67s |
| `P104_RUN_BROWSER_FIXTURE=1`; `P106_REQUIRE_LPAC=1`; `P106_REQUIRE_SYMLINKS=1`; `uv run pytest -q -rs` | **Full strict P1-06 offline regression** | **284** | **0** | **0** | **0** | **102.30s** |
| `uv run ruff check .` | Lint rules across repo | — | — | — | 0 | `All checks passed!` |
| `uv run ruff format --check .` | Code formatting check | — | — | — | 0 | `109 files already formatted` |
| `uv run mypy` | Static typing across `ai_assistant` | — | — | — | 0 | `Success: no issues found in 45 source files` |
| `uv lock --check --offline` | Offline lockfile consistency | — | — | — | 0 | `Resolved 92 packages in 2ms` |
| `git diff --check` | Unstaged whitespace check | — | — | — | 0 | Clean |
| `git diff --cached --check` | Staged whitespace check | — | — | — | 0 | Clean |

*Note:* Pytest emits a non-blocking pre-existing `PytestDeprecationWarning` because `asyncio_default_fixture_loop_scope` is unset in `pyproject.toml`.

### Full Suite Breakdown (`284` Collected Tests)

- `tests/integration/test_browser_chat.py`: `2`
- `tests/integration/test_conversation_lifecycle.py`: `4`
- `tests/integration/test_http_chat.py`: `61`
- `tests/integration/test_local_launcher.py`: `14`
- `tests/integration/test_model_gateway.py`: `35`
- `tests/integration/test_policy_and_approvals.py`: `23`
- `tests/integration/test_real_git_broker.py`: `12`
- `tests/integration/test_sqlite_storage.py`: `11`
- `tests/integration/test_task_lifecycle.py`: `13`
- `tests/integration/test_windows_lpac.py`: `9`
- `tests/integration/test_windows_tool_paths.py`: `43`
- `tests/unit/test_bootstrap.py`: `5`
- `tests/unit/test_config.py`: `50`
- `tests/unit/test_packaging.py`: `2`

---

## 7. Launcher Verification (Phase 3 & Phase 4C)

### 7.1 Root Cause of the 13 Previously Skipped Launcher Tests

In `tests/integration/test_local_launcher.py`:

1. `windows_loopback_opt_in` (lines 88–91) skips `test_readiness_waits_for_reconciliation_and_clean_pipe_shutdown` (`1` test) unless `os.name == "nt"` and `os.environ.get("P104_RUN_BROWSER_FIXTURE") == "1"`.
2. `powershell_shell` (lines 94–106) parametrizes `["powershell5", "pwsh7"]` across the remaining 6 launcher tests (`6 × 2 = 12` test cases) and checks `P104_RUN_BROWSER_FIXTURE != "1"` **before** inspecting `shutil.which("powershell")` or `shutil.which("pwsh")`.

Thus, omitting `P104_RUN_BROWSER_FIXTURE=1` produced `1 + 12 = 13` skips in `test_local_launcher.py` (plus `2` skips in `test_browser_chat.py` line 172 = `15` total) with `"Windows loopback test requires the opt-in local fixture."` Setting `P104_RUN_BROWSER_FIXTURE=1` with `pwsh 7.7.0` and `powershell 5.1` on `PATH` runs and passes all `14/14` tests.

### 7.2 Per-Test Classification (`P104_RUN_BROWSER_FIXTURE=1`)

| # | Test Node (`tests/integration/test_local_launcher.py::...`) | Status | Verified Behavior |
| --- | --- | --- | --- |
| 1 | `test_generated_owner_token_round_trip` | PASS | 32-byte URL-safe base64 token encoding/decoding and invalid encoding rejection |
| 2 | `test_readiness_waits_for_reconciliation_and_clean_pipe_shutdown` | PASS | Delays `Services.reconcile_startup()`, verifies port closed and no `server_ready` line until reconciliation finishes, then validates `/health` and clean stdin EOF shutdown (`rc=0`) |
| 3 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[powershell5-normal]` | PASS | PS 5.1 startup, initial + `pair` renewal codes, non-leakage of parent `LOCAL_API_TOKEN` & codes, clean `stop` shutdown, listener PID exit |
| 4 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[powershell5-failure]` | PASS | PS 5.1 fails closed (`rc=1`) on child crash without leaking `synthetic-private-diagnostic` |
| 5 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[powershell5-timeout]` | PASS | PS 5.1 startup timeout triggers tree termination via `taskkill.exe /PID /T /F` + `Kill()`, verifying delayed child PID no longer running |
| 6 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[powershell5-occupied]` | PASS | PS 5.1 detects occupied port, exits `1`, leaves pre-existing listener socket alive and accepting connections |
| 7 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[pwsh7-normal]` | PASS | PS 7.7.0 startup, pairing, renewal, clean shutdown, zero stderr, listener PID exit |
| 8 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[pwsh7-failure]` | PASS | PS 7.7.0 fails closed without leaking child exception details |
| 9 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[pwsh7-timeout]` | PASS | PS 7.7.0 startup timeout calls `$Target.Kill($true)` and confirms delayed child exit |
| 10 | `test_powershell_launcher_starts_pairs_and_owns_only_its_child[pwsh7-occupied]` | PASS | PS 7.7.0 detects occupied port, exits `1`, preserves external listener socket |
| 11 | `test_powershell_launcher_rejects_invalid_token_without_leaking[powershell5]` | PASS | PS 5.1 `Assert-ValidOwnerToken` rejects malformed sentinel cleanly (`rc=1`, secret absent from output) |
| 12 | `test_powershell_launcher_rejects_invalid_token_without_leaking[pwsh7]` | PASS | PS 7.7.0 (`WindowsApps\pwsh.EXE` under minimal `_env(tmp_path)`) rejects malformed sentinel cleanly without leaking |
| 13 | `test_powershell_launcher_pairing_and_expired_renewal_e2e[powershell5]` | PASS | PS 5.1 full E2E: `/health`, expired code rejection (`401`), `pair` renewal, session exchange (`200`), replay denial (`401`), `/api/v1/tasks` auth (`200`), wrong-token `pair` denial (`401`), clean `stop` |
| 14 | `test_powershell_launcher_pairing_and_expired_renewal_e2e[pwsh7]` | PASS | PS 7.7.0 full E2E pairing/expiry/replay/auth/wrong-token/clean-shutdown flow |

### 7.3 Phase 4C Control Verification Notes

- **Executable discovery & compatibility:** `shutil.which("powershell")` resolves `C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.EXE` (`5.1.26100.9818`) and `shutil.which("pwsh")` resolves `C:\Users\Ahmad\AppData\Local\Microsoft\WindowsApps\pwsh.EXE` (`7.7.0`), even inside a minimal `_env(tmp_path)` without `LOCALAPPDATA` or `PATH`. `Start-LocalAssistant.ps1` handles both runtimes via capability checks (`$info.PSObject.Properties['ArgumentList']` vs `Format-WindowsArgument` on PS 5.1; `Process.Kill([bool])` vs `taskkill.exe /PID /T /F` on PS 5.1).
- **Child environment & token hygiene:** `Start-AssistantChild` clears the child environment and passes only `SystemRoot`, `WINDIR`, `TEMP`, `TMP`, `LOCAL_API_TOKEN`, plus fixed mock/in-memory variables (`APP_ENV=test`, `DATABASE_URL=:memory:`, `DEFAULT_MODEL_PROVIDER=mock`) for `serve`. `New-OwnerToken` and decoded buffers are zeroed via `[Array]::Clear`, and invalid tokens fail before child spawn.
- **Process ownership & shutdown mechanism:** The launcher owns its direct child and bounded listener PID (verifying `StartTime >= $serverStartTime.AddSeconds(-2)` before orphan cleanup) and never touches unrelated listeners (`SO_EXCLUSIVEADDRUSE` in `listener.py` + `occupied` test). Note accurately that `Start-LocalAssistant.ps1` does **not** create a Windows Job Object; abrupt parent death relies on OS closure of the anonymous stdin pipe (`--shutdown-on-stdin` -> `stop_on_stdin()` setting `self.should_exit = True`), whereas Job Object `KILL_ON_JOB_CLOSE` containment is implemented in `windows_lpac.py` and slated for runtime execution workers in P1-07 (`EXEC-02`).

---

## 8. LPAC and Windows Filesystem Security Verification (Phase 4A & 4B)

### 8.1 Windows LPAC Containment Audit (`src/ai_assistant/tools/windows_lpac.py`, `tests/integration/test_windows_lpac.py`)

| Control | Implementation Evidence | Automated Verification |
| --- | --- | --- |
| Native process startup | `_DETACHED_PROCESS` (`0x00000008`), staged `git.exe` + runtime DLLs in `lpac_fixture()`, suspended creation, `ResumeThread` after token & Job checks | `test_lpac_actual_git_requires_successful_native_startup[status/diff]` PASS (`rc=0`, intact repo hashes) |
| Private desktop & minimal DACL | `_isolated_desktop()` creates per-run desktop granting only `0x00020081` (`READ_CONTROL \| DESKTOP_WRITEOBJECTS \| DESKTOP_READOBJECTS`) to the temporary AppContainer SID, no window creation or switch rights | Required for `user32.dll` initialization inside `git.exe` (`9/9` PASS) |
| LPAC identity & access checks | `CreateAppContainerProfile`, `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` (`0x20009` with empty capabilities), `PROC_THREAD_ATTRIBUTE_ALL_APPLICATION_PACKAGES_POLICY = 1` (`0x2000F`), suspended `GetTokenInformation` class `29`/`31` + `AccessCheck` verifying denial against `AC` | `test_lpac_denies_unauthorized_host_reads_including_aap` PASS (both owner-only and explicit `AC`-readable sentinels denied) |
| Network denial | Zero AppContainer capabilities (`Capabilities(self.sid, None, 0, 0)`) enforced at OS socket layer even with `GIT_ALLOW_PROTOCOL=git` | `test_lpac_denies_outbound_network_at_os_boundary` PASS (`accepted == []` on listening `127.0.0.1` TCP socket) |
| Child-process denial | `PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 1` (`0x2000E`) + `JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 1` | `test_lpac_denies_child_process_launch_at_os_boundary` PASS (`cmd.exe /c findstr.exe` and `git -c diff.external=cmd.exe` denied) |
| Read-only repository access | Protected DACL `D:P(A;OICI;FA;;;owner)(A;OICI;FA;;;SY)(A;OICI;GRGX;;;appcontainer)` only on disposable temp fixture | `test_lpac_denies_repository_writes_and_preserves_integrity` PASS (`git add`, `git config` denied; pre/post `RepositoryEvidence` equal) |
| Timeout & output limits | Pre-launch limit check (`0 < timeout <= 3`, `0 < cap <= 32768`); runtime monotonic deadline and aggregate `stdout + stderr` byte cap | `test_lpac_resource_limits_are_checked_before_process_creation` & `test_lpac_enforces_timeout_output_cap_and_concurrent_replacement` PASS |
| Separate stdout/stderr draining | Distinct inheritable pipes (`out_w`, `err_w`), parent closes write-ends after resume, non-blocking `PeekNamedPipe` + `ReadFile` loop until both EOF | Confirmed across clean `status`/`diff` runs (zero stdout/stderr deadlock) and error-capture assertions |
| Job Object cleanup | `CreateJobObjectW` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE \| JOB_OBJECT_LIMIT_ACTIVE_PROCESS` assigned before `ResumeThread`; `TerminateProcess` + close in `finally` | Timeout & cleanup assertions PASS without leaked children |
| Concurrent swap & reparse protection | `_pinned_tree()` retains open directory/file handles across launch, verifies pre/post `RepositoryEvidence`, rejects symlinks/junctions (`LPAC_REPARSE_DENIED`) & malicious `.git/config` | `test_lpac_rejects_malicious_config_and_junction_substitution` & concurrent `rename` swap (`WinError 5`/`32`) PASS |

### 8.2 Windows NTFS Filesystem Guard Audit (`src/ai_assistant/tools/windows_path.py`, `src/ai_assistant/tools/registry.py`, `tests/integration/test_windows_tool_paths.py`)

| Control | Implementation Evidence | Automated Verification |
| --- | --- | --- |
| Lexical path traversal rejection | `relative_path()` enforces `1..512` chars, max `24` `/` segments, ASCII `[A-Za-z0-9_. -]`, rejects `.`/`..`, `\\`, `%2f`/`%252e`, NUL, trailing dots/spaces, leading spaces, DOS devices (`con`, `COM¹`, `LPT²`, `nul .txt`), ADS `:`, and short-name patterns | `test_sec_ws03_to_08_lexical_path_inputs` (32 parametrized cases) PASS |
| Outside-workspace denial | Root opened via fixed-drive (`DRIVE_FIXED == 3`) NTFS handle traversal and compared against `pinned: Identity` (`volume`, 128-bit `file_id`, `final` `\\?\Volume{...}` path) | `test_sec_ws04_and_05_credential_content_and_outside_boundaries` PASS |
| Symlink rejection | Relative `NtCreateFile` with `OBJ_DONT_REPARSE` (`0x1000`), `_inspect()` denies `FILE_ATTRIBUTE_REPARSE_POINT` (`0x400`) and any nonzero reparse tag; `list()` skips `_REPARSE` attributes | `test_sec_ws09_symlink_objects_rejected` (all 5 strict symlink cases under `P106_REQUIRE_SYMLINKS=1`) PASS |
| Junction rejection | Same `NtCreateFile` + `_inspect()` reparse attribute/tag denial against real `IO_REPARSE_TAG_MOUNT_POINT` fixture | `test_sec_ws10_junction_is_denied_without_reading_target` PASS |
| Hard-link rejection | `_inspect()` enforces `standard.links == 1` for files both at open time and post-read | `test_sec_ws13_hard_links_rejected_and_alternate_spellings_denied` PASS |
| Alternate path spellings | Case-insensitive dirs verified clear of POSIX case-sensitivity (`FileCaseSensitiveInformation == 0`); case/name checked against `parent.identity.final + "\\" + name` (`HANDLE_IDENTITY_MISMATCH`) | `test_sec_ws13_hard_links_rejected_and_alternate_spellings_denied` PASS |
| Credential-file & content protection | `relative_path()` blocks `.git*`, `.env*`, `.ssh`, `.aws`, `id_ed25519`, `.pem`/`.key`, etc.; `read()` enforces approved suffixes, UTF-8, `_READ_LIMIT=32768`, control chars, and `contains_credential()` | `test_sec_ws04_and_05_credential_content_and_outside_boundaries` & lexical credential tests PASS |
| Concurrent replacement protection | Ancestor and target handles retained (`_SHARE_READ`) from `_root()` through `_child()` and `ReadFile`; post-read `count.value` and `_inspect(handle)` rechecked; independent `verify_read`/`verify_list` | `test_sec_ws12_pinned_ancestors_block_rename_and_root_changes_fail_closed` & `test_same_handle_read_rejects_concurrent_replacement_at_io` PASS |

### 8.3 Security Considerations & Data Protection

- Zero security boundaries were weakened or bypassed during verification.
- Protected workspace and sensitive local files (`.env`, `data/assistant.db`, `D:\AI-Assistant\workspace\demo-project`) were never read, printed, copied, or modified.

---

## 9. Root-Cause Analysis and Remediation Plan (Phase 6)

| Issue | Actual root cause | Affected component | Required fix | Owner | Acceptance test |
| --- | --- | --- | --- | --- | --- |
| **1. Missing software:** No standalone `sqlite3.exe` CLI binary on host (`shutil.which("sqlite3") == None`) | Only Python stdlib SQLite (`3.54.1`) is installed via uv-managed Python `3.12.16`; no standalone `sqlite3.exe` was installed | Host CLI environment (non-blocking) | None required for P1-06; optionally install `SQLite.SQLite` only if owner wants manual DB CLI debugging | Owner (optional) | `uv run pytest tests/integration/test_sqlite_storage.py` (11/11 PASS) |
| **2. Windows configuration:** Prior symlink gate blocked at `WinError 1314` (**Resolved**) | Host previously had `AllowDevelopmentWithoutDevLicense = 0`; owner enabled Windows Developer Mode (`= 1`) | Windows OS symlink privilege / `test_windows_tool_paths.py` | **Resolved** — already enabled; no further change needed | Owner / Windows Host | `P106_REQUIRE_SYMLINKS=1` on `test_windows_tool_paths.py` (43/43 PASS) |
| **3. Environment/PATH configuration:** `uv` absent from inherited shell `PATH` in long-running sessions | WinGet added `uv` (`0.13.13`) to `HKCU\Environment\Path`, but already-running IDE/terminal processes hold an older `PATH` snapshot | Long-lived interactive shells / IDE subprocesses | Restart IDE/terminal session or refresh `$env:Path` from Machine + User Registry | Owner / Operator | `Get-Command uv` / `shutil.which("uv")` after fresh session restart |
| **4. Test-fixture opt-in:** 13 launcher + 2 browser tests skipped in default `pytest` run | `P104_RUN_BROWSER_FIXTURE=1` opt-in guard intentionally prevents spawning loopback servers and Chrome unless explicitly enabled | `test_local_launcher.py`, `test_browser_chat.py` | **Intentional behavior**; pass `P104_RUN_BROWSER_FIXTURE=1` during local Windows acceptance runs | Developer / QA | `P104_RUN_BROWSER_FIXTURE=1` full strict `pytest -q -rs` (284/284 PASS, 0 skipped) |
| **5. Application implementation defect:** No P1-06 code defects; minor pre-existing doc/pytest-config notes | (a) `docs/phase-1/P1-06_POLICY_AND_SAFE_TOOLS.md` line 70 still reflects prior blocked `WinError 1314` status; (b) `pyproject.toml` omits `asyncio_default_fixture_loop_scope` (non-blocking deprecation warning) | Documentation / test config hygiene | No urgent source fix needed; keep P1-06 codebase untouched; optionally clean up doc/ini note during next scheduled edit | Developer | `ruff`, `mypy`, `pytest` (all exit 0) |
| **6. Security-policy restriction:** Fixture tools refuse production workspace / non-temp roots | Default-deny guards (`GIT_FIXTURE_ROOT_REQUIRED`, `LPAC_FIXTURE_PATH_REQUIRED`) restrict `WindowsGitCandidate` and `WindowsLpac.grant_read()` strictly to `tempfile.gettempdir()` | `git_broker.py`, `windows_lpac.py`, `D:\AI-Assistant\workspace` | Intentional P1-06 boundary; runtime workspace enrollment requires separate audited gate wiring | Security / Architect | `test_real_git_broker.py` + `test_windows_lpac.py` |
| **7. Missing integration or operational capability:** Assistant runtime tools, execution worker, live providers, and real local inference disabled | By design in backlog order: P1-07 owns shared serialized execution gate, orchestrator, verifier, and emergency stop; P1-08 owns `LIVE-01–03`, `LOCAL-NET-01/02`, and `HW-01` | `PHASE_ONE`, `api/services.py` (`InertControls`), unbuilt P1-07 modules | Authorize and implement P1-07, then separately authorize production broker enrollment and P1-08 live/local evidence | Owner / Lead Engineer | P1-07 (`EXEC-01/02`, `REC-01`, `INT-01`) & P1-08 (`LIVE-01–03`, `HW-01`) |

---

## 10. Remaining Blockers, Limitations, and Owners

- **P1-06 acceptance blockers:** **None.** All three Windows security/fixture gates (`P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, `P106_REQUIRE_SYMLINKS=1`) pass cleanly with `284/284` passed and `0` skipped.
- **Documented limitations & pending future-phase ownership:**
  1. Runtime Git/filesystem capabilities (`scoped_fs_list`, `scoped_fs_read`, `scoped_git_status`, `scoped_git_diff_names`) remain disabled until P1-07 execution/verifier gating and separate owner authorization (**Owner / P1-07**).
  2. `POST /api/v1/system/emergency-stop` and task worker dispatch/recovery remain inert stubs until P1-07 (**P1-07**).
  3. Live cloud provider calls (`LIVE-01–03`) and local Ollama isolation/hardware benchmarking (`LOCAL-NET-01/02`, `HW-01`) are unexecuted and await P1-08 (**Owner / P1-08**).
  4. Inherited `PATH` in pre-existing terminals requires a restart/refresh to invoke `uv` without specifying its WinGet install path (**Owner / Host session**).

---

## 11. Exact Next Steps

1. Review and accept this P1-06 verification report (`docs/reports/p1-06-verification-and-acceptance-2026-12-08.md`).
2. Restart open IDE/PowerShell terminals so inherited `PATH` includes the Registry User `PATH` entry for `uv 0.13.13`.
3. When ready to commit repo state on `feature/P1`, decide whether to update or retain the historical P1-06.3 symlink-block note at `docs/phase-1/P1-06_POLICY_AND_SAFE_TOOLS.md#L70`.
4. Issue separate explicit owner authorization to begin **P1-07 — Worker, Orchestrator and Verifier**, implementing the shared serialized execution gate, emergency stop, startup recovery, and `EXEC-01` / `EXEC-02` / `REC-01` / `INT-01`.
5. Keep runtime Git/filesystem tools disabled until P1-07 gate tests and production workspace enrollment are explicitly authorized and verified.

---

## 12. Opening & Closing Git State and Final Acceptance Verdict

| Checkpoint | Branch | `HEAD` | `.git/index` SHA-256 | Working Tree (`git status --short`) |
| --- | --- | --- | --- | --- |
| **Opening** | `feature/P1` | `9040aab3714123d6bcf5363421f28f50fc153cdb` | `37BFEA43B3A80FD06155CCCE65A0774EE24A3BAC5B799906494F9F196F48C2C1` | Clean (empty) |
| **Closing** | `feature/P1` | `9040aab3714123d6bcf5363421f28f50fc153cdb` | `37BFEA43B3A80FD06155CCCE65A0774EE24A3BAC5B799906494F9F196F48C2C1` | `?? docs/reports/p1-06-verification-and-acceptance-2026-12-08.md` (untracked report only; 0 source/index changes) |

### Final Verdict

**PASS** — All authorized P1-06 acceptance criteria, Windows LPAC isolation checks, strict NTFS/symlink security checks, PowerShell `5.1` and `7.7.0` launcher checks, static analysis checks, and offline lockfile checks are verified (`284 passed, 0 failed, 0 skipped`).
