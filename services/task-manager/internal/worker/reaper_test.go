package worker

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type recoverFunc func(context.Context, int32) (task.RecoveryResult, error)

func (f recoverFunc) RecoverExpired(ctx context.Context, limit int32) (task.RecoveryResult, error) {
	return f(ctx, limit)
}

func TestNewReaper(t *testing.T) {
	q := recoverFunc(func(context.Context, int32) (task.RecoveryResult, error) { return task.RecoveryResult{}, nil })
	log := slog.New(slog.DiscardHandler)
	for _, limit := range []int32{0, -1} {
		if r, err := NewReaper(q, time.Second, limit, log); r != nil || err == nil {
			t.Errorf("accepted max attempts %d", limit)
		}
	}
	for _, tt := range []struct {
		name     string
		queue    ExpiredTaskRecoverer
		interval time.Duration
		logger   *slog.Logger
	}{
		{"nil queue", nil, time.Second, log},
		{"zero interval", q, 0, log},
		{"negative interval", q, -time.Second, log},
		{"nil logger", q, time.Second, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if r, err := NewReaper(tt.queue, tt.interval, 3, tt.logger); r != nil || err == nil {
				t.Fatalf("NewReaper() = %v, %v; want nil, error", r, err)
			}
		})
	}
}

func TestReaperRun(t *testing.T) {
	const sec = time.Second
	for _, tt := range []struct {
		name       string
		stopAt     time.Duration
		deadline   bool
		block      bool
		slow       bool
		firstErr   error
		wantStarts []time.Duration
	}{
		{name: "before first tick", stopAt: 5 * sec},
		{name: "periodic", stopAt: 35 * sec, wantStarts: []time.Duration{10 * sec, 20 * sec, 30 * sec}},
		{name: "database error", stopAt: 25 * sec, firstErr: errors.New("database unavailable"), wantStarts: []time.Duration{10 * sec, 20 * sec}},
		{name: "query cancelled", stopAt: 25 * sec, firstErr: fmt.Errorf("query: %w", context.Canceled), wantStarts: []time.Duration{10 * sec, 20 * sec}},
		{name: "cancel during query", stopAt: 15 * sec, block: true, wantStarts: []time.Duration{10 * sec}},
		{name: "deadline during query", stopAt: 15 * sec, block: true, deadline: true, wantStarts: []time.Duration{10 * sec}},
		{name: "slow query", stopAt: 45 * sec, slow: true, wantStarts: []time.Duration{10 * sec, 35 * sec, 40 * sec}},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				var ctx context.Context
				var cancel context.CancelFunc
				if tt.deadline {
					ctx, cancel = context.WithTimeout(t.Context(), tt.stopAt)
				} else {
					ctx, cancel = context.WithCancel(t.Context())
					time.AfterFunc(tt.stopAt, cancel)
				}
				defer cancel()
				start := time.Now()
				var starts []time.Duration
				queue := recoverFunc(func(ctx context.Context, limit int32) (task.RecoveryResult, error) {
					if limit != 7 {
						t.Fatalf("max attempts = %d, want 7", limit)
					}
					starts = append(starts, time.Since(start))
					if tt.block {
						<-ctx.Done()
						return task.RecoveryResult{}, fmt.Errorf("query: %w", ctx.Err())
					}
					switch len(starts) {
					case 1:
						if tt.slow {
							time.Sleep(25 * sec)
						}
						return task.RecoveryResult{}, tt.firstErr
					case 2:
						return task.RecoveryResult{Requeued: 4, Failed: 2}, nil
					}
					return task.RecoveryResult{}, nil
				})
				var logs bytes.Buffer
				r, err := NewReaper(queue, 10*sec, 7, slog.New(slog.NewTextHandler(&logs, nil)))
				if err != nil {
					t.Fatal(err)
				}
				err = r.Run(ctx)
				if ctx.Err() == nil || !errors.Is(err, ctx.Err()) || time.Since(start) != tt.stopAt {
					t.Fatalf("Run() = %v after %v; want %v after %v", err, time.Since(start), ctx.Err(), tt.stopAt)
				}
				if !slices.Equal(starts, tt.wantStarts) {
					t.Errorf("query starts = %v, want %v", starts, tt.wantStarts)
				}
				out := logs.String()
				wantErrors, wantCounts := 0, 0
				if tt.firstErr != nil {
					wantErrors = 1
					if !strings.Contains(out, tt.firstErr.Error()) {
						t.Errorf("missing query error: %s", out)
					}
				}
				if len(tt.wantStarts) >= 2 {
					wantCounts = 1
				}
				if strings.Count(out, "level=ERROR") != wantErrors || strings.Count(out, "requeued=4 failed=2") != wantCounts ||
					strings.Count(out, "level=INFO") != 2+wantCounts || strings.Count(out, "component=reaper") != 2+wantCounts+wantErrors ||
					!strings.Contains(out, "reaper started") || !strings.Contains(out, "reaper stopped") {
					t.Errorf("unexpected logs:\n%s", out)
				}
			})
		})
	}
}
