package main

import (
	"context"
	"log/slog"
	"os"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/quaesum/tt-factory/services/task-manager/internal/config"
	"github.com/quaesum/tt-factory/services/task-manager/internal/postgres"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

func main() {
	cfg := config.Parse()
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	if err := run(cfg, log); err != nil {
		log.Error("task manager", "error", err)
		os.Exit(1)
	}
}

func run(cfg config.Config, log *slog.Logger) error {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	var repo task.Repository = task.NewMemoryRepository()
	backend := "memory"
	if cfg.DatabaseURL != "" {
		pool, err := pgxpool.New(ctx, cfg.DatabaseURL)
		if err != nil {
			return err
		}
		defer pool.Close()
		repo = postgres.NewRepository(pool)
		backend = "postgres"
	}
	service := task.NewService(repo)
	if cfg.List {
		var after string
		count := 0
		for {
			jobs, next, err := service.ListPage(ctx, cfg.WorkflowID, after, task.MaxPageSize)
			if err != nil {
				return err
			}
			for _, job := range jobs {
				log.Info("task", "task_id", job.ID, "status", job.Status, "created_at", job.CreatedAt)
			}
			count += len(jobs)
			if next == "" {
				break
			}
			after = next
		}
		log.Info("workflow tasks", "backend", backend, "workflow_id", cfg.WorkflowID, "count", count)
		return nil
	}
	if cfg.TaskID != "" {
		job, err := service.Get(ctx, cfg.TaskID)
		if err != nil {
			return err
		}
		log.Info("task", "task_id", job.ID, "status", job.Status, "created_at", job.CreatedAt)
		return nil
	}
	if cfg.Count {
		count, err := service.CountByWorkflow(ctx, cfg.WorkflowID)
		if err != nil {
			return err
		}
		log.Info("workflow tasks", "backend", backend, "workflow_id", cfg.WorkflowID, "count", count)
		return nil
	}
	job, err := service.CreateWithKey(ctx, cfg.WorkflowID, cfg.Key)
	if err != nil {
		return err
	}
	saved, err := service.Get(ctx, job.ID)
	if err != nil {
		return err
	}
	log.Info("task stored", "backend", backend, "task_id", saved.ID, "workflow_id", saved.WorkflowID,
		"type", saved.Type, "status", saved.Status)
	return nil
}
