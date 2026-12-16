package cloudservice

import "time"

const (
	// NOTE: should this be defined per robots instead
	// sender should be the one deciding
	// but server has to be controlling this?
	HeartbeatInterval = 1 * time.Second
	HeartbeatTTL      = 3 * HeartbeatInterval

	// sweep check for liveliness
	SweepInterval     = HeartbeatInterval / 2

	PlayerReadyTimeout = 5 * time.Second
	PlayerStopTimeout  = 3 * time.Second
)
