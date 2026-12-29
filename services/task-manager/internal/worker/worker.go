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
	ClaimWithLease(ctx context.Context, leaseDuration time.Duration, maxAttempts int32) (task.ClaimedTask, error)
	RetryWithLease(ctx context.Context, id string, leaseToken string, delay time.Duration) error
	ConfirmCancelWithLease(ctx context.Context, id, leaseToken string) error
	RecordSuccessWithLease(ctx context.Context, id, leaseToken string) error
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
	RetryPolicy       RetryPolicy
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

		// Use a conservative monotonic bound, including the claim round trip.
		leaseBound := time.Now().Add(w.config.LeaseDuration.Truncate(time.Microsecond))
		job, err := w.queue.ClaimWithLease(claimCtx, w.config.LeaseDuration, w.config.RetryPolicy.MaxAttempts)
		if err == nil {
			if !job.LeaseExpiresAt.IsZero() && job.LeaseExpiresAt.Before(leaseBound) {
				leaseBound = job.LeaseExpiresAt
			}
			slack := (w.config.LeaseDuration.Truncate(time.Microsecond) - w.config.HeartbeatInterval) / 2
			if time.Until(leaseBound) <= slack {
				return task.ErrLeaseLost
			}
			job.LeaseExpiresAt = leaseBound
			if err := processWithLease(
				executionCtx,
				w.executor,
				w.queue,
				job,
				w.config,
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
		task.ValidateLease(c.LeaseDuration, c.HeartbeatInterval),
		c.RetryPolicy.Validate(),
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
	config WorkerConfig, logger *slog.Logger) error {
	if err := ctx.Err(); err != nil {
		return err
	}

	log := logger.With("task_id", job.ID, "workflow_id", job.WorkflowID, "task_type", job.Type, "attempt", job.Attempts)
	log.Info("task started")
	start := time.Now()
	execErr, heartbeatErr := executeWithHeartbeat(ctx, executor, queue, job, config)
	log = log.With("duration", time.Since(start))
	cancelRequested := errors.Is(heartbeatErr, task.ErrCancelRequested)
	if err := interruptionError(ctx, execErr, heartbeatErr); err != nil && !cancelRequested {
		log.Warn("task interrupted", "error", err)
		return err
	}

	saveCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	// Cancellation can win between the last heartbeat and any write below.
	// Acknowledge only after both Executor and Heartbeat have stopped.
	saveError := func(action string, err error) error {
		if errors.Is(err, task.ErrCancelRequested) {
			action = "confirm cancellation"
			err = queue.ConfirmCancelWithLease(saveCtx, job.ID, job.LeaseToken)
			if err == nil {
				log.Info("task cancelled")
				return nil
			}
		}
		return fmt.Errorf("%w: %s task %s: %w", task.ErrFinalization, action, job.ID, err)
	}
	if cancelRequested {
		return saveError("cancel", heartbeatErr)
	}
	if execErr != nil {
		if errors.Is(execErr, task.ErrRetryable) && config.RetryPolicy.CanRetry(job.Attempts) {
			delay := config.RetryPolicy.RetryDelay(job.Attempts)
			err := queue.RetryWithLease(saveCtx, job.ID, job.LeaseToken, delay)
			if err != nil {
				return saveError("retry", err)
			}
			log.Warn("task retry scheduled",
				"max_attempts", config.RetryPolicy.MaxAttempts,
				"retry_delay", delay,
				"error", execErr)
			return nil
		}
		err := queue.FailWithLease(saveCtx, job.ID, job.LeaseToken)
		if !errors.Is(err, task.ErrCancelRequested) {
			log.Error("task execution failed", "error", execErr)
		}
		if err != nil {
			return saveError("fail", err)
		}
		return nil
	}
	if err := queue.RecordSuccessWithLease(saveCtx, job.ID, job.LeaseToken); err != nil {
		return saveError("record success for", err)
	}
	if err := queue.CompleteWithLease(saveCtx, job.ID, job.LeaseToken); err != nil {
		return saveError("complete", err)
	}
	log.Info("task completed")

	return nil
}
