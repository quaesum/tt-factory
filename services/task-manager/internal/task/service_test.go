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
