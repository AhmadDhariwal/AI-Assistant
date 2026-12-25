# P3-06 — Final Functional Acceptance (Offline Package) & Personal-Laptop Live Qualification Readiness

**Last updated:** 2026-12-25 (Section 15 — Final Closure)

**Host:** Sections 1 to 11 describe the company laptop (`C:\Users\ahmad.hassan\Desktop\AI-Assistant`, `feature/P2`: `452f689` / `66938d5` / uncommitted Section 11 fixes). **Sections 12 to 15** record the commissioned **personal laptop** (`DESKTOP-3COFRHD`, `D:\AI-Assistant`, `feature/P2` through `5f187e7e5e57d7bfe668d2f3502996dc23b0c100`).

**Phase 3 acceptance decision:** **PHASE 3 ACCEPTED.** Item A **PASS** (company laptop, `66938d5`, separate DB; planning code unchanged through `5f187e7`), Item B **PASS** (personal laptop, `158786c`, `$0.000241` + `1` free Tavily credit; research/synthesis code unchanged through `5f187e7`), and Item C **PASS** (personal laptop, `5f187e7`, `$0.000735`, independent `unittest` exit `0`, owner-authorized patch apply + live rollback + bit-for-bit original SHA-256 restore + restart persistence verified). Phase 3 is **closed**; **Phase 4** is the next eligible implementation phase (**not started**).

> [!IMPORTANT]
> **Current status (`2026-12-25`, commit `5f187e7`):** All mandatory live qualifications, the offline gate (**`1,419 passed, 0 failed, 1 skipped`** in `775.23 s`), Path B conservative settlement of `f55a6cde`, DB/vault/budget reconciliation (`36 SETTLED` = **`6,710` µUSD measured** + **`3,397` µUSD owner-approved conservative max** = **`10,107` µUSD** / `$0.010107`, **`0` open holds**), and restart persistence passed. Evidence from the two laptops is kept strictly separate. All prior sections (Sections 1 to 14), including earlier failures, corrections, and skips, are preserved verbatim as historical records.

> [!NOTE]
> **Final code review (2026-12-24):** Section 9 records a source-level review made after the first
> version of this report. It found and fixed defects that the first pass had reported as working.
> Where Sections 2 to 5 differ from Section 9, Section 9 is correct.

---

## 1. Host Baseline Reconciliation (Company vs. Personal Laptop Kept Strictly Distinct)

| Attribute | Company Laptop (`452f689`, 2026-12-24, before Section 10) | Commissioned Personal Laptop (snapshot from the P3-05E live record, 2026-12-23T19:16Z; not re-checked since) |
| --- | --- | --- |
| Workspace path | `C:\Users\ahmad.hassan\Desktop\AI-Assistant` | `D:\AI-Assistant` |
| Git branch / HEAD | `feature/P2` @ `452f689` | `3d2db13` (prior to `452f689` commit) |
| Frontend bundle | Angular Studio v3.1 (`473.91 kB` / `styles` `72.46 kB`) | Angular Studio v3.1 |
| SQLite schema | `v5` (`PRAGMA integrity_check = ok`) | `v5` (`integrity = ok`, `fk = 0`) |
| `2026-12` settled spend | **`112` µUSD** across **`3` `SETTLED` reservations** | **`3,934` µUSD** across **`26` reservations** |
| Open budget holds | **`0`** | **`0`** |
| Conversations stored | **`7`** | Separate DB (not present here) |
| Owner vault (`assistant.db.owner.db`) | **Real existing vault (`28,672` bytes) — untouched** | Temporary test vault (`owner.db` confirmed absent pre-run in `P3_05E_LIVE_ACCEPTANCE.md` and deleted post-run) |
| Codex runtime / enforcer | **Not installed** (`vendor\codex\rust-v0.179.0\codex.exe` & `CodexPolicyEnforcer.exe` absent) | Commissioned (`rust-v0.179.0`, WFP sublayer `65532`) |
| Port `8000` at finish | **Free** (`Studio lp` stopped gracefully via `ap-stop` with owner approval) | Free (per `P3_05E_LIVE_ACCEPTANCE.md`) |

---

## 2. Offline Functional Improvements Completed

### 2.1 Intelligent Planning Reliability (Section 3)
- Updated [`src/ai_assistant/api/plan_contract.py`](../../src/ai_assistant/api/plan_contract.py):
  - Added `_example(allowed)` generating a compact valid JSON example restricted strictly to `plan.allowed`.
  - Refined `prompt(plan)` to state explicitly: the top-level and step keys, their types and limits, every graph rule that `accept()` enforces, and the embedded valid JSON example.
  - Revised in the final review (9.1). The prompt leaves `373` bytes for the objective when every capability is allowed and `429` without coding, within DeepSeek Flash's `1,792`-byte limit. Longer objectives are refused before any paid request.
  - Retained strict `accept()` / `edit()` validation with **zero silent repair**.
- Extended [`tests/unit/test_plan_contract.py`](../../tests/unit/test_plan_contract.py): replayed all 4 defects from the P3-05E rejected DeepSeek reply (`intent` > 60 chars, disallowed `"code"`, string `"evidence"`, local `depends_on: [0, 1]`) both combined and individually; verified embedded examples parse and pass `accept()` across multiple `allowed` sets; verified optional fields omitted vs present and `status == "pending"` (zero auto-execution).

### 2.2 Research Evidence Quality (Section 4)
- Updated [`src/ai_assistant/retrieval/network.py`](../../src/ai_assistant/retrieval/network.py) (`_SafeHtmlExtractor`):
  - Tag-matched skip stack stripping `<script>`, `<style>`, `<noscript>`, `<template>`, `<svg>`, `<nav>`, `<footer>`, `<aside>`, `<button>`, `<select>`, boilerplate ARIA roles (`navigation`, `contentinfo`, `search`, `complementary`), and doc-chrome classes (`sphinxsidebar`, `related`, `breadcrumb`, `toctree-wrapper`, etc.).
  - **Preserved `<header>`** when it contains meaningful article content.
  - Preferred `<main>` / `<article>` / `role="main"` / `<section id="pep-content">` / Sphinx `document`/`body` content when cleaned length `>= 120` chars, falling back cleanly for minimal HTML fixtures.
  - Kept `<dt>`/`<dd>` key-value metadata readable on single lines (e.g., `Author: Eric Traut`) and preserved `<pre>` code-block newlines and bounded leading indentation (up to 8 spaces).
- Updated [`src/ai_assistant/retrieval/search.py`](../../src/ai_assistant/retrieval/search.py):
  - Section-aware `chunk_document()` flushing cleanly at blank-line/heading boundaries when `>= 55%` full while preserving exact `ExcerptLocation` provenance and `<= max_excerpt_chars`.
  - Metadata-demoting, technical-prose/code-aware `score_chunk()` (`re.MULTILINE` `_CODE_HINT` matching real `def`/`class`/`type =`/`import`/generic `[T]`/`->` syntax without false-matching English prose like `"type aliases"`).
  - Official-documentation boost (`docs.python.org`, `peps.python.org`, `typing.python.org`, etc.), substantive-only `external_browser` bonus (metadata blocks never boosted), and deterministic exact/substring/Jaccard (`>= 0.80`) near-duplicate removal with canonical URL normalization.
- Updated [`src/ai_assistant/api/services.py`](../../src/ai_assistant/api/services.py) (`fitting_citations()`): greedy ranked accumulation so smaller later citations can still fit when an earlier oversized excerpt exceeds the model wire limit.
- Added [`tests/unit/test_research_quality.py`](../../tests/unit/test_research_quality.py) (now `21` cases): realistic PEP 695 HTML + header-only article + metadata demotion + dedupe + official-docs preference + DeepSeek `1,792`-byte wire fit + honest `insufficient` reporting. Updated [`tests/integration/test_research_synthesis.py`](../../tests/integration/test_research_synthesis.py) to use 6 distinct PEP 695 paragraphs in `test_oversize_evidence_denied_and_emergency_stop_clears_evidence` (since Jaccard dedupe rightly collapsed the old repetitive fixture) and to wait deterministically for `#budget-summary` updates in the Chromium synthesis test.
- All network, origin, pinned-IP, redirect, TLS, injection-defense, and provenance SHA-256 limits remain unchanged.

### 2.3 Operational Usability & Toast Overlap Fix (Section 5)
- Preserved Studio v3.1 Cloud Blue & Soft Iris + Midnight Iris themes without redesign.
- Toasts now sit in the page flow directly below the topbar at every width (9.1). The first pass used a fixed bottom-right overlay, which covered the Send button.
- Draft preservation verified in `ConversationStore.sendMessage()`, `WorkflowComponent.preview()`, and `ResearchStore.runPublicResearch()` (drafts cleared only on accepted completion).
- **Real headless Chromium verification** ([`test_toast_layout_p306.py`](../../tests/integration/test_toast_layout_p306.py), production build, disposable database). The test compares a visible toast with every visible input, select, button and link, including disabled ones, on `/chat` and `/research`:

| Viewport | Controls covered | Horizontal overflow | Screenshot |
| --- | ---: | ---: | --- |
| Desktop `1440×900` | `0` | `0 px` | [`01-desktop-1440-chat-toast.png`](../frontend/assets/screenshots/p3-06/01-desktop-1440-chat-toast.png) |
| Tablet `768×1024` | `0` | `0 px` | [`02-tablet-768-research-toast.png`](../frontend/assets/screenshots/p3-06/02-tablet-768-research-toast.png) |
| Mobile `390×844` | `0` | `0 px` | [`03-mobile-390-chat-toast.png`](../frontend/assets/screenshots/p3-06/03-mobile-390-chat-toast.png) |

---

## 3. Performance Investigation & Optimization (Section 6)

**Root cause identified before editing:** `Worker.run()` looped every `50 ms` (`20 Hz`), spawning a task and executing 3 separate synchronous `Database.read()` calls per tick — each opening a fresh `sqlite3.connect("...?mode=ro")` connection with 5 PRAGMAs — even when zero tasks or approvals existed (**`28.14` SQLite reads/sec continuously while idle**).

**Optimization implemented:**
- Added thread-safe `register_wake` / `unregister_wake` / `wake` on `ExecutionGate` ([`src/ai_assistant/runtime/gate.py`](../../src/ai_assistant/runtime/gate.py)), invoked from `Database.write()` post-commit ([`src/ai_assistant/storage/database.py`](../../src/ai_assistant/storage/database.py)), `ExecutionGate.signal()`, and `ExecutionGate.track()` completion.
- Combined the 3 idle queries into a single `_snapshot()` read inside [`src/ai_assistant/runtime/worker.py`](../../src/ai_assistant/runtime/worker.py), sleeping up to `30s` when no open planner tasks or pending approvals exist (`0.1s` when open tasks/approvals exist to keep fake-clock deadline expiry responsive) while waking in `<1 ms` on any durable mutation, cancellation, or Emergency Stop.

> The CPU and memory figures below were measured before the final review. The review changed only which lock guards the wake-up list, and the idle-read test still passes. The 300 s runs were not repeated.

### Before vs. After 5-Minute Steady-State Measurements (Company Laptop, Disposable WAL DB)

| Metric | Baseline (`452f689`) | After Optimization | Change |
| --- | ---: | ---: | ---: |
| 5s SQLite idle read probe | **`28.14 / s`** (`141` reads, `0` writes) | **`0.00 / s`** (`0` reads, `0` writes) | **`-100%`** |
| Startup to `/health` | `5.951s` | `4.280s` | **`-28.1%`** |
| Owner sign-in latency | `0.768s` | `0.707s` | `-7.9%` |
| Graceful shutdown latency | `0.606s` | `0.720s` | `+0.114s` |
| **Phase A — 300s idle, NO browser** | | | |
| Backend CPU (% of 1 logical core) | **`12.55%`** (`37.6563s`) | **`0.22%`** (`0.6562s`) | **`57×` lower (`-98.2%`)** |
| Backend WS avg / max / peak MiB | `116.25` / `116.47` / `116.47` | `115.55` / `115.78` / `115.80` | `-0.70` MiB avg |
| Backend Private avg / max MiB | `96.22` / `96.30` | `95.36` / `95.44` | `-0.86` MiB avg |
| Backend threads (min–max) | `13–17` | `13–16` | `-1` max |
| HTTP requests in 300s | `0` | `0` | unchanged |
| **Phase B — 300s idle, Chromium open on `/chat`** | | | |
| Backend CPU (% of 1 logical core) | **`11.96%`** (`35.8906s`) | **`0.27%`** (`0.7969s`) | **`44×` lower (`-97.7%`)** |
| Backend WS avg / max / peak MiB | `119.60` / `119.82` / `119.84` | `118.99` / `119.21` / `119.23` | `-0.61` MiB avg |
| Backend Private avg / max MiB | `97.78` / `97.99` | `97.04` / `97.23` | `-0.74` MiB avg |
| Backend threads (min–max) | `13–21` | `13–20` | `-1` max |
| Chromium CPU (% of 1 core, separate) | `1.47%` (`4.4063s`) | `1.55%` (`4.6563s`) | flat noise |
| Chromium WS avg / max MiB (separate) | `512.92` / `698.96` | `505.83` / `692.81` | flat |
| Chromium Private avg / max MiB (separate) | `219.42` / `348.40` | `214.86` / `330.15` | flat |
| Chromium procs / threads | `8–15` / `176–278` | `8–15` / `176–278` | unchanged |
| HTTP requests in 300s | `5` (`GET /api/v1/account/devices`) | `5` (`GET /api/v1/account/devices`) | unchanged (60s passive check) |

*(Reference personal-laptop P3-05E 30s baseline was `10.07%` idle CPU, `136.39 MiB` peak WS, `115.23 MiB` peak private — re-measurement on the personal laptop is part of final confirmation.)*

- **Extended-session soak test** ([`tests/integration/test_extended_session.py`](../../tests/integration/test_extended_session.py)): **PASS** — 25 cycles of chat creation, mock turns, workflow preview/cancel, and status checks verified `<= 5` idle SQLite reads in `1.2s`, `< 8 MiB` heap growth, bounded thread count, and `0` open budget holds.

---

## 4. Portability & Capability Gates (Section 9)

- Updated [`src/ai_assistant/runtime/doctor.py`](../../src/ai_assistant/runtime/doctor.py): when `HYBRID_PROFILE` is unset, `ap-doctor` now records `modes["ap-hp"] = {"ready": False, "configured": False, ...}` and status `warn` instead of failing healthy cloud mode (`ap-clp`). Malformed `HYBRID_PROFILE` still returns `fail` and `healthy=False`.
- Verified live via `ap-doctor`: **`Healthy: True`**, `project_root`, `ambient_env`, `env_acl`, `env_encoding`, `env_syntax`, `mode_ap-mp`, `mode_ap-clp`, `mode_ap-hp`, `database_schema (v5, quick_check=ok)`, and `port_8000 (free)` all `[OK]`.
- Added unit tests in [`tests/unit/test_config.py`](../../tests/unit/test_config.py) (all passed).
- Unchanged gated capabilities remain safely blocked: unqualified coding agents, Direct production, Ollama LPAC commissioning, OS-isolated external Chromium, physical voice (`VOICE-02`), remote listeners / PWA (Phase 4).

---

## 5. Consolidated Offline Regression Results (Section 8, final code)

| Check | Exact result |
| --- | --- |
| Ruff lint / format | `All checks passed!` / `199 files already formatted` |
| Mypy | `Success: no issues found in 123 source files` |
| Offline lock | `Resolved 93 packages` |
| Angular typecheck / tests / build | Exit `0` / `19` files, `57` tests passed / no warnings (`473.91 kB`, styles `72.46 kB`) |
| Full pytest with Chromium | **`1,201 passed, 18 skipped, 0 failed`** (`1,219` collected), no reruns |

Port `8000` was free before and after. The suite ran once, as three disjoint parallel shards that
together match the full collection: native and fixed-port `411 passed, 12 skipped` (`444 s`),
browser `65 passed, 6 skipped` (`524 s`), remainder `725 passed` (`390 s`).

**Skips (all host-dependent):** `13` need the pinned `codex.exe`, `CodexPolicyEnforcer.exe` or the
Windows SDK. `5` need the symbolic-link privilege (`WinError 1314`).

**Earlier run (superseded):** `1,178 passed, 4 failed, 18 skipped`. See 9.2 for those failures.

---

## 6. Section 7 Live Qualification Status (Personal Laptop Required)

| Item | Status on This Company Laptop | Authorized Bounds for Commissioned Personal Laptop |
| --- | --- | --- |
| **Item A** — Corrected intelligent planning | **NOT EXECUTED (`$0.00`)** | `1` DeepSeek Flash nonthinking request, `<= 2,048` in / `512` out tokens, `<= $0.001229`, `0` retries/fallback; verify accepted valid editable plan with zero auto-execution |
| **Item B** — Substantive grounded research | **NOT EXECUTED (`$0.00`)** | `1` free Tavily credit, `<= 2` guarded HTTPS fetches, `1` DeepSeek synthesis request, `<= 2,048` in / `512` out tokens, `<= $0.001229`, `0` retries; verify substantive code/prose excerpts win `[src-1]` (not metadata only) |
| **Item C** — Connected live coding orchestration | **NOT EXECUTED (`$0.00`, Codex uncommissioned here)** | Existing commissioned Codex CLI (`rust-v0.179.0`, WFP `65532`), `<= 3` broker reqs, `<= 20,000` in / `1,000` out tokens, `60s` agent / `30s` verify, `<= $0.05`, `0` retries, reject/revoke patch (zero real patch apply) |
| **Combined Cap** | **`$0.00` spent here** | `<= 2` DeepSeek reqs, `<= 3` Codex broker reqs, `<= 1` free Tavily credit, `<= $0.052458` |

---

## 7. Security Review & Changed Files

- **Security:** Default deny preserved; zero model-generated shell commands; zero silent repair of invalid plans; SSRF/IP-pinning/TLS/redirect/injection defenses untouched; strict CSP (`style-src 'self'`, `font-src 'self'`, `0` violations); `.env` never read; `data/assistant.db` and `data/assistant.db.owner.db` untouched; zero new dependencies, zero DB migrations, zero Git commits/pushes.
- **Changed / added files:**
  - Backend: `src/ai_assistant/api/plan_contract.py`, `src/ai_assistant/api/services.py`, `src/ai_assistant/retrieval/network.py`, `src/ai_assistant/retrieval/search.py`, `src/ai_assistant/runtime/doctor.py`, `src/ai_assistant/runtime/gate.py`, `src/ai_assistant/runtime/worker.py`, `src/ai_assistant/storage/database.py`
  - Frontend: `frontend/src/styles/_primitives.scss`, `frontend/src/app/layout/app-shell.component.ts` (+ rebuilt `frontend/dist/ai-assistant/`)
  - Tests: `tests/unit/test_config.py`, `tests/unit/test_plan_contract.py`, `tests/unit/test_research_quality.py` *(new)*, `tests/integration/test_extended_session.py` *(new)*, `tests/integration/test_worker_wakeup_p306.py` *(new)*, `tests/integration/test_toast_layout_p306.py` *(new)*, `tests/integration/test_browser_chat.py`, `tests/integration/test_research_synthesis.py`
  - Screenshots: `docs/frontend/assets/screenshots/p3-06/` *(3 PNGs, new)*
  - Docs: `docs/phase-3/P3_06_FINAL_ACCEPTANCE.md` *(new)*, `docs/08_ROADMAP_AND_GATES.md`, `docs/phase-3/P3_05E_ACCEPTANCE.md`, `docs/phase-3/P3_05E_LIVE_ACCEPTANCE.md`

---

## 8. Acceptance Decision & Next Steps

- **Decision:** **`OFFLINE READY — PENDING PERSONAL-LAPTOP LIVE QUALIFICATION (ITEMS A, B, C)`**.
- **Phase 4 prerequisites:** Pull these changes onto the commissioned personal laptop (`D:\AI-Assistant`), rebuild Angular Studio v3.1, re-verify idle CPU briefly, execute bounded Section 7 Items A, B, and C under fresh interactive consent/`R3` approvals, confirm `0` open holds and clean `data/assistant.db`, and record final Phase 3 sign-off.

---

## 9. Final Code Review

### 9.1 Defects found and corrected

| Area | Defect | Correction |
| --- | --- | --- |
| Research | Any nested `</div>` ended the main article. On Sphinx sites such as `docs.python.org`, everything after the first code block was lost. | Nested elements are counted, so the article ends at its own end tag. |
| Research (security) | Parsing time was quadratic for hostile nesting. A 200 KB page took about 5 s. | Constant work per tag. The same page takes about 0.25 s. |
| Research | Highlighted code lost spaces (`type Point` became `typePoint`), and prose kept source indentation that used up the evidence budget. | Spaces are kept inside `<pre>` and collapsed elsewhere. |
| Research | Pages wrapped in one `<form>` produced no text. | Forms are no longer skipped. Search forms still are, by role. |
| Research | Prose starting with words such as "PEP", "Type" or "Note:" was demoted as metadata. | Metadata labels need a colon or must fill the line. Sentences are not key/value pairs. |
| Research | The official-site preference missed `www.sqlite.org` and `www.rfc-editor.org`. Duplicate removal compared every candidate pair. | `www.` is accepted. Comparison stops at the result limit. |
| Planning | The prompt left out rules that `accept()` enforces, and offered `workspace_id` and `cost_micro_usd`, which a model can only guess. Either could waste the single Item A request. | All graph rules are stated and the two fields are no longer offered. Validation is unchanged. |
| Worker | Every storage commit waited for the execution lock, which added a new lock-order dependency. | Wake-ups use their own lock. |
| Frontend | Toasts covered the Send button at all three widths, and a form field on mobile. | Toasts are in the page flow. |
| Frontend | On tablets the research card badge overlapped its title and icon. | Wide header actions wrap. |
| Diagnostics | `ap-doctor` pointed to a document that does not exist. | Points to `README.md`. |
| Report | The three linked screenshots did not exist. | Captured from the final build. |

### 9.2 Earlier test failures

- **Research fixture:** the change is legitimate. The old paragraphs were near-identical and duplicate removal correctly merged them. The size assertion was not weakened.
- **Three browser startup timeouts:** not reproduced, and the original cause is **not proven**. Listener startup took about 5 to 7 s, mostly imports, against a 30 s limit, so machine load is the likely cause. All three passed first time in the final run with three shards competing for the machine. No timeout, retry or sleep was added to them.
- The harness hid one possibility: a crashed listener also looked like a timeout. It now fails at once with the exit code and error output.

### 9.3 Reviewed without further defects

- **Worker:** new tests cover wake-ups from other threads, concurrent submissions, Emergency Stop and reset, deadline expiry without a write, shutdown and listener removal. The lock test fails against the previous code.
- **Integration:** the Chat, Planning, Research, Synthesis and Coding flow, separate approvals, persistence and restart recovery pass in Chromium with synthetic providers and a simulated coding agent.
- **Boundaries:** the diff does not change authentication, budget enforcement, network admission, IP pinning, TLS or redirect rules. Launcher tests pass on PowerShell 5.1 and 7. No machine path was added to source code.

### 9.4 Known limits

- Near-duplicate removal compares word sets, so two passages that differ only by a word such as "not" can be merged.
- Real provider behavior with the revised prompt and real pages is unverified until Items A and B run.

### 9.5 Git readiness

`HEAD` matches the local `origin/feature/P2` reference (no fetch was made). `.env`, `data/`, `vendor/`, `workspace/` and `frontend/dist/` are
ignored. Only synthetic keys appear in the changed tests. No database, owner vault or commissioning
record is included. The review fixes are **not staged**: the index still holds the earlier version,
so stage all changes and the new files before committing.

---

## 10. Company-Laptop Live Qualification (`2026-12-24`, commit `66938d5`)

**Host:** Company laptop (`ICOMM-AHMAD-HAS`, `C:\Users\ahmad.hassan\Desktop\AI-Assistant`, `feature/P2` @ `66938d56b590dd5bdecea87d5b99fbeafb42b512`, clean tree, source frozen throughout).
**Owner Authorization:** `YES` (external DeepSeek/Tavily APIs permitted on this company laptop for synthetic/public data only).
**Session Decision:** **`INCOMPLETE`** *(Item A **`PASS`**, Item B **`FAIL`** [quality failure, safe, zero retries], Item C **`BLOCKED ON THIS HOST: run on the commissioned personal laptop`**).* Phase 3 is **not** declared accepted in this session.

> **Host separation:** All records in this section are **company-laptop evidence only** and are never merged with or presented as personal-laptop evidence.

### 10.1 Stage 1 Preflight (`$0.00`, source frozen)

| Check | Exact Result |
| --- | --- |
| Git SHA / status | `feature/P2` @ `66938d56b590dd5bdecea87d5b99fbeafb42b512` (clean) |
| Verified SQLite backup (`Connection.backup()`) | `assistant-backup-p306-company-20261224.db` (`307,200` B, SHA-256 `18bfc95e5dbc1bdc56fac67e0429780a77e5a7e2e53e8ef3d748d518dcc75600`, schema `v5`, `integrity=ok`, `fk_violations=0`, `3` reservations, `112` µUSD, `0` holds) |
| Owner vault pre-session | Exists, `28,672` B, SHA-256 `02c076ed08b800afbe1656520c19380cf055afa9f19ef5e9142acf8625e55417` |
| `ap-doctor` & port `8000` | `Healthy: True` (all checks `[OK]`, `port_8000` free) |
| Angular Studio v3.1 | `typecheck` exit `0` · **`19/19` files, `57/57` tests passed** · prod build **`473.91 kB`** (`styles` `72.46 kB`, `0` warnings) |
| Focused Python tests (live dispatch off) | **`92 passed in 19.51s`** (`test_plan_contract.py`, `test_research_quality.py`, `test_worker_wakeup_p306.py`) |
| Full regression (reused for `66938d5`) | **`1,201 passed, 18 skipped, 0 failed`** |
| Official DeepSeek Flash pricing check | Matches `profiles.py` (`$0.30/1M` input miss, `$0.006/1M` cache hit, `$1.20/1M` output peak; expiry `2027-01-01T00:00:00Z` valid) |
| Item A prompt wire bytes | `1,319` wire bytes (`+200 = 1,519 <= 1,792`) without `code`; `1,375` (`+200 = 1,575 <= 1,792`) with `code` |

### 10.2 Stage 2 Live Items (Owner signed in and clicked every consent personally)

#### Item A — Live Intelligent Planning: **`PASS`**
- **Workflow ID:** `72a8abd2-1499-44c6-8d6d-fa2c494db07d` (`workflow_planning_applied` @ rev `4`).
- **Reservation / Provider Request ID:** `c22c8a8f-56e8-4dab-a9d8-c084f12ed87f` / `d03724fe-78dd-456f-a975-bb19997ad57c` (`deepseek / deepseek-flash`).
- **Usage / Cost / Duration:** `295` input / `0` cached / `262` output / `0` reasoning → **`403` µUSD (`$0.000403`**, `32.8%` of `$0.001229` cap), `SETTLED`, `8.294s`, `0` open holds.
- **Contract verification:** `accept()` accepted DeepSeek's raw JSON with zero repair: `intent: "inspect_research_plan"` (`21 <= 60` chars), `capabilities: ["retrieve", "research", "synthesize"]` (no disallowed `"code"`), valid `evidence` arrays (`["workspace"]`, `["public"]`, `["workspace", "public"]`), valid 0-based `depends_on` (`[]`, `[]`, `[]`, `[0, 1, 2]`). Zero auto-execution (stayed `preview` for `151s` until manual start).
- **Owner edit & save verification (`$0.00`):** After cancelling `72a8abd2` (`workflow_cancelled` rev `10`), owner clicked **Continue as a new plan** (`50552a87-8eef-4aa0-a0c9-4250dbbe59ec`), edited a step, and saved (`workflow_edited` rev `2`, `status: preview`, `reason: "Edited by owner. Review before starting."`, all 3 steps `pending`).

#### Item B — Live Connected Research & Grounded Synthesis: **`FAIL` (Quality Failure — Safe, Zero Retries)**
- **Workflow ID:** `587f4d64-d971-41e6-b96a-22c36969b791` (`completed` rev `8`).
- **Tavily free-tier research:** Verified `Researcher` (`995` remaining, `paygo_limit: 0`, `paygo_usage: 0`). Single-use auth `5aee53bb-5ac3-42b8-a158-b78200d2f8db` (`digest: 1cee8694...`): `search_req: 1`, `https_req: 2`, `credits_settled: 1`, `credits_uncertain: 0`, `bytes: 25,438`, `micro_usd: 0`, `3.357s`.
- **Automatic citation transfer:** `workflow_evidence_joined` linked `3` verified citations (`[src-1]` `https://peps.python.org/pep-0695`, `[src-2]` `https://peps.python.org/695`, `[src-3]` `https://peps.python.org/pep-0695/`).
- **Separate DeepSeek synthesis:** Consent `e83326e8-6119-41a3-8bde-a6eaf2a65471` (`sources: 2`: `[src-1]`, `[src-2]`), reservation `fb4f5143-a2bd-4e49-b164-89e7417d5959`, provider request ID `88f1dd1d-a604-4201-bcdc-a2c51ce7ba07`, `347` input / `0` cached / `106` output / `0` reasoning → **`232` µUSD (`$0.000232`**, `18.9%` of `$0.001229` cap), `SETTLED`, `1.287s`, `0` open holds.
- **Verbatim cited answer:**
  > The retrieved sources only show the title and a small “Summary Examples” excerpt of PEP 695; they do not explain the new syntax itself. From that excerpt, the documentation shows the older approach using `TypeVar`, covariance and a `str` bound, and `Generic[_T_co]` in a class definition, but it does not state the corresponding PEP 695 syntax [src-1][src-2]. A synthesis of PEP 695’s actual type-parameter syntax cannot be supported from the available data.
- **Claim-by-claim audit:** Every claim matches `[src-1]`/`[src-2]` verbatim (`0` unsupported claims, `0` hallucinations).
- **Why FAIL (root cause, no retry):** (1) Tavily returned two near-duplicate "before PEP 695" snippets from `/pep-0695` (`[src-1]`) and `/695` (`[src-2]`, where stripped spaces like `fromtypingimport` / `classClassA` / `defmethod1` bypassed both URL-equality and Jaccard `>= 0.80` dedupe); (2) both snippets outranked the fetched page (`[src-3]`) because the verbose query matched title words; (3) both redundant snippets filled DeepSeek's `1,792`-byte wire guard, excluding `[src-3]` (which itself was a late-page syntax-error/mangling chunk rather than the core `[T]` syntax section).

### 10.3 Stage 3 — Item C Readiness (Read-Only; Zero Codex Runs)

**Status:** **`BLOCKED ON THIS HOST: run on the commissioned personal laptop`**.

| Prerequisite | Expected | Found on Company Laptop | Needs Admin? | Needs IT Approval? |
| --- | --- | --- | --- | --- |
| `vendor\codex\rust-v0.179.0\codex.exe` | Present, SHA-256 `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213` | **Missing** (`CODEX_EXE_UNTRUSTED:EXECUTABLE_UNREADABLE`) | No (file drop) | **Yes** (unapproved third-party binary) |
| `vendor\codex-policy-enforcer\CodexPolicyEnforcer.exe` | Present, SHA-256 `dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21` | **Missing** (`WFP_ENFORCER_MISSING`) | No (file drop) / **Yes** to build/install | **Yes** |
| `data\codex-wfp-host-policy.json` & live attestation | Present, `eligible: true`, `wfp_verified: true` (`0xFFFC` / `65532`) | **Missing**; live `verify_codex_runtime_attestation` returns `eligible: false`, `wfp_verified: false` | **Yes** (BFE/WFP `Install` mode) | **Yes** (host firewall/WFP policy change) |
| Windows SDK & MSVC | Windows SDK `10.0.26100.0` + MSVC `cl.exe` | **Missing** (`Windows Kits\10\Include` absent, `vswhere.exe` absent, `cl.exe` not in `PATH`) | **Yes** (installer) | **Yes** (software installation) |
| Port `49871` (checked without binding) | Unused (`127.0.0.1:49871`) | **Free** (`Get-NetTCPConnection` returned no listener) | No | No |
| `scripts/Commission-CodexIsolation.ps1` | Read-only review only (not executed) | Reviewed: `Plan` non-elevated; `Preflight`/`Install`/`Rollback` require Administrator; touches WFP provider `...5711`, sublayer `...5712`, `LoopbackExempt`, and `icacls` | **Yes** (non-`Plan` modes) | **Yes** |

**Verified app-enforced broker limit mismatch (`src/ai_assistant/coding/workflow.py:101-103`, `broker.py`):** The application enforces **`MAX_REQUESTS = 4`**, **`MAX_INPUT_TOKENS = 24,576` PER REQUEST**, and **`MAX_OUTPUT_TOKENS = 1,024` PER REQUEST** (`$0.05` total spend cap), **not** 3 requests with aggregate token caps.

### 10.4 Stage 4 — Post-Worker-Lock Performance (`66938d5`) & Closing Checks

Disposable WAL DB outside the repository (`scratch/profile_p306.py`):

| Metric | Baseline (`452f689`) | Pre-Lock Fix | Post-Lock Fix (`66938d5`) |
| --- | ---: | ---: | ---: |
| 5s SQLite idle read probe | `28.14 / s` (`141`) | `0.00 / s` (`0`) | **`0.00 / s` (`0` reads, `0` writes)** |
| **Phase A — 300s idle, NO browser** | | | |
| Backend CPU (% of 1 logical core) | `12.55%` (`37.66s`) | `0.22%` (`0.66s`) | **`0.23%` (`0.6874s`)** |
| Backend WS avg / max MiB | `116.25` / `116.47` | `115.55` / `115.78` | **`116.53` / `116.93`** |
| Backend Private avg / max MiB | `96.22` / `96.30` | `95.36` / `95.44` | **`98.23` / `98.48`** |
| **Phase B — 300s idle, Chromium on `/chat`** | | | |
| Backend CPU (% of 1 logical core) | `11.96%` (`35.89s`) | `0.27%` (`0.80s`) | **`0.22%` (`0.6719s`)** |
| Backend WS avg / max MiB | `119.60` / `119.82` | `118.99` / `119.21` | **`119.24` / `119.66`** |
| Backend Private avg / max MiB | `97.78` / `97.99` | `97.04` / `97.23` | **`99.32` / `99.53`** |
| Chromium CPU (% of 1 core, separate) | `1.47%` (`4.41s`) | `1.55%` (`4.66s`) | **`2.64%` (`7.9219s`)** |
| Chromium WS avg / max MiB (separate) | `512.92` / `698.96` | `505.83` / `692.81` | **`516.57` / `770.18`** |
| Chromium Private avg / max MiB (separate) | `219.42` / `348.40` | `214.86` / `330.15` | **`227.75` / `483.07`** |
| HTTP requests in 300s (Phase B) | `5` (`GET /api/v1/account/devices`) | `5` | **`5`** |

*(Note: Phase A ran in `task-1043` before a transient 15s `DevToolsActivePort` timeout; Phase B ran immediately after bumping the scratch launcher wait to 30s in `task-1049`. Startup `5.383s` / `7.265s`, sign-in `1.244s`, graceful shutdown `0.560s` [`ap-clp` live `3.202s`].)*

**Restart persistence & final ledger reconciliation:**
- After `ap-stop` + `ap-clp` restart + `ap-stop`: all `3` workflows (`72a8abd2` `cancelled`, `587f4d64` `completed`, `50552a87` cleanly marked `interrupted` by `workflow_restart`) and all `6` today's messages persisted; **`0` replayed requests, approvals, or tasks**.
- `data/assistant.db`: schema `v5`, `PRAGMA integrity_check = ['ok']`, `PRAGMA foreign_key_check = 0`, **`0` open/uncertain holds**, **`5` `SETTLED` reservations** totaling **`747` µUSD (`$0.000747`)** in `2026-12` (`$27` ceiling / `$3` reserve unchanged). Session spend: **`635` µUSD (`$0.000635 <= $0.002458` cap)** — `403` µUSD (`d03724fe-78dd-456f-a975-bb19997ad57c`) + `232` µUSD (`88f1dd1d-a604-4201-bcdc-a2c51ce7ba07`).
- `data/assistant.db.owner.db`: preserved intact (`28,672` B, `PRAGMA integrity_check = ['ok']`, SHA-256 `90e3bdf3c8f550a99e8cb7e7a098b5603814ceb426a6d61000de85588175` **[truncated and invalid: 60 characters, see 11.5]** reflecting normal owner sign-in session update; never deleted or re-enrolled). Port `8000` is **free**.

## 11. Offline Corrections Before the Personal-Laptop Run (2026-12-24)

**Host:** Company laptop only, `feature/P2`, uncommitted changes on top of `66938d5`. No provider, Tavily, public web or Codex call was made, and nothing ran elevated. Spend: `$0.00`. Nothing here is personal-laptop evidence.

### 11.1 Item B: research evidence

The Section 10 diagnosis was correct, with these additions:

- The two snippets were recovered from the stored chat message and match their recorded hashes (`e85fe60b...`, `8f3ee8f8...`). The offline page text is a reconstruction, because the original page was not stored.
- Only one page was fetched. The records show one fetched page and two skipped addresses, so the second HTTPS request was a redirect.
- A fetched page at the 32,768-character extraction limit exceeded the byte limit once its title was added, and was silently dropped. It is now shortened to whole lines.

Corrections in `retrieval/search.py`, `retrieval/sources.py`, `retrieval/browser_adapter.py` and `api/services.py`:

- Copies that differ only in layout, or that contain one another, are merged. Passages that differ in negation, numbers, versions, signs or code are kept apart. This closes the "not" limit in Section 9.4.
- The more readable and complete copy is kept, preferring the fetched page, with its own address, lines and hash. Addresses are treated as the same page only when a redirect or a same-origin canonical link was observed.
- Ranking uses the subject of the question, not words such as "official" or "synthesize". Explanations rank above titles, errors, contents lists, changelogs and appendices.
- Evidence is selected for usefulness and coverage within the unchanged 1,792-byte limit. Excerpts stay verbatim.

| Offline replay | Before | After |
| --- | --- | --- |
| Rank 1 | Search snippet, `/pep-0695` | Fetched page, "Specification", lines 27 to 36 |
| Rank 2 | Same snippet with spaces removed, `/695` | Fetched page, "Motivation", lines 1 to 14 |
| Rank 3 | Fetched page, title and metadata | Fetched page, appendix |
| Sent to synthesis | Both snippets, 1,672 bytes | The syntax explanation, 1,283 bytes |

### 11.2 Item C: Codex run limits

The old code admitted 96,000 input and 4,096 output tokens in one run. The limits are now defined once, in `coding/limits.py`, and are used by the dry run, the approval, the broker, the final verification and the UI.

| Limit | Value |
| --- | ---: |
| Requests per run | 3 |
| Input per request (estimate) | 24,576 |
| Input per run: settled + in flight + next estimate | 30,000 |
| Actual input per run | 20,000 |
| Output per run, reasoning included | 1,000 |
| Time per run | 60 s |
| Spend per run | `$0.05` |

- Checking and reserving happen under one lock, so simultaneous requests cannot pass together.
- Reaching 20,000 actual input tokens denies further requests. Exceeding the input or output total means the run cannot pass or offer a patch.
- The output cap is always sent, reduced to what remains.
- A successful reply without usage data, or a failure while recording usage, is held as uncertain, and the run cannot pass.
- An approval is bound to its limits. If they change, it is revoked with `LIMITS_CHANGED`.
- Replay of the P3-04B sizes: all three requests were admitted (16,987 input and 232 output tokens in total), and a fourth was denied.

Isolation, WFP, attestation and the token estimator are unchanged. This replaces the limits recorded in Section 10.3.

### 11.3 Item A: four dependency lists, three steps

There is no contradiction in the records:

- The stored provider reply has four steps (retrieve, retrieve, research, synthesize) with dependencies `[]`, `[]`, `[]`, `[0,1,2]`.
- **Continue as a new plan** keeps one step per action (`_continue()` in `api/coordinator.py`). The two retrieve steps became one, giving three steps with synthesize depending on `[0,1]`. Running the real function on the stored plan reproduced this.
- Stored workflow `50552a87` has three steps. **Not proven by a record:** its first revision was overwritten by the edit, so the count before the edit is shown by the code only.

Continuing a plan therefore drops the first of two instructions for the same action. This was left unchanged. The planning prompt and contract are also unchanged, so Item A's live pass still applies.

### 11.4 Known limits

- Codex sends no output cap of its own, so an open request reserves the whole output allowance. A second simultaneous request is denied. The P3-04B run was sequential.
- Copies whose lost spaces hide a negation (for example "isnot") are deliberately not merged.
- Searching a maximum-size workspace (64 files of 32 KB) is about 10 to 25% slower and was already close to its 2 s deadline.
- Real pages, search results and Codex behaviour are untested until Items B and C run.

### 11.5 Owner vault hash

The hash in Section 10.4 has 60 characters instead of 64. It is **truncated and invalid**, and the original value cannot be confirmed.

A fresh read-only SHA-256 of `data/assistant.db.owner.db` was taken with the app stopped at `2026-12-24T11:35:49Z` (28,672 bytes, last modified `2026-12-24 15:29:24 +05:00`):

`90e3bdf3c8f550a490a99e8cb7e7a098b5603814ceb426a6d61000de85588175`

This is a new measurement, not the value from the Section 10 session.

### 11.6 Final checks

Run on the final code, with live dispatch disabled and Chromium enabled. No source or test file changed afterwards.

| Check | Result |
| --- | --- |
| Full pytest suite (1,329 tests) | First pass: **1,307 passed, 4 failed, 18 skipped**. The 4 failures passed when rerun |
| Angular | Typecheck passed, 57 of 57 tests passed, production build without warnings (473.91 kB) |
| Ruff lint, mypy (126 files), `uv lock --check --offline`, `git diff --check` | Passed |
| Ruff format | `src` and `tests` passed. `scripts/build_codex_policy_enforcer.py` was already unformatted and was left alone |
| Secret, database and vault files in the change | None |

The suite was run in parts, three of them at the same time, so this is not one uninterrupted clean run. The four failures were time limits reached under that load:

- `test_hw01_benchmark.py::test_host_profile_collection_and_canonical_workloads_are_readonly_and_complete`: a 10 s hardware query timed out.
- `test_hw01_benchmark.py::test_hw01_inspect_cli_outputs_clean_json`: the same query timed out.
- `test_policy_verifier_executable.py::test_standalone_voice_and_direct_bypass_legacy_wfp_and_fail_closed_uncommissioned[voice_ready-voice]`: the verifier was reported unavailable, still a denial. A missed 2 s reply limit is the likely cause, but it was not proven.
- `test_chat_admission_browser.py::test_submission[hybrid]`: the browser fixture timed out waiting for a request.

All three files then passed in full with less running alongside them.

The 18 skips: 7 in `test_codex_p304b.py` and 6 in `test_coding_workflow_p304c.py` need the Codex binary, the policy enforcer or the Windows SDK, which this laptop does not have. 5 in `test_windows_tool_paths.py` need permission to create symbolic links.

**Decision:** ready for the Item B rerun and Item C on the personal laptop, under fresh approvals. Phase 3 is not accepted until both pass.

---

## 12. Commissioned Personal-Laptop Offline Gate, Codex Test Fix, Live Items B & C, and Project Review (`2026-12-24/25`, baseline `e21a853`)

**Host:** Commissioned personal laptop `DESKTOP-3COFRHD`, `D:\AI-Assistant`, branch `feature/P2` @ `e21a85359c00d65da99cb6170909ff294740ac96` (fast-forwarded from `452f689`). All company-laptop evidence in Sections 1–11 remains strictly separate. Detailed initial offline gate report: [P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md](P3_06_PERSONAL_LAPTOP_OFFLINE_GATE.md).

### 12.1 Sync, Backups & Commissioning (Read-Only)

| Check | Exact Result |
| --- | --- |
| Fast-forward sync | `452f6890ecb54d960388a924308eb5452771f1fd` → `e21a85359c00d65da99cb6170909ff294740ac96` (`66938d5`, `eb38171`, `e21a853`) |
| Standalone DB backups (`Connection.backup()`, `DELETE` journal) | `data\backups\pre-p306-sync-2026-12-24.sqlite` (`417,792` B, `v5`, `integrity=ok`, `fk=0`, `26` `SETTLED`, `3,934` µUSD, `0` holds) and `data\backups\pre-item-c-2026-12-24.sqlite` (`434,176` B, `v5`, `integrity=ok`, `fk=0`, `27` `SETTLED`, `4,150` µUSD, `0` holds) |
| `verify_codex_runtime_attestation` | **`eligible: true`**, `blockers: []`, `codex.exe` `rust-v0.179.0` (`a6820f2e...`), `CodexPolicyEnforcer.exe` (`dfa48ee6...`), WFP verified `true`, weight **`65532`**, **`7`** filters, policy digest `6252f5e2...` (matches expected), `clear_action_right: false`, `external_preempting_permits: 0` |
| `tiktoken` offline cache (checked pre-import) | Both files in `%TEMP%\data-gym-cache` verified by SHA-256 (`cl100k_base` `223921b7...`, `o200k_base`/`o200k_harmony` `446a9538...`); 3 encodings loaded offline (`9,789 <= 24,576` on synthetic `27,667` B payload) |
| Reviewed tariff dates | `openai-gpt-6-luna-standard-2026-12` and `deepseek-flash-nonthinking-2026-12` valid until `2027-01-01T00:00:00+00:00` |
| Windows SDK & MSVC | Windows Kits `10.0.22621.0` & `10.0.26100.0`; VS 2022 Community `17.14.36414.22`, MSVC `14.44.35207` (`cl.exe` present) |
| `ap-doctor` (booleans only) | `healthy=True`; `ap-clp`, DeepSeek, Tavily, OpenAI configured; optional `ap-hp` unset (`WARN`) |

### 12.2 Honest Offline Gate, Codex Test Fix & Full-Suite Totals

| Check | Exact Result |
| --- | --- |
| Initial single-process full pytest (`e21a853`, `P104_RUN_BROWSER_FIXTURE=1`, `-rs`, live dispatch off) | **`1,327 passed, 1 failed, 1 skipped`** (`715.13s`, `1,329` collected). Failure: `tests/integration/test_codex_p304b.py::test_real_codex_offline_pricing_calc_qualification_end_to_end` (`AssertionError: assert 1000 == 1024` at line `1302` — stale P3-04B assertion after `eb38171` set `CODEX_RUN_LIMITS.max_total_output_tokens = 1_000` and clamped `broker.py:501`). Skip: `tests/integration/test_real_git_broker.py:42` (`System Git for Windows is installed in Program Files.`) |
| Test fix (`tests/integration/test_codex_p304b.py` only) | Updated per-request assertion to `CODEX_RUN_LIMITS.max_total_output_tokens` (`1,000` req 1, `952` req 2 after `48` used). Zero source changes; zero enforcement weakened |
| Focused Codex rerun (3 files) | **`59 passed, 0 failed, 0 skipped`** (`114.17s`: `test_codex_p304b.py` `16`, `test_codex_limits_p306.py` `37`, `test_coding_workflow_p304c.py` `6`) |
| Static checks & lock | `ruff check src tests` PASS · `ruff format --check src tests` (`202` files) PASS · `mypy` (`126` source files) PASS · `uv lock --check --offline` (`93` packages) PASS |
| Angular (`frontend/`) | `typecheck` exit `0` · `test` **`41` files, `79/79` passed** (`15.77s`) · prod `build` **`474.24 kB`** initial / `117.92 kB` transfer, `0` warnings (`10.164s`). Reused `e21a853` 28-check Chromium audit (`0` CSP, `0` console/log errors, `0` doc/`<main>` overflows, `0` top bar overlaps; noted `/settings` `Appearance` tab past `768 px` `vw`) |
| Post-fix single-process full pytest (`P104_RUN_BROWSER_FIXTURE=1`, `-rs`, live dispatch off, port `8000` free) | **`1,328 passed, 0 failed, 1 skipped`** (`844.24s`, `1,329` collected). **`13/13`** Codex/SDK tests, **`4/4`** earlier company-laptop failures, and **`5/5`** symlink tests passed. Only skip: `tests/integration/test_real_git_broker.py:42` (`System Git for Windows is installed in Program Files.`) |
| 5-minute idle backend (no browser, real interpreter PID `33876`) | **`0.396%` CPU** (`1.1875s / 300.0s`, down **25.4×** from previous `10.07%`), **`106.48 MiB`** avg WS (`107.11` peak), **`89.93 MiB`** avg private, **`0.0333` SQLite reads/s** (`10` reads / `300s`), `0` writes/s, `0` HTTP requests |

*(Note: initial pytest attempt with `-I` stopped at collection on `from scripts import provision_runtime` in `tests/unit/test_provision_runtime.py`; all full runs used `-B`. First idle run sampled the `uv` launcher shim PID `6020` and was repeated against real backend PID `33876`.)*

### 12.3 Item B Chronology & `e21a853` Failure Forensics

| Date (UTC) | Laptop | Commit | Workflow / Turn | Reservation ID | Provider Request ID | Cost (µUSD) | Result |
| --- | --- | --- | --- | --- | --- | ---: | --- |
| `2026-12-21T08:23:18Z` | Personal (`DESKTOP-3COFRHD`) | `cb8a434` | P3-03B Turn `ff7b7391-...` | `1bbb03fd-3bb1-49ce-95e0-695b71b2bf43` | `15039644-a2bc-4a31-8102-3cc993b4d2f6` | `210` | Pre-P3-05E P3-03B PASS (metadata header lines `1–25`) |
| `2026-12-23T19:15:15–23Z` | Personal (`DESKTOP-3COFRHD`) | `3d2db13` | P3-05E Workflow `f32ff839-...` | `24144520-2b87-46d0-8c49-a7d793401ba4` | `44c7e8c6-19d4-476d-8d10-9f05ac1e8990` | `217` | P3-05E PASS (metadata header lines `1–25`) |
| `2026-12-24` | Company (`ICOMM-AHMAD-HAS`) | `66938d5` | P3-06 Workflow `587f4d64-...` | `fb4f5143-a2bd-4e49-b164-89e7417d5959` | `88f1dd1d-a604-4201-bcdc-a2c51ce7ba07` | `232` | **FAIL** (duplicate Tavily snippets outranked fetched page) |
| `2026-12-24T18:06:55–18:17:01Z` | Personal (`DESKTOP-3COFRHD`) | `e21a853` *(incl. `eb38171`)* | P3-06 Workflow `c9712b6f-7fc2-431e-b19f-f57ab0185af1` | `8d87f31c-ac0d-461e-a745-bea5b5686520` | `e9c52a1e-799a-417e-9ff6-df2eb629eb18` | `216` | **FAIL** (Abstract/Motivation/Scopes prose outscored Specification code blocks; `422 INPUT_LIMIT` forced 1 source) |

**Latest personal-laptop run (`c9712b6f-7fc2-431e-b19f-f57ab0185af1`):**
- **Question / Query**: `"Research Python PEP 695 type parameter syntax in official Python documentation and synthesize a concise cited explanation."` (`subject_terms`: `('python', 'pep', '695', 'type', 'parameter', 'syntax')`).
- **Sources / Fetch**: Tavily `Researcher` (`994` remaining, `paygo_limit: 0`, `paygo_usage: 0`), `1` search (`3` results; raw skipped URLs/snippets: **`unknown`**), `2` HTTPS requests (`25,438` B from `https://peps.python.org/pep-0695/`, `content_sha256: ad4469ca...`, `2` skipped, `0` injection signals, `1` free credit settled, `0` uncertain).
- **Excerpts selected (all `browser/peps.python.org`, flat-text reconstructed scores)**: `[src-1]` lines `138–149` (Abstract/Motivation, `369` chars, score `100 = 86 + 14`, **sent**); `[src-2]` lines `176–183` (Motivation, `425` chars, score `100`, deselected after `422 INPUT_LIMIT`); `[src-3]` lines `437–445` (Lazy Eval/Scopes, `397` chars, score `100`, deselected after `422 INPUT_LIMIT`). Rejected candidate excerpts & scores: **`unknown`** (not persisted).
- **Bytes sent / usage**: Exact serialized HTTP body **`unknown`** (not stored). Reconstructed `assemble_context(..., compact_wire=True)`: `~1,339` est. / `~1,173` actual JSON bytes (`<= 1,792`). Settled usage: `228` in / `0` cached / `123` out / `0` reasoning → **`216` µUSD** (`SETTLED`, `0` holds).
- **Verbatim answer**:
  > The retrieved documentation only summarizes PEP 695’s scope: it specifies improved syntax for type parameters in generic classes, functions, and type aliases, and introduces a new type-alias declaration statement `[src-1]`. It also places this work in the context of PEP 484’s type variables, PEP 612’s parameter specifications, and PEP 646’s variadic type variables `[src-1]`.
  >
  > The excerpt does **not** provide the actual PEP 695 syntax, examples, scoping rules, or detailed semantics, so a precise explanation of that syntax cannot be verified from the retrieved data.
- **Comparison with `eb38171` (new defects, distinct from `66938d5`):** `eb38171` fixed duplicate-snippet ranking (all 3 excerpts came from the fetched page), exposing:
  1. **Prose vs. code-block ranking imbalance** (`src/ai_assistant/retrieval/search.py:558-589`, `score_chunk()`): Abstract/Motivation prose receives up to `+40` depth bonus (`_explanations` + `_is_substantive_prose`) while syntax/code blocks earn only `+12` (`search.py:585`). Compounded by `_RESEARCH_EXCERPT_MAX_CHARS = 450` (`src/ai_assistant/api/services.py:216`).
  2. **Over-conservative wire estimator + `/research` select-all mismatch**: `frontend/src/app/core/state/research.store.ts:485` selects all citations on `/research`, and `_estimate_synthesis_wire_bytes()` (`src/ai_assistant/api/services.py:371-378`) adds flat `+200` + `+40`/message overhead, estimating 2 excerpts (`~1,727–1,755` actual JSON B, which fit `1,792`) at `~1,893–1,921` B (`> 1,792`), triggering `422 INPUT_LIMIT` at `src/ai_assistant/api/services.py:2580-2588`.
- **Proposed fix (future work package, not applied here)**: (a) Use `fitting_citations()` on `/research` and measure actual serialized JSON bytes instead of flat `+200`/`+40` padding; (b) demote `Abstract`/`Motivation`-only paragraphs or boost chunks containing actual syntax/code definitions (`_has_code_construct`) when `_TECHNICAL_QUERY_TERMS` are present; (c) consider slightly larger excerpt window or merging adjacent heading+code-block chunks inside the wire budget.

### 12.4 Live Item C Result (`e21a853` — **FAIL**, Safe Limit Enforcement)

- **Disposable `workspace\demo-pricing` created** from exact `_BUGGY_MODULE`, `_TEST_MODULE`, and `.git/config` (`unittest` baseline failed `0 != 850`, `rc=1`, `__pycache__` removed). Original hashes (100% **unchanged** post-run):
  - `.git/config`: `7d0ca3d5b57633eeddd461a00f51ecfecdb6e040044d5d2f829fdae6875bf5e6` (`22` B)
  - `pricing_calc.py`: `68bfa78ad8da80d263824cd8e03183a543ff53a66280809aab129d11e99fd3d9` (`396` B)
  - `test_pricing_calc.py`: `cc60f57238995f04ec0f38016c7fe227f5b9de2e559b6f1bfb9f1db810a9e4c7` (`595` B)
- **Prior rejected `$0.00` proposals**: `6a02d686` (`cec07070`) and `07451951` (`caba2d9b`) were rejected before execution because auto-populated `target_paths` included `test_pricing_calc.py`.
- **Executed task / workflow**: `e887e87f-936f-43b6-8f1f-d677ba662982` (`FAILED`) / `eecbe7df-d36b-485f-a5e0-a652a0c34314` (`failed`, rev `10`), `targets: ["pricing_calc.py"]`, `simulated_provider: false`, `codex.exe` `rust-v0.179.0` inside LPAC + WFP `65532` via `CodexApiBroker` (`127.0.0.1:49871`).
- **Exact failure**: Codex used all `3` allowed requests inspecting files and requested a **4th request**, which `CodexApiBroker` strictly **denied** (`requests_forwarded: 3`, `requests_denied: 1`), exiting `1` in `6,281 ms` (`NO_CHANGES_PRODUCED`, `CODEX_PROCESS_FAILED`, `TESTS_FAILED`). Contributing factor: the workflow handoff appended 4 reference lines (including `workspace/demo-project/README.md`) to the Codex goal, prompting extra file-inspection turns (`"I'll inspect the project files and repository guidance, then patch only pricing_calc.py."`). Limit was **not** raised; no retry was performed.
- **Safety & accounting**: `process_tree_quiesced: true`, `incomplete_responses: 0`, `uncertain_holds: 0`, `escape_detected: false`, `git_config_unchanged: true`, `unexpected_paths: []`, secret leak check clean. All 3 requests settled (**`860` µUSD = `$0.000860` <= `$0.05`**, `17,349 / 20,000` input [`11,389` cached], `297 / 1,000` output [`55` reasoning]):
  1. `994dda61-8d61-4aad-84f2-2fc4e6a0ec57` / `req_60e20e2b8bfe446aab2cec14ac5413f8` — `5,624` in / `0` cached / `98` out → `612` µUSD
  2. `59fe6a28-cc5d-462b-a36b-3687d7a04c1e` / `req_fafae4f56aa549159f3932d12c508629` — `5,771` in / `5,621` cached / `110` out (`39` reasoning) → `127` µUSD
  3. `fb0519b3-d266-4876-94f0-a6bd5e9ac683` / `req_a2332afa349f49eda138c463e5947013` — `5,954` in / `5,768` cached / `89` out (`16` reasoning) → `121` µUSD

### 12.5 Closing Restart Verification, Spend, DB, Vault & Ports

- Owner ran `ap-stop` → `ap-clp` → sign-in → confirmed stored history persisted with **zero replays** → `ap-stop`.
- `data\assistant.db` (`mode=ro`): `499,712` B, SHA-256 `5753c8a09b270493df1c3728d185b1c14a48f627ef76e9011ba7c6c004def55f`, schema **`v5`**, `integrity_check=['ok']`, `foreign_key_check=[]`, **`30` `SETTLED`** reservations, `2026-12` settled total **`5,010` µUSD (`$0.005010`)**, **`0` holds**, `stop_latched=0`, `generation=4`.
- **This session's new spend**: **`1,076` µUSD (`$0.001076` <= `$0.051229`)** + **`1` Tavily free credit** (`216` µUSD Item B + `860` µUSD Item C). Every new reservation matched to a unique `provider_request_id`.
- **Permanent owner vault**: `data\assistant.db.owner.db` present (`28,672` B, `integrity_check=['ok']`, SHA-256 `ba4d53d9b0fe0df1196280e1fa0440c0cbee1ec01f5a2551326cbf15368b41d5`).
- **Ports**: `8000` (3 transient `TimeWait` sockets, `OwningProcess=0`) and `49871` have no active listeners; `ap-status` reports no managed Studio instance.
- **`workspace\demo-pricing`**: unchanged (gitignored under `/workspace/`), kept pending explicit owner deletion decision.

### 12.6 Project Review Against Roadmap

| Category | Capabilities & Evidence |
| --- | --- |
| **Verified live** | Loopback auth, permanent owner vault, durable Emergency Stop, `$27/$3` ledger & settlement (`30` `SETTLED`, `0` holds); DeepSeek LIVE-01/02/03 & 2-turn chat (`P3_01A_01B_ACCEPTANCE.md`, `FINAL_PRACTICAL_APPLICATION_ACCEPTANCE.md`); Tavily free-tier research & metadata grounded synthesis (`P3_03B_GROUNDED_SYNTHESIS_ACCEPTANCE.md`); Item A intelligent planning (`P3_06_FINAL_ACCEPTANCE.md` §10, company `66938d5`); P3-04B/P3-04C standalone `R3` Codex `gpt-6-luna` runs (`P3_04B_HOST_COMMISSIONING.md`, `P3_04C_ACCEPTANCE.md`); restart persistence & zero replay (§12.5); idle efficiency (`0.396%` CPU, `0.0333` reads/s, §12.2) |
| **Verified offline only** | Angular Studio v3.1 (`79/79` tests, `28/28` UI checks, `0` CSP/console errors); `P3-01C` hybrid admission & LPAC synthetic probes; `P3-02` workspace retrieval & prompt-injection defense; `P3-03A` pinned-IP HTTP & fixture Chromium; `P3-04A` coding boundary; `P3-05E` 16/16 orchestrated browser scenarios; `CODEX_RUN_LIMITS` (`37/37` tests); post-fix full suite **`1,328 passed, 0 failed, 1 skipped`** |
| **Not qualified** | Local Direct (`llama.cpp`) production; Ollama LPAC isolation/commissioning; OS-isolated external Chromium; physical voice (`VOICE-02`); unqualified coding agents (`gemini_cli`, etc.); provider invoice reconciliation; Remote PWA (Phase 4) |
| **Incomplete** | **Item B** live substantive grounded synthesis (failed quality gate on `e21a853`); **Item C** coordinated workflow Codex execution (failed 3-request cap on `e21a853`) |
| **Known bugs** | (1) `score_chunk` prose vs. code-block ranking imbalance (`search.py:558-589`) + `_RESEARCH_EXCERPT_MAX_CHARS = 450` (`services.py:216`); (2) `/research` select-all (`research.store.ts:485`) + over-conservative `_estimate_synthesis_wire_bytes` (`services.py:371-378`, `2580-2588`) triggering `422 INPUT_LIMIT`; (3) workflow coding handoff prepends extra unrelated reference paths (e.g. `demo-project/README.md`) & auto-populates `test_pricing_calc.py` in `target_paths`, increasing Codex inspection turns past 3 requests; (4) `"Continue as a new plan"` drops duplicate-action instructions (`coordinator.py`); (5) phone top bar spacing at `360–767 px`; (6) `/settings` `Appearance` tab past `768 px` `vw` |

### 12.7 Phase 3 Decision & Exact Work Remaining

- **Decision:** **`NOT ACCEPTED`** (Item A **PASS** [company `66938d5`], Item B **FAIL** [personal `e21a853`], Item C **FAIL** [personal `e21a853`]). Do **not** start Phase 4.
- **Exact work remaining to close Phase 3:**
  1. Fix Item B evidence ranking (`search.py` code/syntax scoring vs. Abstract/Motivation prose) and wire-size estimator / `/research` citation pre-selection (`services.py`, `research.store.ts`), then pass **1** fresh live Item B qualification on `DESKTOP-3COFRHD`.
  2. Tighten coding workflow handoff scope (stop attaching unrelated repo docs like `demo-project/README.md`, keep `target_paths` scoped strictly to files named to modify, and/or provide concise goal instructions so Codex completes edit + check within `3` requests without raising the limit — or explicitly approve a revised `CODEX_RUN_LIMITS` cap with ADR/owner review), then pass **1** fresh live Item C qualification (with patch rejected or applied+rolled back in disposable copy).
  3. Re-run affected tests + consolidated offline regression after those fixes, and update `P3_06_FINAL_ACCEPTANCE.md` and `docs/08_ROADMAP_AND_GATES.md`.
  4. *(Non-blocking follow-ups)* Local Direct production, Ollama isolation, physical voice (`VOICE-02`), phone top bar spacing (`360–767 px`), `/settings` `Appearance` tab at `768 px`, and `"Continue as a new plan"` duplicate-step handling.

---

## 13. P3-06D: Research Ranking and Codex Context, Corrected Offline (`2026-12-25`, on top of `e21a853`)

No live provider, Tavily or paid call was made. Nothing was committed. The real database was only read: its SHA-256 is still `5753c8a0...`, as in Section 12.5. Sections 1 to 12 are unchanged records.

**Status: both live items stay FAILED until the owner runs them again.** This section shows what was corrected and tested offline. It does not change either live result.

### 13.1 Input that was missing

`tests/fixtures/pep_0695_rendered.html`, named in the work order, is not in the repository, in Git history or on this computer's disks. It could not be downloaded under the offline rule. Tests use `tests/fixtures/pep_0695_reconstructed.html`, a stand-in written offline and labelled as such.

- One of the three excerpts recorded by the live run (`e74830059f11...`) is reproduced byte for byte. The other two are not.
- The work order's measurements (97 passages, `ClassA` at rank 59, 1,724 bytes) belong to the missing file and were **not** reproduced.
- The tests also run on `pep_0695_rendered.html` once it is added. Until then those cases are skipped.

### 13.2 The two failed live runs, from the database and reports

**Item B, workflow `c9712b6f`.** Three excerpts were collected from `peps.python.org/pep-0695/`, in this order: lines 138–149 (Abstract and Motivation), 176–183 (Points of Confusion), 437–445 (alias value and scopes). Only one was sent. Usage was 228 input and 123 output tokens, 216 µUSD. The answer said that the excerpt "does **not** provide the actual PEP 695 syntax". Not stored: the exact HTTP body and its size, full excerpt text, and candidate scores.

**Item C, task `e887e87f`.**

| Request | Input / cached | Output / reasoning | Cost | Action |
| --- | ---: | ---: | ---: | --- |
| `req_60e20e2b` | 5,624 / 0 | 98 / 0 | 612 µUSD | not stored |
| `req_fafae4f5` | 5,771 / 5,621 | 110 / 39 | 127 µUSD | not stored |
| `req_a2332afa` | 5,954 / 5,768 | 89 / 16 | 121 µUSD | not stored |
| fourth | denied before sending | – | 0 | contents and denial code not stored |

Exit code 1, no file changed. Because the actions were not stored, the statement in Section 12.4 that all three requests inspected files is an inference from the agent's message, not a record.

### 13.3 Confirmed causes

| Cause | Where in `e21a853` |
| --- | --- |
| Explanatory words earned far more than showing the form | `retrieval/search.py`, `score_chunk` |
| Passages ran across headings and separated code from its introduction | `retrieval/search.py`, `chunk_document` |
| New finding: a contents list naming "Rejected Ideas" or "Appendix" was treated as that section, so the rest of the page lost two thirds of its score | `retrieval/search.py`, `_back_matter_spans` |
| `/research` selected every source, which caused the 422 | `research.store.ts`, `api/web/chat.js` |
| The size estimate was 135 bytes too high for synthesis (96 is the streaming case). For Gemini it could be **too low** with non-English text | `api/services.py`, `_estimate_synthesis_wire_bytes` |
| Codex received names and hashes, never contents, and was told to inspect files | `coding/workflow.py`, `api/coordinator.py` `_goal` |
| Test files were proposed as files to change, and another project's file was listed | `api/coordinator.py`, `_coding_handoff` |

### 13.4 Research result

Order on the stand-in page for the real workflow query. Scores are not comparable between the two versions.

| Rank | Before | After |
| ---: | --- | --- |
| 1 | Rejected Ideas, "using S, T" (selected) | Constrained Type Specification |
| 2 | Motivation | **Specification opening (selected)** |
| 3 | Points of Confusion | Kinds of type variable |
| 4 | Alias self-reference | Generic Type Alias |
| 5 | Specification opening | "And with the new syntax", alias |
| 6 | Variance Inference | Upper Bound Specification |
| 7 | Kinds of type variable | Upper bound must be concrete |
| 8 | Constrained Type Specification | **`ClassA[T: str]` example (selected)** |
| 9 | Generic Type Alias | `func[T]` example |
| 10 | Type checker error example | Type Parameter Scopes |

- **Before:** one rejected-ideas passage. **After:** the statement of the syntax and the `ClassA[T: str]` example, 1,404 bytes of 1,792.
- The five other subjects were written before tuning and not changed afterwards: a command-line tool, a configuration format, haiku, an HTTP header and an SQL statement. All five failed on the old code. All five now select the statement and the example, at 1,013 to 1,036 bytes, without old forms, errors or changelog text.
- "Why was this syntax introduced?" still selects only Motivation text.
- `/research` and the workflow now use one selection function on the server. A test runs a real workflow handoff and a `/research` page search, and gets the same sources.
- The estimate equals the captured adapter body for all three providers, including quotes and non-English text. The gateway's own check is unchanged.

**Still weak.** Wordings that were tried afterwards and not tuned for: "upper bound syntax example" and "how do I declare a generic function" return the general statement and the class example instead of the narrow one. "What does PEP 695 introduce?" starts with Lazy Evaluation. "Explain the scoping rules" does not return the scoping section.

### 13.5 Codex context

- The instruction now contains the goal, the full current contents of the approved files (EDITABLE) and of related tests in the same project (READ-ONLY), all marked as untrusted data. Related means that the test matches a target's name or imports it.
- The owner sees each file, its role, its size and whether it is sent, in the dry run and on the approval card. The R3 approval includes a hash of the exact context. If any of it changes, including a new related test, the approval is revoked with `CONTEXT_CHANGED`. The check runs again on the disposable copy just before launch.
- Test files are never proposed as files to change.
- For `demo-pricing` the instruction is 386 tokens. With the real `codex.exe` and a scripted provider: a patch and a finish use 2 requests and the independent unittest passes, a run with one file look uses all 3, and a fourth request is denied.
- CRLF files are shown with LF. The applied patch kept CRLF in the file.

**Size limit to know about.** Codex itself uses about 5,435 input tokens in each request. For three requests to stay under the approved 20,000, the goal and files together may use 800 tokens, about 2,500 to 3,000 characters of code. A file that does not fit is named, not cut, and Codex must then read it, which costs requests. This suits small files only. Larger ones need an owner decision on the limits.

**A scripted provider cannot prove how the real model will behave.** The real model may still read files first or need a fourth request.

### 13.6 Offline rule: one incident, corrected

During development, a browser test ran with an empty temporary folder. The new token count then made the `tiktoken` library try to download its public vocabulary files. Such a request carries no project or owner data. No downloaded file was found afterwards, but it is not known whether a request completed. The new code now uses those files only when they are already on disk with the right hash, and a test fails on any download attempt. The broker's older use of `tiktoken` has the same behaviour and was not changed here.

### 13.7 Verification

**Full suite, one process: 1,391 passed, 1 failed, 7 skipped (654.69 s).** Live dispatch was off, the browser fixture was on and port 8000 was free. No code changed after this run.

- **Failure:** `test_toast_layout_p306.py::test_toast_does_not_cover_controls[/chat]`, waiting for `.ai-toast`. The failure is intermittent and its cause is not known. The untouched `e21a853`, built separately, failed at the same line in 1 of 14 runs, so this work did not introduce it. The current code passed all 14 alternating runs, but 2 of 4 earlier runs of the two toast tests had one failure each. It is not fixed.
- **Skipped (7):** one Git broker test, because Git for Windows is installed in Program Files, and six evidence cases that need `pep_0695_rendered.html`.
- **An earlier full run had 65 failures, 1,327 passed and 7 skipped.** The run itself set `ENABLE_LIVE_CHAT` and `ENABLE_LIVE_PROVIDERS`, which gave "Conflicting cloud authorization sources". It was repeated with both unset.
- **Static checks:** Ruff, mypy (128 files) and the offline lock check pass. The format check passes for `src` and `tests`; `scripts/build_codex_policy_enforcer.py` was already unformatted and was not touched.
- **Angular:** typecheck, 85 tests and the production build pass.
- **Pricing test:** it already expected 1,000 then 952 output tokens and passes.
- **One existing test changed:** the Chromium test in `test_research_synthesis.py` now waits until the consent box is enabled, because sources are chosen automatically first. Its assertions are the same.

Item A is unaffected: `api/plan_contract.py` and `api/planning.py` have no changes. Broker, limits, budget, WFP, LPAC, dependencies and schema have no changes either.

### 13.8 Decision

Phase 3 stays **NOT ACCEPTED**. Item B and Item C each need one fresh live run, started by the owner.

---

## 14. P3-06 Final: Stabilization and Stage 2 Offline Gate (`2026-12-25`, on top of `8508ab9`, uncommitted)

No Tavily, provider or paid call was made. One page fetch was authorized and used (14.1). Sections 1 to 13 are unchanged records, including their failures, skips and test totals.

**Status: Phase 3 stays NOT ACCEPTED.** Items B and C each still need a live pass.

### 14.1 Fixture consolidation and owner waiver

- The work order asked for two real pages: `pep_0695_rendered.html` from the owner (SHA-256 `bdccee8306eec3ec1e3c7be98d799506f0a600d5391172940b13151cd507f78c`) and a page fetched by the app. The owner's file was never found.
- **The owner waived the second page on 2026-12-25.** `tests/fixtures/pep_0695_live.html` is now the only real page. The `bdccee83...` file was therefore **never tested**.
- For a short time, a copy of the fetched page was stored under the name `pep_0695_rendered.html`. It had the fetched page's hash, not the expected one. It was removed and is not used as evidence.

| Canonical page | Value |
| --- | --- |
| URL | `https://peps.python.org/pep-0695/`, status 200, no redirects, 1 HTTPS request |
| Retrieved | `2026-12-25T10:57:40.929220+00:00`, through `GuardedHttpFetcher` with a single-use authorization in a temporary in-memory database |
| Size | 165,953 bytes, 25,438 transferred |
| SHA-256 | `a84bf5ee2128dac9b219aab21286ff2b0da3307a3bc55a2a2744041de234ee5b`, also in `pep_0695_live.json` and checked by a test |

The eight cases that were skipped for the missing file now run on this page and pass. A missing fixture now fails instead of being skipped. `.gitattributes` stops Git from changing the line endings of the page. The offline stand-in stays as a second, synthetic page. The `/research` selection tests now use the real page.

### 14.2 Causes and fixes

| Problem | Cause | Fix |
| --- | --- | --- |
| Intermittent toast test (13.7) | Test defect. Angular creates the button enabled and first updates it about 28 ms later, which disables it while the status is loading. The helper checked the button in one browser call and clicked in the next. Recorded with the status reply delayed: enabled at 182 ms, disabled at 210 ms, clicked at 260 ms, with no click event, request or toast | `Page.click` and `Owner.press` check and click in one call. The new test fails with the old helper. 30 runs of both toast cases: no failure |
| The real page lost two thirds of its score | The app keeps the first 32,768 characters, so "Rejected Ideas" was cut off and its contents entry was taken for the section. The stand-in did not show this | A run of headings that come again further down is a contents list |
| Token counting could download files | The broker had no check. The check in 13.6 also accepted an empty `TIKTOKEN_CACHE_DIR`, with which `tiktoken` downloads | `coding/tokenizer.py` is the only loader. It accepts only local files with the right hash and blocks the library's download function. Otherwise it refuses with `TOKENIZER_UNAVAILABLE`, before the broker starts |
| Indented code comments were read as headings | `heading_lines` ignored indentation | Only an unindented `#` can be a heading |

The broker formerly used a byte estimate without vocabulary files. It now refuses. Limits, budget rules and the 1,792-byte limit are unchanged.

### 14.3 Research selection on the real page

- **Item B question:** the statement ("...a comma-delimited list of type parameters in square brackets after the name of the class, function, or type alias") and the `class ClassA[T: str]` example, 1,404 of 1,792 bytes. The result is the same when the recorded search snippets are included.
- **Improved with general rules:** "scoping rules" and "upper bound syntax example" find their own sections. A heading that names what the question adds to the page title now counts, and "can be specified through" counts as a statement of form. No existing subject changed for the worse.
- **Still weak:** "How do I declare a generic function" gets the general statement and a class example. The function example says only "And the new syntax", so it shares no word with the question.

### 14.4 Codex context

`workspace\demo-pricing` equals the test's buggy version, with the hashes in 12.4. The instruction is 386 tokens. With the pinned `codex.exe` and simulated replies, approved files, read-only tests, the context hash and refusal of stale approvals pass. The limit of 800 tokens for goal and files (13.5) still applies.

### 14.5 Stage 2 gate

**Full suite, one process: 1,413 passed, 0 failed, 1 skipped (1,414 collected, 729.22 s).** Live dispatch was off, the browser fixture was on and port 8000 was free.

- **Skipped (1):** `test_real_git_broker.py:42`, because Git for Windows is installed in Program Files.
- **Static checks:** Ruff, format (212 files), mypy (129 files) and the offline lock check (93 packages) pass.
- **Angular:** typecheck, 85 tests in 42 files and the production build (475.73 kB initial, no warnings) pass.
- **Earlier attempts, not used as results:** a trial run was stopped when the fixtures changed. The first gate attempt was stopped because Ruff found one docstring line that was too long. After that fix, the static checks and the full suite ran again. The Angular checks were not repeated, because no frontend file had changed.
- **Unchanged:** `assistant.db` (`5753c8a0...`), the owner vault (`ba4d53d9...`) and `demo-pricing`. Ports 8000 and 49871 are free.

The P3-06D work of Section 13 was committed as `8508ab9` while this work was in progress. The changes in this section are not in that commit.

### 14.6 Decision

The offline gate passes. Item B's evidence is ready under the waiver in 14.1. Phase 3 stays **NOT ACCEPTED** until Items B and C pass live on reviewed, frozen code.

---

## 15. P3-06 Final Closure & Phase 3 Acceptance (`2026-12-25`, commit `5f187e7`)

**Decision: PHASE 3 ACCEPTED.** Phase 3 implementation and live/offline qualification are complete and closed. **Phase 4** (Remote PWA — blocked until an owner-accepted transport ADR) is the next eligible implementation phase and has **not started**.

Final read-only closing verification completed at **`2026-12-25T17:10:19.037734+00:00` UTC** (**`2026-12-25T22:10:19.037734+05:00` PKT**) on the commissioned personal laptop (`DESKTOP-3COFRHD`, `D:\AI-Assistant`, `feature/P2`, `HEAD == origin/feature/P2 == 5f187e7e5e57d7bfe668d2f3502996dc23b0c100`).

### 15.1 Commit history and independent reviews (since `e21a853`)

| Commit | Summary | Scope & Review |
| --- | --- | --- |
| `e21a85359c00d65da99cb6170909ff294740ac96` | Personal-laptop baseline (Section 12) | Historical offline gate & initial live B/C runs |
| `8508ab9ae315dc70e4175123218bc8f7be4daa63` | P3-06D offline fixes (Section 13) | Research evidence selection + Codex inline file context |
| `158786c36b58df35cc8d84c9dba534b9f101253d` | `Fix the phase 3` (Section 14, 18 files) | Real PEP 695 fixture, tokenizer offline guard, research ranking, toast helper fix. Independent `gsd-code-reviewer`: **PASS** (`0` Critical, `0` High, `2` Medium, `4` Low, `2` Info) |
| `5f187e7e5e57d7bfe668d2f3502996dc23b0c100` | `P3-06: fix verification stdin deadlock and add regression tests` (9 files, `+665/-35`) | Fixed Windows piped-stdin deadlock under `Start-LiveAssistant.ps1` (`--shutdown-on-stdin`) in `coding/workflow.py` (`run_bounded_process` with `WindowsJob`, NUL stdin, `cancel_event`, `restrict_children=False`) and explicit `stdin=subprocess.DEVNULL` on 24 non-input `subprocess.run` calls across `coding/codex_sandbox.py`, `coding/isolation.py`, `llm/direct_qualification.py`, `llm/hw_benchmark.py`, `runtime/hardware.py`, `runtime/provisioning.py`; added `tests/integration/test_verification_stdin_deadlock_p306.py` and `tests/unit/test_subprocess_stdin_policy.py`. Independent review completed with **no blocking findings**; pushed without force (`HEAD == origin/feature/P2`) |

### 15.2 Verified final Item A / B / C results (two laptops kept strictly separate)

| Item | Host / Commit | Result | Spend | Summary & Code Continuity |
| --- | --- | --- | ---: | --- |
| **Item A** — Live planning | Company laptop (`66938d5`, `2026-12-24`, separate DB) | **PASS** | Historical §10 | Verified live in Section 10; `api/plan_contract.py` and `api/planning.py` are unchanged through `5f187e7` |
| **Item B** — Live research & grounded synthesis | Personal laptop (`158786c`, `2026-12-25T12:59–13:01Z`) | **PASS** | `241` µUSD (`$0.000241`) + `1` Tavily free credit | Substantive PEP 695 syntax excerpts transmitted, accurate cited answer, single DeepSeek Flash request settled; research/synthesis code is unchanged between `158786c` and `5f187e7` |
| **Item C** — Live isolated Codex coding | Personal laptop (`5f187e7`, `2026-12-25T16:25–16:39Z`) | **PASS** | `735` µUSD (`$0.000735`) | Real `codex.exe` (`rust-v0.179.0`) inside LPAC + WFP `65532`, `2/3` reqs, independent `unittest` exit `0`, owner-authorized patch apply + live rollback + bit-for-bit original SHA-256 restore + restart persistence |

#### Item B live evidence (`18178594-32c6-4266-a117-108ef6659f75`)

- **Workflow / conversation:** `18178594-32c6-4266-a117-108ef6659f75` (`completed`, rev `8`), conversation `2de1abef-6ad3-49ab-84bd-35e2939ec69d`.
- **Tavily preflight & research:** preflight `b3059418-8f1d-4f8e-8074-259cd55a9f63` (`plan: Researcher`, `remaining: 993`, `paygo_limit: 0`, `paygo_usage: 0`); live research authorization `94c19629-7c2b-4d9e-a4a1-570d75ee5c1a` (`search_req: 1`, `https_req: 2`, `credits_settled: 1`, `credits_uncertain: 0`, `bytes: 25,438`, `micro_usd: 0`, `fetched: 1`, `skipped: 2`, `citations: 3`, `signals: 0`).
- **Fetched source:** `https://peps.python.org/pep-0695/` (`content_sha256 = ad4469ca43c9c66dc52a2696c9602b624cdcdd57dd0c40a88`).
- **Synthesis consent & usage:** consent `03ddd97b-95ea-47ab-827b-3fe56aa4d126` (`2` sources selected: `[src-2]` lines `269–276` + `[src-3]` lines `237–241`; `1,404` / `1,792` wire bytes; `context_digest = 3de5a8cc5ae389096020f7440a07765b0e737c61a4198f91fbe32caa1ea70b66`), reservation `df01fb24-6144-4d9e-8c7d-048bb395b7c9` (`max = 1,229` µUSD), DeepSeek request `cc4eda8a-2ce0-42ba-b703-c3d65e14f7a7`, **`286` input / `0` cached / `129` output tokens**, **`241` µUSD (`$0.000241`) settled**.
- **Verbatim grounded answer:**
  > PEP 695 introduces a new syntax for declaring type parameters for generic classes, functions, and type aliases: a comma-delimited list of type parameters in square brackets after the name of the class, function, or type alias [src-2]. For example, a class can declare a bounded type parameter as `class ClassA[T: str]:`, and that parameter can then be referenced in method annotations such as `def method1(self) -> T:` [src-3].
  >
  > The retrieved material covers only this basic declaration syntax and one example; it does not provide further details on semantics, scoping, variance, or runtime behavior.

#### Item C live evidence (`eaf73396-430e-4628-8d61-658eb01447fb` / task `d18ffe60-a396-433f-b0d8-bd8b6bc163d8`)

- **Execution approval & isolation:** R3 execution approval `8dca4d00-58a7-4c47-a80d-6cb28f4bada0` (`CONSUMED`, `fingerprint = 3072c6cb71dccc4ab79d7c91f3cf6db3e12074051656d7652cba94e09ee295fc`, `2026-12-25T16:25:57Z`); `simulated_provider = false`; real `codex.exe` (`rust-v0.179.0`, SHA-256 `a6820f2e507da17ca63f7d27b0ab1dae8481895f99f8f3192924c6c0fddd2213`), enforcer SHA-256 `dfa48ee6c3f2c3b246887aa895850fd466ddf96548c866f1ff7089264d071b21`, LPAC `S-1-15-2-1405569583-1531935076-1299559478-3473468300-3642505175-1553942093-2534101855`, WFP sublayer weight **`65532`**, **`7`** filters, `policy_digest = 6252f5e2b3325d9dfb18668e4ed8e5c5c4194f7a777f993fde3559450c1d9377`, broker `127.0.0.1:49871`.
- **Preflight checks (`2026-12-25T16:20:12Z`):** `eligible = true`, `blockers = []`; local offline `tiktoken` vocabularies `o200k_base`, `o200k_harmony`, and `cl100k_base` verified (`9b5ad71b...` → `223921b7...`, `fb374d41...` → `446a9538...`); provider tariffs valid through `2027-01-01T00:00:00+00:00` (`151.66 h` remaining at preflight).
- **Process & broker telemetry:** `exit = 0`, `quiesced = true`, `6,516 ms`, **`2/3` requests**, `0` denied, `0` incomplete, `0` uncertain; total **`11,924` input (`5,900` cached, limit `20,000`) / `145` output (limit `1,000`)**, **`735` µUSD (`$0.000735`) settled** (cap `$0.0500`):
  - Reservation `7e6f5054-cf98-453f-ac8e-51f2897ca8e9` → `req_2ab009eec1b3447f9205e82b0df261ec`: `5,903` in (`0` cached) / `80` out, **`631` µUSD**.
  - Reservation `e68b1d12-74d8-49e8-af49-199fe0e649e7` → `req_7f2af786263246698ffefd115de0b08f`: `6,021` in (`5,900` cached) / `65` out, **`104` µUSD**.
- **Diff & independent verification:** only `pricing_calc.py` modified (`68bfa78ad8da...` → `4db1111b4076...`, `// 10` → `// 100`), `patch_digest = 071acccb2a987ead9e4d8c10d28cd3c5f98d83aeeb38b59f6f93acdcfac3c112`. Independent `unittest` verification: **PASS** (`527.4 ms`, `16:26:08.610Z` → `16:26:09.137Z`, `exit_code = 0`, `Ran 3 tests in 0.001s OK`, **`9/9` checks PASS**).

#### Patch application, live rollback, and workspace integrity (intentional owner-authorized sequence)

The patch application was **intentional and owner-authorized** (not accidental and not a failed rejection). The verified sequence completed cleanly:

1. **Real Codex execution:** task `d18ffe60-a396-433f-b0d8-bd8b6bc163d8` ran isolated inside LPAC + WFP `65532` and exited `0` (`quiesced = true`, `6,516 ms`).
2. **Independent verification:** diff containment, `.git` integrity, secret scan, and `unittest` (`exit_code = 0`, `3/3` tests) all passed (`9/9` checks).
3. **Owner-authorized patch application (`2026-12-25T16:36:36Z`, audit `seq 469–471`):** separate single-use R3 apply approval `77f2b5ee-de5e-4503-bc23-7bd188b5e033` (`CONSUMED`, `fingerprint = 0f265b0c835d75f986f17148acc41e6f8e58330f9c0a37bcfd5384b243dcff83`), rollback backup created at `data\coding-backups\d8c019dc7192413a9aa9a38e66d2063b`.
4. **Live rollback (`2026-12-25T16:39:40Z`, audit `seq 472–473`):** `coding_patch_rolled_back` / `coding_state_patch_rolled_back`; final task state `task_status = SUCCEEDED`, `coding_status = rolled_back`, `version = 12`, `last_stage = patch_rolled_back`.
5. **Original workspace restored bit-for-bit (`ALL_MATCH: True`, `__pycache__: []`):**

| File (`workspace\demo-pricing`) | Size (B) | Verified SHA-256 | Match |
| --- | ---: | --- | --- |
| `.git/config` | `22` | `7d0ca3d5b57633eeddd461a00f51ecfecdb6e040044d5d2f829fdae6875bf5e6` | Exact |
| `pricing_calc.py` | `396` | `68bfa78ad8da80d263824cd8e03183a543ff53a66280809aab129d11e99fd3d9` | Exact |
| `test_pricing_calc.py` | `595` | `cc60f57238995f04ec0f38016c7fe227f5b9de2e559b6f1bfb9f1db810a9e4c7` | Exact |

6. **Database and audit history verified:** `integrity_check = ['ok']`, `foreign_key_check = []`, all audit rows and rollback backup preserved intact.
7. **Restart persistence confirmed:** after owner restart (`2026-12-25T17:04:57Z`, `seq 474` `workflow_restart`), workflow projections recovered (`seq 475` `eaf73396` `completed` rev `8`, `seq 476–477` `e79bf49d` and `4aecf4c1` `failed` rev `8`) with zero replayed workflows, approvals, or provider requests.

### 15.3 Complete personal-laptop live attempt log since `e21a853` (failures preserved)

| # | UTC Time | Commit | Item | Workflow / Task | Reservations (Request IDs) | Tokens (in / cached / out) | Cost (µUSD) | Result & Reason |
| --- | --- | --- | --- | --- | --- | --- | ---: | --- |
| 1 | `2026-12-24 18:16Z` | `e21a853` | B | `c9712b6f` | `8d87f31c` (`e9c52a1e...`) | `228 / 0 / 123` | `216` | FAIL — quality (abstract-only excerpt; Section 12) |
| 2 | `2026-12-24 18:56Z` | `e21a853` | C | `cec07070` / `6a02d686` | none | `0` | `0` | CANCELLED pre-execution |
| 3 | `2026-12-24 19:02Z` | `e21a853` | C | `caba2d9b` / `07451951` | none | `0` | `0` | FAILED pre-execution (`APPROVAL_EXPIRED`) |
| 4 | `2026-12-24 19:11Z` | `e21a853` | C | `eecbe7df` / `e887e87f` | `994dda61`, `59fe6a28`, `fb0519b3` (`req_60e20e2b...`, `req_fafae4f5...`, `req_a2332afa...`) | `17,349 / 11,389 / 297` | `860` | FAIL — `CODEX_PROCESS_FAILED` (4th req denied by broker; Section 12) |
| 5 | `2026-12-25 12:59–13:01Z` | `158786c` | B | `18178594` | `df01fb24` (`cc4eda8a-2ce0-42ba-b703-c3d65e14f7a7`) | `286 / 0 / 129` | `241` | **PASS** (`+ 1` Tavily free credit) |
| 6 | `2026-12-25 13:25Z` | `158786c` | C | `4aecf4c1` / `fe5806d7` | none | `0` | `0` | FAILED pre-execution (`APPROVAL_EXPIRED`) |
| 7 | `2026-12-25 14:22–14:23Z` | `158786c` | C | `e79bf49d` / `9fd8ac3d` | `f55a6cde` (`null`) | unknown (`0` recorded) | `3,397` *(max)* | FAIL — `CODEX_PROCESS_FAILED`, `BILLING_UNCERTAIN` (`84.8 ms` post-dispatch; exact `broker.py` error reason **unknown**; settled via owner-approved Path B) |
| 8 | `2026-12-25 14:25Z` | `158786c` | C | `698e224a` / `67085c54` | `315386ee`, `2a114cec` (`req_2d7addd9...`, `req_fcbf96e7...`) | `11,889 / 5,892 / 129` | `724` | FAIL — `TESTS_FAILED` (Windows piped-stdin deadlock `15s` timeout; fixed in `5f187e7`) |
| 9 | `2026-12-25 16:25–16:39Z` | `5f187e7` | C | `eaf73396` / `d18ffe60` | `7e6f5054`, `e68b1d12` (`req_2ab009ee...`, `req_7f2af786...`) | `11,924 / 5,900 / 145` | `735` | **PASS** (owner-authorized patch apply + live rollback + exact SHA-256 restore + restart persistence) |

### 15.4 Path B conservative settlement of `f55a6cde-1e11-4872-bcb9-0af6aaaea0f8`

- **Prior state:** `UNCERTAIN` (`provider_request_id = null`; exact HTTP status or exception path at `coding/broker.py` is **unknown** because the broker did not persist it). Never released as free.
- **Rehearsal & backups:** verified backups created before settlement (`pre-p306-final-settle-2026-12-25.sqlite` and `pre-p306-pathb-settle-2026-12-25.sqlite`, each `561,152` B, SHA-256 `fc1960b48aea6dfebfb6aa896d47ca7d3a11c3f1f41c0543798e57d64c2297bf`); rehearsed on an owner-ACL temp copy first.
- **Owner-approved transaction (`2026-12-25T16:19:42.815411Z`):** single atomic transaction via `LedgerRecords.settle` + `TaskRecords.append_audit` (audit `seq 440`, `budget_uncertain_conservative_settlement`): `UNCERTAIN` → `SETTLED`, `model_usage` inserted with `charge = 3,397` µUSD, `in = 0, out = 0, cached = 0, reasoning = 0`, `provenance_ref = 'owner-approved-conservative-maximum:tokens-unknown-not-measured:f55a6cde-1e11-4872-bcb9-0af6aaaea0f8'`, `budget_month_holds` `1` → `0`, `billing_review_pending = 0` unchanged, zero unexpected table diffs.

### 15.5 Offline gate on `5f187e7` (separate from live evidence)

- **Failing-first Windows deadlock test:** `test_run_verification_tests_does_not_deadlock_under_piped_stdin_reader` reproduced the timeout before `src/` edits (`{'ok': False, 'rc': -1, 'out': 'Verification tests (unittest) timed out after 15s.', 'elapsed': 15.031}`) and passes on `5f187e7`.
- **Real-launcher offline Item C gate (`Start-LiveAssistant.ps1` with active `--shutdown-on-stdin` pipe, pinned `codex.exe`, LPAC, WFP `65532`, broker `49871`, disposable DB, simulated `custom_tool_call` SSE provider):**
  - `5/5` complete Item C flows + Reject: **PASS**, `verify_ms = 277.4, 285.9, 260.6, 276.7, 276.1` (min `260.6` / max `285.9` / avg `275.3 ms`), `codex_ms = 515–1,031`, `reqs = 2`, disposable hashes unchanged, shutdown `rc = 0`.
  - `3/3` interruptions during hanging verification with grandchild sleeper: `cancel` (`1,344.0 ms`, PIDs `[28256, 40712]` dead), `emergency_stop` (`1,250.0 ms`, PIDs `[39312, 652]` dead), `ap_stop` (`1,562.0 ms`, `rc = 0`, PIDs `[29640, 1040]` dead, `Live assistant stopped.`).
- **Static & lock checks:** `ruff check src tests` (`0`), `ruff format --check src tests` (`0`, `215` files), `mypy` (`0`, `129` source files), `uv lock --check --offline` (`0`, `93` packages). Frontend unchanged since Section 14 (`85` Angular tests, `475.73 kB` prod build).
- **Full single-process pytest suite on `5f187e7`** (`P104_RUN_BROWSER_FIXTURE=1`, `-rs`, live dispatch disabled, ports `8000`/`49871` free): **`1,419 passed, 0 failed, 1 skipped` in `775.23 s` (`0:12:55`)**.
  - **Sole skip (1):** `tests\integration\test_real_git_broker.py:42` — *System Git for Windows is installed in Program Files.*
  - Historical `1,413 passed, 0 failed, 1 skipped` (Section 14) and `1,327/1/1` → `1,328/0/1` (Section 12) results remain preserved above.

### 15.6 Final database, budget, vault, and port reconciliation (`2026-12-25T17:10:19Z`)

| Check | Final Value |
| --- | --- |
| Schema / integrity / FKs | `v5` / `integrity_check = ['ok']` / `foreign_key_check = []` |
| Open holds / stop / restore / review | `holds = 0` / `stop_latched = 0` (`generation = 4`) / `restore_pending = 0` / `billing_review_pending = 0` |
| Total `SETTLED` reservations (`2026-12`) | **`36`** (`max_sum = 80,126` µUSD), **`10,107` µUSD (`$0.010107`)** total |
| — Measured spend (provider request ID matched) | **`6,710` µUSD (`$0.006710`)** across **`35`** reservations |
| — Owner-approved conservative maximum (not measured) | **`3,397` µUSD (`$0.003397`)** across **`1`** reservation (`f55a6cde`, `provider_request_id = null`, tokens unknown) |
| Remaining operational balance | **`26,989,893` µUSD (`$26.989893` of `$27.00`; `$3.00` safety reserve untouched)** |
| Owner vault (`data\assistant.db.owner.db`) | Present, `28,672` B, SHA-256 `ba4d53d9b0fe0df1196280e1fa0440c0cbee1ec01f5a2551326cbf15368b41d5`, `integrity = ['ok']` |
| Database backups (`data\backups\`) | `6` intact backups (`pre-migration-0003` through `pre-p306-pathb-settle`) |
| Ports at `2026-12-25T17:10:19Z` | Port `49871` free; port `8000` listening on owner's restarted `ap-clp` (`PID 12160`) |

### 15.7 Remaining non-blocking limitations & known issues

- **New known non-blocking issues recorded at closure:**
  1. `coding/broker.py` does not persist the HTTP status code or exception reason when a charge becomes `UNCERTAIN` (leaving the exact cause of historical reservation `f55a6cde` unknown).
  2. In `coding/workflow.py`, a failing independent verification test whose output contains the literal substring `"timed out"` is described as a timeout in the check detail / error message.
- **Carried-forward non-blocking limitations:**
  - Local Direct production qualification & Ollama LPAC isolation commissioning.
  - Physical voice hardware validation (`VOICE-02`).
  - Phone top bar spacing (`360–767 px`) and `/settings` Appearance tab layout at `768 px`.
  - `"Continue as a new plan"` dropping a duplicate step's instruction.
  - Research phrasing edge case (`"How do I declare a generic function"` selects the general statement + class example rather than the function example).
  - Codex ~800-token inline file context ceiling (`13.5` / `14.4`).
  - Independent provider invoice reconciliation (against `6,710` µUSD measured + `3,397` µUSD conservative max).
  - Phase 4 remote PWA / encrypted transport ADR (**not started**).

### 15.8 Final Phase 3 decision

**PHASE 3 ACCEPTED** on **`2026-12-25`** at commit **`5f187e7e5e57d7bfe668d2f3502996dc23b0c100`**. All mandatory live qualifications (Items A, B, and C), the offline gate (`1,419 passed, 0 failed, 1 skipped`), Path B settlement, workspace restoration, database/vault/budget reconciliation, and restart persistence are verified. **Phase 3 is closed. Phase 4 is the next eligible implementation phase and has NOT been started.**
