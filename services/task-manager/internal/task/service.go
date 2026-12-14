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
	Insert(ctx context.Context, job Task) (Task, error)
	ListByWorkflow(ctx context.Context, workflowID string) ([]Task, error)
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
	return s.CreateWithKey(ctx, workflowID, "")
}

// CreateWithKey treats an empty key as an independent run.
func (s *Service) CreateWithKey(ctx context.Context, workflowID, key string) (Task, error) {
	workflowID = strings.TrimSpace(workflowID)
	if workflowID == "" {
		return Task{}, ErrInvalidWorkflow
	}
	var id [16]byte
	rand.Read(id[:])
	id[6] = id[6]&0x0f | 0x40
	id[8] = id[8]&0x3f | 0x80
	if key == "" {
		key = hex.EncodeToString(id[:])
	}
	job := Task{
		IdempotencyKey: key,
		ID:             hex.EncodeToString(id[:]),
		WorkflowID:     workflowID,
		Type:           RenderProject,
		Status:         Queued,
		CreatedAt:      time.Now().UTC().Truncate(time.Microsecond),
	}
	stored, err := s.repo.Insert(ctx, job)
	if err != nil {
		return Task{}, err
	}
	if stored.WorkflowID != job.WorkflowID || stored.Type != job.Type {
		return Task{}, ErrKeyConflict
	}
	return stored, nil
}

func (s *Service) ListByWorkflow(ctx context.Context, workflowID string) ([]Task, error) {
	return s.repo.ListByWorkflow(ctx, workflowID)
}

func (s *Service) Get(ctx context.Context, id string) (Task, error) {
	return s.repo.Get(ctx, id)
}

func (s *Service) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	return s.repo.CountByWorkflow(ctx, workflowID)
}
