package task

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"strings"
	"time"
	"unicode/utf8"
)

// Repository is the small storage contract needed by Service.
type Repository interface {
	Insert(ctx context.Context, job Task) (Task, error)
	ListPage(ctx context.Context, workflowID string, after *Task, limit int) ([]Task, error)
	Get(ctx context.Context, id string) (Task, error)
	CountByWorkflow(ctx context.Context, workflowID string) (int, error)
	Cancel(ctx context.Context, id string) (Task, error)
	History(ctx context.Context, id string, after int64, limit int) ([]Event, error)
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
	return s.CreateRevision(ctx, workflowID, key, "")
}

func (s *Service) CreateRevision(ctx context.Context, workflowID, key, revision string) (Task, error) {
	if len(revision) > 256 || !utf8.ValidString(revision) || strings.ContainsRune(revision, 0) || strings.TrimSpace(revision) != revision {
		return Task{}, ErrInvalidRevision
	}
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
		ProjectRevision: revision,
		IdempotencyKey:  key,
		ID:              hex.EncodeToString(id[:]),
		WorkflowID:      workflowID,
		Type:            RenderProject,
		Status:          Queued,
		CreatedAt:       time.Now().UTC().Truncate(time.Microsecond),
	}
	stored, err := s.repo.Insert(ctx, job)
	if err != nil {
		return Task{}, err
	}
	if stored.Fingerprint() != job.Fingerprint() {
		return Task{}, ErrKeyConflict
	}
	return stored, nil
}

func (s *Service) Cancel(ctx context.Context, id string) (Task, error) {
	return s.repo.Cancel(ctx, id)
}

func (s *Service) History(ctx context.Context, id string, after int64, size int) ([]Event, int64, error) {
	if after < 0 || size < 1 || size > MaxPageSize {
		return nil, 0, ErrInvalidPage
	}
	if _, err := s.repo.Get(ctx, id); err != nil {
		return nil, 0, err
	}
	events, err := s.repo.History(ctx, id, after, size+1)
	if err != nil {
		return nil, 0, err
	}
	if len(events) > size {
		return events[:size], events[size-1].ID, nil
	}
	return events, 0, nil
}

// ListPage returns a stable page ordered by creation time and ID, newest first.
func (s *Service) ListPage(ctx context.Context, workflowID, afterID string, size int) ([]Task, string, error) {
	if size < 1 || size > MaxPageSize {
		return nil, "", ErrInvalidPage
	}
	var after *Task
	if afterID != "" {
		cursor, err := s.repo.Get(ctx, afterID)
		if err != nil {
			return nil, "", err
		}
		if cursor.WorkflowID != workflowID {
			return nil, "", ErrInvalidPage
		}
		after = &cursor
	}
	jobs, err := s.repo.ListPage(ctx, workflowID, after, size+1)
	if err != nil {
		return nil, "", err
	}
	if len(jobs) > size {
		return jobs[:size], jobs[size-1].ID, nil
	}
	return jobs, "", nil
}

func (s *Service) Get(ctx context.Context, id string) (Task, error) {
	return s.repo.Get(ctx, id)
}

func (s *Service) CountByWorkflow(ctx context.Context, workflowID string) (int, error) {
	return s.repo.CountByWorkflow(ctx, workflowID)
}
