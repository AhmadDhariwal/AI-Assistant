# ADR-0003: SQLite-first persistence

- **Status:** Accepted. Phase 0B-2 clarifies operational requirements.
- **Date:** 2026-12-06.

## Decision

Use Python 3.12 standard-library sqlite3, a dedicated single writer thread, bounded readers and repository interfaces. Store local production data at the configured default `D:\AI-Assistant\data\assistant.db`. No ORM or database service. A single application process owns the listener, worker and execution gate.

## Profiles and startup

Parse only `sqlite:///./...` relative to the fixed trusted project root, `sqlite:///D:/...` as a normalized local absolute Windows path, and exact `:memory:` or `sqlite:///:memory:` for tests. Reject unsupported schemes, query/fragment options, drive-relative, UNC/device paths, traversal, and untrusted or redirected storage paths. Data and backup locations are owner-controlled service paths, outside the agent tool surface.

Before creating or opening a file database, obtain an exclusive Windows lock on a dedicated, stable sibling lock file in the owner-only database directory. Create/open the lock file without delete sharing, hold an exclusive byte-range lock and the handle for the lifetime of the process, and never unlink the lock file as part of release. Require a canonical file identity and protected directory, reject aliases, links or redirected paths, and fail startup if identity or locking fails. This applies to startup, restore and other writers. Do not use multiple server workers or auto-reload. Close writer/readers before releasing the lock. Loss of ownership requires fail-closed shutdown. [Windows LockFileEx](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfileex).

| Profile | Connection requirements |
| --- | --- |
| File-backed | Writer initializes WAL and all connections verify returned journal mode. Set and verify `synchronous=FULL`, `busy_timeout=5000` and `foreign_keys=ON` per connection, before transactions. Readers use bounded worker threads and read-only connections where practical. |
| In-memory | One private `:memory:` connection owned by its worker thread. Verify returned memory journal mode, timeout, synchronous and foreign keys. Use a temp file for WAL and all multi-connection tests. |

Use explicit Python transaction control (autocommit=True plus SQL BEGIN/COMMIT/ROLLBACK). All writes start with `BEGIN IMMEDIATE` and take milliseconds. No network, long subprocess, or await while a write transaction is open. Persist intent, commit, perform effects, and persist results in separate transactions. WAL FULL improves power-loss durability within OS/storage guarantees. [SQLite PRAGMAs](https://www.sqlite.org/pragma.html), [SQLite in-memory behavior](https://www.sqlite.org/inmemorydb.html).

## Migrations and recovery

Discover ordered packaged files under `storage/migrations/` starting at `0001_initial.sql`. Reject missing, duplicate, out-of-order, altered applied checksums and unknown future versions. Use a statement-aware runner with explicitly vetted statements, no migration-authored transaction controls or operations that force commits. Avoid executescript implicit-commit behavior. Under a single immediate transaction per migration, apply statements, validate integrity and foreign keys, record checksum and set `PRAGMA user_version`, then commit once. Roll back DDL, checksum and version together on any error and fail startup. Test rollback on injected error and packaged artifact resource access. [Lifecycle](../05_DATA_AND_TASK_LIFECYCLE.md) is authoritative for recovery before opening the listener.

## Backup and restore

Use `Connection.backup()` to a temporary target under owner-only `data/backups/`, outside tool scope. Validate `integrity_check` and `foreign_key_check`, then publish a dated, versioned artifact atomically. Keep seven verified daily backups by default. Prune only verified managed backup files under authorized maintenance. Never copy a live main database without its WAL state. Drain readers and run TRUNCATE checkpoint on clean shutdown or maintenance, report busy and defer if blocked. Restore offline under the same process lock after explicit owner authorization. Preserve a rollback copy and its matching state, verify backup version/integrity in staging, replace only once readers/writers are closed and old sidecars safely retired, then start with external execution held until reconciliation and owner review. Reconcile spend and approval records newer than the backup before paid requests or approvals can dispatch.

## Alternatives

PostgreSQL adds operational cost. Revisit with an ADR only if later requirements justify multi-writer or hosted operation.

[ADR-0006](0006-local-first-hybrid-intelligence-and-conversation.md) specifies persistence for conversations, messages and turns in the same single-writer SQLite store. The application owns history; retention and backup/restore must preserve deletion and keep conversation content separate from long-term memory.
