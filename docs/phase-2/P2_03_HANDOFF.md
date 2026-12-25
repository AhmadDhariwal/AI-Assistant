# P2-03 handoff and ChatGPT reference

Repository `AI-Assistant` · Branch `feature/P2` · Base `6fc0575` · 2026-12-14

The owner accepted P2-02 and authorized P2-03 offline implementation and testing. The company laptop remains development-only. The personal laptop remains the primary runtime and final acceptance host. [Roadmap exception](../08_ROADMAP_AND_GATES.md#owner-approved-phase-2-development-exception) · [Accepted ADR-0007](../adr/0007-windows-interactive-execution-and-local-voice.md) · [P2-02 handoff](P2_02_HANDOFF.md)

## Delivered

- One repository-owned Win32 Indicator Fixture with a single window, `Off`/`On` static indicator and **Set On** button. Child IDs are 1101 and 1102. A per-launch instance tag is attached to the window. The state lives only in the fixture process. The fixture source was reviewed without launching the window.
- Two typed tools for a disposable offline test app with a trusted injected simulator. `fixture.observe_indicator` is scoped R1. `fixture.set_indicator_on` is R3 and requires the exact `Off` precondition. The direct-skill planner uses the application registry for these dotted IDs. Provider tool-name validation remains intact. The ordinary registry and settings have no fixture route.
- Enrollment captures process image, PID and creation time, Windows user, logon and session, root HWND/class and instance, and exact child IDs, HWNDs, parent/PID, runtime IDs, control types, and Invoke support. Both tools require a live matching scope. The approval snapshot includes the fixture alias and precondition plus scope digests and expiry. The existing approval manager consumes R3 approval in the durable attempt transaction. The simulator checks the consumed approval, fingerprint, expiry and scope again immediately before its in-memory effect.
- The simulator uses the existing offline grant/claim/start interlock. It changes memory synchronously under the core gate and waits for the simulated result outside it. The Executor stores target and precondition launch evidence separately from the receipt. The existing Worker invokes a fresh read-only verifier. Mutation success requires the same enrollment and the `On` state attributable to that attempt. A forged success receipt with `Off` still observed fails verification. Lost results, target replacement and inconclusive mutation evidence retain `UNKNOWN_OUTCOME`. Reconciliation stays verifier-only, with no automatic replay.
- The native reader candidate checks a pinned process, ownership by the existing Job Object and the existing live-console session checks. It validates the enrolled root and children, uses optional UIA for control metadata and Invoke-pattern availability, and reads the static indicator independently using Win32. The candidate has no native invocation and is outside the current agent wire protocol. The existing P2-02 named pipe and supervisor still expose the probe lifecycle only. [Microsoft UIA threading](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading) · [Native child identifiers](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getdlgctrlid)

## Native stop limitation and device acceptance

A separate agent can claim a grant, release the interlock, and be descheduled before entering UIA. The core can commit stop in that gap. A later invocation would violate the actual-start requirement. Holding the gate across the call is also unsafe because UIA provider behavior may block. The synthetic marker proves ordering only for the synchronous simulator. Every real mutation route stays disabled. [ADR-0005](../adr/0005-policy-approval-and-safe-execution.md) · [Microsoft Invoke behavior](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationinvokepattern-invoke)

With separate owner authorization on the personal laptop, enroll the exact fixture interpreter and script digests, launch within the owned job, bind a fresh fixture instance, qualify the pipe ACL and session behavior, and measure independent Win32 reads on the selected Windows/Python build. Test a lookalike window, stale/recreated HWND, changed PID, locked and disconnected sessions, actual UIA control identity and pattern, and timeout, stop, shutdown and job quiescence. For mutation, first obtain independent evidence at the actual native invocation boundary and owner approval of that protocol. Then require a fresh application approval per fixture mutation and independently read `Off → On` on the same enrolled instance. Outstanding Phase 1 HW-01, LOCAL-NET-01/02, billing reconciliation and portability remain applicable.

## Optional dependency proposal

Propose the Windows-only `desktop-uia` extra below. The reviewed resolution candidate is `comtypes` **1.5.0**, based on published metadata supporting Windows with Python 3.9+ and no required third-party dependencies. The project’s Python 3.12 and 3.13 compatibility with the actual UIA wrapper remains a personal-laptop acceptance item. [PyPI release metadata](https://pypi.org/project/comtypes/1.5.0/) · [Upstream source](https://github.com/enthought/comtypes)

```toml
[project.optional-dependencies]
desktop-uia = ["comtypes>=1.5.0,<1.6; sys_platform == 'win32'"]
```

After provisioning approval, update `pyproject.toml`, use `uv lock` to generate the optional dependency edge and resolved package entry in `uv.lock`, and review the version, marker, artifact hashes and frozen behavior on both supported Python minors. The reader expects reviewed, pre-provisioned UIA wrappers and a dedicated COM MTA worker. Existing `pyproject.toml` and `uv.lock` were preserved. No new dependency was installed or provisioned.

## Exact changed files

| File | Change |
| --- | --- |
| [docs/08_ROADMAP_AND_GATES.md](../08_ROADMAP_AND_GATES.md) | Records P2-03 authorization and remaining gates |
| [docs/phase-2/P2_IMPLEMENTATION_BACKLOG.md](P2_IMPLEMENTATION_BACKLOG.md) | Links package delivery and acceptance evidence |
| [docs/phase-2/P2_03_HANDOFF.md](P2_03_HANDOFF.md) | Consolidated handoff |
| [src/ai_assistant/api/app.py](../../src/ai_assistant/api/app.py) | Injectable synthetic fixture in the existing app factory |
| [src/ai_assistant/api/services.py](../../src/ai_assistant/api/services.py) | Disposable offline fixture composition and scope evidence |
| [src/ai_assistant/desktop/target.py](../../src/ai_assistant/desktop/target.py) | Typed enrollment and exact window/control validation |
| [src/ai_assistant/desktop/uia.py](../../src/ai_assistant/desktop/uia.py) | Read-only Win32 and optional UIA candidate |
| [src/ai_assistant/runtime/executor.py](../../src/ai_assistant/runtime/executor.py) | Separate trusted fixture launch evidence |
| [src/ai_assistant/runtime/worker.py](../../src/ai_assistant/runtime/worker.py) | Registry-resolved direct skill names |
| [src/ai_assistant/tools/desktop_fixture.py](../../src/ai_assistant/tools/desktop_fixture.py) | Typed R1 and R3 tools, simulator and verifier |
| [src/ai_assistant/tools/registry.py](../../src/ai_assistant/tools/registry.py) | Fixture scope and isolated registry composition |
| [tests/fixtures/windows_indicator.py](../../tests/fixtures/windows_indicator.py) | Native fixture source |
| [tests/integration/test_desktop_execution.py](../../tests/integration/test_desktop_execution.py) | Target, approval, execution, HTTP and recovery tests |

## Offline verification

The selected suite runs against the injected simulator, disposable storage, mocked providers, and the existing synthetic process fixture. The native Win32 window, named-pipe desktop operations, audio devices, live inference and paid APIs were outside the run.

```powershell
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
& .\.venv\Scripts\python.exe -I -B -m pytest -q -ra --tb=short -p no:cacheprovider -o asyncio_default_fixture_loop_scope=function `
  tests/integration/test_desktop_execution.py `
  tests/integration/test_desktop_ipc.py `
  tests/integration/test_p107_runtime.py `
  tests/integration/test_p108_acceptance.py `
  tests/integration/test_policy_and_approvals.py `
  tests/integration/test_conversation_lifecycle.py `
  tests/integration/test_task_lifecycle.py `
  tests/integration/test_http_chat.py `
  tests/integration/test_model_gateway.py `
  tests/unit/test_config.py
```

| Check | Result |
| --- | --- |
| Offline pytest command above | **315 passed in 50.55 seconds**, including 36 P2-03 cases. Zero failures or skips. Exit 0. |
| `.venv/Scripts/ruff.exe check --no-cache src tests` | All checks passed. Exit 0. |
| `.venv/Scripts/ruff.exe format --check --no-cache src tests` | 93 files already formatted. Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy` | No issues in 65 source files. Exit 0. |
| `.venv/Scripts/python.exe -I -B -m mypy --follow-imports=silent tests/fixtures/windows_indicator.py tests/integration/test_desktop_execution.py` | No issues in either file. Exit 0. |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` | 92 packages resolved in 2 ms. Exit 0. |
| `git diff --check` and `git diff --cached --check` | Exit 0 for both. Git printed an LF-to-CRLF advisory for the backlog. |
| Local documentation link and Git inventory checks | 33 local links and 13 P2-03 paths checked. The Git index SHA-256 matched its opening value. Dependency, settings, P2-02 protocol/supervisor, and HW-01 source diffs were empty. Exit 0. |

Development checks exposed a direct-skill naming conflict with the provider's schema and a fake control that lacked the actual pattern-query method. The direct path now resolves only registered application names, and the fake implements the pattern query. The final suite passed with both corrections.

## Git and P2-04 decision

P2-03 changes are unstaged. The staged P2-02 index was preserved. The shared candidate is the scoped source, tests and sanitized docs. The branch base already contains company-specific material. A transfer requiring exclusion should use a reviewed base and exclude company reports, raw benchmarks, `.env`, databases, credentials and downloaded models. No staging, commit or push occurred. Existing security defaults, USD 27 operational ceiling, USD 3 reserve and zero fallback remain in force.

**P2-04 readiness:** The synthetic lifecycle work is available as offline groundwork. P2-04 has not started and requires separate owner authorization. Personal-laptop desktop/audio qualification, dependency provisioning and runtime enablement remain separate. The native mutation proof remains open.
