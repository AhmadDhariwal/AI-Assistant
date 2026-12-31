# Phase 4 Stage 5 — Adversarial Review & Follow-up Fixes

**Status of this record (2026-12-29, commit `ad4d3c5`): Stage 5 was merged and off. The full run passed: 2,651 passed, 0 failed, 2 skipped.**
**Since then:** Stage 5 was accepted on 2026-12-30 for the phone test with invented data only, and stays locked in the ordinary Studio: [P4_STAGE5.md](P4_STAGE5.md).

- Sections 1 to 5 are the work of 2026-12-28 on branch `feature/P4-stage5` (base commit `d705797`; fresh review covered `git diff 68206c3..HEAD` plus the two previously unreviewed fixes in `68206c3`). It was committed as `ba0600f` and merged into `feature/P4` as `aa6efdd`. Sections 6 to 8 are the work of 2026-12-29 on top of that merge. It is not committed.
- At that commit, `ENABLED_STAGE = 4` and `DONE_FIXES = frozenset({"C1", "C2", "C3", "C4"})` in [constants.py](../../src/ai_assistant/remote/constants.py). The work in this document changed neither. On the Stage 5 branch the stage was still 3; the 4 comes from `feature/P4`. No new package, service, port, or database schema change was introduced.
- Testing discipline: No test was weakened and no time limit was raised. Every Critical, High, and Medium finding was reproduced with a failing test before fixing.

---

## 1. Fresh-reviewer audit of `git diff 68206c3..HEAD`

Six defects were found (**0 Critical, 2 High, 4 Medium**) and fixed, each with a regression test that failed on the unfixed code.

### F1 (High) — Abandoned search threads could pile up unboundedly

- **Cause:** `Services._lingering_searches` in [services.py](../../src/ai_assistant/api/services.py) tracked abandoned daemon research threads after the 0.5 s `RESEARCH_STOP_GRACE_SECONDS` window, but `execute_public_research` never enforced a cap. Repeated search + Emergency Stop + reset cycles against a stalled upstream could spawn unbounded lingering daemon threads.
- **Change:** Added `MAX_LINGERING_RESEARCH_THREADS = 2` in [services.py](../../src/ai_assistant/api/services.py) and checked `len(self._lingering_searches) >= MAX_LINGERING_RESEARCH_THREADS` under `self._research_lock` in `execute_public_research` before allocating an `_ActiveResearchRun`, spawning a thread, or consuming the authorization, raising `RetrievalError("RETRIEVAL_UNAVAILABLE")` (HTTP 503).
- **Test:** `test_abandoned_search_threads_cannot_pile_up_unboundedly` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* Failed with `TimeoutError: timed out` because the 3rd request spawned a 3rd blocked worker thread instead of failing fast with 503.
  - *After fix:* Passed — 3rd request returns HTTP 503 immediately, `call_count` remains 2, `remaining_credits` is unchanged, the unused authorization stays valid, and once the 2 blocked threads exit the 3rd authorization executes cleanly and returns 200.

### F2 (High) — Abandoned/lingering search thread could still access SQLite after abandon or `db.close()`

- **Cause:** Four race windows allowed an abandoned search worker to hit SQLite after `_abandon_research_run` returned (and after `shutdown()` + `db.close()`):
  1. `AdmittedLiveResearchLease.record_completion` in [admission.py](../../src/ai_assistant/retrieval/admission.py) set `_completed = True` and released `_lock` before calling `self._database.write(...)`. A concurrent `_abandon_research_run` saw `_completed == True` and returned early while the worker was still about to write to SQLite.
  2. `AdmittedLiveResearchLease.claim_search` and `claim_https_request` called `_check_stop(self._database, ...)` before checking `self._abandoned`.
  3. `Services._public_research` `except` handlers checked `if not run.abandoned:` and called `_apply_research_credits(...)` outside `run.commit_lock`, allowing a late worker to invoke `lease.record_completion` concurrently with `_abandon_research_run` / `db.close()`.
  4. `ResearchOrchestrator.run` ([research.py](../../src/ai_assistant/retrieval/research.py)), `HttpReadOnlyBrowserAdapter.navigate` ([browser_adapter.py](../../src/ai_assistant/retrieval/browser_adapter.py)), and `Services._public_research` performed database stop/admission checks before checking `abandoned()` / `cancel.is_set()` / `live_lease.is_abandoned`.
- **Change:**
  - [admission.py](../../src/ai_assistant/retrieval/admission.py): Added `self._completion_lock = Lock()` held across the `_completed`/`_abandoned` check and `self._database.write(...)`, added `allow_abandoned: bool = False` on `record_completion`, exposed `is_abandoned`, and checked `self._abandoned` before `_check_stop` in `claim_search` and `claim_https_request`.
  - [services.py](../../src/ai_assistant/api/services.py): Guarded both `except` cleanup blocks inside `with run.commit_lock:` checking `if not run.abandoned:`, passed `allow_abandoned` explicitly (`True` only from `_abandon_research_run` or an in-lock interrupted worker), checked `run.abandoned` inside `attach_lease` (immediately abandoning the lease in-memory if already abandoned), and checked `run.abandoned or run.cancel.is_set()` at the top of `_public_research`.
  - [research.py](../../src/ai_assistant/retrieval/research.py) & [browser_adapter.py](../../src/ai_assistant/retrieval/browser_adapter.py): Defined `abandoned()` before Step 1 and checked `abandoned()` / `cancel.is_set()` / `live_lease.is_abandoned` before every admission, database, audit, navigation, and synthesis step.
- **Test:** `test_record_completion_race_cannot_touch_db_after_abandon_returns` and `test_abandoned_search_never_touches_database_after_close` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* `test_record_completion_race_cannot_touch_db_after_abandon_returns` failed (`Failed: DID NOT RAISE RetrievalError`) because `claim_https_request` succeeded and read the DB on an abandoned lease.
  - *After fix:* Both passed — worker `claim_*` and `record_completion()` make 0 DB calls once abandoned; an abandoner blocks until any in-flight worker `record_completion` DB write finishes; unblocking a stalled search after `db.close()` produces 0 DB calls.

### F3 (Medium) — Settled 0-credit / 4xx Tavily responses flipped to uncertain credit on stop, and multi-search leases miscounted an abandoned 2nd search

- **Cause:** `AdmittedLiveResearchLease.abandon_and_summarize()` checked `self._search_dispatched and self._credits_consumed == 0 and self._credits_uncertain == 0`. If Tavily explicitly returned `200` with `usage.credits == 0` or a non-billable refusal (`400`, `401`, `403`, `422`, `429`, `434`), a subsequent Emergency Stop fabricated `credits_uncertain = 1` and deducted a credit. Conversely, on a 2-search lease where search 1 settled 1 credit and search 2 was abandoned in flight, `_credits_consumed == 1` prevented recording the uncertain credit for search 2.
- **Change:** Replaced the heuristic with an exact `_pending_dispatches: int` counter on `AdmittedLiveResearchLease` ([admission.py](../../src/ai_assistant/retrieval/admission.py)): `mark_search_dispatched()` increments `_pending_dispatches`; `record_search_settled()`, new `record_search_not_used()`, and `record_search_uncertain()` each decrement it; `abandon_and_summarize()` converts only remaining `_pending_dispatches` to `_credits_uncertain`. Updated [tavily.py](../../src/ai_assistant/retrieval/tavily.py) to call `record_search_not_used()` on HTTP `400`, `401`, `403`, `422`, `429`, and `434`.
- **Test:** `test_zero_credit_and_429_tavily_responses_are_not_flipped_to_uncertain_on_stop` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* Failed with `AssertionError: assert 996 == 997` (fabricated 1 uncertain credit after `usage.credits == 0`).
  - *After fix:* Passed — 0-credit response stays at 0 consumed / 0 uncertain after Emergency Stop (`live_research_run_completed`), HTTP 429 stays at 0 / 0 on abandon, and a 2-search lease with search 1 settled + search 2 abandoned records `(1, 1)` exactly once.

### F4 (Medium) — `PinnedIpHttpTransport` cancel-watcher thread leak, unwrapped `httpcore.RemoteProtocolError` / `ProtocolError`, EOF cancel gap, and `connect_tcp` socket cleanup

- **Cause:**
  1. In `GuardedHttpFetcher.fetch` ([network.py](../../src/ai_assistant/retrieval/network.py)), `_check_control(cancel, deadline)` ran *after* constructing `PinnedIpHttpTransport(target, ..., cancel=cancel)`. If cancellation or deadline expiry fired during DNS resolution or `claim_https_request`, `transport.close()` was never called, leaving the daemon `_watcher` thread running indefinitely.
  2. `PinnedIpHttpTransport.handle_request` and `_IterStream.__iter__` translated `httpcore.NetworkError` and `httpcore.TimeoutException` to `httpx.*`, but did not translate `httpcore.RemoteProtocolError` or `httpcore.ProtocolError`. When a peer closed without headers or mid-body (or when `sock.shutdown(SHUT_RDWR)` produced EOF before `sock.close()`), raw `httpcore.RemoteProtocolError` escaped `GuardedHttpFetcher.fetch` and bypassed `TavilySearchAdapter`'s uncertain-credit and cancel handling.
  3. `_read_bounded_body` did not call `_check_control(cancel, deadline)` after its chunk loop (risking returning a truncated EOF-delimited response if cancelled), and `PinnedIpNetworkBackend.connect_tcp` only closed/untracked `sock` on `TimeoutError`/`OSError`, not on `httpcore.ConnectError` raised inside its `try` block.
- **Change:**
  - [network.py](../../src/ai_assistant/retrieval/network.py): Ran `_check_control(cancel, deadline)` and timeout calculation *before* constructing `PinnedIpHttpTransport`; mapped `httpcore.RemoteProtocolError` and `httpcore.ProtocolError` to `httpx.RemoteProtocolError` and `httpx.ProtocolError` in both `PinnedIpHttpTransport.handle_request` and `_IterStream.__iter__`; added `_check_control(cancel, deadline)` after the read loop in `_read_bounded_body`; added `except BaseException:` cleanup in `PinnedIpNetworkBackend.connect_tcp`.
  - [tavily.py](../../src/ai_assistant/retrieval/tavily.py): Built headers/body and checked `cancel.is_set()` before constructing `PinnedIpHttpTransport` so `with httpx.Client(transport=transport, ...)` is entered immediately.
- **Tests:** `test_pinned_transport_not_leaked_and_protocol_errors_mapped`, `test_pinned_transport_maps_remote_protocol_error_and_repins_redirects`, and `test_real_socket_cancel_during_waiting_reading_and_redirect` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* Failed with `AssertionError: PinnedIpHttpTransport watcher leaked!` and `httpcore.RemoteProtocolError: Server disconnected without sending a response.`
  - *After fix:* All three passed — watcher never leaks, peer disconnects map to `RetrievalError("RETRIEVAL_NETWORK_ERROR")` (or `RETRIEVAL_CANCELLED` when cancelled), each redirect hop re-validates and re-pins its target IP while blocking private/disallowed redirects, and real loopback sockets cancel in `< 0.5 s` during waiting, reading, and redirects. **Corrected on 2026-12-29: this was true for HTTP only. For HTTPS see [F7](#6-f7--a-stop-did-not-end-an-https-request-2026-12-29).**

### F5 (Medium) — Laptop `decide_execution` skipped post-eligibility approval expiry check

- **Cause:** `CodingWorkflowManager._eligibility` ([workflow.py](../../src/ai_assistant/coding/workflow.py)) was moved to `asyncio.to_thread` for laptop requests too (`still is None`), opening a window where an execution approval can expire while Codex attestation runs. However, the post-eligibility expiry check in `decide_execution` remained guarded by `if still is not None:`, so an expired laptop approval was accepted.
- **Change:** Removed the `still is not None` gate around refreshing `now = self._clock()` and checking `now >= stored.expires_at` after `await self._eligibility(now, still)` in [workflow.py](../../src/ai_assistant/coding/workflow.py) (expiring the overdue approval when the session is active, catching `Conflict` if already closed, and raising `PublicError(410, "APPROVAL_EXPIRED", ...)`).
- **Test:** `test_laptop_execution_approval_rechecks_expiry_after_threaded_eligibility` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* Failed (`Failed: DID NOT RAISE Exception`) — returned HTTP 202 for an approval that expired during `_eligibility`.
  - *After fix:* Passed — raises HTTP 410 `APPROVAL_EXPIRED`.

### F6 (Medium) — Cross-thread torn reads/writes on `CodingWorkflowManager._state` and `_CodingTaskState`

- **Cause:** `Coordinator._projected` ([coordinator.py](../../src/ai_assistant/api/coordinator.py)) runs `self.project` -> `services.get_coding_task` -> `CodingWorkflowManager._detail_view` inside `run_in_threadpool` for both laptop and phone while the event loop mutates `self._state`, `state.events`, `state.status`, `state.apply_approval_*`, `state.patch_digest`, and `state.staged_changes`.
- **Change:** Added `self._state_lock = RLock()` to `CodingWorkflowManager` ([workflow.py](../../src/ai_assistant/coding/workflow.py)) protecting all in-memory reads and writes of `self._state` and `_CodingTaskState` fields (including `_detail_view`, `_emit`, `_prepare_review`, `create_task`, `list_tasks`, `get_task`, `_expire`, `decide_execution`, `_run_isolated_execution`, `cancel_task`, `cancel_all`, `apply_patch`, `rollback_patch`, `subscribe_events`, `shutdown`, and `_require_state`) while never holding `_state_lock` across DB calls, attestation, or I/O.
- **Test:** `test_coding_detail_view_never_sees_torn_state_under_concurrent_prepare_review` in [test_stage5_review_fixes.py](../../tests/integration/test_stage5_review_fixes.py).
  - *Before fix:* Failed (`AssertionError: assert False` on `hasattr(services._coding, "_state_lock")`).
  - *After fix:* Passed with concurrent `_prepare_review`, `_emit`, and reader thread calling `_detail_view`.

### Other audit areas checked (no defect found)

- **Pinned address enforcement on every connection and redirect:** Confirmed `GuardedHttpFetcher` uses `follow_redirects=False`, `max_keepalive_connections=0`, re-validates DNS and constructs a fresh `PinnedIpHttpTransport` per hop, and `PinnedIpNetworkBackend.connect_tcp` checks `host`/`port` against the pinned target and connects directly to `pinned_ip` without secondary DNS. Covered by `test_pinned_transport_maps_remote_protocol_error_and_repins_redirects`.
- **Laptop & phone concurrent single-use approval races:** Confirmed research approvals (`_research_lock` + `_active_research_auths` + session binding + atomic DB `live_research_auth_consumed`), coding execution approvals (atomic SQLite CAS `save_approval`), synthesis consents, live chat consents, and deletion approvals cannot be consumed twice concurrently. Covered by `test_laptop_and_phone_cannot_use_one_research_approval_concurrently` and `test_laptop_and_phone_cannot_consume_one_coding_execution_approval_twice`.
- **Text pattern equivalence (Unicode, case, split streams):** Exhaustively verified `_is_word_char` in [privacy.py](../../src/ai_assistant/llm/privacy.py) across all 1,114,112 Unicode code points (`0..0x10FFFF`) with 0 mismatches against Python `\w`, and verified `_STREAM_SUSPICIOUS_TAIL` and `_contains_email` across Unicode case-folding (`\u0130`, `\u017f`, `\u212a`, `\u0660`, `\U0001d400`, `\u00a0`, `\u200b`), mixed case, and split-stream chunk sizes (1, 2, 3, 5) in `test_unicode_case_and_split_stream_equivalence` ([test_privacy_and_stream_patterns.py](../../tests/unit/test_privacy_and_stream_patterns.py)) — 54/54 passed.

---

## 2. Review of the two previously unreviewed Stage 5 findings (`P4_STAGE5.md` rows 25 & 26)

[P4_STAGE5.md](P4_STAGE5.md) noted that the last Medium and one Low finding of the first Stage 5 review were fixed after the second look and had not been independently reviewed again. Both fixes (from commit `68206c3`, plus rows 23 and 24 for completeness) were audited:

| Row | Severity | File & change in `68206c3` | Review result |
| --- | --- | --- | --- |
| 25 | Medium | [privacy.py](../../src/ai_assistant/llm/privacy.py): changed `_CREDENTIAL` and `_SENSITIVE_MARKER` from `\s*[\"']?\s*` to `\s*(?:[\"']\s*)?` to prevent ReDoS on long whitespace runs. | **PASS (no defect).** Mathematically equivalent (`\s*` when no quote is present; `\s*["']\s*` when a quote is present) with 0 diffs across a full Cartesian grid of whitespace/quote/separator combinations, and linear runtime (`3.46–6.00 ms` at `N = 40,000` across adversarial inputs). |
| 26 | Low | [tasking.py](../../src/ai_assistant/remote/tasking.py): added `"diff capped"` to `_PRIVATE` so diffs truncated over `MAX_DIFF_CHARS = 32_768` by [verification.py](../../src/ai_assistant/coding/verification.py) (`"\n... [diff capped]\n"`) fail closed as `"laptop_only"`. | **PASS (no defect).** Verified `"[diff capped]"` is the only truncation marker emitted into `unified_diff`; `coding_review()` rejects any change matching `_PRIVATE` with `{"laptop_only": True}`, also enforces `len(payload) <= MAX_REPLY // 2`, and does not forward truncated `summary` or `verification` excerpts to the phone. |
| 23–24 | Medium (re-checked) | Core refusal of `workflows.advance` when `shown.get("laptop_only")`; strict `int` price validation in `research.consent` before storing consent. | **PASS (no defect).** |

---

## 3. Intermittent failure in `test_sidebar_and_chat_deletion`

- **Verdict:** **Page defects** in the Angular app ([conversation.store.ts](../../frontend/src/app/core/state/conversation.store.ts) and [app-shell.component.html](../../frontend/src/app/layout/app-shell/app-shell.component.html)), **not** a test defect. [test_ui01_browser.py](../../tests/integration/test_ui01_browser.py) was not modified.
- **Cause (three race conditions):**
  1. `ConversationStore.handleDeleted` pushed the toast `"This chat was deleted in another tab or window. Your list is up to date now."` **before** `await this.leaveDeleted(id)` completed. Meanwhile `leaveDeleted` immediately removed the row optimistically (dropping the list to 27 items) and called `this.closeActive()` (clearing `_activeId` to `null`) *before* `await this.loadConversations()` and `await this.selectConversation(next.id)`. The UI therefore announced `"Your list is up to date now"` and showed 27 rows before the server reload finished and while `open_chat()` was still `null`.
  2. `ConversationStore.loadPages` had no stale-response ticket guard (unlike `refreshActive`), so an older in-flight `GET /api/v1/conversations` response resolving after a deletion could overwrite `_conversations` and restore the deleted chat (`"Chat 05"`) into the list.
  3. `#ai-delete-chat-btn` and `.ai-sidebar__chat-delete` did not bind `[disabled]="conversations.deleting()"`. After deleting `"Chat 03"`, the row disappeared optimistically while `loadConversations()` was still running and `deleting()` remained `true`; clicking `#ai-delete-chat-btn` on `"Chat 01"` fired into the `if (this._deleting()) return false;` guard and was silently dropped (reproduced live on run 1 at `test_ui01_browser.py:195`). Conversely, `deleting()` must stay `false` while the confirmation dialog is open so cancelling the dialog still allows `UiDialogService` to synchronously restore focus to the delete button (`test_ui01_browser.py:178`).
- **Change:**
  - [conversation.store.ts](../../frontend/src/app/core/state/conversation.store.ts): Added `listTicket`/`appliedList` stale-response protection in `loadPages()` (bumped on optimistic removal in `leaveDeleted()` and in-place rename in `renameConversation()`); moved the `"deleted in another tab"` toast in `handleDeleted()` to *after* `await this.leaveDeleted(id)` finishes reloading and opening the replacement chat; separated `private deleteBusy` (review + dialog re-entrancy guard) from `this._deleting` (set `true` only while the confirmed delete + reload commits).
  - [app-shell.component.html](../../frontend/src/app/layout/app-shell/app-shell.component.html): Bound `[disabled]="conversations.deleting()"` on `#ai-delete-chat-btn` and `.ai-sidebar__chat-delete`.
  - Rebuilt production bundles (`npm --prefix frontend run build`) so `frontend/dist/ai-assistant/browser` includes the fix.
- **Tests & Results:**
  - Added 3 unit tests to [conversation-deletion.spec.ts](../../frontend/src/app/core/state/conversation-deletion.spec.ts) (2 failed before the fix; **9/9 passed** after).
  - Ran `P104_RUN_BROWSER_FIXTURE=1 .venv\Scripts\python.exe -m pytest -q tests/integration/test_ui01_browser.py -k test_sidebar_and_chat_deletion` **10 times alone**: **10/10 passed, 0 failed** (`38.3s, 28.7s, 28.3s, 27.9s, 29.1s, 27.4s, 28.6s, 28.2s, 28.4s, 29.6s`).

---

## 4. Angular 4-test failure (`crypto.randomUUID is not a function`) and fake-timer race

- **Proven cause 1 (global stub leak across spec files):**
  - Angular's `@angular/build:unit-test` Vitest plugin configures `isolate: false` (`frontend/node_modules/@angular/build/src/builders/unit-test/runners/vitest/plugins.js:128`), so spec files running sequentially in the same worker share `globalThis`.
  - [phone-integration.spec.ts](../../frontend/src/phone/phone-integration.spec.ts) (`makes request keys only from the secure random source`, lines 528–531) stubs `crypto` with `{ subtle, getRandomValues, randomUUID: undefined }` (and also stubs `isSecureContext`, `PublicKeyCredential`, `indexedDB`, `fetch`, `performance.now`, and `Math.random`) without ever calling `vi.unstubAllGlobals()` or `vi.restoreAllMocks()`. The same missing cleanup existed in [phone-stage3-4.spec.ts](../../frontend/src/phone/phone-stage3-4.spec.ts), [phone-stage5.spec.ts](../../frontend/src/phone/phone-stage5.spec.ts), and [phone.component.spec.ts](../../frontend/src/phone/phone.component.spec.ts).
  - **Proof before fix:** Running the 3 included files in a single worker with `phone-integration.spec.ts` forced first deterministically reproduced `TypeError: crypto.randomUUID is not a function` in `workflow.component.spec.ts` (2 tests) and `workflow-planning.spec.ts` (`offers continuation as a new request for unfinished work`, which then cascaded into `this.conversations.handleDeleted is not a function` inside `WorkflowComponent.run`'s catch block).
- **Proven cause 2 (fake-timer race surfaced during 3x full Angular runs):**
  - On full run 2/3 under parallel 50-file CPU load, `phone-integration.spec.ts` (`leaves the result of a write open, after longer than the laptop itself works on it`) failed at line 632 (`expect(page.chatBusy()).toBe(false)`). `page.submitMessage()` awaits real async WebCrypto `crypto.subtle.sign()` (OS thread pool, outside fake timers) before `PhoneClient.send()` arms `setTimeout(end, 40_000)`. Calling `vi.advanceTimersByTimeAsync(31_000)` immediately after `void page.submitMessage()` burned 31 s of fake time before the 40 s timer was registered.
- **Changes:**
  - Added `afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); sessionStorage.clear(); localStorage.clear(); })` to [phone-integration.spec.ts](../../frontend/src/phone/phone-integration.spec.ts), [phone-stage3-4.spec.ts](../../frontend/src/phone/phone-stage3-4.spec.ts), [phone-stage5.spec.ts](../../frontend/src/phone/phone-stage5.spec.ts), and [phone.component.spec.ts](../../frontend/src/phone/phone.component.spec.ts).
  - Updated `silent()` in [phone-integration.spec.ts](../../frontend/src/phone/phone-integration.spec.ts) to return a promise resolving when `fetch` is invoked (after `setTimeout` is armed) and awaited it before `vi.advanceTimersByTimeAsync(...)` in the three silent-laptop tests. No timeout values or assertions were changed.
- **Results:**
  - Forced-order single-worker repro (`phone-integration.spec.ts` first): **3/3 files, 75/75 tests passed** (0 unhandled errors).
  - Exact 3-file command (`npx ng test ai-assistant --watch=false --include=src/phone/phone-integration.spec.ts --include=src/app/shared/components/workflow/workflow-planning.spec.ts --include=src/app/shared/components/workflow/workflow.component.spec.ts`): **5/5 runs passed** (3 files, 75/75 tests each).
  - Full Angular test suite (`npx ng test ai-assistant --watch=false`): **3/3 runs passed** (50/50 files, 238/238 tests each).
  - `npm --prefix frontend run typecheck`: **passed, 0 errors**.

---

## 5. Verification summary of 2026-12-28 (before the merge)

| Check | Exact result |
| --- | --- |
| Targeted Python suites (13 files: `test_stage5_review_fixes.py`, `test_research_nonblocking_stop.py`, `test_privacy_and_stream_patterns.py`, `test_idempotency_c4.py`, `test_research_synthesis.py`, `test_external_retrieval.py`, `test_remote_permissions.py`, `test_remote_stage5.py`, `test_remote_stage5_joined.py`, `test_coordinator_p305.py`, `test_coding_workflow_p304c.py`, `test_coding_stream_c2.py`, `test_consent_session_c3.py`) | **568 passed, 0 failed, 9 skipped** |
| Post-format re-run (`test_stage5_review_fixes.py` + `test_privacy_and_stream_patterns.py`) | **65 passed, 0 failed** |
| Browser deletion check (`test_sidebar_and_chat_deletion`, `P104_RUN_BROWSER_FIXTURE=1`) | **10/10 passed, 0 failed** |
| Angular 3-file command (plus forced-order check) | **5/5 passed** (+ 1/1 forced-order), 75/75 each |
| Angular full suite (`npx ng test ai-assistant --watch=false`) | **3/3 passed**, 50 files / 238 tests each |
| Angular build & typecheck (`npm run build`, `npm run typecheck`) | **Passed, 0 errors** (pre-existing 2.54 kB CSS budget warning only) |
| `ruff check` & `ruff format --check` (all 9 touched/new Python files) | **Passed, 0 errors** |
| `mypy src` | **Passed, 0 issues in 159 source files** |
| `uv lock --check --offline` & `git diff --check` | **Passed, 0 errors** |

---

## 6. F7 — A stop did not end an HTTPS request (2026-12-29)

Found by an outside review. All real searches and pages use HTTPS.

- **Cause:** `PinnedIpNetworkBackend` tracked the TCP socket. `ssl_context.wrap_socket` moves the connection into a new socket and leaves
  the tracked one empty, so a cancel closed nothing. The tests before used only HTTP.
- **The proposed change was not used as it was.** It tracks the TLS socket, and the thread that stops closes it. It ended the requests on
  Windows too, but a fresh reviewer found a Medium defect in this way of closing: OpenSSL keeps the raw handle, and Windows can give the same number to a new
  connection. In a forced worst case, an unrelated connection lost bytes in 10 of 7,500 stops. A shutdown without closing does not wake the
  waiting thread on Windows.
- **Change** in [network.py](../../src/ai_assistant/retrieval/network.py): only the thread that uses a TLS socket closes it. It waits in slices of
  0.05 s and looks for a cancel after each. The time limit of the whole call is the same as before. A cancel also cannot close the TCP socket in the
  moment in which it becomes a TLS socket (same lock).
- **Tests:** [test_https_stop.py](../../tests/integration/test_https_stop.py), with a local TLS server and certificates made during the test.

| Test | Before | After |
| --- | --- | --- |
| Cancel in the handshake, while waiting, while reading; page and Tavily search | Ended after 7.9 s, the request's own limit | Less than 0.5 s |
| Emergency Stop through the real HTTP route at the same three moments, with the program's own transport | The search thread ended after 9.9 s | Less than 1 s. Nothing is left running, one unclear credit, counted once |
| Cancel before or while the socket is being wrapped | Not ended as a cancel | Ended as a cancel. The socket stays open until it has changed hands |
| Who closes a TLS socket | – | Always the thread that uses it |
| Slow website, long request, time limit (all longer than one slice) | – | Nothing lost or repeated, limit kept |
| Unknown certificate, wrong host name, expired certificate | Refused | Refused. No request is sent, so no key either |
| Sockets and watcher threads, also after a failed handshake | – | None left |

**Not changed:** the check of the search account (`/research/verify-account`) has no cancel. After a stop it can run on until its own limit of
10 seconds. It uses no credit.

---

## 7. What the merge made untrue (2026-12-29)

- [test_remote_stage5_joined.py](../../tests/integration/test_remote_stage5_joined.py) expected Stage 3 and 11 open operations. It now expects Stage 4
  and names the 18. All 28 of Stage 5 are still refused by the gateway, and by the core alone behind a wrong gateway.
- Sentences about Stage 3, 11 operations and "nothing was committed", and the list of lines in
  [The switches in the code](P4_STAGE5.md#the-switches-in-the-code).
- Both sides of the merge are kept: the "Stopped" and "Failed" marks of Stage 4, and the components of Stage 5, which load only at Stage 5.

---

## 8. Review and full run (2026-12-29)

**Review.** A fresh reviewer that wrote none of it read the uncommitted change and the places where Stage 4 and Stage 5 meet: 0 Critical, 0 High,
1 Medium, 4 Low. The Medium is the closing of the TLS socket (section 6). The Low ones: a rare raw error in the handshake, two protections without a
test, and old sentences in REMOTE_SETUP.md and ADR-0017. All are fixed. The second look left 0 Critical, 0 High and 0 Medium, and found
one new Low: a connection that Windows itself gave up was tried again without a pause until the time limit. It is fixed and has a test, but the reviewer has
not read this last fix.

**Full run**, on the laptop with the programs in `vendor/`, charger connected, nothing else running:

| Check | Passed | Failed | Skipped |
| --- | --- | --- | --- |
| Python, all 2,653 tests in one run, browser tests on (39 minutes) | 2,651 | 0 | 2 |
| Angular (50 files) | 241 | 0 | 0 |

The two skipped tests:

- `test_consent_session_c3.py:201`: this case cannot happen. The evidence lasts ten minutes and always ends before the sign-in.
- `test_real_git_broker.py:42`: it tests a missing Git. Git for Windows is installed here.

| Check | Result |
| --- | --- |
| SHA-256 of `git diff HEAD` and of the new file, before and after all checks | The same. Only the totals in this file and in P4_STAGE5.md were written afterwards |
| Type check, both builds | Passed. Two warnings: the laptop styles are 2.54 kB over their limit (older), and the phone page is 587 bytes over its limit (new since the merge) |
| Ruff check, mypy (159 files), lock check | Passed. `ruff format` still names only the older `scripts/build_codex_policy_enforcer.py` |
| Codex digest | `6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, unchanged |
| Real databases, SHA-256 before and after | The same |

**Not run:** a real phone, Tailscale, the gateway installation, administrator steps, paid requests, real searches. The merged program has therefore
not run on the phone or as the installed gateway.
