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

var errRenewal = errors.New("lease renewal failed")

func heartbeat(ctx context.Context, renewer LeaseRenewer, job task.ClaimedTask, config WorkerConfig, interrupt context.CancelCauseFunc) error {
	lease := config.LeaseDuration.Truncate(time.Microsecond)
	expires := job.LeaseExpiresAt
	if expires.IsZero() {
		expires = time.Now().Add(lease)
	}
	// Reserve half of the slack for cancellation and scheduling latency.
	slack := (lease - config.HeartbeatInterval) / 2
	timer := time.NewTimer(time.Until(expires.Add(config.HeartbeatInterval - lease)))
	defer timer.Stop()

	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-timer.C:
		}
		start := time.Now()
		deadline := expires.Add(-slack)
		if !start.Before(deadline) {
			return fmt.Errorf("%w: %w", errRenewal, context.DeadlineExceeded)
		}
		timeout := fmt.Errorf("%w: task %s: %w", errRenewal, job.ID, context.DeadlineExceeded)
		renewCtx, cancel := context.WithDeadlineCause(ctx, deadline, timeout)
		// Cancel execution even if a driver is slow to return after its deadline.
		stop := context.AfterFunc(renewCtx, func() {
			if context.Cause(renewCtx) == timeout {
				interrupt(timeout)
			}
		})
		err := renewer.RenewLease(renewCtx, job.ID, job.LeaseToken, config.LeaseDuration)
		stop()
		cancel()
		if context.Cause(renewCtx) == timeout || !time.Now().Before(deadline) {
			return timeout
		}
		if err != nil {
			if ctx.Err() != nil && errors.Is(err, ctx.Err()) {
				return ctx.Err()
			}
			return fmt.Errorf("%w: task %s: %w", errRenewal, job.ID, err)
		}
		expires = start.Add(lease)
		timer.Reset(time.Until(start.Add(config.HeartbeatInterval)))
	}
}

func executeWithHeartbeat(ctx context.Context, executor Executor, renewer LeaseRenewer,
	job task.ClaimedTask, config WorkerConfig) (execErr error, heartbeatErr error) {
	taskCtx, cancelTask := context.WithCancelCause(ctx)
	defer cancelTask(nil)

	heartbeatDone := make(chan error, 1)

	go func() {
		err := heartbeat(taskCtx, renewer, job, config, cancelTask)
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
	if errors.Is(heartbeatErr, errRenewal) {
		return heartbeatErr
	}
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
