# P3-03B Final Acceptance Report — Grounded Research-to-Model Synthesis & Safe UI Formatting

## 1. Executive Summary & Readiness Decision

- **Date**: 2026-12-21
- **Branch / HEAD**: `feature/P2` @ `cb8a434` (`Work on the phase P3` — external commit observed containing the prior 14 Track B paths; this agent made zero Git commits/index edits).
- **Git Index State Observed**: `13` grounded-synthesis paths staged externally (`A FINAL_PRACTICAL_APPLICATION_ACCEPTANCE.md`, `A test_research_synthesis.py`, and `11` modified implementation/test files), plus this untracked report (`0` unstaged edits).
- **Dependencies / DB Schema**: **Zero** new dependencies (`uv lock --check --offline`: `93` packages), **zero** new migrations (SQLite schema remains **v3**).
- **Offline Verification**: **`1,021 passed, 1 skipped, 0 failed`** (`319.47s`), focused suite **`58/58 passed`** (`17.34s`), Node UI **`16/16 passed`** (`215.33ms`), Ruff/format (`159` files)/mypy (`102` source files)/lock all **PASS**.
- **Live End-to-End Qualification (`Tavily Free Tier -> Verified PEP 695 Excerpts -> DeepSeek Flash`)**: **PASS — Real verified**
  - Executed cleanly in **`8.093s`** end-to-end (`4.312s` research + `3.359s` DeepSeek synthesis).
  - Exact ceilings respected: **`1`** free Tavily search (`1` credit, `$0.00`), **`2`** static HTTPS requests (incl. redirect, `25,438` bytes fetched from `https://peps.python.org/pep-0695/`), **`1`** consented DeepSeek Flash request (`313` in / `96` out / `0` cached / `0` reasoning tokens), **`$0.000210`** (`210` µUSD, **`4.2%`** of `$0.005` cap), `0` retries, `0` fallback, `0` open holds.
  - **100% factual citation accuracy & honest uncertainty**: `[src-1]` rendered real extracted HTML metadata (zero `browser/<host>` fallback!), and DeepSeek cited every identifying fact accurately against `[src-1]` while explicitly stating the single header excerpt was insufficient to summarize syntax rules — zero hallucination.
  - **Safe state restored**: `ENABLE_LIVE_CHAT=false` restored in-place in `D:\AI-Assistant\.env` (NTFS ACLs preserved), graceful shutdown completed in `0.578s`, port `8000` confirmed **free**.
- **Final P3-03B Disposition**: **ACCEPTED — Ready for P3-04 planning** (do **not** begin P3-04 or commission blocked Phase 2 / ADR-0012 capabilities without separate approval).

---

## 2. Offline Implementation Changes

### Backend Evidence Fidelity & Grounded Synthesis
- [contracts.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/contracts.py): Added backward-compatible `excerpts: tuple[RetrievedExcerpt, ...] = ()` to `RetrievalAnswer`.
- [search.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/search.py): Updated `chunk_document()` to split oversized lines at word boundaries rather than mid-word; added `compact_wire: bool = False` (plus `_COMPACT_SERVER_INSTRUCTIONS` preserving all mandatory security/citation rules) to `assemble_context()`.
- [orchestrator.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/orchestrator.py): Extracted `synthesize_bundle()` reusing `assemble_context`, `build_request(..., tools=())`, deterministic `route()`, `ModelGateway`, `verify_reply_safety`, and `verify_reply_citations`, returning verified `excerpts`.
- [research.py](file:///D:/AI-Assistant/src/ai_assistant/retrieval/research.py): Extended `ResearchResult` with `excerpts` and `context_digest`, forwarding optional `local_profile`/`local_boundary`/`direct_profile`/`direct_runtime`/`compact_wire` kwargs.
- [schemas.py](file:///D:/AI-Assistant/src/ai_assistant/api/schemas.py): Extended `CitationView` with `preview`, `excerpt_sha256`, `source_url`, and `retrieved_at`; added `evidence_id` / `context_digest` to research/retrieval responses; added closed `ResearchSynthesisConsent*` and `ResearchSynthesis*` schemas.
- [services.py](file:///D:/AI-Assistant/src/ai_assistant/api/services.py):
  - Fixed `_citation_view()` to map strictly by `citation.excerpt_sha256` from verified `RetrievedExcerpt` objects and fail closed (`RETRIEVAL_PROVENANCE_INVALID`) instead of emitting `browser/<host> (lines ...)` fallback labels.
  - Added `_word_preview()` separating short UI card previews from full verified synthesis evidence (`excerpt`).
  - Added bounded in-memory, owner+conversation-scoped, TTL-`600s` / LRU-`16` `_research_evidence` store (zero full webpages stored, zero DB migrations; cleared automatically on Emergency Stop).
  - Added `request_research_synthesis_consent()` (single-use `60s` grant bound to exact `evidence_id`, `citation_ids`, `question`, `profile_key`, `expected_revision`, `context_digest`, `synthesis_digest`, PII/secret checks, and conservative wire-byte budget check) and `execute_research_synthesis()` (supports `deepseek`, `openai`, `gemini`, eligible future commissioned local models, and offline `mock` with zero automatic fallback).
  - **Bug fix discovered in testing**: `_close_queued_research_turn()` now reads the live persisted turn state from SQLite instead of assuming stale `"QUEUED"`, preventing post-claim errors (e.g. fabricated citation `[src-99]`) from leaving turns stuck in `"GENERATING"`.
- [app.py](file:///D:/AI-Assistant/src/ai_assistant/api/app.py): Registered `POST /api/v1/conversations/{id}/research/synthesize/consent` and `POST /api/v1/conversations/{id}/research/synthesize` plus safe `GatewayError` HTTP status mappings.

### Essential UI & Safe DOM Markdown
- [index.html](file:///D:/AI-Assistant/src/ai_assistant/api/web/index.html), [chat.css](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.css), [chat.js](file:///D:/AI-Assistant/src/ai_assistant/api/web/chat.js):
  - Added `#synthesis-panel` inside `#sources-panel` with model selector, editable synthesis question, pre-dispatch destination/evidence/cost preview, per-source checkboxes, expandable `<details>` full verified excerpt, provenance hashes + timestamps, and separate cloud consent (auto-revoked on any change, auto-unchecked after run).
  - Added safe DOM-only `renderFormattedText()` (`document.createElement` + text nodes, **zero `innerHTML`**) for `**bold**`, `` `code` ``, fenced `<pre><code>`, bullet lists, and numbered lists. `Copy response` copies the exact original text.

### Tests Added / Extended
- [test_research_synthesis.py](file:///D:/AI-Assistant/tests/integration/test_research_synthesis.py) *(new, 7 tests incl. real headless Chromium end-to-end UI flow)*
- [voice_browser.test.cjs](file:///D:/AI-Assistant/tests/unit/voice_browser.test.cjs) *(extended from 14 -> 16 tests)*

---

## 3. Live End-to-End Qualification Results

### Pre-Dispatch & Authorization Audit Trail (`audit_events` seq `221`–`232`)

| Stage | Audit Seqs | Details |
|---|---|---|
| Tavily `/usage` check (`0` credits) | `221` | `Researcher`, `3/1000` used (`997` remaining), `PAYG off ($0.00)`, `eligible: 1` |
| Single-use research auth | `222`–`223` | `0c67395f-d353-4783-9e56-10d6ab151f4f` (`search_cap:1`, `credits_cap:1`, `https_cap:2`, digest `8691efbf4c13...`) |
| Search + HTTPS fetch + retrieval | `224`–`227` | `1` search (`3` results), `2` HTTPS req (`1` page fetched: `25,438` bytes from `https://peps.python.org/pep-0695/`, `2` skipped), `3` verified excerpts (`signals: 0`), `1` credit settled, `0` uncertain, `$0.00` spend, latency **`4.312s`** |
| Separate synthesis consent | `228` | `fd139a26-0289-4b4e-8744-0cfac4919458` bound to `deepseek-flash-nonthinking-2026-12`, digest `5ed4c76716313c93`, `sources: 1` (`[src-1]`, `444` chars, `1,478` est. wire bytes `<= 1,792` guard) |
| DeepSeek Flash synthesis | `229`–`232` | Turn `ff7b7391-2737-4452-b46f-36b2d2f3ebaa`, reservation `1bbb03fd-3bb1-49ce-95e0-695b71b2bf43`, provider req `15039644-a2bc-4a31-8102-3cc993b4d2f6`, **`3.359s`**, `SETTLED`, `0` open holds |

### Rendered Verified Excerpts (Non-Fallback Fidelity Confirmed)

- **`[src-1]` (`external_public_browser`)** → `https://peps.python.org/pep-0695/` (`SHA-256 eca0fe12f618 · excerpt 40b29a379412 · lines 1-25 · 2026-12-21 08:23:18Z`): real extracted PEP 695 metadata header (*"Author: Eric Traut ... Sponsor: Guido van Rossum ... Status: Final, Type: Standards Track, Topic: Typing, Created: 15-Jun-2022, Python-Version: 3.12, Post-History:"*). **Zero fallback label.**
- **`[src-2]` (`external_public_search`)** → `https://peps.python.org/pep-0695#scoping-behavior` (`SHA-256 a8a0827fb0c9 · lines 1-12`): real `classClassA[T: str]` comparison example.
- **`[src-3]` (`external_public_search`)** → `https://docs.python.org/fr/3.14/whatsnew/3.12.html` (`SHA-256 4be34772b1f5 · excerpt 475d57ec1dac · lines 1-8`): real `def max[T]`, `class list[T]`, and `TypeAliasType` excerpt.

### Grounded DeepSeek Answer & Citation Accuracy Audit

> *"The verified source identifies PEP 695 as “Type Parameter Syntax,” with Python-Version 3.12, Status: Final, Type: Standards Track, and Topic: Typing; it was created 15-Jun-2022 [src-1].*
>
> *However, the retrieved source text does not describe the syntax itself, how type parameters are declared or used, scoping rules, or other details. It therefore is insufficient to summarize the PEP 695 syntax beyond those identifying facts."*

| Claim in Answer | Verified Against `[src-1]` Full Excerpt | Result |
|---|---|---|
| Title `"Type Parameter Syntax"` | `PEP 695 – Type Parameter Syntax` | **Exact match** |
| `Python-Version 3.12` | `Python-Version:\n3.12` | **Exact match** |
| `Status: Final` | `Status:\nFinal` | **Exact match** |
| `Type: Standards Track` | `Type:\nStandards Track` | **Exact match** |
| `Topic: Typing` | `Topic:\nTyping` | **Exact match** |
| `created 15-Jun-2022` | `Created:\n15-Jun-2022` | **Exact match** |
| Refusal to invent syntax/scoping rules | `[src-1]` stops at `Post-History:` | **Honest abstention (0 hallucination)** |

### Performance, Token Usage & Ledger State

| Metric | Measured Value |
|---|---:|
| Startup (`Start-LiveAssistant.ps1`) / Pairing | `4.579s` / `0.422s` |
| Stage 1 research latency (Tavily + HTTPS fetch + lexical retrieval) | `4.312s` |
| Stage 2 DeepSeek Flash synthesis latency | `3.359s` |
| Whole-run end-to-end elapsed | **`8.093s`** (`<= 60s` limit) |
| Server RAM (idle → after Stage 1 → after Stage 2) | `100.47 MB` → `112.57 MB` → `129.75 MB` WS (`108.38 MB` private) |
| Server CPU (idle → after Stage 1 → after Stage 2) | `2.688s` → `4.125s` → `5.094s` |
| DeepSeek tokens (in / out / cached / reasoning) | `313` / `96` / `0` / **`0`** |
| DeepSeek reservation bound / settled charge | `1,229` µUSD / **`210` µUSD (`$0.000210`)** |
| Total `2026-12` settled spend (`prior $0.001360 + $0.000210`) | **`1,570` µUSD (`$0.001570`)** |
| Outstanding budget holds | **`0` µUSD (`$0.000000`)** |
| Remaining operational budget / protected reserve | **`$26.998430 / $27.00`** / **`$3.00`** |
| Tavily free-tier credits remaining | **`996 / 1,000`** (`PAYG off`, `$0.00` spend) |
| Graceful shutdown & port `8000` release | **`0.578s`**, port `8000` **`FREE`** |

*(Tariff check: `(313 × 300,000 + 96 × 1,200,000) / 1,000,000 = 93.9 + 115.2 = 209.1` → ceil **`210` µUSD** exact match. Ledger settlement is distinct from independent provider invoice reconciliation.)*

### Sanitized Screenshot (Visually Inspected — Zero Secrets)

- [06_live_grounded_research_deepseek.png](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/06_live_grounded_research_deepseek.png) — Shows updated safety bar (`Settled $0.001570 · Held $0.000000`, `Tavily: Researcher · 4/1000 used (996 remaining)`), Stage 1 mock research message with safe DOM inline `<code>` formatting, Stage 2 `Assistant · deepseek · deepseek-flash` grounded answer citing `[src-1]`, non-fallback `[src-1] external_public_browser` card with clickable `https://peps.python.org/pep-0695/` and expandable `Full verified excerpt`, and `#synthesis-panel` with auto-unchecked consent and disabled submit button.
- Telemetry JSON: [live_research_synthesis_telemetry.json](file:///D:/AI-Assistant/artifacts/p3-03b-ui-acceptance/live_research_synthesis_telemetry.json).

---

## 4. Updated Capability Status vs. Prior Acceptance

| Capability | Previous Status | Current Status |
|---|---|---|
| Research-to-LLM grounded synthesis & excerpt fidelity | `PARTIAL` | **`PASS — Real verified`** |
| Safe DOM Markdown formatting (`**bold**`, `` `code` ``, `<pre>`, lists; zero `innerHTML`) | `PARTIAL` | **`PASS — Real verified`** (live inline `<code>` + offline Chromium/Node `<strong>`/`<code>`/`<ul>`/`<pre>` & XSS check) |
| Unchanged blockers | `BLOCKED` / `NOT TESTED` | Real Direct (`llama.cpp`) / Ollama LPAC commissioning, Chromium OS-level isolation, physical voice (`VOICE-02`), desktop mutation, clean secondary Windows VM install |

---

## 5. Remaining UX Observations & Limitations

1. **Header excerpt vs. substantive body ranking**: Because DeepSeek Flash uses a strict `2,048`-token conservative `1 byte = 1 token` wire guard (`<= 1,792` wire bytes), selecting `[src-1]` (the `444`-char PEP 695 metadata header) left insufficient room to include `[src-2]`/`[src-3]` (which held the `def max[T]` and `classClassA[T: str]` syntax examples) in the same single call. A future ranking improvement should demote HTML header/nav/metadata blocks below substantive body sections so the highest-ranked `[src-1]` excerpt carries the core technical content.
2. **Synthesis model header display**: The top conversation header displays the chat composer's default cloud selection (`OpenAI · gpt-6-luna · Live`) while the grounded assistant bubble accurately attributes `Assistant · deepseek · deepseek-flash`.
3. **Max reservation preview display**: `#synthesis-preview` displays the profile ceiling (`$0.250000`) rather than DeepSeek's exact per-turn reservation bound (`$0.001229`); showing the exact `tariff.bound(...)` in the UI preview is a small polish item.
4. **Sidebar titles**: Untitled conversations still show `"Untitled conversation"` in the sidebar.
5. **No P3-04 work started**: Ready for owner review and scoping of **P3-04**.
