# Real-Time Robot Data Channel - Design

## Design Rules:
1. No lock during a network call
- except in grpc send from go routine (gRPC) is not safe. -> use timeout to release when crash
2. Timeouts on every outbound call
3. Use TTL leases for distributed locks


## 1. Overview
Real-time, 3-node peer-to-peer data channel connecting a **Robot** (edge simulated), a **Player** (dynamically spawned cloud worker), and a **User** (remote operator CLI/dashboard). A **Cloud Service** acts as the Control Plane to register robots, track health, and orchestrate the connection.

```bash
            gRPC (control plane)              gRPC (control plane)
   Robot ───────────────────────> Go Cloud <─────────────────────── User
   RobotStream                       │        ListRobots / ConnectToRobot / DisconnectFromRobot
   w/ Bearer <robot_id>              │                   w/ Bearer <user_id>
                                     │ stdio: spawn
                                     v 
                                  Player
   Robot <───────── Zenoh ─────────> Player <───────── Zenoh ─────────> User
          <────────────────────────── Zenoh ──────────────────────────>
                          (data-pane triangle, protected by session token)
```

## Control Plane vs. Data Plane
- Control Plane: Cloud Service in Go (grpc-go) + Protobuf. Every call has a deadline.
- Data Plane: Player, Robot and User in Python (grpcio + eclipse-zenoh). For 3 data channel P2P Pub/Sub mesh (Zenoh mode=peer) with protobuf.
- Multicast scouting and gossip are disabled: nodes reach to only the endpoints the cloud assign, so connections are direct.
- Transport Abstraction: pub/sub is implemented in internal PubSub/Transport interface.

## Robot Registration flow
Acquiring new registry has to be atomic, KEY = UUID.
```
             Register (new/fresh instance_id)
  [OFFLINE] ──────────────────────────────────> [ONLINE]
      ^                                           │   ^
      │ clean close /                             │   │ MeshReady timeout /
      │ heartbeat timeout                         │   │ spawn fail
      │                                ConnectTo  │   │
      │                                  Robot    v   │
       ────────────────────────────────────── [CONNECTING] 
      │                                           │
      │                                           │ MeshReadyAck(ok, robot_ep)
      │                                           v
       ────────────────────────────────────── [IN_SESSION]
               Disconnect / User liveliness drop ──> [ONLINE] (stop Player)
```
- Online status lives only in the Cloud registry (the source of truth for `ListRobots`).
- `robot/{id}/status` is a data-plane topic that exists per 3-way session.
- Liveness is a heartbeat lease (TTL = 3 x interval). Robot reconnects with the same `instance_id` keeps its session within TTL. Clean close marks it OFFLINE immediately without TTL.
- `RegisterRobotRequest` carries an `instance_id` (UUID): a different instance is rejected while there is a lease, and takes over once it expires.
- `CONNECTING` exists so no lock is held while waiting: `BeginConnect` claims the robot atomically (ONLINE -> CONNECTING) and releases the registry lock, then the Cloud spawns the Player and waits for `MeshReadyAck`. A concurrent `ConnectToRobot` sees `CONNECTING` and fails fast with `FAILED_PRECONDITION`.

## Connection Sequence
1. User -> Cloud: `ConnectToRobot(robot_id, user_id)`.
2. Cloud: ONLINE -> CONNECTING  and spawns player process, waits for report of its bound `player_ep` (stdout/pipe).
3. Cloud -> Robot: `StartMeshDirective(session_id, session_token, player_ep)`.
4. Robot: starts Zenoh node on port 0, notifies `player_ep`, sends `MeshReadyAck(session_id, success, robot_ep)`.
5. Cloud: waits for `MeshReadyAck` with a bounded timeout (`MeshReadyTimeout`, 7s). On failure: kills Player, rolls Robot back to ONLINE, returns error to User. On success: IN_SESSION, returns `(session_id, session_token, player_ep, robot_ep)` to User.
6. User: starts Zenoh node on port 0, dials `player_ep` and `robot_ep`. Triangle is formed.

## Deployment
- All components run in Docker containers via docker-compose.yaml on a shared bridge network. Players are spawned by PlayerManager as isolated subprocesses on dynamic ports.

## Failure Handling
- Cloud side heartbeat check: when the lease (`interval * 3`, interval sent in `RegisterRobotAck`) expires, the cloud marks the robot `OFFLINE` and destroys the player. User sees the player liveliness token drop, which is its signal that the session is over.
- Robot Watchdog: the robot reconnects with the same `instance_id`. If it has not reached the cloud for the same TTL, it executes `robot.stop()` and destroys its local comms. Both sides use one TTL, so they agree on when the session is offline.
- User declares a Zenoh liveliness token. If it drops, the Robot executes `robot.stop()` but keeps the session, and the Player exits. PlayerManager sees the exit and moves the Robot `IN_SESSION` -> `ONLINE`. Cloud owns the registry / session states.
- Reconnect: `RegisterRobotAck.session_id` is the session the cloud holds (single source of thruth).
- Publishers should not be blocked on slow subscribers. `sensor`/`processed` use Zenoh `CongestionControl.DROP`; `command` uses `BLOCK` + reliable. Subscriber callbacks never block (they run on Zenoh threads).

## Security
- Identity (who calls the control plane): every gRPC call carries `authorization: Bearer <token>`, verified by the cloud `Authenticator`. `MockAuth` treats the token as the caller id.
- `ConnectToRobot` gives a `session_id` + `session_token`. Robot rejects commands with a mismatched token, and `DisconnectFromRobot` requires it. For now we can use plaintext token. Production will need TLS on gRPC, or access control.

## Future (If have time)
- Check all `rg "NOTES: "`
- Scaling: scales horizontally via Kubernetes Deployment + LoadBalancer backed by etcd. PlayerManager -> K8sPlayerManager that spawns ephemeral Player Pods/microVMs per session (make sure no changes to core orchestration logic).
- Simulate dropped network
- Remote Players: if player runs in k8s pods, have to change python -> subprocess from stdout and process to gRPC callback to the cloud (`ReportPlayerReady(session_id, player_ep)`) and liveness via heartbeat.
- Player resource isolation: PlayerManager runs each Player in its own cgroup (v2: `memory.max`, `cpu.max`, `pids.max`.
- Multiple Users per Robot: one operator holding the token plus read-only viewers.
- Caching of robot states: Cache latest status and sensor payloads so newly connected Users see immediate state without waiting for the next subsequent data.
- Large Payloads / Video: Decouple onto WebRTC/RTP and allow packet drop.
- Check if protobuf saves latency here. Or JSON is enough.
- Does Clock being synchronized on same machine affect the perf results

# Message Spec
All payloads are using protobuf and decoded to JSON during display.

| Topic | Publisher | Subscriber(s) | Purpose |
| :--- | :--- | :--- | :--- |
| `robot/{id}/sensor` | Robot | Player, User | Raw sensor telemetry (1 Hz): `{"state": 25.5, "ts_ns": ...}` |
| `robot/{id}/command` | User | Robot | Control commands: `{"command": "forward" \| "stop", "session_token": "..."}` |
| `robot/{id}/processed` | Player | User | Analyzed data: `{"state": 25.5, "status": "normal", "ts_ns": ...}` |
| `robot/{id}/status` | Any | All | Lifecycle, acks, and User -> Player data: `{"source": "robot" \| "player" \| "user", "type": "...", "ts_ns": ...}`. A node never receives its own messages (Zenoh `Locality.REMOTE`). |
