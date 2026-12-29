package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	pb "github.com/quaesum/tt-factory/services/task-manager/gen/task/v1"
	"github.com/quaesum/tt-factory/services/task-manager/internal/config"
	"github.com/quaesum/tt-factory/services/task-manager/internal/grpcserver"
	"github.com/quaesum/tt-factory/services/task-manager/internal/postgres"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"google.golang.org/grpc"
)

const (
	initialRestartDelay = time.Second
	maxRestartDelay     = 30 * time.Second
	stablePeriod        = 60 * time.Second
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	slog.SetDefault(logger)
	cfg, err := config.ParseGRPC(os.Args[1:])
	if errors.Is(err, flag.ErrHelp) {
		return
	}
	if err != nil {
		slog.Error("config parse failed", "error", err)
		os.Exit(2)
	}
	if err := run(&cfg, logger); err != nil {
		slog.Error("grpc server stopped", "error", err)
		os.Exit(1)
	}
}

func run(cfg *config.GRPCConfig, logger *slog.Logger) error {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	startup, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	dbPool, err := pgxpool.New(startup, cfg.DatabaseURL)
	if err != nil {
		return err
	}
	defer dbPool.Close()
	if cfg.Executor == config.ExecutorDemo {
		err = validateDemoDatabase(startup, dbPool)
		if err != nil {
			return err
		}
	}
	if _, err := dbPool.Exec(startup, "SELECT 1 FROM tasks LIMIT 0"); err != nil {
		return fmt.Errorf("check PostgreSQL schema (make db-up): %w", err)
	}
	repo := postgres.NewRepository(dbPool)

	workerPool, err := buildWorkerPool(*cfg, repo, logger)
	if err != nil {
		return err
	}

	reaper, err := buildReaper(*cfg, repo, logger)
	if err != nil {
		return err
	}

	listener, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", cfg.Port))
	if err != nil {
		return err
	}
	defer listener.Close()

	service := task.NewService(repo)
	handler := grpcserver.New(service)

	server := grpc.NewServer()

	pb.RegisterTaskServiceServer(server, handler)

	slog.Info("grpc ready", "address", listener.Addr().String(), "executor", cfg.Executor, "workers", cfg.Workers)

	return runComponents(ctx, server, listener, workerPool, reaper, cfg.GracePeriod)
}
