# Tool, HTTP and provider egress contracts

All surfaces below are Phase 1 design. [05](05_DATA_AND_TASK_LIFECYCLE.md) is authoritative for state; [ADR-0005](adr/0005-policy-approval-and-safe-execution.md) owns authorization and execution ordering.

## Tool registry

Every entry declares versioned typed inputs/outputs, id, risk, scope, secret-safe audit projection, deadline, byte cap, retry class and verifier. Initial candidates: `system_health` and `project_metadata` (non-sensitive metadata only), `scoped_fs_list` and `scoped_fs_read` (bounded UTF-8 text within the workspace), `scoped_git_status` and optional `scoped_git_diff_names` (independently gated read-only status/name status). File read takes one relative path; list accepts no path for pinned root or a validated relative directory. Git takes no arguments. No write tool in Phase 1. Enroll scopes and activate tools only after their isolated tests pass. Enforce [04](04_SECURITY_AND_THREAT_MODEL.md) at the executor.

<a id="loopback-http-and-same-origin-chat-adr-0006-proposal"></a>

## Loopback HTTP and same-origin chat (ADR-0006)

Bind 127.0.0.1:8000 only. Reject Host outside exactly 127.0.0.1:8000 and localhost:8000, including duplicate or forwarded overrides. Test host override is confined to test configuration. Ignore proxy forwarding and never emit CORS grants. Native clients omit Origin and the browser client marker. The local chat uses the single canonical origin `http://127.0.0.1:8000`. For browser API requests require `X-Assistant-Client: local-chat`, `Sec-Fetch-Site: same-origin`, and exact canonical Origin for unsafe methods; safe methods may omit Origin but must match it when present. Reject null, cross-origin, missing required metadata and marker/header mismatches. Deny preflight and cross-site embedding. Use a strict self-only CSP with scripts/styles as separate static assets, frame-ancestors none and no redirects to alternate origins. ADR-0006 permits this same-origin browser path alongside the native-only Origin rule.

### Browser bootstrap, expiration and rotation

Keep the inert chat shell and static assets public on loopback. All stateful API routes require owner authentication and a single bearer header, except the one-time pairing exchange below. GET /health is public liveness only. Reject malformed/expired/revoked credentials with 401 and WWW-Authenticate: Bearer; insufficient scope is 403. Check Host and client origin before authentication and authenticate before private lookup, serialization or dispatch.

- Native bootstrap: generate at least 32 CSPRNG bytes and store the configured LOCAL_API_TOKEN outside the browser, in an approved Windows secret store or the ignored owner-ACL .env. Fail startup if the root credential is missing/malformed. An explicitly invoked trusted local native owner helper authenticates with it. Rotate the native credential by replacement and controlled service restart; invalidate old tokens, close authenticated streams and require re-pairing. Keep no fallback or embedded default.
- `POST /api/v1/auth/pairings` (native credential only): owner helper requests a one-use code. Return 201 with random code (at least 128 bits) and expiry (proposed 60 seconds) over loopback with no-store. Present it only on the trusted owner interface, never command args, URLs, history or logs. Only one pending code per owner, and issuance invalidates the previous code.
- `POST /api/v1/auth/session` (same-origin browser marker, Fetch Metadata and JSON checks mandatory): exchange the manually entered code for a random scoped owner session bearer (32 bytes) with an absolute expiry (proposed 60 minutes) and idle timeout (proposed 15 minutes). Consume atomically, single use, with issuance/exchange throttling and generic errors; expired, reused or invalid codes return 401, throttled attempts return 429. Store only a secret verifier and server-side principal, scope, epoch and expiries. Use constant-time verification, and no automatic renewal or refresh token. Pair again to rotate the session; replace the old session for this single-owner client and terminate its streams. Passive streams and heartbeats never extend expiry. `POST /api/v1/auth/session/revoke` closes that browser session (204). Restart discards all pairing/session state. Revocation ends access, without implicitly cancelling an authorized task.
- The tab retains its session token only in JavaScript memory and attaches it to same-origin fetch, including SSE. No cookies, persistent browser storage, URL/header reflection or token injection into HTML. Expired or revoked sessions cannot fetch or continue receiving stream content. Apply no-store to all secrets, private responses and streams, and never cache them in a service worker. API errors, telemetry and diagnostics redact both auth and pairing values. Returning the code/session once in their designated no-store exchange responses is the only response-body exception.

Decision: retain in-tab bearer sessions for Phase 1. HttpOnly cookies would reduce direct script access to a token, but ambient cookie authentication needs explicit CSRF protection and a deployment that supports Secure cookies with the intended security semantics. SameSite is defense in depth, not a substitute for exact Origin, a CSRF token and restrictive cookie scope. Revisit a Secure, HttpOnly, host-scoped SameSite cookie with a CSRF token only in a reviewed HTTPS deployment. Bearer removes ambient auth but remains vulnerable to same-origin XSS. Use same-origin marker and Fetch Metadata (not authentication), exact Origin on mutations, strict self-only CSP including connect-src self, no inline JS/eval or third-party assets, frame-ancestors none, safe text rendering, and no untrusted HTML. Deny CORS grants and cross-origin preflight. Do not grant either browser or native credentials power beyond the existing owner/tool policy. See [security](04_SECURITY_AND_THREAT_MODEL.md).

Transport default caps: 8 KiB headers, 32 KiB decoded request body including streamed body, reject request compression, enforce one application/json media type (optional UTF-8 charset) on every POST including empty operations that use {}, 413 oversized, 415 wrong/missing media type, 400 malformed JSON/duplicate keys. Strict Pydantic schemas reject unknown fields and invalid typed values with 422. Run Host/Origin checks before sensitive processing (400 INVALID_HOST, 403 ORIGIN_DENIED). No secrets or raw sensitive validation input in errors. Rate-limit new intake per owner (initial 30/minute, 429 plus Retry-After), and bound active claims. Replay and control routes remain available during stop and exhaustion.

## Types

All JSON objects have closed fields. UUID IDs, UTC RFC 3339 timestamps, amounts represented in integer microdollars, and positive state versions. Omit nothing from outbound shapes unless marked optional; unavailable scalar fields are null. Free-text reason is optional, max 512 chars, redacted. Structured error shape is `{"error":{"code":"CODE","message":"sanitized summary","details":{},"request_id":"uuid"}}`. Details default to {} and may contain validation field paths/codes or the current version for conflicts. Include request ID generated by the service. Never include received secret values. Map storage unavailability to 503 STORAGE_UNAVAILABLE and unexpected failures to sanitized 500 INTERNAL_ERROR.

- TaskSummary: task_id, status, version, created_at, updated_at, error_code (nullable).
- TaskDetail: summary fields, steps array (step_id, ordinal, tool_id, status, outcome), pending approval IDs, nullable verifier outcome code, cancellation status (none/requested/quiesced/uncertain), nullable input_question (question_id, sanitized text), usage_micro_usd. No raw prompts, outputs or internal paths are returned by default.
- Approval: approval_id, task_id, step_id, version, tool_id, tool_version, risk, reviewed_args (safe typed tool projection containing all material details), fingerprint, status, expires_at. AuditEvent: sequence, timestamp, actor class, event code, optional step_id and outcome code. Lists use items, total, limit, offset. Order tasks by created_at descending then ID, approvals by requested_at descending then ID, audit by ascending sequence.
- SystemStatus: stop_active, stop_generation, active_local_executions, unresolved_local_executions, queued_tasks, UTC month, ceiling_micro_usd (27,000,000), monthly_budget_micro_usd (30,000,000), safety_reserve_micro_usd (3,000,000), settled_micro_usd, held_micro_usd, available_micro_usd, budget_status (ok/advisory/warning/exhausted/disabled), configured_providers (booleans). StopResponse: stop_active, stop_generation, cancellation_requested_count, active_local_executions, unresolved_local_executions.

## Routes

| Route | Request and success | Other behavior |
| --- | --- | --- |
| GET /health | 200 `{"status":"ok"}` liveness only. | No database, budget, paths, environment or stop details. |
| POST /api/v1/tasks | instruction (1–4000 chars), optional allowlisted routing_profile identifier (provider/model resolved server-side), optional bounded metadata map (16 keys, scalar strings max 256 chars). 202 TaskSummary for new work. Optional Idempotency-Key. | 200 exact replay before new admission, 409 IDEMPOTENCY_CONFLICT, 429 rate cap, 503 STOP_ACTIVE or BUDGET_EXHAUSTED for new work requiring live capacity. Later dispatch exhaustion uses WAITING_BUDGET. |
| GET /api/v1/tasks | 200 page of TaskSummary. Optional status enum; limit default 20 max 100, offset default 0. | Limit ≥1, offset ≥0, invalid filters 422. |
| GET /api/v1/tasks/{task_id} | 200 TaskDetail. | 404 TASK_NOT_FOUND for unknown or inaccessible task. |
| POST /api/v1/tasks/{task_id}/cancel | {} or reason; 202 TaskDetail with CANCEL_REQUESTED. Repeated request in CANCEL_REQUESTED returns same 202 without another action. | 404 unknown; 409 TASK_NOT_CANCELLABLE for terminal or UNKNOWN_OUTCOME. Quiescence only observed via status. |
| POST /api/v1/tasks/{task_id}/resume | expected_version and action (answer/retry/reconcile). Answer includes question_id and answer (max 4000 chars), retry has neither, reconcile has evidence reference and asserted outcome (effect_present/effect_absent). 202 when it records new continuation or verifier-only reconciliation. | Answer only in NEEDS_USER_INPUT for matching question. Retry only WAITING_BUDGET after priced precheck or INTERRUPTED after proven safe checkpoint, unexpired task and cleared stop. Reconcile only UNKNOWN_OUTCOME, no external dispatch; allowed with latch active. 404 unknown, 409 invalid state/version/evidence, 503 latch or budget for execution continuation. Fresh dispatch checks still apply. |
| GET /api/v1/tasks/{task_id}/audit | 200 page of AuditEvent, default limit 100 max 500; offset ≥0. | 404 unknown task. |
| GET /api/v1/approvals | 200 page of Approval, optional status/task_id, limit default 50 max 100 and offset ≥0. | Revoke or expire stale entries before representing them as actionable. |
| POST /api/v1/approvals/{approval_id}/decision | decision approve/reject, reviewed fingerprint (64 lowercase hex), expected_version, optional reason; 200 Approval. | 404 unknown. 410 expired (including already EXPIRED), 409 mismatch, stale version, cancelled or otherwise resolved. Approve enables READY without consumption; reject blocks. Stop blocks approval (503), while reject remains available unless already revoked. |
| GET /api/v1/system/status | 200 SystemStatus. | Authenticated owner only. |
| POST /api/v1/system/emergency-stop | action activate/reset, optional reason; reset requires expected_generation. 200 StopResponse after durable decision. Repeated activate is idempotent. | Owner only. 409 STOP_RESET_CONFLICT for generation mismatch, remaining local execution/cleanup or unverified local containment. Reset never resumes work. 503 on durable state failure. |

The generation-stop, task-cancel and emergency-stop routes are separate control surfaces. A 202 acknowledges a durable stop or cancel request, not quiescence. Emergency-stop activate returns 200 for a durable system latch, not completion of cleanup. Report task, turn and execution cleanup states independently. Reset requires verified local quiescence and never requeues work. See [05](05_DATA_AND_TASK_LIFECYCLE.md#cancellation-and-emergency-stop-ordering).

Pagination inputs are bounded integers including max offset 100,000. Validate auth, then input and ownership, then applicable expiry, fingerprint/version and state guards. Cancellation and stop acknowledge intent, with state details showing whether cleanup has finished. UNKNOWN_OUTCOME reconciliation failures leave the task blocked from dispatch.

### Intake idempotency

Owner principal (stable across token rotation) plus case-sensitive ASCII key (1–128 characters, letters/digits/dot/underscore/hyphen). Versioned canonical normalized payload fingerprint over exact instruction, resolved request defaults/omissions and sorted bounded metadata; do not include mutable server-selected defaults or current catalog resolution in an omitted routing value. Compare fingerprint and canonical request equivalence. Unique non-null owner/key index. Writer transaction reads existing key first, then applies admission and attempts insert. Concurrent duplicates serialize; same payload returns 200 with original identity/current status, mismatch 409. No replay ever enqueues work. Keep mapping at least 90 days and for entire task lifetime if longer (Phase 1 retains for the life of the local DB). Check replay after auth and structural parsing, before stop, budget, rate and mutable route-availability checks.

## Conversation API (Phase 1)

Use the same owner bearer authentication, errors, request IDs, JSON and UUID validation as task routes. ConversationSummary includes id, title, state, revision, timestamps. ConversationDetail adds a bounded cursor page of visible messages (id, sequence, role, content, disposition, provider/model display, timestamps and optional task ID) and active turn if any. TurnResponse includes turn_id, user_message_id, state, conversation_revision, linked_task_id (nullable) and the authenticated events path. Unknown or inaccessible IDs return 404. Use bounded pagination and stable ordering.

| Route | Request and result |
| --- | --- |
| POST /api/v1/conversations | Optional bounded title; 201 summary. Server assigns owner and ID. |
| GET /api/v1/conversations | 200 paginated summaries, newest update then ID. |
| GET /api/v1/conversations/{id} | 200 detail and messages ordered by sequence. Reconnect here to recover durable state. |
| POST /api/v1/conversations/{id}/messages | Text (1–4000 chars), expected_revision and optional mode preference auto/conversation/action; require Idempotency-Key. 202 turn accepted, 200 same-payload replay, 409 stale revision/key conflict/already generating, 422 bad shape. Mode preference does not supply task authorization. Do not accept role/history, system content, internal results or provider/model names. |
| GET /api/v1/conversations/{id}/turns/{turn_id}/events | 200 text/event-stream over authenticated fetch, with optional nonsecret numeric cursor. Reads only. See stream behavior below. |
| POST /api/v1/conversations/{id}/stop | turn_id, 202 stop requested (idempotent while stopping), 200 terminal snapshot if already complete/interrupted/failed, 404 unknown turn. Does not affect linked task; use the existing task cancel route. |

Serve same-origin HTML/CSS/JS. Include new/select chat, text composition, streaming, stop, model/provider display, in-tab text/mode settings, progress and approval notices; use the authenticated task/system/approval APIs for task polling and decisions. No third-party scripts or analytics. Render content as text or a verified safe projection; never insert untrusted HTML. Voice controls are capability-gated.

SSE uses fetch with bearer headers instead of EventSource URL credentials. Emit bounded UTF-8 events with monotonic per-turn event IDs: text_delta, progress, approval_required, done or error, plus content-free heartbeats. Status codes can express accepted, planning complete, waiting for approval/input/agent, started, progress, verified or failed. No hidden reasoning. Reconnect to retained events by ID, or return 409 STREAM_RESYNC_REQUIRED before headers if the cursor aged out. Client reloads durable detail and only subscribes from a valid cursor. A dropped stream never starts another generation. Durable final/interrupted text replaces incremental presentation. Terminal errors after headers are sanitized SSE events. Close authorization-expired streams without a further data event. After a generation stop wins, suppress all later text deltas and emit only permitted control/terminal state. Limit stream size/concurrency/lifetime, release closed stream subscribers and allow explicit stop independently of the connection. Browser retries never reopen action authorization.

Owner deletion follows [05](05_DATA_AND_TASK_LIFECYCLE.md) and needs two requests. No other delete route exists, and none may be added without an approval path.

| Route | Request and result |
| --- | --- |
| POST /api/v1/conversations/{id}/deletion/review | Empty JSON object. 201 returns approval_id, conversation_id, title, revision and expires_at. Deletes nothing. The approval lasts 120 seconds, works once, is held only in memory, and is bound to the owner, chat and revision. |
| POST /api/v1/conversations/{id}/deletion | approval_id and expected_revision. 204 deleted. The approval is consumed even if the deletion is then refused. Its reference is written to the audit log with the purge. |

Both routes need an owner browser session with the normal CSRF, Origin and Host checks. The native token gets 403. Refusals are 409 CHAT_BUSY (active reply, running or waiting workflow, running coding task, pending approval or voice in use), 409 STALE_VERSION (the chat changed after the review), and 409 DELETION_APPROVAL_INVALID (expired, used or issued for another chat). The busy checks run again inside the deleting transaction. Any later request for the chat or its workflows returns 404 CONVERSATION_DELETED. Phase 4 remote clients use the same IDs, authenticated device transport/revocation and cursor recovery, without access to raw automation, Ollama or local credentials.

## Data egress

Evaluate provenance and content independently and apply every applicable restriction. A public workspace file still needs a workspace grant. Live development and integration suites accept only approved synthetic or public fixtures, with no real task history or workspace source. General task egress follows the rules below.

| Permission | Rule |
| --- | --- |
| SYNTHETIC_TEST | Generated or hand-authored fixture with no real private inputs. Allowed in an explicitly enabled live run for the approved provider, model and test purpose. |
| PUBLIC | Public information allowed for an enabled recipient and stated purpose. Also allowed in opted-in live testing after verifying provenance. Public status does not override other rules. |
| USER_INSTRUCTION | Send only the minimum needed for the owner-requested operation to the selected, enabled destination. Apply other classifications to embedded content. |
| WORKSPACE_SOURCE | Deny by default, including paths, source, diffs, excerpts and derived tool output. Require an explicit owner grant for the named provider, exact model or destination profile, allowed data scope, purpose and UTC expiry. Bind the grant to the reviewed content snapshot or digest and task/scope. |
| PERSONAL | Require specific owner authorization for the recipient, purpose and data scope. Redact and minimize before send. A general provider setting or permission to send an instruction does not authorize disclosing personal information. |
| SENSITIVE | Block by default. Phase 1 has no release path for sensitive data unless a separate owner decision and reviewed contract explicitly enable one. |
| SECRET/CREDENTIAL | Never include in provider payloads, app logs or fixtures. Deny .env, private keys and credential stores at the file and egress boundaries. Deny uncertain classification or redaction. |

Check egress before every send, retry and continuation, then recheck at dispatch. A provider or destination switch needs explicit destination-specific authorization, an independent egress decision, and a new reservation. Scope and expiry cannot follow a fallback implicitly. Suppress raw prompts, sensitive output and tokens in logs/telemetry. [Provider controls](10_RESEARCH_REGISTER.md).

## Controlled live testing

Both providers are supported development targets under the approved controls. Run controlled live checks only in separately owner-authorized development/test runs outside CI. Each run must explicitly opt in with an approved provider, model/endpoint profile, fixture permissions, deadline, request/token ceilings and spending cap. Missing or mismatched configuration fails closed. Ordinary tests stay offline. CI is permanently offline, and the gateway must reject live calls in CI regardless of configuration or authorization. The gateway uses the same egress, budget, retry and stop checks as normal paid attempts. See [07](07_TEST_STRATEGY.md) and [09](09_COST_AND_DEPENDENCY_POLICY.md).

## External research and retrieval scope

Phase 1 can summarize supplied or already authorized material offline, and Phase 2 opening an approved URL is a typed launch only. Phase 3 introduces separate, initially disabled adapters:

| Capability | Authorization and egress |
| --- | --- |
| Public web search | Explicit fresh-search intent and an enabled search destination. Minimize the query, authorize its data scope and any separate outbound fetch destinations, enforce network and spend policy, and cite untrusted retrieved material. No auth state, private source, history or credentials in a search query by default. |
| Public browser automation | Separate permission for origin, navigation and permitted operations, in an isolated new profile with no session access; recheck redirects, downloads and additional origins. External writes/communications require the established action approvals. |
| Authenticated website interaction | Separate owner enrollment for the exact site, isolated profile, allowed actions, data transfer and expiry. Owner completes login/MFA directly. No cookie or token export. Stop on access controls and prohibit unexpected site destinations. |
| ChatGPT browser-session interaction | A dedicated, separately authorized Phase 3 candidate. Verify supported and permitted browser use, account/session, scope, domains, purpose, data and expiry. Treat sending a prompt/upload as third-party disclosure; no API equivalence, blanket session grant, credential extraction or silent reuse. Feature stays off if these conditions cannot be proven. |

Fresh retrieval is separate from paid provider tests. Every external destination and subsequent model recipient needs its own authorization. The model cannot infer authority to search, use an authenticated session or disclose conversation/workspace data from a request to summarize. Phase 4 remote access does not widen retrieval permissions.

## Workflow API (P3-05E)

These routes use the owner bearer authentication, error shape and closed JSON fields defined above.
Records are owner-scoped. `revision` must match the reviewed workflow, otherwise the route returns 409.
No route here approves research, coding execution or patch application.

| Route | Request and result |
| --- | --- |
| POST /api/v1/workflows | `request_id`, `conversation_id`, `objective` (1–2,000 chars), mode and optional selections. Returns a preview. Sends nothing to a model. |
| GET /api/v1/workflows | Recent history, optionally for one `conversation_id`. |
| GET /api/v1/workflows/{id} | Current state, including linked coding progress. |
| POST /api/v1/workflows/{id}/planning/review | `revision`, `conversation_revision`, `profile_key`. Returns the exact text, destination, maximum charge and digest. Read-only. |
| POST /api/v1/workflows/{id}/planning | The review fields plus `review_digest` and `confirmed: true`. Sends at most one request. The proposal is applied, rejected or failed, as shown in `planning.state`. |
| POST /api/v1/workflows/{id}/edit | `revision`, up to 6 `steps`, optional `provider` and `model`. 422 INVALID_PLAN if a rule fails. Only before start. |
| GET /api/v1/workflows/{id}/recommendations | Ranked destinations with eligibility, cost and reasons. Selects nothing. |
| GET /api/v1/workflows/{id}/handoff | Prepared input for the next reviewed step, checked when read. Grants nothing. |
| POST /api/v1/workflows/{id}/evidence/refresh | `{}`. Repeats local reads. Expired public research returns for approval. |
| POST /api/v1/workflows/{id}/advance | `revision`. Runs local steps, then stops at the next decision. |
| POST /api/v1/workflows/{id}/cancel | `{}`. Cancels the workflow and its active planning request. |

`POST /api/v1/coding/tasks`, `/conversations/{id}/research` and `/research/synthesize` accept an
optional `workflow_id` query value. It links the result to the waiting step and enforces that step's
workspace, evidence, destination and spending limits. The earlier `/suggestion` route is removed.

## Computer control API (ADR-0018 and ADR-0019, proposed)

Only a signed-in browser session on the laptop may use these routes. The owner bearer token gets 403.
The phone has no operation for them.

| Route | Request and result |
| --- | --- |
| GET /api/v1/computer | The switches and lists. Everything is off if the feature is not available. |
| POST /api/v1/computer/settings | The complete settings with the `revision` that was read. 409 if it changed, 422 if a line is not allowed. A website or program may have `short` (up to 5 names), a website also `search` with `{text}` once. Without `search`, YouTube and Google get the usual one. `null` means no search. `change` is the switch for changing files, and a folder may have `change` for the tick "May be changed". Both are false if they are missing. `whatsapp` is the switch for WhatsApp, also false if it is missing. `people` has up to 20 lines with `name` and `number` (`+` and 8 to 15 digits). Without `people` the saved list stays. |
| POST /api/v1/computer/commands | `text` and a required `Idempotency-Key`. `not_a_command` means ordinary chat. The same key never runs twice. |
| GET /api/v1/computer/commands/{task_id} | The current state and one line of text for the chat. |

The thirteen `computer_*` tools run only with a permission that the third route created. `POST
/api/v1/tasks`, plans and `/task` cannot name them. `computer_create_folder`, `computer_move`,
`computer_rename`, `computer_copy`, `computer_undo` and `computer_whatsapp` are R3 and always need an approval.
`computer_whatsapp` opens a chat with a text in its box and never sends. Its result is only `accepted` or `refused`.
Delete is answered with `NOT_YET`.
