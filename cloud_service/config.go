package cloudservice

import "time"

const (
	HeartbeatInterval = 1 * time.Second       // sent to each robot when it registers
	HeartbeatTTL      = 3 * HeartbeatInterval // a robot is OFFLINE after this long without a heartbeat
	SweepInterval     = HeartbeatInterval / 2 // how often the TTL is checked
	OfflineRetention  = 10 * time.Minute      // ListRobots shows an OFFLINE robot this long

	StepTimeout = 7 * time.Second // longest wait for another process: first message, Player start, robot joining
	StopTimeout = 3 * time.Second // longest wait for a clean stop before forcing it

	KeepaliveMinTime = 500 * time.Millisecond // gRPC drops clients that ping more often than this
)
