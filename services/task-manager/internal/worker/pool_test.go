package worker

import (
	"context"
	"errors"
	"log/slog"
	"math"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func testPoolConfig() PoolConfig {
	return PoolConfig{
		WorkerCount:         1,
		PollInterval:        time.Second,
		InitialRestartDelay: time.Second,
		MaxRestartDelay:     8 * time.Second,
		StablePeriod:        time.Minute,
		LeaseDuration:       30 * time.Second,
		HeartbeatInterval:   10 * time.Second,
		RetryPolicy: RetryPolicy{
			MaxAttempts:  3,
			InitialDelay: 2 * time.Second,
			MaxDelay:     time.Minute,
		},
	}
}

func TestPoolConfigWorkerRetryPolicy(t *testing.T) {
	cfg := testPoolConfig()
	if got := cfg.workerConfig().RetryPolicy; got != cfg.RetryPolicy {
		t.Fatalf("worker retry policy = %+v, want %+v", got, cfg.RetryPolicy)
	}
}

func newTestPool(t *testing.T, cfg PoolConfig, q LeaseQueue, e Executor) *Pool {
	t.Helper()
	p, err := NewPool(cfg, q, e, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func TestNewPoolInvalidConfig(t *testing.T) {
	q, e, log := &fakeQueue{}, &ErrorExecutor{}, slog.New(slog.DiscardHandler)
	for _, tt := range []struct {
		name string
		edit func(*PoolConfig)
	}{
		{"worker count", func(c *PoolConfig) { c.WorkerCount = 0 }},
		{"poll interval", func(c *PoolConfig) { c.PollInterval = -1 }},
		{"initial delay", func(c *PoolConfig) { c.InitialRestartDelay = 0 }},
		{"stable period", func(c *PoolConfig) { c.StablePeriod = 0 }},
		{"maximum delay", func(c *PoolConfig) { c.MaxRestartDelay = c.InitialRestartDelay - 1 }},
		{"retry attempts", func(c *PoolConfig) { c.RetryPolicy.MaxAttempts = 0 }},
		{"initial retry delay", func(c *PoolConfig) { c.RetryPolicy.InitialDelay = time.Nanosecond }},
		{"maximum retry delay", func(c *PoolConfig) { c.RetryPolicy.MaxDelay = c.RetryPolicy.InitialDelay - 1 }},
	} {
		t.Run(tt.name, func(t *testing.T) {
			cfg := testPoolConfig()
			tt.edit(&cfg)
			if p, err := NewPool(cfg, q, e, log); p != nil || err == nil {
				t.Fatalf("NewPool() = %v, %v; want nil pool and error", p, err)
			}
		})
	}
	for _, tt := range []struct {
		name string
		q    LeaseQueue
		e    Executor
		log  *slog.Logger
	}{
		{"queue", nil, e, log},
		{"executor", q, nil, log},
		{"logger", q, e, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if p, err := NewPool(testPoolConfig(), tt.q, tt.e, tt.log); p != nil || err == nil {
				t.Fatalf("NewPool() = %v, %v; want nil pool and error", p, err)
			}
		})
	}
	cfg := testPoolConfig()
	cfg.MaxRestartDelay = cfg.InitialRestartDelay
	newTestPool(t, cfg, q, e)
}

func TestNewPoolConcurrentValidation(t *testing.T) {
	var wg sync.WaitGroup
	for i := range 16 {
		wg.Go(func() {
			cfg := testPoolConfig()
			invalid := i%2 == 0
			if invalid {
				cfg.MaxRestartDelay = 0
			}
			p, err := NewPool(cfg, &fakeQueue{}, &ErrorExecutor{}, slog.New(slog.DiscardHandler))
			if (err != nil) != invalid || (p == nil) != invalid {
				t.Errorf("invalid=%v: NewPool() = %v, %v", invalid, p, err)
			}
		})
	}
	wg.Wait()
}

func TestNextBackoff(t *testing.T) {
	const max = time.Duration(math.MaxInt64)
	for _, tt := range []struct{ current, limit, want time.Duration }{
		{1, 30, 2}, {16, 30, 30}, {30, 30, 30}, {4, 9, 8},
		{max / 2, max, max - 1}, {max/2 + 1, max, max}, {max, max, max},
	} {
		if got := nextBackoff(tt.current, tt.limit); got != tt.want {
			t.Errorf("nextBackoff(%v, %v) = %v, want %v", tt.current, tt.limit, got, tt.want)
		}
	}
}

func TestJitter(t *testing.T) {
	for _, delay := range []time.Duration{0, 1, 2, 3, 9, time.Second, math.MaxInt64} {
		for range 100 {
			got := jitter(delay)
			if delay <= 1 && got != delay || delay > 1 && (got < delay/2 || got >= delay) {
				t.Fatalf("jitter(%v) = %v, outside expected range", delay, got)
			}
		}
	}
}

func TestPoolRestartBackoff(t *testing.T) {
	for _, tt := range []struct {
		name      string
		stable    time.Duration
		longRun   int
		wantBases []int
	}{
		{"growth and cap", time.Minute, 0, []int{1, 2, 4, 8, 8}},
		{"stable reset", time.Minute, 3, []int{1, 2, 1, 2}},
		{"backoff is not uptime", time.Millisecond, 0, []int{1, 2, 4, 8}},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				cfg := testPoolConfig()
				cfg.StablePeriod = tt.stable
				cfg.LeaseDuration = 3 * time.Minute
				cfg.HeartbeatInterval = 90 * time.Second
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				var delays []time.Duration
				var failedAt time.Time
				// A save timeout must not be mistaken for cancellation of the pool.
				q := &fakeQueue{err: context.DeadlineExceeded}
				q.claim = func(context.Context) (task.Task, error) {
					if !failedAt.IsZero() {
						delays = append(delays, time.Since(failedAt))
					}
					if len(delays) == len(tt.wantBases) {
						stop()
						return task.Task{}, task.ErrNoTasks
					}
					if len(delays)+1 == tt.longRun {
						time.Sleep(tt.stable)
					}
					failedAt = time.Now()
					return task.Task{ID: "job", Status: task.Running}, nil
				}
				p := newTestPool(t, cfg, q, &SleepExecutor{})
				if err := p.Run(intake, t.Context()); err != nil {
					t.Fatal(err)
				}
				if len(delays) != len(tt.wantBases) || q.calls != len(tt.wantBases) {
					t.Fatalf("delays = %v, save attempts = %d", delays, q.calls)
				}
				for i, n := range tt.wantBases {
					base := time.Duration(n) * time.Second
					if delays[i] < base/2 || delays[i] >= base {
						t.Errorf("restart %d: got %v, want [%v, %v)", i+1, delays[i], base/2, base)
					}
				}
			})
		})
	}
}

func TestPoolShutdownDuringBackoff(t *testing.T) {
	for _, name := range []string{"intake", "execution"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				exec, cancel := context.WithCancel(t.Context())
				defer cancel()
				q := &fakeQueue{err: errors.New("save failed")}
				q.claim = func(context.Context) (task.Task, error) {
					return task.Task{ID: "job", Status: task.Running}, nil
				}
				p := newTestPool(t, testPoolConfig(), q, &SleepExecutor{})
				var want error
				if name == "intake" {
					time.AfterFunc(time.Millisecond, stop)
				} else {
					time.AfterFunc(time.Millisecond, cancel)
					want = context.Canceled
				}
				start := time.Now()
				err := p.Run(intake, exec)
				if !errors.Is(err, want) || time.Since(start) != time.Millisecond || q.calls != 1 {
					t.Fatalf("Run() = %v after %v, saves = %d", err, time.Since(start), q.calls)
				}
			})
		})
	}
}

type poolQueue struct {
	claims, completed atomic.Int32
	failFirst         bool
}

func (q *poolQueue) ClaimWithLease(context.Context, time.Duration, int32) (task.ClaimedTask, error) {
	id := "other"
	if q.claims.Add(1) == 1 {
		id = "first"
	}
	return task.ClaimedTask{Task: task.Task{ID: id, Status: task.Running}, LeaseToken: "token-" + id}, nil
}

func (q *poolQueue) RenewLease(context.Context, string, string, time.Duration) error {
	return nil
}

func (q *poolQueue) CompleteWithLease(_ context.Context, id, token string) error {
	if token != "token-"+id {
		return task.ErrLeaseLost
	}
	if q.failFirst && id == "first" {
		return errors.New("save failed")
	}
	q.completed.Add(1)
	return nil
}

func (*poolQueue) RecordSuccessWithLease(context.Context, string, string) error { return nil }
func (*poolQueue) ConfirmCancelWithLease(context.Context, string, string) error {
	panic("unexpected cancellation")
}

func (*poolQueue) RetryWithLease(context.Context, string, string, time.Duration) error {
	panic("unexpected RetryWithLease call")
}

func (q *poolQueue) FailWithLease(context.Context, string, string) error {
	return errors.New("unexpected failure")
}

func TestPoolConcurrencyLimit(t *testing.T) {
	for _, name := range []string{"graceful shutdown", "execution cancelled", "partial failure"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				cfg := testPoolConfig()
				cfg.WorkerCount = 4
				q := &poolQueue{failFirst: name == "partial failure"}
				p := newTestPool(t, cfg, q, &SleepExecutor{Duration: time.Second})
				intake, stop := context.WithCancel(t.Context())
				defer stop()
				exec, cancel := context.WithCancel(t.Context())
				defer cancel()
				done := make(chan error, 1)
				go func() { done <- p.Run(intake, exec) }()
				synctest.Wait()
				if got := q.claims.Load(); got != 4 {
					t.Fatalf("initial claims = %d, want 4", got)
				}

				var wantErr error
				var wantClaims, wantCompleted int32 = 4, 4
				switch name {
				case "partial failure":
					// Three healthy slots take new jobs while the fourth waits 0.5–1s.
					time.Sleep(1100 * time.Millisecond)
					if q.claims.Load() != 7 || q.completed.Load() != 3 {
						t.Fatalf("during restart: claims = %d, completed = %d", q.claims.Load(), q.completed.Load())
					}
					time.Sleep(900*time.Millisecond - time.Nanosecond)
					synctest.Wait()
					if got := q.claims.Load(); got != 8 {
						t.Fatalf("claims after restart = %d, want 8", got)
					}
					wantClaims, wantCompleted = 8, 7
					stop()
				case "execution cancelled":
					wantErr, wantCompleted = context.Canceled, 0
					cancel()
				default:
					stop()
				}
				if err := <-done; !errors.Is(err, wantErr) {
					t.Fatalf("Run() = %v, want %v", err, wantErr)
				}
				if q.claims.Load() != wantClaims || q.completed.Load() != wantCompleted {
					t.Fatalf("claims = %d, completed = %d; want %d, %d", q.claims.Load(), q.completed.Load(), wantClaims, wantCompleted)
				}
			})
		})
	}
}
