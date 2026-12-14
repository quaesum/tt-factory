// Package task defines video jobs independently of transport and storage.
package task

import (
	"errors"
	"time"
)

type Status string
type Type string

const (
	Queued        Status = "queued"
	RenderProject Type   = "render_project"
)

var (
	ErrInvalidWorkflow = errors.New("workflow ID is required")
	ErrNotFound        = errors.New("task not found")
	ErrKeyConflict     = errors.New("idempotency key already used for a different request")
)

type Task struct {
	IdempotencyKey string
	ID             string
	WorkflowID     string
	Type           Type
	Status         Status
	CreatedAt      time.Time
}
