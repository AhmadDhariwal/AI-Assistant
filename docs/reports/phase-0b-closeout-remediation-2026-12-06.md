# Phase 0B-2 closeout — 2026-12-06

**READY WITH BLOCKERS**

Phase 0B-2 resolves the eight findings at the design level and verifies a clean locked build under Python 3.12.16. The owner must confirm the pending decisions and authorize the next phase. The sandbox could not create the standard Windows asyncio loop, so this checkout does not yet have native-loop smoke evidence. No Phase 1 runtime component was implemented or enabled.

## Findings and dispositions

The baseline is the [independent audit](phase-0b-codex-independent-audit-2026-12-06.md). “Specified” means an implementation contract with acceptance evidence defined. It does not mean a runtime security property was tested.

| Finding | Resolution | Evidence and gate |
| --- | --- | --- |
| SEC-01 — Windows/Git isolation | Pin trusted NTFS root identity. Validate typed path components and actual opened handles, deny reparse points and hard links or alias changes, and use same-handle I/O. Keep writes off until safe parent-relative creation is proved. Scope Git worktree and real metadata/index/object storage, reject indirections/alternates/config helpers, and require offline read-only process isolation plus no optional locks. | [Threat model](../04_SECURITY_AND_THREAT_MODEL.md), [API/tool contract](../06_TOOL_AND_API_CONTRACTS.md), SEC-WS-01–15. Win32 research does not prove containment. P1-06 must leave tools disabled if isolation cannot be demonstrated. |
| SEC-02 — API authentication | All sensitive routes, including audit/status and both stop actions, require the owner bearer token. Fail-closed settings, 256-bit minimum entropy, constant-time check, rotation, strict Host and Origin handling, JSON/size limits, minimal public health. | [API contract](../06_TOOL_AND_API_CONTRACTS.md), [sample configuration](../../.env.example), AUTH-01/02. |
| SEC-03 — Approval and runs | Exact action snapshot and reviewed fingerprint with scope identity, tool and version, expiry and actor. Serialize intent/consumption and launch against cancellation and the persistent stop latch. Report active cleanup separately from durable latch acknowledgment. Reconcile ambiguous effects without replay. | [ADR-0005](../adr/0005-policy-approval-and-safe-execution.md), [lifecycle](../05_DATA_AND_TASK_LIFECYCLE.md), APP/EXEC/REC tests. |
| API-01 — Lifecycle | Canonical task and step transitions, typed routes and errors, asynchronous cancellation, guarded resume and verifier-only reconciliation. Unique owner/key mapping, exact replay before new-work admission, bounded retention policy and no re-enqueue. | [Requirements](../02_REQUIREMENTS_AND_USE_CASES.md), [lifecycle](../05_DATA_AND_TASK_LIFECYCLE.md), [routes](../06_TOOL_AND_API_CONTRACTS.md), API-01/02. |
| DB-01 — Durability | WAL FULL and verified PRAGMAs on disk, one-connection in-memory profile, OS singleton lock, explicit immediate writes, transactionally versioned migrations, safe backup/restore and startup reconciliation. | [ADR-0003](../adr/0003-sqlite-first.md), [storage contract](../05_DATA_AND_TASK_LIFECYCLE.md), DB-01–03/REC-01. |
| COST-01 — Monthly hard stop | Durable integer micro-USD holds before billable attempts, uncertain-charge retention, versioned prices and rollover rules. $30 confirmed target, proposed $27 operational ceiling and $3 headroom pending. UsageLimits supplement ledger decisions. | [Cost policy](../09_COST_AND_DEPENDENCY_POLICY.md), [entities](../05_DATA_AND_TASK_LIFECYCLE.md), COST-01/02. |
| PRIV-01 — Data egress | Classify and redact before dispatch. Workspace release requires a scoped grant for the recipient, content and purpose. Secrets never egress. Recheck fallback, disable paid operation by default, and validate each provider's logging and retention controls before enablement. | [Egress](../06_TOOL_AND_API_CONTRACTS.md), [official provider research](../10_RESEARCH_REGISTER.md), PRIV-01/02/PROV-01. |
| PKG-01 — Locked build | Approved installed uv found under the actual Windows profile. Isolated lock check, locked sync and wheel/sdist builds passed using a temporary copy of the existing cache. Separate artifact installs and isolated imports passed. | Commands and results below. No project dependency changes. |

## Architecture and deliverables

The local-first modular monolith, single-process worker, standard SQLite and single Pydantic AI framework remain the selected architecture. The [architecture](../03_ARCHITECTURE.md) now shows the Task Manager as lifecycle owner, the gate as the order of record for dispatch/stop, and ModelGateway as the caller of the ledger/egress controls. All six Mermaid blocks were reviewed for semantic consistency. Phase 6 memory/autonomy is explicitly deferred. Mermaid rendering was not executed.

Changed existing files: README.md, .env.example, docs/00 through docs/10, ADR-0001/0002/0003/0005, and prompts/01_PHASE_1_CORE_FOUNDATION.md. ADR-0004 remains byte for byte identical. No ADR was added. New files are this report, the [canonical implementation backlog](../phase-1/P1_IMPLEMENTATION_BACKLOG.md), and eight prompts under [prompts/phase-1](../../prompts/phase-1/).

The frozen order is P1-01 Configuration and Bootstrap → P1-02 SQLite and Persistence → P1-03 Task Domain and Lifecycle → P1-04 Authenticated FastAPI → P1-05 ModelGateway and Privacy → P1-06 Policy, Approval and Safe Tools → P1-07 Worker, Orchestrator and Verifier → P1-08 Integration and Release Acceptance. Each prompt has prerequisites, scope, implementation sequence, acceptance criteria, required tests and reporting instructions. There is one lifecycle/storage/dispatch contract.

## Packaging and exact check results

`uv` below means the full path `C:\Users\Ahmad\AppData\Local\Microsoft\WinGet\Packages\astral-sh.uv_Microsoft.Winget.Source_8wekyb3d8bbwe\uv.exe`. The initially interpolated LOCALAPPDATA path did not exist in the sandbox and PATH lookup did not find uv. The installed executable at the explicit profile path worked without reinstalling. The successful run used a unique `$d` under `$env:TEMP`, temporary `UV_PROJECT_ENVIRONMENT` and `UV_CACHE_DIR`, `UV_NO_ENV_FILE=1`, `UV_PYTHON_DOWNLOADS=never`, `UV_OFFLINE=1` and `PYTHONDONTWRITEBYTECODE=1`. Copied the approved existing local uv cache with `robocopy <profile-cache> <temporary-cache> /E /SL /SJ /R:0 /W:0 /NFL /NDL /NJH /NJS`. Its exit 1 means files were copied. No package versions changed.

| Command | Exit | Observed output |
| --- | ---: | --- |
| `uv --version` | 0 | `uv 0.13.13 (f213d1e48 2026-12-04 x86_64-pc-windows-msvc)` |
| `uv lock --check` | 0 | `Using CPython 3.12.16`; `Resolved 92 packages in 3ms`. |
| `uv sync --locked` | 0 | `Using CPython 3.12.16`; `Resolved 92 packages in 4ms`; `Installed 90 packages in 6.69s` in a new temporary venv. |
| `uv build --out-dir <temporary-build-dir>` | 0 | `Building source distribution...`; `Building wheel from source distribution...`; produced `ai_assistant-0.1.0.tar.gz` and `ai_assistant-0.1.0-py3-none-any.whl`. |
| `uv tree --locked --depth 1` | 0 | `Resolved 92 packages in 2ms`; direct tree below. |
| `uv run --no-sync python --version` | 0 | `Python 3.12.16`. |
| `uv run --no-sync python -I -B -c "import ai_assistant; print(ai_assistant.__file__)"` | 0 | `D:\AI-Assistant\src\ai_assistant\__init__.py`. |
| `uv run --no-sync pytest -p no:cacheprovider -p pytest_asyncio.plugin` | 0 | `collected 1 item`; `tests\unit\test_packaging.py . [100%]`; `1 passed in 0.04s`. Pytest emitted its existing `asyncio_default_fixture_loop_scope` warning. Auto-load disabled; installed asyncio plugin loaded explicitly. |
| `uv run --no-sync ruff check --no-cache .` | 0 | `All checks passed!` |
| `uv run --no-sync mypy --cache-dir <temporary-mypy-dir> src/ai_assistant` | 0 | `Success: no issues found in 1 source file`. |
| `<temporary-python> -I -B -m zipfile -l <wheel>` and `-m tarfile -l <sdist>` | 0 each | Wheel listed ai_assistant/__init__.py and WHEEL/METADATA/RECORD; sdist listed PKG-INFO, pyproject, README and src/ai_assistant/__init__.py. |
| `uv venv --python <temporary-project-python> <artifact-venv>` | 0 each | Created separate install-whl and install-gz environments with CPython 3.12.16. |
| `uv pip install --python <artifact-venv-python> --no-deps ./build/<artifact>` | 0 each | `Resolved 1 package`; `Installed 1 package` for each wheel and sdist. Relative path used from unique temp root. |
| `<artifact-venv-python> -I -B -c "import ai_assistant,pathlib,sys; p=pathlib.Path(ai_assistant.__file__).resolve(); assert p.is_relative_to(pathlib.Path(sys.prefix).resolve()); print(ai_assistant.__version__, p)"` | 0 each | `0.1.0` from each venv's `Lib\site-packages\ai_assistant\__init__.py`. Outside the source tree and isolated from PYTHONPATH. |
| `git diff --check` and `git diff --cached --check` | 0 each | No whitespace errors. Git reported working-copy LF to CRLF normalization notices. |
| `git status --short --branch` | 0 | Unborn master, staged additions preserved, requested docs/config modified in worktree, backlog/report/prompts untracked. No runtime changes. |

```text
ai-assistant v0.1.0
├── fastapi[standard] v0.165.2
├── pydantic-ai-slim[google, openai] v2.79.0
├── pydantic-settings v2.16.4
├── python-dotenv v1.2.4
├── httpx v0.29.0 (group: dev)
├── mypy v2.4.1 (group: dev)
├── pytest v9.2.0 (group: dev)
├── pytest-asyncio v1.5.0 (group: dev)
└── ruff v0.17.6 (group: dev)
```

The first fresh online `uv sync --locked` exited 2. After three retries the `fastar==0.12.0` wheel on files.pythonhosted.org failed with `No such host is known. (os error 11001)`. A follow-up `uv build` logging wrapper pointed at the earlier sandbox's temp path and failed in Tee-Object before producing build evidence. The successful same-session cached commands above supersede those attempts. The first isolated artifact installs with an absolute argument exited 1 because the sandbox path contains a #; uv interpreted the path up to AC as a project and reported `does not appear to be a Python project, as neither pyproject.toml nor setup.py are present`. Imports for that attempt were skipped; both installs and imports then passed using relative arguments. The first documentation link check exited 1 while this report was still absent. The final isolated Python documentation check exited 0 and printed `120 relative Markdown links resolved, eight backlog entries/prompts, six Mermaid blocks`. The full diff scope check exited 0 and printed `Full tracked diff checked: 18 edited files; 11 untracked Markdown files, including prior audit`.

### Bounded offline model check

The locked environment's `python -I -B -c <bounded smoke>` launched a subprocess with `Agent(TestModel()).run_sync('Offline smoke', usage_limits=UsageLimits(request_limit=1))`. Initial egress guard blocked Windows asyncio's own loopback socketpair and exited 1 with `RuntimeError: network disabled for TestModel smoke`. Allowing loopback only left the child stuck and returned 124 after 25 seconds. A separate isolated Python probe of `asyncio.new_event_loop()` timed out after 12 seconds, exit 124, before creating any agent. An AF_UNIX diagnostic exited 1 (`module 'socket' has no attribute 'AF_UNIX'`). A selector without a self-pipe also exited 1 (`[WinError 10022]` when select received no descriptors).

The final `uv run --no-sync python -I -B -c $code` used a fresh locked venv, a 20-second subprocess timeout, and a test-only in-process asyncio selector without the Windows TCP self-pipe. The harness denied network connection, address lookup, I/O registration and cross-thread wakeups. It ran the same actual Agent/TestModel operation and returned `TestModel ran offline: success (no tool calls)`, exit 0. The framework run passed; ordinary Windows asyncio startup is not verified here. No runtime code or event loop policy was changed in the repository.

Phase 1 tests in the strategy, real workspace tests, live provider tests, native desktop tests and Mermaid rendering were not executed. No provider use or API spend. Direct fallback pytest/Ruff/mypy inside the old virtual environment were not needed because the isolated sync succeeded.

## Git and protected state

Index listing hash before and after: `40ff2c06e66a8df3548bd35088e5cf13662a8427` (40 entries). Started with no tracked unstaged modifications. The existing independent audit report remained unchanged by SHA-256. ADR-0004, pyproject.toml and uv.lock hashes matched. No staging, commit, remote change or push. The actual .env and assistant.db were not opened or modified. Their lengths and last-write timestamps matched the original metadata, and both remain ignored along with workspace/. The owner demo repository was neither entered nor inspected.

## Owner decisions and remaining risks

- Confirm or decline the proposed $27 spendable reservation ceiling and $3 headroom within the existing $30 budget.
- Before any live provider use, authorize the recipient/project/retention profile and exact scope. Confirm whether SENSITIVE egress should remain blocked or be considered later under a separate explicit release policy. Default is blocked.
- Confirm Phase 1 start. Validate ordinary Windows asyncio startup on an appropriate Windows host as part of P1-01 bootstrap acceptance; the Phase 0B framework smoke used the isolated selector fixture. The new Windows and Git containment tests, crash/stop coordination, and provider transport contracts are P1 acceptance work, with capabilities disabled until proven.

Next action: record owner decisions and acceptance of the Phase 0B verification scope. Then begin P1-01 only with explicit authorization.
