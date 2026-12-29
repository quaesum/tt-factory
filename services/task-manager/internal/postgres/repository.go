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
const columns = `replace(id::text, '-', ''), workflow_id, task_type, status, idempotency_key, created_at`
const claimedColumns = columns + `, lease_token::text, lease_expires_at`

func scan(row pgx.Row) (task.Task, error) {
	var job task.Task
	err := row.Scan(
		&job.ID,
		&job.WorkflowID,
		&job.Type,
		&job.Status,
		&job.IdempotencyKey,
		&job.CreatedAt,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return task.Task{}, task.ErrNotFound
	}
	job.CreatedAt = job.CreatedAt.UTC()
	return job, err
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
		&job.LeaseToken,
		&job.LeaseExpiresAt,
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
		INSERT INTO tasks (id, workflow_id, task_type, status, idempotency_key, created_at)
		VALUES ($1, $2, $3, $4, $5, $6)
		ON CONFLICT (idempotency_key) DO NOTHING`,
		job.ID, job.WorkflowID, job.Type, job.Status, job.IdempotencyKey, job.CreatedAt)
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

func (r *Repository) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	var count int
	err := r.pool.QueryRow(ctx, `SELECT count(*) FROM tasks WHERE workflow_id = $1`, workflowID).Scan(&count)
	return count, err
}

func (r *Repository) ListByWorkflow(ctx context.Context, workflowID string) ([]task.Task, error) {
	rows, err := r.pool.Query(ctx, `SELECT `+columns+` FROM tasks WHERE workflow_id = $1
		ORDER BY created_at DESC, id DESC`, workflowID)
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

func (r *Repository) Claim(ctx context.Context) (task.Task, error) {
	res, err := scan(r.pool.QueryRow(ctx,
		`WITH next_task AS (
		SELECT id AS candidate_id
		FROM tasks
		WHERE status = $1
		ORDER BY created_at ASC, id ASC
		LIMIT 1
		FOR UPDATE SKIP LOCKED
		)
		UPDATE tasks AS t
		SET STATUS = $2
		FROM next_task
		WHERE t.id = next_task.candidate_id
		RETURNING `+columns, task.Queued, task.Running))
	if errors.Is(err, task.ErrNotFound) {
		return task.Task{}, task.ErrNoTasks
	}

	return res, err
}

func (r *Repository) ClaimWithLease(ctx context.Context, leaseDuration time.Duration) (task.ClaimedTask, error) {
	if leaseDuration < time.Microsecond {
		return task.ClaimedTask{}, task.ErrLeaseDuration
	}
	query :=
		`WITH next_task AS (
		SELECT id AS candidate_id
		FROM tasks
		WHERE status = $1
		ORDER BY created_at ASC, id ASC
		LIMIT 1
		FOR UPDATE SKIP LOCKED
		)
		UPDATE tasks AS t
		SET status = $2,
			lease_token = gen_random_uuid(),
			lease_expires_at = now() + $3 * INTERVAL '1 microsecond'
		FROM next_task
		WHERE t.id = next_task.candidate_id
		RETURNING ` + claimedColumns

	return scanClaimed(r.pool.QueryRow(
		ctx,
		query,
		task.Queued,
		task.Running,
		leaseDuration.Microseconds(),
	))
}

func (r *Repository) RenewLease(ctx context.Context, id string, leaseToken string, leaseDuration time.Duration) error {
	if leaseDuration < time.Microsecond {
		return task.ErrLeaseDuration
	}

	result, err := r.pool.Exec(ctx,
		`UPDATE tasks
	SET lease_expires_at = now() + $1 * INTERVAL '1 microsecond'
	WHERE id = $2
		AND lease_token = $3
		AND status = $4
		AND lease_expires_at > now()
	`, leaseDuration.Microseconds(), id, leaseToken, task.Running,
	)
	if err != nil {
		return err
	}
	if result.RowsAffected() == 0 {
		return task.ErrLeaseLost
	}
	return nil
}

func (r *Repository) Complete(ctx context.Context, id string) error {
	return r.finish(ctx, id, task.Succeeded)
}

func (r *Repository) Fail(ctx context.Context, id string) error {
	return r.finish(ctx, id, task.Failed)
}

func (r *Repository) finish(ctx context.Context, id string, status task.Status) error {
	result, err := r.pool.Exec(ctx,
		`UPDATE tasks
		SET status = $1
		WHERE id = $2
		AND status = $3;`, status, id, task.Running)
	if err != nil {
		return err
	}

	if result.RowsAffected() == 0 {
		return task.ErrInvalidTransition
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
		`UPDATE TASKS
		SET status = $1,
			lease_token = NULL,
			lease_expires_at = NULL
		WHERE id = $2
			AND lease_token=$3
			AND status = $4
			AND lease_expires_at > now()`, status, id, leaseToken, task.Running)

	if err != nil {
		return err
	}

	if result.RowsAffected() == 0 {
		return task.ErrLeaseLost
	}
	return nil
}

func (r *Repository) RequeueExpired(ctx context.Context) (int64, error) {
	result, err := r.pool.Exec(ctx, `
	UPDATE tasks
	SET status = $1,
		lease_token = NULL,
		lease_expires_at = NULL
	WHERE status = $2
		AND lease_expires_at <= now()`, task.Queued, task.Running)

	if err != nil {
		return 0, err
	}

	return result.RowsAffected(), nil
}
