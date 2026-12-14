# P1-03 lifecycle interfaces

`TaskManager` uses the existing typed task and step records. Submit authenticated owner requests through `submit`, which resolves exact replay before evaluating mutable admission. Planning, ready-step and verifier claims carry an optimistic task version. A ready-step claim preserves the step version bound to any approval snapshot. The shared gate owns approval verification, consumption and dispatch intent.

`record_result` accepts evidence for an existing registered attempt and commits the task and step checkpoints with the audit event. Verifier claims reuse the original attempt. Failed or inconclusive verification follows existing lifecycle states. An owner reconciliation supplies independent effect evidence and can close an uncertain record as blocked under the stop latch.

`request_cancel` records cancellation and invalidates pending or approved snapshots. Preserve `CANCEL_REQUESTED` until the cleanup caller has observed quiescence. Inconclusive effect evidence keeps the work non-dispatchable. Resume validates the answer, priced precheck or safe checkpoint appropriate to the current state.

`ConversationManager` checks owner, turn state and conversation revision in the same writer transaction as its audit event. The stored user message and an explicit action decision are required for task handoff. The task insert and turn link commit together. Stop generation records a turn-only stop before cleanup and suppresses normal completion and new handoff. Existing linked tasks have their own cancellation controls.

Run both managers' startup reconciliation under sole database ownership before exposing the service. Recovered verifier claims become eligible for verification only. Stranded generation remains stopped pending observed cleanup when a launch might have occurred. Callers supply trusted policy, pricing, verifier and cleanup evidence. These interfaces have no tool or provider dispatch entry point.
