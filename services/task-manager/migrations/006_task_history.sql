BEGIN;

CREATE TABLE IF NOT EXISTS task_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempt integer NOT NULL CHECK (attempt >= 0),
    previous_status text NOT NULL,
    status text NOT NULL,
    reason text NOT NULL,
    available_at timestamptz
);

CREATE INDEX IF NOT EXISTS task_events_task_idx ON task_events (task_id, event_id);

-- A snapshot is not a reconstruction of activity before this migration.
LOCK TABLE tasks IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO task_events (task_id, attempt, previous_status, status, reason, available_at)
SELECT id, attempts, '', status, 'snapshot', CASE WHEN status = 'queued' THEN available_at END
FROM tasks t
WHERE NOT EXISTS (SELECT 1 FROM task_events e WHERE e.task_id = t.id);

CREATE OR REPLACE FUNCTION record_task_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    prior text := '';
    event_reason text := 'created';
BEGIN
    IF TG_OP = 'UPDATE' THEN
        prior := OLD.status;
        IF OLD.status = NEW.status THEN
            IF OLD.execution_succeeded_at IS NOT NULL OR NEW.execution_succeeded_at IS NULL THEN
                RETURN NULL;
            END IF;
            event_reason := 'execution_recorded';
        ELSE
            event_reason := CASE
                WHEN NEW.status = 'running' THEN 'claimed'
                WHEN NEW.status = 'cancelling' THEN 'cancel_requested'
                WHEN NEW.status = 'cancelled' AND prior = 'queued' THEN 'cancelled_before_claim'
                WHEN NEW.status = 'cancelled' AND OLD.lease_expires_at <= now() THEN 'cancel_recovered'
                WHEN NEW.status = 'cancelled' THEN 'cancel_confirmed'
                WHEN NEW.status = 'succeeded' AND OLD.lease_expires_at <= now() THEN 'success_recovered'
                WHEN NEW.status = 'succeeded' THEN 'completed'
                WHEN NEW.status = 'failed' AND prior = 'queued' THEN 'attempt_limit'
                WHEN NEW.status = 'failed' AND OLD.lease_expires_at <= now() THEN 'lease_expired_limit'
                WHEN NEW.status = 'failed' THEN 'execution_failed'
                WHEN NEW.status = 'queued' AND OLD.lease_expires_at <= now() THEN 'lease_expired'
                WHEN NEW.status = 'queued' THEN 'retry_scheduled'
                ELSE 'status_changed'
            END;
        END IF;
    END IF;
    INSERT INTO task_events (task_id, attempt, previous_status, status, reason, available_at)
    VALUES (NEW.id, NEW.attempts, prior, NEW.status, event_reason,
            CASE WHEN NEW.status = 'queued' THEN NEW.available_at END);
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER task_event_log
AFTER INSERT OR UPDATE OF status, execution_succeeded_at ON tasks
FOR EACH ROW EXECUTE FUNCTION record_task_event();

COMMIT;
