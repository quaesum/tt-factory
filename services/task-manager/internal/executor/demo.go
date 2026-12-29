package executor

import (
	"context"
	"errors"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

// Demo simulates task execution without processing media.
type Demo struct {
	duration time.Duration
}

// NewDemo creates a demo executor with a positive task duration.
func NewDemo(duration time.Duration) (*Demo, error) {
	if duration <= 0 {
		return nil, errors.New("duration must be > 0")
	}
	return &Demo{duration: duration}, nil
}

// Execute waits for the configured duration or context cancellation.
func (d *Demo) Execute(ctx context.Context, job task.Task) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	timer := time.NewTimer(d.duration)

	defer timer.Stop()

	select {
	case <-ctx.Done():
	case <-timer.C:
	}
	return ctx.Err()
}
