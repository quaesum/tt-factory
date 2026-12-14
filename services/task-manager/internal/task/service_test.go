package task

import (
	"context"
	"errors"
	"testing"
)

func TestIndependentRuns(t *testing.T) {
	s := NewService(NewMemoryRepository())
	ctx := t.Context()
	first, err := s.Create(ctx, "  project-1 ")
	if err != nil {
		t.Fatal(err)
	}
	second, err := s.Create(ctx, "project-1")
	if err != nil {
		t.Fatal(err)
	}
	if first.ID == "" || first.ID == second.ID {
		t.Fatal("separate runs must have distinct IDs")
	}
	got, err := s.Get(ctx, first.ID)
	if err != nil || got != first || got.WorkflowID != "project-1" || got.Status != Queued || got.Type != RenderProject {
		t.Fatalf("unexpected stored task: %+v, %v", got, err)
	}
}

func TestErrors(t *testing.T) {
	s := NewService(NewMemoryRepository())
	if _, err := s.Create(t.Context(), " \t"); !errors.Is(err, ErrInvalidWorkflow) {
		t.Fatalf("blank workflow: %v", err)
	}
	if _, err := s.Get(t.Context(), "missing"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("missing task: %v", err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := s.Create(ctx, "project"); !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled write: %v", err)
	}
}

func TestReplay(t *testing.T) {
	s := NewService(NewMemoryRepository())
	ctx := t.Context()
	first, err := s.CreateWithKey(ctx, "a", "run-1")
	if err != nil {
		t.Fatal(err)
	}
	if got, err := s.CreateWithKey(ctx, "a", "run-1"); err != nil || got != first {
		t.Fatalf("replay: %+v, %v", got, err)
	}
	if _, err := s.CreateWithKey(ctx, "b", "run-1"); !errors.Is(err, ErrKeyConflict) {
		t.Fatalf("conflict: %v", err)
	}
}

func TestCountByWorkflow(t *testing.T) {
	s := NewService(NewMemoryRepository())
	ctx := t.Context()

	tests := []struct {
		workflowID string
		expected   int
	}{
		{"project-1", 2},
		{"project-2", 1},
		{"project-3", 0},
	}

	if _, err := s.Create(ctx, "project-1"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Create(ctx, "project-1"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Create(ctx, "project-2"); err != nil {
		t.Fatal(err)
	}
	for _, tt := range tests {
		t.Run(tt.workflowID, func(t *testing.T) {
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
