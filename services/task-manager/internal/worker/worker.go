package worker

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type LeaseQueue interface {
	LeaseRenewer
	ClaimWithLease(ctx context.Context, leaseDuration time.Duration) (task.ClaimedTask, error)

	CompleteWithLease(ctx context.Context, id string, leaseToken string) error
	FailWithLease(ctx context.Context, id string, leaseToken string) error
}

type Executor interface {
	Execute(ctx context.Context, job task.Task) error
}

type Worker struct {
	id       int
	queue    LeaseQueue
	executor Executor
	config   WorkerConfig
	logger   *slog.Logger
}

type WorkerConfig struct {
	PollInterval      time.Duration
	LeaseDuration     time.Duration
	HeartbeatInterval time.Duration
}

// NewWorker creates a Worker that processes one task at a time.
func NewWorker(id int, queue LeaseQueue, executor Executor, config WorkerConfig, logger *slog.Logger) (*Worker, error) {
	err := errors.Join(
		mustBePositive("worker id", id),
		config.Validate(),
		mustNotBeNil("queue", queue),
		mustNotBeNil("executor", executor),
	)
	if logger == nil {
		return nil, errors.New("logger is required")
	}
	if err != nil {
		return nil, err
	}

	return &Worker{
		id:       id,
		queue:    queue,
		executor: executor,
		config:   config,
		logger:   logger.With("worker_id", id),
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

		job, err := w.queue.ClaimWithLease(claimCtx, w.config.LeaseDuration)
		if err == nil {
			if err := processWithLease(
				executionCtx,
				w.executor,
				w.queue,
				job,
				w.config.LeaseDuration,
				w.config.HeartbeatInterval,
				w.logger,
			); err != nil {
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

func (c WorkerConfig) Validate() error {
	return errors.Join(
		mustBePositive("poll interval", c.PollInterval),
		mustBePositive("heart beat interval", c.HeartbeatInterval),
		validateHeartbeatInterval(c.HeartbeatInterval, c.LeaseDuration),
	)
}

func (w *Worker) wait(ctx context.Context) error {
	select {
	case <-ctx.Done():
	case <-time.After(w.config.PollInterval):
	}
	return ctx.Err()
}

func processWithLease(ctx context.Context, executor Executor, queue LeaseQueue, job task.ClaimedTask,
	leaseDuration time.Duration, heartbeatInterval time.Duration, logger *slog.Logger) error {
	if err := ctx.Err(); err != nil {
		return err
	}

	log := logger.With("task_id", job.ID, "workflow_id", job.WorkflowID, "task_type", job.Type)
	log.Info("task started")
	start := time.Now()
	execErr, heartbeatErr := executeWithHeartbeat(ctx, executor, queue, job, leaseDuration, heartbeatInterval)
	log = log.With("duration", time.Since(start))
	if err := interruptionError(ctx, execErr, heartbeatErr); err != nil {
		log.Warn("task interrupted", "error", err)
		return err
	}

	saveCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if execErr != nil {
		log.Error("task execution failed", "error", execErr)

		if err := queue.FailWithLease(saveCtx, job.ID, job.LeaseToken); err != nil {
			return fmt.Errorf(
				"%w: fail task %s: %w",
				task.ErrFinalization,
				job.ID,
				err,
			)
		}

		return nil
	}
	if err := queue.CompleteWithLease(saveCtx, job.ID, job.LeaseToken); err != nil {
		return fmt.Errorf(
			"%w: complete task %s: %w",
			task.ErrFinalization,
			job.ID,
			err,
		)
	}
	log.Info("task completed")

	return nil

}
