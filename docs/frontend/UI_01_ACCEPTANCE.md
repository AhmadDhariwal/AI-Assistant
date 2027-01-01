# UI-01 · Sidebar chats, chat deletion and Coding page layout

Date: 2026-12-25. Host: personal laptop, `D:\AI-Assistant`, `feature/P2`, on top of `5f187e7`. Status: implemented, awaiting owner review.

This is follow-up UI work, not Phase 4. All checks were offline with disposable databases. No provider, Tavily or live Codex call was made, and the real `data\assistant.db` was not opened. There is no new dependency, migration or change to limits, budget, broker, WFP, LPAC, research or planning code.

## What changed

**Sidebar.** The menu and chats share one scrolling area. The logo, New conversation and a one-row footer stay visible. Each chat is one line with the full title on hover. The open chat is highlighted and scrolled into view. "Load more" reaches chats after the first 50. Sign out is in the top bar from 768px and in the drawer below that.

| Size | Full chats without scrolling | Required |
| --- | --- | --- |
| 1227×565 | 4 (before: 0) | 3 |
| 1440×900 | 8 | 8 |
| 1920×1080 | 14 | |
| 768×1024 | 12 | |
| 390×844 (drawer) | 3 | |

**Coding page.** Files with run details and a wider diff are on top, and verification is full width below with failed checks first. The timeline uses readable names and shows each text once. The seven stages use rows of 7, 4 + 3, 2 + 2 + 3 or 1. A saved task without a diff explains why. Long goals are shortened in history and shown in full in the open task. Applying a patch asks for confirmation, and Reject stays one click. The server's approval rules did not change.

## What deleting a chat does

| Removed | Kept |
| --- | --- |
| Title and all messages | Reservations, usage, holds and settled totals |
| The chat's text in linked workflow records | Those records' identifiers, statuses, times, references and costs, hidden from lists |
| Lines quoting the chat in another chat's task list | Audit records, including the deletion approval reference |
| Evidence, queries and unsent requests held in memory | Coding task history, including the goal of each task |
| | Existing backups. A restore applies the deletion again |

The review step returns an approval that lasts 120 seconds, works once and is bound to the owner, chat and revision. The routes and refusals are in [06](../06_TOOL_AND_API_CONTRACTS.md). Deletion reuses `ConversationRepository.purge()`.

## Results

| Check | Result |
| --- | --- |
| Full pytest, once, `P104_RUN_BROWSER_FIXTURE=1`, 1,432 tests in three parallel groups | 1,426 passed, 3 failed, 3 skipped |
| New backend deletion tests | 10 passed |
| New Chromium tests, five sizes, light and dark | 2 passed, 0 CSP violations, 0 unexpected console errors |
| Angular typecheck, tests, build | Clean, 98 passed, built with one size warning |
| Ruff, format, mypy, lock check | Clean |

The three failures:

- `test_local_launcher.py::test_real_local_launcher_pairs_and_stops_with_redirected_stdin`, both PowerShell variants. They need port 8000, which the owner's running Studio was using. **Not verified in this run.**
- `test_hybrid_coordination.py::test_shared_admission_cancellation_and_release[cancel-local]`. A 3-second timeout expired under parallel load. Run alone, its group passed 3 times out of 3.

Two skips also need port 8000: `test_research_synthesis.py:729` and `test_ui_retrieval_research.py:594`. The third, `test_real_git_broker.py:42`, was already skipped on this host.

After the full run, one frontend fix was made: a "chat deleted" answer is now tied to the chat the message was sent to. The bundle was rebuilt, and the Angular tests plus the UI-01, Studio workflow, account, toast, Angular integration and orchestration browser tests passed again.

## Changes to existing tests and scripts

- `test_studio_workflows.py` and `test_orchestration_browser_p305e.py` now confirm the new apply dialog.
- `verify_p304c_angular_e2e.py` and `run_p304c_live_browser_qualification.py` do the same. These scripts were **not run**.

## Remaining issues

- The stylesheet is 77.02 kB, above the 75 kB warning and below the 96 kB error limit. The limit was not changed.
- A chat listed by a workflow that is running in another chat cannot be deleted until that workflow finishes.
- The filter searches loaded chats only. It says so when older chats are not loaded.

## Screenshots

Before and after at all five sizes: [before](assets/screenshots/ui-01/before) and [after](assets/screenshots/ui-01/after).
