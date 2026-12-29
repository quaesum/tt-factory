package executor_test

import (
	"context"
	"errors"
	"sync"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/executor"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"github.com/quaesum/tt-factory/services/task-manager/internal/worker"
)

var _ worker.Executor = (*executor.Demo)(nil)

func TestNewDemo(t *testing.T) {
	for _, duration := range []time.Duration{-time.Second, 0, time.Nanosecond, time.Hour} {
		t.Run(duration.String(), func(t *testing.T) {
			demo, err := executor.NewDemo(duration)
			invalid := duration <= 0
			if (demo == nil) != invalid || (err != nil) != invalid {
				t.Fatalf("NewDemo(%v) = %v, %v", duration, demo, err)
			}
		})
	}
}

func newDemo(t *testing.T) *executor.Demo {
	t.Helper()
	demo, err := executor.NewDemo(5 * time.Second)
	if err != nil {
		t.Fatal(err)
	}
	return demo
}

func TestDemoExecute(t *testing.T) {
	for _, tt := range []struct {
		name string
		want error
		wait time.Duration
	}{
		{"success", nil, 5 * time.Second},
		{"already cancelled", context.Canceled, 0},
		{"cancel during execution", context.Canceled, time.Second},
		{"deadline", context.DeadlineExceeded, 2 * time.Second},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				demo := newDemo(t)
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				switch tt.want {
				case context.Canceled:
					if tt.wait == 0 {
						cancel()
					} else {
						time.AfterFunc(tt.wait, cancel)
					}
				case context.DeadlineExceeded:
					var stop context.CancelFunc
					ctx, stop = context.WithTimeout(ctx, tt.wait)
					defer stop()
				}
				start := time.Now()
				err := demo.Execute(ctx, task.Task{})
				if !errors.Is(err, tt.want) || time.Since(start) != tt.wait {
					t.Fatalf("got %v after %v, want %v after %v", err, time.Since(start), tt.want, tt.wait)
				}
			})
		})
	}
}

func TestDemoReusable(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		demo := newDemo(t)
		for i := range 2 {
			start := time.Now()
			if err := demo.Execute(t.Context(), task.Task{}); err != nil || time.Since(start) != 5*time.Second {
				t.Fatalf("call %d: got %v after %v", i+1, err, time.Since(start))
			}
		}
	})
}

func TestDemoConcurrent(t *testing.T) {
	for _, name := range []string{"all finish", "independent cancellation"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				demo := newDemo(t)
				second, cancel := context.WithCancel(t.Context())
				defer cancel()
				start := time.Now()
				var wg sync.WaitGroup
				for i := range 4 {
					wg.Go(func() {
						ctx := t.Context()
						wantTime := 5 * time.Second
						var wantErr error
						if i == 1 && name == "independent cancellation" {
							ctx, wantTime, wantErr = second, time.Second, context.Canceled
						}
						err := demo.Execute(ctx, task.Task{})
						if !errors.Is(err, wantErr) || time.Since(start) != wantTime {
							t.Errorf("task %d: got %v after %v, want %v after %v", i+1, err, time.Since(start), wantErr, wantTime)
						}
					})
				}
				if name == "independent cancellation" {
					time.AfterFunc(time.Second, cancel)
				}
				wg.Wait()
				if elapsed := time.Since(start); elapsed != 5*time.Second {
					t.Fatalf("four tasks took %v, want 5s", elapsed)
				}
			})
		})
	}
}
