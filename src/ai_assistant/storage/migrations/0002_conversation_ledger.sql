CREATE TABLE conversations (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('OPEN','ARCHIVED')),
    revision INTEGER NOT NULL CHECK (revision > 0),
    next_sequence INTEGER NOT NULL CHECK (next_sequence > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
) STRICT;
CREATE INDEX conversations_owner_updated ON conversations(owner_id, updated_at, id);

CREATE TABLE conversation_turns (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    user_message_id TEXT UNIQUE,
    request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    expected_revision INTEGER NOT NULL CHECK (expected_revision > 0),
    mode TEXT NOT NULL CHECK (mode IN ('auto','conversation','action')),
    state TEXT NOT NULL CHECK (state IN (
        'QUEUED','GENERATING','STOP_REQUESTED','COMPLETED','FAILED','INTERRUPTED'
    )),
    started_at TEXT,
    ended_at TEXT,
    linked_task_id TEXT UNIQUE REFERENCES tasks(id),
    FOREIGN KEY (conversation_id, user_message_id)
        REFERENCES conversation_messages(conversation_id, id) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE(conversation_id, id),
    UNIQUE(conversation_id, request_key)
) STRICT;
CREATE UNIQUE INDEX active_conversation_turn ON conversation_turns(conversation_id)
    WHERE state IN ('QUEUED','GENERATING','STOP_REQUESTED');

CREATE TABLE conversation_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    turn_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    role TEXT NOT NULL CHECK (role IN ('user','assistant','status')),
    content TEXT NOT NULL CHECK (length(content) <= 16384),
    created_at TEXT NOT NULL,
    disposition TEXT NOT NULL CHECK (disposition IN ('complete','interrupted','failed')),
    provider TEXT,
    model TEXT,
    linked_task_id TEXT REFERENCES tasks(id),
    FOREIGN KEY (conversation_id, turn_id)
        REFERENCES conversation_turns(conversation_id, id) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE(conversation_id, id),
    UNIQUE(conversation_id, sequence)
) STRICT;

CREATE TABLE provider_rates (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('openai','gemini')),
    model TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier = 'standard'),
    modality TEXT NOT NULL CHECK (modality = 'text'),
    tariff TEXT NOT NULL,
    source TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_until TEXT NOT NULL CHECK (effective_until > effective_from),
    verified_at TEXT NOT NULL CHECK (verified_at < effective_until)
) STRICT;
CREATE INDEX rate_profile_dates ON provider_rates(provider, model, endpoint, effective_from);

CREATE TABLE live_test_runs (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES provider_rates(id),
    authorization_ref TEXT NOT NULL,
    scope_ref TEXT NOT NULL,
    deadline TEXT NOT NULL,
    request_cap INTEGER NOT NULL CHECK (request_cap > 0),
    spend_cap INTEGER NOT NULL CHECK (spend_cap BETWEEN 1 AND 27000000)
) STRICT;

CREATE TABLE budget_reservations (
    id TEXT PRIMARY KEY,
    task_id TEXT REFERENCES tasks(id),
    turn_id TEXT REFERENCES conversation_turns(id),
    step_id TEXT REFERENCES task_steps(id),
    profile_id TEXT NOT NULL REFERENCES provider_rates(id),
    run_id TEXT REFERENCES live_test_runs(id),
    primary_month TEXT NOT NULL,
    maximum INTEGER NOT NULL CHECK (maximum BETWEEN 1 AND 27000000),
    status TEXT NOT NULL CHECK (status IN ('RESERVED','SENDING','UNCERTAIN','RELEASED','SETTLED')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    dispatched_at TEXT,
    provider_request_id TEXT,
    UNIQUE(profile_id, provider_request_id),
    CHECK ((task_id IS NULL) <> (turn_id IS NULL)),
    CHECK (step_id IS NULL OR task_id IS NOT NULL)
) STRICT;
CREATE INDEX reservation_status ON budget_reservations(status);
CREATE INDEX reservation_run ON budget_reservations(run_id);

CREATE TABLE budget_month_holds (
    reservation_id TEXT NOT NULL REFERENCES budget_reservations(id),
    month TEXT NOT NULL,
    bound INTEGER NOT NULL CHECK (bound > 0),
    PRIMARY KEY (reservation_id, month)
) STRICT;
CREATE INDEX holds_month ON budget_month_holds(month);

CREATE TABLE model_usage (
    reservation_id TEXT PRIMARY KEY REFERENCES budget_reservations(id),
    month TEXT NOT NULL,
    input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
    cached_input_tokens INTEGER NOT NULL CHECK (cached_input_tokens BETWEEN 0 AND input_tokens),
    reasoning_output_tokens INTEGER NOT NULL CHECK (
        reasoning_output_tokens BETWEEN 0 AND output_tokens
    ),
    charge INTEGER NOT NULL CHECK (charge >= 0),
    provenance_ref TEXT NOT NULL,
    settled_at TEXT NOT NULL
) STRICT;
CREATE INDEX usage_month ON model_usage(month);
