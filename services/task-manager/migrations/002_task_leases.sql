BEGIN;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS lease_token uuid,
    ADD COLUMN IF NOT EXISTS lease_expires_at timestamptz;

CREATE INDEX IF NOT EXISTS tasks_running_lease_idx
    ON tasks (lease_expires_at, id)
    WHERE status = 'running';

COMMIT;