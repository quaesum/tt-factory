package executor_test

import (
	"context"
	"errors"
	"io"
	"os"
	"testing"

	"github.com/quaesum/tt-factory/services/task-manager/internal/executor"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"github.com/quaesum/tt-factory/services/task-manager/internal/worker"
)

var _ worker.Executor = (*executor.Artifact)(nil)

func TestArtifactConcurrentAttemptsAndReplay(t *testing.T) {
	dir := t.TempDir()
	job := task.Task{ID: "one", WorkflowID: "../../project", ProjectRevision: "v1", Status: task.Running}
	revision := func(context.Context, string) (string, error) { return "v1", nil }
	started := make(chan struct{})
	release := make(chan struct{})
	first, err := executor.NewArtifact(dir, revision, func(_ context.Context, _ task.Task, w io.Writer) error {
		close(started)
		<-release
		_, err := io.WriteString(w, "late attempt")
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	calls := 0
	second, err := executor.NewArtifact(dir, revision, func(_ context.Context, _ task.Task, w io.Writer) error {
		calls++
		_, err := io.WriteString(w, "winner")
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { done <- first.Execute(t.Context(), job) }()
	<-started
	err = second.Execute(t.Context(), job)
	close(release)
	if err := errors.Join(err, <-done); err != nil {
		t.Fatal(err)
	}
	if err := second.Execute(t.Context(), job); err != nil || calls != 1 {
		t.Fatalf("replayed render: calls=%d err=%v", calls, err)
	}
	if _, err := first.Open(t.Context(), job); err == nil {
		t.Fatal("returned an uncommitted result")
	}
	job.Status = task.Succeeded
	f, err := first.Open(t.Context(), job)
	if err != nil {
		t.Fatal(err)
	}
	got, err := io.ReadAll(f)
	if err := errors.Join(err, f.Close()); err != nil || string(got) != "winner" {
		t.Fatalf("result=%s err=%v", got, err)
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 1 {
		t.Fatalf("files=%v err=%v", files, err)
	}
}

func TestArtifactInterrupted(t *testing.T) {
	for _, cause := range []error{task.ErrInvalidRevision, context.Canceled, task.ErrRetryable} {
		t.Run(cause.Error(), func(t *testing.T) {
			dir := t.TempDir()
			ctx, stop := context.WithCancel(t.Context())
			defer stop()
			revision := "v1"
			a, err := executor.NewArtifact(dir, func(context.Context, string) (string, error) {
				return revision, nil
			}, func(_ context.Context, _ task.Task, w io.Writer) error {
				if _, err := io.WriteString(w, "partial"); err != nil {
					return err
				}
				switch cause {
				case task.ErrInvalidRevision:
					revision = "v2"
				case context.Canceled:
					stop()
				default:
					return cause
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
			if err := a.Execute(ctx, task.Task{ID: "one", ProjectRevision: "v1"}); !errors.Is(err, cause) {
				t.Fatalf("got %v, want %v", err, cause)
			}
			if files, err := os.ReadDir(dir); err != nil || len(files) != 0 {
				t.Fatalf("files=%v err=%v", files, err)
			}
		})
	}
}
