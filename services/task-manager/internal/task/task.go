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
	Running       Status = "running"
	Succeeded     Status = "succeeded"
	Failed        Status = "failed"
	RenderProject Type   = "render_project"
)

var (
	ErrInvalidWorkflow   = errors.New("workflow ID is required")
	ErrInvalidTransition = errors.New("invalid task state transition")
	ErrNotFound          = errors.New("task not found")
	ErrKeyConflict       = errors.New("idempotency key already used for a different request")
	ErrNoTasks           = errors.New("no task available")
	ErrFinalization      = errors.New("task finalization failed")
)

type Task struct {
	IdempotencyKey string
	ID             string
	WorkflowID     string
	Type           Type
	Status         Status
	CreatedAt      time.Time
}
