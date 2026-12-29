package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"testing/synctest"
	"time"
)

type fakeReaper func(context.Context) error

func (r fakeReaper) Run(ctx context.Context) error { return r(ctx) }

func TestRunComponentsReaper(t *testing.T) {
	dbErr := errors.New("database unavailable")
	for _, tt := range []struct {
		name   string
		early  bool
		result error
		want   error
	}{
		{"shutdown", false, context.Canceled, nil},
		{"wrapped cancellation", false, fmt.Errorf("stop: %w", context.Canceled), nil},
		{"shutdown error", false, dbErr, dbErr},
		{"early error", true, dbErr, dbErr},
		{"early cancellation", true, context.Canceled, context.Canceled},
		{"early nil", true, nil, nil},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				stopping := make(chan struct{})
				server := fakeServer{
					serve:    func() error { <-stopping; return nil },
					graceful: func() { close(stopping) },
					stop:     func() { t.Error("unexpected forced stop") },
				}
				pool := fakePool(func(intake, execution context.Context) error {
					<-intake.Done()
					return execution.Err()
				})
				reaper := fakeReaper(func(intake context.Context) error {
					if !tt.early {
						<-intake.Done()
						time.Sleep(500 * time.Millisecond)
					}
					return tt.result
				})
				start := time.Now()
				time.AfterFunc(time.Second, cancel)
				err := runComponents(ctx, server, nil, pool, reaper, 2*time.Second)
				wantTime := 1500 * time.Millisecond
				if tt.early {
					wantTime = 0
				}
				if elapsed := time.Since(start); elapsed != wantTime {
					t.Errorf("shutdown took %v, want %v", elapsed, wantTime)
				}
				if tt.early && tt.result == nil {
					if err == nil || !strings.Contains(err.Error(), "reaper stopped unexpectedly") {
						t.Errorf("expected unexpected reaper exit, got %v", err)
					}
				} else if !errors.Is(err, tt.want) {
					t.Errorf("runComponents() = %v, want %v", err, tt.want)
				}
			})
		})
	}
}
