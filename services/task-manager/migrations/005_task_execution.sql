BEGIN;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS project_revision text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS execution_succeeded_at timestamptz;

CREATE INDEX IF NOT EXISTS tasks_cancelling_lease_idx
    ON tasks (lease_expires_at, id) WHERE status = 'cancelling';

COMMIT;
