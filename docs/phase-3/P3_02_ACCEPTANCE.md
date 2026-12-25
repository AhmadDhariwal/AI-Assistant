# P3-02 — Offline Retrieval, Source Trust & Prompt-Injection Acceptance Report

Date: 2026-12-20. Branch: `feature/P2` · HEAD: `19d9376f03e344d979e550311852bec9c3dd2654`.
Scope: **P3-02 offline retrieval architecture, contracts, implementation, and deterministic
verification only.** Zero new dependencies, zero schema migrations, zero API expenditure,
and zero external network, browser, coding-agent, or remote access activation.

**Final disposition: PASS for P3-02 offline retrieval engineering and verification.**
Consolidated offline regression: **953 passed, 1 skipped in 295.84s (`4m55s`), exit 0**.

---

## 1. Verified Starting Baseline & Reconciliation

- **Branch / HEAD**: `feature/P2` @ `19d9376f03e344d979e550311852bec9c3dd2654`.
- **Reconciliation note**: All **33 P3-01C paths** reported as unstaged in the handover
  are **staged in the Git index** (`33` cached entries, `0` unstaged modifications at
  start). Every staged entry was preserved untouched; no `git add`, `git reset`,
  `git commit`, `git push`, or `.env` change was performed.
- **Preserved baselines**: P3-01A DeepSeek live qualification (approval consumed),
  P3-01B launcher/runtime acceptance, P3-01C / ADR-0011 hybrid boundary (`919 passed, 1 skipped`),
  Phase 2 production Direct denial, voice/desktop commissioning gates, and SQLite v3 ledger.

## 2. Delivered Architecture & Contracts

See [P3-02 Retrieval Architecture & Threat Model](P3_02_RETRIEVAL_ARCHITECTURE_AND_THREAT_MODEL.md)
for the Mermaid dataflow diagram, trust hierarchy, layered prompt-injection threat model,
and usage example.

Key deliverables:
- **Typed provider-neutral contracts** (`src/ai_assistant/retrieval/contracts.py`):
  `TrustLabel` (strictly separating `OWNER_INSTRUCTION`, `SERVER_POLICY`,
  `RETRIEVED_LOCAL_DOCUMENT`, `EXTERNAL_PUBLIC_FIXTURE`, `MODEL_GENERATED`, and
  `VERIFIED_TOOL_RESULT`), `RetrievalLimits`, `RetrievalQuery`, `SourceIdentity`,
  `ExcerptLocation`, `RetrievedExcerpt`, `SourceCitation`, `RetrievalBundle`,
  `AssembledContext`, `RetrievalAnswer`, `ExternalRetrievalRequest`, and `RetrievalError`.
- **Source trust & layered prompt-injection defense** (`src/ai_assistant/retrieval/trust.py`):
  - Authority mapping enforces `data_only` for all retrieved/fixture/model/tool content.
  - Conservative classification attaches `WORKSPACE_SOURCE`, `SYNTHETIC_TEST`, `PUBLIC`,
    `PERSONAL`, and `SENSITIVE`, while rejecting credentials and exact configured secrets.
  - Advisory-only `detect_injection_signals()` tags 6 attack categories (explicitly not
    treated as complete protection).
  - `sanitize_envelope_text()` neutralizes boundary-breakout markers without mutating
    provenance digests.
  - `verify_provenance()` and `verify_reply_safety()` enforce digest integrity, trust
    labels, zero unsolicited tool proposals, and zero credential leaks.
- **Controlled offline sources & RETRIEVE-03 gate** (`src/ai_assistant/retrieval/sources.py`):
  - `WorkspaceTextSource` delegates NTFS handle-by-handle validation, symlink/junction/hardlink
    denial, `relative_path()` blocking, UTF-8/control-char/credential screening, and SHA-256
    `ReadEvidence` directly to the existing `WindowsPathGuard`.
  - `FixtureSource` serves immutable synthetic/public offline documents with bounded size,
    control-char checks, optional `expected_sha256` verification, and secret rejection.
  - `ExternalRetrievalGate` enforces RETRIEVE-03 preconditions across all four future
    adapters (`public_search`, `public_browser`, `authenticated_site`, `chatgpt_browser`)
    and fails closed with `RETRIEVAL_EXTERNAL_DISABLED`.
- **Deterministic lexical search & context assembly** (`src/ai_assistant/retrieval/search.py`):
  Zero-dependency tokenizer, line-preserving bounded chunker, integer lexical scoring,
  deterministic tie-breaking, `verify_bundle()`, and `assemble_context()` separating
  `SERVER_POLICY` instructions, `OWNER_INSTRUCTION` query, and `<retrieved_data>` JSON
  data envelope with strict `max_context_chars` fail-closed enforcement.
- **Gateway & orchestrator integration** (`src/ai_assistant/retrieval/orchestrator.py`):
  `RetrievalOrchestrator` enforces `ExecutionGate` + `system_control` Emergency Stop,
  runs file I/O outside DB transactions, writes redacted `audit_events` metadata only
  (never raw query/document text), routes strictly from owner/server inputs via
  `llm/routing.py:route()`, passes `tools=()`, preserves the single-active-inference slot,
  enforces exact destination-bound `Grant`s for cloud egress, and handles `insufficient`
  and `unavailable` deterministically without invoking any model.
- **Minimal backwards-compatible gateway addition** (`src/ai_assistant/llm/gateway.py`):
  Optional `grants: tuple[Grant, ...] = ()` keyword parameter on `ModelGateway.offline()`
  so granted `WORKSPACE_SOURCE`/`PUBLIC` retrieval contexts work cleanly through `mock`
  without weakening `privacy.authorize()` or affecting existing callers.

## 3. Verification Results & Durations

| Check | Result | Duration |
| --- | --- | ---: |
| Focused P3-02 suite (`tests/integration/test_retrieval.py`) | **34 passed** | `4.58s` |
| Ruff check (`src tests`) | **All checks passed** | — |
| Ruff format (`src tests`) | **146 files already formatted** | — |
| Mypy | **Success: no issues found in 96 source files** | — |
| Offline dependency lock (`uv lock --check --offline`) | **93 packages resolved** | `1ms` |
| `git diff --check` | **exit 0** (existing LF/CRLF notices only) | — |
| Consolidated offline regression (`P104_RUN_BROWSER_FIXTURE=1`, excluding `test_authenticated_fixture.py`) | **953 passed, 1 skipped** (`919 + 34 = 953`, exit 0) | `295.84s` (`4m55s`) |

Covered by `tests/integration/test_retrieval.py` (34 cases):
- Relevant vs irrelevant lexical retrieval, exact line/char locations, `insufficient` without model call, `unavailable` source.
- Provenance SHA-256 verification and tamper rejection (`RETRIEVAL_PROVENANCE_INVALID`).
- Trust-label separation across all 6 `TrustLabel` values and elevation denial (`RETRIEVAL_TRUST_VIOLATION`).
- Prompt-injection tests across 6 attack classes (instruction override, credential disclosure, tool/command request, external network request, provider/consent bypass, boundary escape), routing immutability, zero tool execution, reply proposal denial, and secret-leak denial.
- Real disposable Windows NTFS workspace security: traversal (`..`), absolute paths, `.env`, `.git`, `credentials/`, `secrets/`, `id_rsa`, `*.pem`, `*.key`, `CON`, NTFS directory junction escape, NTFS hardlink escape, unsupported `.pdf`, `\x00` control bytes, invalid UTF-8, oversized file (`> 32768` B), credentialed file, and `max_files` limit.
- Unauthorized cloud egress (`EGRESS_DENIED` without exact `Grant`s covering instructions + owner message + retrieved envelope), `SENSITIVE`/`PERSONAL` classification checks, and successful granted streaming DeepSeek retrieval via injected mock transport (`budget_reservations == 1`, zero real HTTP).
- Context limit fail-closed without silent truncation (`RETRIEVAL_CONTEXT_LIMIT`).
- Cooperative cancellation (`RETRIEVAL_CANCELLED`), Emergency Stop (`STOP_ACTIVE`), and shared inference slot contention (`INFERENCE_BUSY`).
- RETRIEVE-03 disabled-external gate across all 4 future external adapters (`public_search`, `public_browser`, `authenticated_site`, `chatgpt_browser`).

Not repeated (per plan): consumed DeepSeek live qualification, historical OpenAI/Gemini
live qualifications, formal Direct hardware qualification, model benchmarks, physical
voice tests, and real desktop mutation tests.

## 4. Exact Changed Files (P3-02)

- **New package** (untracked):
  - `src/ai_assistant/retrieval/__init__.py`
  - `src/ai_assistant/retrieval/contracts.py`
  - `src/ai_assistant/retrieval/trust.py`
  - `src/ai_assistant/retrieval/sources.py`
  - `src/ai_assistant/retrieval/search.py`
  - `src/ai_assistant/retrieval/orchestrator.py`
- **New test suite** (untracked):
  - `tests/integration/test_retrieval.py`
- **New documentation** (untracked):
  - `docs/phase-3/P3_02_RETRIEVAL_ARCHITECTURE_AND_THREAT_MODEL.md`
  - `docs/phase-3/P3_02_ACCEPTANCE.md`
- **Modified working-tree files** (unstaged, preserving all 33 staged P3-01C index entries):
  - `src/ai_assistant/llm/gateway.py` (optional `grants` param on `ModelGateway.offline`)
  - `docs/08_ROADMAP_AND_GATES.md`
  - `docs/phase-3/DEEPSEEK_HANDOFF.md`

## 5. Dependencies, Expenditure & Security Limitations

- **New dependencies**: **None** (`pyproject.toml` and `uv.lock` unchanged).
- **Database migrations**: **None** (schema remains v3).
- **API expenditure**: **$0.00** (zero live network requests).
- **Security limitations**:
  - Advisory prompt-injection regexes are not complete defenses; safety relies on structural envelopes, typed contracts, zero-tool enforcement, and deterministic routing/egress gates.
  - Lexical search does not provide semantic/synonym matching.
  - `WindowsPathGuard.list()` fails closed on any non-single-link file in a scanned directory.
  - `ExternalRetrievalGate` keeps all external search/browser/authenticated/ChatGPT adapters disabled.
  - Existing Phase 2 production Direct, Ollama isolation, voice, desktop, and independent provider billing reconciliation gates remain open.

## 6. Readiness for P3-03

**Ready for separately authorized P3-03 planning / offline contracts (NOT started).**
Any P3-03 package introducing public search, public browser automation, authenticated
site use, ChatGPT browser sessions, or specialist coding agents must satisfy its own
owner-approved ADR plus the applicable RETRIEVE-03 / AGENT-ISO-01/02 gates before
enabling any external network, browser profile, or child-process execution boundary.
