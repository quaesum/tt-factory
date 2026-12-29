package config

import (
	"errors"
	"flag"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

type ExecutorMode string

const (
	//ExecutorDisabled mode means no workers required.
	ExecutorDisabled ExecutorMode = "disabled"
	//ExecutorDemo mode runs executor withou real processing files.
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
}

// ParceGRPC parce input arguments to GRPCConfig struct.
func ParseGRPC(args []string) (GRPCConfig, error) {
	var cfg GRPCConfig
	var executor string

	fs := flag.NewFlagSet("task-grpc", flag.ContinueOnError)

	port, err := envValue("TT_GRPC_PORT", 50051, strconv.Atoi)
	if err != nil {
		return GRPCConfig{}, err
	}

	fs.IntVar(
		&cfg.Port,
		"port",
		port,
		"gRPC server port",
	)

	workers, err := envValue("TT_WORKERS", 0, strconv.Atoi)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.IntVar(
		&cfg.Workers,
		"workers",
		workers,
		"workers count",
	)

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
		"heart beat",
	)

	reaperInterval, err := envValue("TT_REAPER_INTERVAL", 10*time.Second, time.ParseDuration)

	if err != nil {
		return GRPCConfig{}, err
	}

	fs.DurationVar(
		&cfg.ReaperInterval,
		"reaper-interval",
		reaperInterval,
		"reaper interval",
	)

	if err := fs.Parse(args); err != nil {
		return GRPCConfig{}, err
	}

	if fs.NArg() > 0 {
		return GRPCConfig{}, fmt.Errorf(
			"unexpected positional arguments: %q",
			fs.Args(),
		)
	}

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

// Validate checks grpc config values accurancy.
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

// envString checks key in env, returns result from env, on error returns fallback.
func envString(key string, fallback string) string {
	res, ok := os.LookupEnv(key)
	if !ok {
		return fallback
	}
	return res
}

// envValue checks key in env, parse and returns result, on error returns fallback.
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
