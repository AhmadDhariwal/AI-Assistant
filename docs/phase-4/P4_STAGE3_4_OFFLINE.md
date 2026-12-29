# Phase 4, Track C — Phone Screens for Stages 3 and 4 (Offline Report)

**Repository:** `D:\AI-Assistant-C` (branch `feature/P4-C`, base `2d0b343`)
**Newer:** the tracks are joined. The stand-in is gone, L3 to L6 are done, and several points below changed; see
[P4_INTEGRATION.md](P4_INTEGRATION.md). Since then, Stages 3 and 4 were turned on, tested on the phone and accepted (Stage 4 on 2026-12-29).
This report shows the state of 2026-12-26.
**Status:** Everything remains **OFF** in production (`ENABLED_STAGE = 2`, `DONE_FIXES = frozenset({"C1"})`). No commits or pushes were made. **Stage 5 was not started.**

---

## Stage Decisions

- **Stage 3 (Read and Stop): `OFFLINE READY FOR INTEGRATION`**
  - All 11 Stage 3 operations are implemented in `src/ai_assistant/remote/reading.py` with strict field-allowlist projection (`coding.read` summary-only; `system.status` stop state, queue, and budget only; `chats.read` omits `events_path`; `tasks.audit` allowlisted).
  - Persistent Emergency Stop uses `/v1/emergency-stop` with the device key alone, works while signed out and at full rate limits, is safe twice in a row, never claims done without laptop confirmation, refuses reset remotely, and retries once with a fresh counter on `401 UNAUTHORIZED`.
  - Remaining time warnings at 30 and 5 minutes render the exact message: `"Remote access and remote Emergency Stop end at HH:MM. Running work will continue on the laptop."`
  - Service Worker (`sw.js`) caches only stamped static shell files (never `/v1/*`, chat text, or pairing codes), deletes stale caches on activation, and serves `"Laptop offline"` on a cold offline start.
  - All Stage 3 backend, unit, and real-Chrome tests (XSS T06, Cache Storage, IndexedDB, `localStorage`/`sessionStorage`, 360/412/915 px responsive layouts, WCAG contrast, accessibility, zero console errors) passed.
- **Stage 4 (Chat): `OFFLINE READY FOR INTEGRATION`**
  - All 7 Stage 4 `TABLE` operations (`chats.create`, `chats.rename`, `chats.consent_review`, `chats.consent`, `chats.send`, `chats.stop`, `chats.events`) plus `PHONE_ONLY` helpers `remote.confirm_start` and `remote.models` are implemented and verified offline.
  - Real `PhoneConfirmations` (`src/ai_assistant/remote/confirmations.py`) verifies WebAuthn passkey UV using `remote/webauthn.py`, issues laptop-generated challenges bound to exact canonical `Claim`s (single-use, 60-second expiry, cleared on sign-out/rotation/revocation/remote-off), enforces required 64-hex `review_digest` binding for `chats.consent`, and covers the paired `chats.send` via `covered_by`.
  - Production handlers fail closed (`503 NOT_AVAILABLE`) whenever Track B's `C3`/`C4` signatures are absent. No mock fallback exists in production code.
  - Real-Chrome cloud send with virtual passkey (`test_real_chrome_stage4_cloud_send_with_passkey`), core conversation-mode/no-`/task`/no-voice enforcement, `EventHub` counter cleanup on uniterated streams, and 20 forced disconnects (state-first + `Idempotency-Key`, zero lost or duplicate messages) all passed.
  - **Integration dependency:** Requires merging Track B (`C3`, `C4`) and wiring handlers in `app.py` before turning on Stage 4.

> **Important:** All phone tests in this report are **offline/simulated phone runs** (software phone and Chrome with a virtual CTAP2 passkey). **Zero real-phone results** are claimed.

---

## Real vs. Simulated Boundary

| Layer | REAL in these tests | SIMULATED / Stand-in |
| --- | --- | --- |
| Core & gateway | Windows named pipes, gateway subprocess, HTTP/HTTPS server, `CoreLink`, `Authority`, `Phones`, `PhoneConfirmations`, `Services`, `Coordinator`, `EventHub`, SQLite | Windows service account (owner's SID), Tailscale Serve (loopback TLS proxy with SPKI pin), 12-hour clock |
| Browser & crypto | Headless Chrome, Service Worker, Cache Storage, IndexedDB, `localStorage`/`sessionStorage`, WebCrypto ECDSA P-256 signing, WebAuthn verification | Phone device/viewport (360/412/915 px), CTAP2 virtual authenticator with UV |
| Cloud chat | `Services` consent/reservation/ledger flow, `pydantic_ai` OpenAI streaming parser | `httpx.MockTransport` SSE chunks (zero paid AI requests) |
| Track B (`C3`, `C4`) | Exact signature check via `inspect.signature` | `TrackBStandInServices` inside `tests/integration/test_remote_stage3_4.py` only |

---

## What Works

### Stage 3 — Read and Stop
- Exact 11 operations: `chats.list`, `chats.read`, `tasks.list`, `tasks.read`, `tasks.audit`, `coding.list`, `coding.read`, `workflows.list`, `workflows.read`, `system.status`, `system.stop`.
- Strict allowlist dicts in `src/ai_assistant/remote/reading.py` prevent accidental leakage of newly added core fields. `coding.read` exposes summary fields only (no `proposed_changes`, `unified_diff`, `execution_approval`, `apply_approval`, `patch_digest`, `target_paths`, or `error_message`). `system.status` exposes stop state, queue counts, and budget fields only (no paths, settings, keys, or model details).
- `system.stop` only allows activation under `hub.gate`; reset stays refused (`403 LAPTOP_ONLY` signed in; `401`/`403` signed out).
- Persistent Emergency Stop bar in `frontend/src/phone/phone.component.html` asks once, bypasses `client.turn` so stalled requests never block it, retries once on `401 UNAUTHORIZED` with a fresh counter, and renders pending/confirmed/unconfirmed states explicitly.
- Refresh polling pauses when `document.hidden` and stays well below `60` reads / `10` writes per minute; lists are paged (20 chats, 50 messages, 20 tasks, 50 audit entries). Tapping **Refresh** on the Status tab refreshes both `remote.session` (time left/warnings) and `system.status`.
- Untrusted text renders strictly as plain text or safe AST markdown (`safe-text.ts`, `phone-markdown.component.ts`): zero `innerHTML`, zero `[style]`, strict `https://` link check.
- `gateway/server.py` `load_page()` stamps `/sw.js` with a 16-char SHA-256 shell version and exact sorted shell asset list.

### Stage 4 — Chat
- Exact 7 `TABLE` operations: `chats.create`, `chats.rename`, `chats.consent_review`, `chats.consent`, `chats.send`, `chats.stop`, `chats.events`, plus `PHONE_ONLY` `remote.confirm_start` and `remote.models`.
- Phone screens support new chat, rename, model picker, composer, live SSE streaming (`chats.events` with 120s deadline, 256 KiB cap, safe `_EventStream` cleanup, bounded reconnect without retrying `TOO_MANY_STREAMS`), stop reply, and state-first reconnect (`checkPendingSend`: reuses `Idempotency-Key` for local/mock, never repeats a confirmation for cloud).
- Cloud sends display provider, model, price limit, and exact messages in the review dialog before requesting the passkey scan; local and mock models require no fingerprint.
- `signing.ts` and `client.ts` include `params` and `Idempotency-Key` in `signedText()`, verified for parity against Python's `remote/webauthn.py`.
- Clear user-facing error messages for: model not available, session ended, budget reached, price changed, laptop offline, and too many requests.

---

## Stand-ins Used (`tests/` only)

- `TrackBStandInServices` in `tests/integration/test_remote_stage3_4.py` implements the exact `C3`/`C4` signatures from `D:\AI-Assistant-B\docs\phase-4\P4_TRACK_B.md`:
  - `create_chat(owner: str, title: str, *, key: str | None = None)`
  - `request_live_consent(owner: str, chat_id: UUID, body: ChatConsentRequest, *, session: str)`
  - `submit_message(owner: str, chat_id: UUID, key: str, body: MessageRequest, *, session: str, planning: bool = False)`
- Production handlers in `src/ai_assistant/remote/chatting.py` check `inspect.signature` and unconditionally raise `Refused(503, "NOT_AVAILABLE")` when `key` (on `create_chat`) or `session` (on `request_live_consent` and `submit_message`) is missing.
- Consent session key format matches Track B's contract verbatim: `phone:<device.id>:<device.session>`.

---

## Exact Verification Results (Final Code)

Ports `8000`, `8444`, and `49871` were verified free (`PORTS_FREE`) before running the full `pytest` suite.

| Command | Result |
| --- | --- |
| `npm run typecheck` (`tsconfig.app.json`, `src/phone/tsconfig.json`, `tsconfig.spec.json`) | **PASSED** (0 errors) |
| `npm test` (`ng test ai-assistant --watch=false`) | **46/46 files, 123/123 tests PASSED** |
| `npm run build` (`ai-assistant`, production) | **PASSED** — `488.54 kB` initial (`120.55 kB` transfer); pre-existing styles warning `77.53 kB` / `75.00 kB` |
| `npm run build` (`phone`, production) | **PASSED** — **`213.00 kB` initial** (`55.77 kB` transfer; well below 250 kB warning / 300 kB error budget) |
| `uv run ruff check src tests` | **PASSED** (`All checks passed!`) |
| `uv run ruff format --check src/ai_assistant/remote src/ai_assistant/gateway tests/integration/test_remote_stage3_4.py tests/integration/test_remote_stage3_4_browser.py tests/integration/soft_phone.py` | **PASSED** (`31 files already formatted`) |
| `uv run mypy src` | **PASSED** (`Success: no issues found in 156 source files`) |
| `$env:P104_RUN_BROWSER_FIXTURE = "1"; uv run python -m pytest -q` | **1799 passed, 50 failed, 23 skipped** in `1667.82s (0:27:47)` |

### Breakdown of the 50 non-passing pytest items (none in Track C)
All **Stage 1, 2, 3, and 4 remote/browser tests passed**, including the new H1/M1/M2/M3 regression tests and both real-Chrome Stage 3/4 tests. The 50 failures are pre-existing worktree environment issues outside Track C's scope:
- `tests/integration/test_coding_approval_reads_c1.py` (44 failed): `AGENT_NOT_INSTALLED` (`vendor/codex/` not present in this worktree).
- `tests/integration/test_codex_p304b.py` (1 failed): `PROBE_COMPILER_MISSING` (`vendor/llvm-mingw-*` not present).
- `tests/integration/test_hybrid_os_boundary.py` (1 failed): missing `vendor/llvm-mingw-*`.
- `tests/integration/test_native_sapi_host.py` (1 failed): missing `vendor/sapi-host-native/SapiHostNative.exe`.
- `tests/integration/test_policy_verifier_executable.py` (1 failed): `RUNTIME_VERIFIER_DENIED` (`vendor/whisper-cpp-v1.8.4-lpac/whisper-cli.exe` not present).
- `tests/integration/test_voice_conversation.py` (1 failed): `comtypes_installed=False` in worktree venv.
- `tests/integration/test_remote_phone_script.py::test_sim_failure_at_every_step_restores_everything[Administrator]` (1 failed): assertion string mismatch in untouched script test (`['The test stopped at: gateway. The administrator part failed.']`).

*(Note: `uv run pytest` without `python -m` initially hit `ModuleNotFoundError: No module named 'scripts'` on `tests/unit/test_provision_runtime.py`; running via `uv run python -m pytest` resolves the repo root import path.)*

---

## Fresh Independent Reviewer Audit & Fixes

An independent read-only review subagent audited `git diff` and all new Track C files with zero prior context: **0 Critical · 1 High · 4 Medium · 8 Low**.

**Fixed before final verification:**
- **H1 (High) — ABBA deadlock between `Phones._lock` and `PhoneConfirmations._lock`:** Moved `_notify_session_end()` outside `Phones._lock` in `close()`, `end_sessions()`, and `revoke_all()` (`phones.py`), and moved `self._phones.active()` and `self._phones.record_failure()` outside `PhoneConfirmations._lock` in `redeem()` (`confirmations.py`). Added concurrent churn regression test.
- **M1 (Medium) — `EventHub` counter leak on uniterated/failing `chats.events`:** Wrapped post-`hub.subscribe()` setup in `try/except BaseException` and replaced the bare async generator with `_EventStream` whose one-shot `_release()` runs in both `finally:` and `aclose()`. Added regression test closing without iterating.
- **M2 (Medium) — Optional `review_digest` on `chats.consent` confirmation:** Required a 64-char lowercase hex `review_digest` in `PhoneConfirmations._start()` for `chats.consent` and enforced unconditional equality against `consent_digest` in `_covered_match()`. Added regression test.
- **M3 (Medium) — `chats.send` fallback when `session` arg is missing:** Changed `chats_send` to unconditionally fail closed with `503 NOT_AVAILABLE` when `submit_message` lacks `session`. Added assertion to `test_real_production_services_without_track_b_refuses_c3_c4`.
- **M4 (Medium) — `emergencyStop()` counter race with concurrent signed writes:** Added a single retry with a fresh `device.next()` counter when `emergencyStop()` receives `401 UNAUTHORIZED`.
- **L1 (Low):** Added monotonic `_generation` check + `self._phones.active(device)` re-check before inserting minted token after releasing `_lock` for `verify_passkey()`.
- **L2 (Low):** Replaced `==` with strict `type(...) is int` / `type(...) is bool` comparisons in `_covered_match()`.
- **L4b (Low):** Stopped `followTurnStream` from retrying when the error code is `TOO_MANY_STREAMS`.

**Deferred Low items (documented, non-blocking for offline integration):**
- L3: Chat reload currently requests `after: 0, limit: 50`; chats >50 messages require paging via `"Load newer messages"`.
- L4a: Clean EOF at the 120s server stream deadline does not auto-resume while `active_turn` continues.
- L5: No explicit mock option in `<select id="ph-model">` when `mockMode` is true alongside configured profiles.
- L6: Minor UI hygiene (`newKey()` fallback, `closeChat()` clearing `pendingSend`, `setDraft()` clearing `pendingReview`, Emergency Stop bar during initial `loading`, friendlier strings for rare turn statuses in `explainTurnStatus`, `endClock` computed reactivity).
- L7: Transient DB errors inside `_EventStream._run()` now emit `event: error` (`unavailable`) and close cleanly. (Fixed as part of M1.)
- L8: H1/M1/M2/M3 regression tests were added; additional UI edge tests remain optional follow-ups.

---

## Changed and Added Files

**Modified (12 files — all within allowed boundaries):**
- `frontend/angular.json` — added `sw.js` asset to `phone` build target.
- `frontend/src/phone/client.ts` — `params`, `idempotencyKey`, `confirmation` support; fast-path `emergencyStop()` with 1 retry on `401`; `parseSseChunk()`.
- `frontend/src/phone/phone.component.html` — Stage 3/4 tabs, paging, Emergency Stop bar, warnings, cloud review dialog, composer, `refreshStatus()` button.
- `frontend/src/phone/phone.component.spec.ts` — `params` + `idempotencyKey` signing parity test matching Python.
- `frontend/src/phone/phone.component.ts` — Stage 3/4 state, paging, 30s hidden-paused refresh, cloud review + passkey flow, state-first reconnect, bounded SSE follow, `refreshStatus()`.
- `frontend/src/phone/signing.ts` — added `idempotencyKey` parameter to `signedText()`.
- `frontend/src/phone/styles.scss` — Stage 3/4 responsive styles (zero inline styles, WCAG AA contrast in light/dark).
- `src/ai_assistant/gateway/server.py` — `load_page()` stamps `/sw.js` version and shell-only asset list.
- `src/ai_assistant/remote/controller.py` — added `attach(handlers)`, passed `stage`/`fixes` to `Phones.handlers` and default `PhoneConfirmations`, cleared confirmations on `_take_down()`.
- `src/ai_assistant/remote/permissions.py` — **only `PHONE_ONLY`** extended with stage-4 `remote.confirm_start` (111) and `remote.models` (112); all 66 `TABLE` rows untouched; stdlib + `constants` imports only.
- `src/ai_assistant/remote/phones.py` — optional `stage`/`fixes` on `handlers()`/`_times()` (Stage 2 output byte-identical when `stage <= 2`), `on_session_end`, `verify_passkey`, `record_failure`, lock-safe `_notify_session_end()`.
- `tests/integration/soft_phone.py` — `idempotency_key`, `params`, `confirmation`, `emergency_stop()`, `confirm()`.

**Added (10 files):**
- `frontend/src/phone/models.ts`
- `frontend/src/phone/phone-markdown.component.ts`
- `frontend/src/phone/phone-stage3-4.spec.ts`
- `frontend/src/phone/safe-text.ts`
- `frontend/src/phone/sw.js`
- `src/ai_assistant/remote/chatting.py`
- `src/ai_assistant/remote/confirmations.py`
- `src/ai_assistant/remote/reading.py`
- `tests/integration/test_remote_stage3_4.py`
- `tests/integration/test_remote_stage3_4_browser.py`

**Confirmed untouched / invariant checks:**
- `ENABLED_STAGE = 2` and `DONE_FIXES = frozenset({"C1"})` in `src/ai_assistant/remote/constants.py`.
- Zero forbidden files edited (`app.py`, `services.py`, `coding/`, `scripts/`, `native/`, `frontend/src/app/`, CSP, `pyproject.toml`, `uv.lock`, ADR-0017, `P4_STAGE2.md`, `P4_IMPLEMENTATION_PLAN.md`, roadmap).
- Zero new dependencies added.
- `Principal("remote", ...)` appears only in `src/ai_assistant/remote/link.py`.
- Zero `os.environ`, `getenv`, `argparse`, `get_settings`, or `load_dotenv` in `src/ai_assistant/remote/` or `src/ai_assistant/gateway/`.

---

## Integration Notes for Track B and `app.py`

1. **Track B contract verified (`D:\AI-Assistant-B\docs\phase-4\P4_TRACK_B.md`):**
   - `reading.py` calls existing Stage 3 read/stop methods.
   - `chatting.py` calls `create_chat(owner, title, *, key=...)`, `request_live_consent(owner, chat_id, body, *, session=...)`, and `submit_message(owner, chat_id, key, body, *, session=...)` with session key `phone:<device.id>:<device.session>`.
2. **Wiring required in `app.py` (forbidden for Track C to edit):**
   - After constructing `RemoteController` and before `start()`/`turn_on()`, attach:
     `remote.attach(reading_handlers(services, coordinator, hub=hub) | chatting_handlers(services, hub))`
3. **`PHONE_ONLY` additions (stage 4):**
   - `remote.confirm_start` (111): required so the laptop issues a single-use challenge bound to the exact `Claim` before the phone invokes `navigator.credentials.get()`.
   - `remote.models` (112): returns only safe model labels, kind, max reservation, and price-expiry metadata without exposing settings, keys, or paths.
4. **Operational note — cold lazy imports vs. 2.5s heartbeat:**
   - First-time synchronous imports of `openai` and `pydantic_ai.models.openai` inside `Services._generate()` can block the event loop longer than `STALE_SECONDS` (`2.5s`), causing the gateway pipe heartbeat to drop with `503 REMOTE_OFF`. Integration/startup should pre-import or offload those imports before opening remote access for cloud chat.

---

## What Must Change to Turn On Stage 3 and Stage 4

1. Merge Track B (`C3`, `C4`) into the integration branch.
2. Wire `reading_handlers(...)` and `chatting_handlers(...)` into `RemoteController` via `remote.attach(...)` in `app.py`.
3. Resolve any operational cold-import stall for cloud chat (see Integration Note #4).
4. Complete real-phone verification per ADR-0017 and `docs/phase-4/P4_IMPLEMENTATION_PLAN.md` (first Stage 3, then Stage 4).
5. In `src/ai_assistant/remote/constants.py`, raise `ENABLED_STAGE` (`3`, then `4`) and add `"C3"`, `"C4"` to `DONE_FIXES` as reviewed code changes.
6. **Rebuild `frontend/dist/phone/browser/` and install the Windows gateway service again** so the staged gateway runtime picks up the updated `remote/permissions.py`, `gateway/server.py`, phone bundle, and `sw.js`.
