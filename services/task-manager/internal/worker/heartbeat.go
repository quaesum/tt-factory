package worker

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type LeaseRenewer interface {
	RenewLease(ctx context.Context, id string, leaseToken string, leaseDuration time.Duration) error
}

func heartbeat(ctx context.Context, renewer LeaseRenewer, job task.ClaimedTask, leaseDuration, interval time.Duration) error {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()

	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
			err := renewer.RenewLease(ctx, job.ID, job.LeaseToken, leaseDuration)
			if err != nil {
				return fmt.Errorf("renew lease on task id %v failed: %w", job.ID, err)
			}
		}
	}

}

func executeWithHeartbeat(ctx context.Context, executor Executor, renewer LeaseRenewer,
	job task.ClaimedTask, leaseDuration time.Duration, interval time.Duration) (execErr error, heartbeatErr error) {
	taskCtx, cancelTask := context.WithCancelCause(ctx)
	defer cancelTask(nil)

	heartbeatDone := make(chan error, 1)

	go func() {
		err := heartbeat(taskCtx, renewer, job, leaseDuration, interval)
		if err != nil {
			cancelTask(err)
		}
		heartbeatDone <- err
	}()

	execErr = executor.Execute(taskCtx, job.Task)

	cancelTask(nil)

	heartbeatErr = <-heartbeatDone

	return execErr, heartbeatErr
}

func interruptionError(ctx context.Context, execErr error, heartbeatErr error) error {
	parentDeadline := errors.Is(ctx.Err(), context.DeadlineExceeded) && errors.Is(heartbeatErr, context.DeadlineExceeded)
	if heartbeatErr != nil &&
		!errors.Is(heartbeatErr, context.Canceled) &&
		!parentDeadline {
		return heartbeatErr
	}

	if err := ctx.Err(); err != nil {
		if errors.Is(execErr, err) ||
			errors.Is(execErr, context.Cause(ctx)) {
			return err
		}
	}
	return nil
}
