# P3-06 — Final Functional Acceptance (Offline Package) & Personal-Laptop Live Qualification Readiness

**Date:** 2026-12-24

**Host (This Run):** Company laptop (`C:\Users\ahmad.hassan\Desktop\AI-Assistant`, `feature/P2` @ `452f689`)

**Phase 3 Acceptance Decision:** **`OFFLINE READY — PENDING PERSONAL-LAPTOP LIVE QUALIFICATION (ITEMS A, B, C)`**

> [!IMPORTANT]
> **Host Separation & Honest Disposition**: All **offline** P3-06 engineering, intelligence-quality upgrades, UI toast-overlap fixes, idle CPU optimization, portability verification, and consolidated regression testing are complete and verified on this **uncommissioned company laptop** with **`$0.00` live spend**. **Section 7 live qualification (Items A, B, and commissioned-Codex Item C)** is explicitly authorized for the **commissioned personal laptop (`D:\AI-Assistant`)** and was **not executed here**. Phase 3 is therefore **not** declared fully accepted and real coding orchestration is **not** claimed passed for P3-06 until those three bounded live operations complete on the personal laptop.

> [!NOTE]
> **Final code review (2026-12-24):** Section 9 records a source-level review made after the first
> version of this report. It found and fixed defects that the first pass had reported as working.
> Where Sections 2 to 5 differ from Section 9, Section 9 is correct.

---

## 1. Host Baseline Reconciliation (Company vs. Personal Laptop Kept Strictly Distinct)

| Attribute | Company Laptop (This P3-06 Offline Run) | Commissioned Personal Laptop (Prior P3-05E Live Record) |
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
