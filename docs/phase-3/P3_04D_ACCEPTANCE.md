# P3-04D — Task ownership and durable coding history

Starting and ending HEAD is 6c41d47134ca8b584cd2375d4e7ec0aa0ee6bbab on feature/P2. The starting index contained 22 P3-UX-04 files. Those staged changes were preserved. New engineering remains unstaged. No commit, merge or deployment occurred.

## Correction and architecture

Generic TaskWorker candidates previously included coding tasks with no generic planner step. Migration 0004 adds typed execution ownership. Planner claims are checked inside the writer transaction. Coding, retrieval, research, specialist and historical legacy rows are excluded. Domain transitions also enforce planner ownership. Existing records retain state and relationships. Historical rows remain legacy for separate reviewed reconciliation.

CodingWorkflowManager records sanitized history with task evidence, status, instructions, approved target paths, outcomes, verification, file hashes, patch digest and usage. API history merges durable and current records. A review-ready patch maps to awaiting approval. Applied patches map to success. Restart interrupts open coding work and revokes pending approvals. Historical artifacts cannot be executed, applied or rolled back. Tests distinguish complete history from interrupted work.

The qualification helper already accepted the JSON list contract on inspection. A deterministic MockTransport regression now verifies that contract. The previous paid run reached patch review and the helper subsequently exited with code 1. This package does not rewrite that historical result or repeat the run.

## Verification

Focused ownership plus HTTP regression passed 65 tests. Ownership coverage includes concurrent atomic claims, specialist exclusion, lifecycle rejection, restart history and a version-three disposable database backup and upgrade. The migrated database passed integrity and foreign-key checks. The backup preserved original version and records. Existing migration sources 0001–0003 were preserved.

Changed modules include storage records/repositories/migrations, domain tasks, runtime worker/control, coding workflow/history, API services/schemas and focused tests. No new dependency.

Verification also exposed Windows code-page decoding of UTF-8 subprocess output. Coding discovery, sandbox probes and verification now explicitly decode UTF-8 with replacement for malformed diagnostic bytes. The six existing simulated-provider coding workflow tests passed after this correction in 124.55 seconds. A cancellation test emitted a connection-reset traceback from the local broker after its client closed. The suite passed, and that diagnostic remains a limitation.

The consolidated run and focused corrections are recorded in P3_05_ACCEPTANCE.md. Two standalone launcher fixtures remain blocked by the active owner listener on port 8000. The full suite is not reported green.

## Operating constraints

The real owner database and active listener were left untouched. Upgrade requires a verified backup and explicit owner authorization. See ADR 0016 for rollback and reconciliation. Uncertain reservations remain subject to existing ledger reconciliation. Restored coding history is informational. Prepare a fresh authorized proposal if disposable artifacts are missing.
