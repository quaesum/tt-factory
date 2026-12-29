// Package task defines video jobs independently of transport and storage.
package task

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"time"
)

type Status string
type Type string

const (
	MaxPageSize          = 100
	Queued        Status = "queued"
	Running       Status = "running"
	Cancelling    Status = "cancelling"
	Cancelled     Status = "cancelled"
	Succeeded     Status = "succeeded"
	Failed        Status = "failed"
	RenderProject Type   = "render_project"
)

var (
	ErrCancelRequested = errors.New("task cancellation requested")
	ErrAlreadyFinished = errors.New("completed or failed task cannot be cancelled")
	ErrInvalidRevision = errors.New("invalid project revision")
	ErrInvalidPage     = errors.New("invalid task page")
	// ErrInvalidWorkflow indicates an empty workflow ID.
	ErrInvalidWorkflow = errors.New("workflow ID is required")
	// ErrNotFound indicates that the requested task does not exist.
	ErrNotFound = errors.New("task not found")
	// ErrKeyConflict indicates reuse of a key for a different request.
	ErrKeyConflict = errors.New("idempotency key already used for a different request")
	// ErrNoTasks indicates that no tasks are currently available.
	ErrNoTasks = errors.New("no task available")
	// ErrFinalization indicates that the outcome could not be confirmed.
	ErrFinalization = errors.New("task finalization failed")
	// ErrLeaseDuration indicates a lease below PostgreSQL's time resolution.
	ErrLeaseDuration = errors.New("invalid lease duration")
	// ErrLeaseLost indicates that the caller no longer owns the lease.
	ErrLeaseLost = errors.New("task lease lost")
	// ErrRetryable indicates that task execution failed temporarily
	// and may be retried.
	ErrRetryable = errors.New("retryable task execution error")
	// ErrRetryDelay indicates a delay below PostgreSQL's time resolution.
	ErrRetryDelay = errors.New("invalid retry delay")
)

// ValidateLease checks the heartbeat against the duration actually stored by PostgreSQL.
func ValidateLease(lease, heartbeat time.Duration) error {
	lease = lease.Truncate(time.Microsecond)
	if lease < time.Microsecond {
		return ErrLeaseDuration
	}
	if heartbeat <= 0 || heartbeat >= lease {
		return errors.New("heartbeat interval must be positive and less than lease duration")
	}
	return nil
}

type Task struct {
	ProjectRevision string
	IdempotencyKey  string
	ID              string
	WorkflowID      string
	Type            Type
	Status          Status
	CreatedAt       time.Time
}

// Fingerprint binds an idempotency key to immutable execution inputs.
// The task ID remains the operation ID across all retries of this request.
func (t Task) Fingerprint() string {
	input, _ := json.Marshal([3]string{string(t.Type), t.WorkflowID, t.ProjectRevision})
	sum := sha256.Sum256(input)
	return hex.EncodeToString(sum[:])
}

// Event is one committed transition or durable execution checkpoint.
type Event struct {
	ID          int64
	At          time.Time
	Attempt     int32
	Previous    Status
	Status      Status
	Reason      string
	AvailableAt *time.Time
}

// ClaimedTask represents a task and its current execution lease.
type ClaimedTask struct {
	Task
	LeaseToken     string
	LeaseExpiresAt time.Time
	Attempts       int32
}

// RecoveryResult represents an output from task recovery.
type RecoveryResult struct {
	Requeued  int64
	Failed    int64
	Cancelled int64
	Succeeded int64
}
