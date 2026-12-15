# Real-Time Robot Data Channel - Design

## 1. Overview
Real-time, 3-node peer-to-peer data channel connecting a **Robot** (edge simulated), a **Player** (dynamically spawned cloud worker), and a **User** (remote operator CLI/dashboard). A **Cloud Service** acts as the Control Plane to register robots, track health, and orchestrate the connection.

```bash
          Control Plane (gRPC)
   Robot <---> Cloud Service <---> User
                    | (spawns)
                    v
              Player (Cloud)
                 /     \
       Data     /       \     Data
      (PubSub) /         \   (PubSub)
              /           \
           Robot <------> User
```

## Control Plane vs. Data Plane
- Control Plane: gRPC + Protobuf.
- Data Plane: Triangle P2P Pub/Sub mesh (Zenoh mode=Peer) with Protobuf.
- Transport Abstraction: pub/sub is implemented in internal PubSub/Transport interface

## Deployment
- All components run in Docker containers via docker-compose.yml on a shared bridge network. Players are spawned by PlayerManager as isolated goroutines/subprocesses.


## Failure Handling, Backpressure & Safety
- Cloud Heartbeat: If now - lastHeartbeat > 3 * interval, the Cloud Service marks the robot OFFLINE, cancels the Player's context.Context, take down process resources, and publishes a disconnect event on robot/{id}/status.
- Robot Watchdog: If the Robot loses its Control Plane heartbeat with the Cloud Service for > T seconds, it executes robot.stop() and destroy its local mesh node. (support on robot stop)
- Non-Blocking Backpressure: Publishers should not be blocked on slow subscribers. Sensor streams use bounded queues with a drop-oldest policy, and use strict timeouts.

## Security
- uses plain transport for local, change to ConnectToRobot handshake with a `session_id` and `session_token` (placeholder) so token verification can be added.

## Future (If have time)
- Scaling: scales horizontally via Kubernetes Deployment + LoadBalancer backed by etcd. PlayerManager -> K8sPlayerManager that spawns ephemeral Player Pods/microVMs per session (make sure no changes to core orchestration logic).
- Caching of robot states: Cache latest status and sensor payloads so newly connected Users see immediate state without waiting for the next subsequent data.
- Large Payloads / Video: Decouple onto WebRTC/RTP and allow packet drop.

# Message Spec
| Topic | Publisher | Subscriber(s) | Purpose |
| :--- | :--- | :--- | :--- |
| `robot/{id}/sensor` | Robot | Player, User | Raw sensor telemetry (1 Hz): `{"state": 25.5, "ts_ns": ...}` |
| `robot/{id}/command` | User | Robot | Control commands: `{"command": "forward" \| "stop", "session_token": "..."}` |
| `robot/{id}/processed` | Player | User | Analyzed data: `{"state": 25.5, "status": "normal", "ts_ns": ...}` |
| `robot/{id}/status` | Any | All | Lifecycle, acknowledgments, and disconnect events |
