# Data model and task lifecycle

Phase 1 contract. [ADR-0003](adr/0003-sqlite-first.md) defines storage operations and [ADR-0005](adr/0005-policy-approval-and-safe-execution.md) defines the only dispatch gate. The Task Manager owns all state changes through the writer, including worker claims, API decisions and startup recovery. Enumerated transitions below are exhaustive. All others fail without a state change. State deltas and redacted audit events commit together.

## Persistence

| Entity | Required persistent data and invariants |
| --- | --- |
| tasks | UUID, owner principal, instruction, allowed routing and metadata, status, version, cursor, cancellation cause and timestamp, deadline, recovery count, plan and evidence, error code, timestamps. Unique (owner_id, idempotency_key) for non-null keys. Store canonical request hash and full normalized intake needed to distinguish a collision. |
| task_steps | UUID, task FK, unique (task_id, ordinal), version, tool ID/version, typed canonical arguments, risk, status, outcome, evidence. Replanning creates a new step identity; prior steps are retained. |
| approvals | UUID, task/step FK, owner, snapshot and fingerprint, UTC expiry, PENDING/APPROVED/REJECTED/EXPIRED/REVOKED/CONSUMED, decision and consumption timestamps. One active approval per step version. |
| execution_attempts | UUID, step FK, monotonically increasing attempt number, unique (step_id, attempt_no), no more than one open intent per step, approval FK unique when present, frozen action fingerprint, launch/result evidence, timestamps, durable outcome. Persist protocol phases separately from task status. |
| system_control | Singleton persisted stop latch, generation, reason code and stop/reset audit references. |
| provider_rates | Immutable effective-dated profile revisions: provider, model, endpoint, tier, modality, tariff units and source, effective interval, verified timestamp. No overlapping intervals for a profile. |
| budget_reservations | Unique attempt UUID, task or conversation-turn FK, optional step FK, profile FK, UTC budget month, maximum integer charge, status RESERVED/SENDING/UNCERTAIN/RELEASED/SETTLED, timestamps, provider request ID if available, optional live-test run FK. |
| live_test_runs | Run ID, authenticated authorization evidence, exact destination/profile, scope, deadline, hard request-count and spend caps. Uniquely count each committed attempt against the run in the same writer transaction as its reservation. |
| budget_month_holds | Unique (reservation_id, UTC month), full bound for each possible billing month; settlement releases all holds and records the charge once in its attributed billing month. |
| model_usage | Unique reservation FK, billed counters, integer charge, charge provenance and timestamps. Uncertain charges stay in reservations until proven or conservatively reconciled. |
| audit_events | Append-only sequence, actor, optional task/step/attempt FKs, event code, sanitized evidence references, request ID and UTC timestamp. Index by (task_id, sequence), as well as status and month indexes for claims/ledger queries. |

Sensitive local task records are protected by owner-only directory permissions and returned only through authenticated, redacted projections. Do not store tokens, credential values, or raw provider payloads. No ordinary log includes instruction, arguments or tool content. Use UUIDs, UTC RFC 3339 timestamps, positive monotonic record versions and closed enums.

## Conversation persistence and lifecycle (ADR-0006)

SQLite owns history through the same writer and migration discipline. The conversation manager owns chat and generation state. The Task Manager still owns linked action state.

| Entity | Fields and invariants |
| --- | --- |
| conversations | UUID, owner, bounded title, OPEN/ARCHIVED, UTC created/updated timestamps, monotonic revision and next sequence. Archive is read-only. |
| conversation_messages | UUID, conversation FK, sequence unique per conversation, turn ID, server-recorded role (user/assistant/status), typed bounded content, timestamp, completion disposition, provider/model display metadata where known and optional linked task. Only user text is accepted from clients. Status is excluded from inference history by default. |
| conversation_turns | UUID, conversation and user-message FK, request key and payload fingerprint, expected revision, mode, start/end times, generation state and optional linked task. One active generation per conversation. Provider attempts and reservations attach to the turn or task without creating a fake action task. |

Atomically append a user message and queue its turn after checking owner, open state, revision and idempotency. Exact replay finds the existing turn before mutable admission checks. Legal generation transitions are QUEUED → GENERATING → COMPLETED/FAILED or QUEUED/GENERATING → STOP_REQUESTED → INTERRUPTED after observed shutdown. On restart suppress all stranded output and reconcile any provider holds. Mark queued, generating and stopping turns INTERRUPTED after no launch or local quiescence is established; otherwise retain or enter STOP_REQUESTED and quarantine pending verification. Never replay automatically. Partial text is bounded and marked interrupted; exclude it from future model context by default. An explicit action request creates at most one linked task per requesting turn through the normal Task Manager intake and guards. Generation stop does not cancel that task.

Map canonical, bounded server history into Pydantic AI messages with current context/capability and egress checks. Construct trusted instructions and internal tool links server-side. Exclude hidden reasoning, raw media, secrets, arbitrary tool data, and provider-native opaque state from portable history.

Proposed retention: retain ordinary text until owner deletion or a configured retention period. Do not purge active turns. After explicit authenticated owner deletion approval, purge content atomically and keep only a non-content tombstone for sync/idempotency, preserving separate task/ledger/audit duties. Retention and backup expiry bound when old copies disappear; restore re-applies known deletions before serving. An out-of-window remote client must resync. No automatic long-term memory promotion.

Deleting a chat removes its title and messages. In the same transaction it removes the chat's text from linked workflow records: objective, instructions, results, evidence and planning text. Those records keep their identifiers, statuses, times, references and costs, remain valid, and are hidden from lists. Lines that quote the chat in another chat's task list are replaced. Evidence, queries and unsent requests held in memory are cleared. Reservations, usage, holds, settled totals, audit records and coding task history do not change. Existing backups keep the old text until they expire, and a restore applies the deletion again.

## Cancellation and emergency stop ordering

All three entry points in [06](06_TOOL_AND_API_CONTRACTS.md) use the serialized dispatch gate and commit intent before acknowledging. At the admission boundary validate the current turn/task version, cancel flags and stop generation. A dispatch that loses the race must not launch. A finish that wins first may remain complete; a stop that wins first forbids late completion, automatic continuation or newly emitted response text. Signals and cleanup run outside the writer transaction.

| Control | Durable transition and scope |
| --- | --- |
| Response-generation stop | Only the named turn: QUEUED/GENERATING → STOP_REQUESTED → INTERRUPTED when no launch or observed local quiescence is proven. Suppress new deltas immediately. Stop subscriber-visible generation and cancel the inference request; disconnect alone does not stop it. Never implicitly cancel an existing linked task. A pending chat-to-task handoff must check the turn under the gate, so no task is created after a winning stop. |
| Task cancellation | Only the named task and associated active steps/helpers: eligible state → CANCEL_REQUESTED, revoke pending approvals and prevent new dispatch. Final CANCELLED requires known outcome and quiescence. If effects cannot be resolved, transition to UNKNOWN_OUTCOME under the existing rules. Unrelated conversation turns continue. |
| Emergency stop | Persist the monotonic generation/latch before acknowledging. Prevent new model/tool work, signal all active and queued turns/tasks and revoke undispatched approvals; track each stop and cleanup result. Reads and cleanup remain available. Owner reset checks generation and verified local quiescence, and never restarts old work. Restart restores the latch and reconciles before allowing dispatch. |

Propagate cancellation to worker tasks, stream producers, provider HTTP handles and registered child processes where supported. For supported Windows subprocesses, assign a no-breakaway kill-on-close Job Object before execution, signal cooperative exit, then terminate and verify the full job on bounded timeout. For an isolated VM-owned child, dispose the run boundary and verify cleanup. Do not start adapters lacking required child containment. Closing a request is not proof a shared inference daemon or remote provider stopped. Quarantine the local generation slot and adapter if quiescence is unproven, do not admit another run or permit emergency reset on unresolved local work, and reconcile from observed evidence. Record an uncertain remote charge at its full reservation; never replay an uncertain externally visible action. Audit ordering and cleanup separately without logging prompt data.

## Budget admission invariant

The writer performs each reservation under BEGIN IMMEDIATE. For every possible UTC billing month it reads validated operational policy, settled usage, and all active holds across providers, ordinary tasks, conversation turns and opted-in development/test runs. It commits a unique attempt and its holds only if settled + held + new bound ≤ 27,000,000 micro-USD and any run-specific attempt and spend caps also pass. The USD 3 safety reserve is excluded from availability. Parallel requests cannot consume the same remaining balance. Settlement replaces holds with actual usage atomically. Ambiguous attempts retain their full holds. Record tariff or estimate overruns in full and halt new paid dispatch pending reconciliation. See [09](09_COST_AND_DEPENDENCY_POLICY.md).

## Task transition table

An ordinary task flows QUEUED → PLANNING → READY → RUNNING → VERIFYING → SUCCEEDED. Apply cancellation before normal completion if it wins the gate ordering. A state listed with multiple destinations must meet the guard.

| Current | Legal next states and conditions |
| --- | --- |
| QUEUED | PLANNING on atomic worker claim. CANCEL_REQUESTED on cancel/stop. FAILED if its deadline is already exhausted. |
| PLANNING | READY on validated plan, NEEDS_USER_INPUT on a typed question, WAITING_BUDGET on priced admission failure, BLOCKED on policy denial, FAILED on exhausted error/deadline, INTERRUPTED on restart, CANCEL_REQUESTED on cancel/stop. |
| READY | AWAITING_APPROVAL if R3 lacks a current approval; RUNNING only on admitted durable intent; WAITING_BUDGET before a billable stage when reservation fails; BLOCKED for invalid action/policy/expired approval; FAILED on deadline; CANCEL_REQUESTED on cancel/stop. |
| AWAITING_APPROVAL | READY after approval is recorded; BLOCKED on rejection, expiry or fingerprint drift; FAILED on deadline; CANCEL_REQUESTED on cancel/stop. |
| RUNNING | VERIFYING when the attempt result commits; READY on a retry proven safe with attempts and deadline remaining; WAITING_BUDGET before a further model attempt if blocked on funds; FAILED on known failure/exhausted deadline with no uncertainty; BLOCKED on policy or conflicting evidence; INTERRUPTED after restart only when there is no committed result and repeat safety is established; UNKNOWN_OUTCOME when an effect may have happened and evidence is insufficient; CANCEL_REQUESTED on cancel/stop. |
| VERIFYING | READY after verified step when more steps remain; SUCCEEDED after final verified step; BLOCKED for unverified postconditions when effects are known; FAILED on confirmed failure/deadline with known effects; UNKNOWN_OUTCOME when evidence of a possible side effect is indeterminate; CANCEL_REQUESTED on cancel/stop. Restart alone leaves the task VERIFYING for an exclusive verifier-only claim. |
| NEEDS_USER_INPUT | QUEUED on owner answer bound to current question/version; FAILED on deadline; CANCEL_REQUESTED on cancel/stop. |
| WAITING_BUDGET | QUEUED on explicit owner resume and current priced admission (actual attempt still requires reservation); FAILED on deadline; CANCEL_REQUESTED on cancel/stop. No automatic wakeup. |
| INTERRUPTED | QUEUED on explicit owner resume after reconciliation certifies a safe continuation; FAILED on deadline; CANCEL_REQUESTED on cancel/stop. Resume checkpoints preserve completed work and do not replan prior effects. An expired task cannot resume execution. |
| CANCEL_REQUESTED | CANCELLED after quiescence and outcome known, including effects already verified or demonstrably absent; UNKNOWN_OUTCOME if an effect remains uncertain after cleanup and evidence review. |
| UNKNOWN_OUTCOME | BLOCKED on an owner reconciliation decision with independent verifier evidence and finalized attempt details. No dispatch or resume. If evidence remains inconclusive, retain UNKNOWN_OUTCOME with an audit entry. |
| SUCCEEDED, FAILED, CANCELLED, BLOCKED | Terminal. New work requires a new task. No transition from a terminal state. |

Terminal timeout is FAILED with code TASK_TIMED_OUT only where outcome is known; UNKNOWN_OUTCOME takes precedence for possible effects. Rejected or expired approvals block the task. Approval revocation, owner input, restart and retry cannot silently grant new scope. Owner-initiated resume uses expected version and the state-specific evidence defined in [06](06_TOOL_AND_API_CONTRACTS.md). Deadline and stop state are checked again at dispatch. Cancel may win during verification: abort pure verifier work at a safe point, report known prior effects, and use UNKNOWN_OUTCOME if the remaining evidence cannot establish their outcome.

## Step transition table

| Current | Legal next states |
| --- | --- |
| PLANNED | READY, AWAITING_APPROVAL, BLOCKED, FAILED, CANCELLED. |
| AWAITING_APPROVAL | READY on valid approval, BLOCKED on rejection/expiry/drift, FAILED on deadline, CANCELLED on cancel/stop before dispatch. |
| READY | AWAITING_APPROVAL for a new approval; INTENT_PERSISTED through gate; BLOCKED for policy denial; FAILED on deadline; CANCELLED when never launched. |
| INTENT_PERSISTED | RUNNING on registered launch, CANCELLED or FAILED only with proof launch did not happen, UNKNOWN_OUTCOME if launch cannot be excluded. |
| RUNNING | VERIFYING on result, READY for a bounded proven-safe retry with a new attempt (fresh approval for R3), FAILED/BLOCKED on known error/denial, CANCEL_REQUESTED on cancellation, UNKNOWN_OUTCOME if uncertain. |
| VERIFYING | SUCCEEDED on evidence, FAILED/BLOCKED on confirmed failure or invalid evidence when effects are known, CANCEL_REQUESTED on cancel/stop, UNKNOWN_OUTCOME when effects are uncertain. Restart alone leaves the step VERIFYING. |
| CANCEL_REQUESTED | CANCELLED on quiescence and known outcome, UNKNOWN_OUTCOME otherwise. |
| UNKNOWN_OUTCOME | BLOCKED only after verified owner reconciliation; no execution. |
| SUCCEEDED, FAILED, BLOCKED, CANCELLED | Terminal. New attempt needs a permitted transition before terminalization or a new task. |

Attempt outcome values: NOT_EXECUTED (positive proof only), STARTED (registered, no confirmed result), CONFIRMED (positive verified success), FAILED (known failure with known effects), UNKNOWN (effect cannot be excluded). Commit the result evidence on the original attempt, the task and step transitions to VERIFYING, and the audit event in one writer transaction.

## Startup reconciliation

Acquire the singleton database lock, verify PRAGMAs and migrations, load the latch, then reconcile and commit audit entries before starting the listener/worker. Leave QUEUED and unexpired READY eligible only when the latch is clear. Keep unexpired APPROVED but undispatched work eligible only after fresh policy, identity, version and TTL checks. Expire both pending and approved stale approvals. Move orphaned PLANNING to INTERRUPTED. Use temporary fixtures to exercise each checkpoint.

- **Before result commit.** If a durable intent or STARTED attempt survives and an effect cannot be ruled out, set the task and step to UNKNOWN_OUTCOME and retain the attempt and its evidence, even if launch acknowledgment is absent. Only a checkpoint with established repeat safety may enter INTERRUPTED for explicit owner resume under the normal guards.
- **After result commit, before verification commits.** Keep the task and step VERIFYING. The Task Manager atomically reclaims the checkpoint through an exclusive verifier-only worker claim. Reuse the existing durable execution evidence and preserve the original attempt ID and execution-attempt count. This claim creates zero new durable dispatch intents. It only permits an independent check of postconditions using that checkpoint. It cannot re-enter planning or RUNNING, redispatch, replay the original action, create a new execution attempt or consume an additional approval. A later restart before verification commits follows the same path.
- **Verification outcome.** On affirmative evidence, record the verdict and audit against the original attempt and apply the normal verified-step transitions. Any subsequent step needs its own normal dispatch admission. Inconclusive evidence about a possible effect gives UNKNOWN_OUTCOME and bars dispatch. Known effects with unverified postconditions follow the existing failure or blocking guards. Never infer success from a committed result alone. If verification already committed, recover from the recorded state without reprocessing the completed step.

If the existing evidence is insufficient, the verifier-only claim grants no authority for an additional verification operation. Any such operation must independently pass the existing shared authorization and execution gate, emergency-stop, egress and budget controls in [ADR-0005](adr/0005-policy-approval-and-safe-execution.md), [06](06_TOOL_AND_API_CONTRACTS.md) and [09](09_COST_AND_DEPENDENCY_POLICY.md). Never bypass the emergency-stop latch, alter the original attempt, or make an uncertain original effect dispatchable to obtain evidence. If the existing contracts cannot safely admit verification, retain the unresolved outcome under the existing lifecycle states and guards. Inconclusive evidence of a possible effect remains UNKNOWN_OUTCOME. No success may be manufactured.

Preserve the persistent latch and apply the existing cancellation and stop ordering to queued and active work. A winning cancel or stop takes precedence over the verifier-only claim or its normal completion and prevents continuation. Reconcile CANCEL_REQUESTED to CANCELLED only with proof of quiescence and known outcome, or to UNKNOWN_OUTCOME if the effect remains uncertain after cleanup and evidence review. The separate owner-requested evidence-only reconciliation for UNKNOWN_OUTCOME remains available under the latch and cannot authorize dispatch. Reconcile reservations using [09](09_COST_AND_DEPENDENCY_POLICY.md). A recovery transaction failure prevents startup.
