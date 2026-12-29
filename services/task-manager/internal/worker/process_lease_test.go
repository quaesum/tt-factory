package worker

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type processQueue struct {
	renewFunc
	save func(context.Context, string, string, task.Status) error
}

func (*processQueue) ClaimWithLease(context.Context, time.Duration) (task.ClaimedTask, error) {
	panic("processing an existing claim must not claim another task")
}

func (q *processQueue) CompleteWithLease(ctx context.Context, id, token string) error {
	return q.save(ctx, id, token, task.Succeeded)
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
				err := processWithLease(ctx, exec, q, job, 30*time.Second, 10*time.Second, logger)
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
