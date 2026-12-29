package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/config"
	"github.com/quaesum/tt-factory/services/task-manager/internal/executor"
	"github.com/quaesum/tt-factory/services/task-manager/internal/worker"
)

type grpcRunner interface {
	Serve(listener net.Listener) error
	GracefulStop()
	Stop()
}
type poolRunner interface {
	Run(intakeCtx context.Context, executionCtx context.Context) error
}

type reaperRunner interface {
	Run(ctx context.Context) error
}

func runComponents(ctx context.Context, server grpcRunner, listener net.Listener,
	pool poolRunner, reaper reaperRunner, gracePeriod time.Duration) error {
	executionCtx, executionCancel := context.WithCancel(context.Background())
	defer executionCancel()

	intakeCtx, intakeCancel := context.WithCancel(context.Background())
	defer intakeCancel()

	if ctx.Err() != nil {
		return nil
	}

	grpcChannel := make(chan error, 1)

	go func() {
		grpcChannel <- server.Serve(listener)
	}()

	var poolChannel chan error
	if pool != nil {
		poolChannel = make(chan error, 1)

		go func() {
			poolChannel <- pool.Run(intakeCtx, executionCtx)
		}()
	}

	var reaperChannel chan error
	if reaper != nil {
		reaperChannel = make(chan error, 1)

		go func() {
			err := reaper.Run(intakeCtx)

			if intakeCtx.Err() != nil &&
				errors.Is(err, context.Canceled) {
				err = nil
			}

			reaperChannel <- err
		}()
	}

	var componentErr error
	select {
	case err := <-grpcChannel:
		if err != nil {
			componentErr = fmt.Errorf(
				"grpc server stopped: %w",
				err,
			)
		} else {
			componentErr = errors.New(
				"grpc server stopped unexpectedly",
			)
		}
		grpcChannel = nil
	case err := <-poolChannel:
		if err != nil {
			componentErr = fmt.Errorf(
				"worker pool stopped: %w",
				err,
			)
		} else {
			componentErr = errors.New("worker pool stopped unexpectedly")
		}
		poolChannel = nil
	case err := <-reaperChannel:
		if err != nil {
			componentErr = fmt.Errorf(
				"reaper stopped: %w",
				err,
			)
		} else {
			componentErr = errors.New("reaper stopped unexpectedly")
		}
		reaperChannel = nil
	case <-ctx.Done():
		slog.Info("shutdown requested")
	}

	intakeCancel()

	grpcStop := make(chan error, 1)

	go func() {
		server.GracefulStop()
		var err error

		if grpcChannel != nil {
			err = <-grpcChannel
		}
		grpcStop <- err
	}()

	forced := make(chan struct{})
	var forceDeadline time.Time
	forceStop := func() {
		forceDeadline = time.Now().Add(forceStopTimeout)
		slog.Warn(
			"grace period exceeded",
			"grace_period", gracePeriod,
		)
		executionCancel()
		go func() {
			server.Stop()
			close(forced)
		}()
	}

	shutdownErr := waitForComponents(
		grpcStop,
		poolChannel,
		reaperChannel,
		gracePeriod,
		forceStop,
	)

	if executionCtx.Err() != nil && !errors.Is(shutdownErr, errShutdownTimeout) {
		select {
		case <-forced:
		case <-time.After(time.Until(forceDeadline)):
			shutdownErr = errors.Join(shutdownErr, errShutdownTimeout)
		}
	}
	if !errors.Is(shutdownErr, errShutdownTimeout) {
		slog.Info("application stopped")
	}

	return errors.Join(componentErr, shutdownErr)
}

func buildWorkerPool(cfg config.GRPCConfig, queue worker.LeaseQueue, logger *slog.Logger) (poolRunner, error) {
	var (
		exec worker.Executor
		err  error
	)

	switch cfg.Executor {
	case config.ExecutorDemo:
		exec, err = executor.NewDemo(cfg.DemoDuration)
		if err != nil {
			return nil, err
		}
	case config.ExecutorDisabled:
		return nil, nil
	default:
		return nil, fmt.Errorf("unsupported executor type: %q", cfg.Executor)
	}

	poolCfg := worker.PoolConfig{
		WorkerCount:         cfg.Workers,
		PollInterval:        cfg.PollInterval,
		InitialRestartDelay: initialRestartDelay,
		MaxRestartDelay:     maxRestartDelay,
		StablePeriod:        stablePeriod,
		HeartbeatInterval:   cfg.HeartbeatInterval,
		LeaseDuration:       cfg.LeaseDuration,
		RetryPolicy: worker.RetryPolicy{
			MaxAttempts:  cfg.MaxAttempts,
			InitialDelay: cfg.RetryInitialDelay,
			MaxDelay:     cfg.RetryMaxDelay,
		},
	}

	workerPool, err := worker.NewPool(poolCfg, queue, exec, logger)
	if err != nil {
		return nil, err
	}
	return workerPool, nil
}

func buildReaper(cfg config.GRPCConfig, queue worker.ExpiredTaskRecoverer, logger *slog.Logger) (reaperRunner, error) {
	switch cfg.Executor {
	case config.ExecutorDisabled:
		return nil, nil
	case config.ExecutorDemo:
		reaper, err := worker.NewReaper(queue, cfg.ReaperInterval, cfg.MaxAttempts, logger)
		if err != nil {
			return nil, err
		}
		return reaper, nil
	default:
		return nil, fmt.Errorf("unsupported executor mode: %s", cfg.Executor)
	}
}
