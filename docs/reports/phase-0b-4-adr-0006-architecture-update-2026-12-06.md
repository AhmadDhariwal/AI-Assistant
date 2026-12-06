# Phase 0B-4 — ADR-0006 architecture and blueprint synchronization

**READY FOR INDEPENDENT REVIEW**

[ADR-0006](../adr/0006-local-first-hybrid-intelligence-and-conversation.md) is **proposed pending independent review and owner acceptance**. It translates the owner's hybrid intelligence, early voice and controlled API decisions into the existing modular monolith. Phase 1 and P1-01 were not started or authorized. The earlier [Phase 0B-3 evidence](phase-0b-final-owner-decisions-2026-12-06.md) remains historical baseline evidence.

## Proposed architecture

```mermaid
flowchart TD
    U["Owner local chat"] --> A["Authenticated FastAPI"]
    A --> C["Conversation manager and SSE"]
    C --> H["Deterministic hybrid router"]
    H -->|Direct skill| T["Task Manager for explicit action"]
    H -->|Local interpretation| G["Shared policy and dispatch gate"]
    H -->|Approved cloud test| B["Egress and durable budget reservation"]
    B --> G
    H -->|Authorized Phase 3 specialist| T
    T --> G
    G --> M["ModelGateway: local Ollama or authorized provider"]
    G --> X["Typed executor and verifier"]
    M --> C
    X --> T
    C --> S["SQLite conversations, turns and messages"]
    T --> S
    B --> S
```

FastAPI owns host/origin/authentication and stream delivery. The conversation manager owns history, revisions and generation stop, while the Task Manager owns action execution state. The router chooses direct skills, local inference or a separately authorized escalation. The registry, deterministic policy, approval manager, shared gate, executor and verifier mediate all tool actions regardless of their source. The ModelGateway owns provider-specific translation, privacy and usage reporting. SQLite keeps the canonical records under a single application writer. See the [six architecture diagrams](../03_ARCHITECTURE.md).

## Local/cloud routing and hardware

Direct typed skills can run without a model when the action is explicit and enabled. Ollama is local-only on loopback with cloud features disabled; one model and one active inference initially. The owner-reported Windows 11 Pro i5-8365U host has four cores, eight logical processors, 16 GB RAM, Intel UHD 620 integrated graphics and a reported 512 GB SSD with 44 GB free on C: and 70 GB on D:. Plan for CPU-first operation. Small quantized Qwen candidates near 2B and 4B are evaluation targets, not chosen models. HW-01 specifies RAM, CPU, first-token latency, tokens/sec, tool-selection accuracy, English/multilingual instruction accuracy and concurrent application responsiveness. No hardware performance or provider feature parity is asserted. [Hardware and source evidence](../10_RESEARCH_REGISTER.md).

OpenAI and Gemini remain controlled, opt-in development/test destinations. Each attempt needs target and tariff validation, destination egress, bounded tokens and requests, retry/deadline limits, persisted reservation and actual usage settlement. Unknown pricing and unauthorized fallback fail closed. All providers, agents, retries and opted-in tests share the USD 27 operational ceiling under USD 30/month, with USD 3 protected. Ordinary tests and CI stay offline. Specialist CLI and browser adapters are separate from model-provider adapters. Their real permissions and billing need independent verification at Phase 3.

## Conversation, voice and phone

Phase 1 adds lightweight FastAPI HTML/CSS/JavaScript chat, authenticated SSE using fetch, persisted provider-neutral history, selection, generation stop, progress and approvals. Chat informs and clarifies; an explicit action creates a linked task. Generation stop does not cancel that task. SQLite keeps messages, turn state and association. Context is rebuilt server-side for each authorized destination. Client roles, tool data and provider selections cannot grant authority. Retention and deletion are prescribed in [lifecycle](../05_DATA_AND_TASK_LIFECYCLE.md); Phase 6 memory stays separately governed.

Phase 2 provides basic push-to-talk, local whisper.cpp STT, English-first transcripts and isolated Windows SAPI spoken output, with visible microphone status, basic cancellation and stop-speaking. Raw audio is not retained by default. Phase 4 reuses the local conversation IDs on the phone, with authenticated outbound TLS, reconnect and revision recovery, tasks/approvals and supported voice capture/playback. Automation and Ollama never become public endpoints. Phase 5 adds advanced speech, wake word and hands-free interaction, with owner opt-in for always-listening. Installed voices and multilingual performance remain subject to hardware tests.

## Security and privacy

The proposed local browser client keeps bearer authentication and strict loopback binding. It adds a single exact same-origin fetch path, in-tab bearer storage only, no CORS grants, no third-party assets, no token URLs, strict CSP, and origin/fetch-metadata checks before processing. Web, model and provider outputs remain untrusted. External history cannot inject trusted messages. Streaming and logs exclude secrets and hidden reasoning. The workspace and approvals in [ADR-0004](../adr/0004-workspace-security-boundary.md) and [ADR-0005](../adr/0005-policy-approval-and-safe-execution.md) remain enforced by contract. See [security](../04_SECURITY_AND_THREAT_MODEL.md) and [HTTP contract](../06_TOOL_AND_API_CONTRACTS.md).

## Files and backlog

Added ADR-0006 and this report. Updated README, documents 00–10, the canonical P1 backlog, all eight P1 work-package prompts, the Phase 1 entry prompt and Phase 2–6 prompts. ADR-0001/0002/0003/0005 were synchronized as applicable, with accepted decisions preserved and ADR-0006 labeled proposed. ADR-0004 was unchanged. The [backlog](../phase-1/P1_IMPLEMENTATION_BACKLOG.md) retains exactly P1-01 through P1-08 in order. Work tracks settings, chat storage, separate lifecycles, authenticated UI and streaming, routing and provider adapters, shared tool policy, orchestration, and acceptance.

## Verification and outstanding decisions

Official provider/adapter, runtime, speech and CLI references were checked and linked in the [research register](../10_RESEARCH_REGISTER.md). The local import-only probe returned `2.79.0 OllamaModel OllamaProvider` using the existing environment. No model runtime was started.

- Architecture check (isolated Python, exit 0): 174 relative Markdown links and anchors resolved. Eight ordered backlog headings and prompts were present. The six main Mermaid blocks were checked for phase boundaries and named flow steps; they were not rendered. The report diagram summarizes those same flows.
- `git -c core.safecrlf=false diff --check` and `git diff --cached --check`: exit 0, no whitespace errors. Opening-to-closing workspace hashes show changes only to 31 named Markdown files and the two new deliverables.
- `.venv/Scripts/python.exe -I -B -m pytest -p no:cacheprovider -p pytest_asyncio.plugin tests/unit/test_packaging.py`: exit 0, `1 passed in 0.03s`, with the existing pytest-asyncio fixture-scope warning. This verifies packaging, not any proposed runtime behavior.
- Git's index changed independently during the turn (opening listing hash `40ff2c06e66a8df3548bd35088e5cf13662a8427`, 40 entries; closing hash `c1150bd693521a23505faa993332bc99eaf052bf`, 52 entries). No staging or unstaging command was issued by this task. All 36 staged Markdown files with an opening text snapshot matched that snapshot after Git newline normalization. The two new deliverables are untracked. The observed staging was left intact.
- ADR-0004, pyproject.toml and uv.lock hashes matched the opening state. Metadata-only checks found unchanged size and last-write timestamps for the ignored .env and database. The demo repository was not accessed. No runtime behavior, native audio, local inference, remote connectivity or live provider behavior was tested.

The owner still needs to accept ADR-0006 after independent review and separately authorize P1-01. Model selection and resource thresholds await controlled hardware measurements. Approve the actual model download/install and storage path before provisioning. Phase 2 voice/device suitability, Phase 3 specialist account and network/billing constraints, and Phase 4 phone device permissions and retention approval remain later gates. No runtime implementation, dependency changes, provider API calls, model downloads, staging changes, commits or pushes in this assignment.
