# P2-02 handoff and ChatGPT reference

Repository `AI-Assistant` · Branch `feature/P2` · Base `c168377` · 2026-12-14

The owner approved ADR-0007, the Indicator Fixture design and its observation and approval-required Set On scope, and the requirement to prove stop ordering at actual native invocation. The approval covers P2-02 offline implementation and testing. The personal laptop remains the sole runtime and final acceptance host. The company laptop is for implementation and offline testing. P2-03 has not started.

## Implemented

- A fixed, supervised standard-user Windows agent and one-shot readiness probe. `enable_desktop_ipc_probe` defaults to false and can be selected only in a disposable offline `test` configuration. `allow_desktop_actions` remains unavailable. The probe can authenticate, confirm readiness, and shut down. It has no UIA, audio, model, tool registry, shell, database, or browser route in the agent. The core uses its existing execution gate, audit, and startup reconciliation to control admission.
- One per-launch local named-pipe instance, a protected enrolled-logon DACL, remote-client rejection, specific client access rights, overlapped I/O and bounded operations. Both sides pin peer process handles and compare PID, creation time, executable, user, logon, session, integrity, and live console state. The core checks current job membership for the authenticated peer. The trusted Python entry point is also bound by digest. [Microsoft named-pipe access rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights) · [Job membership](https://learn.microsoft.com/en-us/windows/win32/api/jobapi/nf-jobapi-isprocessinjob)
- The fresh 32-byte launch secret travels through the allowlisted inherited anonymous bootstrap stream. Both peers exchange fresh nonces, authenticate the handshake and ordered identities using HMAC-SHA-256, then derive separate directional keys. A four-byte length precedes each frame, with a 64 KiB cap. The MAC covers the serialized body containing protocol version, channel, direction and sequence. The decoder rejects duplicate keys, malformed, swapped-role, unknown-operation, oversized and replayed frames. Failure closes the channel. The probe uses no persistent token and stores only redacted lifecycle events.
- The existing Job Object assigns the fixed child at creation with no breakaway and kill-on-close. After a shutdown acknowledgement the supervisor closes the channel, gives the job a bounded grace period, and can terminate the job and check that its process count reaches zero. A missing acknowledgement or result triggers cleanup. Unconfirmed cleanup quarantines the probe and closes admission through the existing gate. Peer checks reject a locked, disconnected, remote, elevated, non-interactive, changed, or stale session/identity. Native pipe cancellation requests completion before reusing a buffer. [Microsoft overlapped pipe connection](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-connectnamedpipe) · [Cancellation and buffer lifetime](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-cancelioex)

## Dispatch and stop decision

The offline interlock binds a single synthetic grant to an existing durable attempt, task, expiry, channel and stop generation. It rechecks the core gate and durable lifecycle state at grant, claim and the in-memory start marker. The marker itself is a synchronous state transition. Tests exercise stop before grant, before claim and while the worker is paused after claim; claim before stop; disconnects and lost messages; core and agent crash scenarios; failed durable stop; and restart with an unresolved attempt. They preserve one durable attempt, `UNKNOWN_OUTCOME`, verifier-only reconciliation and zero replay.

**Native ordering remains open.** A separate agent can claim permission, release an interlock, then be descheduled before its native call. A stop can commit and acknowledge in that interval while the agent still goes on to call UIA. Holding the interlock across a potentially blocking UIA call can instead prevent a bounded stop. The implementation exposes no native grant or mutation route. The offline marker provides concurrency evidence for the existing core gate and supplies no proof for that native call boundary. [Accepted ADR and implementation boundary](../adr/0007-windows-interactive-execution-and-local-voice.md#p2-02-implementation-boundary)

## Files and source references

| Path | Role |
| --- | --- |
| [README.md](../../README.md) | Approved development status |
| [docs/07_TEST_STRATEGY.md](../07_TEST_STRATEGY.md) | P2 offline/runtime split and approval |
| [docs/08_ROADMAP_AND_GATES.md](../08_ROADMAP_AND_GATES.md) | Canonical owner authorization and runtime gates |
| [docs/adr/0007-windows-interactive-execution-and-local-voice.md](../adr/0007-windows-interactive-execution-and-local-voice.md) | Accepted architecture and open native dispatch proof |
| [docs/phase-2/PHASE_1_TRANSITION_AND_PHASE_2_PLAN.md](PHASE_1_TRANSITION_AND_PHASE_2_PLAN.md) | Handoff decision and open Phase 1 requirements |
| [docs/phase-2/P2_IMPLEMENTATION_BACKLOG.md](P2_IMPLEMENTATION_BACKLOG.md) | P2-01–05 packages, prerequisites and evidence |
| [docs/phase-2/P2_02_HANDOFF.md](P2_02_HANDOFF.md) | This consolidated reference |
| [src/ai_assistant/api/services.py](../../src/ai_assistant/api/services.py) | Disposable test-run probe start and shutdown |
| [src/ai_assistant/config.py](../../src/ai_assistant/config.py) | Default-disabled validated opt-in |
| [src/ai_assistant/runtime/windows_job.py](../../src/ai_assistant/runtime/windows_job.py) | Pinned process membership query |
| [src/ai_assistant/desktop/__init__.py](../../src/ai_assistant/desktop/__init__.py) | Package boundary |
| [src/ai_assistant/desktop/__main__.py](../../src/ai_assistant/desktop/__main__.py) | Fixed agent entry point, agent-side verification |
| [src/ai_assistant/desktop/interlock.py](../../src/ai_assistant/desktop/interlock.py) | Offline grant/claim/start marker |
| [src/ai_assistant/desktop/ipc.py](../../src/ai_assistant/desktop/ipc.py) | Native pipe ACL, transport and cancellation |
| [src/ai_assistant/desktop/protocol.py](../../src/ai_assistant/desktop/protocol.py) | Versioned framing, authentication and replay defense |
| [src/ai_assistant/desktop/session.py](../../src/ai_assistant/desktop/session.py) | Process/token and console validation |
| [src/ai_assistant/desktop/supervisor.py](../../src/ai_assistant/desktop/supervisor.py) | Bootstrap, readiness, audit, shutdown and quarantine |
| [tests/integration/test_desktop_ipc.py](../../tests/integration/test_desktop_ipc.py) | Wire, mocked Win32, lifecycle and stop tests |

Related reference material includes the previously staged [Windows adapter comparison](WINDOWS_ADAPTER_EVALUATION.md), [Phase 2 specification](../../prompts/02_PHASE_2_WINDOWS_EXECUTION.md), [ADR-0005 dispatch and approval contract](../adr/0005-policy-approval-and-safe-execution.md), [lifecycle contract](../05_DATA_AND_TASK_LIFECYCLE.md), and [security model](../04_SECURITY_AND_THREAT_MODEL.md).

## Git synchronization and P2-03 readiness

The opening index held the seven P2-01 documentation changes. P2-02 edits and the new handoff are in the working tree. No staging, commit or push occurred. Review the index and working tree separately. The base already contains company reports and raw company HW-01 JSON. For a clean synchronization, select the reviewed Phase 2 source, tests and sanitized docs from an approved base that excludes those artifacts. Keep credentials, `.env`, databases and SQLite sidecars, downloaded models and binaries, raw provider billing exports, and device traces out of transfers.

**P2-03 verdict:** Offline IPC groundwork is available for review. Separate P2-03 authorization and the personal-laptop qualification plan remain pending. Before a real mutation, establish actual native start/stop ordering and verify the protected pipe ACL, wrong-session/peer rejection, virtual-environment child containment, cancellation cleanup, restart, and lock/disconnect behavior on the personal laptop. Device and provisioning authorization remain separate. Phase 1 HW-01, actual-runtime LOCAL-NET-01/02, cloud billing, and portability remain open. Runtime settings, data, and dependencies were preserved. The USD 27 operational ceiling, USD 3 reserve, and zero automatic cloud fallback still apply.

## Verification

Ran the selected suites with `UV_OFFLINE=1` and `UV_NO_ENV_FILE=1` using the repository's Python 3.12 environment.

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
& .\.venv\Scripts\python.exe -I -B -m pytest -q -ra -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function `
  tests/integration/test_desktop_ipc.py `
  tests/integration/test_p107_runtime.py `
  tests/integration/test_policy_and_approvals.py `
  tests/integration/test_conversation_lifecycle.py `
  tests/integration/test_task_lifecycle.py `
  tests/integration/test_http_chat.py `
  tests/unit/test_config.py
```

| Check | Result |
| --- | --- |
| Offline pytest command above | **230 passed in 38.41 seconds**, including 59 P2-02 cases. Zero failures and skips. Exit 0. |
| `.venv/Scripts/ruff.exe check --no-cache src tests` | All checks passed. Exit 0. |
| `.venv/Scripts/ruff.exe format --check --no-cache src tests` | 88 files already formatted. Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy` | No issues in 62 source files. Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy --follow-imports=silent src tests/integration/test_desktop_ipc.py` | No issues in 61 checked files. Exit 0. |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` | 92 packages resolved in 3 ms. Exit 0. |
| `git diff --check` and `git diff --cached --check` | Exit 0 for both. Git printed LF-to-CRLF advisories for two working-copy Markdown files. |
| `git diff --exit-code HEAD -- pyproject.toml uv.lock src/ai_assistant/llm/hw_benchmark.py tests/integration/test_hw01_benchmark.py tests/unit/test_hw01_thresholds.py` | Empty diff. Exit 0. |
| Markdown local-link, anchor and change-inventory check | 8 Markdown files, 66 local links, and 19 total change paths verified. Exit 0. |

During development one malformed-version test encoded a Boolean as an integer while constructing its wire payload. The test now builds the malformed payload using raw JSON serialization, and the final suite passes. An ad hoc type check that followed imports from the new test reached older Phase 1 test modules with existing annotation errors. The configured application type check above passed. The tests used synthetic IPC, disposable storage and the existing synthetic process tree fixture. Native Windows pipe and session integration, real desktop or audio, provider calls and hardware qualification were outside this run.
