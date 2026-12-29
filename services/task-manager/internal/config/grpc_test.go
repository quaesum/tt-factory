package config

import (
	"errors"
	"flag"
	"math"
	"os"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

func setupGRPCEnv(t *testing.T) GRPCConfig {
	t.Helper()
	for _, key := range []string{
		"TT_GRPC_PORT", "TT_WORKERS", "TT_EXECUTOR", "TT_EXECUTOR_MODE",
		"TT_POLL_INTERVAL", "TT_GRACE_PERIOD", "TT_DEMO_DURATION", "DEMO_DATABASE_URL",
		"TT_LEASE_INTERVAL", "TT_HEARTBEAT_INTERVAL", "TT_REAPER_INTERVAL",
		"TT_MAX_ATTEMPTS", "TT_RETRY_INITIAL_DELAY", "TT_RETRY_MAX_DELAY",
	} {
		// Setenv restores the original value at cleanup, including an absent key.
		t.Setenv(key, "")
		if err := os.Unsetenv(key); err != nil {
			t.Fatal(err)
		}
	}
	const url = "postgres://localhost/tt_tasks"
	t.Setenv("DATABASE_URL", url)
	return GRPCConfig{
		DatabaseURL:       url,
		Port:              50051,
		Executor:          ExecutorDisabled,
		PollInterval:      500 * time.Millisecond,
		GracePeriod:       15 * time.Second,
		DemoDuration:      3 * time.Second,
		LeaseDuration:     30 * time.Second,
		HeartbeatInterval: 10 * time.Second,
		ReaperInterval:    10 * time.Second,
		MaxAttempts:       5,
		RetryInitialDelay: 5 * time.Second,
		RetryMaxDelay:     5 * time.Minute,
	}
}

func TestParseGRPC(t *testing.T) {
	base := setupGRPCEnv(t)
	demo := base
	demo.DatabaseURL = "postgres://localhost/tt_tasks_demo"
	demo.Executor, demo.Workers = ExecutorDemo, 4
	t.Setenv("DEMO_DATABASE_URL", demo.DatabaseURL)
	custom := base
	custom.Port, custom.PollInterval = 9000, 250*time.Millisecond
	custom.GracePeriod, custom.DemoDuration = 90*time.Second, time.Second
	retry := base
	retry.MaxAttempts, retry.RetryInitialDelay, retry.RetryMaxDelay = 1, time.Microsecond, time.Microsecond
	upper := base
	upper.MaxAttempts = math.MaxInt32
	for _, tt := range []struct {
		name, env, args string
		want            GRPCConfig
	}{
		{"defaults", "", "", base},
		{"retry env", "TT_MAX_ATTEMPTS=1 TT_RETRY_INITIAL_DELAY=1us TT_RETRY_MAX_DELAY=1us", "", retry},
		{"retry override", "TT_MAX_ATTEMPTS=9 TT_RETRY_INITIAL_DELAY=2s TT_RETRY_MAX_DELAY=1m", "-max-attempts 1 -retry-initial-delay 1us -retry-max-delay 1us", retry},
		{"maximum attempts", "", "-max-attempts 2147483647", upper},
		{"demo CLI", "", "-executor demo -workers 4", demo},
		{"demo env", "TT_EXECUTOR=demo TT_WORKERS=4", "", demo},
		{"explicit zero", "TT_EXECUTOR=demo TT_WORKERS=4", "-executor disabled -workers 0", base},
		{"env", "TT_GRPC_PORT=9000 TT_POLL_INTERVAL=250ms TT_GRACE_PERIOD=90s TT_DEMO_DURATION=1s", "", custom},
		{"override", "TT_GRPC_PORT=8000 TT_GRACE_PERIOD=2s", "-port 9000 -poll-interval 250ms -grace-period 1m30s -demo-duration 1s", custom},
	} {
		t.Run(tt.name, func(t *testing.T) {
			for _, pair := range strings.Fields(tt.env) {
				key, value, _ := strings.Cut(pair, "=")
				t.Setenv(key, value)
			}
			got, err := ParseGRPC(strings.Fields(tt.args))
			if err != nil || got != tt.want {
				t.Fatalf("ParseGRPC() = %+v, %v; want %+v", got, err, tt.want)
			}
		})
	}
}

func TestDecimalFlags(t *testing.T) {
	setupGRPCEnv(t)
	cfg, err := ParseGRPC([]string{"-port=010", "-max-attempts=010"})
	if err != nil || cfg.Port != 10 || cfg.MaxAttempts != 10 {
		t.Fatalf("port=%d attempts=%d err=%v", cfg.Port, cfg.MaxAttempts, err)
	}
}

func TestParseGRPCInvalid(t *testing.T) {
	setupGRPCEnv(t)
	for _, tt := range []struct {
		name, args, key, value, reason string
	}{
		{"empty URL", "", "DATABASE_URL", "", "database"},
		{"blank URL", "", "DATABASE_URL", " \t", "database"},
		{"no demo fallback", "-executor demo -workers 1", "", "", "database"},
		{"unknown executor", "-executor python", "", "", "executor"},
		{"positional", "hello -port 0", "", "", "positional"},
		{"unknown flag", "-unknown", "", "", "unknown"},
		{"negative port", "-port -1", "", "", "port"},
		{"large port", "-port 65536", "", "", "port"},
		{"negative workers", "-workers -1", "", "", "workers"},
		{"disabled workers", "-workers 1", "", "", "workers"},
		{"demo zero", "-executor demo", "DEMO_DATABASE_URL", "postgres://localhost/demo", "workers"},
		{"poll", "-poll-interval 0s", "", "", "poll"},
		{"zero heartbeat", "-heartbeat=0", "", "", "heartbeat"},
		{"zero lease", "-lease-interval=0", "", "", "lease"},
		{"late heartbeat", "-heartbeat=31s", "", "", "heartbeat"},
		{"lease precision", "-lease-interval=1999ns -heartbeat=1500ns", "", "", "heartbeat"},
		{"grace", "-grace-period -1s", "", "", "grace"},
		{"duration", "-demo-duration 0s", "", "", "demo"},
		{"zero attempts", "-max-attempts 0", "", "", "max attempts"},
		{"negative attempts", "", "TT_MAX_ATTEMPTS", "-1", "max attempts"},
		{"attempts overflow", "-max-attempts 2147483648", "", "", "max attempts"},
		{"attempts wrap to one", "", "TT_MAX_ATTEMPTS", "4294967297", "max attempts"},
		{"attempts underflow", "-max-attempts -4294967295", "", "", "max attempts"},
		{"invalid attempts env", "", "TT_MAX_ATTEMPTS", "abc", "TT_MAX_ATTEMPTS"},
		{"invalid initial retry env", "", "TT_RETRY_INITIAL_DELAY", "abc", "TT_RETRY_INITIAL_DELAY"},
		{"invalid max retry env", "", "TT_RETRY_MAX_DELAY", "abc", "TT_RETRY_MAX_DELAY"},
		{"short retry delay", "-retry-initial-delay 999ns", "", "", "initial retry delay"},
		{"retry maximum below initial", "-retry-max-delay 4s", "", "", "maximum retry delay"},
		{"invalid port env", "", "TT_GRPC_PORT", "abc", "TT_GRPC_PORT"},
		{"empty workers env", "", "TT_WORKERS", "", "TT_WORKERS"},
		{"invalid env before CLI", "-workers 0", "TT_WORKERS", "abc", "TT_WORKERS"},
		{"invalid poll env", "", "TT_POLL_INTERVAL", "abc", "TT_POLL_INTERVAL"},
		{"invalid grace env", "", "TT_GRACE_PERIOD", "15", "TT_GRACE_PERIOD"},
		{"invalid demo env", "", "TT_DEMO_DURATION", "abc", "TT_DEMO_DURATION"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if tt.key != "" {
				t.Setenv(tt.key, tt.value)
			}
			_, err := ParseGRPC(strings.Fields(tt.args))
			if err == nil || !strings.Contains(strings.ToLower(err.Error()), strings.ToLower(tt.reason)) {
				t.Fatalf("expected error mentioning %q, got %v", tt.reason, err)
			}
			if tt.key == "TT_WORKERS" && !errors.Is(err, strconv.ErrSyntax) {
				t.Errorf("missing conversion error: %v", err)
			}
		})
	}
}

func TestGRPCConfigInvalidAttempts(t *testing.T) {
	cfg := setupGRPCEnv(t)
	for _, n := range []int32{0, -1} {
		cfg.MaxAttempts = n
		if err := cfg.Validate(); err == nil {
			t.Errorf("accepted MaxAttempts = %d", n)
		}
	}
}

func TestGRPCConfigUnknownExecutor(t *testing.T) {
	cfg := setupGRPCEnv(t)
	cfg.Executor = "unknown"
	if err := cfg.Validate(); err == nil {
		t.Fatal("accepted unknown executor")
	}
}

func TestParseGRPCHelp(t *testing.T) {
	setupGRPCEnv(t)
	if _, err := ParseGRPC([]string{"-help"}); !errors.Is(err, flag.ErrHelp) {
		t.Fatalf("expected flag.ErrHelp, got %v", err)
	}
}

func TestParseGRPCConcurrent(t *testing.T) {
	setupGRPCEnv(t)
	var wg sync.WaitGroup
	for i := range 16 {
		wg.Go(func() {
			port := i * 65535 / 15
			got, err := ParseGRPC([]string{"-port", strconv.Itoa(port)})
			if err != nil || got.Port != port {
				t.Errorf("port %d: got %d, %v", port, got.Port, err)
			}
		})
	}
	wg.Wait()
}
