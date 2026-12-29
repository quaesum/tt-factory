package executor

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

// Artifact stores immutable results in a private, shared directory. Only a
// succeeded task may expose a cached result to a consumer. The renderer must
// read the requested revision and write exclusively to the supplied writer.
type Artifact struct {
	dir      string
	revision func(context.Context, string) (string, error)
	render   func(context.Context, task.Task, io.Writer) error
}

func NewArtifact(dir string, revision func(context.Context, string) (string, error),
	render func(context.Context, task.Task, io.Writer) error) (*Artifact, error) {
	if dir == "" || revision == nil || render == nil {
		return nil, errors.New("artifact directory, revision lookup and renderer are required")
	}
	info, err := os.Stat(dir)
	if err != nil {
		return nil, err
	}
	if !info.IsDir() {
		return nil, errors.New("artifact storage must be a directory")
	}
	return &Artifact{dir: dir, revision: revision, render: render}, nil
}

func (a *Artifact) path(job task.Task) string {
	// Never use client-supplied workflow IDs, keys or revisions as path segments.
	key := sha256.Sum256([]byte(job.ID + ":" + job.Fingerprint()))
	return filepath.Join(a.dir, fmt.Sprintf("%x.result", key))
}

func (a *Artifact) check(ctx context.Context, job task.Task) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if job.ProjectRevision == "" || job.ID == "" {
		return task.ErrInvalidRevision
	}
	revision, err := a.revision(ctx, job.WorkflowID)
	if err != nil {
		return err
	}
	if revision != job.ProjectRevision {
		return task.ErrInvalidRevision
	}
	return ctx.Err()
}

func (a *Artifact) Execute(ctx context.Context, job task.Task) error {
	if err := a.check(ctx, job); err != nil {
		return err
	}
	path := a.path(job)
	if info, err := os.Lstat(path); err == nil {
		if !info.Mode().IsRegular() || info.Size() == 0 {
			return errors.New("invalid cached artifact")
		}
		return nil
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	f, err := os.CreateTemp(a.dir, ".attempt-*")
	if err != nil {
		return err
	}
	defer func() { _ = os.Remove(f.Name()) }()
	err = a.render(ctx, job, f)
	if err == nil {
		err = f.Sync()
	}
	if err := errors.Join(err, f.Close()); err != nil {
		return err
	}
	info, err := os.Stat(f.Name())
	if err != nil {
		return err
	}
	if info.Size() == 0 {
		return errors.New("empty render result")
	}
	if err := a.check(ctx, job); err != nil {
		return err
	}
	// A hard link atomically installs a complete file without replacing a
	// concurrent winner. Temporary and final files are on the same filesystem.
	if err := os.Link(f.Name(), path); err != nil && !errors.Is(err, os.ErrExist) {
		return err
	}
	return ctx.Err()
}

// Open returns a result only after the caller has fetched the committed task.
func (a *Artifact) Open(ctx context.Context, job task.Task) (*os.File, error) {
	if job.Status != task.Succeeded {
		return nil, errors.New("result not committed")
	}
	if err := a.check(ctx, job); err != nil {
		return nil, err
	}
	return os.Open(a.path(job))
}
