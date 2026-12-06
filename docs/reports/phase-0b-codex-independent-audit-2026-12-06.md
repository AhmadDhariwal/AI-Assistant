# Independent Phase 0B audit — 2026-12-06

Scope: read-only review of the Windows checkout at `D:\AI-Assistant`, the requested baseline documents, package, tests, and official public provider documentation. The only repository deliverable is this report.

## A. Executive verdict

**NOT READY FOR PHASE 1**

Keep the local-first modular monolith, Pydantic AI, and standard-library SQLite. The package imports under Python 3.12 and its one smoke test passes, but the Phase 0 exit gate requires verified packaging and an agreed security, storage, and API baseline. The locked build and sync remain unverified. The current contracts also permit unauthenticated owner actions, leave races at the filesystem and approval boundaries, and cannot guarantee the stated monthly hard stop. These are design and verification blockers. Implementing the Phase 1 runtime remains the next development phase after the gate closes.

## B. Verification scorecard

| Area | Result | Evidence |
| --- | --- | --- |
| Architecture | PARTIAL | Coherent monolith and provider boundary. Execution and recovery ownership need clarification. |
| Documentation and ADRs | PARTIAL | All requested artifacts present. Phase 0 completion, cost ownership, and some cross-document contracts are inconsistent. |
| SQLite | PARTIAL | Reasonable engine and transaction design. In-memory mode, durability, migrations and reconciliation need precise contracts. |
| Security and approvals | FAIL | Design does not yet enforce the stated path, owner authentication and atomic execution guarantees. |
| API contracts | PARTIAL | All ten routes named. Shared schemas, authorization and state/error behavior are incomplete. |
| Packaging | PARTIAL | Editable package import verified in existing environment. Wheel, sdist, and locked environment recreation are NOT VERIFIED. |
| Providers | PARTIAL | Native adapter imports, public identifiers and Standard rates verified. Application adapters and provider contract tests are absent. |
| Costs | FAIL | Post-call accounting without reservation cannot enforce a USD 30 hard ceiling. |
| Testing | PARTIAL | One packaging test passed. Runtime tests exist as requirements only. |
| Windows UI, browser, coding agents, remote PWA, voice, advanced autonomy | NOT APPLICABLE | Scheduled for later phases. |

All requested documents exist, including AGENTS.md, README, configuration samples, lockfile, documents 00–10 and ADRs 0001–0005. ADR numbers are contiguous and unique. ADR-0001 gives a credible scale and operational rationale, 0002 compares framework alternatives, 0003 justifies SQLite for a single owner, and 0004 records the owner's explicit decision. The decision to use deterministic policy in 0005 is justified; its accepted status does not establish that the mechanism is fully specified or implemented. The exact owner-approved paths in ADR-0004, the charter, threat model and sample configuration agree. The charter and cost policy exclude consumer subscriptions while the PRD still asks the owner to confirm this. README's blueprint disclaimer is accurate, but its merge instructions are stale for this checkout, and the PRD's claim that Phase 0B is finalized and architecture's “Active Core Monolith” should be qualified.

The intended Phase 1 design has configuration and FastAPI intake, a Task Manager for legal transitions, a bounded background worker for task claims, an Orchestrator for execution order, a Pydantic AI agent behind a provider-neutral ModelGateway, a typed Tool Registry, deterministic Policy Engine and Approval Manager, a distinct executor and Task Verifier, and SQLite repositories. Define one claim/state transition owner, one retry budget shared across SDK and orchestration layers, and one executor entry point. Keep provider-native continuation objects inside the gateway and approvals under application control. Pin Phase 1 to one server process while the worker, latch and dedicated writer assume one process. Windows UIA is Phase 2, browser and coding-agent adapters Phase 3, outbound relay and mobile PWA Phase 4, voice Phase 5, and scoped memory/autonomy Phase 6. The last is present in the roadmap and runtime summary but missing from the main future-component list. The selected stack needs no additional agent framework or service.

All six Mermaid diagrams in [03_ARCHITECTURE](../03_ARCHITECTURE.md) were reviewed for semantics. Rendering was not executed.

| Diagram | Consistency check |
| --- | --- |
| Overall system | Shows the main layers and deferred integrations. Make API-to-queue/claim, the policy-to-executor gate, and separate Phase 6 scope explicit. |
| Task flow | Worker appears to change DB state directly, skipping the Task Manager and READY state on the ordinary path. R3, verification failure and cancellation are missing or split out. |
| Approval flow | Owner appears to call Approval Manager directly. READY occurs after consumption here and at decision time in the HTTP contract. The handoff to execution omits final policy/stop checks and durable intent. |
| Provider routing | Diagram gives the Orchestrator a budget gate while the component text gives it to the gateway. Use one durable charge/reservation decision. |
| Windows control | Authenticated IPC to a per-user controller is coherent. Session 0 is a possible service deployment, not an established Phase 1 runtime property. Phase 2 still needs envelope freshness, replay checks and target binding. |
| Remote flow | Outbound connection and offline queue agree with ADR-0001. Show authorization on delivery and replay-safe binding of remote approvals before Phase 4. |

## C. Critical and high-priority findings

| ID / severity | File and section | Issue, evidence and impact | Recommended resolution | Phase 1 blocking |
| --- | --- | --- | --- | --- |
| SEC-01 / High | [ADR-0004](../adr/0004-workspace-security-boundary.md) Decision rules 1–5, [ADR-0005](../adr/0005-policy-approval-and-safe-execution.md) §5, [04](../04_SECURITY_AND_THREAT_MODEL.md) Additional Controls | The path is checked before I/O, leaving a race if a path component changes. NTFS hard links do not resolve like reparse points. Git top-level and a discovery ceiling do not establish where Git metadata, config, linked objects or the index live. A read could reach protected data, and ordinary status may refresh the index. | Preserve the owner-approved paths. Specify trusted root identity, validation of the opened object and same-handle I/O with reparse protection, a hard-link policy, a Git metadata and trust boundary, sanitized Git environment/config, and a read-only status contract. Use temporary Windows fixture tests for directory swaps, links, metadata redirection and no index writes. | Yes, real workspace/Git execution |
| SEC-02 / High | [04](../04_SECURITY_AND_THREAT_MODEL.md) Local API Authentication, [06](../06_TOOL_AND_API_CONTRACTS.md) §3 | Bearer auth is optional for mutations, and private reads have no explicit authentication. Reset requires the owner, but the contract cannot identify the owner when auth is off. Host, CORS and JSON narrow browser risks but cannot authenticate a native local client or an allowed-origin client. | Require local owner auth on task, audit, approval and stop/control surfaces. Limit public health output. Specify token setup/storage, missing/invalid token responses, fixed production Host allowlist, JSON media-type handling, and Origin/CSRF rules for browser use. Test activate and reset separately. | Yes, API enabling task or control access |
| SEC-03 / High | ADR-0005 §§3–6, [05](../05_DATA_AND_TASK_LIFECYCLE.md) §§5–6, 06 Approval/Stop | Approval consumption, intent and stop checks are described independently. No durable dispatch protocol closes cancel/stop vs. claim, a crash after consumption, or stale approved authorization. Decision payload does not echo what the user reviewed. | Define canonical serialization and bind the decision to a displayed action/fingerprint and owner identity. Atomically check active step, authorization, TTL and stop state, consume, claim, and record intent. Define stop versus dispatch ordering, process-tree cleanup, persistent latch/reset and stale or uncertain outcome reconciliation. A fingerprint is binding evidence, not owner authentication. | Yes, approval/executor integration |
| API-01 / High | 06 §3, 05 §§5–6, [02](../02_REQUIREMENTS_AND_USE_CASES.md) Task lifecycle | VERIFYING and NEEDS_USER_INPUT have no cancellation contract, NEEDS_USER_INPUT has no resume path, and recovery transitions fall outside the legal table. Approval rejection can be BLOCKED or CANCELLED. A synchronous 200 promises both signaling and final cancellation. Replay versus stop/budget ordering is undefined. | Define a complete state/recovery and race table, including multi-step progress, rejection and cancellation while effects are uncertain. Freeze typed schemas, HTTP status precedence and error mappings before wiring routes to workers. | Yes, task and control API |
| DB-01 / High | [ADR-0003](../adr/0003-sqlite-first.md) Connection and Migrations, 05 §§1–6 | Mandatory WAL on every connection contradicts plain in-memory support. Separate in-memory connections see separate DBs. WAL NORMAL can lose recent commits on power loss, undermining durable intent/approval/budget state. A process-local writer does not serialize multiple application processes. | Separate file and memory profiles, verify returned journal mode, define single-process startup and durability requirement (use FULL where power-loss durability is required). Specify transactional script/version handling and recovery of READY, approved or consumed steps, latch and usage reservations. Test migration failure and restore. | Yes, persistence for task execution |
| COST-01 / High | [09](../09_COST_AND_DEPENDENCY_POLICY.md) §2, 05 logical entities, 06 intake/status | The monthly test sums completed estimates. Two concurrent calls can both pass, and even one expensive call may overshoot the remaining balance. A timeout can incur charges without a returned usage record. An asynchronous task cannot return the original HTTP 503 after intake. | Reserve a conservative upper bound atomically before every billable attempt, apply effective-date rates and reconcile usage or retain uncertain reservations. Define scope/timezone/rounding, owner opt-ins, unknown-rate behavior and the queued-task outcome when dispatch budget fails. | Yes, paid provider operation |
| PKG-01 / High | [08](../08_ROADMAP_AND_GATES.md) Phase 0, [pyproject](../../pyproject.toml), [uv.lock](../../uv.lock) | `uv` was unavailable in PowerShell. A pre-existing editable installation is present but cannot establish build, lock freshness or clean install. No checked-in P1-01–P1-08 backlog was found. | Make the approved uv binary available, verify the locked build and sync in an isolated environment, and record numbered work items and acceptance criteria. | Yes, Phase 0 gate |
| PRIV-01 / High | ADR-0001 Security, ADR-0002 fallback, 06 §1 tools, 09 §1 | “Local-first” execution coexists with provider-bound prompts and tool output. Scoped read permission and untrusted-data framing do not authorize transmitting file contents. Paid Gemini alone also does not define data treatment under optional data contribution settings. | Specify data classes, egress authorization, redaction/minimization, provider-specific terms and opt-ins, and recheck egress on fallback. Verify with local request fixtures. | Yes, private data sent to live providers |

### Security detail

Hierarchical containment is preferable to prefix matching. Require a component-aware Windows path grammar before normalization, including mixed separators, traversal, rooted-relative and drive-relative names, UNC, device/extended paths, ADS, reserved names with suffixes and trailing spaces/dots, and malformed/post-decoding inputs. Treat unknown reparse tags and directory enumeration replacements as fail-closed cases. Explicitly align strict descendant access with the positive test for listing the root itself. Separately define denial for credential files and Git internals inside the allowed tree. The owner boundary itself is sound. The insufficiency is in the enforcement design, and ADR-0004 was left intact. [Microsoft NTFS link semantics](https://learn.microsoft.com/en-us/windows/win32/fileio/hard-links-and-junctions), [Git environment variables](https://git-scm.com/docs/git#Documentation/git.txt-GITCEILINGDIRECTORIES).

Default deny, the R0–R4 taxonomy, exact typed argument binding, expiration and single use are sound design goals. Section 06's initial-tool R4 wording should distinguish globally prohibited actions from denied Phase 1 actions that ADR-0005 classifies as approval-eligible R3 in a later phase. Define audit correlation and redaction across persisted instructions, arguments, results and HTTP responses. Decide which audit failure blocks execution and how the record reflects a process that exits or an operation that completes after cancellation.

### SQLite detail

The relative URL resolves against a trusted project root and the absolute Windows example is plausible. Define allowed schemes and forms, invalid URL handling and directory creation as a server-owned startup action. Keep `busy_timeout=5000` and `foreign_keys=ON` per connection before transactions. Set and verify WAL on writable file initialization, and verify it on reader handles. A dedicated single writer, bounded reader threads, explicit `BEGIN IMMEDIATE` and short commits around (outside) external I/O fit the architecture. Set explicit Python transaction mode. Apply ordered migration and `user_version` changes in the same transaction, reject unknown newer schemas, and specify how script execution avoids implicit commits. Online Backup API is appropriate. Specify backup location and access, restore integrity checks and retention, and how to handle a busy checkpoint with live readers. A file's existence, a sqlite3 connection, schema migrations, repositories and worker integration are separate milestones. The user database's metadata confirms only that a file exists. The isolated memory probe returned `('memory',)` for a WAL request. [SQLite PRAGMAs](https://www.sqlite.org/pragma.html), [In-memory connection behavior](https://www.sqlite.org/inmemorydb.html).

### Endpoint review

Common gaps apply to all routes. Define and validate the full response and error schemas, request ID provenance, auth status codes, normalized content type and malformed JSON behavior, CORS/Origin handling, identifier validation, bounded strings and metadata, and request/audit redaction. Replace the illustrative error details field with typed per-code schemas where needed.

| Endpoint | Contract present and remaining decision |
| --- | --- |
| GET /health | 200 example. Decide liveness vs readiness, degraded DB status and public response fields. |
| POST /api/v1/tasks | 202 new, 200 replay, 409 conflict, 422 invalid, 503 budget/stop. Define payload normalization, key grammar/scope/retention and concurrent insert, replay precedence, 429 rate limiting, full response, and allowlisted provider/model overrides. |
| GET /api/v1/tasks | Page wrapper. Define full summaries, deterministic ordering, status validation, minimum limit/offset and result privacy. |
| GET /api/v1/tasks/{task_id} | 200 detail and 404. Define typed/redacted plan, steps, result, usage and approvals. |
| POST /api/v1/tasks/{task_id}/cancel | 200/404/409 present. Resolve optional JSON body vs mandatory Content-Type, repeated cancellation, omitted states and asynchronous termination outcome. |
| GET /api/v1/tasks/{task_id}/audit | 200/404 and limits. Define exact audit shape, stable order with a tie breaker and response/pagination envelope. |
| GET /api/v1/approvals | 200 and example fields. Define status filter/default, stable pagination, displayed action/args and redaction. |
| POST /api/v1/approvals/{approval_id}/decision | 200/404/409/410 present. Define typed response, exact approval or rejection transition, expired/decided precedence, stale displayed action and stop/cancel races. |
| GET /api/v1/system/status | 200 fields identified. Define billing window, counted states, remaining/reserved budget and whether 70% advisory is log-only. |
| POST /api/v1/system/emergency-stop | 200 and activate/reset semantics. Define owner proof, repeated calls, response shape, persistent latch, and the distinction between cancellation requested and process exit observed. |

### Providers and pricing

Public API IDs, limits and rates checked on 2026-12-06 against official pages. These are active public API entries, with no shutdown found for these IDs in the official schedules. Project-specific entitlement, quotas, request behavior, and billable tests are NOT VERIFIED. Rates below are Standard USD per million input / cached input / output tokens for the listed text use, with provider-billed reasoning/thinking included in output where applicable. A future Standard rate change is unverified where no schedule is identified. [OpenAI catalog](https://developers.openai.com/api/docs/models), [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning), [OpenAI deprecations](https://developers.openai.com/api/docs/deprecations), [Gemini catalog](https://aistudio.google.com/docs/models), [Gemini pricing](https://aistudio.google.com/docs/pricing), [Gemini deprecations](https://aistudio.google.com/docs/deprecations).

| Public API ID | Context/input and maximum output | Standard input / cached / output | Relevant restrictions and price changes |
| --- | --- | --- | --- |
| [gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna) | 1,050,000 total / 922,000 input / 128,000 output | $0.10 / $0.01 / $0.50 | Chat Completions function calling only with reasoning effort none; use Responses for built-in tools. |
| [gpt-6.1-terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra) | 1,050,000 / 922,000 / 128,000 | $1.00 / $0.05 / $5.00 | Tool calling requires Responses. |
| [gpt-6.2-sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) | 1,050,000 / 922,000 / 128,000 | $2.00 / $0.10 / $10.00 | Responses and Chat Completions. Use Responses for built-in tools. Separate Ultrafast rate change below. |
| [gpt-6.2-astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra) | 1,050,000 / 922,000 / 128,000 | $8.00 / $0.40 / $40.00 | Responses and Chat Completions. Use Responses for built-in tools. Separate Ultrafast rate change below. |
| [gemini-3.5-flash-lite](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) | 1,048,576 input / 65,536 output | $0.30 / $0.03 / $2.50 | Explicit cache storage $1.00 per million tokens per hour. |
| [gemini-3.8-flash](https://aistudio.google.com/docs/models/gemini-3.8-flash) | 1,048,576 input / 65,536 output | $0.75 / $0.075 / $3.75 through 2026-12-31, then $1.50 / $0.15 / $7.50 from 2027-01-01 | Cache storage increases from $0.50 to $1.00 per million tokens per hour on the same date. [Exact pricing row](https://aistudio.google.com/docs/pricing#gemini-3.8-flash). |
| [gemini-4-hydrogen](https://aistudio.google.com/docs/models/gemini-4-hydrogen) | 1,048,576 unified / 65,536 synchronous or up to 1,048,576 with long decode | $1.50 / $0.075 / $7.50 | Implicit caching only. Long decode has separate API requirements. |
| [gemini-4-neon](https://aistudio.google.com/docs/models/gemini-4-neon) | 1,048,576 unified / 65,536 synchronous or up to 1,048,576 with long decode | $3.00 / $0.15 / $15.00 | Paid only. Implicit caching only. |
| [gemini-4-carbon](https://aistudio.google.com/docs/models/gemini-4-carbon) | 1,048,576 unified / 65,536 synchronous or up to 1,048,576 with long decode | $4.00 / $0.20 / $20.00 | Paid only. Implicit caching only. |

OpenAI's four model cards document 2× input/cache and 1.5× output for prompts above 272K input tokens, across the full request. Cache writes can be charged separately. OpenAI's pricing page lists GPT-6.2 Sol/Astra Ultrafast at 3× Standard through February 28, 2027 and 6× starting March 1, 2027 Pacific time. That is separate from Standard. Gemini's published thinking-inclusive prices agree with the register. Add its missing 3.8 Flash cache storage schedule, Gemini 4 exact unified limits and Neon/Carbon cache restrictions. The Gemini Free Tier data-use concern is supported by the pricing page. Treat Paid Tier and no contribution opt-in as owner privacy requirements and evaluate the terms applicable to the actual billing account. [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [Gemini pricing and tier terms](https://aistudio.google.com/docs/pricing), [Gemini long decode](https://aistudio.google.com/docs/long-decode).

Pydantic AI has native OpenAI Chat/Responses and Google adapters, typed structured output, framework limits, deferred tool requests and offline model doubles. Its local symbols imported. The OpenAI Agents SDK is OpenAI-first and supports custom, OpenAI-compatible and beta Any-LLM/LiteLLM adapters. ADR-0002's “requires LiteLLM” overstates the constraint. Google ADK has native Gemini and broader connectors including LiteLLM, with a separate runner/session model. ADR-0002's ADK comparison should distinguish the documented OpenAI connector route from an exclusive requirement. Pydantic AI alone covers the two-provider design. [Pydantic OpenAI](https://pydantic.dev/docs/ai/models/openai/), [Pydantic Google](https://pydantic.dev/docs/ai/models/google/), [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/models/), [Google ADK](https://adk.dev/agents/models/).

The sample provides blank provider/model settings and source has no embedded model IDs. There is no settings parser or gateway to verify selection, fallback or normalization. Add an offline contract for both adapters covering request shape, tools and structured output independently, reasoning/cached token accounting without double-counting, incomplete/invalid output, errors and retry exhaustion. Define which layer owns HTTP retries, respect retry hints within task deadlines, and disable or count provider SDK retries. Treat caller-supplied model overrides as application allowlist selections. TestModel exercises agent control flow and a transport fixture is needed for adapter translation.

### Budget and dependencies

The 70% advisory ($21), 85% warning ($25.50), and 100% stop ($30) are documented alongside routing opt-ins, at most two retries, eight agent iterations, ten tool calls, wall time bounds and a repeated-call stop. Define when thresholds fire, how retries/fallback and SDK requests count, what constitutes the same normalized call, and how estimate reconciliation behaves across restarts/month rollover. Use persistent application accounting with effective-dated, modality/tier-aware rates and a testable reservation/settlement model. Pydantic AI UsageLimits bound individual runs and cannot enforce a monthly ceiling across tasks and processes. A future cloud relay would need an explicit budget allocation. Current spend from this audit was $0 in provider API calls.

The default `uv_build` name normalization fits `src/ai_assistant`; the editable metadata and project dependency ranges/groups agree with the corresponding lock entry, and installed direct versions match the lock. `.python-version` contains `3.12`, a minor selector, not the research register's claimed patch pin. Ruff targets py312, pytest discovers `tests/`, and mypy checks specified source with Python 3.12 settings. The asyncio fixture-scope deprecation is relevant before async fixture expansion. Review the `fastapi[standard]` optional dependency surface and direct `python-dotenv` (settings already depends on it) when approved. A direct floor could still be justified if intentional. No extra framework, ORM or later-phase dependency is needed. No dependency was added, upgraded or installed.

## D. Actual implementation inventory

| Classification | Evidence |
| --- | --- |
| Implemented | `src/ai_assistant/__init__.py` exposes `__version__ = "0.1.0"`; `tests/unit/test_packaging.py` verifies import and version. Existing editable package import works. |
| Partial baseline | `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore` and `.env.example` supply package/test configuration, dependency metadata, ignore rules and inert settings examples. No application config loader exists. |
| Documentation only | FastAPI and all ten routes, app-level ModelGateway/Pydantic agent and provider selection, Task Manager, Orchestrator, Worker, typed Registry/executor, Policy Engine, path guard, Approval Manager, Verifier, emergency stop, budget and audit. SQLite settings, schema, migrations, repositories and integration are specifications. |
| Missing evidence/code | Runtime files and entry point, endpoint schemas, migration scripts, database repositories, provider contract, integration and security tests. `tests/integration`, `tests/provider`, and `tests/security` contain only `.gitkeep`. Later phases are deferred designs. |

## E. Test results

The sole test and imported package file were read first. They only check package version. Commands ran from the source checkout. Cache writes were disabled or redirected to temporary storage. The existing user database was not opened by sqlite3.

| Requested command | Exit | Actual output |
| --- | ---: | --- |
| `git diff --check` | 0 | No output. |
| `git diff --cached --check` | 0 | No output. |
| `uv --version` | 1 | PowerShell command lookup error below. |
| `uv run python --version` | 1 | Same lookup error. |
| `uv lock --check` | 1 | Same lookup error. |
| `uv sync --locked` | 1 | Same lookup error. No sync occurred. |
| `uv build --out-dir "$env:TEMP\ai-assistant-codex-audit"` | 1 | Same lookup error. No artifact built. |
| `uv run python -c "import ai_assistant; print('Package import successful')"` | 1 | Same lookup error. |
| `uv run pytest` | 1 | Same lookup error. |
| `uv run ruff check .` | 1 | Same lookup error. |
| `uv run mypy src/ai_assistant` | 1 | Same lookup error. |
| `uv tree --depth 1` | 1 | Same lookup error. |

Common output from the ten separately launched PowerShell commands:

```text
uv: The term 'uv' is not recognized as a name of a cmdlet, function, script file, or executable program.
Check the spelling of the name, or if a path was included, verify that the path is correct and try again.
```

Fallbacks used the already installed virtual environment. `-I` isolates Python from PYTHONPATH and `-B` suppresses bytecode writes.

| Fallback | Exit | Actual output |
| --- | ---: | --- |
| `.venv/Scripts/python.exe --version` | 0 | `Python 3.12.16` |
| `.venv/Scripts/python.exe -I -B -c "import ai_assistant, sqlite3; print(ai_assistant.__file__); print('SQLite', sqlite3.sqlite_version)"` | 0 | `D:\AI-Assistant\src\ai_assistant\__init__.py` and `SQLite 3.54.1`. |
| `.venv/Scripts/python.exe -I -B -m pytest -p no:cacheprovider -p pytest_asyncio.plugin` | 0 | `platform win32 -- Python 3.12.16, pytest-9.2.0, pluggy-1.7.0`. `collected 1 item`. `tests\unit\test_packaging.py . [100%]`. `1 passed in 0.04s`. Pytest warned that `asyncio_default_fixture_loop_scope` is unset. |
| `.venv/Scripts/ruff.exe check --no-cache .` | 0 | `All checks passed!` |
| `.venv/Scripts/python.exe -I -B -m mypy --cache-dir NUL src/ai_assistant` | 2 | mypy 2.4.1 internal error. Traceback retry with `--no-incremental --cache-dir=NUL --show-traceback` also exited 2 and identified `FileNotFoundError: [WinError 3] The system cannot find the path specified: 'NUL\\3.12'`. |
| `.venv/Scripts/python.exe -I -B -m mypy --cache-dir $cache src/ai_assistant` (fresh temp directory) | 0 | `Success: no issues found in 1 source file`. |
| Isolated import of `OpenAIChatModel`, `OpenAIResponsesModel`, `GoogleModel`, `TestModel`, `FunctionModel`, `DeferredToolRequests`, `DeferredToolResults`, `UsageLimits` | 0 | `Adapter and offline test symbols import successfully`. |
| Ad hoc `Agent(TestModel()).run_sync('Offline smoke test')` in isolated Python | 1 | No output before interruption. Offline agent execution is NOT VERIFIED. |
| Isolated `sqlite3.connect(':memory:')`, then `PRAGMA journal_mode=WAL` | 0 | `('memory',)`. |
| Installed metadata inspection via `importlib.metadata` | 0 | fastapi 0.165.2, pydantic-ai-slim 2.79.0, pydantic-settings 2.16.4, python-dotenv 1.2.4, httpx 0.29.0, mypy 2.4.1, pytest 9.2.0, pytest-asyncio 1.5.0, Ruff 0.17.6. Settings declares `python-dotenv>=1.2.2`. |

## F. Git integrity

`master` is unborn (no commits), and `git remote -v` returned no output. The first status matched the historical description (34 staged additions, 16 paths with unstaged edits, plus untracked ADR-0005 and source/tests). Before running verification, a second status already showed 40 staged additions with zero unstaged and zero untracked files. The audit issued no Git mutation commands. The later baseline included ADR-0005, the source initializer, and four test-tree entries. An SHA-256 fingerprint of the filtered porcelain status, stage entries and original file contents matched before and after verification: `E4813C66570B024E71EEF02720F9593B4677E5DFB96B35F6FE7C63902ECC7C55`. The report is the sole untracked path at delivery. No existing file, user change, stage entry or dependency was discarded by the audit.

`git check-ignore -v -- .env workspace/ data/assistant.db` confirmed `.gitignore` lines 12, 30 and 19 respectively. Targeted ignored status showed `.env`, `.venv/`, `data/` and `workspace/`. The existing database remained 4096 bytes, with unchanged reported last-write time (2026-12-05 20:21:28 UTC). This was a metadata-only check. No protected contents were opened, and `workspace/demo-project` was not entered or inspected.

## G. Phase 1 readiness

The checked-in roadmap and Phase 1 prompt define capability scope but no canonical P1-01 through P1-08 mapping. None is cleared under the Phase 0 gate. The following is a **proposed** mapping for the owner to reconcile with any existing backlog. Independent design preparation can proceed without enabling runtime actions.

| Proposed item | Prerequisite |
| --- | --- |
| P1-01 Configuration and packaging | Verified approved uv binary, locked environment and artifacts. Owner roots fixed. |
| P1-02 SQLite and repositories | File/memory, durability, migrations, task/approval/reservation storage and recovery contract. |
| P1-03 Task domain and lifecycle | Complete transition table, restart and cancel/stop rules, and idempotency invariants. |
| P1-04 Loopback HTTP API | Auth and fully typed route/error contracts agreed. |
| P1-05 Gateway and offline provider tests | Provider profiles, error/retry ownership, egress rules and billing reservation contract. Live operation held until gated. |
| P1-06 Policy, approval and safe tools | Path and Git isolation design, durable approval/stop ordering and temporary-fixture negative tests. |
| P1-07 Worker, orchestration and verifier | Task claim protocol, one executor gate, safe cancellation and recovery, deterministic verification. |
| P1-08 Acceptance and cost verification | End-to-end mocked, lifecycle, negative-security, budget, timeout and restart checks plus release gate evidence. |

## H. Recommended next action

Open one Phase 0B closeout task. Use the existing owner-approved paths and a known approved uv binary available to PowerShell. Verify the locked environment and distribution artifacts in isolation from protected runtime files. Resolve the findings above in the Phase 0B contracts, get the owner's approval for the numbered Phase 1 backlog and any documented exception, and record evidence against the roadmap gate. Begin with configuration and temporary SQLite fixtures after that gate closes. A later, separately authorized test can use the owner-designated demo repository and any credentials needed for live provider verification.
