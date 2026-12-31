# ADR-0001: Modular Monolith and Local-First Architecture

- **Status:** Accepted
- **Date:** 2026-12-06
- **Amended by [ADR-0017](0017-phase4-remote-access.md), 2026-12-26:** the hosted relay is replaced by Tailscale Serve and a separate local gateway process, which is the one exception to "one application process". Offline queueing is deferred. The core stays on `127.0.0.1` in Phase 4.

## Architectural Context
`AI-Assistant` is a personal, permission-controlled digital operator for a single owner running primarily on Windows 11. It must:
- Coordinate natural-language (and later voice) tasks across OpenAI and Google Gemini.
- Operate safely within an initial USD 30/month incremental runtime budget.
- Protect private files, local repositories, and credentials on the user's machine.
- Support future Windows desktop UI Automation (Phase 2), bounded browser and coding-agent workflows (Phase 3), remote PWA task submission and offline queuing (Phase 4), and voice. ADR-0006 places basic voice in Phase 2, advanced voice in Phase 5, and preserves scoped memory/autonomy in Phase 6.

## Decision
Build `AI-Assistant` as a **local-first modular monolith** in Python 3.12+ with strict internal module boundaries and one application process, backed initially by local SQLite persistence (`D:\AI-Assistant\data\assistant.db`) and an owner-authenticated loopback FastAPI server (`127.0.0.1`). Keep a single application process. Use an explicit **desktop process boundary** where Windows OS security requires it (the Phase 2 per-user interactive desktop controller) and a thin **authenticated outbound relay** only when remote mobile access is added (Phase 4).

## Component Boundaries
- **Phase 1 Core Monolith (`src/ai_assistant/`):**
  - `Configuration`: `pydantic-settings` loading `.env` / environment defaults (`127.0.0.1`, budget caps, allowlisted workspace roots).
  - `FastAPI API`: Loopback HTTP intake, status, approval decision, audit, and emergency-stop endpoints.
  - `Agent / Orchestrator` & `Task Manager`: The Task Manager owns the [canonical task and step states](../05_DATA_AND_TASK_LIFECYCLE.md). The Orchestrator coordinates checkpoints, bounded retries, timeouts and startup recovery through it.
  - `AI ModelGateway`: Provider-neutral adapter over Pydantic AI (`OpenAI` / `Gemini` / `TestModel`), usage tracking, and `UsageLimits`.
  - `Policy Engine` & `Approval Manager`: Deterministic default-deny authorization, R0–R4 risk classification, canonical path guards (`ADR-0004`), and fingerprinted single-use expiring approvals (`ADR-0005`).
  - `Tool Registry` & `Background Worker`: Typed, allowlisted tools (`shell=False`, fixed executables, output caps) executed asynchronously off blocking event-loop paths.
  - `Task Verifier`: Independent postcondition verification before transitioning any task to `SUCCEEDED`.
  - `SQLite Persistence`: Single-writer WAL-mode persistence (`ADR-0003`) behind storage repository interfaces.
- **Future-Phase Boundaries (Deferred):**
  - `Windows Execution Controller` (Phase 2): Separate interactive user-session process communicating via user-SID-restricted Named Pipe or authenticated loopback IPC.
  - `Browser Automation` & `Coding Agent Adapters` (Phase 3): Isolated Playwright profiles and CLI/API coding-agent adapters inside isolated `git worktree` sandboxes.
  - `Remote Relay` (Phase 4): Thin cloud coordinator accepting mobile PWA requests, queueing tasks while the laptop is offline, and relaying only over an authenticated outbound TLS channel opened by the laptop.
  - `Voice Interface`: ADR-0006 specifies Phase 2 local push-to-talk/STT/TTS through the conversation engine, with Phase 5 advanced voice.
  - `Scoped memory and autonomy` (Phase 6): Checkpoints, scheduling and bounded delegation.

## Local-First Execution, FastAPI & Background Worker
- Binding FastAPI strictly to `127.0.0.1` avoids exposing local device tools to the LAN or internet in Phases 1–3.
- In-process background execution runs tasks concurrently up to configured limits using cooperative cancellation, wall-clock timeouts, and SQLite state checkpoints (`BEGIN IMMEDIATE` short transactions).

## Future Windows Interactive Execution Process (Phase 2)
Windows enforces **Session 0 Isolation** (services cannot interact with the user desktop) and **UIPI** (User Interface Privilege Isolation). Therefore, desktop UI Automation (`winapp ui` / UIA) cannot live inside a headless background service. Phase 2 will run a separate per-user interactive session process (Session 1+) that detects locked/non-interactive desktops (`no_interactive_desktop`), requires explicit window targeting, and accepts only policy-authorized action envelopes over authenticated local IPC.

## Future Android and Remote Architecture (Phases 4–5)
- **PWA Before Native Android:** Phase 4 delivers a responsive mobile PWA backed by an authenticated outbound Remote Relay. The laptop initiates the outbound TLS connection with device identity, short-lived rotating credentials, replay protection, and revocation. When the laptop is offline, tasks queue safely in the relay and execute only after reconnection and re-authorization.
- **Voice Integration:** Under ADR-0006, Phase 4 reuses Phase 2 voice via the PWA, and Phase 5 adds advanced speech. Transcripts use the same conversation and action policy pipeline; spoken commands never bypass R3 human confirmation for high-impact actions.

## Alternatives Considered
1. **Microservices (separate API, orchestrator, policy, tool, and DB services + Redis/Docker):** Rejected for Phases 1–3 due to unnecessary operational complexity, Docker/broker overhead, network serialization latency, and cost against the USD 30/month target for a single user.
2. **Cloud-First Always-On Execution:** Rejected because private files, local Git repositories, and Windows desktop apps reside on the user's laptop, and always-on cloud compute erodes the USD 30/month budget while increasing credential/data exposure.

## Trade-offs & Security Implications
- **Pros:** Minimal operational surface, zero idle cloud cost, strong compile-time/runtime typing across modules, easy local debugging, and clean internal boundaries enabling future extraction if needed.
- **Cons:** Single-machine availability while the laptop is asleep/offline (addressed in Phase 4 via outbound relay queueing); requires strict internal discipline so storage/provider internals do not leak across module boundaries.
- **Security:** Keeps API keys local and mediates data egress under the application policy, enforces loopback-only exposure in Phases 1–3, and isolates interactive desktop input behind a separate process boundary in Phase 2.

## Consequences
- All Phase 1 code lives cleanly under `src/ai_assistant/` with strict module boundaries (`api`, `orchestrator`, `policy`, `tools`, `llm`, `storage`, `domain`).
- Docker, PostgreSQL, Redis, Temporal, and microservices remain explicitly prohibited until a later phase ADR justifies them.

Phase 0B-2 clarifications: [architecture](../03_ARCHITECTURE.md), [storage](0003-sqlite-first.md), [dispatch](0005-policy-approval-and-safe-execution.md) and [API and egress](../06_TOOL_AND_API_CONTRACTS.md) govern Phase 1 implementation.

[ADR-0006](0006-local-first-hybrid-intelligence-and-conversation.md) adds conversation, direct routing and a separate loopback Ollama runtime without changing the one-process application, SQLite or desktop isolation decisions.
