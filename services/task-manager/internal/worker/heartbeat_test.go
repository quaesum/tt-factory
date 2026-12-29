package worker

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type renewFunc func(context.Context, string, string, time.Duration) error

func (f renewFunc) RenewLease(ctx context.Context, id, token string, duration time.Duration) error {
	return f(ctx, id, token, duration)
}

func TestHeartbeat(t *testing.T) {
	const interval = 10 * time.Second
	const lease = 30 * time.Second
	job := task.ClaimedTask{Task: task.Task{ID: "job"}, LeaseToken: "token"}
	for _, tt := range []struct {
		name        string
		cancelAfter time.Duration
		loseAt      int
		wantCalls   int
	}{
		{"cancel before first tick", 5 * time.Second, 0, 0},
		{"periodic renewal", 35 * time.Second, 0, 3},
		{"lease lost on first tick", 35 * time.Second, 1, 1},
		{"lease lost on second tick", 35 * time.Second, 2, 2},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				start := time.Now()
				time.AfterFunc(tt.cancelAfter, cancel)
				calls := 0
				renew := renewFunc(func(_ context.Context, id, token string, duration time.Duration) error {
					calls++
					if id != job.ID || token != job.LeaseToken || duration != lease {
						t.Fatalf("unexpected renewal: id=%q token=%q duration=%v", id, token, duration)
					}
					if elapsed := time.Since(start); elapsed != time.Duration(calls)*interval {
						t.Fatalf("renewal %d at %v", calls, elapsed)
					}
					if calls == tt.loseAt {
						return task.ErrLeaseLost
					}
					return nil
				})

				wantErr, wantTime := context.Canceled, tt.cancelAfter
				if tt.loseAt > 0 {
					wantErr, wantTime = task.ErrLeaseLost, time.Duration(tt.loseAt)*interval
				}
				err := heartbeat(ctx, renew, job, lease, interval)
				if !errors.Is(err, wantErr) || calls != tt.wantCalls || time.Since(start) != wantTime {
					t.Fatalf("heartbeat: err=%v calls=%d elapsed=%v; want %v, %d, %v",
						err, calls, time.Since(start), wantErr, tt.wantCalls, wantTime)
				}
			})
		})
	}
}

func TestHeartbeatCancelDuringRenewal(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		start := time.Now()
		time.AfterFunc(15*time.Second, cancel)
		calls := 0
		renew := renewFunc(func(ctx context.Context, _, _ string, _ time.Duration) error {
			calls++
			<-ctx.Done()
			return ctx.Err()
		})
		err := heartbeat(ctx, renew, task.ClaimedTask{}, 30*time.Second, 10*time.Second)
		if !errors.Is(err, context.Canceled) || calls != 1 || time.Since(start) != 15*time.Second {
			t.Fatalf("heartbeat: err=%v calls=%d elapsed=%v", err, calls, time.Since(start))
		}
	})
}

func TestExecuteWithHeartbeat(t *testing.T) {
	videoErr := errors.New("invalid video")
	dbErr := errors.New("database unavailable")
	job := task.ClaimedTask{Task: task.Task{ID: "job"}, LeaseToken: "token"}
	for _, tt := range []struct {
		name        string
		executeErr  error
		renewErr    error
		cancelAt    time.Duration
		wantCause   error
		wantElapsed time.Duration
	}{
		{"success", nil, nil, 0, nil, 15 * time.Second},
		{"video error", videoErr, nil, 0, nil, 15 * time.Second},
		{"lease lost", nil, task.ErrLeaseLost, 0, task.ErrLeaseLost, 10 * time.Second},
		{"database error", nil, dbErr, 0, dbErr, 10 * time.Second},
		{"parent cancelled", nil, nil, 5 * time.Second, context.Canceled, 5 * time.Second},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				parent, cancel := context.WithCancel(t.Context())
				defer cancel()
				if tt.cancelAt > 0 {
					time.AfterFunc(tt.cancelAt, cancel)
				}
				start := time.Now()
				calls := 0
				renew := renewFunc(func(context.Context, string, string, time.Duration) error {
					calls++
					return tt.renewErr
				})
				var cause error
				execute := executeFunc(func(ctx context.Context, got task.Task) error {
					if got != job.Task {
						t.Errorf("Execute received %+v, want %+v", got, job.Task)
					}
					select {
					case <-ctx.Done():
						cause = context.Cause(ctx)
						return ctx.Err()
					case <-time.After(15 * time.Second):
						return tt.executeErr
					}
				})
				execErr, hbErr := executeWithHeartbeat(parent, execute, renew, job, 30*time.Second, 10*time.Second)
				wantExec, wantHB := tt.executeErr, tt.renewErr
				if tt.wantCause != nil {
					wantExec = context.Canceled
				}
				if wantHB == nil {
					wantHB = context.Canceled
				}
				if !errors.Is(execErr, wantExec) || !errors.Is(hbErr, wantHB) || !errors.Is(cause, tt.wantCause) {
					t.Errorf("exec=%v heartbeat=%v cause=%v; want %v, %v, %v",
						execErr, hbErr, cause, wantExec, wantHB, tt.wantCause)
				}
				if elapsed := time.Since(start); elapsed != tt.wantElapsed {
					t.Errorf("elapsed = %v, want %v", elapsed, tt.wantElapsed)
				}
				if tt.cancelAt == 0 && parent.Err() != nil {
					t.Error("task cancellation reached the parent")
				}
				time.Sleep(20 * time.Second)
				if want := int(tt.wantElapsed / (10 * time.Second)); calls != want {
					t.Errorf("renewals = %d, want %d", calls, want)
				}
			})
		})
	}
}

func TestExecuteWithHeartbeatWaitsForRenewal(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		start := time.Now()
		renew := renewFunc(func(ctx context.Context, _, _ string, _ time.Duration) error {
			<-ctx.Done()
			time.Sleep(time.Second)
			return ctx.Err()
		})
		execErr, hbErr := executeWithHeartbeat(t.Context(), &SleepExecutor{Duration: 15 * time.Second},
			renew, task.ClaimedTask{}, 30*time.Second, 10*time.Second)
		if execErr != nil || !errors.Is(hbErr, context.Canceled) || time.Since(start) != 16*time.Second {
			t.Fatalf("exec=%v heartbeat=%v elapsed=%v", execErr, hbErr, time.Since(start))
		}
	})
}

func TestInterruptionError(t *testing.T) {
	active := t.Context()
	cancelled, cancel := context.WithCancelCause(active)
	shutdown := errors.New("shutdown")
	cancel(shutdown)
	expired, stop := context.WithTimeout(active, 0)
	defer stop()

	videoErr := errors.New("invalid video")
	dbErr := errors.New("database unavailable")
	wrap := func(err error) error { return fmt.Errorf("operation failed: %w", err) }
	for _, tt := range []struct {
		name         string
		ctx          context.Context
		execErr      error
		heartbeatErr error
		want         error
	}{
		{"success", active, nil, context.Canceled, nil},
		{"video error", active, videoErr, wrap(context.Canceled), nil},
		{"lease lost", active, context.Canceled, wrap(task.ErrLeaseLost), task.ErrLeaseLost},
		{"database error", active, context.Canceled, dbErr, dbErr},
		{"parent cancelled", cancelled, context.Canceled, context.Canceled, context.Canceled},
		{"cancelled after success", cancelled, nil, context.Canceled, nil},
		{"parent deadline", expired, context.DeadlineExceeded, context.DeadlineExceeded, context.DeadlineExceeded},
		{"custom cancellation cause", cancelled, wrap(shutdown), context.Canceled, context.Canceled},
		{"lease lost during shutdown", cancelled, context.Canceled, wrap(task.ErrLeaseLost), task.ErrLeaseLost},
		{"renewal timeout", active, context.Canceled, wrap(context.DeadlineExceeded), context.DeadlineExceeded},
		{"deadline after success", expired, nil, context.DeadlineExceeded, nil},
		{"wrapped deadline after success", expired, nil, wrap(context.DeadlineExceeded), nil},
		{"lease lost at deadline", expired, context.DeadlineExceeded, wrap(task.ErrLeaseLost), task.ErrLeaseLost},
	} {
		t.Run(tt.name, func(t *testing.T) {
			got := interruptionError(tt.ctx, tt.execErr, tt.heartbeatErr)
			if !errors.Is(got, tt.want) {
				t.Fatalf("interruptionError() = %v, want %v", got, tt.want)
			}
		})
	}
}
