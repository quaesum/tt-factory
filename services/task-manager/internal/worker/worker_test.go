package worker

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type SleepExecutor struct {
	Duration time.Duration
}

func (e *SleepExecutor) Execute(ctx context.Context, job task.Task) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(e.Duration):
		return nil
	}
}

type ErrorExecutor struct{}

func (e *ErrorExecutor) Execute(ctx context.Context, job task.Task) error {
	return errors.New("video processing failed")
}

type executeFunc func(context.Context, task.Task) error

func (f executeFunc) Execute(ctx context.Context, job task.Task) error {
	return f(ctx, job)
}

type fakeQueue struct {
	calls int
	id    string
	state task.Status
	err   error
}

func (q *fakeQueue) Claim(context.Context) (task.Task, error) {
	return task.Task{}, task.ErrNoTasks
}

func (q *fakeQueue) Complete(ctx context.Context, id string) error {
	return q.record(ctx, id, task.Succeeded)
}

func (q *fakeQueue) Fail(ctx context.Context, id string) error {
	return q.record(ctx, id, task.Failed)
}

func (q *fakeQueue) record(ctx context.Context, id string, state task.Status) error {
	q.calls++
	q.id, q.state = id, state
	if err := ctx.Err(); err != nil {
		return err
	}
	if deadline, ok := ctx.Deadline(); !ok || time.Until(deadline) > 5*time.Second {
		return errors.New("missing or excessive save timeout")
	}
	return q.err
}

func TestNewWorkerInvalidConfig(t *testing.T) {
	q, e, log := &fakeQueue{}, &ErrorExecutor{}, slog.New(slog.DiscardHandler)
	for _, tt := range []struct {
		name     string
		id       int
		queue    Queue
		executor Executor
		interval time.Duration
		logger   *slog.Logger
	}{
		{"zero ID", 0, q, e, time.Second, log},
		{"negative ID", -1, q, e, time.Second, log},
		{"nil queue", 1, nil, e, time.Second, log},
		{"nil executor", 1, q, nil, time.Second, log},
		{"zero interval", 1, q, e, 0, log},
		{"negative interval", 1, q, e, -time.Second, log},
		{"nil logger", 1, q, e, time.Second, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			w, err := NewWorker(tt.id, tt.queue, tt.executor, tt.interval, tt.logger)
			if w != nil || err == nil {
				t.Fatalf("NewWorker() = %v, %v; want nil worker and error", w, err)
			}
		})
	}
}

func newTestWorker(t *testing.T, queue Queue, executor Executor) *Worker {
	t.Helper()
	w, err := NewWorker(1, queue, executor, time.Second, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	return w
}

func TestWait(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		w := newTestWorker(t, &fakeQueue{}, &ErrorExecutor{})
		start := time.Now()
		if err := w.wait(t.Context()); err != nil || time.Since(start) != time.Second {
			t.Fatalf("poll returned after %v: %v", time.Since(start), err)
		}
		ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
		defer cancel()
		start = time.Now()
		if err := w.wait(ctx); !errors.Is(err, context.DeadlineExceeded) || time.Since(start) != 100*time.Millisecond {
			t.Fatalf("deadline returned after %v: %v", time.Since(start), err)
		}
		ctx, stop := context.WithCancel(t.Context())
		stop()
		if err := w.wait(ctx); !errors.Is(err, context.Canceled) {
			t.Fatalf("wait() = %v, want context.Canceled", err)
		}
	})
}

func TestProcess(t *testing.T) {
	saveErr := errors.New("database unavailable")
	job := task.Task{ID: "abc", WorkflowID: "project", Type: task.RenderProject, Status: task.Running}
	for _, tt := range []struct {
		name     string
		executor Executor
		state    task.Status
		saveErr  error
	}{
		{"success", &SleepExecutor{}, task.Succeeded, nil},
		{"execution failure", &ErrorExecutor{}, task.Failed, nil},
		{"complete failure", &SleepExecutor{}, task.Succeeded, saveErr},
		{"fail failure", &ErrorExecutor{}, task.Failed, saveErr},
		{"executor timeout", executeFunc(func(context.Context, task.Task) error {
			return context.DeadlineExceeded
		}), task.Failed, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			q := &fakeQueue{err: tt.saveErr}
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			calls := 0
			w := newTestWorker(t, q, executeFunc(func(ctx context.Context, got task.Task) error {
				calls++
				if got != job {
					t.Fatalf("Execute() got %+v, want %+v", got, job)
				}
				err := tt.executor.Execute(ctx, got)
				cancel() // Shutdown starts after execution but before persistence.
				return err
			}))
			if err := w.process(ctx, job); !errors.Is(err, tt.saveErr) {
				t.Fatalf("process() = %v, want %v", err, tt.saveErr)
			}
			if calls != 1 || q.calls != 1 || q.id != job.ID || q.state != tt.state {
				t.Fatalf("executions = %d, queue = %+v; want one %s for %s", calls, q, tt.state, job.ID)
			}
		})
	}
}

func TestProcessInterrupted(t *testing.T) {
	q := &fakeQueue{}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	calls := 0
	w := newTestWorker(t, q, executeFunc(func(ctx context.Context, job task.Task) error {
		calls++
		cancel()
		return fmt.Errorf("execute: %w", ctx.Err())
	}))
	for range 2 {
		if err := w.process(ctx, task.Task{ID: "abc"}); !errors.Is(err, context.Canceled) {
			t.Fatalf("process() = %v, want context.Canceled", err)
		}
	}
	if calls != 1 || q.calls != 0 {
		t.Fatalf("executions = %d, saves = %d; want 1, 0", calls, q.calls)
	}
}
