package task

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"strings"
	"time"
)

// Repository is the small storage contract needed by Service.
type Repository interface {
	Insert(ctx context.Context, task Task) error
	Get(ctx context.Context, id string) (Task, error)
	CountByWorkflow(ctx context.Context, workflowID string) (int, error)
}

type Service struct {
	repo Repository
}

func NewService(repo Repository) *Service {
	return &Service{repo: repo}
}

func (s *Service) Create(ctx context.Context, workflowID string) (Task, error) {
	workflowID = strings.TrimSpace(workflowID)
	if workflowID == "" {
		return Task{}, ErrInvalidWorkflow
	}
	var id [16]byte
	rand.Read(id[:])
	job := Task{
		ID:         hex.EncodeToString(id[:]),
		WorkflowID: workflowID,
		Type:       RenderProject,
		Status:     Queued,
		CreatedAt:  time.Now().UTC(),
	}
	if err := s.repo.Insert(ctx, job); err != nil {
		return Task{}, err
	}
	return job, nil
}

func (s *Service) Get(ctx context.Context, id string) (Task, error) {
	return s.repo.Get(ctx, id)
}

func (s *Service) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	return s.repo.CountByWorkflow(ctx, workflowID)
}
