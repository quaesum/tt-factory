package task

import (
	"context"
	"sort"
	"sync"
)

type MemoryRepository struct {
	mu   sync.Mutex
	jobs map[string]Task
}

func NewMemoryRepository() *MemoryRepository {
	return &MemoryRepository{jobs: make(map[string]Task)}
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
	return job, nil
}

func (m *MemoryRepository) ListByWorkflow(ctx context.Context, workflowID string) ([]Task, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var jobs []Task
	for _, job := range m.jobs {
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
