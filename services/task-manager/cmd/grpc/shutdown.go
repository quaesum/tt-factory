package main

import (
	"errors"
	"time"
)

func waitForComponents(grpcDone <-chan error, poolDone <-chan error, reaperDone <-chan error, gracePeriod time.Duration, forceStop func()) error {

	timer := time.NewTimer(gracePeriod)
	defer timer.Stop()

	timeout := timer.C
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
		case <-timeout:
			forceStop()
			timeout = nil
		}
	}
	return err

}
