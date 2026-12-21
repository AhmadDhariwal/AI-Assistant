# API-to-Screen Integration Inventory

Maps every route in `src/ai_assistant/api/app.py` and schema in `src/ai_assistant/api/schemas.py` to its Angular service, Signal store, and feature route.

## 1. Implemented Backend Endpoints (Live Contract Parity)

| Method & Path | Auth / Headers | Request / Response Schema | Angular Store / Service | Screen(s) |
| --- | --- | --- | --- | --- |
| `GET /health` | Public | `{status: "ok"}` | `ApiClientService` | Shell / Diagnostics |
| `POST /api/v1/auth/session` | Public same-origin + `X-Assistant-Client: local-chat` | `PairingRequest` → `SessionResponse` | `AuthService` | `PairingGateComponent` |
| `POST /api/v1/auth/session/revoke` | Bearer browser | `Empty` → `204` | `AuthService` | Shell header (`Sign out`) |
| `GET /api/v1/system/status` | Bearer | `SystemStatus` | `SystemStore` | Shell, Chat, Research, Settings, Right Panel |
| `POST /api/v1/system/emergency-stop` | Bearer | `StopRequest` (`activate`/`reset` + `expected_generation`) → `StopResponse` | `SystemStore` | Shell header (Emergency Stop / Reset Stop) |
| `GET /api/v1/conversations` | Bearer | `Page<ConversationSummary>` | `ConversationStore` | Left sidebar history |
| `POST /api/v1/conversations` | Bearer | `ConversationRequest` (`title`) → `ConversationSummary` | `ConversationStore` | Sidebar `New conversation`, Chat |
| `GET /api/v1/conversations/{id}` | Bearer | `after`, `limit` → `ConversationDetail` | `ConversationStore` | `/chat` |
| `POST /api/v1/conversations/{id}/consent` | Bearer | `ChatConsentRequest` → `ChatConsentResponse` | `ConversationStore` | `/chat` (cloud consent flow) |
| `POST /api/v1/conversations/{id}/messages` | Bearer + `Idempotency-Key` + optional `X-Voice-Lease` | `MessageRequest` → `TurnView` | `ConversationStore` | `/chat` |
| `POST /api/v1/conversations/{id}/stop` | Bearer | `StopTurnRequest` → `TurnView` | `ConversationStore` | `/chat` (`Stop generation`) |
| `GET /api/v1/conversations/{id}/turns/{turn_id}/events` | Bearer + optional `Last-Event-ID` | SSE (`text_delta`, `progress`, `approval_required`, `done`, `error`) | `TurnStreamService` | `/chat`, Right Panel Activity |
| `POST /api/v1/conversations/{id}/retrieve` | Bearer | `WorkspaceRetrieveRequest` → `RetrievalTurnResponse` | `ResearchStore` | `/workspace`, `/chat` |
| `POST /api/v1/research/verify-account` | Bearer | `Empty` → `TavilyUsageView` | `ResearchStore` | `/research`, `/settings` |
| `POST /api/v1/conversations/{id}/research/authorize` | Bearer | `ResearchAuthorizeRequest` → `ResearchAuthorizationResponse` | `ResearchStore` | `/research` |
| `POST /api/v1/conversations/{id}/research` | Bearer | `ResearchExecuteRequest` → `ResearchTurnResponse` | `ResearchStore` | `/research` |
| `POST /api/v1/conversations/{id}/research/synthesize/consent` | Bearer | `ResearchSynthesisConsentRequest` → `ResearchSynthesisConsentResponse` | `ResearchStore` | `/research` (separate synthesis consent) |
| `POST /api/v1/conversations/{id}/research/synthesize` | Bearer | `ResearchSynthesisExecuteRequest` → `ResearchSynthesisResponse` | `ResearchStore` | `/research` |
| `POST /api/v1/tasks` | Bearer + optional `Idempotency-Key` | `TaskRequest` → `TaskSummary` | `TasksStore` | `/tasks` |
| `GET /api/v1/tasks` | Bearer | `status`, `limit`, `offset` → `Page<TaskSummary>` | `TasksStore` | `/tasks` |
| `GET /api/v1/tasks/{id}` | Bearer | `TaskDetail` | `TasksStore` | `/tasks`, Right Panel Activity |
| `POST /api/v1/tasks/{id}/cancel` | Bearer | `CancelRequest` → `TaskDetail` | `TasksStore` | `/tasks`, Right Panel Activity |
| `POST /api/v1/tasks/{id}/resume` | Bearer | `ResumeRequest` (`answer`/`retry`/`reconcile`) → `TaskDetail` | `TasksStore` | `/tasks` |
| `GET /api/v1/tasks/{id}/audit` | Bearer | `limit`, `offset` → `Page<AuditView>` | `TasksStore` | `/tasks` |
| `GET /api/v1/approvals` | Bearer | `status`, `task_id`, `limit`, `offset` → `Page<ApprovalView>` | `TasksStore` | `/approvals`, `/tasks`, Right Panel |
| `POST /api/v1/approvals/{id}/decision` | Bearer | `ApprovalDecision` (`approve`/`reject`, `fingerprint`, `expected_version`, `reason`) → `ApprovalView` | `TasksStore` | `/approvals`, `/tasks` |
| `GET /api/v1/voice` | Bearer browser | `VoiceAvailability` | `SystemStore` / `ConversationStore` | `/chat` Voice bar, `/settings` |
| `POST /api/v1/conversations/{id}/voice/capture` | Bearer browser | `VoiceStart` → `VoiceView` | `ConversationStore` | `/chat` Voice bar |
| `GET /api/v1/conversations/{id}/voice/{lease_id}` | Bearer browser | `VoiceView` | `ConversationStore` | `/chat` Voice bar |
| `POST /api/v1/conversations/{id}/voice/{lease_id}/command` | Bearer browser | `VoiceCommand` → `VoiceView` | `ConversationStore` | `/chat` Voice bar |
| `POST /api/v1/conversations/{id}/voice/speak` | Bearer browser | `SpeakTurn` → `VoiceView` | `ConversationStore` | `/chat` Voice bar |

## 2. Backend Gaps & Explicitly Blocked / Unimplemented Endpoints

| Capability | Current Backend Status | Angular UI Behavior |
| --- | --- | --- |
| Specialist coding-agent discovery & execution HTTP routes | **Not exposed over HTTP** — internal modules exist in `src/ai_assistant/coding/` under P3-04A/P3-04B; real agents remain `blocked` pending `AGENT-ISO-01` & `AGENT-ISO-02` | `/coding` displays real ADR-0013 `blocked` states by default with disabled execution. Opt-in `Development Fixture Preview` is clearly labeled `SIMULATED · Offline Only`. |
| Conversation rename / archive HTTP endpoint | **Not implemented** (`POST /api/v1/conversations` supports `title` on creation only; no `PATCH` route exists) | Users can name new conversations at creation time. Existing conversation rename is explicitly noted as awaiting a backend endpoint. |
| Hardware profile & provisioning plan HTTP endpoint | **CLI-only** (`scripts/Setup-AIAssistant.ps1 -Mode Plan -Json`) | `/settings` displays backend-derived status plus portable CLI inspection commands; never fabricates live CPU/RAM percentages. |
| Live coding-agent workspace file browser | **Not exposed over HTTP** (only `POST /api/v1/conversations/{id}/retrieve` exists for approved UTF-8 retrieval) | `/workspace` uses the real `retrieve` endpoint; `/coding` file tree is shown only inside the clearly labeled simulated fixture preview. |
