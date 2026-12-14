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
	"github.com/quaesum/tt-factory/services/task-manager/internal/grpcserver"
	"github.com/quaesum/tt-factory/services/task-manager/internal/postgres"
	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
	"google.golang.org/grpc"
)

func main() {
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, nil)))
	port := flag.Int("port", 50051, "loopback port (0 selects a free port)")
	flag.Parse()
	if err := run(*port); err != nil {
		slog.Error("grpc server stopped", "error", err)
		os.Exit(1)
	}
}

func run(port int) error {
	url := os.Getenv("DATABASE_URL")
	if url == "" {
		return errors.New("DATABASE_URL is required")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	startup, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	pool, err := pgxpool.New(startup, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	if _, err := pool.Exec(startup, "SELECT 1 FROM tasks LIMIT 0"); err != nil {
		return fmt.Errorf("check PostgreSQL schema (make db-up): %w", err)
	}
	listener, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", port))
	if err != nil {
		return err
	}
	server := grpc.NewServer()
	service := task.NewService(postgres.NewRepository(pool))
	pb.RegisterTaskServiceServer(server, grpcserver.New(service))
	slog.Info("grpc ready", "address", listener.Addr().String())
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
		timer := time.AfterFunc(5*time.Second, server.Stop)
		defer timer.Stop()
		server.GracefulStop()
		return nil
	}
}
