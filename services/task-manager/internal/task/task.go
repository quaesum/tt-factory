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
	//Workflow ID is required
	ErrInvalidWorkflow = errors.New("workflow ID is required")
	//Invalid task state transition
	ErrInvalidTransition = errors.New("invalid task state transition")
	//Task no found
	ErrNotFound = errors.New("task not found")
	//Idempotency key already used for a different request
	ErrKeyConflict = errors.New("idempotency key already used for a different request")
	//No task avalible
	ErrNoTasks = errors.New("no task available")
	//Task finalization failed
	ErrFinalization = errors.New("task finalization failed")
	//Invalid lease duration
	ErrLeaseDuration = errors.New("invalid lease duration")
	//Task lease lost
	ErrLeaseLost = errors.New("task lease lost")
)

type Task struct {
	IdempotencyKey string
	ID             string
	WorkflowID     string
	Type           Type
	Status         Status
	CreatedAt      time.Time
}

// ClaimedTask represents a task and its current execution lease.
type ClaimedTask struct {
	Task
	LeaseToken     string
	LeaseExpiresAt time.Time
}
