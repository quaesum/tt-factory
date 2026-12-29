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
)

type requeueFunc func(context.Context) (int64, error)

func (f requeueFunc) RequeueExpired(ctx context.Context) (int64, error) {
	return f(ctx)
}

func TestNewReaper(t *testing.T) {
	q := requeueFunc(func(context.Context) (int64, error) { return 0, nil })
	log := slog.New(slog.DiscardHandler)
	for _, tt := range []struct {
		name     string
		queue    ExpiredTaskRequeuer
		interval time.Duration
		logger   *slog.Logger
	}{
		{"nil queue", nil, time.Second, log},
		{"zero interval", q, 0, log},
		{"negative interval", q, -time.Second, log},
		{"nil logger", q, time.Second, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if r, err := NewReaper(tt.queue, tt.interval, tt.logger); r != nil || err == nil {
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
				queue := requeueFunc(func(ctx context.Context) (int64, error) {
					starts = append(starts, time.Since(start))
					if tt.block {
						<-ctx.Done()
						return 0, fmt.Errorf("query: %w", ctx.Err())
					}
					switch len(starts) {
					case 1:
						if tt.slow {
							time.Sleep(25 * sec)
						}
						return 0, tt.firstErr
					case 2:
						return 4, nil
					}
					return 0, nil
				})
				var logs bytes.Buffer
				r, err := NewReaper(queue, 10*sec, slog.New(slog.NewTextHandler(&logs, nil)))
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
				if strings.Count(out, "level=ERROR") != wantErrors || strings.Count(out, "count=4") != wantCounts ||
					strings.Count(out, "level=INFO") != 2+wantCounts || strings.Count(out, "component=reaper") != 2+wantCounts+wantErrors ||
					!strings.Contains(out, "reaper started") || !strings.Contains(out, "reaper stopped") {
					t.Errorf("unexpected logs:\n%s", out)
				}
			})
		})
	}
}
