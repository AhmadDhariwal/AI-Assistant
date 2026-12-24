# P3-05E Live Qualification Acceptance Report (Items A & B)

> **2026-12-24 Cross-Reference**: Subsequent P3-06 offline hardening (planning prompt JSON example, PEP 695 extraction/ranking/dedupe, in-flow toast layout, event-driven worker optimization, `ap-doctor` unset `HYBRID_PROFILE` handling, and consolidated offline regression) is recorded in [P3_06_FINAL_ACCEPTANCE.md](P3_06_FINAL_ACCEPTANCE.md). All historical personal-laptop live evidence below is preserved verbatim.

- **Date**: `2026-12-24` (UTC `2026-12-23T19:09–19:16Z`)
- **Host / Checkout**: Commissioned **personal laptop**, `D:\AI-Assistant`, branch `feature/P2` @ `3d2db13f01cf7fda853016b1c9703cd137beb584`
- **Frontend**: Angular **Studio v3.1** (Cloud Blue & Soft Iris / Midnight Iris dark theme) production build (`frontend/dist/ai-assistant/browser`, `473.76 kB` initial / `117.78 kB` transfer, `0` warnings)
- **Launcher**: Real Studio cloud launcher `ap-clp` (`Start-LiveAssistant.ps1`) + `ap-stop`
- **Overall Disposition**:
  - **Authorization A (Live Intelligent Planning)**: **`PARTIAL — Strict Contract Rejection Verified`** *(live DeepSeek Flash reply rejected cleanly by `plan_contract`, deterministic plan preserved unchanged, zero auto-execution; prompt wording clarified & unit-tested offline `61/61` — 1 fresh live accepted-plan verification still pending)*
  - **Authorization B (Live Connected Research & Synthesis)**: **`PASS — Pipeline & Honest Grounding Verified`** *(Tavily Researcher free-tier verified, 1 credit, 2 guarded HTTPS fetches, automatic citation transfer, separate DeepSeek consent, zero hallucination; substantive-excerpt extraction noted as a P3-06 quality improvement)*
  - **Authorization C (Real Codex Orchestration Task)**: **`EXCLUDED — NOT EXECUTED`** *(separately gated; not claimed as passed)*
  - **P3-06 Readiness**: **`PARTIAL — Ready to Consolidate After Listed Items`**

---

## 1. Machine, Checkout & Database Schema Reconciliation

The previous [P3-05E offline acceptance report](P3_05E_ACCEPTANCE.md) reported **schema v5** and **13 skipped Codex tests** because it ran on the **company laptop** (uncommissioned host, separate database). This live qualification ran on the **personal laptop** (`D:\AI-Assistant`), which is the already-commissioned Codex host (`codex.exe` `rust-v0.179.0` + `CodexPolicyEnforcer.exe` + WFP sublayer `65532` verified):

| Check | Value |
| --- | --- |
| Pre-migration DB (`data/assistant.db`) | `352,256 B`, SHA-256 `8baed5891a73bc22...`, schema **`v3`**, `integrity=['ok']`, `fk=0`, `holds=0`, `res=24`, `settled_2026_12=3,189` µUSD, `tasks=3`, `convs=25`, `msgs=96`, `audits=245`, `migs=3` |
| Verified pre-migration backup | [`data/backups/pre-migration-0005-2026-12-23.sqlite`](file:///d:/AI-Assistant/data/backups/pre-migration-0005-2026-12-23.sqlite) (`352,256 B`, SHA-256 `b5974f8f3e6dd006...`, `v3`, `integrity=['ok']`, `fk=0`, identical row counts & balances) |
| Disposable v3 → v5 migration trial | **PASS** (`ver=5`, `integ=['ok']`, `fk=0`, `migs_match=True` [5/5 checksums], `res=24`, `settled=3,189`, `holds=0`, `tasks=3` [all `execution_owner='legacy'`], `convs=25`, `msgs=96`, `audits=245`, `workflows=0`) |
| Live DB post-upgrade & post-run | Schema **`v5`** (`ap-doctor`: `[OK] assistant.db is at current schema v5 (quick_check=ok)`), `integrity=['ok']`, `fk=0`, `workflows=2`, `res=26`, `settled_2026_12=3,934` µUSD, `holds=0`, `unsettled=0` |
| Owner vault (`data/assistant.db.owner.db`) | Absent pre-run → temporary password enrolled during Chromium live/restart run → **removed cleanly post-run** (`OWNER_VAULT_EXISTS=False`) |

---

## 2. Authorization A — Live Intelligent Planning (DeepSeek Flash)

- **Profile / Tariff**: `deepseek-flash-nonthinking-2026-12` (`deepseek` / `deepseek-flash`, rate ID `6c9a5e10-2d41-4c73-9b14-03d500000101`, valid until `2027-01-01T00:00:00Z`, bound `$0.001229`)
- **Synthetic Objective**: `"Inspect the demonstration project's documentation, identify its authentication approach, research an improvement and propose a verified implementation plan."`
- **Pre-dispatch Wire Guard**: `936` JSON bytes (`1,136` with `+200` margin) `<= 1,792` limit.
- **Consent & Non-Execution**: Consent modal (`01-item-a-planning-consent.png`) displayed exact prompt text, destination `deepseek / deepseek-flash`, `"Maximum reservation $0.001229"`, and `"It cannot start any step"`. Zero reservations existed before clicking `Confirm & Send`.
- **Single Live Request**:
  - Workflow ID: `488f67e8-443c-4c92-aab7-1e5b4f9e3c76` (status stayed `preview` — zero auto-execution)
  - Reservation ID: `e7ae99ca-be3c-4193-b357-fd8d2c1b621c` · Provider Request ID: `8e225b21-fb75-48e3-b293-6224dca5fed5`
  - Usage: `200` input tokens / `0` cached / `390` output tokens / `0` reasoning → **`528` µUSD (`$0.000528`, `43%` of `$0.001229` cap)**, **`SETTLED`**, `0` open holds
- **Real Plan-Contract Validation Outcome (Fail-Closed Verified)**:
  - DeepSeek returned a syntactically valid JSON object that violated the strict contract:
    1. `intent`: 116 characters (`> 60`-char max).
    2. `capabilities`: included disallowed `"code"` (not in `allowed`: `["health", "tasks", "retrieve", "research", "synthesize"]`).
    3. `steps.{0,1,2}.evidence`: emitted JSON strings (`"workspace"`, `"public"`, `"none"`) instead of arrays (`["workspace"]`).
    4. `steps.2.depends_on`: local step `retrieve` listed `[0, 1]` instead of `[]`.
  - **Result**: `plan_contract` **rejected the reply safely** (`"Rejected fields: intent, steps.0.evidence, steps.1.evidence, steps.2.evidence. The current plan is unchanged."`), kept the deterministic 2-step plan (`retrieve` → `research`), never auto-executed any step, and owner editing/saving succeeded (`"Edited by owner. Review before starting."`).
- **Offline Fix Applied (Zero Retry Dispatched)**: Tightened [`src/ai_assistant/api/plan_contract.py`](file:///d:/AI-Assistant/src/ai_assistant/api/plan_contract.py) `prompt()` to explicitly state `intent (short lowercase label, max 60 chars)`, `capabilities (exact JSON array of allowed actions used in steps)`, `evidence (JSON array of "workspace", "public", or "none", e.g. ["workspace"])`, and `Local steps (health/tasks/retrieve) must have depends_on: [].`. Added regression test in [`tests/unit/test_plan_contract.py`](file:///d:/AI-Assistant/tests/unit/test_plan_contract.py) (`61 passed in 0.79s`, wire size `1,073` / `1,273` with margin `<= 1,792`).

---

## 3. Authorization B — Live Connected Research & Grounded Synthesis

- **Synthetic Public Objective**: `"Research Python PEP 695 type parameter syntax in official Python documentation and synthesize a concise cited explanation."`
- **Workflow ID**: `f32ff839-670a-4ed1-a86b-ae2f14d61445` · Named Conversation: `"P3-05E Live Research & Synthesis"` (`69ecfbfe-5871-4067-91ce-888c72cb807f`)
- **Step 1 — Tavily Research & Guarded HTTPS Fetch (`4.554s`)**:
  - `tavily_account_verified`: plan `Researcher`, remaining **`996`** credits, **`paygo_limit: 0`**, **`paygo_usage: 0`**, `eligible: 1`.
  - `live_research_auth_registered` → `live_research_auth_consumed` (single-use digest `0f5138a8...`, `search_cap: 1`, `credits_cap: 1`, `https_cap: 2`).
  - `research_search_completed`: `3` official `peps.python.org` results (`src-1` `https://peps.python.org/pep-0695/`, `src-2` `https://peps.python.org/pep-0695`, `src-3` `https://peps.python.org/695`).
  - `live_research_run_completed`: **`search_req: 1`**, **`https_req: 2`**, **`credits_settled: 1`**, **`credits_uncertain: 0`**, **`bytes: 25,438`**, **`micro_usd: 0`**, `signals: 0` (zero prompt-injection signals).
- **Automatic Handoff & Separate Synthesis Consent (`03-item-b-research-and-synthesis-consent.png`)**:
  - All `3` verified citations and SHA-256 digests (`eca0fe12...`, `8c08d423...`, `a8a0827f...`) transferred automatically into Synthesis review with zero manual copying.
  - Because of DeepSeek Flash's `1,792`-byte wire guard, the UI pre-selected **`1 of 3` (`src-1`)** and displayed `"Sends the question and the selected excerpts to deepseek · deepseek-flash. At most $0.001229, one request, no retry. Chat history is not sent."`.
- **Step 2 — DeepSeek Grounded Synthesis (`2.856s`)**:
  - Reservation ID: `24144520-2b87-46d0-8c49-a7d793401ba4` · Provider Request ID: `44c7e8c6-19d4-476d-8d10-9f05ac1e8990`
  - Usage: `307` input tokens / `0` cached / `104` output tokens / `0` reasoning → **`217` µUSD (`$0.000217`, `17.7%` of `$0.001229` cap)**, **`SETTLED`**, `0` open holds.
  - **Actual Grounded Answer** *(exact verbatim output)*:
    > The retrieved data only confirms basic metadata for PEP 695: it is a Final Standards Track Typing PEP, created 15 June 2022, authored by Eric Traut and sponsored by Guido van Rossum, with Python 3.12 as its target version `[src-1]`.
    >
    > The retrieved excerpt does **not** include the PEP's actual technical content or syntax examples, so it is insufficient to synthesize a verified explanation of PEP 695's type parameter syntax beyond that metadata `[src-1]`.
  - **Quality Assessment**: Citation grounding and anti-hallucination passed cleanly (`1/1` verified citations, zero fabricated syntax). **Substantive-excerpt gap identified for P3-06**: `src-1` (lines `1–25` of fetched `peps.python.org/pep-0695/`) contained mostly PEP header metadata, while Tavily snippets `src-2`/`src-3` contained the actual `class ClassA(Generic[_T_co]): ...` syntax summary. Skipping header boilerplate on HTML PEP/docs fetches or ranking snippet excerpts with code content first will produce richer synthesis inside the `1,792`-byte DeepSeek wire limit.
- **Total Item B Workflow**: `7.701s`, **`completed`** (`2/2` steps verified).

---

## 4. Combined Budget, Ledger & Security Reconciliation

| Metric | Authorized Cap | Actual Consumed | Status |
| --- | ---: | ---: | --- |
| DeepSeek requests (A + B) | `2` | **`2`** (`1` A + `1` B) | **PASS** |
| Combined monetary spend (A + B) | `$0.002458` (`2,458` µUSD) | **`$0.000745` (`745` µUSD)** (`30.3%`) | **PASS** |
| Tavily free-tier search credits | `1` credit | **`1` credit** (`0` uncertain; PAYG `0/0`) | **PASS** |
| Guarded HTTPS fetch attempts | `2` | **`2`** (`25,438 B`, `peps.python.org` only) | **PASS** |
| Retries / automatic fallback | `0` | **`0`** | **PASS** |
| Open holds / unsettled reservations | `0` | **`0` / `0`** | **PASS** |
| `2026-12` durable settled total | `$27.00` ceiling (`$3.00` reserve) | **`$0.003934` (`3,934` µUSD)** across `26` reservations (`$26.996066` remaining) | **PASS** |
| CSP / console / JS exceptions | `0` | **`0` / `0` / `0`** | **PASS** |

---

## 5. Live Application Performance & Restart Persistence

Measured on the personal laptop via `ap-clp` (`Start-LiveAssistant.ps1`), Windows `GetProcessMemoryInfo`/`GetProcessTimes`, and headless Chromium (`1440×900`):

| Measurement | Result |
| --- | ---: |
| First `ap-clp` startup to `/health` | **`10.273s`** (`10.306s` total) |
| Owner enrollment & sign-in | **`1.636s`** |
| Item A planning latency (DeepSeek) | **`~7.5s`** *(reservation `19:09:17.52Z` → settled `19:09:24.96Z`)* |
| Item B research completion latency | **`4.554s`** (`Tavily` + `2` guarded HTTPS fetches) |
| Item B synthesis latency | **`2.856s`** (`2,780 ms` DOM complete; `5 ms` toast/status mutation marker) |
| Active window CPU (`8.276s`, Item B) | **`2.9219s`** (`35.31%` of 1 core avg) |
| Peak working set / private memory | **`136.39 MiB`** / **`115.23 MiB`** |
| Steady-state idle (`30.11s`, 15 samples) | **`10.07%`** of 1 core avg CPU · **`136.38 MiB`** avg WS · **`115.23 MiB`** avg private |
| Graceful `ap-stop` shutdown | **`1.49s`** (run 1, `rc=0`) / **`1.695s`** (run 2, `rc=0`) |
| `ap-clp` restart to `/health` | **`5.895s`** |
| Remembered-device auto sign-in after restart | **PASS** (landed directly on `/chat` without password re-entry) |
| Workflow history persistence & zero replay | **PASS** (`2` workflows on `/tasks`: Item B `completed`, Item A cleanly `interrupted`; **`0` replayed reservations or approvals**) |

---

## 6. Sanitized Screenshots

Stored under [`docs/frontend/assets/screenshots/p3-05e-live/`](file:///d:/AI-Assistant/docs/frontend/assets/screenshots/p3-05e-live/):
1. `01-item-a-planning-consent.png` — Exact DeepSeek planning consent modal (`$0.001229`, non-executing).
2. `02-item-a-validated-plan.png` — Item A safe contract rejection banner + preserved editable deterministic plan.
3. `03-item-b-research-and-synthesis-consent.png` — Item B automatic citation transfer + separate DeepSeek synthesis consent.
4. `04-item-b-grounded-synthesis.png` — Item B completed workflow (`7.701s`, `Settled $0.000217`).
5. `05-post-restart-persistence.png` — `/tasks` after `ap-stop` + `ap-clp` restart showing persisted workflow history.

---

## 7. Focused Section 6 Regression Verification (Accepted Earlier)

| Fix / Check | Result |
| --- | --- |
| [`src/ai_assistant/coding/broker.py`](file:///d:/AI-Assistant/src/ai_assistant/coding/broker.py) — cached/pre-warmed `tiktoken` (keyed on `get_encoding` identity), `daemon_threads=True`, startup `threading.Event`, `poll_interval=0.05` | Ruff & `mypy` clean; coding/Codex suite `37/37` passed (`0` skipped on this commissioned laptop, including all 13 Codex/SDK ABI tests) + `6/6` focused rerun (`3.51s`) covering estimator monkeypatch fallback & all 5 broker tests |
| [`tests/integration/test_live_browser_chat.py`](file:///d:/AI-Assistant/tests/integration/test_live_browser_chat.py) — replaced `asyncio.sleep(0.15)` with deterministic `_EventResponse._chunk` spy | Ruff clean; **`3/3` consecutive passes** (`5.47s`, `5.33s`, `5.53s`) |
| 4 previously blocked fixed-port tests (`P104_RUN_BROWSER_FIXTURE=1`, port `8000` free) | `test_local_launcher.py` **`2/2`** (`21.89s`, PS 5.1 & PS 7); `test_research_synthesis.py` **`1/1`** (`11.91s`); `test_ui_retrieval_research.py` **`1/1`** (`8.16s`) |
| [`src/ai_assistant/api/plan_contract.py`](file:///d:/AI-Assistant/src/ai_assistant/api/plan_contract.py) — clarified JSON array `evidence`, `60`-char `intent`, local `depends_on: []` | Ruff & `mypy` clean; `test_plan_contract.py` **`61/61`** (`0.79s`) |
| Angular Studio v3.1 production build | `npm run typecheck` exit `0`; `npm run build` exit `0`, `0` warnings (`473.76 kB` / `117.78 kB`) |

---

## 8. Temporary State, Limitations & P3-06 Readiness

- **Temporary state cleaned up**: `data/assistant.db.owner.db` and `.lock` deleted post-run; port `8000` free. Note: `ENABLE_LIVE_CHAT=true` remains as you configured it in your owner-managed `.env` (not modified by the agent; switch back to `false` if desired).
- **Item C excluded**: No real Codex coding orchestration task was executed under this authorization. Real Codex remains commissioned on this personal laptop (`rust-v0.179.0`, WFP `65532`) and awaits separate approval if included in P3-06.
- **Minor UX/quality notes for P3-06**:
  - Top-right toast notifications briefly overlapped the right edge of the Question field/timestamp in `03`/`04` screenshots.
  - Extracting body text instead of PEP header metadata lines (`1–25`) for official HTML docs fetches will improve synthesis richness inside DeepSeek's `1,792`-byte wire limit.
- **P3-06 Readiness: `PARTIAL`**. Remaining blockers before P3-06 final acceptance:
  1. One fresh live planning call to confirm an **accepted** model-proposed plan after the `plan_contract.prompt()` clarification.
  2. Optional fresh authorization for **Item C** (coordinated live Codex coding task on this commissioned laptop).
  3. One uninterrupted consolidated full-suite offline regression run with port `8000` free.
