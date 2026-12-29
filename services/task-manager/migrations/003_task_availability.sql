BEGIN;

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS available_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS tasks_queued_available_idx
    ON tasks (available_at, created_at, id)
    WHERE status = 'queued';

COMMIT;