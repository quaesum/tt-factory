package worker

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type processQueue struct {
	renewFunc
	checkpoint func(context.Context, string, string) error
	retry      func(context.Context, string, string, time.Duration) error
	save       func(context.Context, string, string, task.Status) error
}

func (q *processQueue) RecordSuccessWithLease(ctx context.Context, id, token string) error {
	if q.checkpoint != nil {
		return q.checkpoint(ctx, id, token)
	}
	return nil
}

func (q *processQueue) ConfirmCancelWithLease(ctx context.Context, id, token string) error {
	return q.save(ctx, id, token, task.Cancelled)
}

func (*processQueue) ClaimWithLease(context.Context, time.Duration, int32) (task.ClaimedTask, error) {
	panic("processing an existing claim must not claim another task")
}

func (q *processQueue) CompleteWithLease(ctx context.Context, id, token string) error {
	return q.save(ctx, id, token, task.Succeeded)
}

func (q *processQueue) RetryWithLease(ctx context.Context, id, token string, delay time.Duration) error {
	if q.retry == nil {
		panic("unexpected RetryWithLease call")
	}
	return q.retry(ctx, id, token, delay)
}

func (q *processQueue) FailWithLease(ctx context.Context, id, token string) error {
	return q.save(ctx, id, token, task.Failed)
}

func TestProcessWithLease(t *testing.T) {
	videoErr := errors.New("invalid video")
	dbErr := errors.New("database unavailable")
	job := task.ClaimedTask{
		Task:       task.Task{ID: "job", WorkflowID: "workflow", Type: task.RenderProject, Status: task.Running},
		LeaseToken: "private-token",
		Attempts:   1,
	}
	for _, tt := range []struct {
		name        string
		execErr     error
		renewErr    error
		saveErr     error
		cancelEarly bool
		cancelAt    time.Duration
		cancelLate  bool
		wantSave    task.Status
		wantErr     error
	}{
		{name: "success", wantSave: task.Succeeded},
		{name: "video error", execErr: videoErr, wantSave: task.Failed},
		{name: "lease lost", renewErr: task.ErrLeaseLost, wantErr: task.ErrLeaseLost},
		{name: "cancel requested", renewErr: task.ErrCancelRequested, wantSave: task.Cancelled},
		{name: "cancel confirmation lost", renewErr: task.ErrCancelRequested, wantSave: task.Cancelled, saveErr: task.ErrLeaseLost, wantErr: task.ErrLeaseLost},
		{name: "renewal error", renewErr: dbErr, wantErr: dbErr},
		{name: "cancel before execution", cancelEarly: true, wantErr: context.Canceled},
		{name: "cancel during execution", cancelAt: time.Second, wantErr: context.Canceled},
		{name: "cancel after success", cancelLate: true, wantSave: task.Succeeded},
		{name: "fail error", execErr: videoErr, saveErr: dbErr, wantSave: task.Failed, wantErr: dbErr},
		{name: "complete error", saveErr: dbErr, wantSave: task.Succeeded, wantErr: dbErr},
		{name: "lease lost at completion", saveErr: task.ErrLeaseLost, wantSave: task.Succeeded, wantErr: task.ErrLeaseLost},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				if tt.cancelEarly {
					cancel()
				} else if tt.cancelAt > 0 {
					time.AfterFunc(tt.cancelAt, cancel)
				}
				executions, saves := 0, 0
				exec := executeFunc(func(ctx context.Context, got task.Task) error {
					executions++
					if got != job.Task {
						t.Errorf("unexpected task: %+v", got)
					}
					select {
					case <-ctx.Done():
						return ctx.Err()
					case <-time.After(15 * time.Second):
						if tt.cancelLate {
							cancel()
						}
						return tt.execErr
					}
				})
				q := &processQueue{
					renewFunc: func(context.Context, string, string, time.Duration) error {
						return tt.renewErr
					},
					save: func(ctx context.Context, id, token string, status task.Status) error {
						saves++
						if id != job.ID || token != job.LeaseToken || status != tt.wantSave {
							t.Errorf("unexpected finalization for %q: %s", id, status)
						}
						deadline, ok := ctx.Deadline()
						if ctx.Err() != nil || !ok || time.Until(deadline) != 5*time.Second {
							t.Errorf("invalid save context: err=%v deadline=%v", ctx.Err(), deadline)
						}
						return tt.saveErr
					},
				}
				var logs bytes.Buffer
				logger := slog.New(slog.NewJSONHandler(&logs, nil))
				err := processWithLease(ctx, exec, q, job, testPoolConfig().workerConfig(), logger)
				if !errors.Is(err, tt.wantErr) || errors.Is(err, task.ErrFinalization) != (tt.saveErr != nil) {
					t.Errorf("processWithLease() = %v, want cause %v, save error %v", err, tt.wantErr, tt.saveErr)
				}
				wantExecutions, wantSaves := 1, 0
				if tt.cancelEarly {
					wantExecutions = 0
				}
				if tt.wantSave != "" {
					wantSaves = 1
				}
				if executions != wantExecutions || saves != wantSaves {
					t.Errorf("executions=%d saves=%d, want %d and %d", executions, saves, wantExecutions, wantSaves)
				}
				if strings.Contains(logs.String(), job.LeaseToken) {
					t.Error("lease token leaked into logs")
				}
				if tt.execErr != nil && !strings.Contains(logs.String(), tt.execErr.Error()) {
					t.Error("execution error missing from logs")
				}
			})
		})
	}
}

func TestProcessWithLeaseRetry(t *testing.T) {
	dbErr := errors.New("connection lost")
	execErr := fmt.Errorf("upload unavailable: %w", task.ErrRetryable)
	for _, tt := range []struct {
		name     string
		attempt  int32
		lateStop bool
		retryErr error
		wantFail bool
	}{
		{"first", 1, false, nil, false},
		{"last retry", 4, false, nil, false},
		{"limit reached", 5, false, nil, true},
		{"above limit", 6, false, nil, true},
		{"late cancellation", 2, true, nil, false},
		{"database error", 2, false, dbErr, false},
		{"lost lease", 2, false, task.ErrLeaseLost, false},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				cfg := testPoolConfig().workerConfig()
				cfg.RetryPolicy.MaxAttempts = 5
				job := task.ClaimedTask{
					Task:       task.Task{ID: "job", Status: task.Running},
					Attempts:   tt.attempt,
					LeaseToken: "private-token",
				}
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				exec := executeFunc(func(context.Context, task.Task) error {
					if tt.lateStop {
						cancel()
					}
					return execErr
				})
				var calls []task.Status
				var delay time.Duration
				q := &processQueue{
					retry: func(saveCtx context.Context, id, token string, d time.Duration) error {
						calls = append(calls, task.Queued)
						delay = d
						base := cfg.RetryPolicy.Backoff(tt.attempt)
						if id != job.ID || token != job.LeaseToken || d < base/2 || d >= base {
							t.Errorf("unexpected retry: id=%q delay=%v", id, d)
						}
						deadline, ok := saveCtx.Deadline()
						if saveCtx.Err() != nil || !ok || time.Until(deadline) != 5*time.Second {
							t.Errorf("retry context: err=%v hasDeadline=%t deadline=%v", saveCtx.Err(), ok, deadline)
						}
						return tt.retryErr
					},
					save: func(_ context.Context, _, _ string, status task.Status) error {
						calls = append(calls, status)
						return nil
					},
				}
				var logs bytes.Buffer
				err := processWithLease(ctx, exec, q, job, cfg, slog.New(slog.NewJSONHandler(&logs, nil)))
				if !errors.Is(err, tt.retryErr) || errors.Is(err, task.ErrFinalization) != (tt.retryErr != nil) {
					t.Errorf("got %v, want finalization cause %v", err, tt.retryErr)
				}
				want := task.Queued
				if tt.wantFail {
					want = task.Failed
				}
				if len(calls) != 1 || calls[0] != want {
					t.Errorf("finalizations = %v, want only %v", calls, want)
				}
				if strings.Contains(logs.String(), job.LeaseToken) {
					t.Error("lease token leaked into logs")
				}
				var scheduled bool
				for _, line := range bytes.Split(bytes.TrimSpace(logs.Bytes()), []byte("\n")) {
					var fields map[string]any
					if err := json.Unmarshal(line, &fields); err != nil {
						t.Fatal(err)
					}
					if fields["msg"] == "task retry scheduled" {
						scheduled = true
						if fields["level"] != "WARN" || fields["error"] != execErr.Error() ||
							fields["attempt"] != float64(tt.attempt) || fields["max_attempts"] != float64(cfg.RetryPolicy.MaxAttempts) ||
							fields["retry_delay"] != float64(delay) {
							t.Errorf("unexpected retry log: %s", line)
						}
					}
				}
				if scheduled != (!tt.wantFail && tt.retryErr == nil) {
					t.Errorf("unexpected retry scheduled log presence: %t", scheduled)
				}
			})
		})
	}
}
