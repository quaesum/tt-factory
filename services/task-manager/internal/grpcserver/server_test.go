package grpcserver

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	pb "github.com/quaesum/tt-factory/services/task-manager/gen/task/v1"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func TestHealthCheck(t *testing.T) {
	var dbErr error
	s := New(task.NewService(task.NewMemoryRepository()), func(ctx context.Context) error {
		if deadline, ok := ctx.Deadline(); !ok || time.Until(deadline) > time.Second {
			t.Fatal("missing readiness deadline")
		}
		return dbErr
	})
	if got, err := s.HealthCheck(t.Context(), &pb.HealthCheckRequest{}); err != nil || got.Status != "SERVING" {
		t.Fatalf("healthy: %v, %v", got, err)
	}
	dbErr = errors.New("database offline")
	if _, err := s.HealthCheck(t.Context(), &pb.HealthCheckRequest{}); status.Code(err) != codes.Unavailable {
		t.Fatalf("unhealthy: %v", err)
	}
}

func TestListTasksPages(t *testing.T) {
	ctx := t.Context()
	s := New(task.NewService(task.NewMemoryRepository()), func(context.Context) error { return nil })
	for i := range task.MaxPageSize + 1 {
		_, err := s.CreateTask(ctx, &pb.CreateTaskRequest{WorkflowId: "jobs", IdempotencyKey: fmt.Sprint(i)})
		if err != nil {
			t.Fatal(err)
		}
	}
	req := &pb.WorkflowRequest{WorkflowId: "jobs"}
	if _, err := s.ListTasks(ctx, req); status.Code(err) != codes.ResourceExhausted {
		t.Fatalf("silent truncation: %v", err)
	}
	for _, invalid := range []int32{-1, task.MaxPageSize + 1} {
		req.PageSize = invalid
		if _, err := s.ListTasks(ctx, req); status.Code(err) != codes.InvalidArgument {
			t.Fatalf("invalid size: %v", err)
		}
	}
	req.PageSize = 25
	seen := make(map[string]bool)
	for {
		page, err := s.ListTasks(ctx, req)
		if err != nil || len(page.Tasks) > 25 || len(page.Tasks) == 0 {
			t.Fatalf("page: %v, %v", page, err)
		}
		for _, job := range page.Tasks {
			if seen[job.Id] {
				t.Fatal("duplicate task")
			}
			seen[job.Id] = true
		}
		if page.NextAfterId == "" {
			break
		}
		req.AfterId = page.NextAfterId
	}
	if count, err := s.CountTasks(ctx, req); err != nil || int(count.Count) != len(seen) {
		t.Fatalf("count: %v, %v; saw %d jobs", count, err, len(seen))
	}
	if _, err := s.GetTask(ctx, &pb.GetTaskRequest{Id: req.AfterId}); err != nil {
		t.Fatal(err)
	}
	req.WorkflowId = "other"
	if _, err := s.ListTasks(ctx, req); status.Code(err) != codes.InvalidArgument {
		t.Fatalf("cross-workflow cursor: %v", err)
	}
	req.AfterId = "invalid"
	if _, err := s.ListTasks(ctx, req); status.Code(err) != codes.InvalidArgument {
		t.Fatalf("invalid cursor: %v", err)
	}
}
