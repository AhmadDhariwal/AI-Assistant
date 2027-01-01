CREATE TABLE workflows (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    fingerprint TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 0),
    status TEXT NOT NULL CHECK(status IN
        ('preview','running','waiting','completed','failed','blocked','cancelled','interrupted','clarify')),
    updated_at TEXT NOT NULL,
    snapshot TEXT NOT NULL CHECK(length(snapshot) <= 32768)
) STRICT;
CREATE INDEX workflow_history ON workflows(owner_id,updated_at DESC,id);
CREATE INDEX workflow_context ON workflows(owner_id,conversation_id,updated_at DESC,id);
CREATE INDEX workflow_recovery ON workflows(status,id);
