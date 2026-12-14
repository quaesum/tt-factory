BEGIN;

CREATE TABLE IF NOT EXISTS tasks (
    id uuid PRIMARY KEY,
    workflow_id text NOT NULL CHECK (workflow_id <> ''),
    task_type text NOT NULL,
    status text NOT NULL CHECK (status IN
        ('queued', 'running', 'cancelling', 'cancelled', 'failed', 'succeeded')),
    idempotency_key text NOT NULL UNIQUE CHECK (idempotency_key <> ''),
    created_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS tasks_workflow_idx
    ON tasks (workflow_id, created_at DESC, id DESC);

COMMIT;
