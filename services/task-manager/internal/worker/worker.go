package worker

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type Queue interface {
	Claim(ctx context.Context) (task.Task, error)
	Complete(ctx context.Context, id string) error
	Fail(ctx context.Context, id string) error
}

type Executor interface {
	Execute(ctx context.Context, job task.Task) error
}

type Worker struct {
	id           int
	queue        Queue
	executor     Executor
	pollInterval time.Duration
	logger       *slog.Logger
}

// NewWorker creates a Worker that processes one task at a time.
func NewWorker(id int, queue Queue, executor Executor, pollInterval time.Duration, logger *slog.Logger) (*Worker, error) {
	switch {
	case id <= 0:
		return nil, fmt.Errorf("worker ID must be positive, got %d", id)
	case queue == nil:
		return nil, errors.New("queue is required")
	case executor == nil:
		return nil, errors.New("executor is required")
	case pollInterval <= 0:
		return nil, fmt.Errorf("poll interval must be positive, got %s", pollInterval)
	case logger == nil:
		return nil, errors.New("logger is required")
	}
	return &Worker{
		id:           id,
		queue:        queue,
		executor:     executor,
		pollInterval: pollInterval,
		logger:       logger.With("worker_id", id),
	}, nil
}

// Run claims and processes tasks until shutdown or a finalization error.
// Cancelling intakeCtx stops new claims. Cancelling executionCtx
// also interrupts the active task.
func (w *Worker) Run(intakeCtx, executionCtx context.Context) error {
	w.logger.Info(
		"worker started",
	)

	defer w.logger.Info("worker stopped")

	claimCtx, cancelClaim := context.WithCancel(intakeCtx)

	defer cancelClaim()
	stop := context.AfterFunc(executionCtx, cancelClaim)

	defer stop()

	for {
		if err := executionCtx.Err(); err != nil {
			return err
		}

		if intakeCtx.Err() != nil {
			return nil
		}

		job, err := w.queue.Claim(claimCtx)
		if err == nil {
			if err := w.process(executionCtx, job); err != nil {
				return fmt.Errorf("worker %d: %w", w.id, err)
			}
			continue
		}

		if claimCtx.Err() != nil {
			return executionCtx.Err()
		}
		if !errors.Is(err, task.ErrNoTasks) {
			w.logger.Error("claim task", "error", err)
		}
		if err := w.wait(claimCtx); err != nil {
			return executionCtx.Err()
		}

	}
}

func (w *Worker) wait(ctx context.Context) error {
	select {
	case <-ctx.Done():
	case <-time.After(w.pollInterval):
	}
	return ctx.Err()
}

func (w *Worker) process(ctx context.Context, job task.Task) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	log := w.logger.With("task_id", job.ID, "workflow_id", job.WorkflowID, "task_type", job.Type)
	log.Info("task started")
	start := time.Now()
	execErr := w.executor.Execute(ctx, job)
	log = log.With("duration", time.Since(start))
	if err := ctx.Err(); err != nil && (errors.Is(execErr, err) || errors.Is(execErr, context.Cause(ctx))) {
		log.Warn("task interrupted", "error", err)
		return err
	}

	// A finished execution still needs its result persisted during shutdown.
	saveCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if execErr != nil {
		log.Error("task execution failed", "error", execErr)
		if err := w.queue.Fail(saveCtx, job.ID); err != nil {
			return fmt.Errorf("mark task %s failed: %w", job.ID, err)
		}
		return nil
	}
	if err := w.queue.Complete(saveCtx, job.ID); err != nil {
		return fmt.Errorf("%w: complete task %s: %w",
			task.ErrFinalization, job.ID, err)
	}
	log.Info("task completed")
	return nil
}
