package worker

import (
	"errors"
	"time"
)

type RetryPolicy struct {
	MaxAttempts  int32
	InitialDelay time.Duration
	MaxDelay     time.Duration
}

func (p RetryPolicy) Validate() error {
	return errors.Join(
		mustBePositive("max attempts", p.MaxAttempts),
		validateDelays(p.InitialDelay, p.MaxDelay),
		validateRetryInitialDelay(p.InitialDelay),
	)
}

func (p RetryPolicy) CanRetry(attempts int32) bool {
	return attempts > 0 && attempts < p.MaxAttempts
}

func (p RetryPolicy) Backoff(attempts int32) time.Duration {
	if attempts <= 0 {
		return 0
	}
	delay := p.InitialDelay
	for range attempts - 1 {
		if delay >= p.MaxDelay {
			return delay
		}
		delay = nextBackoff(delay, p.MaxDelay)
	}
	return delay
}

func (p RetryPolicy) RetryDelay(attempts int32) time.Duration {
	delay := p.Backoff(attempts)
	if delay == 0 {
		return 0
	}
	delay = jitter(delay)
	if delay < time.Microsecond {
		return time.Microsecond
	}
	return delay
}

func validateRetryInitialDelay(delay time.Duration) error {
	if delay < time.Microsecond {
		return errors.New("initial retry delay must be at least one microsecond")
	}
	return nil
}
