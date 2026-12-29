package worker

import (
	"context"
	"errors"
	"log/slog"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type Reaper struct {
	queue       ExpiredTaskRecoverer
	maxAttempts int32
	interval    time.Duration
	logger      *slog.Logger
}

type ExpiredTaskRecoverer interface {
	RecoverExpired(ctx context.Context, maxAttempts int32) (task.RecoveryResult, error)
}

func NewReaper(queue ExpiredTaskRecoverer, interval time.Duration, maxAttempts int32, logger *slog.Logger) (*Reaper, error) {
	err := errors.Join(
		mustNotBeNil("queue", queue),
		mustBePositive("interval", interval),
		mustBePositive("max attempts", maxAttempts),
	)
	if logger == nil {
		return nil, errors.New("logger is required")
	}
	if err != nil {
		return nil, err
	}
	logger = logger.With("component", "reaper")
	return &Reaper{
		queue:       queue,
		maxAttempts: maxAttempts,
		interval:    interval,
		logger:      logger,
	}, nil
}

func (r *Reaper) Run(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	r.logger.Info("reaper started")
	defer r.logger.Info("reaper stopped")

	ticker := time.NewTicker(r.interval)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
			result, err := r.queue.RecoverExpired(ctx, r.maxAttempts)
			if err != nil {
				if ctx.Err() != nil {
					return ctx.Err()
				}

				r.logger.Error("failed to recover expired tasks", "error", err)
				continue
			}
			if result != (task.RecoveryResult{}) {
				r.logger.Info("expired tasks recovered", "requeued", result.Requeued, "failed", result.Failed,
					"cancelled", result.Cancelled, "succeeded", result.Succeeded)
			}
		}
	}
}
