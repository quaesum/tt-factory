//go:build integration

package postgres

import (
	"context"
	"errors"
	"math"
	"testing"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func TestClaimAfterLoweringLimit(t *testing.T) {
	repo := newTestRepository(t)
	ctx := t.Context()
	if _, err := repo.ClaimWithLease(ctx, time.Minute, 0); err == nil {
		t.Fatal("accepted zero attempt limit")
	}
	for i, attempts := range []int{math.MaxInt32, 3, 2} {
		job := insertClaimTask(t, ctx, repo, i+1, time.Unix(0, 0).UTC(), task.Queued)
		if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET attempts=$1 WHERE id=$2`, attempts, job.ID); err != nil {
			t.Fatal(err)
		}
	}
	job, err := repo.ClaimWithLease(ctx, time.Minute, 3)
	if err != nil || job.Attempts != 3 {
		t.Fatalf("last permitted claim: %+v, %v", job, err)
	}
	if _, err := repo.ClaimWithLease(ctx, time.Minute, 3); !errors.Is(err, task.ErrNoTasks) {
		t.Fatalf("exhausted queue: %v", err)
	}
	got, err := repo.RecoverExpired(ctx, 3)
	if err != nil || got != (task.RecoveryResult{Failed: 2}) {
		t.Fatalf("recovery: %+v, %v", got, err)
	}
	if err := repo.CompleteWithLease(ctx, job.ID, job.LeaseToken); err != nil {
		t.Fatal(err)
	}
}

func TestLeaseExpiresWhileWaitingForLock(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	insertClaimTask(t, ctx, repo, 1, time.Now().UTC(), task.Queued)
	job, err := repo.ClaimWithLease(ctx, 400*time.Millisecond, 5)
	if err != nil {
		t.Fatal(err)
	}
	tx, err := repo.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback(ctx) }()
	if _, err := tx.Exec(ctx, `SELECT id FROM tasks FOR UPDATE`); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 4)
	go func() { done <- repo.CompleteWithLease(ctx, job.ID, job.LeaseToken) }()
	go func() { done <- repo.FailWithLease(ctx, job.ID, job.LeaseToken) }()
	go func() { done <- repo.RenewLease(ctx, job.ID, job.LeaseToken, time.Minute) }()
	go func() { done <- repo.RetryWithLease(ctx, job.ID, job.LeaseToken, time.Second) }()
	if _, err := tx.Exec(ctx, `SELECT pg_sleep(0.5)`); err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	for range 4 {
		if err := <-done; !errors.Is(err, task.ErrLeaseLost) {
			t.Errorf("expected ErrLeaseLost after lock wait, got %v", err)
		}
	}
}

func TestReadinessAndPagination(t *testing.T) {
	repo := newTestRepository(t)
	ctx := t.Context()
	if err := repo.CheckReady(ctx); err != nil {
		t.Fatal(err)
	}
	s := task.NewService(repo)
	for range 3 {
		if _, err := s.Create(ctx, "page"); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET created_at=now()`); err != nil {
		t.Fatal(err)
	}
	first, next, err := s.ListPage(ctx, "page", "", 2)
	if err != nil || len(first) != 2 || next != first[1].ID || first[0].ID <= next {
		t.Fatalf("first page: %+v %q %v", first, next, err)
	}
	last, end, err := s.ListPage(ctx, "page", next, 2)
	if err != nil || len(last) != 1 || last[0].ID >= next || end != "" {
		t.Fatalf("last page: %+v %q %v", last, end, err)
	}
	if _, err := repo.pool.Exec(ctx, `ALTER TABLE tasks DROP COLUMN attempts`); err != nil {
		t.Fatal(err)
	}
	if err := repo.CheckReady(ctx); err == nil {
		t.Fatal("accepted incomplete schema")
	}
}

func TestRecoverExpiredAttemptLimit(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	for _, limit := range []int32{0, -1} {
		if got, err := repo.RecoverExpired(ctx, limit); err == nil || got != (task.RecoveryResult{}) {
			t.Fatalf("limit %d: got %+v, %v", limit, got, err)
		}
	}
	var jobs []task.Task
	for _, n := range []int{2, 3, 4} {
		job := insertClaimTask(t, ctx, repo, n, time.Unix(0, 0).UTC(), task.Running)
		_, err := repo.pool.Exec(ctx, `UPDATE tasks SET attempts=$1, lease_token=gen_random_uuid(),
			lease_expires_at=now()-interval '1 minute', available_at=now()+interval '1 hour' WHERE id=$2`, n, job.ID)
		if err != nil {
			t.Fatal(err)
		}
		job.Status = task.Failed
		if n < 3 {
			job.Status = task.Queued
		}
		jobs = append(jobs, job)
	}
	type outcome struct {
		result task.RecoveryResult
		err    error
	}
	done := make(chan outcome, 2)
	for range 2 {
		go func() {
			result, err := repo.RecoverExpired(ctx, 3)
			done <- outcome{result, err}
		}()
	}
	var total task.RecoveryResult
	for range 2 {
		out := <-done
		if out.err != nil {
			t.Fatal(out.err)
		}
		total.Requeued += out.result.Requeued
		total.Failed += out.result.Failed
	}
	if total != (task.RecoveryResult{Requeued: 1, Failed: 2}) {
		t.Fatalf("concurrent recovery: %+v", total)
	}
	for i, job := range jobs {
		assertLeaseFinalized(t, ctx, repo, job)
		var attempts int
		var ready bool
		err := repo.pool.QueryRow(ctx, `SELECT attempts, available_at <= now() FROM tasks WHERE id=$1`,
			job.ID).Scan(&attempts, &ready)
		if err != nil || attempts != i+2 || ready != (job.Status == task.Queued) {
			t.Fatalf("job %s: attempts=%d ready=%t err=%v", job.ID, attempts, ready, err)
		}
	}
	if got, err := repo.RecoverExpired(ctx, 3); err != nil || got != (task.RecoveryResult{}) {
		t.Fatalf("repeat recovery: %+v, %v", got, err)
	}
}

func TestRetryWithLease(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
	a, err := repo.ClaimWithLease(ctx, 30*time.Second, 5)
	if err != nil || a.Attempts != 1 {
		t.Fatalf("first claim: attempts=%d err=%v", a.Attempts, err)
	}

	// A retry may be scheduled beyond the current lease's expiration.
	const delay = time.Minute + 123*time.Microsecond
	var before, after, available time.Time
	if err := repo.pool.QueryRow(ctx, `SELECT clock_timestamp()`).Scan(&before); err != nil {
		t.Fatal(err)
	}
	if err := repo.RetryWithLease(ctx, a.ID, a.LeaseToken, delay); err != nil {
		t.Fatal(err)
	}
	assertLeaseFinalized(t, ctx, repo, want)
	var attempts int32
	err = repo.pool.QueryRow(ctx, `SELECT clock_timestamp(), available_at, attempts FROM tasks WHERE id = $1`,
		a.ID).Scan(&after, &available, &attempts)
	if err != nil || attempts != 1 || available.Before(before.Add(delay)) || available.After(after.Add(delay)) {
		t.Fatalf("available=%v, expected [%v, %v], attempts=%d err=%v",
			available, before.Add(delay), after.Add(delay), attempts, err)
	}
	if _, err := repo.ClaimWithLease(ctx, time.Minute, 5); !errors.Is(err, task.ErrNoTasks) {
		t.Fatalf("early claim: got %v, want ErrNoTasks", err)
	}

	// Make the task eligible without sleeping for a minute.
	if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET available_at = now() WHERE id = $1`, a.ID); err != nil {
		t.Fatal(err)
	}
	b, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil || b.ID != a.ID || b.LeaseToken == a.LeaseToken || b.Attempts != 2 {
		t.Fatalf("second claim: id=%s attempts=%d err=%v", b.ID, b.Attempts, err)
	}
	if err := repo.RetryWithLease(ctx, b.ID, b.LeaseToken, time.Microsecond); err != nil {
		t.Fatalf("minimum delay: %v", err)
	}
}

func TestRetryWithLeaseRejected(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
	a, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	snapshot := func() string {
		t.Helper()
		var row string
		if err := repo.pool.QueryRow(ctx, `SELECT row_to_json(t)::text FROM tasks t WHERE id = $1`, a.ID).Scan(&row); err != nil {
			t.Fatal(err)
		}
		return row
	}
	reject := func(callCtx context.Context, id, token string, delay time.Duration, want error) {
		t.Helper()
		before := snapshot()
		err := repo.RetryWithLease(callCtx, id, token, delay)
		if !errors.Is(err, want) || snapshot() != before {
			t.Fatalf("retry with delay %v: got %v, want %v and unchanged row", delay, err, want)
		}
	}
	for _, delay := range []time.Duration{-1, 0, time.Microsecond - 1} {
		reject(ctx, a.ID, a.LeaseToken, delay, task.ErrRetryDelay)
	}
	cancelled, stop := context.WithCancel(ctx)
	stop()
	reject(cancelled, a.ID, a.LeaseToken, time.Second, context.Canceled)
	const other = "00000000-0000-0000-0000-000000000000"
	reject(ctx, other, a.LeaseToken, time.Second, task.ErrLeaseLost)
	reject(ctx, a.ID, other, time.Second, task.ErrLeaseLost)
	if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET lease_expires_at = now() - INTERVAL '1 second' WHERE id = $1`, a.ID); err != nil {
		t.Fatal(err)
	}
	reject(ctx, a.ID, a.LeaseToken, time.Second, task.ErrLeaseLost)
	if n, err := repo.RecoverExpired(ctx, 5); err != nil || n != (task.RecoveryResult{Requeued: 1}) {
		t.Fatalf("requeue: count=%+v err=%v", n, err)
	}
	b, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil || b.ID != a.ID || b.Attempts != 2 {
		t.Fatalf("reclaim: id=%s attempts=%d err=%v", b.ID, b.Attempts, err)
	}
	reject(ctx, a.ID, a.LeaseToken, time.Second, task.ErrLeaseLost)
	if err := repo.CompleteWithLease(ctx, b.ID, b.LeaseToken); err != nil {
		t.Fatal(err)
	}
	reject(ctx, b.ID, b.LeaseToken, time.Second, task.ErrLeaseLost)
}
