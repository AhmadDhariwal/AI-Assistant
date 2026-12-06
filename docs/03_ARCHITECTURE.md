# Architecture baseline

Phase 0B defines a local-first modular monolith. Python 3.12, FastAPI, Pydantic AI, OpenAI/Gemini adapters and SQLite remain the approved stack. [ADR-0006](adr/0006-local-first-hybrid-intelligence-and-conversation.md) records the owner-accepted blueprint below. It adds local inference and conversation to the Phase 1 design. The package baseline is not a runtime implementation.

| Component | Authority |
| --- | --- |
| Configuration/bootstrap | Owns validated secrets, loopback binding, process singleton and startup/shutdown checks. |
| FastAPI | Authenticates the owner, validates typed requests and delegates to application services. |
| Conversation Manager | Owns server-side chat history, revisions, stream events and cancellable turns. Explicit action requests hand off to Task Manager. |
| Hybrid router | Checks direct skills first, considers a benchmarked local profile, and escalates only within approved cloud or specialist scope. |
| Task Manager | Sole owner of task/step state, CAS versions, intake replay, worker claims and recovery. |
| Background Worker | Schedules bounded claims in one process. Requests transitions through Task Manager. |
| Orchestrator | Drives the plan, pause/resume, bounded retries and verification. Never calls providers or tools around the gate. |
| ModelGateway | Owns Ollama/OpenAI/Gemini translation, neutral history mapping, privacy profiles, normalized proposals and egress. Offline/mock is the default. Explicit OpenAI/Gemini live test runs use the same dispatch gate and persistent ledger, shared across provider and run: USD 27 operational ceiling within USD 30/month, with USD 3 protected. Provider types remain behind the boundary. |
| Tool Registry and Policy | Registry defines closed schemas and candidates. Policy evaluates exact scope, risk and permission. |
| Approval Manager | Records owner decisions bound to immutable actions. Gate consumes approval atomically with dispatch intent. |
| Execution gate and executor | Order dispatch against stop and cancellation. Start only authorized, durable attempts; handle cleanup and report evidence. |
| Task Verifier | Independently classifies postconditions and uncertainty. |
| SQLite repositories | One process, one writer, bounded readers, WAL FULL on disk and single-connection memory tests. Audit, reservations and recovery are durable. |

[Storage ADR](adr/0003-sqlite-first.md), [workspace decision](adr/0004-workspace-security-boundary.md), [execution ADR](adr/0005-policy-approval-and-safe-execution.md), [canonical lifecycle](05_DATA_AND_TASK_LIFECYCLE.md), [API and egress](06_TOOL_AND_API_CONTRACTS.md).

| Future phase | Boundary |
| --- | --- |
| 2 | Per-user Windows controller over authenticated IPC. Basic push-to-talk (local whisper.cpp) and spoken replies (isolated Windows SAPI). |
| 3 | Isolated browser adapter and separate approved specialist coding-agent adapter (e.g. Codex CLI/Gemini CLI) in an isolated worktree. |
| 4 | Mobile PWA with shared conversation IDs, reconnect, task/approval updates and supported phone voice. Blocked until an owner-accepted transport ADR. |
| 5 | Advanced voice: wake word with explicit opt-in, hands-free, VAD, streaming, barge-in and advanced audio devices. |
| 6 | Selective long-term memory and bounded autonomy, separate from chat history. |

## 1. Overall system

```mermaid
flowchart TD
    Owner --> API["Local chat and authenticated FastAPI"]
    API --> C["Conversation manager and SSE"]
    C --> H["Hybrid router"]
    H --> O
    C --> DB
    C --> TM
    API --> TM["Task Manager"]
    API --> A["Approval Manager"]
    Worker["Bounded worker"] --> TM
    Worker --> O["Orchestrator"]
    O --> TM
    O --> P["Deterministic policy"]
    P --> R["Typed tool registry"]
    O --> G["Serialized execution gate"]
    P --> G
    A --> G
    API --> G
    G --> E["Local executor"]
    G --> M["ModelGateway transport"]
    M --> L["Ollama on loopback with OS network denial"]
    M --> B["Authorized provider tests with ledger"]
    E --> V["Independent verifier"]
    V --> TM
    TM --> DB["SQLite repositories and single writer"]
    G --> DB
    M --> DB
```

## 2. Task lifecycle excerpt

```mermaid
sequenceDiagram
    participant C as Owner
    participant T as API and Task Manager
    participant W as Worker and Orchestrator
    participant G as Gate
    participant V as Verifier
    C->>T: Authenticate, check replay, persist QUEUED
    W->>T: Claim for PLANNING
    W->>T: Persist validated plan, READY
    opt Approval required
        W->>T: Pause AWAITING_APPROVAL
        C->>T: Bind decision to reviewed action, READY
    end
    W->>G: Authorize and commit dispatch intent
    G->>T: RUNNING and registered launch
    W->>T: Persist result, VERIFYING
    W->>V: Check postconditions
    V->>T: READY for next step or SUCCEEDED at completion
    Note over T,V: Cancellation and uncertainty follow the canonical state table
```

## 3. Approval, dispatch and stop ordering

```mermaid
sequenceDiagram
    participant A as Approval Manager
    participant G as Shared gate
    participant D as SQLite writer
    participant E as Executor
    A->>D: Persist owner decision, leave approval unconsumed
    alt Dispatch wins ordering
        G->>D: Check state, TTL, scope and latch; consume and commit intent
        G->>E: Register and start under gate
        G->>D: Later stop commits latch and cancel intent
        G->>E: Request cleanup and observe quiescence
    else Stop wins ordering
        G->>D: Commit latch and cancellation
        G-->>E: Later dispatch denied
    end
```

## 4. Instruction routing and privacy

```mermaid
flowchart LR
    I["Classify owner instruction"] --> D{"Direct skill matches?"}
    D -->|Yes| P["Shared policy and execution gate"]
    D -->|No| L{"Local profile eligible?"}
    L -->|Yes| G["Gate admits bounded loopback inference"]
    G --> M["Ollama proposes or replies"]
    L -->|No| X{"Explicit escalation allowed?"}
    X -->|No| C["Clarify or report limitation"]
    X -->|Cloud test| E["Egress check and reserve under USD 27"]
    E --> B["Gate admits approved provider attempt"]
    B --> R["Settle usage or retain uncertain hold"]
    R --> T{"Explicit action requested?"}
    M --> T
    T -->|Yes| P
    T -->|No| S["Stream conversation response"]
    X -->|Specialist in Phase 3| P
    P --> V["Authorized action and postcondition verification"]
```

## 5. Future Windows controller

```mermaid
flowchart LR
    Mic["Phase 2 push-to-talk"] --> STT["Local whisper.cpp"]
    STT --> C["Conversation engine"]
    C --> TTS["Isolated Windows SAPI"]
    P["Background policy and gate"] --> I["Authenticated local IPC"]
    I --> U["Per-user controller"]
    U --> W{"Correct unlocked session and target?"}
    W -->|Yes| A["Allowlisted UI Automation"]
    W -->|No| F["Fail closed"]
```

## 6. Future transport-neutral remote task flow

```mermaid
sequenceDiagram
    participant P as Mobile PWA
    participant R as Owner-approved gateway or relay
    participant L as Laptop assistant over protected channel
    P->>R: Send chat message, task or approval with shared IDs
    R->>R: If supported and authorized, queue with TTL
    L->>R: Connect or reconnect
    R-->>L: Deliver replay-checked envelope
    L->>L: Re-authorize using current local policy
    L-->>R: Return conversation revision, task status and approval needs
    R-->>P: Resume from cursor, display chat and progress
```

## Phase 4 transport decision (blocked)

All options preserve app-level device enrollment, authentication and authorization, TLS, revocation, replay resistance and cursor recovery. The phone reaches only a purpose-built assistant gateway; FastAPI control internals, raw Windows automation and Ollama stay private. Minimize audio/content retention and reauthorize before dispatch. No public exposure of a local port or assumption of offline queuing. For transports without a durable relay queue, show offline state and retry idempotently after reconnect. Phone microphone/playback stay capability- and consent-gated.

| Candidate | Reachability and tradeoffs |
| --- | --- |
| Private VPN | Enrolled phone and laptop/gateway communicate on a private network. Restrict device/port routes and keep app auth. Requires VPN setup and revocation. Laptop-offline service or queuing is separate. |
| Secure tunnel | An outbound connector publishes only a hardened gateway behind authenticated ingress, never raw loopback services. Review operator TLS termination, public ingress exposure, availability, content handling and recurring cost. |
| Authenticated relay | Laptop makes an outbound authenticated TLS connection; phone authenticates to a scoped relay. Optional bounded encrypted store-and-forward needs separate retention/key ownership decisions. Adds hosted trust, reliability and budget obligations. |

Select only after an owner-accepted ADR records threat model, who can read content, identity/revocation, offline behavior, hosting/cost, and an explicit paid-service approval if needed. No option or paid provider is selected here. Existing accepted outbound relay language remains a candidate for this Phase 4 decision; it does not authorize transport implementation. See [roadmap](08_ROADMAP_AND_GATES.md).
