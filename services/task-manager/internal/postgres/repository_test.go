//go:build integration

package postgres

import (
	"context"
	"crypto/rand"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func TestConcurrentCreate(t *testing.T) {
	url := os.Getenv("TEST_DATABASE_URL")
	if url == "" {
		t.Fatal("TEST_DATABASE_URL is required")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	s := task.NewService(NewRepository(pool))
	project := "test-" + rand.Text()
	defer func() {
		if _, err := pool.Exec(ctx, "DELETE FROM tasks WHERE workflow_id IN ($1, $2)", project, project+"-other"); err != nil {
			t.Error(err)
		}
	}()

	const attempts = 16
	type result struct {
		job task.Task
		err error
	}
	results := make(chan result, attempts)
	for range attempts {
		go func() {
			job, err := s.CreateWithKey(ctx, project, project)
			results <- result{job, err}
		}()
	}
	var first task.Task
	for i := range attempts {
		r := <-results
		if i == 0 {
			first = r.job
		}
		if r.err != nil || r.job != first {
			t.Errorf("inconsistent result: %+v, %v", r.job, r.err)
		}
	}
	if t.Failed() {
		return
	}
	if _, err := s.CreateWithKey(ctx, project+"-other", project); !errors.Is(err, task.ErrKeyConflict) {
		t.Fatalf("key conflict: %v", err)
	}
	if got, err := s.Get(ctx, first.ID); err != nil || got != first {
		t.Fatalf("read: %+v, %v", got, err)
	}
	if count, err := s.CountByWorkflow(ctx, project); err != nil || count != 1 {
		t.Fatalf("count = %d, want 1; %v", count, err)
	}
	if _, err := s.Create(ctx, project+"-other"); err != nil {
		t.Fatal(err)
	}
	if jobs, err := s.ListByWorkflow(ctx, project); err != nil || len(jobs) != 1 || jobs[0] != first {
		t.Fatalf("list: %+v, %v", jobs, err)
	}
}

func TestCountByWorkflow(t *testing.T) {
	url := os.Getenv("TEST_DATABASE_URL")
	if url == "" {
		t.Fatal("TEST_DATABASE_URL is required")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	s := task.NewService(NewRepository(pool))
	prefix := "test-" + rand.Text()
	tests := []struct {
		workflowID string
		expected   int
	}{
		{prefix + "-A", 3},
		{prefix + "-B", 2},
		{prefix + "-C", 0},
	}
	for _, tt := range tests {
		t.Run(tt.workflowID, func(t *testing.T) {
			defer func() {
				cleanupCtx, cancel := context.WithTimeout(
					context.Background(),
					5*time.Second,
				)
				defer cancel()

				if _, err := pool.Exec(
					cleanupCtx,
					"DELETE FROM tasks WHERE workflow_id = $1",
					tt.workflowID,
				); err != nil {
					t.Error(err)
				}
			}()
			for i := 0; i < tt.expected; i++ {
				if _, err := s.Create(ctx, tt.workflowID); err != nil {
					t.Fatal(err)
				}
			}
			count, err := s.CountByWorkflow(ctx, tt.workflowID)
			if err != nil {
				t.Fatalf("CountByWorkflow(%q) error: %v", tt.workflowID, err)
			}
			if count != tt.expected {
				t.Fatalf("CountByWorkflow(%q) = %d; want %d", tt.workflowID, count, tt.expected)
			}
		})
	}
}
