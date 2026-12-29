package main

import (
	"context"
	"log/slog"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/config"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type demoQueue struct {
	stop      context.CancelFunc
	completed string
}

func (q *demoQueue) ClaimWithLease(context.Context, time.Duration) (task.ClaimedTask, error) {
	q.stop()
	return task.ClaimedTask{Task: task.Task{ID: "demo", Status: task.Running}, LeaseToken: "demo-token"}, nil
}

func (q *demoQueue) RenewLease(context.Context, string, string, time.Duration) error {
	return nil
}

func (q *demoQueue) CompleteWithLease(_ context.Context, id, token string) error {
	if token != "demo-token" {
		return task.ErrLeaseLost
	}
	q.completed = id
	return nil
}

func (q *demoQueue) FailWithLease(context.Context, string, string) error {
	return nil
}

func TestBuildWorkerPool(t *testing.T) {
	logger := slog.New(slog.DiscardHandler)
	cfg := config.GRPCConfig{
		Executor:          config.ExecutorDemo,
		Workers:           1,
		PollInterval:      time.Second,
		DemoDuration:      3 * time.Second,
		LeaseDuration:     30 * time.Second,
		HeartbeatInterval: 10 * time.Second,
	}
	t.Run("disabled", func(t *testing.T) {
		pool, err := buildWorkerPool(config.GRPCConfig{Executor: config.ExecutorDisabled}, nil, nil)
		if pool != nil || err != nil {
			t.Fatalf("disabled: got %T, %v; want nil, nil", pool, err)
		}
	})
	t.Run("demo", func(t *testing.T) {
		synctest.Test(t, func(t *testing.T) {
			intake, stop := context.WithCancel(t.Context())
			defer stop()
			q := &demoQueue{stop: stop}
			pool, err := buildWorkerPool(cfg, q, logger)
			if err != nil || pool == nil || intake.Err() != nil {
				t.Fatalf("build: pool=%T, err=%v, intake=%v", pool, err, intake.Err())
			}
			start := time.Now()
			err = pool.Run(intake, t.Context())
			if err != nil || q.completed != "demo" || time.Since(start) != cfg.DemoDuration {
				t.Fatalf("Run: err=%v, completed=%q, elapsed=%v", err, q.completed, time.Since(start))
			}
		})
	})
	for _, tt := range []struct {
		name, reason string
		edit         func(*config.GRPCConfig)
	}{
		{"unknown mode", "custom", func(c *config.GRPCConfig) { c.Executor = "custom" }},
		{"invalid demo duration", "duration", func(c *config.GRPCConfig) { c.DemoDuration = 0 }},
		{"invalid worker count", "worker count", func(c *config.GRPCConfig) { c.Workers = 0 }},
	} {
		t.Run(tt.name, func(t *testing.T) {
			invalid := cfg
			tt.edit(&invalid)
			pool, err := buildWorkerPool(invalid, &demoQueue{}, logger)
			if pool != nil || err == nil || !strings.Contains(err.Error(), tt.reason) {
				t.Fatalf("got %T, %v; want nil and error mentioning %q", pool, err, tt.reason)
			}
		})
	}
}
