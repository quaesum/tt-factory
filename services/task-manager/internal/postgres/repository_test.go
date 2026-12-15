//go:build integration

package postgres

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"testing"
	"time"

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
	if jobs, err := s.ListByWorkflow(ctx, project); err != nil || len(jobs) != 1 || jobs[0] != first {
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

func TestClaimEmpty(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	got, err := repo.Claim(ctx)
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
	if got, err := repo.Claim(ctx); err != nil || got != want {
		t.Fatalf("Claim() = %+v, %v; want %+v, nil", got, err, want)
	}
	if stored, err := repo.Get(ctx, want.ID); err != nil || stored != want {
		t.Fatalf("Get() after claim = %+v, %v; want %+v, nil", stored, err, want)
	}
	if got, err := repo.Claim(ctx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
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

	if got, err := repo.Claim(cancelled); !errors.Is(err, context.Canceled) || got != (task.Task{}) {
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
	for i, want := range []task.Task{first, second, last} {
		want.Status = task.Running
		if got, err := repo.Claim(ctx); err != nil || got != want {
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
	if got, err := repo.Claim(ctx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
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
			job, err := repo.Claim(ctx)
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
	defer tx.Rollback(ctx)
	var locked bool
	if err := tx.QueryRow(ctx, "SELECT true FROM tasks WHERE id = $1 FOR UPDATE", first.ID).Scan(&locked); err != nil {
		t.Fatal(err)
	}

	// Claim uses another connection while the transaction holds the oldest row.
	claimCtx, stop := context.WithTimeout(ctx, 2*time.Second)
	defer stop()
	second.Status = task.Running
	if got, err := repo.Claim(claimCtx); err != nil || got != second {
		t.Fatalf("claim with oldest locked = %+v, %v; want %+v", got, err, second)
	}
	if got, err := repo.Claim(claimCtx); !errors.Is(err, task.ErrNoTasks) || got != (task.Task{}) {
		t.Fatalf("claim with all candidates locked = %+v, %v; want empty task, ErrNoTasks", got, err)
	}
	if err := tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	first.Status = task.Running
	if got, err := repo.Claim(ctx); err != nil || got != first {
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
	_, err = repo.Claim(ctx)
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.ConstraintName != "reject_running" {
		t.Fatalf("Claim() error = %v; want reject_running constraint violation", err)
	}
	if stored, err := repo.Get(ctx, want.ID); err != nil || stored != want {
		t.Fatalf("Get() after failed claim = %+v, %v; want %+v", stored, err, want)
	}
}

func TestComplete(t *testing.T) {
	testFinish(t, (*Repository).Complete, task.Succeeded)
}

func TestFail(t *testing.T) {
	testFinish(t, (*Repository).Fail, task.Failed)
}

func testFinish(t *testing.T, finish func(*Repository, context.Context, string) error, status task.Status) {
	t.Helper()
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	want, err := task.NewService(repo).Create(ctx, "finish")
	if err != nil {
		t.Fatal(err)
	}
	if got, err := repo.Claim(ctx); err != nil || got.ID != want.ID || got.Status != task.Running {
		t.Fatalf("Claim() = %+v, %v; want running task %s", got, err, want.ID)
	}
	other := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Running)
	if err := finish(repo, ctx, want.ID); err != nil {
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

	for opIndex, op := range []struct {
		name   string
		finish func(context.Context, string) error
	}{
		{"Complete", repo.Complete},
		{"Fail", repo.Fail},
	} {
		t.Run(op.name, func(t *testing.T) {
			t.Run("missing", func(t *testing.T) {
				if err := op.finish(ctx, "00000000000000000000000000000000"); !errors.Is(err, task.ErrInvalidTransition) {
					t.Fatalf("got %v, want ErrInvalidTransition", err)
				}
			})
			statuses := []task.Status{task.Queued, task.Succeeded, task.Failed, "cancelling", "cancelled"}
			for i, status := range statuses {
				t.Run(string(status), func(t *testing.T) {
					id := opIndex*len(statuses) + i + 1
					want := insertClaimTask(t, ctx, repo, id, time.Unix(0, 0).UTC(), status)
					if err := op.finish(ctx, want.ID); !errors.Is(err, task.ErrInvalidTransition) {
						t.Fatalf("got %v, want ErrInvalidTransition", err)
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

	if err := repo.Complete(cancelled, want.ID); !errors.Is(err, context.Canceled) {
		t.Errorf("Complete() = %v, want context.Canceled", err)
	}
	if err := repo.Fail(cancelled, want.ID); !errors.Is(err, context.Canceled) {
		t.Errorf("Fail() = %v, want context.Canceled", err)
	}
	if got, err := repo.Get(ctx, want.ID); err != nil || got != want {
		t.Fatalf("Get() = %+v, %v; want unchanged %+v", got, err, want)
	}
}

func TestConcurrentFinish(t *testing.T) {
	repo := newTestRepository(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	want := insertClaimTask(t, ctx, repo, 1, time.Unix(0, 0).UTC(), task.Running)

	type result struct {
		status task.Status
		err    error
	}
	start := make(chan struct{})
	results := make(chan result, 2)
	go func() {
		<-start
		results <- result{task.Succeeded, repo.Complete(ctx, want.ID)}
	}()
	go func() {
		<-start
		results <- result{task.Failed, repo.Fail(ctx, want.ID)}
	}()
	close(start)

	winner, loser := <-results, <-results
	if winner.err != nil {
		winner, loser = loser, winner
	}
	if winner.err != nil || !errors.Is(loser.err, task.ErrInvalidTransition) {
		t.Fatalf("expected one success and one ErrInvalidTransition, got %v and %v", winner.err, loser.err)
	}
	want.Status = winner.status
	if got, err := repo.Get(ctx, want.ID); err != nil || got != want {
		t.Fatalf("Get() = %+v, %v; want winning result %+v", got, err, want)
	}
}
