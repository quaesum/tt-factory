package task

import (
	"context"
	"sort"
	"sync"
	"time"
)

type MemoryRepository struct {
	mu     sync.Mutex
	jobs   map[string]Task
	events map[string][]Event
}

func NewMemoryRepository() *MemoryRepository {
	return &MemoryRepository{jobs: make(map[string]Task), events: make(map[string][]Event)}
}

func (m *MemoryRepository) Insert(ctx context.Context, job Task) (Task, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return Task{}, err
	}
	for _, existing := range m.jobs {
		if existing.IdempotencyKey == job.IdempotencyKey {
			return existing, nil
		}
	}
	m.jobs[job.ID] = job
	m.events[job.ID] = []Event{{ID: 1, At: job.CreatedAt, Status: job.Status, Reason: "created"}}
	return job, nil
}

func (m *MemoryRepository) Cancel(ctx context.Context, id string) (Task, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return Task{}, err
	}
	job, ok := m.jobs[id]
	if !ok {
		return Task{}, ErrNotFound
	}
	e := Event{ID: int64(len(m.events[id])) + 1, At: time.Now().UTC(), Previous: job.Status}
	switch job.Status {
	case Queued:
		job.Status, e.Reason = Cancelled, "cancelled_before_claim"
	case Running:
		job.Status, e.Reason = Cancelling, "cancel_requested"
	case Cancelling, Cancelled:
		return job, nil
	default:
		return Task{}, ErrAlreadyFinished
	}
	e.Status = job.Status
	m.events[id] = append(m.events[id], e)
	m.jobs[id] = job
	return job, nil
}

func (m *MemoryRepository) History(ctx context.Context, id string, after int64, limit int) ([]Event, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var out []Event
	for _, e := range m.events[id] {
		if e.ID > after {
			out = append(out, e)
			if len(out) == limit {
				break
			}
		}
	}
	return out, nil
}

func (m *MemoryRepository) ListPage(ctx context.Context, workflowID string, after *Task, limit int) ([]Task, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var jobs []Task
	for _, job := range m.jobs {
		if after != nil && (job.CreatedAt.After(after.CreatedAt) ||
			(job.CreatedAt.Equal(after.CreatedAt) && job.ID >= after.ID)) {
			continue
		}
		if job.WorkflowID == workflowID {
			jobs = append(jobs, job)
		}
	}
	sort.Slice(jobs, func(i, j int) bool {
		if jobs[i].CreatedAt.Equal(jobs[j].CreatedAt) {
			return jobs[i].ID > jobs[j].ID
		}
		return jobs[i].CreatedAt.After(jobs[j].CreatedAt)
	})
	if limit > 0 && len(jobs) > limit {
		jobs = jobs[:limit]
	}
	return jobs, nil
}

func (m *MemoryRepository) Get(ctx context.Context, id string) (Task, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return Task{}, err
	}
	job, ok := m.jobs[id]
	if !ok {
		return Task{}, ErrNotFound
	}
	return job, nil
}

func (m *MemoryRepository) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	var count int
	for _, job := range m.jobs {
		if job.WorkflowID == workflowID {
			count++
		}
	}
	return count, nil
}
