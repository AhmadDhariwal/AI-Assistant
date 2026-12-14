# P1-08 unified selector and frozen HW-01 acceptance

Repository `D:\AI-Assistant`, branch `feature/P1`, 2026-12-14.

## Scope and decisions

The owner authorized frozen HW-01 acceptance, a unified Local/Cloud selector and a new
`Start-UnifiedAssistant.ps1` launcher. The referenced Section 2 threshold table was absent.
After clarification, the owner delegated selection of the applicable table. This work uses
Section 6.2 of `p1-08-local-ollama-qualification-2026-12-14.md`.

The table's model-specific limits are frozen in `approved_thresholds()`. Historical threshold
documents remain readable through optional short/long cold TTFT fields and an optional short
warm TTFT field. The old generic limits remain the fallback for historical documents.
The stored UTC midnight `frozen_at` value identifies the dated criteria version. It does not
represent an independently recorded timestamp of the owner's chat approval.

| Criterion | Qwen 1.5B | Qwen 3B |
| --- | ---: | ---: |
| Model load p95 | 8 s | 9 s |
| Short-context cold TTFT p95 | 1.2 s | 1.5 s |
| Long-context cold TTFT p95 | 10 s | 14 s |
| Short-context warm TTFT p95 | 0.30 s | 0.40 s |
| Minimum observed decode speed | 9 tok/s | 6.5 tok/s |
| Observed RAM ceiling | 1800 MiB | 2800 MiB |
| Free RAM headroom | 1024 MiB | 1024 MiB |
| Failure / timeout allowance | 0 / 0 | 0 / 0 |
| English / multilingual accuracy | 1.0 / 1.0 | 1.0 / 1.0 |
| Tool validity floor | 0.95 | 0.95 |

Criteria absent from that table retain the pre-existing draft settings as supplementary checks.
These are generic cold TTFT 12 s and warm TTFT 3.5 s for other workloads, median prompt throughput
15 tok/s, sampled CPU ceiling 92%, and foreground slowdown ceiling 1.35. Retaining these settings
was an implementation decision. They were outside the model-specific table approved by the owner.

## Unified selector acceptance

The new launcher reuses the established live launcher's credential isolation, readiness,
port-conflict handling, pairing and shutdown flow. It invokes `serve --unified-chat`.
`--live-chat`, `--local-ollama` and `--unified-chat` are mutually exclusive runtime choices.

The browser shows Local and Cloud optgroups. Local contains exactly the two existing enrolled
Qwen profiles. Cloud uses the existing two qualified OpenAI/Gemini profiles, subject to credential
availability. A turn requires an explicit selected profile. A removed profile leaves selection
empty across status refreshes and disables Send until another model is chosen.
Initial selection is the first local profile, Qwen 1.5B. This default was chosen for the unified UI.

| Group | Allowed profile key |
| --- | --- |
| Local | `ollama-qwen2.5-1.5b-instruct-q4_K_M` |
| Local | `ollama-qwen2.5-3b-instruct-q4_K_M` |
| Cloud | `openai-gpt-6-luna-standard-2026-12` |
| Cloud | `gemini-3.5-flash-lite-standard-2026-12` |

Cloud dispatch continues through the existing per-turn consent, privacy classification, context
digest, shared durable reservation and settlement path. Local dispatch constructs independently
validated local settings with no cloud keys, no live-provider flags, no proxy/redirect permission
and no fallback permission. The local gateway performs no cloud reservation or usage writes.

The Local → Cloud → Local integration regression verifies same-conversation history, correct
attribution, one settled cloud reservation, one cloud usage row, two local requests, and only the
fixed `fixture-only` authorization value on Ollama requests. Unified-mode regressions also cover
consent binding/expiry/reuse, credential leakage, tool-proposal denial, exhausted budgets,
uncertain holds and zero retry/fallback. Chromium covers grouping, consent visibility, both Qwen
models, history, cancellation, unavailable/recovery behavior, a mocked cloud turn, inert content,
browser storage isolation and profile removal. Both PowerShell hosts exercise the new launcher.

## HW-01 measurement and verdict

**HW-01 final verdict is FAIL for both models.** Both full matrices completed and were
evaluated against the final frozen schema. Neither result qualifies HW-01 acceptance.

| Observed metric | Qwen 1.5B | Qwen 3B |
| --- | ---: | ---: |
| Total workload repetitions | 175 | 175 |
| Model load samples / p95 | 30 / 3.7448 s | 30 / 5.4086 s |
| Short cold TTFT p95 | 1.0375 s | 1.3435 s |
| Long cold TTFT p95 | 7.6416 s | 11.4238 s |
| Short warm TTFT p95 | 0.1558 s | 0.2104 s |
| Minimum decode across completed workloads | 7.2002 tok/s | 5.1732 tok/s |
| Highest sampled process RAM | 1204 MiB | 2150 MiB |
| Calculated free RAM estimate | 2970 MiB | 2344 MiB |
| Maximum sampled system CPU | 100% | 99% |
| Request failures / timeouts | 0 / 0 | 0 / 0 |
| Cancellation probes | 25 | 25 |
| Final model unload | Empty `/api/ps` | Empty `/api/ps` |
| Final score | FAIL | FAIL |

The 1.5B minimum decode rate is below the frozen 9 tok/s floor. The 3B minimum is below
its frozen 6.5 tok/s floor. Both CPU maxima exceed the retained
supplementary 92% ceiling. Request completion counts cannot substitute for the missing
quality, responsiveness and resource evidence described below.

Commands used for collection, with `LOCALAPPDATA` set only in the benchmark process environment
to `C:/Users/Ahmad/AppData/Local` so the installed executable is discoverable outside the app sandbox:

```powershell
.venv/Scripts/python.exe -I -B -m ai_assistant.llm.hw_benchmark --run-acceptance --model qwen2.5:1.5b-instruct-q4_K_M > docs/reports/hw01-1.5b-acceptance-2026-12-14.json
.venv/Scripts/python.exe -I -B -m ai_assistant.llm.hw_benchmark --run-acceptance --model qwen2.5:3b-instruct-q4_K_M > docs/reports/hw01-3b-acceptance-2026-12-14.json
```

The acceptance CLI uses all seven canonical workloads, five cold and twenty warm repetitions
per workload. It verifies the enrolled artifact hash and uses the fixed loopback endpoint with
proxies and redirects disabled. The existing hardened daemon was PID 6592. A second daemon
attempt encountered the occupied port and exited. The existing daemon was retained. The combined collection command returned exit 1, matching
the failed 3B acceptance verdict. The earlier 1.5B CLI returned exit 0 for completed collection
while its JSON recorded FAIL. The final CLI now returns exit 1 for a failed acceptance verdict.

The collector has pre-existing qualification limitations. Its direct-skill timing and foreground
slowdown are supplied constants. CPU and process working-set readings occur after inference,
despite the report's historical 200 ms interval label. Free RAM headroom is calculated from
initial free memory minus observed process RAM. Accuracy/tool validity use heuristic text checks
and do not verify structured tool arguments. Cold unloading does not record fresh runner PID
identity. These values cannot establish all canonical HW-01 postconditions.
Cancellation counts represent client stream closure. Runtime quiescence, peak/commit memory
and process-tree workspace/disk accounting also lack independent measurement in this collector.

The acceptance path explicitly marks that evidence incomplete and the evaluator refuses PASS.
The evaluator also requires all workloads and at least 5/20 repetitions, rejects missing TTFT/load
measurements, applies cold limits independently and evaluates minimum decode throughput.
Offline rescoring retains the collection-time verdict/thresholds and appends final verdict/limits.
No additional inference is needed for rescoring.
The first collection retains its historical `calibration_mode` envelope label. Its nested
`report.run_mode` is `live_offline_ollama` and its full 5/20 counts identify the acceptance run.
The final scoring uses the minimum decode statistic and the separate short warm TTFT limit.
The 1.5B collector had already started when those aggregation corrections were completed, so
its original collection-time verdict is retained alongside the final offline evaluation.

Regression tests ran concurrently with part of hardware collection. The collected latency/CPU
figures therefore include that workload and are insufficient for an isolated performance claim.

## Exact changed files

| File | Change |
| --- | --- |
| `src/ai_assistant/config.py` | Default-disabled unified flag, configuration dependency, explicit loader argument |
| `src/ai_assistant/api/__main__.py` | Unified CLI option and mutual-exclusion/path validation |
| `src/ai_assistant/api/listener.py` | Unified startup through existing durable live storage boundary |
| `src/ai_assistant/api/services.py` | Explicit profile dispatch and credential-free local settings |
| `src/ai_assistant/api/web/chat.js` | Grouped selector, per-profile consent and persistent empty selection on removal |
| `src/ai_assistant/llm/hw_benchmark.py` | Compatible threshold fields, frozen limits, acceptance CLI and fail-closed evaluation |
| `scripts/Start-UnifiedAssistant.ps1` | New opt-in unified launcher |
| `tests/unit/test_hw01_thresholds.py` | Frozen values, historical schema and invalid-limit coverage |
| `tests/integration/test_hw01_benchmark.py` | Independent short/long cold scoring and incomplete-evidence rejection |
| `tests/integration/test_live_browser_chat.py` | Unified option in reusable synthetic settings factory |
| `tests/integration/test_local_ollama_chat.py` | Parameterized real Chromium unified regression |
| `tests/integration/test_unified_chat.py` | Configuration, mixed-provider accounting, cloud security and launcher regressions |
| `docs/reports/hw01-1.5b-acceptance-2026-12-14.json` | Sanitized 1.5B collection and final evaluation |
| `docs/reports/hw01-3b-acceptance-2026-12-14.json` | Sanitized 3B collection and final evaluation |
| `docs/reports/p1-08-unified-hw01-acceptance-2026-12-14.md` | This acceptance report |

## Strict offline validation

The final complete suite used the existing locked environment with these process-only settings.

```powershell
$env:P104_RUN_BROWSER_FIXTURE='1'
$env:P106_REQUIRE_LPAC='1'
$env:P106_REQUIRE_SYMLINKS='1'
$env:UV_OFFLINE='1'
$env:UV_NO_ENV_FILE='1'
$env:PYTHONDONTWRITEBYTECODE='1'
.venv/Scripts/python.exe -I -B -m pytest -q -p no:cacheprovider --tb=short -ra -o asyncio_default_fixture_loop_scope=function
```

| Check | Exact result |
| --- | --- |
| Final full strict offline pytest | 430 passed in 274.07 s, zero failures/skips, exit 0 |
| Final expanded Chromium profile-removal regression | 1 passed, 7 deselected in 14.42 s, exit 0 |
| `ruff check --no-cache src tests` | All checks passed, exit 0 |
| `ruff format --check src tests` | 80 files already formatted, exit 0 |
| `mypy --no-incremental --cache-dir .mypy_cache --show-traceback` | No issues in 55 source files, exit 0 |
| `node --check src/ai_assistant/api/web/chat.js` | Exit 0 |
| `uv --no-cache lock --check --offline --python .venv/Scripts/python.exe` | Resolved 92 packages in 3 ms, exit 0 |
| `git diff --check`, `git diff --cached --check` | Exit 0 each, existing LF/CRLF advisories only |

An earlier full strict run returned 429 passed and one failed in 357.63 s. The new unified
Chromium fixture lacked its trusted database root. That fixture was corrected. A focused run
then exposed a test sequencing race, which was corrected by waiting for turn completion before
submitting the follow-up. The final suite and expanded Chromium regression above passed.

Dependencies were unchanged. No dependency installation, live cloud request or cloud charge was
part of implementation or testing. Provider tests used mock transports and synthetic credentials.

## Git and protected-data integrity

Opening HEAD was `8d53bd1e3349b03e2afa04c5c317179db6cb2f4b`; opening branch was `feature/P1` and
the working tree was clean. Opening index SHA-256 was
`175030ED4834832E20DE62616722242712C9708103741A3C7A726E9A3EB882BD`.

HEAD, branch and index SHA-256 still match the opening values. The staged diff is empty.
All implementation changes remain unstaged. No commit, push, reset or index mutation occurred.

| Protected file | Matching opening/current SHA-256 |
| --- | --- |
| `uv.lock` | `3189799CD5274374F3585008D8E7088D6E5A225015298C8DB024F08D36571AD7` |
| `scripts/Start-OllamaAssistant.ps1` | `8F65EF920FBE3BA0D8906757D4543D4829CA1ACCCE17C8226F0A18DE8647324B` |
| `scripts/Start-LiveAssistant.ps1` | `7D1FFF179F56D8782A0147AEA8194EEC50A593088EB53C17EE832C199B141052` |

The `.env` fingerprint also matches. Database file lengths match the opening metadata,
229376 bytes for `assistant.db`, 32768 for `assistant.db-shm`, 889952 for `assistant.db-wal`,
and zero for `assistant.db.lock`. These length checks do not establish byte identity.

The protected database was active and locked during the opening fingerprint attempt, so a
byte-for-byte baseline comparison of `data/assistant.db*` is unavailable. Implementation and
tests did not open the application database for writing. Tests used disposable databases.
Protected workspace content was not used as benchmark input. Defaults for desktop actions,
browser automation, provider enablement, local inference and fallback remain disabled.

## Billing and final acceptance

Billing reconciliation remains **NOT VERIFIED**, pending authoritative OpenAI and Google exports.
No Phase 2 work was performed.

Unified selector and offline regression acceptance passed. HW-01 acceptance failed for both
models on the frozen decode floor and the retained supplementary CPU check. Required measurement
evidence is also incomplete. The implementation remains opt-in with security defaults disabled.
These results do not authorize further phase work.
