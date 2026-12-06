# Phase 6 — Memory and Autonomy Prompt
Read AGENTS.md and Phase 6 docs. Implement scoped profile/project memory, durable multi-step checkpoints, scheduling, bounded retries, and safe restart recovery. Keep memory inspectable/correctable; separate verified facts, preferences, project state, and untrusted retrieved content. Do not let memory/web content override policy. Do not add vector DB without measured need. Test scope isolation, stale context, recovery, duplicate side effects, overlapping schedules, budgets, and emergency cancellation. No unbounded loops or unlimited parallel agents.

Ordinary conversation history is Phase 1 persistence. Add long-term memory only through an explicit inspectable selection and retention policy. No automatic promotion of messages, speech or tool output to permanent memory.

Never infer external retrieval scope from a memory entry or resume an interrupted/uncertain action without the approved reconciliation path. Memory remains separate from regular conversation and authentication.
