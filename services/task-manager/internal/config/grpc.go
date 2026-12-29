package config

import (
	"errors"
	"flag"
	"fmt"
	"math"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/quaesum/tt-factory/services/task-manager/internal/task"
)

type ExecutorMode string

const (
	// ExecutorDisabled runs the API without workers.
	ExecutorDisabled ExecutorMode = "disabled"
	// ExecutorDemo simulates work without processing files.
	ExecutorDemo ExecutorMode = "demo"
)

type GRPCConfig struct {
	DatabaseURL string

	Port    int
	Workers int

	Executor          ExecutorMode
	PollInterval      time.Duration
	GracePeriod       time.Duration
	DemoDuration      time.Duration
	HeartbeatInterval time.Duration
	LeaseDuration     time.Duration
	ReaperInterval    time.Duration
	MaxAttempts       int32
	RetryInitialDelay time.Duration
	RetryMaxDelay     time.Duration
}

// ParseGRPC parses command-line arguments and environment variables.
func ParseGRPC(args []string) (GRPCConfig, error) {
	var cfg GRPCConfig
	var executor string

	fs := flag.NewFlagSet("task-grpc", flag.ContinueOnError)

	port, err := envValue("TT_GRPC_PORT", 50051, strconv.Atoi)
	if err != nil {
		return GRPCConfig{}, err
	}

	cfg.Port = port
	fs.Func("port", "gRPC server port", func(s string) error {
		n, err := strconv.Atoi(s)
		cfg.Port = n
		return err
	})

	workers, err := envValue("TT_WORKERS", 0, strconv.Atoi)

	if err != nil {
		return GRPCConfig{}, err
	}

	cfg.Workers = workers
	fs.Func("workers", "worker count", func(s string) error {
		n, err := strconv.Atoi(s)
		cfg.Workers = n
		return err
	})

	exec := envString("TT_EXECUTOR", "disabled")

	fs.StringVar(
		&executor,
		"executor",
		exec,
		"executor mode",
	)

	pollInterval, err := envValue("TT_POLL_INTERVAL", 500*time.Millisecond, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.PollInterval,
		"poll-interval",
		pollInterval,
		"start poll interval",
	)

	gracePeriod, err := envValue("TT_GRACE_PERIOD", 15*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.GracePeriod,
		"grace-period",
		gracePeriod,
		"shutdown grace period",
	)

	demoDuration, err := envValue("TT_DEMO_DURATION", 3*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.DemoDuration,
		"demo-duration",
		demoDuration,
		"demo duration",
	)

	leaseDuration, err := envValue("TT_LEASE_INTERVAL", 30*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.LeaseDuration,
		"lease-interval",
		leaseDuration,
		"lease interval",
	)

	heartbeatInterval, err := envValue("TT_HEARTBEAT_INTERVAL", 10*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.HeartbeatInterval,
		"heartbeat",
		heartbeatInterval,
		"heartbeat interval",
	)

	reaperInterval, err := envValue("TT_REAPER_INTERVAL", 10*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(&cfg.ReaperInterval, "reaper-interval", reaperInterval, "reaper interval")

	maxAttempts, err := envValue("TT_MAX_ATTEMPTS", int64(5), func(value string) (int64, error) {
		return strconv.ParseInt(value, 10, 64)
	})
	if err != nil {
		return GRPCConfig{}, err
	}
	fs.Func("max-attempts", "maximum task attempts including the first", func(s string) error {
		n, err := strconv.ParseInt(s, 10, 64)
		maxAttempts = n
		return err
	})

	retryInitialDelay, err := envValue("TT_RETRY_INITIAL_DELAY", 5*time.Second, time.ParseDuration)
	if err != nil {
		return GRPCConfig{}, err
	}
	fs.DurationVar(&cfg.RetryInitialDelay, "retry-initial-delay", retryInitialDelay, "initial retry delay")

	retryMaxDelay, err := envValue("TT_RETRY_MAX_DELAY", 5*time.Minute, time.ParseDuration)
	if err != nil {
		return GRPCConfig{}, err
	}
	fs.DurationVar(&cfg.RetryMaxDelay, "retry-max-delay", retryMaxDelay, "maximum retry delay")

	if err := fs.Parse(args); err != nil {
		return GRPCConfig{}, err
	}

	if fs.NArg() > 0 {
		return GRPCConfig{}, fmt.Errorf(
			"unexpected positional arguments: %q",
			fs.Args(),
		)
	}

	if maxAttempts < 1 || maxAttempts > math.MaxInt32 {
		return GRPCConfig{}, fmt.Errorf("max attempts must be between 1 and %d", math.MaxInt32)
	}
	cfg.MaxAttempts = int32(maxAttempts)
	cfg.Executor = ExecutorMode(executor)

	var dbURL string
	switch cfg.Executor {
	case ExecutorDisabled:
		dbURL = envString("DATABASE_URL", "")
	case ExecutorDemo:
		dbURL = envString("DEMO_DATABASE_URL", "")
	default:
		return GRPCConfig{}, fmt.Errorf(
			"unexpected executor mode: %s", cfg.Executor)
	}

	cfg.DatabaseURL = dbURL

	err = cfg.Validate()

	if err != nil {
		return GRPCConfig{}, err
	}

	return cfg, nil
}

// Validate checks server configuration before startup.
func (c GRPCConfig) Validate() error {
	if strings.TrimSpace(c.DatabaseURL) == "" {
		return errors.New("database url must not be empty")
	}

	if c.Port < 0 || c.Port > 65535 {
		return errors.New("port must be in 0-65535 interval")
	}

	if c.Workers < 0 {
		return errors.New("workers must not be negative")
	}

	if c.PollInterval <= 0 {
		return errors.New("poll interval must be positive")
	}

	if c.GracePeriod <= 0 {
		return errors.New("grace period must be positive")
	}

	if c.DemoDuration <= 0 {
		return errors.New("demo duration must be positive")
	}
	if c.ReaperInterval <= 0 {
		return errors.New("reaper interval must be positive")
	}
	if err := task.ValidateLease(c.LeaseDuration, c.HeartbeatInterval); err != nil {
		return err
	}
	if c.MaxAttempts <= 0 {
		return errors.New("max attempts must be positive")
	}
	if c.RetryInitialDelay < time.Microsecond {
		return errors.New("initial retry delay must be at least one microsecond")
	}
	if c.RetryMaxDelay < c.RetryInitialDelay {
		return errors.New("maximum retry delay must be at least the initial retry delay")
	}
	switch c.Executor {
	case ExecutorDemo:
		if c.Workers <= 0 {
			return errors.New("workers must be positive")
		}
	case ExecutorDisabled:
		if c.Workers != 0 {
			return errors.New("workers must be zero if executor disabled")
		}
	default:
		return fmt.Errorf(
			"unsupported executor mode: %q",
			c.Executor,
		)
	}
	return nil
}

// envString returns fallback only if the variable is absent.
func envString(key string, fallback string) string {
	res, ok := os.LookupEnv(key)
	if !ok {
		return fallback
	}
	return res
}

// envValue parses a variable and reports malformed values with the variable name.
func envValue[T any](key string, fallback T, parse func(string) (T, error)) (T, error) {
	value, ok := os.LookupEnv(key)
	if !ok {
		return fallback, nil
	}

	parsedValue, err := parse(value)
	if err != nil {
		return fallback, fmt.Errorf(
			"%s: %w",
			key,
			err,
		)
	}

	return parsedValue, nil
}
