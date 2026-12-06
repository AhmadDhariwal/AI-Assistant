CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    instruction TEXT NOT NULL,
    routing TEXT NOT NULL,
    metadata TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'QUEUED','PLANNING','READY','AWAITING_APPROVAL','RUNNING','VERIFYING',
        'NEEDS_USER_INPUT','WAITING_BUDGET','INTERRUPTED','CANCEL_REQUESTED',
        'UNKNOWN_OUTCOME','SUCCEEDED','FAILED','CANCELLED','BLOCKED'
    )),
    version INTEGER NOT NULL CHECK (version > 0),
    cursor INTEGER NOT NULL CHECK (cursor >= 0),
    cancellation_cause TEXT,
    cancellation_at TEXT,
    deadline TEXT NOT NULL,
    recovery_count INTEGER NOT NULL CHECK (recovery_count >= 0),
    plan TEXT NOT NULL,
    evidence TEXT NOT NULL,
    error_code TEXT,
    idempotency_key TEXT,
    request_hash TEXT NOT NULL,
    normalized_intake TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(owner_id, idempotency_key)
) STRICT;
CREATE INDEX tasks_status ON tasks(status, created_at);

CREATE TABLE task_steps (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    version INTEGER NOT NULL CHECK (version > 0),
    tool_id TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    arguments TEXT NOT NULL,
    risk TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'PLANNED','READY','AWAITING_APPROVAL','INTENT_PERSISTED','RUNNING',
        'VERIFYING','SUCCEEDED','FAILED','BLOCKED','CANCEL_REQUESTED',
        'CANCELLED','UNKNOWN_OUTCOME'
    )),
    outcome TEXT,
    evidence TEXT NOT NULL,
    UNIQUE(task_id, ordinal)
) STRICT;

CREATE TABLE approvals (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    step_id TEXT NOT NULL REFERENCES task_steps(id),
    step_version INTEGER NOT NULL CHECK (step_version > 0),
    owner_id TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'PENDING','APPROVED','REJECTED','EXPIRED','REVOKED','CONSUMED'
    )),
    decided_at TEXT,
    consumed_at TEXT
) STRICT;
CREATE UNIQUE INDEX approvals_active_version ON approvals(step_id, step_version)
    WHERE status IN ('PENDING', 'APPROVED');

CREATE TABLE execution_attempts (
    id TEXT PRIMARY KEY,
    step_id TEXT NOT NULL REFERENCES task_steps(id),
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    approval_id TEXT UNIQUE REFERENCES approvals(id),
    fingerprint TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('INTENT', 'LAUNCHED', 'RESULT', 'CLOSED')),
    launch_evidence TEXT NOT NULL,
    result_evidence TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    outcome TEXT CHECK (outcome IN ('NOT_EXECUTED','STARTED','CONFIRMED','FAILED','UNKNOWN')),
    UNIQUE(step_id, attempt_no)
) STRICT;
CREATE UNIQUE INDEX attempt_open_step ON execution_attempts(step_id) WHERE phase <> 'CLOSED';

CREATE TABLE audit_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    task_id TEXT REFERENCES tasks(id),
    step_id TEXT REFERENCES task_steps(id),
    attempt_id TEXT REFERENCES execution_attempts(id),
    event_code TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    request_id TEXT,
    occurred_at TEXT NOT NULL
) STRICT;
CREATE INDEX audit_task_sequence ON audit_events(task_id, sequence);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END;

CREATE TABLE system_control (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    stop_latched INTEGER NOT NULL CHECK (stop_latched IN (0, 1)),
    generation INTEGER NOT NULL CHECK (generation >= 0),
    reason_code TEXT,
    stop_audit_sequence INTEGER REFERENCES audit_events(sequence),
    reset_audit_sequence INTEGER REFERENCES audit_events(sequence),
    restore_pending INTEGER NOT NULL DEFAULT 0 CHECK (restore_pending IN (0, 1)),
    billing_review_pending INTEGER NOT NULL DEFAULT 0 CHECK (billing_review_pending IN (0, 1))
) STRICT;
INSERT INTO system_control(singleton, stop_latched, generation) VALUES (1, 0, 0);
