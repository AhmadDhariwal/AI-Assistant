# Phase 3 — DeepSeek and hybrid intelligence stabilization

## P3-03B offline successor (paused at live qualification checkpoint)

Tavily Search API (Researcher Free Tier) adapter (`TavilySearchAdapter`), full-stack
`TAVILY_API_KEY` protection, durable single-use `LiveResearchAuthorization` /
`AdmittedLiveResearchLease` (append-only `audit_events`, zero schema migration, zero
monetary spend), narrow lease-gated static HTTPS admission (default
`RETRIEVAL_EXTERNAL_DISABLED` preserved), and 8-step `ResearchOrchestrator` passed
offline verification: **79/79** focused tests (`9.12s`), Ruff/format/mypy/lock clean,
consolidated offline regression **996 passed, 1 skipped, 2 failed** (solely external
port-8000 listener PID `40180`). Zero new dependencies, zero DB migrations, zero paid
calls, zero live requests; Chromium remains fixture-only. All 14 staged P3-03A index
entries remain preserved. See
[P3-03B offline acceptance](P3_03B_OFFLINE_ACCEPTANCE.md). Paused awaiting local
`TAVILY_API_KEY` setup and explicit owner confirmation for bounded live qualification.

## P3-03A successor

Owner-approved [ADR-0012](../adr/0012-phase3-public-search-and-readonly-browser-boundary.md)
public search contracts (`SearchAdapter`, `MockSearchAdapter`,
`DisabledPublicSearchAdapter`), pinned-IP `GuardedHttpFetcher` /
`HttpReadOnlyBrowserAdapter`, structurally isolated `FixtureLoopbackPolicy`, fixture-only
`IsolatedChromiumReadOnlyAdapter` (anonymous OS pipes, `WindowsJob`, dead-proxy +
brokered fetch + strict CSP mitigating Chrome 159 `ws://` bypass), and P3-02 retrieval
integration (`verify_reply_citations()`) are **PASS** for offline verification: **69/69**
focused tests (`8.11s`), Ruff/format/mypy/lock clean, consolidated offline regression
**988 passed, 1 skipped in 272.88s**. Zero new dependencies, zero DB migrations, zero
paid spend, and zero real external network dispatch. Playwright remains deferred. All
12 staged P3-02 index entries remain preserved. See
[P3-03A acceptance](P3_03A_ACCEPTANCE.md). P3-03B has not begun.

## P3-02 successor

P3-02 offline retrieval (`src/ai_assistant/retrieval/`), source trust hierarchy,
layered prompt-injection defenses, `WindowsPathGuard` workspace text retrieval,
deterministic lexical search, `RETRIEVE-03` disabled-external gate, and
`RetrievalOrchestrator` integration are **PASS** for offline verification:
**34/34** focused tests (`4.58s`), static/mypy/lock checks clean, consolidated offline
regression **953 passed, 1 skipped in 295.84s**. Zero new dependencies, zero DB
migrations, zero paid spend, and zero external adapters enabled. All 33 staged P3-01C
index entries remain preserved. See
[P3-02 architecture & threat model](P3_02_RETRIEVAL_ARCHITECTURE_AND_THREAT_MODEL.md)
and [P3-02 acceptance](P3_02_ACCEPTANCE.md). P3-03 has not begun.

## P3-01C successor

The owner accepted ADR-0011 Alternative A from clean HEAD `19d9376`. The new
explicit hybrid coordination profile, shared inference/stop gate, all-credential
protection, router integration, independent discovery and explicit context selection
are documented in [P3-01C acceptance](P3_01C_ACCEPTANCE.md) and
[ADR-0011](../adr/0011-hardened-central-hybrid.md). This supersedes older statements
that P3-01C is unapproved or unstarted. P3-01A/P3-01B acceptance and all consumed live
scopes remain historical evidence. No new paid requests or P3-02 implementation are
authorized by P3-01C. Commissioning failures are not promoted by offline tests.
Final P3-01C engineering verification: 919 passed, 1 skipped in 369.48s; 13 JavaScript
tests and Ruff/format/mypy/lock checks passed. P3-02 has not begun.

## Current acceptance disposition (P3-01A & P3-01B)

- **P3-01A — DeepSeek live qualification: PASS (application ledger settled).**
  The `UNKNOWN_PRICING` preflight block was traced to a local-date-to-UTC conversion bug
  (`verified_at=2026-12-20T00:00:00Z` instead of `2026-12-19T21:38:00Z`). After fixing
  `src/ai_assistant/llm/profiles.py`, adding a regression test, backing up
  `data/assistant.db`, upgrading schema v2 → v3 (`0003_deepseek_rates.sql`), and
  auditably replacing the unreferenced rate row (audit sequence `163`), the single
  authorized four-request run (`c097ce94-60e4-405d-a0b7-7ef61c51da6c`, now consumed)
  passed **LIVE-01, LIVE-02 (2 req, 128 cached tokens) and LIVE-03** in `6.287s`.
  All 4 requests settled (`437` micro-USD peak conservative, `0` holds, `0` reasoning
  tokens, `965` micro-USD `2026-12` total). Independent provider invoice reconciliation
  remains open.
- **P3-01B — Runtime and launcher acceptance: PASS.**
  Idle port 8000 instance (PID `29372`) shut down gracefully; PowerShell 5 and 7
  production launcher tests **2/2 PASSED** (`15.33s`); offline UI smoke and zero-spend
  cloud UI smoke (DeepSeek/OpenAI/Gemini selector, consent binding, auth denial, clean
  shutdown) passed.
- **P3-01C — Hybrid process and credential-boundary architecture: NOT STARTED.**
  Ready for separate architectural review. See
  [P3-01A/P3-01B consolidated acceptance](P3_01A_01B_ACCEPTANCE.md). Historical
  proposals below are preserved for audit traceability.

## Verified baseline and reconciliation

Initial checkout: `feature/P2`, HEAD `dc65c973b3f129c4848dafdea1ff3e67b056a960`,
20 staged files, no unstaged/untracked files. All 19 engineering hashes in the
final Phase 2 disposition match the committed portable engineering bytes; the
twentieth file was that disposition. [Baseline manifest](BASELINE_SYNC.json) records
the verified portable hashes and sizes without private evidence. During inspection an external commit
`4ab19ae9b69ce4d1203d4cacd28592c56a372e01` (`Fix the phase2`) advanced HEAD.
The commit contains all 20 Phase 2 files; all 19 engineering blobs match the embedded
frozen inventory. The external commit occurred before the byte snapshot, so original
working-byte hashes were not captured. This agent did not
commit or change the index. Phase 3 edits remain unstaged on `feature/P2`.

The repository's final disposition and embedded synchronization inventory are the
available handover authority. No separate master-project handover or owner-held
`frozen-19.json`/patch was supplied or located among portable repository files;
external private evidence has not been inspected. Older roadmap/acceptance text is
historical. The new roadmap entry records the owner's present narrow Phase 3 scope.

Preserved: frozen Phase 2 code, failed formal Direct evidence and production denial,
original thresholds, qualification contracts, native enforcement, independent voice
gates, and the consumed OpenAI/Gemini LIVE-03 authorization. No formal hardware
qualification, protected commissioning, paid request, audio-device access or fixture
desktop mutation is authorized by this delivery.

## Architecture and configuration

See [ADR-0010](../adr/0010-phase3-deepseek-provider.md). `deepseek` uses existing
Pydantic AI/OpenAI SDK infrastructure and the pinned `https://api.deepseek.com`
endpoint. `deepseek-flash-nonthinking-2026-12` is the initial reviewed profile.
Thinking is disabled in the payload and checked before dispatch; the supported
output cap is sent as `max_tokens`, including streaming. Tool proposals remain
typed, validated data. Browser conversation has no executable tools.

`DEEPSEEK_API_KEY` is a redacted optional setting. Endpoint, model and thinking are
reviewed profile decisions, not arbitrary dotenv overrides. Existing settings are
used for provider/model validation, live harness, live chat, local inference and
no-fallback controls. `.env.example` documents the supported fields. The separate
future Pro configuration is not registered for dispatch or UI selection.

Provider-specific one-use consent binds the model, conversation revision, content
and destination. The UI names DeepSeek as recipient and advertises 2,048 input/512
output tokens. Wire admission includes framing and conservative bytes-to-tokens;
oversized messages/history fail closed. No history truncation or limit increase is
performed to force admission. Shared durable budget accounting reserves before
send, settles usable usage, and retains uncertain charges on interruptions/errors.
DeepSeek native cache counts are normalized and checked; peak-price estimates are
conservative at off-peak times. Billing-export reconciliation accepts DeepSeek
using the existing sanitized generic format; actual account export compatibility
and invoice totals remain unverified.

The new SQLite 0003 migration preserves old migration checksums and rebuilds only
the rate-provider CHECK. Existing IDs and foreign-key references are checked and
preserved. Tests use disposable databases; no owner database was opened/migrated.
Take an approved backup before a future real launch upgrades the durable database.

No dependencies or lockfile changes. Cloud/local mutual exclusion, default-deny
capability flags and disabled automatic fallback remain. Local loaders ignore
ambient DeepSeek credentials; launchers clear child environments and offline mode
does not load dotenv. Safe simultaneous local/cloud runtime operation needs the
separate proposed process-boundary ADR described in ADR-0010.

## Secure owner credential setup — not executed

Never send the API key in chat, command arguments, screenshots or diagnostic output.
Use a trusted local editor in a session without screen recording or transcription.
For a **new** ignored credential directory/file only, the owner can run:

```powershell
Set-Location D:\AI-Assistant
New-Item -ItemType Directory -Path .\credentials -ErrorAction Stop
$ownerSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
icacls .\credentials /inheritance:r /grant:r "*$($ownerSid):(OI)(CI)F"
Copy-Item -LiteralPath .\.env.example -Destination .\credentials\deepseek.env
notepad .\credentials\deepseek.env
```

If the directory/file already exists, preserve it and use the established protected
configuration procedure; do not overwrite existing credentials or blindly replace
its ACLs. In the editor fill `DEEPSEEK_API_KEY`, leave other provider keys blank if
unneeded, and keep all capability/fallback flags false. Do not print the file.
The reader validates canonical local paths, reparse points, owner/privileged-only
ACLs on the file and immediate directory, bounded size and known configuration keys.
The file stays ignored by Git. No persistent machine/user environment variable is
needed. The trusted file reader loads the key into the application-owned live process;
`SecretStr` protects representation/serialization, not arbitrary process inspection.

For a later owner-approved browser session, set **only** `ENABLE_LIVE_CHAT=true`
in that file, retaining `ENABLE_LIVE_PROVIDERS=false`, blank default provider/model
and empty `CLOUD_TEST_PROFILE`. The launcher supplies an ephemeral owner token.
For a later smoke run, keep **both live flags false** in the file; the explicit
harness supplies the reviewed bounded qualification profile. Do not run both modes
at once. Clear the clipboard after key entry and do not include keys in logs/exports.

## Launch commands

Offline mock assistant, available now:

```powershell
Set-Location D:\AI-Assistant
.\scripts\Start-LocalAssistant.ps1
```

Cloud browser UI, conditional on the configuration and independent approval above:

```powershell
.\scripts\Start-LiveAssistant.ps1 -EnvFile D:\AI-Assistant\credentials\deepseek.env
```

Select DeepSeek in the UI and explicitly consent to each turn. Starting the launcher
does not grant consent. Existing OpenAI/Gemini profiles remain available when their
keys are independently configured. The unified launcher uses the same file and
per-turn controls; production Direct remains blocked. Existing controlled Direct
evaluation only, if separately desired, uses:

```powershell
.\scripts\Start-UnifiedAssistant.ps1 -Offline -WorkerPath '<reviewed absolute DirectWorker.exe path>'
```

## Proposed DeepSeek live smoke — NOT AUTHORIZED / NOT RUN

Exact profile `deepseek-flash-nonthinking-2026-12`, pinned official endpoint, synthetic
public data only. Maximum four sends total: LIVE-01 structured planning (one),
LIVE-02 synthetic tool proposal and application-supplied fixture result (two),
LIVE-03 short synthetic conversation (one). No real tools, external communications,
fallback or retries. Per request: input <=2,048 including framing; output <=512.
Whole-run deadline <=90 seconds, expenditure <=10,000 micro-USD ($0.01). Current
conservative peak reservation is 1,229 micro-USD per request, at most 4,916 for four.
Stop at the first failed case or uncertain charge. Actual invoice reconciliation
remains separate. Fresh approval must cover this exact scope and an approval UUID.

Only after fresh explicit approval and a fresh rate/account/budget review:

```powershell
.\.venv\Scripts\python.exe -m ai_assistant.llm.live_harness --execute --profile deepseek-flash-nonthinking-2026-12 --env-file D:\AI-Assistant\credentials\deepseek.env --project-root D:\AI-Assistant --database-url sqlite:///./data/assistant.db --approval-ref '<fresh-approved-UUID>' --confirm-live-spend --cases LIVE-01,LIVE-02,LIVE-03 --max-requests 4 --input-tokens 2048 --output-tokens 512 --deadline-seconds 90 --spend-cap-micro-usd 10000
```

Use the existing assistant ledger, not the harness's default separate database.
The reviewed profile fixes retries at zero. The CLI and gateway reject expanded
DeepSeek bounds. Do not reuse earlier LIVE-03 approval or run the legacy six-case
live pytest suite under this proposed scope. Read-only profile listing is safe:

```powershell
.\.venv\Scripts\python.exe -m ai_assistant.llm.live_harness --list-profiles
```

## Verification, blockers and next package

Exact final results and changed paths are recorded in [verification report](VERIFICATION.md).
Offline fixtures establish application contracts, not account availability, live
compatibility, production acceptance or provider invoice accuracy. Fresh DeepSeek
approval/key setup, live smoke and billing reconciliation remain open. Direct,
voice, desktop and protected commissioning gates are unchanged.

Next proposed Phase 3 package: settle the local/cloud process and credential boundary
ADR, then implement offline coordination/consent/cancellation fixtures. Independent
retrieval trust-label and prompt-injection contracts can proceed under their own
scope; no authenticated browser or specialist CLI enablement is implied.

## P3-03B-UI, Scope A & Scope B Update (2026-12-21)

- Browser UI now integrates normal chat, approved workspace retrieval, Tavily free-tier public research (pre-dispatch preview, live `/usage` eligibility gate, single-use authorization, safe `https://` citations), numeric budget monitoring, and durable Emergency Stop + explicit Reset Stop.
- See [P3_03B_UI_ACCEPTANCE.md](P3_03B_UI_ACCEPTANCE.md) for Scope B telemetry, sanitized screenshot links, exact launch commands, and Scope A results (`2/2` Tavily searches, `3/3` HTTPS requests, `$0.00` spend, `2` real-world defects fixed and regression tested).
- Optional **Scope C** (`deepseek-flash-nonthinking-2026-12`, max `2` requests, `$0.005` cap) remains **NOT authorized / NOT executed**. Historical DeepSeek live qualification evidence above is preserved unchanged.
