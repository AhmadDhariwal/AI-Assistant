# P1-07 office implementation and verification — 2026-12-10

**Verdict: PASS for approved office/offline verification. Strict Windows acceptance of this snapshot remains pending on the personal laptop.** Worktree: `feature/P1`, HEAD `8748931043df9a2b455c1559509cb602247de7f0` plus the pre-existing P1-07 index and the two unstaged test fixes described below.

## Implementation and scope

- The pre-existing P1-07 implementation provides bounded claims and typed proposals, explicit conversation-to-task handoff, and a shared dispatch/control gate. Dispatch checks authorization, current versions and approvals, persists intent, and uses the shared USD 27 UTC-month reservation ceiling. The USD 3 reserve remains protected.
- Cancellation, persistent emergency stop, and startup reconciliation preserve uncertain outcomes rather than replaying them. Committed results can be independently verified from the original attempt without redispatch or another approval consumption. A disposable Windows Job Object fixture checked descendant cleanup. This does not enroll real runtime tools.
- The local browser exposes task progress and approval details, resumable SSE, generation stop, and independent linked-task cancellation.
- This continuation preserved all 21 staged files and added two unstaged changes: `tests/integration/test_browser_chat.py` now retries a transient access denial or incomplete Chromium DevTools port file within the existing startup timeout; `tests/integration/test_p107_runtime.py` was Ruff-formatted. No product assertions were removed or relaxed.

## Changed files by area

- Runtime: `src/ai_assistant/runtime/{control,executor,gate,windows_job,worker}.py`.
- API and UI: `src/ai_assistant/api/{app,events,services}.py`, `src/ai_assistant/api/web/{chat.js,index.html}`.
- Domain and persistence: `src/ai_assistant/domain/{conversations,tasks}.py`, `src/ai_assistant/storage/{database,repositories}.py`, `src/ai_assistant/tools/approvals.py`.
- Model boundary: `src/ai_assistant/llm/{adapters,gateway}.py`.
- Tests and docs: `tests/integration/{test_browser_chat,test_http_chat,test_p107_runtime}.py`, `docs/phase-1/P1-07_RUNTIME.md`, and this untracked report.

## Verification

Commands from the checkout used the existing Python 3.12.16 environment:

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q -ra tests/integration/test_p107_runtime.py` | 18 passed in 35.34 s |
| `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q -ra --tb=short`, with `P104_RUN_BROWSER_FIXTURE=1`, `UV_OFFLINE=1`, `PYTHONDONTWRITEBYTECODE=1` | 278 passed, 0 failed, 25 skipped in 209.18 s after the fixture fix |
| `.venv\Scripts\ruff.exe check --no-cache .` | All checks passed |
| `.venv\Scripts\ruff.exe format --check --no-cache .` | 117 files formatted |
| `.venv\Scripts\mypy.exe --cache-dir nul` | 51 source files checked; no issues |
| Installed `uv.exe lock --check --offline` | 92 packages resolved; check passed |
| `node --check src/ai_assistant/api/web/chat.js`; `git diff --check`; `git diff --cached --check` | Passed |

The focused and full runs exercised EXEC-01/02, REC-01, APP-01/02, INT-01, CHAT-02 and CANCEL-01/02 across runtime, approval, lifecycle, and integration suites. The full run included three real Chromium tests covering isolated listener startup, pairing, chat, progress, cancellation and shutdown. The initial full run had 277 passed, one failed and 25 skipped: Chromium had not finished exposing its DevTools port file, so the failing run did not reach the corresponding app assertions. The corrected run passed those assertions.

## Limits and handoff

- The 25 skipped office checks were 12 real-Git fixture checks and 8 LPAC checks (the enrolled Git executable is unavailable at the expected office path), plus 5 NTFS symlink fixture checks (WinError 1314). They are not passes. Strict re-verification on the authorized personal laptop uses all three opt-ins: `P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1` and `P106_REQUIRE_SYMLINKS=1`.
- No live provider requests, real Ollama inference, runtime filesystem/Git enrollment, dependency changes, lockfile changes, or `.env` changes were made. No files were staged, committed, or pushed by this continuation. P1-08 was not started.

## Follow-up implementation: durable local cleanup quarantine

The results above are historical. The follow-up changes the runtime itself, not only the tests:

- `src/ai_assistant/runtime/executor.py` closes the gate and records unconfirmed local cleanup against the existing attempt. It never treats a missing cleanup result as success.
- `src/ai_assistant/domain/tasks.py` records the original task, step, and attempt as uncertain in one transaction and audits the decision without replaying the action.
- `src/ai_assistant/storage/database.py` restores the gate quarantine from unresolved cleanup evidence before any provider or tool can dispatch. An emergency stop cannot be reset while the cleanup remains unverified.
- `tests/integration/test_p107_runtime.py` adds one regression each for task cancellation and emergency stop. Both tests reproduced the old `CANCEL_REQUESTED` result before the fix; both pass after it and reopen the same disposable database to check quarantine, unchanged attempt identity, and no replay.
- `tests/integration/test_browser_chat.py` waits for the disposable Chromium page and renderer before navigation. This affects the fixture only and preserves the pairing, chat, progress, cancellation, and shutdown assertions. `docs/phase-1/P1-07_RUNTIME.md` records the fail-closed behavior.

Follow-up focused tests: **2 passed, 18 deselected in 14.71 s** with `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q --tb=short tests/integration/test_p107_runtime.py -k durably_quarantined`. Before the browser fixture adjustment, the complete run had **279 passed, 1 failed, 25 skipped in 246.11 s** (Chromium close exceeded the fixture timeout; the test reached teardown). A separate pre-adjustment attempt also timed out before pairing at CDP navigation. After the fixture adjustment, all three Chromium cases passed in **43.16 s** with `P104_RUN_BROWSER_FIXTURE=1` and `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q --tb=short tests/integration/test_browser_chat.py`. Ruff lint and format, mypy (51 source files), offline lockfile (92 packages), JavaScript syntax and both Git diff whitespace checks passed.

**Final follow-up result:** With `P104_RUN_BROWSER_FIXTURE=1`, `UV_OFFLINE=1`, and `PYTHONDONTWRITEBYTECODE=1`, `.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q -ra --tb=short` completed with **280 passed, 0 failed, 25 skipped in 153.51 s**, including all three Chromium cases. The same 12 Git, 8 LPAC and 5 symlink checks remain pending on the personal laptop. No runtime filesystem or Git capability, live provider, Ollama, or P1-08 feature was enabled. Existing index changes were left untouched.

## Latest readiness recheck

The current implementation was reviewed again following the owner's request to confirm completion. This continuation preserved the existing index and product code. This appended verification record is its only file edit.

The latest complete offline run used `P104_RUN_BROWSER_FIXTURE=1`, `UV_OFFLINE=1`, and `PYTHONDONTWRITEBYTECODE=1` with `.venv/Scripts/python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short -ra -o asyncio_default_fixture_loop_scope=function`. It finished with **275 passed, 5 failed, 25 skipped in 495.43 seconds**. The five failures comprised two Chromium response timeouts and three PowerShell 5 launcher process timeouts. All P1-07 runtime cases passed in that run, including the two durable cleanup quarantine regressions.

The failed areas were then checked in isolation, retaining the existing assertions and time limits. With the same browser opt-in, the three tests in `tests/integration/test_browser_chat.py` passed in **39.28 seconds**. The three previously failed cases of `test_powershell_launcher_starts_pairs_and_owns_only_its_child`, selected explicitly as `powershell5-normal`, `powershell5-failure`, and `powershell5-timeout`, passed in **19.12 seconds**. These rechecks support intermittent execution timing as the cause, while the complete run remains recorded as failed. A new single-run all-green result was not obtained during this continuation.

Ruff lint passed, Ruff format reported **64 files already formatted**, and mypy reported **49 source files with no issues**. `node --check src/ai_assistant/api/web/chat.js`, both staged and unstaged Git whitespace checks, and the unchanged `uv.lock` and `pyproject.toml` comparison against HEAD passed. The installed `uv.exe lock --check --offline` resolved **92 packages** and passed.

**Readiness is conditional.** P1-07 is implemented and its offline runtime, recovery, approvals, cancellation and browser behavior have passing evidence. The current office runner has intermittent browser/launcher timing failures. The 25 skipped Windows fixture cases still need the authorized personal laptop. The strict Windows run remains a separate unmet acceptance condition, with five symlink failures previously observed under strict opt-in because this office host lacks the required privilege. Dependencies, lockfile and local credentials were preserved. This continuation performed no staging, commit, push or P1-08 work.

## Final stabilization and office acceptance

This section supersedes the preceding readiness recheck for the current working tree. **Office acceptance passes. Personal-laptop strict acceptance is pending.**

### Diagnosis and repairs

- Browser teardown and several launcher fixtures owned only the direct process. A Windows virtual-environment redirector or a Chromium descendant could retain inherited pipe handles after that process exited. Failure cleanup could therefore leave descendants alive, and a subsequent test could inherit resource contention. The old browser cleanup could also raise a second timeout that obscured the original response failure.
- The launcher pairing fixture had two readers competing for the same stdout pipe. The main thread now joins the sole stdout pump before collecting its remaining output.
- Browser port selection probed and released port 8000 before the listener bound it. Each browser fixture now binds port zero inside its own listener and retains that socket. Chromium still uses the canonical origin and Host through the existing isolated resolver mapping.
- The shared Windows Job primitive now accepts a trusted environment and an explicit standard-handle list for disposable fixture launches. The process enters its kill-on-close, no-breakaway job at creation before resume. The new fixture owner closes the parent's copies of child pipe ends immediately and verifies the job becomes empty on success, assertion failure and timeout, including when the original parent already exited.
- Two added regressions check input/output/EOF handling and descendant cleanup after parent exit. The latter exposed that virtual-environment redirectors can add multiple processes to a tree. It checks the live descendant through an OS process handle and proves termination after fixture failure.

The original test deadlines, authentication, response, cancellation, shutdown and cleanup assertions remain enforced. No timeout increase or retry-to-pass wrapper was added. The investigation found reproducible lifecycle defects. The older timeout runs did not retain enough process diagnostics to attribute every occurrence to one cause. The repaired browser-to-launcher sequence and complete regression both pass with the original limits.

### Snapshot and file coverage

The combined index, working tree and untracked implementation was reviewed and tested as one checkout. The source/test/script and canonical-contract manifest covers 89 files. Its SHA-256 before the full run was `22821e95f5ca197d1bf98a53155016c3422da20cebf08d657c24abb75ae814e8`. The existing index manifest SHA-256 was `6539d6bdbbbf87d0ddd702cf381468ea27e103af43ab74e37730e5f98223ae47`. The verification report itself is excluded from the executable snapshot manifest so that recording results cannot change the tested code identity.

Both manifest hashes matched after the complete run. A post-run OS process inventory found zero disposable pytest browser or launcher processes matching the fixture temporary directories.

The stabilization changes are `src/ai_assistant/runtime/windows_job.py`, `tests/integration/fixture_process.py`, `tests/integration/test_fixture_process.py`, `tests/integration/test_browser_chat.py`, `tests/integration/test_local_launcher.py`, and this report. The two new fixture files are untracked and are included in both collection and quality checks. Existing staged work is preserved.

The count differences have concrete scope explanations.

| Metric | Reconciled scope |
| --- | --- |
| Tests | P1-06 had 284. P1-07 adds 20 runtime cases and one browser case, giving 305. Two stabilization regressions give 307 collected cases. |
| Python formatting | The earlier `src tests` command covered 64 Python files. The two new fixture files give 66, consisting of 49 application files and 17 test/helper files. |
| Repository-root formatting | Ruff 0.17.6 also includes Markdown in this command. Its verbose inventory now contains 66 Python files and 54 Markdown files, reporting 120 formatted files. It discovers `pyproject.toml` as configuration as well. Historical root counts used a different Markdown/file inventory from the narrower 64-file command. |
| Mypy | `mypy src` checks 49 physical Python files. The configured package command, `mypy --cache-dir nul`, reports 51 BuildSource entries because it additionally discovers the namespace directories `ai_assistant.api.web` and `ai_assistant.runtime`. Verbose discovery reproduced both extra entries. Both invocations pass. |

### Executed verification

Commands used the existing Python 3.12.16 environment. The real browser and launcher runs used authorized loopback access outside the restricted app sandbox. Tests were run serially in the complete run.

| Command or scope | Exact result |
| --- | --- |
| Browser and launcher suites together, `P104_RUN_BROWSER_FIXTURE=1`, `python -I -B -m pytest -q -p no:cacheprovider --tb=short --durations=10 -o asyncio_default_fixture_loop_scope=function tests/integration/test_browser_chat.py tests/integration/test_local_launcher.py -x` | 17 passed in 115.28 seconds |
| New fixture regression file after its correction | 2 passed in 1.03 seconds |
| Full office command below | **282 passed, 0 failed, 25 skipped in 164.49 seconds** |
| `python -I -B -m ruff check src tests` | All checks passed |
| `python -I -B -m ruff format --check src tests` | 66 files already formatted |
| `python -I -B -m ruff format --check .` | 120 files already formatted |
| `python -I -B -m mypy src` | No issues in 49 source files |
| `python -I -B -m mypy --cache-dir nul` | No issues in 51 source entries |
| `node --check src/ai_assistant/api/web/chat.js` | Exit 0 |
| Installed `uv.exe lock --check --offline`, with `UV_NO_ENV_FILE=1` | Exit 0, 92 packages resolved in 2 ms |
| `git diff --check`, `git diff --cached --check`, dependency/lockfile comparison against HEAD | Exit 0 |
| `git fsck --no-reflogs` | Exit 0, no corruption. It reported one dangling tree, which was left intact. |

Full office command, with `P104_RUN_BROWSER_FIXTURE=1`, `UV_OFFLINE=1`, `UV_NO_ENV_FILE=1` and `PYTHONDONTWRITEBYTECODE=1`.

```powershell
& .venv/Scripts/python.exe -I -B -m pytest -q -p no:cacheprovider -ra --tb=short --durations=10 -o asyncio_default_fixture_loop_scope=function
```

This single complete run includes all 20 runtime cases, atomic approval and budget tests, durable cleanup quarantine, verifier-only restart recovery, all three real Chromium cases, and both PowerShell launcher variants. It exercises actual listener startup, pairing, chat, linked task progress, cancellation, clean shutdown, expiry, duplicate-submission handling and failure recovery.

### Remaining acceptance condition

The 25 office skips are exactly 12 real-Git fixture cases, 8 LPAC cases and 5 symlink cases. The enrolled Git executable is unavailable at its required fixture path. The office host lacks the symlink privilege and reports WinError 1314. Skips are recorded as unverified.

Only the office host `ICOMM-AHMAD-HASS` is available in this session. The personal laptop is unavailable, so strict acceptance has **NOT RUN / PENDING** status. On that machine the same complete snapshot must run with all three opt-ins, `P104_RUN_BROWSER_FIXTURE=1`, `P106_REQUIRE_LPAC=1`, and `P106_REQUIRE_SYMLINKS=1`, targeting all 307 cases passed with zero failures and zero skips.

No new dependencies or lockfile changes were needed. Runtime filesystem/Git enrollment, live providers and Ollama remain disabled. The shared dispatch gate, atomic approvals, budget reservations, USD 27 ceiling and USD 3 reserve, cancellation, persistent emergency stop, verifier-only recovery and durable cleanup quarantine were preserved. No credential file, Git index, commit or remote was changed. P1-08 was not started.
