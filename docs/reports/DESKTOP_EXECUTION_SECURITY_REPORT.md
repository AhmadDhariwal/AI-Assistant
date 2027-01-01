# Desktop Execution Security Report (ADR-0005 / ADR-0007)

**Date:** 2026-12-15  
**Host:** Owner personal Windows 11 laptop (`D:\AI-Assistant`, branch `feature/P2`)  
**Overall Desktop Mutation Decision:** **`BLOCKED / FAIL`** — **`ALLOW_DESKTOP_ACTIONS` MUST REMAIN `false`.**

---

## 1. Security Architecture & Offline Verification (`PASS`)

- **Core vs Agent Trust Boundary:** Core owns `ExecutionGate`, SQLite, `Policy`, `ApprovalManager`, `TaskManager`, `Worker`, and `Executor`. The supervised per-user agent (`python -I -B -m ai_assistant.desktop`) receives only an ephemeral 32-byte launch secret over an anonymous inherited stdin pipe and communicates exclusively via closed JSON control frames (`<= 64 KiB`, HMAC-SHA-256 with directional keys, monotonic sequence counters, and duplicate-key rejection).
- **Non-Blocking Emergency Stop (`CrossProcessInterlock`):** Verified in `test_desktop_ipc.py`, `test_desktop_execution.py`, and `test_p2_integration.py` (all passed inside the `580/580` strict pytest suite). `ExecutionGate.lock` is held only for short SQLite/grant state transitions and released before out-of-lock target rechecks and blocking UIA/Win32 calls, guaranteeing emergency stop never blocks on a hung UIA worker. Any stop committed after `commit_invoke_boundary()` marks the attempt `unknown_outcome`, escalates via `WindowsJob` termination (`CleanupFailed` quarantines the runtime), forbids automatic replay, and requires verifier-only reconciliation.

---

## 2. Live Windows 11 Runtime Verification

| Component | Verdict | Observed Evidence |
| --- | --- | --- |
| **Live Named-Pipe ACL & Duplicate Rejection** | **`PASS`** | `WindowsPipe.server()` enforced `D:P(A;;0x0012019f;;;S-1-5-5-...)` and `FILE_FLAG_FIRST_PIPE_INSTANCE`; a second server on the same pipe name failed closed (`IPCError`). `WindowsIdentity.require_console()` (`session=2`, `S-1-16-8192`, `elevated=False`, `ui_access=False`), `WindowsPipe.client()`, and `validate_pair()` succeeded. |
| **Live `DesktopSupervisor.probe()` / `WindowsAgentEndpoint.open()`** | **`FAIL`** | **Real-hardware defect discovered:** `WindowsPipe.connect()` (`src/ai_assistant/desktop/ipc.py:117,159`) hardcodes `IO_SECONDS = 2.0` (`protocol.py:20`), whereas `python -I -B -m ai_assistant.desktop` (`-B` disables bytecode cache) takes `2.76–3.82 s` to import `pydantic` and `ai_assistant` on this Core i5-8365U CPU, causing `TimeoutError` before the child connects. |
| **Live COM MTA & Pre-Generated UIA Wrappers** | **`PASS`** | `comtypes 1.5.0` initialized COM MTA (`CoInitializeEx(None, 0) -> hr=0`) on a dedicated worker thread, loaded `comtypes.gen.UIAutomationClient`, instantiated `ComtypesControls.from_provisioned_mta()`, and joined cleanly on both Python `3.12.16` and `3.13.18`. |
| **Live Indicator Fixture (`windows_indicator.py`) Read-Only UIA** | **`PASS`** | Launched inside `WindowsJob`; `WindowsIndicatorReader` bound `AIAssistant.P2.Indicator.v1` (`1101`/`50020` `Off` `invoke=False`, `1102`/`50000` `Set On` `invoke=True`), read `"off"` via `SendMessageTimeoutW`, rejected a live second lookalike fixture instance (`IPCError`), confirmed `WindowsJob.cleanup()` quiesced both jobs in `0.0 s` (`active_count()==0`), and rejected stale HWND reads (`IPCError`). |
| **Live `Set On` UIA Mutation** | **`BLOCKED`** | `native_mutation_enabled=False`; zero real `Invoke()` wire opcode exists in `protocol.py`; `ALLOW_DESKTOP_ACTIONS=false`. |

---

## 3. Mandatory Security Gate — ADR-0007 Claim-to-Invocation Gap

Windows provides no kernel primitive to atomically fuse releasing a userspace lock (`CrossProcessInterlock` / `ExecutionGate.lock`) with entering `IUIAutomationInvokePattern::Invoke()`. If a thread is descheduled immediately after releasing the interlock and before calling `Invoke()`, an emergency stop can commit in that window while the resumed thread subsequently invokes the UI control. Holding the lock across `Invoke()` would instead allow a hung UIA provider to block emergency stop.

**Owner decision required between two architectural alternatives (neither chosen here):**

| Dimension | Alternative A — Cooperative Fixture Token | Alternative B — Pre-Release `STARTED`/`LAUNCHED` Commit |
| --- | --- | --- |
| **Mechanism** | Core issues a single-use, stop-revoked invocation token/kernel event; the cooperative Indicator Fixture `Set On` button handler checks it synchronously before changing state. | Amend ADR-0005 / ADR-0007 so `commit_invoke_boundary()` commits `LAUNCHED`/`STARTED` under `ExecutionGate.lock` *before* releasing the lock; concurrent stop escalates immediately to `TerminateJobObject` + verifier-only reconciliation. |
| **Pre-invocation guarantee** | Preserved strictly for cooperative targets implementing the token check. | Relaxes strict pre-invocation non-effect once the invoke boundary is entered; treats any post-claim race as `UNKNOWN_OUTCOME` + zero auto-replay. |
| **Applicability** | Fixture / controlled targets only (unmodified third-party Win32/UIA apps do not honor custom tokens). | Generalizes to arbitrary Win32/UIA targets contained inside a `WindowsJob`, at the cost of accepting rare `UNKNOWN_OUTCOME` races under concurrent stop. |
| **Precondition to enable** | Owner signs off on Alternative A **and** real UIA barrier tests pass against the cooperative fixture. | Owner signs off on ADR-0005/ADR-0007 amendment **and** real UIA stop/Job-kill/reconciliation barrier tests pass. |
