package main

import (
	"context"
	"errors"
	"net"
	"testing"
	"testing/synctest"
	"time"

	"google.golang.org/grpc"
)

type fakeServer struct {
	serve    func() error
	graceful func()
	stop     func()
}

func (s fakeServer) Serve(net.Listener) error { return s.serve() }
func (s fakeServer) GracefulStop()            { s.graceful() }
func (s fakeServer) Stop()                    { s.stop() }

type fakePool func(context.Context, context.Context) error

func (p fakePool) Run(intake, execution context.Context) error {
	return p(intake, execution)
}

func TestRunComponentsAlreadyCancelled(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	server := fakeServer{serve: func() error {
		t.Error("unexpected Serve")
		return nil
	}}
	pool := fakePool(func(context.Context, context.Context) error {
		t.Error("unexpected pool start")
		return nil
	})
	if err := runComponents(ctx, server, nil, pool, nil, time.Second); err != nil {
		t.Fatal(err)
	}
}

func TestRunComponentsShutdown(t *testing.T) {
	for _, name := range []string{"without pool", "graceful", "forced"} {
		t.Run(name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				stopping := make(chan struct{})
				server := fakeServer{
					serve:    func() error { <-stopping; return nil },
					graceful: func() { close(stopping) },
					stop:     func() { t.Error("unexpected Stop") },
				}
				const grace = 5 * time.Second
				start := time.Now()
				time.AfterFunc(time.Second, cancel)
				wantTime := time.Second
				var wantErr error
				var pool poolRunner
				switch name {
				case "graceful":
					pool = fakePool(func(intake, execution context.Context) error {
						<-intake.Done()
						time.Sleep(2 * time.Second)
						return execution.Err()
					})
					wantTime += 2 * time.Second
				case "forced":
					pool = fakePool(func(intake, execution context.Context) error {
						<-execution.Done()
						if intake.Err() == nil || time.Since(start) != time.Second+grace {
							t.Error("execution cancelled outside the shutdown deadline")
						}
						return execution.Err()
					})
					// Stop outlives the pool. The coordinator must wait for it too.
					server.stop = func() { time.Sleep(time.Second) }
					wantTime += grace + time.Second
					wantErr = context.Canceled
				}
				err := runComponents(ctx, server, nil, pool, nil, grace)
				if !errors.Is(err, wantErr) || time.Since(start) != wantTime {
					t.Fatalf("got %v after %v, want %v after %v", err, time.Since(start), wantErr, wantTime)
				}
			})
		})
	}
}

func TestRunComponentsUnexpectedExit(t *testing.T) {
	grpcErr := errors.New("listener failed")
	poolErr := errors.New("pool failed")
	for _, tt := range []struct {
		name        string
		serverFirst bool
		grpc, pool  error
	}{
		{"grpc failure", true, grpcErr, nil},
		{"pool failure", false, nil, poolErr},
		{"grpc returned nil", true, nil, nil},
		{"pool returned nil", false, nil, nil},
		{"grpc failed during shutdown", false, grpcErr, poolErr},
		{"pool failed during shutdown", true, grpcErr, poolErr},
	} {
		t.Run(tt.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				stopping := make(chan struct{})
				server := fakeServer{
					serve: func() error {
						if !tt.serverFirst {
							<-stopping
						}
						return tt.grpc
					},
					graceful: func() { close(stopping) },
					stop:     func() { t.Error("unexpected Stop") },
				}
				pool := fakePool(func(intake, execution context.Context) error {
					if tt.serverFirst {
						<-intake.Done()
					}
					return tt.pool
				})
				err := runComponents(t.Context(), server, nil, pool, nil, time.Second)
				if err == nil || errors.Is(err, grpcErr) != (tt.grpc != nil) ||
					errors.Is(err, poolErr) != (tt.pool != nil) {
					t.Fatalf("unexpected exit: got %v, grpc = %v, pool = %v", err, tt.grpc, tt.pool)
				}
			})
		})
	}
}

func TestRunComponentsBlockedGracefulStop(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		serveErr := errors.New("listener failed")
		forced := make(chan struct{})
		server := fakeServer{
			serve:    func() error { return serveErr },
			graceful: func() { <-forced },
			stop:     func() { close(forced) },
		}
		start := time.Now()
		err := runComponents(t.Context(), server, nil, nil, nil, time.Second)
		if !errors.Is(err, serveErr) || time.Since(start) != time.Second {
			t.Fatalf("got %v after %v", err, time.Since(start))
		}
	})
}

type cancelOnAcceptListener struct {
	net.Listener
	cancel context.CancelFunc
}

func (l cancelOnAcceptListener) Accept() (net.Conn, error) {
	l.cancel()
	return l.Listener.Accept()
}

func TestRunComponentsRealGRPC(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := listener.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
			t.Error(err)
		}
	}()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	server := grpc.NewServer()
	defer server.Stop()
	done := make(chan error, 1)
	go func() {
		done <- runComponents(ctx, server, cancelOnAcceptListener{listener, cancel}, nil, nil, time.Second)
	}()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("gRPC shutdown timed out")
	}
}
