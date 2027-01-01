# Roadmap and phase gates

P3-04D adds atomic execution ownership and durable coding history. P3-05 adds bounded,
user-driven workflow previews, local inspection and independently approved specialist
handoffs. Offline acceptance and remaining live gates are recorded in
[the P3-04D report](phase-3/P3_04D_ACCEPTANCE.md) and
[the P3-05 report](phase-3/P3_05_ACCEPTANCE.md). A read-only check on 2026-12-23 found the
owner database at current schema v5, so no migration is pending.

P3-05E connects planning, research, synthesis and coding into one reviewed workflow.
Offline acceptance ran on the **company laptop** (schema v5, 13 skipped Codex tests — see
[P3_05E_ACCEPTANCE.md](phase-3/P3_05E_ACCEPTANCE.md)). Bounded live qualification of Items A & B
subsequently ran on the **commissioned personal laptop** (`D:\AI-Assistant`, `feature/P2` @
`3d2db13`, Angular Studio v3.1, `data/assistant.db` upgraded cleanly v3 → v5 with verified backup):
Item B **PASS** (`$0.000217`, `1` Tavily free credit), Item A **PARTIAL** (strict contract
rejection verified live, `$0.000528`, prompt clarified offline awaiting 1 fresh accepted-plan
verification), and Item C **EXCLUDED**. See [P3_05E_LIVE_ACCEPTANCE.md](phase-3/P3_05E_LIVE_ACCEPTANCE.md).
P3-06 offline engineering is **COMPLETE** on the company laptop (`$0.00` live spend;
`12.55% → 0.22%` idle CPU no-browser / `11.96% → 0.27%` with Chromium; `28.14 → 0.00`
SQLite reads/s; planning prompt + PEP 695 extraction/ranking + toast layout + `ap-doctor`
unset `HYBRID_PROFILE` + consolidated offline regression complete). A final code review then
corrected research extraction, prompt, worker-lock and toast defects; the final regression is
`1,201 passed, 18 skipped, 0 failed`. See
[P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md). A subsequent **company-laptop
live qualification on `66938d5`** (`2026-12-24`, `$0.000635` spend, `1` Tavily free credit)
recorded **Item A `PASS`**, **Item B `FAIL` (quality — duplicate `/pep-0695` + `/695` snippets
filled wire guard; honest zero-hallucination refusal)**, and **Item C `BLOCKED` on this host**
(overall **`INCOMPLETE`**; see Section 10 of
[P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md)). Final Phase 3 acceptance awaits **remediation and fresh live passes of Items B and C**. On `2026-12-24/25`, the commissioned personal laptop (`DESKTOP-3COFRHD`, `D:\AI-Assistant`, `feature/P2 @ e21a853`) fixed the stale `test_codex_p304b.py:1302` assertion (`1,327/1/1` → **`1,328 passed, 0 failed, 1 skipped`**), confirmed `0.396%` idle CPU / `0.0333` SQLite reads/s, and ran live Items B & C once each (`$0.001076` + `1` Tavily free credit): **Item B `FAIL`** (prose outscored syntax code blocks; `422 INPUT_LIMIT` on 2 sources) and **Item C `FAIL`** (safe limit enforcement: Codex needed a 4th request, denied by broker, `$0.000860`, original workspace unchanged). See Section 12 of [P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md) and [P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md](phase-3/P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md). **P3-06D (`2026-12-25`, offline, uncommitted)** then corrected the causes of both failures: research now selects a statement of the syntax plus an example, and Codex receives the approved files' contents. Full suite: `1,391 passed, 1 failed, 7 skipped`; the failure is an intermittent toast test that also fails on `e21a853`. Both live items stay **FAILED** until each has a fresh live run. See Section 13 of [P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md). **Stage 2 gate (`2026-12-25`, offline, on top of `8508ab9`):** the toast failure was a test defect and is fixed, the real PEP page is now the test fixture, and token counting never downloads. Full suite: **`1,413 passed, 0 failed, 1 skipped`**. See Section 14. **Final closure (`2026-12-25`, `feature/P2 @ 5f187e7e5e57d7bfe668d2f3502996dc23b0c100`):** **`PHASE 3 ACCEPTED`**. Item A **PASS** (company laptop `66938d5`, planning code unchanged), Item B **PASS** (personal laptop `158786c`, `241` µUSD + `1` Tavily free credit, research/synthesis code unchanged), Item C **PASS** (personal laptop `5f187e7` after fixing the Windows piped-stdin verification deadlock, `735` µUSD, real LPAC + WFP `65532`, `unittest` exit `0`, intentional owner-authorized patch apply + live rollback + bit-for-bit original SHA-256 restore + restart persistence), offline gate **`1,419 passed, 0 failed, 1 skipped`** (`775.23 s`), Path B conservative settlement of `f55a6cde` (`3,397` µUSD max, `0` holds). **Phase 3 is closed; Phase 4 is the next eligible implementation phase (NOT started).** See Section 15 of [P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md).

## Consolidated Current Status (2026-12-25)

> Current personal-laptop snapshot (`2026-12-25T17:10:19Z`, `DESKTOP-3COFRHD`, `D:\AI-Assistant`, `feature/P2 @ 5f187e7e5e57d7bfe668d2f3502996dc23b0c100`, Angular **Studio v3.1**, `data/assistant.db` schema **`v5`** [`integrity=ok`, `fk=0`], **`36` `SETTLED`** reservations totaling **`10,107` µUSD / `$0.010107`** = **`6,710` µUSD measured** across `35` provider-matched reservations + **`3,397` µUSD owner-approved conservative max** [`f55a6cde`, tokens unknown], **`0`** open holds, **`$26.989893`** / `$27.00` operational balance, protected reserve **`$3.00`** untouched, permanent owner vault **`28,672` B** [`integrity=ok`], port `49871` free, port `8000` listening on owner's restarted `ap-clp` `PID 12160`). **Phase 3 ACCEPTED & closed; Phase 4 not started.** Company-laptop runs use a separate database/uncommissioned host; host-specific commissioning cannot be copied across machines. Chronological sections below are preserved verbatim as historical records.

| Work Package / Capability | Current Status | Notes & Evidence |
| --- | --- | --- |
| Phase 0B / Phase 1 core local assistant | **PASS** | Authenticated loopback, persistence, task/step/approval engine, durable Emergency Stop, `$27/$3` ledger |
| Phase 2 offline/engineering baseline | **PASS (hardware/prod gates unchanged)** | Direct production denied, Ollama LPAC commissioning & physical voice `VOICE-02` remain open |
| P3-01A — DeepSeek LIVE-01/02/03 qualification | **PASS — Real verified** | 4-request scope consumed (`437` µUSD settled); provider invoice reconciliation open |
| P3-01B — Runtime & launcher acceptance | **PASS** | Graceful shutdown, PS 5.1 & PS 7 launchers verified |
| P3-01C — Hardened central hybrid (ADR-0011) | **PASS — Offline verified** | Shared inference admission, credential containment, LPAC synthetic probes |
| P3-02 — Offline retrieval & prompt-injection defense | **PASS — Offline verified** | `WindowsPathGuard`, lexical search, injection defense |
| P3-03A — Public search, pinned-IP HTTP & fixture Chromium | **PASS — Offline verified** | ADR-0012; Chromium strictly fixture-only |
| P3-03B — Tavily free-tier research & UI | **PASS — Real verified** | Live `/usage`, PEP 695 citations (`$0.00`, free credits), single-use authorization |
| Scope C — DeepSeek Flash 2-turn browser UI demo | **PASS — Real verified** | `8.875s`, `395` µUSD settled, persisted across restart ([FINAL_PRACTICAL_APPLICATION_ACCEPTANCE.md](phase-3/FINAL_PRACTICAL_APPLICATION_ACCEPTANCE.md)) |
| Grounded research-to-model synthesis | **PASS — Real verified** | Tavily → verified PEP 695 excerpts → DeepSeek Flash (`210` µUSD, exact citations, 0 hallucination; [P3_03B_GROUNDED_SYNTHESIS_ACCEPTANCE.md](phase-3/P3_03B_GROUNDED_SYNTHESIS_ACCEPTANCE.md)) |
| Track B — Portable installation & hardware provisioning | **PASS** | Dynamic paths, `hardware.py`, `provisioning.py`, `Setup-AIAssistant.ps1` (PS 5.1 & PS 7) |
| P3-04A — Provider-neutral coding-agent boundary (ADR-0013) | **PASS — Offline verified** | `src/ai_assistant/coding/`, `coding_workspace`, mock-only adapter |
| P3-04B (initial offline baseline) | **SUPERSEDED BY P3-04B PASS BELOW** | Initial zero-cap LPAC probes, `CodexApiBroker` & adapter; subsequently commissioned & live-qualified below |
| P3-UI-01 — Parallel Angular 21 workstation frontend | **PASS — Offline verified** | Standalone zoneless Angular 21, Stitch design, strict CSP ([P3_UI_01_ACCEPTANCE.md](frontend/P3_UI_01_ACCEPTANCE.md)) |
| **P3-UI-02 — Angular Studio v2 integration & final offline verification** | **PASS — Offline Ready** | `UI_FRONTEND=legacy\|angular`, `Setup-AIAssistant.ps1 -Capabilities core,frontend`, 5 new API routes, CSP-pure `UiDialogService`, Ollama fixture race fixed, **`1,047 passed, 1 skipped, 0 failed`** (`341.01s`), both launchers verified ([P3_UI_02_ACCEPTANCE.md](frontend/P3_UI_02_ACCEPTANCE.md)) |
| **P3-UI-03 (Track A) — Angular production cutover** | **PASS — Default UI Active** | `config.py` and all 5 `Start-*Assistant.ps1` launchers now default to **`angular`**; `-UiFrontend legacy` rollback & missing-build fallback preserved; focused suite **`118+3+16 passed`**, Angular **`23/23`**, legacy JS **`17/17`**, Chromium `3/3` (`0` CSP violations) ([P3_UI_03_ACCEPTANCE.md](frontend/P3_UI_03_ACCEPTANCE.md)) |
| **P3-04B — Real Codex CLI `rust-v0.179.0`, `AGENT-ISO-01/02`, WFP `0xFFFC` & single-use `R3` live qualification** | **PASS — Real Verified (Ready for P3-04C)** | Windows SDK `10.0.26100.0` ABI-verified `CodexPolicyEnforcer.exe` (`dfa48ee6...`), host-approved WFP sublayer **`65532` (`0xFFFC`)** preflight/install/rollback/re-establish PASS (`policy_digest 6252f5e2...`), live `AGENT-ISO-01` & `AGENT-ISO-02` (`ISO02_RC=0`) PASS, live-WFP simulated offline PASS, AND **single-use `R3` live `gpt-6-luna` qualification PASS** (`10.7s`, `3` reqs, `16,987` in / `11,151` cached / `232` out / `18` reasoning tokens, **`812` µUSD / `$0.000812`**, `0` uncertain holds, `pricing_calc.py` 1-line fix, `.git/config` unchanged, `unittest` exit `0`). App UI/API coding execution remains `execution_permitted: false` pending **P3-04C** ([P3_04B_HOST_COMMISSIONING.md](phase-3/P3_04B_HOST_COMMISSIONING.md)) |
| **P3-04C — End-to-end 7-stage real Codex workflow in Angular Studio v2** | **PASS — Real Verified** | Decoupled attestation tests (`16/16`), `incomplete_responses` broker tracking, `CodingWorkflowManager` + 8 authenticated `/api/v1/coding/tasks*` routes, full Angular `/coding` workflow, **`6/6` `test_coding_workflow_p304c.py`**, offline Chrome E2E (`0` CSP, `0` console errors, full Stage 7 apply+rollback), Angular **`24/24`**, `mypy` (`113` files) & `ruff` clean, **`1,032 passed, 42 skipped, 0 failed`** (`42` skips fully inventoried). **Fresh single-use `R3` live browser qual PASS** (`a84385d8-...`, ~`15.0s`, `3` real `gpt-6-luna` reqs, `16,912` in / `11,099` cached / `228` out / `34` reasoning, **`807` µUSD / `$0.000807`**, `0` open holds, independent `unittest` + containment + `patch_digest 071acccb...` verified, Stage 7 `apply_approval` cleanly `REVOKED` with zero auto-apply). Follow-up noted: decouple coding tasks from generic `TaskWorker` (`NO_PLAN_STEP`) ([P3_04C_ACCEPTANCE.md](phase-3/P3_04C_ACCEPTANCE.md)) |
| **P3-05E — Assistant orchestration and context continuity** | **PARTIAL — Live B PASS, Live A Rejection Verified, C Excluded** | Offline 16/16 Chromium (company laptop) + live qualification on commissioned personal laptop (`ap-clp`, Studio v3.1, v3 → v5 DB upgrade): **Item B PASS** (`4.554s` Tavily free tier `1` credit + `2` HTTPS fetches + `2.856s` DeepSeek grounded synthesis, `217` µUSD, honest metadata-only citation grounding), **Item A PARTIAL** (`528` µUSD, strict contract rejected malformed DeepSeek JSON safely & preserved plan; `plan_contract.prompt()` fixed offline `61/61` awaiting 1 fresh accepted-plan test), **Item C EXCLUDED**. Combined live spend `745` µUSD / `$0.000745` (`<= $0.002458`), `0` CSP/console errors, remembered-device + workflow restart persistence PASS (`0` replayed reservations). Section 6 fixes PASS (`cancel 3/3`, coding/Codex `37+6` w/ `0` skipped here, `4/4` fixed-port tests) ([P3_05E_LIVE_ACCEPTANCE.md](phase-3/P3_05E_LIVE_ACCEPTANCE.md)) |
| **P3-06 — Final functional acceptance, intelligence quality & optimization** | **PHASE 3 ACCEPTED — Item A PASS (company `66938d5`), Item B PASS (personal `158786c`), Item C PASS (personal `5f187e7`)** | **Closed `2026-12-25` at `5f187e7e5e57d7bfe668d2f3502996dc23b0c100` (§15):** offline gate **`1,419 passed, 0 failed, 1 skipped`** (`775.23s`, sole skip `test_real_git_broker.py:42`), `5/5` real-launcher Item C runs + `3/3` interruption checks, Ruff/mypy/lock clean, Angular `85/85` & `475.73 kB` prod build (unchanged since §14). **Item B PASS** (`158786c`, `18178594`, `241` µUSD + `1` Tavily free credit, cited PEP 695 answer). **Item C PASS** (`5f187e7`, `eaf73396`/`d18ffe60`, `735` µUSD, real LPAC + WFP `65532`, `2/3` reqs, `unittest` exit `0`, intentional owner-authorized patch apply + live rollback + bit-for-bit original SHA-256 restore + restart persistence). Path B settlement closed `f55a6cde` (`3,397` µUSD max, `0` holds). DB v5 `integrity=ok`, `fk=0`, **`36 SETTLED`** = **`6,710` measured + `3,397` conservative max = `10,107` µUSD**, vault `28,672` B `integrity=ok`. Historical `e21a853` (§12), P3-06D (§13), §14 (`1,413/0/1`), and company-laptop `66938d5` records preserved separately ([P3_06_FINAL_ACCEPTANCE.md](phase-3/P3_06_FINAL_ACCEPTANCE.md), [P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md](phase-3/P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md)) |
| **UI-01 — Sidebar chats, chat deletion and Coding page layout** | **IMPLEMENTED — awaiting owner review** | Follow-up UI work, not Phase 4. Offline only, no migration, dependency or live call. See [UI_01_ACCEPTANCE.md](frontend/UI_01_ACCEPTANCE.md) |
| **Phase 4 — Remote PWA** | **PHASE 4 ACCEPTED (Stages 0–7, owner 2027-01-01), with invented data only.** Owner decision (2027-01-01, verbatim): `"Phase 4: I ACCEPT IT, with invented data only. Remote access stays off for real data. My ordinary Studio stays at Stage 4."` Stages 0–4 accepted (S2 `phone-test-20261227-232214.json` + `-Continue` `…-135942.json`, Windows restart PASSED; S3 `phone-test-20261228-102357.json`; S4 `phone-test-20261229-014520.json`); Stage 5 accepted for invented-data phone test only (`phone-test-20261230-004143.json`, `ENABLED_STAGE = 5`, locked at Stage 4 in ordinary Studio); Stages 6 and 7 accepted on 2027-01-01 via short run `phone-test-20270101-085142.json` (SHA-256 `5f9af9c3…42a5`, `PASSED, OWNER DECISIONS NEEDED`; `revoked` 0.06 s; Serve gone 0.4, 0.21, 0.14, 0.12 and 0.22 s; `powershell_before_stop_process` 0.58 s; reusing 32 steps from failed `phone-test-20270101-021831.json`, preserved in the record, and step L from `phone-test-20261230-004143.json`; Tailscale two-step sign-in, device approval and only two machines all yes). Rollback passed (gateway removed, Codex digest unchanged `True`, `6252f5e2…9377`, an old chat opens in Studio, and Remote access says "Not installed"). Lost laptop rehearsal `PARTLY DONE` (Tailscale page checked; other pages `NOT CHECKED`, accepted by owner); second device and power cut `NOT RUN` (accepted by owner); BitLocker stays off (risk accepted). See [P4_ACCEPTANCE.md](phase-4/P4_ACCEPTANCE.md) and [P4_STAGE6.md](phase-4/P4_STAGE6.md). | Option 1 restricted `LocalService` (`SERVICE_SID_TYPE_RESTRICTED`), M-01..M-03 & L-01..L-06/I-05 hardened; real-Windows `ReinstallAndProbe` + `OwnerLifecycle` PASS (`0` failures, `0` drifts, Codex digest `6252f5e2...` unchanged); `Set-RemoteNetworkHardening.ps1 -Apply` applied (`WebClient` `Disabled`/`off`, TCP `445`/`139` rules present, Tailscale adapter SMB bindings `off` after reboot re-apply). Gateway removed during 2027-01-01 rollback (`Codex` unchanged); remote access OFF; Tailscale policy closed, Shields Up on; ordinary Studio at Stage 4. Still open before real data is allowed: DNS and file sharing risks, real API keys with Stage 5 (ADR-0011), second device test, disk encryption (BitLocker), one real coding run, one real search with a summary, and two days of battery use. See [ADR-0017](adr/0017-phase4-remote-access.md), [P4_STAGE1.md](phase-4/P4_STAGE1.md), [P4_IMPLEMENTATION_PLAN.md](phase-4/P4_IMPLEMENTATION_PLAN.md) |
| Unchanged gated capabilities | **BLOCKED / GATED** | Unqualified coding agents (`gemini_cli`, etc.), Direct production, Ollama LPAC commissioning, OS-isolated external Chromium, physical voice (`VOICE-02`), Phase 4 remote access for real data & Stage 5 outside invented-data phone tests (Phase 4 Stages 0–7 ACCEPTED on 2027-01-01 with invented data only; ordinary Studio stays at Stage 4; remote access OFF; gateway removed; Tailscale policy denies everything and Shields Up is on; still open before real data: DNS/file sharing risks, real API keys with Stage 5, second device test, disk encryption, one real coding run, one real search with a summary, two days of battery use) |

---

## Historical Phase & Package Records (Preserved)

## P3-04B — Browser race fix, Windows LPAC OS probes, Codex broker & adapter (OFFLINE READY — live checkpoint)

Fixed the genuine browser pairing initialization race in `index.html` / `chat.js` /
`test_ui_retrieval_research.py` (`data-ready="true"` + disabled controls until listener
setup; `14/14` UI/synthesis tests + `17/17` Node tests **PASS**). Implemented real Windows
LPAC OS containment probe (`native/coding-boundary-probe/main.cpp` +
`src/ai_assistant/coding/isolation.py`): **`AGENT-ISO-01`** (permitted workspace R/W `0`;
`.env`, `assistant.db`, `pyproject.toml`, outside write, junction, hardlink, `.git/config`
R/W, parent memory/handles all `5`; child spawn `367`) and **`AGENT-ISO-02`** (all TCP
connects `10107`, `0/0` loopback hits) **`PASS — Real verified`** on the zero-capability
LPAC probe. Implemented `CodexApiBroker` (ephemeral single-run token, central-only
`OPENAI_API_KEY`, hard request/token/`$0.05` spend caps, atomic SQLite `LedgerRecords`
accounting, Emergency Stop) and `CodexCodingAgentAdapter` (official `codex exec --json`
flags, isolated `CODEX_HOME`, **default blocked**).

Verification: `test_codex_p304b.py` **`4 passed in 8.04s`**, Ruff check/format (`170`
files), mypy (`111` source files), Node (`17/17`), offline lock (`93` packages) all
**PASS**; consolidated offline regression **`1,039 passed, 1 skipped, 1 failed in 778.10s`**
(fixed browser test **PASS**; single transient `/health` timeout in
`test_local_ollama_real_chromium_select_switch_stop_and_recovery[True]` passed on isolated
re-run **`1 passed in 23.57s`**). Real `codex.exe` remains **`BLOCKED`** (not installed;
elevated per-SID WFP network rules & MSI PowerShell 7 unconfigured). `$0.00` spend; port
`8000` free; SQLite v3 unchanged (`1,570` µUSD settled, `0` holds). See
[P3-04B readiness](phase-3/P3_04B_READINESS.md). **Stopped at owner authorization checkpoint.**

## P3-04A — Provider-neutral coding-agent architecture, contracts & offline verification (PASS — offline)

Created [ADR-0013](adr/0013-phase3-coding-agent-integration-boundary.md) evaluating OpenAI
Codex CLI, Google Gemini CLI, Anthropic Claude Code, Google Antigravity CLI, and future
specialist agents; selected **OpenAI Codex CLI (`codex`)** as the P3-04B qualification
candidate while keeping **all real coding agents `blocked`** until OS-enforced isolation
(`AGENT-ISO-01` / `AGENT-ISO-02`) passes. Implemented `src/ai_assistant/coding/`
(contracts, portable zero-hardcoded-path discovery, NTFS/`WindowsJob` boundary, independent
change/test verification, clearly labeled `MockCodingAgentAdapter` with `simulated=True`),
extended `Boundary` with `"coding_workspace"`, added backward-compatible
`ApprovalManager.transactional_evidence` (deadlock-free transactional `$27` ledger budget
check), and integrated coding-agent discovery/install planning into
`src/ai_assistant/runtime/provisioning.py`.

Verification: focused suite **`24 passed in 45.50s`**, Ruff check/format (`166` files),
mypy (`108` source files), Node UI (`16/16`), offline lock (`93` packages) all **PASS**;
consolidated offline regression **`1,035 passed, 1 skipped, 1 failed in 780.27s`** (single
unrelated pre-existing timing flake in `test_ui_retrieval_research.py:682` missing
`document.readyState === 'complete'`; zero staged P3-03B paths modified). Zero new
dependencies, zero DB migrations, `$0.00` spend, zero real coding-agent installs/auth/runs.
Port `8000` free; SQLite v3 unchanged (`1,570` µUSD settled, `0` holds). See
[P3-04A acceptance](phase-3/P3_04A_ACCEPTANCE.md). **P3-04B not started** (pending
separate owner approval). *[Historical record — P3-04B offline engineering subsequently completed; see Consolidated Current Status above.]*

## P3-03B — Tavily search, single-use live admission & research orchestrator (offline PASS)

Owner approved **Tavily Search API (Researcher Free Tier)** and P3-03B offline
engineering: `TavilySearchAdapter` (pinned `https://api.tavily.com/search`, basic-only,
zero auto-parameter escalation/answers/raw content/images, zero SDK), protected
`TAVILY_API_KEY` across central secret/stream/isolation/config registries, durable
single-use `LiveResearchAuthorization` + sealed `AdmittedLiveResearchLease` (atomic
`audit_events` replay/race prevention, zero monetary spend), narrow lease-gated static
HTTPS admission (preserving default `RETRIEVAL_EXTERNAL_DISABLED`), and 8-step
`ResearchOrchestrator`. Focused tests: **79 passed in 9.12s** (`10` new + `35` P3-03A +
`34` P3-02); Ruff/format (`154` files), mypy (`100` source files), offline lock (`93`
packages) clean; consolidated offline regression: **996 passed, 1 skipped, 2 failed**
(`WinError 10048` on port 8000 held by external `python.exe` PID `40180`). Chromium stays
strictly fixture-only. **Paused at live qualification checkpoint** awaiting local
`TAVILY_API_KEY` setup and owner confirmation. See
[P3-03B offline acceptance](phase-3/P3_03B_OFFLINE_ACCEPTANCE.md).

## P3-03A — public search, pinned-IP HTTP & fixture-only read-only browser

Owner-approved [ADR-0012](adr/0012-phase3-public-search-and-readonly-browser-boundary.md)
implementation and deterministic offline verification are **PASS**: provider-neutral
`SearchAdapter` (`MockSearchAdapter` + `DisabledPublicSearchAdapter`), pinned-IP
`GuardedHttpFetcher` / `HttpReadOnlyBrowserAdapter` (TLS SNI/verify, zero secondary DNS,
manual redirect validation, incremental gzip/deflate decompression caps), structurally
isolated `FixtureLoopbackPolicy`, fixture-only `IsolatedChromiumReadOnlyAdapter` (anonymous
CDP pipes, `WindowsJob` cleanup, Chrome 159 `ws://` finding mitigated via dead-proxy +
brokered fetch + strict CSP), and P3-02 retrieval integration with `verify_reply_citations()`.
Focused suite: **69 passed in 8.11s** (`35` new + `34` P3-02); Ruff/format (`150` files),
mypy (`97` source files), offline lock (`93` packages), and consolidated offline regression
(**988 passed, 1 skipped in 272.88s**, exit 0). Zero new dependencies, zero DB migrations,
zero paid calls, zero real external network dispatch; Playwright deferred. See
[P3-03A acceptance](phase-3/P3_03A_ACCEPTANCE.md). P3-03B has not begun. *[Historical record — subsequently completed; see Consolidated Current Status above.]*

## P3-02 — offline retrieval, source trust & prompt-injection defense

P3-02 offline retrieval architecture, typed contracts, `WindowsPathGuard`-backed
workspace text retrieval, immutable synthetic/public fixtures, deterministic lexical
search, layered prompt-injection protection, `RETRIEVE-03` disabled-external gate, and
`RetrievalOrchestrator` integration are **PASS** for engineering/offline verification:
**34/34** focused retrieval tests (`4.58s`), Ruff/format (`146` files), mypy (`96` source
files), offline lock (`93` packages), and consolidated offline regression (**953 passed,
1 skipped in 295.84s**, exit 0). Zero new dependencies, zero schema migrations, zero
API spend, zero external search/browser/CLI activation. See
[P3-02 architecture & threat model](phase-3/P3_02_RETRIEVAL_ARCHITECTURE_AND_THREAT_MODEL.md)
and [P3-02 acceptance](phase-3/P3_02_ACCEPTANCE.md). P3-03 has not begun. *[Historical record — subsequently completed; see Consolidated Current Status above.]*

## P3-01C — accepted hybrid coordination scope

The owner approved ADR-0011 Alternative A from clean `feature/P2` HEAD
`19d9376f03e344d979e550311852bec9c3dd2654`, with P3-01A live qualification and
P3-01B launcher/runtime acceptance complete, schema v3 and prior paid approvals
consumed. [ADR-0011](adr/0011-hardened-central-hybrid.md) replaces the current-phase
separate-cloud-process proposal with a hardened central process and isolated local
workers. P3-01C implementation and bounded offline verification are authorized;
additional paid requests, protected credential changes and P3-02 implementation are not.

The delivery closes shared inference admission, all-credential containment,
deterministic conversation routing, independent capability discovery and explicit
context privacy contracts. Production Direct remains denied by its original gates;
network-only Ollama is unavailable until file/parent isolation qualifies. Actual
capability commissioning and Phase 4 process/transport decisions remain independent.
See [P3-01C acceptance](phase-3/P3_01C_ACCEPTANCE.md) for exact verification and
P3-02 readiness, without authorization to begin that package.

P3-01C engineering/offline verification is complete: **919 passed, 1 skipped in
369.48s** in the single consolidated run; static checks, 13 JavaScript tests and
offline lock validation passed. Actual bounded LPAC synthetic file/parent-access
probes passed. No paid calls, physical voice, desktop mutation or formal Direct
qualification ran. P3-02 remains unstarted and requires a separately authorized scope. *[Historical record — subsequently completed; see Consolidated Current Status above.]*

## Current Phase 3 work-package authorization — 2026-12-20

The owner has begun Phase 3 from the frozen Phase 2 engineering baseline and
authorized DeepSeek integration plus hybrid stabilization, limited to implementation
and bounded offline verification. This supersedes the earlier blanket Phase 3
development gate for this package only. See [ADR-0010](adr/0010-phase3-deepseek-provider.md)
and [Phase 3 delivery](phase-3/DEEPSEEK_HANDOFF.md). Preserve the final
[Phase 2 disposition](phase-2/RELEASE_DISPOSITION_AND_PHASE3_HANDOFF.md): production
Direct remains denied, independent voice/commissioning gates remain open, and the
earlier two-request LIVE-03 approval is consumed. New paid DeepSeek requests require
fresh explicit scope approval. Browser/search/coding agents remain separately gated.

### P3-01A / P3-01B acceptance update — 2026-12-20 local

- **P3-01A — DeepSeek live qualification: PASS (application ledger settled).**
  Resolved the `UNKNOWN_PRICING` `verified_at` UTC conversion bug in
  `src/ai_assistant/llm/profiles.py`, upgraded `data/assistant.db` to schema v3 after
  verified backup and trial migration, auditably replaced the unreferenced rate row
  (audit seq `163`), and executed the authorized 4-request scope
  (`c097ce94-60e4-405d-a0b7-7ef61c51da6c`, now consumed). LIVE-01/02/03 all passed in
  `6.287s` (`437` micro-USD settled, `0` holds, `128` cached tokens normalized, `0`
  reasoning tokens, `965` micro-USD `2026-12` total). Independent provider invoice
  reconciliation remains open.
- **P3-01B — Runtime and launcher acceptance: PASS.** Idle port 8000 instance shut
  down gracefully; PowerShell 5 & 7 production launcher tests **2/2 passed**
  (`15.33s`); offline and zero-spend cloud UI smoke verified.
- **P3-01C — Hybrid process & credential boundary: NOT STARTED** (ready for separate
  architectural review). See [consolidated acceptance](phase-3/P3_01A_01B_ACCEPTANCE.md). *[Historical record — subsequently completed; see Consolidated Current Status above.]*

## Phase 0B exit

| Gate | Required evidence |
| --- | --- |
| Audit findings | Document resolution of SEC-01, SEC-02, SEC-03, API-01, DB-01, COST-01, PRIV-01 and PKG-01 in the closeout report. |
| Architecture | Agree component ownership, six diagrams, storage durability, secrets and mandatory local auth. |
| Protocols | Freeze task/step graph, atomic approval and dispatch/stop rules, cost reservations and egress, and Windows/Git isolation acceptance tests. |
| Packaging | Reproduce locked sync and wheel/sdist build on Python 3.12. Verify installed package and baseline checks. |
| Backlog | Freeze [P1-01 through P1-08](phase-1/P1_IMPLEMENTATION_BACKLOG.md), dependencies and acceptance evidence. |
| Owner decisions | USD 30 total, USD 27 operational ceiling and USD 3 safety reserve approved. Controlled OpenAI/Gemini testing approved under explicit run controls. |
| Native host verification | Verify default Windows asyncio, sleep, loopback TCP and clean shutdown under Python 3.12.16 with bounded timeout. |

Phase 0 readiness is recorded in the [final owner decisions and readiness report](reports/phase-0b-final-owner-decisions-2026-12-06.md). Independent review findings are addressed in the [Phase 0B-5 report](reports/phase-0b-5-review-findings-remediation-2026-12-06.md). The owner accepted ADR-0006 on 2026-12-06. Current Phase 1 and Phase 2 status is recorded below.

## Later gates

*Planned order update (2026-12-30; updated 2026-12-31):* Phase numbers stay unchanged, and Computer Control runs as an extra track ahead of voice. A later part may be built earlier on its own branch, but it may be **merged and used** only after the part before it is accepted. See [11_PRODUCT_PLAN.md](11_PRODUCT_PLAN.md#3-planned-order-of-work) for the full plan. Everything below that is not accepted is **planned**.

| Step | Planned scope | Must be true before merging and use |
| --- | --- | --- |
| Phase 4 (Finish) | Last phone test, remaining owner steps, decision on real API keys | **ACCEPTED (2027-01-01, invented data only):** Stages 0–7 accepted (`phone-test-20270101-085142.json`, [P4_ACCEPTANCE.md](phase-4/P4_ACCEPTANCE.md)). Remote access stays off for real data and ordinary Studio stays at Stage 4; DNS/file sharing risks, real API keys with Stage 5, second device test, disk encryption, one real coding run, one real search with a summary and two days of battery use remain open before real data is allowed. |
| Computer Control 1 *(planned)* | Open listed websites directly (other addresses after showing the full address for approval), programs, and files in chosen folders; search a listed website; lock (directly when typed) and sleep (with approval). Typed on laptop. Built on `feature/computer-control` (off by default, not merged, not yet tested in real use). | Built earlier on its own branch (ADR-0018, `docs/computer-control/`). **Merge and use require** Phase 4 accepted, offline tests, and independent review. |
| Computer Control 2 *(planned)* | In chosen folders ticked "May be changed": create folder, copy single files (never whole folders), move, rename (each with approval; nothing replaced); undo only the last move or rename (new approval, only if unchanged); delete only to Recycle Bin (owner restores there; stays off if unsafe); WhatsApp (show person, number, and text for approval, open app with text, owner presses Send). Partly built on `feature/computer-control-2` (create folder, rename, move; off by default, not merged, not yet tested in real use). | May be built earlier on its own branch (ADR-0019, `docs/computer-control/`). **Merge and use require** Computer Control 1 accepted (offline review, personal-laptop harmless-file test, days of use). |
| Phase 5 *(planned)* | Voice as a second way to submit the same typed commands (offline blocks on `feature/P5-offline`) | May be built earlier on its own branch. **Merge and use require** Computer Control 1 accepted, `VOICE-02` physical audio qualification passed, and owner approval to enable local voice. |
| Computer Control 3 *(planned)* | AI proposes multi-step plans from Parts 1–2; owner approves every step | May be built earlier on its own branch. **Merge and use require** Computer Control Parts 1 and 2 accepted. |
| Computer Control 4 *(planned)* | Bounded browser page and program window control | May be built earlier on its own branch. **Merge and use require** Computer Control Part 3 accepted and separate browser/window isolation review passed. |
| Phase 6 *(planned)* | Owner-controlled memory notes and read-only scheduled checks (design approved on `feature/P6-design`) | **Build, merge, and use require** Phase 4 accepted and owner approval to build from the approved Phase 6 design. |
| Phase 7 *(planned)* | Installer, backup, recovery, and final release checks | **Merge and use require** all preceding phases and Computer Control parts accepted. |

*Historical Phase 0B–4 gate definitions (preserved):*

1. Core local assistant. Authenticated local text chat and streaming, conversation persistence, direct skill routing, capped local Ollama, mocked providers by default, bounded tasks, approval and audit. Enable workspace/Git tools only after applicable isolation tests pass. Controlled live tests use the approved opt-in workflow. Record LIVE-01–03 evidence before claiming live behavior verified.
2. Windows execution and basic voice. Per-user process, authenticated IPC, harmless UIA, local whisper.cpp push-to-talk and isolated SAPI spoken replies.
3. Retrieval/browser/coding agents. Independently gate public search, public automation, authenticated sites and ChatGPT browser interaction. Keep specialist CLI disabled until Windows filesystem, network and cleanup tests pass.
4. Remote PWA — transport accepted in [ADR-0017](adr/0017-phase4-remote-access.md) (private VPN); the status of each stage is in the table above. Shared laptop/phone conversations, task/approvals, supported phone voice, authenticated encrypted transport, reconnect, revocation and replay safety. Offline queuing depends on the accepted design. No paid service without separate owner approval.
5. Advanced voice. Optional wake word, hands-free and continuous conversation, VAD, streaming speech, barge-in, improved TTS and audio device handling. Always-listening requires owner opt-in.
6. Memory/autonomy. Separate from ordinary chat. Scoped memory, durable scheduling and bounded delegation.
7. Release hardening. Security review, installer, restore, budget and end-to-end acceptance.

Honor prior exit criteria or explicit exceptions before starting any phase.

[ADR-0006](adr/0006-local-first-hybrid-intelligence-and-conversation.md) was accepted on 2026-12-06 on the basis of the [Phase 0B-4 architecture report](reports/phase-0b-4-adr-0006-architecture-update-2026-12-06.md) and the Phase 0B-5 remediation. See the [owner acceptance report](reports/adr-0006-owner-acceptance-2026-12-06.md).

Local inference enablement requires LOCAL-NET-01/02 and owner-approved HW-01 results. The seven Phase 0B-5 findings and their implementation [acceptance tests](07_TEST_STRATEGY.md#review-findings-tests) remain mandatory at the applicable gates, including browser auth, cancellation, coding-agent isolation, phone connectivity and retrieval. Phase 0 records no implementation test results.

## Owner-approved Phase 2 development exception

On 2026-12-14 the owner accepted the Phase 1 development handoff and authorized Phase 2 development and offline testing while Phase 1 runtime acceptance remains open. The personal laptop is the primary runtime and final acceptance host. The company laptop is limited to implementation, mocks, and offline fixtures without real desktop or audio interaction. Real Windows UI or audio validation requires separate owner authorization for an isolated harmless fixture on the personal laptop.

HW-01 with the corrected collector, actual-runtime LOCAL-NET-01/02, cloud billing reconciliation, and portability remain open. Runtime enablement requires applicable Phase 1 evidence, the corresponding Phase 2 capability gate on the personal laptop, and explicit owner approval. The development exception expires at that enablement decision. The owner accepted [ADR-0007](adr/0007-windows-interactive-execution-and-local-voice.md) and the P2-02, P2-03, and P2-04 offline handoffs, and authorized P2-05 shared integration and offline testing. Consolidated P2-05 delivery and the personal-laptop qualification procedure are recorded in [P2-05 handoff](phase-2/P2_05_HANDOFF.md) and [Personal-Laptop Acceptance Runbook](phase-2/PERSONAL_LAPTOP_ACCEPTANCE_RUNBOOK.md). Real desktop validation, native UIA mutation (pending owner selection of ADR-0007 Alternative A vs B), device use, provisioning, runtime enablement, and Phase 3 remain gated. [Transition record](phase-2/PHASE_1_TRANSITION_AND_PHASE_2_PLAN.md) · [Phase 2 backlog](phase-2/P2_IMPLEMENTATION_BACKLOG.md)

## Phase 3 UI & Live Free-Tier Research Update (2026-12-21)

- **P3-03B-UI & Scope B**: **PASS** — workspace retrieval, Tavily free-tier public research (with live `/usage` verification, pre-dispatch preview, single-use authorization, and safe clickable `https://` citations), numeric budget monitoring, and durable Emergency Stop + explicit Reset Stop are integrated into the browser UI (`http://127.0.0.1:8000/`). See [P3_03B_UI_ACCEPTANCE.md](phase-3/P3_03B_UI_ACCEPTANCE.md).
- **Scope A (Tavily Free Tier)**: Authorized bound consumed (`2/2` searches, `3/3` HTTPS requests incl. redirects, `2` free credits settled locally, `$0.00` spend, `0` PAYG, `0` paid LLM calls). Real-world run caught two defects (oversized page abort & 5-excerpt 4,096-char context bound), both fixed and regression tested.
- **Scope C (optional 2-request DeepSeek UI demo, `$0.005` max)**: Prepared, **NOT authorized / NOT executed**. *[Historical record — subsequently executed and passed; see Consolidated Current Status above.]*
- **Unchanged gates**: Local Direct/Ollama LPAC production commissioning, Chromium OS-level isolation, physical voice (`VOICE-02`), and P3-04 remain gated.

## Track A (Final Tavily UI Acceptance) & Track B (Portable Provisioning) Update (2026-12-21)

- **Track A (Tavily Free Tier PEP 695 UI Qualification)**: **PASS** — `3.281s`, `1` search, `2` HTTPS requests (`25,438` bytes), `3` verified clickable `https://` citations rendered, `1` free credit settled (`997/1000` remaining, `PAYG off`), `$0.00` spend, sanitized screenshot `04_live_tavily_research_citations.png`.
- **Track B (Portable Installation & Hardware-Aware Provisioning)**: **PASS** — dynamic checkout/workspace paths, canonical Chromium discovery, read-only hardware detection (`hardware.py`), idempotent permission-gated provisioning (`provisioning.py`), `scripts/Setup-AIAssistant.ps1` (PS 5.1 & PS 7), launcher polish, and updated `README.md`. See [P3_03B_PORTABILITY_AND_ACCEPTANCE.md](phase-3/P3_03B_PORTABILITY_AND_ACCEPTANCE.md).
- **Final Consolidated Offline Regression**: **`1,014 passed, 1 skipped, 0 failed`** (`381.52s`); Node `14/14`; Ruff, format, mypy (`102` files), PS 5.1/7 AST, and offline lock (`93` packages) passed.
- **Optional Scope C** (`deepseek-flash-nonthinking-2026-12`, max `2` requests, `$0.005` cap): **NOT authorized / NOT executed**. Multi-machine/clean-VM verification remains a documented future check. *[Historical record — Scope C subsequently executed and passed; see Consolidated Current Status above.]*
