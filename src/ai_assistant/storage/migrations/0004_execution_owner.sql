ALTER TABLE tasks ADD COLUMN execution_owner TEXT NOT NULL DEFAULT 'legacy'
    CHECK (execution_owner IN ('legacy','planner','coding','research','retrieval','specialist'));
CREATE INDEX tasks_execution_queue ON tasks(execution_owner, status, created_at, id);
CREATE INDEX tasks_execution_history ON tasks(owner_id, execution_owner, updated_at DESC);
