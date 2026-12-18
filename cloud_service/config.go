package cloudservice

import "time"

const (
	// The server owns liveness policy and sends HeartbeatInterval to robots in RegisterRobotAck.
	HeartbeatInterval = 1 * time.Second
	HeartbeatTTL      = 3 * HeartbeatInterval
	SweepInterval     = HeartbeatInterval / 2
	OfflineRetention  = 10 * time.Minute // ListRobots shows an OFFLINE robot this long

	RegisterTimeout    = 5 * time.Second // first message on a stream
	PlayerReadyTimeout = 5 * time.Second
	PlayerStopTimeout  = 3 * time.Second
	MeshReadyTimeout   = 7 * time.Second // > robot MESH_CONNECT_TIMEOUT_S

	KeepaliveTime    = 5 * time.Second
	KeepaliveTimeout = 2 * time.Second
	KeepaliveMinTime = 500 * time.Millisecond // <= robot GRPC_KEEPALIVE_TIME_MS
	ShutdownTimeout  = 5 * time.Second
)
