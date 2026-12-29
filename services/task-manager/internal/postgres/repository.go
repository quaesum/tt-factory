package postgres

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type Repository struct {
	pool *pgxpool.Pool
}

func NewRepository(pool *pgxpool.Pool) *Repository {
	return &Repository{pool: pool}
}

// Keep the same compact ID representation as the memory repository.
const columns = `replace(id::text, '-', ''), workflow_id, task_type, status, idempotency_key, created_at, project_revision`
const claimedColumns = columns + `, lease_token::text, lease_expires_at, attempts`

// CheckReady verifies connectivity and all columns used by the queue.
func (r *Repository) CheckReady(ctx context.Context) error {
	var enabled bool
	err := r.pool.QueryRow(ctx, `WITH queue_schema AS (
		SELECT `+claimedColumns+`, available_at, execution_succeeded_at FROM tasks LIMIT 0
	), event_schema AS (
		SELECT event_id, task_id, occurred_at, attempt, previous_status, status, reason, available_at
		FROM task_events LIMIT 0
	)
	SELECT EXISTS (
		SELECT 1 FROM pg_trigger WHERE tgrelid = 'tasks'::regclass
		AND tgname = 'task_event_log' AND tgenabled IN ('O','A')
	)`).Scan(&enabled)
	if err != nil {
		return err
	}
	if !enabled {
		return errors.New("task history trigger is missing or disabled")
	}
	return nil
}

func scan(row pgx.Row) (task.Task, error) {
	var job task.Task
	err := row.Scan(
		&job.ID,
		&job.WorkflowID,
		&job.Type,
		&job.Status,
		&job.IdempotencyKey,
		&job.CreatedAt,
		&job.ProjectRevision,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return task.Task{}, task.ErrNotFound
	}
	if err != nil {
		return task.Task{}, err
	}
	job.CreatedAt = job.CreatedAt.UTC()
	return job, nil
}

func scanClaimed(row pgx.Row) (task.ClaimedTask, error) {
	var job task.ClaimedTask
	err := row.Scan(
		&job.ID,
		&job.WorkflowID,
		&job.Type,
		&job.Status,
		&job.IdempotencyKey,
		&job.CreatedAt,
		&job.ProjectRevision,
		&job.LeaseToken,
		&job.LeaseExpiresAt,
		&job.Attempts,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return task.ClaimedTask{}, task.ErrNoTasks
	}
	if err != nil {
		return task.ClaimedTask{}, err
	}
	job.CreatedAt = job.CreatedAt.UTC()
	job.LeaseExpiresAt = job.LeaseExpiresAt.UTC()
	return job, nil
}

func (r *Repository) Insert(ctx context.Context, job task.Task) (task.Task, error) {
	result, err := r.pool.Exec(ctx, `
		INSERT INTO tasks (id, workflow_id, task_type, status, idempotency_key, created_at, project_revision)
		VALUES ($1, $2, $3, $4, $5, $6, $7)
		ON CONFLICT (idempotency_key) DO NOTHING`,
		job.ID, job.WorkflowID, job.Type, job.Status, job.IdempotencyKey, job.CreatedAt, job.ProjectRevision)
	if err != nil {
		return task.Task{}, err
	}
	if result.RowsAffected() == 1 {
		return job, nil
	}
	// A separate statement sees the winning transaction after a concurrent insert.
	return scan(r.pool.QueryRow(ctx, `SELECT `+columns+` FROM tasks WHERE idempotency_key = $1`, job.IdempotencyKey))
}

func (r *Repository) Get(ctx context.Context, id string) (task.Task, error) {
	return scan(r.pool.QueryRow(ctx, `SELECT `+columns+` FROM tasks WHERE id = $1`, id))
}

func (r *Repository) History(ctx context.Context, id string, after int64, limit int) ([]task.Event, error) {
	rows, err := r.pool.Query(ctx, `SELECT event_id, occurred_at, attempt, previous_status, status, reason, available_at
		FROM task_events WHERE task_id = $1 AND event_id > $2 ORDER BY event_id LIMIT $3`, id, after, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var events []task.Event
	for rows.Next() {
		var e task.Event
		if err := rows.Scan(&e.ID, &e.At, &e.Attempt, &e.Previous, &e.Status, &e.Reason, &e.AvailableAt); err != nil {
			return nil, err
		}
		events = append(events, e)
	}
	return events, rows.Err()
}

// Cancel serializes with claims, checkpoints and finalization on the task row.
func (r *Repository) Cancel(ctx context.Context, id string) (task.Task, error) {
	job, err := scan(r.pool.QueryRow(ctx, `
		UPDATE tasks SET status = CASE
			WHEN status = 'queued' THEN 'cancelled'
			WHEN status = 'running' THEN 'cancelling'
			ELSE status END
		WHERE id = $1 AND status IN ('queued','running') AND execution_succeeded_at IS NULL
		RETURNING `+columns, id))
	if !errors.Is(err, task.ErrNotFound) {
		return job, err
	}
	job, err = r.Get(ctx, id)
	if err != nil {
		return task.Task{}, err
	}
	if job.Status == task.Cancelling || job.Status == task.Cancelled {
		return job, nil
	}
	return task.Task{}, task.ErrAlreadyFinished
}

func (r *Repository) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	var count int
	err := r.pool.QueryRow(ctx, `SELECT count(*) FROM tasks WHERE workflow_id = $1`, workflowID).Scan(&count)
	return count, err
}

func (r *Repository) ListPage(ctx context.Context, workflowID string, after *task.Task, limit int) ([]task.Task, error) {
	query := `SELECT ` + columns + ` FROM tasks WHERE workflow_id = $1`
	args := []any{workflowID, limit}
	if after != nil {
		query += ` AND (created_at, id) < ($3, $4)`
		args = append(args, after.CreatedAt, after.ID)
	}
	rows, err := r.pool.Query(ctx, query+` ORDER BY created_at DESC, id DESC LIMIT $2`, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var jobs []task.Task
	for rows.Next() {
		job, err := scan(rows)
		if err != nil {
			return nil, err
		}
		jobs = append(jobs, job)
	}
	return jobs, rows.Err()
}

func (r *Repository) ClaimWithLease(ctx context.Context, leaseDuration time.Duration, maxAttempts int32) (task.ClaimedTask, error) {
	if maxAttempts <= 0 {
		return task.ClaimedTask{}, errors.New("max attempts must be positive")
	}
	if leaseDuration < time.Microsecond {
		return task.ClaimedTask{}, task.ErrLeaseDuration
	}
	query :=
		`WITH next_task AS (
			SELECT id AS candidate_id
			FROM tasks
			WHERE status = 'queued'
				AND execution_succeeded_at IS NULL
				AND available_at <= now()
				AND attempts < $1
			ORDER BY available_at, created_at, id
			LIMIT 1
			FOR UPDATE SKIP LOCKED
		)
		UPDATE tasks AS t
		SET status = $2,
			lease_token = gen_random_uuid(),
			lease_expires_at = clock_timestamp() + $3 * INTERVAL '1 microsecond',
			attempts = attempts + 1
		FROM next_task
		WHERE t.id = next_task.candidate_id
		RETURNING ` + claimedColumns

	return scanClaimed(r.pool.QueryRow(
		ctx,
		query,
		maxAttempts,
		task.Running,
		leaseDuration.Microseconds(),
	))
}

// Lock before evaluating the clock: the lease may expire while waiting for the row.
const lockLease = `WITH owned AS MATERIALIZED (
		SELECT id, lease_expires_at, execution_succeeded_at FROM tasks
		WHERE id = $1 AND lease_token = $2 AND status = $3
		FOR UPDATE
	)
	UPDATE tasks AS t SET `

const checkLease = `
	FROM owned
	WHERE t.id = owned.id AND owned.lease_expires_at > clock_timestamp()`

// Only the live owner may learn about and acknowledge cancellation.
func (r *Repository) leaseError(ctx context.Context, id, token string) error {
	var pending bool
	err := r.pool.QueryRow(ctx, `SELECT EXISTS (
		SELECT 1 FROM tasks WHERE id=$1 AND lease_token=$2 AND status='cancelling'
		AND lease_expires_at > clock_timestamp())`, id, token).Scan(&pending)
	if err != nil {
		return err
	}
	if pending {
		return task.ErrCancelRequested
	}
	return task.ErrLeaseLost
}

// RecordSuccessWithLease makes a successful execution durable before finalization.
// A crash or lost reply after this point must never cause another execution.
func (r *Repository) RecordSuccessWithLease(ctx context.Context, id, token string) error {
	result, err := r.pool.Exec(ctx, lockLease+`execution_succeeded_at =
		COALESCE(owned.execution_succeeded_at, clock_timestamp())`+checkLease, id, token, task.Running)
	if err != nil {
		return err
	}
	if result.RowsAffected() == 0 {
		return r.leaseError(ctx, id, token)
	}
	return nil
}

func (r *Repository) ConfirmCancelWithLease(ctx context.Context, id, token string) error {
	result, err := r.pool.Exec(ctx, lockLease+`status='cancelled', lease_token=NULL,
		lease_expires_at=NULL`+checkLease, id, token, task.Cancelling)
	if err != nil {
		return err
	}
	if result.RowsAffected() == 0 {
		return task.ErrLeaseLost
	}
	return nil
}

func (r *Repository) RetryWithLease(ctx context.Context, id string, leaseToken string, delay time.Duration) error {
	if delay < time.Microsecond {
		return task.ErrRetryDelay
	}
	result, err := r.pool.Exec(ctx,
		lockLease+`status = $4,
			available_at = clock_timestamp() + $5 * INTERVAL '1 microsecond',
			lease_token = NULL,
			lease_expires_at = NULL`+checkLease+` AND owned.execution_succeeded_at IS NULL`,
		id, leaseToken, task.Running, task.Queued, delay.Microseconds())

	if err != nil {
		return err
	}
	if result.RowsAffected() == 0 {
		return r.leaseError(ctx, id, leaseToken)
	}
	return nil
}

func (r *Repository) RecoverExpired(ctx context.Context, maxAttempts int32) (task.RecoveryResult, error) {
	if maxAttempts <= 0 {
		return task.RecoveryResult{}, errors.New("max attempts must be positive")
	}
	query := `
	WITH candidates AS MATERIALIZED (
		SELECT id AS candidate_id, status AS previous, attempts AS used, execution_succeeded_at AS recorded
		FROM tasks
		WHERE (status = $4 AND lease_expires_at <= now())
			OR (status = 'cancelling' AND (lease_expires_at IS NULL OR lease_expires_at <= now()))
			OR (status = $2 AND attempts >= $1)
		FOR UPDATE SKIP LOCKED
	), recovered AS (
		UPDATE tasks AS t
		SET status = CASE
				WHEN previous = 'cancelling' THEN 'cancelled'
				WHEN recorded IS NOT NULL THEN 'succeeded'
				WHEN used < $1 THEN $2
				ELSE $3
			END,
			available_at = CASE
				WHEN previous = $4 AND recorded IS NULL AND used < $1 THEN now()
				ELSE available_at
			END,
			lease_token = NULL,
			lease_expires_at = NULL
		FROM candidates
		WHERE t.id = candidates.candidate_id
		RETURNING t.status
	)
	SELECT
		COUNT(*) FILTER (WHERE status = $2),
		COUNT(*) FILTER (WHERE status = $3),
		COUNT(*) FILTER (WHERE status = 'cancelled'),
		COUNT(*) FILTER (WHERE status = 'succeeded')
	FROM recovered`
	var result task.RecoveryResult
	err := r.pool.QueryRow(
		ctx, query, maxAttempts, task.Queued, task.Failed, task.Running,
	).Scan(&result.Requeued, &result.Failed, &result.Cancelled, &result.Succeeded)

	if err != nil {
		return task.RecoveryResult{}, err
	}
	return result, nil
}

func (r *Repository) RenewLease(ctx context.Context, id string, leaseToken string, leaseDuration time.Duration) error {
	if leaseDuration < time.Microsecond {
		return task.ErrLeaseDuration
	}

	result, err := r.pool.Exec(ctx,
		lockLease+`lease_expires_at = clock_timestamp() + $4 * INTERVAL '1 microsecond'`+checkLease,
		id, leaseToken, task.Running, leaseDuration.Microseconds(),
	)
	if err != nil {
		return err
	}
	if result.RowsAffected() == 0 {
		return r.leaseError(ctx, id, leaseToken)
	}
	return nil
}

func (r *Repository) CompleteWithLease(ctx context.Context, id string, leaseToken string) error {
	return r.finishWithLease(ctx, id, leaseToken, task.Succeeded)
}

func (r *Repository) FailWithLease(ctx context.Context, id string, leaseToken string) error {
	return r.finishWithLease(ctx, id, leaseToken, task.Failed)
}

func (r *Repository) finishWithLease(ctx context.Context, id string, leaseToken string, status task.Status) error {
	result, err := r.pool.Exec(ctx,
		lockLease+`status = $4, lease_token = NULL, lease_expires_at = NULL`+checkLease+
			` AND (owned.execution_succeeded_at IS NULL OR $4 = 'succeeded')`,
		id, leaseToken, task.Running, status)

	if err != nil {
		return err
	}

	if result.RowsAffected() == 0 {
		return r.leaseError(ctx, id, leaseToken)
	}
	return nil
}
