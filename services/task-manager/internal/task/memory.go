package task

import (
	"context"
	"sync"
)

type MemoryRepository struct {
	mu   sync.Mutex
	jobs map[string]Task
}

func NewMemoryRepository() *MemoryRepository {
	return &MemoryRepository{jobs: make(map[string]Task)}
}

func (m *MemoryRepository) Insert(ctx context.Context, job Task) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if err := ctx.Err(); err != nil {
		return err
	}
	m.jobs[job.ID] = job
	return nil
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
