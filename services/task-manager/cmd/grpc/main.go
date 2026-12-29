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

func run(cfg *config.GRPCConfig, logger *slog.Logger) (runErr error) {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	startup, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	dbPool, err := pgxpool.New(startup, cfg.DatabaseURL)
	if err != nil {
		return err
	}
	defer func() {
		done := make(chan struct{})
		go func() {
			dbPool.Close()
			close(done)
		}()
		select {
		case <-done:
		case <-time.After(forceStopTimeout):
			runErr = errors.Join(runErr, errors.New("database pool close timed out"))
		}
	}()
	if cfg.Executor == config.ExecutorDemo {
		err = validateDemoDatabase(startup, dbPool)
		if err != nil {
			return err
		}
	}
	repo := postgres.NewRepository(dbPool)
	if err := repo.CheckReady(startup); err != nil {
		return fmt.Errorf("check PostgreSQL schema (make db-up): %w", err)
	}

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
	defer func() {
		if err := listener.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
			logger.Warn("close listener", "error", err)
		}
	}()

	service := task.NewService(repo)
	handler := grpcserver.New(service, repo.CheckReady)

	server := grpc.NewServer()

	pb.RegisterTaskServiceServer(server, handler)

	slog.Info("grpc ready", "address", listener.Addr().String(), "executor", cfg.Executor, "workers", cfg.Workers)

	return runComponents(ctx, server, listener, workerPool, reaper, cfg.GracePeriod)
}
