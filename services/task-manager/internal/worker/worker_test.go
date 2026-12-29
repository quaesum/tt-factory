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
	renew renewFunc
	claim func(context.Context) (task.Task, error)
	calls int
	id    string
	state task.Status
	err   error
}

func (*fakeQueue) RecordSuccessWithLease(context.Context, string, string) error { return nil }
func (*fakeQueue) ConfirmCancelWithLease(context.Context, string, string) error {
	panic("unexpected cancellation")
}

func (*fakeQueue) RetryWithLease(context.Context, string, string, time.Duration) error {
	panic("unexpected RetryWithLease call")
}

func (q *fakeQueue) ClaimWithLease(ctx context.Context, duration time.Duration, _ int32) (task.ClaimedTask, error) {
	if q.claim != nil {
		job, err := q.claim(ctx)
		if err != nil {
			return task.ClaimedTask{}, err
		}
		return task.ClaimedTask{Task: job, LeaseToken: "token-" + job.ID, LeaseExpiresAt: time.Now().Add(duration)}, nil
	}
	return task.ClaimedTask{}, task.ErrNoTasks
}

func (q *fakeQueue) RenewLease(ctx context.Context, id, token string, duration time.Duration) error {
	if q.renew != nil {
		return q.renew(ctx, id, token, duration)
	}
	return nil
}

func (q *fakeQueue) CompleteWithLease(ctx context.Context, id, token string) error {
	if token != "token-"+id {
		return task.ErrLeaseLost
	}
	return q.record(ctx, id, task.Succeeded)
}

func (q *fakeQueue) FailWithLease(ctx context.Context, id, token string) error {
	if token != "token-"+id {
		return task.ErrLeaseLost
	}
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
		queue    LeaseQueue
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
			cfg := testPoolConfig().workerConfig()
			cfg.PollInterval = tt.interval
			w, err := NewWorker(tt.id, tt.queue, tt.executor, cfg, tt.logger)
			if w != nil || err == nil {
				t.Fatalf("NewWorker() = %v, %v; want nil worker and error", w, err)
			}
		})
	}
}

func TestNewWorkerLeaseConfig(t *testing.T) {
	for _, tt := range []struct {
		lease, heartbeat time.Duration
		valid            bool
	}{
		{999, 500, false},
		{time.Microsecond, 999, true},
		{time.Second, 0, false},
		{time.Second, -1, false},
		{time.Second, time.Second, false},
		{time.Second, 2 * time.Second, false},
	} {
		cfg := testPoolConfig().workerConfig()
		cfg.LeaseDuration, cfg.HeartbeatInterval = tt.lease, tt.heartbeat
		w, err := NewWorker(1, &fakeQueue{}, &ErrorExecutor{}, cfg, slog.New(slog.DiscardHandler))
		if (err == nil) != tt.valid || (w != nil) != tt.valid {
			t.Errorf("config %+v: worker=%v error=%v", cfg, w, err)
		}
	}
}

func newTestWorker(t *testing.T, queue LeaseQueue, executor Executor) *Worker {
	t.Helper()
	w, err := NewWorker(1, queue, executor, testPoolConfig().workerConfig(), slog.New(slog.DiscardHandler))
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
			claimed := task.ClaimedTask{Task: job, LeaseToken: "token-" + job.ID}
			if err := processWithLease(ctx, w.executor, q, claimed, w.config, w.logger); !errors.Is(err, tt.saveErr) {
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
		job := task.ClaimedTask{Task: task.Task{ID: "abc"}, LeaseToken: "token-abc"}
		if err := processWithLease(ctx, w.executor, q, job, w.config, w.logger); !errors.Is(err, context.Canceled) {
			t.Fatalf("process() = %v, want context.Canceled", err)
		}
	}
	if calls != 1 || q.calls != 0 {
		t.Fatalf("executions = %d, saves = %d; want 1, 0", calls, q.calls)
	}
}

func TestRunAlreadyStopped(t *testing.T) {
	for _, tt := range []struct {
		name         string
		intake, exec bool
		want         error
	}{
		{"intake", true, false, nil},
		{"execution", false, true, context.Canceled},
		{"both", true, true, context.Canceled},
	} {
		t.Run(tt.name, func(t *testing.T) {
			intake, stop := context.WithCancel(t.Context())
			defer stop()
			exec, cancel := context.WithCancel(t.Context())
			defer cancel()
			if tt.intake {
				stop()
			}
			if tt.exec {
				cancel()
			}
			q := &fakeQueue{claim: func(context.Context) (task.Task, error) {
				t.Fatal("unexpected claim after shutdown")
				return task.Task{}, task.ErrNoTasks
			}}
			w := newTestWorker(t, q, &ErrorExecutor{})
			if err := w.Run(intake, exec); !errors.Is(err, tt.want) {
				t.Fatalf("Run() = %v, want %v", err, tt.want)
			}
		})
	}
}

func TestRunPolling(t *testing.T) {
	for _, tt := range []struct {
		name     string
		claimErr error
		want     error
	}{
		{"empty queue", task.ErrNoTasks, nil},
		{"claim error", errors.New("database unavailable"), nil},
		{"execution cancelled while waiting", task.ErrNoTasks, context.Canceled},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				exec, cancel := context.WithCancel(t.Context())
				defer cancel()
				const shutdown = 2500 * time.Millisecond
				if tt.want == nil {
					time.AfterFunc(shutdown, stop)
				} else {
					time.AfterFunc(shutdown, cancel)
				}
				start := time.Now()
				claims := 0
				q := &fakeQueue{claim: func(context.Context) (task.Task, error) {
					if claims >= 3 || time.Since(start) != time.Duration(claims)*time.Second {
						t.Fatalf("unexpected claim %d at %v", claims+1, time.Since(start))
					}
					claims++
					return task.Task{}, tt.claimErr
				}}
				w := newTestWorker(t, q, &ErrorExecutor{})
				err := w.Run(intake, exec)
				if !errors.Is(err, tt.want) || time.Since(start) != shutdown || claims != 3 || q.calls != 0 {
					t.Fatalf("Run() = %v after %v; claims = %d, saves = %d", err, time.Since(start), claims, q.calls)
				}
			})
		})
	}
}

func TestRunCancelDuringClaim(t *testing.T) {
	for _, name := range []string{"intake", "execution"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				exec, cancel := context.WithCancel(t.Context())
				defer cancel()
				var want error
				interrupt := stop
				if name == "execution" {
					interrupt, want = cancel, context.Canceled
				}
				claims := 0
				q := &fakeQueue{claim: func(ctx context.Context) (task.Task, error) {
					claims++
					time.AfterFunc(time.Millisecond, interrupt)
					<-ctx.Done()
					return task.Task{}, ctx.Err()
				}}
				w := newTestWorker(t, q, &ErrorExecutor{})
				if err := w.Run(intake, exec); !errors.Is(err, want) || claims != 1 || q.calls != 0 {
					t.Fatalf("Run() = %v, claims = %d, saves = %d", err, claims, q.calls)
				}
			})
		})
	}
}

func singleJobQueue(t *testing.T) *fakeQueue {
	t.Helper()
	claimed := false
	return &fakeQueue{claim: func(context.Context) (task.Task, error) {
		if claimed {
			t.Fatal("unexpected second claim")
		}
		claimed = true
		return task.Task{ID: "abc", Status: task.Running}, nil
	}}
}

func TestRunHeartbeatDuringGracefulShutdown(t *testing.T) {
	for _, lose := range []bool{false, true} {
		t.Run(fmt.Sprintf("loseLease=%t", lose), func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				time.AfterFunc(time.Second, stop)
				q := singleJobQueue(t)
				start := time.Now()
				renewals := 0
				q.renew = func(ctx context.Context, id, token string, duration time.Duration) error {
					renewals++
					if ctx.Err() != nil || id != "abc" || token != "token-abc" || duration != 30*time.Second ||
						time.Since(start) != time.Duration(renewals)*10*time.Second {
						t.Error("unexpected renewal during shutdown")
					}
					if lose && renewals == 2 {
						return task.ErrLeaseLost
					}
					return nil
				}
				w := newTestWorker(t, q, &SleepExecutor{Duration: 35 * time.Second})
				err := w.Run(intake, t.Context())
				if lose {
					if !errors.Is(err, task.ErrLeaseLost) || renewals != 2 || q.calls != 0 || time.Since(start) != 20*time.Second {
						t.Fatalf("lost lease: err=%v renewals=%d saves=%d", err, renewals, q.calls)
					}
				} else if err != nil || renewals != 3 || q.calls != 1 || q.state != task.Succeeded {
					t.Fatalf("graceful shutdown: err=%v renewals=%d saves=%d", err, renewals, q.calls)
				}
			})
		})
	}
}

func TestRunGracefulShutdown(t *testing.T) {
	for _, name := range []string{"during execution", "at claim return"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				q := singleJobQueue(t)
				if name == "at claim return" {
					claim := q.claim
					q.claim = func(ctx context.Context) (task.Task, error) {
						job, err := claim(ctx)
						stop()
						return job, err
					}
				} else {
					time.AfterFunc(time.Millisecond, stop)
				}
				w := newTestWorker(t, q, &SleepExecutor{Duration: time.Second})
				start := time.Now()
				if err := w.Run(intake, t.Context()); err != nil {
					t.Fatal(err)
				}
				if time.Since(start) != time.Second || q.calls != 1 || q.id != "abc" || q.state != task.Succeeded {
					t.Fatalf("expected one completed task after 1s, got %+v after %v", q, time.Since(start))
				}
			})
		})
	}
}

func TestRunInterrupted(t *testing.T) {
	for _, want := range []error{context.Canceled, context.DeadlineExceeded} {
		t.Run(want.Error(), func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				var exec context.Context
				var cancel context.CancelFunc
				if want == context.Canceled {
					exec, cancel = context.WithCancel(t.Context())
					time.AfterFunc(time.Millisecond, cancel)
				} else {
					exec, cancel = context.WithTimeout(t.Context(), time.Millisecond)
				}
				defer cancel()
				q := singleJobQueue(t)
				w := newTestWorker(t, q, &SleepExecutor{Duration: time.Second})
				start := time.Now()
				err := w.Run(t.Context(), exec)
				if !errors.Is(err, want) || time.Since(start) != time.Millisecond || q.calls != 0 {
					t.Fatalf("Run() = %v after %v, saves = %d", err, time.Since(start), q.calls)
				}
			})
		})
	}
}

func TestRunSaveAfterCancellation(t *testing.T) {
	exec, cancel := context.WithCancel(t.Context())
	defer cancel()
	q := singleJobQueue(t)
	w := newTestWorker(t, q, executeFunc(func(context.Context, task.Task) error {
		cancel()
		return nil
	}))
	err := w.Run(t.Context(), exec)
	if !errors.Is(err, context.Canceled) || q.calls != 1 || q.state != task.Succeeded || q.id != "abc" {
		t.Fatalf("Run() = %v, queue = %+v", err, q)
	}
}

func TestRunMultipleTasks(t *testing.T) {
	for _, first := range []task.Status{task.Succeeded, task.Failed} {
		t.Run(string(first), func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				q := &fakeQueue{}
				claims := 0
				q.claim = func(context.Context) (task.Task, error) {
					claims++
					switch claims {
					case 1:
						return task.Task{ID: "first", Status: task.Running}, nil
					case 2:
						if q.calls != 1 || q.id != "first" || q.state != first {
							t.Fatalf("second claim before first task finalized: %+v", q)
						}
						return task.Task{ID: "second", Status: task.Running}, nil
					default:
						t.Fatal("unexpected third claim")
						return task.Task{}, task.ErrNoTasks
					}
				}
				w := newTestWorker(t, q, executeFunc(func(ctx context.Context, job task.Task) error {
					if job.ID == "second" {
						stop()
					} else if first == task.Failed {
						return errors.New("invalid video")
					}
					return nil
				}))
				start := time.Now()
				if err := w.Run(intake, t.Context()); err != nil {
					t.Fatal(err)
				}
				if time.Since(start) != 0 || q.calls != 2 || q.id != "second" || q.state != task.Succeeded {
					t.Fatalf("expected two back-to-back tasks, got %+v after %v", q, time.Since(start))
				}
			})
		})
	}
}

func TestRunFinalizationError(t *testing.T) {
	for _, tt := range []struct {
		state    task.Status
		executor Executor
	}{
		{task.Succeeded, &SleepExecutor{}},
		{task.Failed, &ErrorExecutor{}},
	} {
		t.Run(string(tt.state), func(t *testing.T) {
			q := singleJobQueue(t)
			q.err = errors.New("database unavailable")
			w := newTestWorker(t, q, tt.executor)
			err := w.Run(t.Context(), t.Context())
			if !errors.Is(err, q.err) || q.calls != 1 || q.state != tt.state || q.id != "abc" {
				t.Fatalf("Run() = %v, queue = %+v", err, q)
			}
		})
	}
}
