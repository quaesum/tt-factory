package main

import (
	"errors"
	"testing"
	"testing/synctest"
	"time"
)

func TestHungComponent(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		start := time.Now()
		calls := 0
		err := waitForComponents(nil, make(chan error), nil, time.Second, func() { calls++ })
		if !errors.Is(err, errShutdownTimeout) || calls != 1 || time.Since(start) != time.Second+forceStopTimeout {
			t.Fatalf("err=%v calls=%d elapsed=%v", err, calls, time.Since(start))
		}
	})
}

func TestWaitForComponents(t *testing.T) {
	grpcErr := errors.New("grpc failed")
	poolErr := errors.New("pool failed")
	for _, tt := range []struct {
		name                 string
		grpcAfter, poolAfter time.Duration
		grpcErr, poolErr     error
	}{
		{"both already read", 0, 0, nil, nil},
		{"grpc already read", 0, time.Second, nil, poolErr},
		{"pool already read", time.Second, 0, grpcErr, nil},
		{"both successful", time.Second, time.Second, nil, nil},
		{"grpc first", time.Second, 2 * time.Second, grpcErr, nil},
		{"pool first", 2 * time.Second, time.Second, nil, poolErr},
		{"both failed", time.Second, time.Second, grpcErr, poolErr},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				result := func(after time.Duration, err error) <-chan error {
					if after == 0 {
						return nil
					}
					ch := make(chan error, 1)
					time.AfterFunc(after, func() { ch <- err })
					return ch
				}
				start := time.Now()
				err := waitForComponents(
					result(tt.grpcAfter, tt.grpcErr),
					result(tt.poolAfter, tt.poolErr),
					nil,
					3*time.Second,
					func() { t.Error("unexpected forceStop") },
				)
				if got, want := time.Since(start), max(tt.grpcAfter, tt.poolAfter); got != want {
					t.Errorf("returned after %v, want %v", got, want)
				}
				if (err == nil) != (tt.grpcErr == nil && tt.poolErr == nil) ||
					errors.Is(err, grpcErr) != (tt.grpcErr != nil) ||
					errors.Is(err, poolErr) != (tt.poolErr != nil) {
					t.Errorf("got %v, want grpc error %v and pool error %v", err, tt.grpcErr, tt.poolErr)
				}
			})
		})
	}
}

func TestWaitForComponentsGracePeriod(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		grpcDone := make(chan error, 1)
		poolDone := make(chan error, 1)
		grpcErr := errors.New("grpc failed")
		poolErr := errors.New("pool interrupted")
		const grace = 5 * time.Second
		start := time.Now()
		time.AfterFunc(2*time.Second, func() { grpcDone <- grpcErr })
		calls := 0
		err := waitForComponents(grpcDone, poolDone, nil, grace, func() {
			calls++
			if elapsed := time.Since(start); elapsed != grace {
				t.Errorf("forceStop at %v, want %v", elapsed, grace)
			}
			// The pool still needs time to release resources after cancellation.
			time.AfterFunc(time.Second, func() { poolDone <- poolErr })
		})
		if calls != 1 || time.Since(start) != grace+time.Second {
			t.Errorf("forceStop calls = %d, returned after %v", calls, time.Since(start))
		}
		if !errors.Is(err, grpcErr) || !errors.Is(err, poolErr) {
			t.Errorf("expected both errors across shutdown, got %v", err)
		}
	})
}
