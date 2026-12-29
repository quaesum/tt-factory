package worker

import (
	"context"
	"errors"
	"log/slog"
	"time"
)

type Reaper struct {
	queue    ExpiredTaskRequeuer
	interval time.Duration
	logger   *slog.Logger
}

type ExpiredTaskRequeuer interface {
	RequeueExpired(ctx context.Context) (int64, error)
}

func NewReaper(queue ExpiredTaskRequeuer, interval time.Duration, logger *slog.Logger) (*Reaper, error) {
	err := errors.Join(
		mustNotBeNil("queue", queue),
		mustBePositive("interval", interval),
	)
	if logger == nil {
		return nil, errors.New("logger is required")
	}
	if err != nil {
		return nil, err
	}
	logger = logger.With("component", "reaper")
	return &Reaper{
		queue:    queue,
		interval: interval,
		logger:   logger,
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
			count, err := r.queue.RequeueExpired(ctx)
			if err != nil {
				if ctx.Err() != nil {
					return ctx.Err()
				}

				r.logger.Error("failed to requeue expired tasks", "error", err)
				continue
			}
			if count > 0 {
				r.logger.Info("expired tasks requeued", "count", count)
			}
		}
	}
}
