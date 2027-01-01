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
| `POST /api/v1/conversations/{id}/messages` | Bearer + `Idempotency-Key` (the server also accepts `X-Voice-Lease`, only with mode `conversation`; the new page never sends it) | `MessageRequest` → `TurnView` | `ConversationStore` | `/chat` |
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
| `PATCH /api/v1/conversations/{id}` | Bearer | `ConversationRenameRequest` → `ConversationSummary` | `ConversationStore` | Topbar `Rename`, Sidebar history |
| `POST /api/v1/conversations/{id}/deletion/review` | Browser session | `{}` → `ConversationDeletionReview` | `ConversationStore` | Sidebar history, Topbar `Delete` |
| `POST /api/v1/conversations/{id}/deletion` | Browser session + single-use approval | `ConversationDeleteRequest` → 204 | `ConversationStore` | Confirmation dialog |
| `GET /api/v1/coding/agents` | Bearer | `CodingAgentsResponse` (incl. `workflow_stages`, `real_execution_permitted: false`) | `CodingStore` | `/coding` |
| `POST /api/v1/coding/prepare` | Bearer | `CodingPrepareRequest` → `CodingPrepareResponse` (dry-run, always `blocked`) | `CodingStore` | `/coding` |
| `GET /api/v1/coding/proposals` | Bearer | `CodingProposalsResponse` (truthfully empty until commissioned) | `CodingStore` | `/coding` |
| `GET /api/v1/system/environment` | Bearer | `EnvironmentInfoResponse` (live hardware, setup plan, active UI) | `SystemStore` | `/settings` |
| `GET /api/v1/workflows` | Bearer | `conversation_id` → `Workflow[]` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows` | Bearer | `RequestPlan` → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat` |
| `GET /api/v1/workflows/{id}` | Bearer | `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows/{id}/planning/review` | Bearer | `PlanningRequest` → `ChatConsentReview` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows/{id}/planning` | Bearer | `PlanningConfirm` → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows/{id}/edit` | Bearer | `EditPlan` → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `GET /api/v1/workflows/{id}/recommendations` | Bearer | `Recommendation[]` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `GET /api/v1/workflows/{id}/handoff` | Bearer | `Handoff` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals`, `/research`, `/coding` |
| `POST /api/v1/workflows/{id}/evidence/refresh` | Bearer | `Empty` → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows/{id}/advance` | Bearer | `Start` (`revision`) → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |
| `POST /api/v1/workflows/{id}/cancel` | Bearer | `Empty` → `Workflow` | `WorkflowComponent` and its review and editor components | `/chat`, `/tasks`, `/approvals` |

## 2. Backend Gaps & Explicitly Blocked / Unimplemented Endpoints

| Capability | Current Backend Status | Angular UI Behavior |
| --- | --- | --- |
| Specialist coding-agent execution (`P3-04C`) | **Blocked pending commissioning** — discovery, dry-run preparation, proposals, and the 7-stage `workflow_stages` contract (`user_request` → `task_proposal` → `owner_approval` → `isolated_execution` → `independent_verification` → `diff_review` → `explicit_application`) are live over HTTP; real execution remains `execution_permitted: false` until `AGENT-ISO-01`/`02` and broker-only WFP rules pass. | `/coding` renders real discovery, the 7-stage P3-04C workflow contract, and dry-run policy preview with execution buttons strictly bound to `[disabled]="!agent.execution_permitted"`. Opt-in `Development Fixture Preview` is clearly labeled `SIMULATED · Offline Only`. |
| Live coding-agent workspace file browser | **Not exposed over HTTP** (only `POST /api/v1/conversations/{id}/retrieve` exists for approved UTF-8 retrieval) | `/workspace` uses the real `retrieve` endpoint; `/coding` file tree is shown only inside the clearly labeled simulated fixture preview. |
