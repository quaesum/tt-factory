package postgres

import (
	"context"
	"errors"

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

func scan(row pgx.Row) (task.Task, error) {
	var job task.Task
	err := row.Scan(&job.ID, &job.WorkflowID, &job.Type, &job.Status, &job.IdempotencyKey, &job.CreatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return task.Task{}, task.ErrNotFound
	}
	job.CreatedAt = job.CreatedAt.UTC()
	return job, err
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
