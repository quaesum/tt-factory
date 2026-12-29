//go:build integration

package postgres

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func startJob(t *testing.T, r *Repository) task.ClaimedTask {
	t.Helper()
	s := task.NewService(r)
	first, err := s.CreateRevision(t.Context(), "workflow", "unique", "v1")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.CreateRevision(t.Context(), "workflow", "unique", "v2"); !errors.Is(err, task.ErrKeyConflict) {
		t.Fatalf("changed revision: %v", err)
	}
	job, err := r.ClaimWithLease(t.Context(), time.Minute, 5)
	if err != nil || job.ID != first.ID || job.Fingerprint() != first.Fingerprint() {
		t.Fatalf("claim=%+v err=%v", job, err)
	}
	return job
}

func checkEvents(t *testing.T, r *Repository, id string, reasons ...string) {
	t.Helper()
	s := task.NewService(r)
	var after int64
	for i, reason := range reasons {
		page, next, err := s.History(t.Context(), id, after, 1)
		if err != nil || len(page) != 1 || page[0].Reason != reason || page[0].ID <= after ||
			page[0].At.IsZero() || (next == 0) != (i == len(reasons)-1) {
			t.Fatalf("want %s, got %+v next=%d err=%v", reason, page, next, err)
		}
		after = next
	}
}

func expireJob(t *testing.T, r *Repository, id string) {
	t.Helper()
	if _, err := r.pool.Exec(t.Context(), `UPDATE tasks SET lease_expires_at = now() - interval '1 second' WHERE id=$1`, id); err != nil {
		t.Fatal(err)
	}
}

func TestCancellationLifecycle(t *testing.T) {
	for _, crashed := range []bool{false, true} {
		r := newTestRepository(t)
		ctx := t.Context()
		job := startJob(t, r)
		id, token := job.ID, job.LeaseToken
		if err := r.RenewLease(ctx, id, token, time.Minute); err != nil {
			t.Fatal(err)
		}
		for range 2 {
			if got, err := r.Cancel(ctx, id); err != nil || got.Status != task.Cancelling {
				t.Fatalf("cancel: %+v %v", got, err)
			}
		}
		for _, err := range []error{
			r.RenewLease(ctx, id, token, time.Minute), r.RecordSuccessWithLease(ctx, id, token),
			r.CompleteWithLease(ctx, id, token), r.FailWithLease(ctx, id, token),
			r.RetryWithLease(ctx, id, token, time.Hour),
		} {
			if !errors.Is(err, task.ErrCancelRequested) {
				t.Fatalf("expected cancellation, got %v", err)
			}
		}
		if err := r.ConfirmCancelWithLease(ctx, id, "00000000-0000-0000-0000-000000000000"); !errors.Is(err, task.ErrLeaseLost) {
			t.Fatal("wrong owner acknowledged cancellation", err)
		}
		reason := "cancel_confirmed"
		if crashed {
			reason = "cancel_recovered"
			expireJob(t, r, id)
			if err := r.ConfirmCancelWithLease(ctx, id, token); !errors.Is(err, task.ErrLeaseLost) {
				t.Fatal("expired owner acknowledged cancellation", err)
			}
			if got, err := r.RecoverExpired(ctx, 1); err != nil || got != (task.RecoveryResult{Cancelled: 1}) {
				t.Fatal(got, err)
			}
		} else if err := r.ConfirmCancelWithLease(ctx, id, token); err != nil {
			t.Fatal(err)
		}
		job.Status = task.Cancelled
		assertLeaseFinalized(t, ctx, r, job.Task)
		if got, err := r.Cancel(ctx, id); err != nil || got != job.Task {
			t.Fatalf("repeated cancellation: %+v %v", got, err)
		}
		checkEvents(t, r, id, "created", "claimed", "cancel_requested", reason)
	}
}

func TestRecoverSkipsLockedCancellation(t *testing.T) {
	r := newTestRepository(t)
	ctx, stop := context.WithTimeout(t.Context(), 5*time.Second)
	defer stop()
	locked := startJob(t, r)
	if _, err := r.Cancel(ctx, locked.ID); err != nil {
		t.Fatal(err)
	}
	expireJob(t, r, locked.ID)
	other := insertClaimTask(t, ctx, r, 2, time.Now().UTC(), task.Running)
	expireJob(t, r, other.ID)
	tx, err := r.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback(ctx) }()
	if _, err := tx.Exec(ctx, `SELECT id FROM tasks WHERE id=$1 FOR UPDATE`, locked.ID); err != nil {
		t.Fatal(err)
	}
	if got, err := r.RecoverExpired(ctx, 5); err != nil || got != (task.RecoveryResult{Requeued: 1}) {
		t.Fatalf("recovery while locked: %+v %v", got, err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if got, err := r.RecoverExpired(ctx, 5); err != nil || got != (task.RecoveryResult{Cancelled: 1}) {
		t.Fatalf("after unlock: %+v %v", got, err)
	}
}

func TestRecoverRecordedExecution(t *testing.T) {
	r := newTestRepository(t)
	ctx := t.Context()
	job := startJob(t, r)
	for range 2 {
		if err := r.RecordSuccessWithLease(ctx, job.ID, job.LeaseToken); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := r.Cancel(ctx, job.ID); !errors.Is(err, task.ErrAlreadyFinished) {
		t.Fatal(err)
	}
	if err := r.RetryWithLease(ctx, job.ID, job.LeaseToken, time.Minute); !errors.Is(err, task.ErrLeaseLost) {
		t.Fatal(err)
	}
	expireJob(t, r, job.ID)
	if got, err := r.RecoverExpired(ctx, 1); err != nil || got != (task.RecoveryResult{Succeeded: 1}) {
		t.Fatalf("recovery: %+v %v", got, err)
	}
	if _, err := r.ClaimWithLease(ctx, time.Minute, 5); !errors.Is(err, task.ErrNoTasks) {
		t.Fatal(err)
	}
	job.Status = task.Succeeded
	assertLeaseFinalized(t, ctx, r, job.Task)
	checkEvents(t, r, job.ID, "created", "claimed", "execution_recorded", "success_recovered")
}

func TestRetryHistoryAndMigrationReplay(t *testing.T) {
	r := newTestRepository(t)
	ctx := t.Context()
	job := startJob(t, r)
	if err := r.RetryWithLease(ctx, job.ID, job.LeaseToken, time.Hour); err != nil {
		t.Fatal(err)
	}
	if _, err := r.pool.Exec(ctx, `UPDATE tasks SET available_at=now()`); err != nil {
		t.Fatal(err)
	}
	second, err := r.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil || second.Attempts != 2 || second.Fingerprint() != job.Fingerprint() {
		t.Fatalf("second claim: %+v %v", second, err)
	}
	if err := r.RecordSuccessWithLease(ctx, job.ID, job.LeaseToken); !errors.Is(err, task.ErrLeaseLost) {
		t.Fatal("stale checkpoint", err)
	}
	if err := r.FailWithLease(ctx, second.ID, second.LeaseToken); err != nil {
		t.Fatal(err)
	}
	if _, err := r.Cancel(ctx, job.ID); !errors.Is(err, task.ErrAlreadyFinished) {
		t.Fatal(err)
	}
	for _, name := range []string{"005_task_execution.sql", "006_task_history.sql"} {
		sql, err := os.ReadFile("../../migrations/" + name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := r.pool.Exec(ctx, string(sql)); err != nil {
			t.Fatal(err)
		}
	}
	checkEvents(t, r, job.ID, "created", "claimed", "retry_scheduled", "claimed", "execution_failed")
	events, err := r.History(ctx, job.ID, 0, 10)
	if err != nil || events[2].AvailableAt == nil || events[2].Attempt != 1 || events[4].Attempt != 2 {
		t.Fatalf("history=%+v err=%v", events, err)
	}
}

func TestCancelRace(t *testing.T) {
	for _, op := range []string{"complete", "retry", "checkpoint"} {
		t.Run(op, func(t *testing.T) {
			r := newTestRepository(t)
			ctx, stop := context.WithTimeout(t.Context(), 5*time.Second)
			defer stop()
			job := startJob(t, r)
			done := make(chan error, 1)
			go func() {
				_, err := r.Cancel(ctx, job.ID)
				done <- err
			}()
			var err error
			switch op {
			case "complete":
				err = r.CompleteWithLease(ctx, job.ID, job.LeaseToken)
			case "retry":
				err = r.RetryWithLease(ctx, job.ID, job.LeaseToken, time.Minute)
			case "checkpoint":
				err = r.RecordSuccessWithLease(ctx, job.ID, job.LeaseToken)
			}
			cancelErr := <-done
			switch {
			case errors.Is(err, task.ErrCancelRequested) && cancelErr == nil:
				if err := r.ConfirmCancelWithLease(ctx, job.ID, job.LeaseToken); err != nil {
					t.Fatal(err)
				}
				job.Status = task.Cancelled
			case op == "retry" && err == nil && cancelErr == nil:
				job.Status = task.Cancelled
			case op != "retry" && err == nil && errors.Is(cancelErr, task.ErrAlreadyFinished):
				if op == "checkpoint" {
					if err := r.CompleteWithLease(ctx, job.ID, job.LeaseToken); err != nil {
						t.Fatal(err)
					}
				}
				job.Status = task.Succeeded
			default:
				t.Fatalf("cancel=%v %s=%v", cancelErr, op, err)
			}
			assertLeaseFinalized(t, ctx, r, job.Task)
		})
	}
}
