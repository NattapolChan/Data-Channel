package cloudservice

import "time"

const (
	// The server owns liveness policy and sends HeartbeatInterval to robots in RegisterRobotAck.
	HeartbeatInterval = 1 * time.Second
	HeartbeatTTL      = 3 * HeartbeatInterval
	SweepInterval     = HeartbeatInterval / 2

	PlayerReadyTimeout = 5 * time.Second
	PlayerStopTimeout  = 3 * time.Second
	MeshReadyTimeout   = 5 * time.Second

	// gRPC keepalive detects half-open robot streams whose TCP connection silently died.
	KeepaliveTime    = 5 * time.Second
	KeepaliveTimeout = 2 * time.Second
	ShutdownTimeout  = 5 * time.Second
)
