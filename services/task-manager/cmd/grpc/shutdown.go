package main

import (
	"errors"
	"time"
)

const forceStopTimeout = 6 * time.Second

var errShutdownTimeout = errors.New("components did not stop after forced cancellation")

func waitForComponents(grpcDone <-chan error, poolDone <-chan error, reaperDone <-chan error, gracePeriod time.Duration, forceStop func()) error {
	timer := time.NewTimer(gracePeriod)
	defer timer.Stop()

	forced := false
	var err error
	for grpcDone != nil || poolDone != nil || reaperDone != nil {
		select {
		case e := <-grpcDone:
			err = errors.Join(err, e)
			grpcDone = nil
		case e := <-poolDone:
			err = errors.Join(err, e)
			poolDone = nil
		case e := <-reaperDone:
			err = errors.Join(err, e)
			reaperDone = nil
		case <-timer.C:
			if forced {
				return errors.Join(err, errShutdownTimeout)
			}
			forceStop()
			forced = true
			timer.Reset(forceStopTimeout)
		}
	}
	return err
}
