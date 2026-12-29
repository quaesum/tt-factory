//go:build integration

package postgres

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func TestConcurrentCreate(t *testing.T) {
	repo := newTestRepository(t)
	s := task.NewService(repo)
	project := "test-" + rand.Text()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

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
	if jobs, _, err := s.ListPage(ctx, project, "", task.MaxPageSize); err != nil || len(jobs) != 1 || jobs[0] != first {
		t.Fatalf("list: %+v, %v", jobs, err)
	}
}

func TestCountByWorkflow(t *testing.T) {
	repo := newTestRepository(t)
	s := task.NewService(repo)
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
			ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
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

func claimTask(repo *Repository, ctx context.Context) (task.Task, error) {
	job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	return job.Task, err
}

func TestClaimEmpty(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	got, err := claimTask(repo, ctx)
	if !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
		t.Fatalf("Claim() = %+v, %v; want empty task, ErrNoTasks", got, err)
	}
}

func TestClaim(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	want, err := task.NewService(repo).Create(ctx, "claim")
	if err != nil {
		t.Fatal(err)
	}
	if want.Status != task.Queued {
		t.Fatalf("initial status = %q, want %q", want.Status, task.Queued)
	}

	want.Status = task.Running
	if got, err := claimTask(repo, ctx); err != nil || got != want {
		t.Fatalf("Claim() = %+v, %v; want %+v, nil", got, err, want)
	}
	if stored, err := repo.Get(ctx, want.ID); err != nil || stored != want {
		t.Fatalf("Get() after claim = %+v, %v; want %+v, nil", stored, err, want)
	}
	if got, err := claimTask(repo, ctx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
		t.Fatalf("second Claim() = %+v, %v; want empty task, ErrNoTasks", got, err)
	}
}

func TestClaimCancelledContext(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	want, err := task.NewService(repo).Create(ctx, "cancelled-claim")
	if err != nil {
		t.Fatal(err)
	}
	cancelled, stop := context.WithCancel(ctx)
	stop()

	if got, err := claimTask(repo, cancelled); !errors.Is(err, context.Canceled) || got != (task.Task{}) {
		t.Fatalf("Claim() = %+v, %v; want empty task, context.Canceled", got, err)
	}
	if stored, err := repo.Get(ctx, want.ID); err != nil || stored != want {
		t.Fatalf("Get() after cancelled claim = %+v, %v; want %+v, nil", stored, err, want)
	}
}

func insertClaimTask(t *testing.T, ctx context.Context, repo *Repository, n int, createdAt time.Time, status task.Status) task.Task {
	t.Helper()
	id := fmt.Sprintf("%032x", n)
	job := task.Task{
		ID: id, WorkflowID: "workflow-" + id, IdempotencyKey: id,
		Type: task.RenderProject, Status: status, CreatedAt: createdAt,
	}
	if _, err := repo.Insert(ctx, job); err != nil {
		t.Fatal(err)
	}
	return job
}

func TestClaimOrder(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	// Insertion order, ID order and chronological order deliberately differ.
	now := time.Now().UTC().Truncate(time.Microsecond)
	last := insertClaimTask(t, ctx, repo, 2, now, task.Queued)
	second := insertClaimTask(t, ctx, repo, 1, now, task.Queued)
	first := insertClaimTask(t, ctx, repo, 3, now.Add(-time.Second), task.Queued)
	if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET available_at = now()`); err != nil {
		t.Fatal(err)
	}
	for i, want := range []task.Task{first, second, last} {
		want.Status = task.Running
		if got, err := claimTask(repo, ctx); err != nil || got != want {
			t.Fatalf("claim %d = %+v, %v; want %+v", i+1, got, err, want)
		}
	}
}

func TestClaimIgnoresNonQueued(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	statuses := []task.Status{task.Running, "cancelling", "cancelled", task.Failed, task.Succeeded}
	for i, status := range statuses {
		insertClaimTask(t, ctx, repo, i+1, time.Unix(0, 0).UTC(), status)
	}
	if got, err := claimTask(repo, ctx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
		t.Fatalf("Claim() = %+v, %v; want empty task, ErrNoTasks", got, err)
	}
}

func TestClaimConcurrent(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	const jobs, attempts = 8, 16
	pending := make(map[string]task.Task, jobs)
	s := task.NewService(repo)
	for range jobs {
		job, err := s.Create(ctx, "concurrent-claim")
		if err != nil {
			t.Fatal(err)
		}
		job.Status = task.Running
		pending[job.ID] = job
	}

	type result struct {
		job task.Task
		err error
	}
	start := make(chan struct{})
	results := make(chan result, attempts)
	for range attempts {
		go func() {
			<-start
			job, err := claimTask(repo, ctx)
			results <- result{job, err}
		}()
	}
	close(start)

	empty := 0
	for range attempts {
		r := <-results
		if errors.Is(r.err, task.ErrNoTasks) && r.job == (task.Task{}) {
			empty++
			continue
		}
		want, ok := pending[r.job.ID]
		if r.err != nil || !ok || r.job != want {
			t.Errorf("unexpected or duplicate claim: %+v, %v", r.job, r.err)
			continue
		}
		delete(pending, r.job.ID)
	}
	if len(pending) != 0 || empty != attempts-jobs {
		t.Fatalf("unclaimed = %d, empty results = %d; want 0, %d", len(pending), empty, attempts-jobs)
	}
}

func TestClaimWithLeaseInvalidDuration(t *testing.T) {
	// Validation must happen before any attempt to access the pool.
	repo := &Repository{}
	for _, d := range []time.Duration{-time.Second, 0, time.Microsecond - 1} {
		got, err := repo.ClaimWithLease(t.Context(), d, 5)
		if !errors.Is(err, task.ErrLeaseDuration) || got != (task.ClaimedTask{}) {
			t.Errorf("ClaimWithLease(%v) = %+v, %v; want empty task, ErrLeaseDuration", d, got, err)
		}
	}
}

func TestClaimWithLease(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	dbTime := func() time.Time {
		t.Helper()
		var now time.Time
		if err := repo.pool.QueryRow(ctx, "SELECT clock_timestamp()").Scan(&now); err != nil {
			t.Fatal(err)
		}
		return now
	}

	want := insertClaimTask(t, ctx, repo, 1, time.Now().UTC().Truncate(time.Microsecond), task.Queued)
	want.Status = task.Running
	const duration = 30*time.Second + 456*time.Millisecond + 123*time.Microsecond
	before := dbTime()
	got, err := repo.ClaimWithLease(ctx, duration, 5)
	if err != nil {
		t.Fatal(err)
	}
	after := dbTime()
	if got.Task != want || got.LeaseToken == "" || got.LeaseExpiresAt.Location() != time.UTC {
		t.Fatalf("unexpected claim: %+v; want task %+v with a token and UTC expiry", got, want)
	}
	if got.LeaseExpiresAt.Before(before.Add(duration)) || got.LeaseExpiresAt.After(after.Add(duration)) {
		t.Fatalf("expiry %v outside [%v, %v]", got.LeaseExpiresAt, before.Add(duration), after.Add(duration))
	}
	var status task.Status
	var token string
	var expires time.Time
	err = repo.pool.QueryRow(ctx, `
		SELECT status, lease_token::text, lease_expires_at FROM tasks WHERE id = $1`,
		want.ID).Scan(&status, &token, &expires)
	if err != nil {
		t.Fatal(err)
	}
	if status != task.Running || token != got.LeaseToken || !expires.Equal(got.LeaseExpiresAt) {
		t.Fatalf("stored lease = %s, %s, %v; claim = %+v", status, token, expires, got)
	}
	next, err := repo.ClaimWithLease(ctx, duration, 5)
	if !errors.Is(err, task.ErrNoTasks) || next != (task.ClaimedTask{}) {
		t.Fatalf("second claim = %+v, %v; want empty task, ErrNoTasks", next, err)
	}
}

func TestClaimWithLeaseConcurrent(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	const jobs, attempts = 8, 16
	pending := make(map[string]bool)
	for i := range jobs {
		job := insertClaimTask(t, ctx, repo, i+1, time.Unix(0, 0).UTC(), task.Queued)
		pending[job.ID] = true
	}
	type result struct {
		job task.ClaimedTask
		err error
	}
	start := make(chan struct{})
	results := make(chan result, attempts)
	for range attempts {
		go func() {
			<-start
			job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
			results <- result{job, err}
		}()
	}
	close(start)

	tokens := make(map[string]bool)
	empty := 0
	for range attempts {
		r := <-results
		if errors.Is(r.err, task.ErrNoTasks) && r.job == (task.ClaimedTask{}) {
			empty++
			continue
		}
		if r.err != nil || !pending[r.job.ID] || r.job.Status != task.Running ||
			r.job.LeaseToken == "" || tokens[r.job.LeaseToken] {
			t.Errorf("unexpected or duplicate lease: %+v, %v", r.job, r.err)
			continue
		}
		delete(pending, r.job.ID)
		tokens[r.job.LeaseToken] = true
	}
	if len(pending) != 0 || empty != attempts-jobs {
		t.Fatalf("unclaimed = %d, empty results = %d; want 0, %d", len(pending), empty, attempts-jobs)
	}
}

func TestRenewLeaseInvalidDuration(t *testing.T) {
	repo := &Repository{}
	for _, d := range []time.Duration{-time.Second, 0, time.Microsecond - 1} {
		if err := repo.RenewLease(t.Context(), "", "", d); !errors.Is(err, task.ErrLeaseDuration) {
			t.Errorf("RenewLease(%v) = %v, want ErrLeaseDuration", d, err)
		}
	}
}

func TestRenewLease(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	insertClaimTask(t, ctx, repo, 1, time.Now(), task.Queued)
	job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}

	read := func() task.ClaimedTask {
		t.Helper()
		got, err := scanClaimed(repo.pool.QueryRow(ctx, `SELECT `+claimedColumns+` FROM tasks WHERE id = $1`, job.ID))
		if err != nil {
			t.Fatal(err)
		}
		return got
	}

	const duration = 2*time.Minute + 123*time.Millisecond
	var before, after time.Time
	if err := repo.pool.QueryRow(ctx, "SELECT clock_timestamp()").Scan(&before); err != nil {
		t.Fatal(err)
	}
	if err := repo.RenewLease(ctx, job.ID, job.LeaseToken, duration); err != nil {
		t.Fatal(err)
	}
	if err := repo.pool.QueryRow(ctx, "SELECT clock_timestamp()").Scan(&after); err != nil {
		t.Fatal(err)
	}
	got := read()
	if got.Task != job.Task || got.LeaseToken != job.LeaseToken {
		t.Fatalf("renewal changed task or token: before %+v, after %+v", job, got)
	}
	if got.LeaseExpiresAt.Before(before.Add(duration)) || got.LeaseExpiresAt.After(after.Add(duration)) {
		t.Fatalf("expiry %v outside [%v, %v]", got.LeaseExpiresAt, before.Add(duration), after.Add(duration))
	}

	const other = "00000000-0000-0000-0000-000000000000"
	cancelled, stop := context.WithCancel(ctx)
	stop()
	for _, tt := range []struct {
		name, id, token string
		ctx             context.Context
		setup           string
		want            error
	}{
		{"wrong token", job.ID, other, ctx, "", task.ErrLeaseLost},
		{"missing task", other, job.LeaseToken, ctx, "", task.ErrLeaseLost},
		{"cancelled", job.ID, job.LeaseToken, cancelled, "", context.Canceled},
		{"completed", job.ID, job.LeaseToken, ctx, `UPDATE tasks SET status = 'succeeded'`, task.ErrLeaseLost},
		{"expired", job.ID, job.LeaseToken, ctx, `UPDATE tasks SET status = 'running', lease_expires_at = now() - interval '1 second'`, task.ErrLeaseLost},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if tt.setup != "" {
				if _, err := repo.pool.Exec(ctx, tt.setup); err != nil {
					t.Fatal(err)
				}
			}
			before := read()
			if err := repo.RenewLease(tt.ctx, tt.id, tt.token, duration); !errors.Is(err, tt.want) {
				t.Errorf("RenewLease() = %v, want %v", err, tt.want)
			}
			if after := read(); after != before {
				t.Errorf("rejected renewal changed task: before %+v, after %+v", before, after)
			}
		})
	}
}

func TestRenewLeaseDatabaseError(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	insertClaimTask(t, ctx, repo, 1, time.Now(), task.Queued)
	job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	// NOT VALID skips existing rows but still checks every new update.
	if _, err := repo.pool.Exec(ctx, `ALTER TABLE tasks ADD CONSTRAINT reject_renewal CHECK (false) NOT VALID`); err != nil {
		t.Fatal(err)
	}
	err = repo.RenewLease(ctx, job.ID, job.LeaseToken, time.Minute)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "23514" || pgErr.ConstraintName != "reject_renewal" {
		t.Fatalf("RenewLease() = %v, want reject_renewal constraint violation", err)
	}
}

func TestClaimSkipLocked(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	now := time.Now().UTC().Truncate(time.Microsecond)
	first := insertClaimTask(t, ctx, repo, 1, now, task.Queued)
	second := insertClaimTask(t, ctx, repo, 2, now.Add(time.Second), task.Queued)
	tx, err := repo.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := tx.Rollback(ctx); err != nil && !errors.Is(err, pgx.ErrTxClosed) {
			t.Error(err)
		}
	}()
	var locked bool
	if err := tx.QueryRow(ctx, "SELECT true FROM tasks WHERE id = $1 FOR UPDATE", first.ID).Scan(&locked); err != nil {
		t.Fatal(err)
	}

	// Claim uses another connection while the transaction holds the oldest row.
	claimCtx, stop := context.WithTimeout(ctx, 2*time.Second)
	defer stop()
	second.Status = task.Running
	if got, err := claimTask(repo, claimCtx); err != nil || got != second {
		t.Fatalf("claim with oldest locked = %+v, %v; want %+v", got, err, second)
	}
	if got, err := claimTask(repo, claimCtx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
		t.Fatalf("claim with all candidates locked = %+v, %v; want empty task, ErrNoTasks", got, err)
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	first.Status = task.Running
	if got, err := claimTask(repo, ctx); err != nil || got != first {
		t.Fatalf("claim after rollback = %+v, %v; want %+v", got, err, first)
	}
}

func TestClaimDatabaseError(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	want, err := task.NewService(repo).Create(ctx, "claim-error")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := repo.pool.Exec(ctx, `ALTER TABLE tasks ADD CONSTRAINT reject_running CHECK (status <> 'running')`); err != nil {
		t.Fatal(err)
	}
	_, err = claimTask(repo, ctx)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.ConstraintName != "reject_running" {
		t.Fatalf("Claim() error = %v; want reject_running constraint violation", err)
	}
	if stored, err := repo.Get(ctx, want.ID); err != nil || stored != want {
		t.Fatalf("Get() after failed claim = %+v, %v; want %+v", stored, err, want)
	}
}

func TestComplete(t *testing.T) {
	testFinish(t, (*Repository).CompleteWithLease, task.Succeeded)
}

func TestFail(t *testing.T) {
	testFinish(t, (*Repository).FailWithLease, task.Failed)
}

func testFinish(t *testing.T, finish func(*Repository, context.Context, string, string) error, status task.Status) {
	t.Helper()
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	want, err := task.NewService(repo).Create(ctx, "finish")
	if err != nil {
		t.Fatal(err)
	}
	got, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil || got.ID != want.ID || got.Status != task.Running {
		t.Fatalf("Claim() = %+v, %v; want running task %s", got, err, want.ID)
	}
	other := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Running)
	if err := finish(repo, ctx, want.ID, got.LeaseToken); err != nil {
		t.Fatal(err)
	}
	want.Status = status
	for _, job := range []task.Task{want, other} {
		if got, err := repo.Get(ctx, job.ID); err != nil || got != job {
			t.Fatalf("Get(%s) = %+v, %v; want %+v", job.ID, got, err, job)
		}
	}
}

func TestInvalidTransition(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	const token = "00000000-0000-0000-0000-000000000001"
	for opIndex, op := range []struct {
		name   string
		finish func(context.Context, string, string) error
	}{
		{"Complete", repo.CompleteWithLease},
		{"Fail", repo.FailWithLease},
	} {
		t.Run(op.name, func(t *testing.T) {
			t.Run("missing", func(t *testing.T) {
				if err := op.finish(ctx, "00000000000000000000000000000000", token); !errors.Is(err, task.ErrLeaseLost) {
					t.Fatalf("got %v, want ErrLeaseLost", err)
				}
			})
			statuses := []task.Status{task.Queued, task.Succeeded, task.Failed, "cancelling", "cancelled"}
			for i, status := range statuses {
				t.Run(string(status), func(t *testing.T) {
					id := opIndex*len(statuses) + i + 1
					want := insertClaimTask(t, ctx, repo, id, time.Unix(0, 0).UTC(), status)
					if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET lease_token=$1, lease_expires_at=now()+interval '1 minute' WHERE id=$2`, token, want.ID); err != nil {
						t.Fatal(err)
					}
					wantErr := task.ErrLeaseLost
					if status == task.Cancelling {
						wantErr = task.ErrCancelRequested
					}
					if err := op.finish(ctx, want.ID, token); !errors.Is(err, wantErr) {
						t.Fatalf("got %v, want %v", err, wantErr)
					}
					if got, err := repo.Get(ctx, want.ID); err != nil || got != want {
						t.Fatalf("Get() = %+v, %v; want unchanged %+v", got, err, want)
					}
				})
			}
		})
	}
}

func TestFinishCancelledContext(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Running)
	cancelled, stop := context.WithCancel(ctx)
	stop()

	if err := repo.CompleteWithLease(cancelled, want.ID, want.ID); !errors.Is(err, context.Canceled) {
		t.Errorf("Complete() = %v, want context.Canceled", err)
	}
	if err := repo.FailWithLease(cancelled, want.ID, want.ID); !errors.Is(err, context.Canceled) {
		t.Errorf("Fail() = %v, want context.Canceled", err)
	}
	if got, err := repo.Get(ctx, want.ID); err != nil || got != want {
		t.Fatalf("Get() = %+v, %v; want unchanged %+v", got, err, want)
	}
}

func assertLeaseFinalized(t *testing.T, ctx context.Context, repo *Repository, want task.Task) {
	t.Helper()
	if got, err := repo.Get(ctx, want.ID); err != nil || got != want {
		t.Fatalf("Get() = %+v, %v; want %+v", got, err, want)
	}
	var cleared bool
	err := repo.pool.QueryRow(ctx, `
		SELECT lease_token IS NULL AND lease_expires_at IS NULL FROM tasks WHERE id = $1`,
		want.ID).Scan(&cleared)
	if err != nil || !cleared {
		t.Fatalf("lease cleared = %v, error = %v", cleared, err)
	}
}

func TestFinishWithLease(t *testing.T) {
	for _, tt := range []struct {
		name   string
		finish func(*Repository, context.Context, string, string) error
		status task.Status
	}{
		{"CompleteWithLease", (*Repository).CompleteWithLease, task.Succeeded},
		{"FailWithLease", (*Repository).FailWithLease, task.Failed},
	} {
		t.Run(tt.name, func(t *testing.T) {
			repo := newTestRepository(t)
			ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
			defer cancel()
			want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
			job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
			if err != nil {
				t.Fatal(err)
			}
			const other = "00000000-0000-0000-0000-000000000000"
			cancelled, stop := context.WithCancel(ctx)
			stop()
			for _, invalid := range []struct {
				ctx       context.Context
				id, token string
				want      error
			}{
				{ctx, job.ID, other, task.ErrLeaseLost},
				{ctx, other, job.LeaseToken, task.ErrLeaseLost},
				{cancelled, job.ID, job.LeaseToken, context.Canceled},
			} {
				if err := tt.finish(repo, invalid.ctx, invalid.id, invalid.token); !errors.Is(err, invalid.want) {
					t.Fatalf("finish(%s) = %v, want %v", invalid.id, err, invalid.want)
				}
			}
			if err := tt.finish(repo, ctx, job.ID, job.LeaseToken); err != nil {
				t.Fatal(err)
			}
			if err := tt.finish(repo, ctx, job.ID, job.LeaseToken); !errors.Is(err, task.ErrLeaseLost) {
				t.Fatalf("repeated finish = %v, want ErrLeaseLost", err)
			}
			want.Status = tt.status
			assertLeaseFinalized(t, ctx, repo, want)
		})
	}
}

func TestFinishWithExpiredLease(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
	job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	job.LeaseExpiresAt = time.Unix(1, 0).UTC()
	if _, err := repo.pool.Exec(ctx, `UPDATE tasks SET lease_expires_at = $1 WHERE id = $2`,
		job.LeaseExpiresAt, job.ID); err != nil {
		t.Fatal(err)
	}
	for _, finish := range []func(context.Context, string, string) error{repo.CompleteWithLease, repo.FailWithLease} {
		if err := finish(ctx, job.ID, job.LeaseToken); !errors.Is(err, task.ErrLeaseLost) {
			t.Fatalf("expired lease: got %v, want ErrLeaseLost", err)
		}
	}
	got, err := scanClaimed(repo.pool.QueryRow(ctx, `SELECT `+claimedColumns+` FROM tasks WHERE id = $1`, job.ID))
	if err != nil || got != job {
		t.Fatalf("expected unchanged expired lease, got %+v, %v", got, err)
	}
}

func TestConcurrentFinishWithLease(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
	job, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	type result struct {
		status task.Status
		err    error
	}
	start := make(chan struct{})
	results := make(chan result, 2)
	go func() {
		<-start
		results <- result{task.Succeeded, repo.CompleteWithLease(ctx, job.ID, job.LeaseToken)}
	}()
	go func() {
		<-start
		results <- result{task.Failed, repo.FailWithLease(ctx, job.ID, job.LeaseToken)}
	}()
	close(start)
	winner, loser := <-results, <-results
	if winner.err != nil {
		winner, loser = loser, winner
	}
	if winner.err != nil || !errors.Is(loser.err, task.ErrLeaseLost) {
		t.Fatalf("expected one success and one ErrLeaseLost, got %v and %v", winner.err, loser.err)
	}
	want.Status = winner.status
	assertLeaseFinalized(t, ctx, repo, want)
}

func TestRecoverExpired(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	var expired []task.Task
	for i, status := range []task.Status{task.Running, task.Running, task.Running, task.Running,
		task.Queued, task.Succeeded, task.Failed, "cancelling", "cancelled"} {
		job := insertClaimTask(t, ctx, repo, i+1, time.Unix(0, 0).UTC(), status)
		seconds := -60
		switch i {
		case 0, 1:
			job.Status = task.Queued
			expired = append(expired, job)
		case 2:
			seconds = 60
		case 3:
			continue // Legacy running task without a lease.
		case 7:
			seconds = 60 // An active cancellation still belongs to the worker.
		}
		// Expired timestamps on non-running rows exercise the status predicate.
		if _, err := repo.pool.Exec(ctx, `
			UPDATE tasks SET lease_token = gen_random_uuid(),
				lease_expires_at = now() + $1 * INTERVAL '1 second'
			WHERE id = $2`, seconds, job.ID); err != nil {
			t.Fatal(err)
		}
	}
	unchangedRows := func() string {
		t.Helper()
		var rows string
		err := repo.pool.QueryRow(ctx, `
			SELECT json_agg(t ORDER BY id)::text FROM tasks t WHERE id NOT IN ($1, $2)`,
			expired[0].ID, expired[1].ID).Scan(&rows)
		if err != nil {
			t.Fatal(err)
		}
		return rows
	}
	before := unchangedRows()
	cancelled, stop := context.WithCancel(ctx)
	stop()
	if n, err := repo.RecoverExpired(cancelled, 5); n != (task.RecoveryResult{}) || !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled RecoverExpired() = %+v, %v", n, err)
	}
	for _, want := range []int64{2, 0} {
		if n, err := repo.RecoverExpired(ctx, 5); err != nil || n != (task.RecoveryResult{Requeued: want}) {
			t.Fatalf("RecoverExpired() = %+v, %v; want %d, nil", n, err, want)
		}
		for _, job := range expired {
			assertLeaseFinalized(t, ctx, repo, job)
		}
		if unchangedRows() != before {
			t.Fatal("recovery modified unrelated tasks")
		}
	}
}

func TestLeaseReclaimRejectsPreviousOwner(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Queued)
	a, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := repo.pool.Exec(ctx, `
		UPDATE tasks SET lease_expires_at = now() - INTERVAL '1 second' WHERE id = $1`, a.ID); err != nil {
		t.Fatal(err)
	}
	if n, err := repo.RecoverExpired(ctx, 5); err != nil || n != (task.RecoveryResult{Requeued: 1}) {
		t.Fatalf("RecoverExpired() = %+v, %v; want 1, nil", n, err)
	}
	b, err := repo.ClaimWithLease(ctx, time.Minute, 5)
	if err != nil {
		t.Fatal(err)
	}
	if b.Task != a.Task || b.Status != task.Running || b.LeaseToken == "" || b.LeaseToken == a.LeaseToken {
		t.Fatal("expected the same running task with a new lease token")
	}
	checkRejected := func(operation string, err error) {
		t.Helper()
		if !errors.Is(err, task.ErrLeaseLost) {
			t.Fatalf("%s with stale token = %v, want ErrLeaseLost", operation, err)
		}
		got, err := scanClaimed(repo.pool.QueryRow(ctx, `SELECT `+claimedColumns+` FROM tasks WHERE id = $1`, b.ID))
		if err != nil || got != b {
			t.Fatalf("%s changed the new owner's lease or task: %+v, %v", operation, got, err)
		}
	}
	checkRejected("RenewLease", repo.RenewLease(ctx, a.ID, a.LeaseToken, 2*time.Minute))
	checkRejected("CompleteWithLease", repo.CompleteWithLease(ctx, a.ID, a.LeaseToken))
	checkRejected("FailWithLease", repo.FailWithLease(ctx, a.ID, a.LeaseToken))
	if err := repo.CompleteWithLease(ctx, b.ID, b.LeaseToken); err != nil {
		t.Fatal(err)
	}
	want.Status = task.Succeeded
	assertLeaseFinalized(t, ctx, repo, want)
}
