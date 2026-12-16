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
		return fmt.Errorf("complete task %s: %w", job.ID, err)
	}
	log.Info("task completed")
	return nil
}
