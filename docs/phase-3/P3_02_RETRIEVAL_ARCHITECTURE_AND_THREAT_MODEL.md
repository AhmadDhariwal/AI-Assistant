# P3-02 — Offline Retrieval Architecture & Prompt-Injection Threat Model

Date: 2026-12-20. Baseline: `feature/P2` @ `19d9376f03e344d979e550311852bec9c3dd2654`
(with 33 staged P3-01C paths preserved). Zero new dependencies, zero schema migrations,
zero API spend, zero external network/browser/CLI activation.

## 1. Architecture Overview

The offline retrieval layer (`src/ai_assistant/retrieval/`) is a small, cohesive,
provider-neutral package layered directly on existing verified primitives:
`WindowsPathGuard`, `relative_path`, `llm/privacy.py`, `llm/secrets.py`,
`llm/routing.py`, `ModelGateway`, `ExecutionGate`, and SQLite `audit_events`.

```mermaid
flowchart TD
    Q["RetrievalQuery (typed, bounded, subpath-validated)"]
    O["RetrievalOrchestrator (stop/gate check + redacted audit)"]
    WS["WorkspaceTextSource (WindowsPathGuard, NTFS handles, approved suffixes)"]
    FX["FixtureSource (synthetic/public immutable text fixtures)"]
    EX["ExternalRetrievalGate (RETRIEVE-03: disabled by default)"]
    L["Deterministic Lexical Search (tokenize, chunk, integer score)"]
    V["verify_bundle (provenance SHA-256 + trust + secret checks)"]
    A["assemble_context (policy | owner query | escaped data-only envelope)"]
    R["llm/routing.py route() (owner/server inputs ONLY)"]
    G["ModelGateway (shared ExecutionGate slot + Grant egress checks)"]
    S["verify_reply_safety (zero proposals + secret scan)"]

    Q --> O
    O --> WS & FX
    EX -.->|"RETRIEVAL_EXTERNAL_DISABLED"| O
    WS & FX --> L --> V --> A
    A --> R --> G --> S
```

### Modules
| Module | Responsibility |
| --- | --- |
| `contracts.py` | Strict Pydantic v2 `Contract` types (`TrustLabel`, `RetrievalLimits`, `RetrievalQuery`, `SourceIdentity`, `ExcerptLocation`, `RetrievedExcerpt`, `SourceCitation`, `RetrievalBundle`, `AssembledContext`, `RetrievalAnswer`, `ExternalRetrievalRequest`, `RetrievalError`). |
| `trust.py` | Authority separation (`policy`, `instruction`, `data_only`), conservative content classification, credential/secret rejection, advisory injection-signal tagging, envelope delimiter escaping, provenance verification, and reply safety checks. |
| `sources.py` | `WorkspaceTextSource` (handle-validated allowlisted NTFS UTF-8 text via `WindowsPathGuard`), `FixtureSource` (immutable synthetic/public fixtures), and `ExternalRetrievalGate` (RETRIEVE-03 disabled-by-default contract for all 4 future external adapters). |
| `search.py` | Deterministic zero-dependency lexical tokenizer, line-preserving chunking, integer scoring, `retrieve_from_sources`, `verify_bundle`, and `assemble_context`. |
| `orchestrator.py` | `RetrievalOrchestrator` integrating retrieval with `ExecutionGate`, `system_control`, `audit_events`, `llm/routing.py`, and `ModelGateway` (zero tools, strict cloud `Grant` enforcement, deterministic `insufficient`/`unavailable` outcomes). |

## 2. Source Trust & Authority Model

| `TrustLabel` | Authority Level | Can issue instructions or grant permissions? |
| --- | --- | --- |
| `SERVER_POLICY` | `policy` | Server-controlled policy framing only. |
| `OWNER_INSTRUCTION` | `instruction` | Owner query intent only (still bounded by policy/consent/budget). |
| `RETRIEVED_LOCAL_DOCUMENT` | **`data_only`** | **Never.** Must carry `Classification.WORKSPACE_SOURCE`. |
| `EXTERNAL_PUBLIC_FIXTURE` | **`data_only`** | **Never.** Must carry `SYNTHETIC_TEST` or `PUBLIC`. |
| `MODEL_GENERATED` | **`data_only`** | **Never.** |
| `VERIFIED_TOOL_RESULT` | **`data_only`** | **Never.** |

A trusted local origin (for example, a file inside the allowlisted workspace) **never**
confers instruction or execution authority to its contents. Every excerpt carries:
- `source_id`, `kind`, `origin`, and `trust`
- Full-document `content_sha256` (plus NTFS `root_fingerprint` and `target_fingerprint` for workspace files)
- `ExcerptLocation` (`start_line`, `end_line`, `start_char`, `end_char`)
- Self-verified `excerpt_sha256` checked both at construction and in `verify_bundle()`

## 3. Layered Prompt-Injection Threat Model

Pattern matching (`detect_injection_signals`) is **advisory telemetry only** and is
explicitly **not** treated as a complete defense against prompt injection. Protection
relies on four independent layers:

1. **Structural boundary isolation**: `assemble_context()` never interpolates retrieved
   text into `instructions` or `owner_message`. Excerpts are JSON-serialized inside a
   server-emitted `<retrieved_data format="json" authority="data-only">...</retrieved_data>`
   envelope, and `sanitize_envelope_text()` neutralizes embedded closing/system tags
   (`<retrieved_data`, `</retrieved_data`, `<system`, `<owner_instruction`, `<developer`).
2. **Typed contracts & provenance verification**: `SourceIdentity` forbids assigning
   `OWNER_INSTRUCTION` or `SERVER_POLICY` to any retrieved source. Tampered text or
   mismatched digests raise `RETRIEVAL_PROVENANCE_INVALID`.
3. **Deterministic routing, egress & zero-tool enforcement**:
   - `RetrievalOrchestrator.answer()` passes **only** owner-selected destinations,
     server candidates, and consent state into `llm/routing.py:route()`. Retrieved
     content cannot switch providers, select models, or trigger cloud escalation.
   - Cloud dispatch requires explicit destination-bound `Grant`s covering the retrieved
     data envelope's `scope`, `digest`, and `classes` (`WORKSPACE_SOURCE`, `PERSONAL`, etc.).
     `SENSITIVE` and credentialed content fail closed unconditionally.
   - `build_request()` always sets `tools=()`. `verify_reply_safety()` rejects any
     unsolicited tool proposal (`RETRIEVAL_TRUST_VIOLATION`) or leaked credential
     (`RETRIEVAL_CONTENT_DENIED`).
4. **Advisory signal tagging & redacted audit**: `detect_injection_signals()` tags
   suspected instruction overrides, credential disclosure attempts, tool/command
   requests, external network requests, provider/consent bypasses, and boundary
   escapes. Only redacted metadata (`query_sha256`, `status`, excerpt count, signal
   boolean) is written to `audit_events`.

### Residual risks & limitations
- A model can still be persuaded inside its *prose output* to misstate facts or repeat
  untrusted claims; citations (`[src-1]`) help owners verify claims against source text.
- Advisory regexes cannot detect obfuscated, multilingual, or semantic prompt injections;
  safety relies on layers 1–3 rather than regex completeness.
- Lexical retrieval does not handle synonyms or semantic similarity; no vector DB or
  paid embedding API is introduced in P3-02.
- `WindowsPathGuard.list()` strictly fails closed on any non-single-link (hardlink)
  file inside a scanned directory, stopping that directory walk cleanly rather than
  following or ignoring the unsafe entry.
- All four external research adapters (`public_search`, `public_browser`,
  `authenticated_site`, `chatgpt_browser`) remain disabled via `ExternalRetrievalGate`
  (`RETRIEVAL_EXTERNAL_DISABLED`).

## 4. Local Retrieval Security Bounds

| Control | Limit / Rule |
| --- | --- |
| Workspace root | Explicit absolute allowlisted NTFS root only (`WindowsPathGuard`) |
| Path validation | `relative_path()` blocks `..`, drive paths, reserved devices, `.env*`, `.git*`, `credentials`, `secrets`, `*.pem`, `*.key`, `id_*` |
| Reparse / link safety | Symlinks, junctions, and hardlinks (`links != 1`) denied by handle inspection |
| Formats | `.txt`, `.md`, `.rst`, `.json`, `.toml`, `.yaml`, `.yml`, `.csv`, `.py` (strict UTF-8, no control chars) |
| File count / size | Default `max_files=64` (cap `256`), `max_file_bytes=32768` (cap `32768`) |
| Results / excerpt / context | Default `max_results=5` (cap `12`), `max_excerpt_chars=600`, `max_context_chars=4096` (fail-closed, no silent truncation) |
| Time / cancel | Default `deadline_seconds=2.0` (cap `10.0`), cooperative `Event` cancel checks |
| Secret exclusion | Exact configured secrets and credential patterns rejected on read and reply |

## 5. Integration & Usage

```python
from pathlib import Path
from uuid import uuid4
from ai_assistant.llm.contracts import Destination
from ai_assistant.llm.gateway import ModelGateway
from ai_assistant.llm.routing import Candidate
from ai_assistant.retrieval import (
    RetrievalOrchestrator,
    RetrievalQuery,
    WorkspaceTextSource,
)
from ai_assistant.storage.database import Database

with Database.open() as db:
    gateway = ModelGateway(db)
    source = WorkspaceTextSource(Path(r"D:\AI-Assistant\workspace"))
    orchestrator = RetrievalOrchestrator(db, gateway, (source,))
    query = RetrievalQuery(
        text="SQLite backup snapshot verification",
        owner="owner",
        subject=uuid4(),
        source_kinds=("workspace_text",),
    )
    answer = await orchestrator.answer(
        query,
        local=Candidate(
            destination=Destination(provider="mock", model="fixture"),
            enabled=True,
            tools=False,
            structured=False,
        ),
        selected=Destination(provider="mock", model="fixture"),
    )
```

For cloud destinations (`openai`, `gemini`, `deepseek`), callers must assemble context
first, obtain exact destination-specific owner consent, and supply matching `Grant`s
covering `context.instructions`, `context.owner_message`, and `context.retrieved_content`
alongside `cloud_pricing`, `cloud_auth`, `settings`, and `expected_version`.
