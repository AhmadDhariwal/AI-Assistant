# Phase 3 DeepSeek verification and delivery record

Current follow-up: [P3-01A/P3-01B consolidated acceptance](P3_01A_01B_ACCEPTANCE.md).
- **P3-01A (DeepSeek live qualification): PASS (ledger settled).** Fixed the
  `verified_at` local-date-to-UTC defect in `src/ai_assistant/llm/profiles.py`
  (`2026-12-19T21:38:00Z`) and added `test_deepseek_pricing_verified_at_utc_gate`
  (`50 passed in 10.76s`; Ruff/format/mypy clean). Upgraded `data/assistant.db` to v3
  after verified backup (`pre-migration-0003-2026-12-20.sqlite`) and trial migration.
  LIVE-01/02/03 passed in `6.287s` (`4/4 SETTLED`, `437` micro-USD, `0` holds,
  approval `c097ce94-60e4-405d-a0b7-7ef61c51da6c` consumed). Provider invoice
  reconciliation remains open.
- **P3-01B (Runtime and launcher acceptance): PASS.** Port 8000 idle instance shut
  down gracefully; PowerShell 5 & 7 launcher tests **2/2 passed in 15.33s**; offline
  and zero-spend cloud UI smoke passed.
- **P3-01C: NOT STARTED.** All 27 staged engineering blobs in the Git index remain
  untouched; working-tree updates are limited to `profiles.py`,
  `test_deepseek_provider.py`, and Phase 3/roadmap docs.

Date: 2026-12-20. Scope: engineering/offline fixtures only.
Final bounded offline regression: **857 passed, 1 skipped, 2 deselected in 246.13s**
(4m06s), exit 0. The two fixed-port cases remain environment-blocked; the five
real desktop mutation tests were intentionally outside the offline scope.

## Baseline

`feature/P2`: initially `dc65c973b3f129c4848dafdea1ff3e67b056a960` with
20 staged Phase 2 files and no unstaged changes. An external commit advanced HEAD
to `4ab19ae9b69ce4d1203d4cacd28592c56a372e01`. The 19 engineering Git blobs
match every SHA-256 in the frozen disposition inventory; the twentieth file is the
disposition itself. Original pre-commit working-byte hashes were not captured.
See [BASELINE_SYNC.json](BASELINE_SYNC.json). No commit/index mutation by this agent.

All frozen Phase 2 paths remain unchanged against that commit except the necessary
provider-neutral cloud additions to `llm/gateway.py`; its Direct qualification and
denial logic are unchanged. No qualification evidence, thresholds, native sources,
protected policy, devices or production flags were changed.

## Commands and results

- `python -m pytest -q tests/integration/test_deepseek_provider.py --tb=short -o asyncio_default_fixture_loop_scope=function`: **41 passed in 10.18s**.
- After the complete run exposed two integration assumptions, the focused failed-case follow-up produced **2 passed, 2 skipped in 5.73s**: restored existing provider ordering and updated the registry-size assertion; launcher cases skipped without their opt-in flag, and are explicitly blocked in the final matrix below.
- `python -m pytest -q tests/integration/test_sqlite_storage.py tests/integration/test_model_gateway.py --tb=short --maxfail=2 -o asyncio_default_fixture_loop_scope=function`: **46 passed in 16.19s**.
- Existing `test_trusted_dotenv_rejects_unsafe_paths_acls_links_and_ci`: sandbox run could not create its disposable NTFS junction (`WinError 5`); unchanged test outside sandbox **1 passed in 2.44s**.
- `.venv\Scripts\ruff.exe check src tests --output-format concise`: **All checks passed**.
- `.venv\Scripts\ruff.exe format --check src tests`: **136 files already formatted**.
- `.venv\Scripts\mypy.exe`: **Success, 89 source files**. Final combined Ruff/format/mypy batch took **6.77s** tool wall time.
- `node --check src/ai_assistant/api/web/chat.js`: **exit 0**.
- `node --test tests/unit/voice_browser.test.cjs`: **11 passed**, **580.91ms** in the final static batch.
- PowerShell `Language.Parser.ParseFile` for both changed launchers: **no syntax errors**.
- `uv lock --check --offline --cache-dir D:\AI-Assistant\artifacts\phase3-uv-cache`: **93 packages resolved in 2ms**, exit 0. Initial default uv cache was sandbox-write denied; the workspace cache succeeds. No dependency/lock changes.
- `git diff --check`: **exit 0**; Git reports its existing LF-to-CRLF normalization notices.

Static checks were not individually timed except as stated. Development failures
identified and corrected the migration's SQLite temporary-catalog authorization,
DeepSeek cache-counter normalization, and test expectations for error SSE/streamed
tool rejection. No failure was relabeled as production or live acceptance.

Complete offline regression command (outside the sandbox for temporary NTFS and
loopback browser fixtures):

```powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
.\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py -o asyncio_default_fixture_loop_scope=function --tb=short --durations=10
```

The five real authenticated desktop mutation tests are intentionally outside this
offline suite. They require their own visible native fixture scope. The opt-in paid
suite `tests/provider/live_qualification_suite.py` is not collected by this command.
No formal Direct hardware qualification or consumed LIVE-03 scope is repeated.

That complete attempt produced **855 passed, 4 failed, 1 skipped in 254.89s**.
Two source/test assumptions were corrected: DeepSeek must be appended after existing
chat providers to preserve legacy selection, and the reviewed registry now contains
six profiles. The other two failures were the PowerShell 5/7 production-launcher
fixtures, unable to bind fixed port 8000 (`WinError 10048`). A read-only OS check
confirmed an existing listener. No process was stopped and no test port or production
launcher contract was changed. The final regression therefore deselects that exact
two-case test while retaining every other offline test:

```powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
.\.venv\Scripts\python.exe -m pytest -q tests --ignore=tests/integration/test_authenticated_fixture.py --deselect=tests/integration/test_local_launcher.py::test_real_local_launcher_pairs_and_stops_with_redirected_stdin -o asyncio_default_fixture_loop_scope=function --tb=short --durations=10
```

Final result: **857 passed, 1 skipped, 2 deselected in 246.13s**, exit 0. No current
failure remains in the executed offline scope. The skipped case is the existing
System Git provisioning limitation. This is not a claim that the two deselected
production-launcher cases passed. Of the passing tests, 41 are the new deterministic
DeepSeek cases; no internet provider transport was used.

## Security and budget findings

Verified with injected HTTP: DeepSeek configuration/secret exclusion; invalid-key,
CI, local-runtime and device-fixture denial; offline local loaders ignoring ambient
cloud credentials; successful chat, structured output and validated tool proposal
continuations; streamed text and usage; cancellation cleanup with uncertain hold;
input/output limits; malformed replies; auth/rate/network/timeout failures; absent
usage; invalid proposals; request/spend admission and durable settlement. Browser
consent is required and identifies DeepSeek; unsolicited tools never execute.

The synthetic four-send smoke exercises the actual live-admission code with an
injected mock transport, not an internet API. All four fit the proposed profile,
settle in a disposable durable ledger and leave no holds. Streaming auth/rate/
network/malformed/unknown-tool errors retain uncertain reservations without retry
or fallback. Actual cloud response/usage compatibility and invoices remain open.

The proposed real profile caps 4 sends, 0 retries, 2,048 input and 512 output tokens,
90 seconds total and USD 0.01. Conservative peak reservations total at most USD
0.004916. Shared USD 27 operational/3 protected monthly controls remain mandatory.
No paid requests were dispatched and no owner API key was accessed or modified.

## Exact changed files

Configuration and phase scope:

- `.env.example`
- `docs/08_ROADMAP_AND_GATES.md`
- `docs/adr/0010-phase3-deepseek-provider.md`
- `docs/phase-3/BASELINE_SYNC.json`
- `docs/phase-3/DEEPSEEK_HANDOFF.md`
- `docs/phase-3/VERIFICATION.md`

Runtime and UI:

- `scripts/Start-LiveAssistant.ps1`
- `scripts/Start-UnifiedAssistant.ps1`
- `src/ai_assistant/api/app.py`
- `src/ai_assistant/api/schemas.py`
- `src/ai_assistant/api/services.py`
- `src/ai_assistant/api/web/chat.js`
- `src/ai_assistant/config.py`
- `src/ai_assistant/llm/adapters.py`
- `src/ai_assistant/llm/contracts.py`
- `src/ai_assistant/llm/gateway.py`
- `src/ai_assistant/llm/live_harness.py`
- `src/ai_assistant/llm/profiles.py`
- `src/ai_assistant/llm/reconciliation.py`
- `src/ai_assistant/llm/routing.py`
- `src/ai_assistant/storage/ledger.py`
- `src/ai_assistant/storage/migrations.py`
- `src/ai_assistant/storage/migrations/0003_deepseek_rates.sql`

Tests:

- `tests/integration/test_deepseek_provider.py`
- `tests/integration/test_sqlite_storage.py`
- `tests/provider/test_live_provider_integration.py`
- `tests/unit/voice_browser.test.cjs`

No new dependencies: reuse the locked Pydantic AI DeepSeek provider/OpenAI SDK,
HTTPX transport and existing SQLite budget machinery. `pyproject.toml` and `uv.lock`
are unchanged. Launchers only gain provider guidance; their secure launch behavior
already supports the new setting through the existing trusted-file reader.

## Limitations and next step

Read [delivery and secure setup](DEEPSEEK_HANDOFF.md) for exact launch commands,
credential-file setup, conditional live-smoke command and the next work package.
No separate external master handover/private sync artifacts were supplied; the
portable repository and frozen disposition inventory are reconciled. DeepSeek
live smoke requires fresh approval; account availability, real billing, full cloud
acceptance, independent voice and production Direct remain open/blocked as before.
Simultaneous credential-isolated local/cloud operation remains a separate ADR.
The two fixed-port launcher cases require port 8000 to be freed by its owner and
their own focused rerun; their earlier success is not inferred from other tests.
No commit, push, merge, deployment, enrollment or protected credential change.

Final review: 27 changed paths, all unstaged; HEAD remains the externally created
`4ab19ae9b69ce4d1203d4cacd28592c56a372e01`. Dependency files are unchanged.
