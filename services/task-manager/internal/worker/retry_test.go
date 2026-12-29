package worker

import (
	"math"
	"testing"
	"time"
)

func TestRetryPolicyValidate(t *testing.T) {
	for _, tt := range []struct {
		name    string
		policy  RetryPolicy
		wantErr bool
	}{
		{"minimum", RetryPolicy{1, time.Microsecond, time.Microsecond}, false},
		{"normal", RetryPolicy{5, 5 * time.Second, time.Minute}, false},
		{"zero attempts", RetryPolicy{0, time.Second, time.Minute}, true},
		{"negative attempts", RetryPolicy{-1, time.Second, time.Minute}, true},
		{"zero delay", RetryPolicy{1, 0, time.Second}, true},
		{"negative delay", RetryPolicy{1, -time.Second, time.Second}, true},
		{"submicrosecond delay", RetryPolicy{1, 999 * time.Nanosecond, time.Second}, true},
		{"maximum below initial", RetryPolicy{1, time.Second, time.Millisecond}, true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			if err := tt.policy.Validate(); (err != nil) != tt.wantErr {
				t.Fatalf("Validate() = %v, wantErr = %t", err, tt.wantErr)
			}
		})
	}
}

func TestRetryPolicyCanRetry(t *testing.T) {
	for _, tt := range []struct {
		limit, attempts int32
		want            bool
	}{
		{5, math.MinInt32, false},
		{5, 0, false},
		{5, 1, true},
		{5, 4, true},
		{5, 5, false},
		{5, 6, false},
		{1, 1, false},
		{math.MaxInt32, math.MaxInt32 - 1, true},
		{math.MaxInt32, math.MaxInt32, false},
	} {
		p := RetryPolicy{MaxAttempts: tt.limit, InitialDelay: time.Second, MaxDelay: time.Minute}
		if got := p.CanRetry(tt.attempts); got != tt.want {
			t.Errorf("limit %d: CanRetry(%d) = %t, want %t", tt.limit, tt.attempts, got, tt.want)
		}
	}
}

func TestRetryPolicyBackoff(t *testing.T) {
	p := RetryPolicy{MaxAttempts: 5, InitialDelay: 5 * time.Second, MaxDelay: time.Minute}
	for _, tt := range []struct {
		attempts int32
		want     time.Duration
	}{
		{math.MinInt32, 0},
		{-1, 0},
		{0, 0},
		{1, 5 * time.Second},
		{2, 10 * time.Second},
		{3, 20 * time.Second},
		{4, 40 * time.Second},
		{5, time.Minute},
		{6, time.Minute},
		{math.MaxInt32, time.Minute},
	} {
		if got := p.Backoff(tt.attempts); got != tt.want {
			t.Errorf("Backoff(%d) = %v, want %v", tt.attempts, got, tt.want)
		}
	}
}

func TestRetryPolicyBackoffOverflow(t *testing.T) {
	const limit = time.Duration(math.MaxInt64)
	for _, tt := range []struct {
		initial  time.Duration
		attempts int32
		want     time.Duration
	}{
		{limit / 2, 2, limit - 1},
		{limit / 2, 3, limit},
		{limit/2 + 1, 2, limit},
		{limit, math.MaxInt32, limit},
		{time.Microsecond, math.MaxInt32, limit},
	} {
		p := RetryPolicy{MaxAttempts: 5, InitialDelay: tt.initial, MaxDelay: limit}
		if got := p.Backoff(tt.attempts); got != tt.want {
			t.Errorf("initial %v: Backoff(%d) = %v, want %v", tt.initial, tt.attempts, got, tt.want)
		}
	}
}
