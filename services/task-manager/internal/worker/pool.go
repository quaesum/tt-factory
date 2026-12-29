package worker

import (
	"context"
	"errors"
	"log/slog"
	"math/rand/v2"
	"reflect"
	"sync"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type PoolConfig struct {
	WorkerCount         int
	PollInterval        time.Duration
	InitialRestartDelay time.Duration
	MaxRestartDelay     time.Duration
	StablePeriod        time.Duration
	LeaseDuration       time.Duration
	HeartbeatInterval   time.Duration
	RetryPolicy         RetryPolicy
}

type Pool struct {
	config   PoolConfig
	queue    LeaseQueue
	executor Executor
	logger   *slog.Logger
}

func NewPool(config PoolConfig, queue LeaseQueue, executor Executor, logger *slog.Logger) (*Pool, error) {
	err := errors.Join(
		mustNotBeNil("queue", queue),
		mustNotBeNil("executor", executor),
		config.Validate(),
	)

	if logger == nil {
		return nil, errors.New("logger is required")
	}

	if err != nil {
		return nil, err
	}

	return &Pool{
		config:   config,
		queue:    queue,
		executor: executor,
		logger:   logger.With("component", "worker_pool"),
	}, nil
}

func (c PoolConfig) Validate() error {
	return errors.Join(
		mustBePositive("worker count", c.WorkerCount),
		mustBePositive("initial restart delay", c.InitialRestartDelay),
		mustBePositive("stable period", c.StablePeriod),
		validateDelays(c.InitialRestartDelay, c.MaxRestartDelay),
		c.workerConfig().Validate(),
	)
}

func (p *Pool) Run(intakeCtx context.Context, executionCtx context.Context) error {
	var wg sync.WaitGroup
	p.logger.Info(
		"worker pool started",
		"worker_count", p.config.WorkerCount,
	)

	for id := 1; id <= p.config.WorkerCount; id++ {
		wg.Go(func() {
			p.supervise(intakeCtx, executionCtx, id)
		})
	}

	wg.Wait()
	p.logger.Info("worker pool stopped")
	return executionCtx.Err()
}

func (p *Pool) supervise(intakeCtx context.Context, executionCtx context.Context, workerID int) {
	p.logger.Info("supervisor started", "worker_id", workerID)
	defer p.logger.Info("supervisor stopped", "worker_id", workerID)
	worker, err := NewWorker(
		workerID,
		p.queue,
		p.executor,
		p.config.workerConfig(),
		p.logger,
	)
	if err != nil {
		p.logger.Error(
			"failed to create worker",
			"worker_id", workerID,
			"error", err,
		)
		return
	}

	delay := p.config.InitialRestartDelay

	for {
		if executionCtx.Err() != nil || intakeCtx.Err() != nil {
			return
		}

		start := time.Now()

		err := worker.Run(intakeCtx, executionCtx)
		if err == nil {
			return
		}

		if errors.Is(err, task.ErrFinalization) {
			p.logger.Error("task finalization failed",
				"worker_id", workerID,
				"error", err,
			)
		}

		if executionCtx.Err() != nil || intakeCtx.Err() != nil {
			return
		}

		if time.Since(start) >= p.config.StablePeriod {
			delay = p.config.InitialRestartDelay
		}

		actualDelay := jitter(delay)

		p.logger.Error(
			"worker exited unexpectedly",
			"worker_id", workerID,
			"error", err,
			"restart_delay", actualDelay,
		)

		select {
		case <-intakeCtx.Done():
			return
		case <-executionCtx.Done():
			return
		case <-time.After(actualDelay):
		}

		delay = nextBackoff(delay, p.config.MaxRestartDelay)
	}
}

func nextBackoff(current time.Duration, maximum time.Duration) time.Duration {
	if current > maximum/2 {
		return maximum
	}

	return current * 2
}

func jitter(delay time.Duration) time.Duration {
	if delay <= 1 {
		return delay
	}
	half := delay / 2
	return half + rand.N(delay-half)
}

func mustBePositive[V int | int32 | time.Duration](variable string, value V) error {
	if value <= 0 {
		return errors.New(variable + " must be positive")
	}
	return nil
}

func mustNotBeNil(variable string, value any) error {
	if value == nil {
		return errors.New(variable + " must not be nil")
	}
	v := reflect.ValueOf(value)
	switch v.Kind() {
	case reflect.Pointer, reflect.Func, reflect.Map, reflect.Slice, reflect.Chan:
		if v.IsNil() {
			return errors.New(variable + " must not be nil")
		}
	}
	return nil
}

func validateDelays(initial, maximum time.Duration) error {
	if maximum < initial {
		return errors.New(
			"max delay must be at least initial delay",
		)
	}

	return nil
}

func (c PoolConfig) workerConfig() WorkerConfig {
	return WorkerConfig{
		PollInterval:      c.PollInterval,
		LeaseDuration:     c.LeaseDuration,
		HeartbeatInterval: c.HeartbeatInterval,
		RetryPolicy:       c.RetryPolicy,
	}
}
