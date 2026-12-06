# Phase 0B-3 final owner decisions and readiness — 2026-12-06

**READY FOR PHASE 1**

The approved decisions are incorporated into the contracts and frozen work packages. The previously missing native Windows asyncio check passed. The [Phase 0B-2 report](phase-0b-closeout-remediation-2026-12-06.md) remains the evidence for locked sync, distribution builds and independent artifact imports. Phase 1 implementation requires separate explicit owner authorization. This closeout did not start P1-01.

## Confirmed decisions and spending contract

The owner approved a USD 30 monthly API/runtime budget, a USD 27 operational reservation ceiling, and a protected USD 3 safety reserve. The ledger uses UTC calendar months and integer micro-USD. In the same BEGIN IMMEDIATE transaction, the shared writer reads settled charges and all active holds and then admits an attempt only if their sum plus the conservative request bound is at or below 27,000,000 micro-USD for every possible billing month. That invariant applies across both providers, agent runs, retries and opted-in tests. Test runs have additional finite request and spend caps. The reserve is unavailable to the application. Settlement records actual usage and releases unused funds atomically. Unknown pricing and uncertain request bounds prevent sending. Ambiguous billing retains the full hold until reconciled. [Cost policy](../09_COST_AND_DEPENDENCY_POLICY.md), [ledger design](../05_DATA_AND_TASK_LIFECYCLE.md).

## Live provider development

The owner approved controlled OpenAI and Gemini development and agent testing. Ordinary tests and CI use offline models or mocks. A live run requires explicit opt-in, a reviewed provider/model/profile, a finite deadline, token/request/retry limits and a spending cap. Every attempt reserves funds before dispatch and records usage or an uncertain hold. SDK retries cannot bypass admission. Fallback requires separate destination authorization and a new egress check and reservation.

**Former historical decision, superseded by Phase 0C.1.** The original Phase 0B report included the following conditional policy, retained here solely as historical evidence.

> CI may run live only when its job, data and spend allocation are explicitly configured and authorized.

**Current policy, effective from Phase 0C.1.** CI is permanently offline. Configuration and authorization cannot enable live calls in CI. Run controlled live tests only outside CI under the [current test strategy](../07_TEST_STRATEGY.md#opt-in-live-provider-acceptance).

LIVE-01–03 require real response, planning, structured-output and tool-call/continuation evidence separately for both providers. Use harmless synthetic tool substitutes with no host effects. These are Phase 1 tests, after the gateway and shared gate exist. No real provider calls or external network requests were made during this closeout. [Test strategy](../07_TEST_STRATEGY.md).

## Data-egress permissions

| Data category | Permission |
| --- | --- |
| Synthetic test data | Allowed within an explicitly opted-in live-test profile. |
| Public information | Allowed for an enabled recipient and approved purpose, including opted-in live tests. |
| User instructions | Send minimum necessary content only to the owner-selected enabled destination. Apply stricter rules to embedded content. |
| Workspace source | Explicit grant for provider, exact model or destination, scope, purpose and expiration. Bind to the reviewed task/content snapshot. Public workspace material still needs this grant. |
| Personal information | Specific authorization for recipient, purpose and scope, plus minimization and redaction. |
| Sensitive information | Blocked by default, with no Phase 1 release path under the current decision. |
| Secrets and credentials | Never include in provider payloads, logs or test fixtures. |

Apply all applicable restrictions before sending and independently recheck them on retries, continuations and fallback. Live integration fixtures use synthetic or public data only. [API and egress contract](../06_TOOL_AND_API_CONTRACTS.md).

## Native Windows asyncio evidence

The requested host test ran outside the sandbox with approved uv 0.13.13 and the existing Windows CPython 3.12.16. It used only an ephemeral TCP port on 127.0.0.1. Child timeout 15 seconds, coroutine timeout five seconds. The default event-loop policy and project code were unchanged. An initial probe exited 1 on an ancillary all-tasks assertion after the TCP exchange. The corrected probe checked shutdown of the actual server sockets, both connection writers and the loop returned from asyncio.run. It exited 0.

```text
Windows CPython 3.12.16
Default loop created: ProactorEventLoop
asyncio.run entered: ProactorEventLoop
asyncio.sleep completed
Loopback TCP echo and connection shutdown passed
asyncio.run returned after clean shutdown
probe exit=0
```

Reproduction from `D:\AI-Assistant` in PowerShell:

```powershell
$uv = 'C:\Users\Ahmad\AppData\Local\Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.exe'
$env:UV_OFFLINE = '1'
$env:UV_NO_ENV_FILE = '1'
$env:UV_PYTHON_DOWNLOADS = 'never'
$code = @'
import subprocess, sys
assert sys.platform == 'win32' and sys.version_info[:3] == (3, 12, 16), sys.version
print("Windows CPython", sys.version.split()[0], flush=True)
probe = """
import asyncio
loop = asyncio.new_event_loop()
try:
    print('Default loop created:', type(loop).__name__, flush=True)
finally:
    loop.close()

async def echo(reader, writer):
    try:
        writer.write(await reader.readexactly(4))
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()
        handler_done.set()

async def main():
    global handler_done
    handler_done = asyncio.Event()
    running_loop = asyncio.get_running_loop()
    print('asyncio.run entered:', type(asyncio.get_running_loop()).__name__, flush=True)
    await asyncio.sleep(0.02)
    print('asyncio.sleep completed', flush=True)
    async with await asyncio.start_server(echo, '127.0.0.1', 0) as server:
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        try:
            writer.write(b'ping')
            await writer.drain()
            assert await reader.readexactly(4) == b'ping'
            await handler_done.wait()
        finally:
            writer.close()
            await writer.wait_closed()
    assert not server.is_serving()
    assert not server.sockets
    return_loop.append(running_loop)
    print('Loopback TCP echo and connection shutdown passed', flush=True)

async def bounded():
    await asyncio.wait_for(main(), timeout=5)

return_loop = []
asyncio.run(bounded())
assert return_loop[0].is_closed()
print('asyncio.run returned after clean shutdown', flush=True)
"""
try:
    sys.exit(subprocess.run([sys.executable, "-I", "-B", "-c", probe], timeout=15).returncode)
except subprocess.TimeoutExpired:
    print("Native asyncio probe timed out after 15 seconds", flush=True)
    sys.exit(124)
'@
& $uv run --offline --no-sync --no-env-file --python .\.venv\Scripts\python.exe python -I -B -c $code
"probe exit=$LASTEXITCODE"
exit $LASTEXITCODE
```

## Documentation and remaining limitations

Updated the charter, PRD, requirements, architecture, threat model, lifecycle/ledger, API and egress, test strategy, roadmap, cost policy, research register, and ADR-0002's provider-testing clarification. Updated README, the Phase 1 entry prompt, the canonical backlog and P1-02, P1-05, P1-07 and P1-08 prompts. The eight packages and their sequence remain fixed. [Canonical backlog](../phase-1/P1_IMPLEMENTATION_BACKLOG.md).

The Phase 1 runtime, budget admission implementation, permission enforcement and live provider behavior remain implementation and verification work. Verify actual prices, privacy settings and account entitlements before opting into live provider tests. Workspace/Git candidates stay disabled until their isolated tests pass. Phase 0 readiness establishes the baseline for implementation.

## Git and protected state

Preserved the 40 staged entries (index listing hash `40ff2c06e66a8df3548bd35088e5cf13662a8427`), existing reports and all unrelated working files. The diff from the opening workspace state is limited to the named Markdown documents and this report. No staging, unstaging, commits or pushes. No dependency changes. pyproject.toml, uv.lock and ADR-0004 match their opening hashes. .env and the user SQLite database were checked through metadata only, and their sizes and timestamps matched. The demo repository was not accessed.

## Closeout checks

| Check | Exit | Result |
| --- | ---: | --- |
| `git -c core.safecrlf=false diff --check` and `git diff --cached --check` | 0 each | No whitespace errors. |
| Scoped Markdown and backlog check | 0 | 141 relative Markdown links resolved, eight backlog entries/prompts, six Mermaid blocks. Mermaid rendering was outside this check. |
| `.venv/Scripts/python.exe -I -B -m pytest -p no:cacheprovider -p pytest_asyncio.plugin tests/unit/test_packaging.py` | 0 | 1 passed in 0.03s. Existing asyncio fixture-scope warning. |
| `.venv/Scripts/ruff.exe check --no-cache src tests` | 0 | All checks passed! |
| `.venv/Scripts/python.exe -I -B -m mypy --cache-dir <temporary-dir> src/ai_assistant` | 0 | Success: no issues found in 1 source file. |

The sandbox's initial wrapped `uv run --offline --no-sync --no-env-file` checks could not launch their test commands because uv could not write its sandbox interpreter-cache entry (access denied, error 5). The three package checks above ran directly from the project's existing virtual environment. The native host asyncio probe ran successfully through approved uv. The prior locked build evidence remains applicable because the package and lockfile were unchanged.
