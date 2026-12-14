package main

import (
	"context"
	"log/slog"
	"os"

	"github.com/quaesum/tt-factory/services/task-manager/internal/config"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func main() {
	cfg := config.Parse()
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	ctx := context.Background()
	service := task.NewService(task.NewMemoryRepository())
	job, err := service.Create(ctx, cfg.WorkflowID)
	if err != nil {
		log.Error("create task", "error", err)
		os.Exit(1)
	}
	saved, err := service.Get(ctx, job.ID)
	if err != nil {
		log.Error("read task", "error", err)
		os.Exit(1)
	}
	log.Info("task stored in memory", "task_id", saved.ID, "workflow_id", saved.WorkflowID,
		"type", saved.Type, "status", saved.Status)
}
