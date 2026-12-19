# Real-Time Robot Data Channel - Architecture

## Design Rules
1. No shared Cloud lock during network I/O
2. Every wait is bounded: registering, starting a Player and joining the triangle each get at most `StepTimeout`.
3. TTL Leases for active session: Robot liveness and session are TTL leases, so a crashed session will eventually get cleaned up.
4. One owner per resource: The Cloud owns sessions and Players. On every connect or reconnect `RegisterRobotAck.session_id` tells the robot which session the Cloud holds.

## 1. Overview
- **Robot** (edge, simulated)
- **Player** (cloud worker, one process per session)
- **User** (operator CLI)
- **Cloud Service** (Go): registry of robots, sessions, and Player lifecycle. It is isolated from data-plane

```text
            gRPC (control plane)              gRPC (control plane)
   Robot ───────────────────────> Go Cloud <─────────────────────── User
   RobotStream                       │ ^      ListRobots / ConnectToRobot / DisconnectFromRobot
   w/ Bearer <robot_id>              │ │                 w/ Bearer <user_id>
                     spawn (process) │ │ gRPC PlayerStream: register w/ <spawn_token>
                                     v │
   Robot <───────── Zenoh ─────────> Player <───────── Zenoh ─────────> User
          <────────────────────────── Zenoh ──────────────────────────>
                          (data-plane triangle, w/ <session_token>)
```

## 2. Control Plane vs Data Plane

| | Control plane | Data plane |
|---|---|---|
| Connection | Cloud <-> Robot, User, Player | Robot <-> Player <-> User |
| Transport | gRPC (HTTP/2 over TCP) | Zenoh peer mode, TCP links |
| Encoding | Protobuf (`proto/control.proto`) | Protobuf (`proto/messages.proto`) |
| For | register, heartbeat, list, connect, disconnect, session setup | sensor, processed, command, status |

Every node in data-plane connects only to the endpoint the Cloud assigns. We assume that this connection is reachable.

We use Go for the control-plane (better concurrency control, strict type), Python for the data-plane (official Zenoh bindings).

### Code separation
- gRPC (`proto/control.proto`) isolates Go Cloud (robots, sessions, Player processes) from the Python data-plane. The two parts are not tightly coupled. The Go code has no Zenoh and cannot see sensor data or commands.
- Robot, Player and User never import each other. They share only `pkg/`.
- Mocked scenario: robot, terrain and Player's check (`examples/terrain.py`), and authentication (`MockAuth` in `cloud_service/auth.go`, behind the `Authenticator` interface).

## 3. Robot Registration and Liveness
Registry entries maintain `robot_id` under one mutex. Each robot process generates a UUID `instance_id` at startup, which we can distinguish a reconnect session from a duplicate session.

```text
             Register (new/fresh instance_id)
  [OFFLINE] ──────────────────────────────────> [ONLINE]
      ^                                           │   ^
      │ clean close /                             │   │ MeshReady timeout /
      │ heartbeat timeout                         │   │ Player start/register fail
      │                                ConnectTo  │   │
      │                                  Robot    v   │
       ────────────────────────────────────── [CONNECTING]
      │                                           │
      │                                           │ MeshReadyAck(ok, robot_ep)
      │                                           v
       ────────────────────────────────────── [IN_SESSION]
               Disconnect / Player exit ──> [ONLINE] (stop Player)
```

- TTL and leases exact numbers are in `cloud_service/config.go`.
- The robot holds one `RobotStream` each and sends a heartbeat every `HeartbeatInterval` seconds.
- The Cloud lease is `HeartbeatTTL`. A sweeper marks robots OFFLINE every `SweepInterval`.
- A clean close marks the robot OFFLINE immediately without waiting for the TTL.
- An OFFLINE robot is dropped from the registry after `OfflineRetention`, so the registry doesn't grow with every robot id ever seen.
- We add `CONNECTING` state to avoid lock contention in the registry.

### Three liveness signals, three questions
| Signal | Between | Check |
|---|---|---|
| gRPC keepalive | adjacent TCP hops | "this connection is dead?" |
| Heartbeat lease | Robot -> Cloud | "this robot alive and still own the session?" |
| Zenoh liveliness tokens | peers in a session | "is the session peer still online?" |

## 4. Connection Sequence
1. User -> Cloud: `ConnectToRobot(robot_id)`
2. Cloud: ONLINE -> CONNECTING and spawns a Player process
3. Player: opens Zenoh listener on port 0 (OS picks a free port), and uses the port from OS in `player_ep = tcp/<advertise_host>:<port>` on `PlayerStream`.
4. Cloud -> Robot: `StartMesh(session_id, session_token, player_ep)`.
5. Robot: opens its own listener on port 0, connect to `player_ep`, and replies `MeshReadyAck(ok, robot_ep)`.
6. Cloud: IN_SESSION, returns `(session_id, session_token, player_ep, robot_ep)`.
7. User: reach to both `player_ep` and `robot_ep` and wait for both liveliness token

Any failure during connection revert everything back and delete the session


## 5. Failure Handlings (some examples)
| Cases | Detection | Recovery / Response / Protection |
|---|---|---|
| User crashes | Robot and Player: `alive/user` drops | Robot stops. Player exits -> `PlayerStream` ends -> Cloud ends the session -> robot leaves the P2P session, state changes from IN_SESSION -> ONLINE. |
| Player crashes | Cloud: `PlayerStream` ends | Cloud ends the session. User sees `alive/player` drop and leaves the session |
| Robot disconnects / loses power | Cloud: TTL lease expires | robot state in the Cloud's registry -> OFFLINE, Player stop, User sees Robot and Player liveness drop. |
| Robot <-> Player link down (both still reach the Cloud) | Player: `alive/robot` drops | Zenoh redials. If the robot isn't back within `ROBOT_LOSS_GRACE_S`, the Player exits and the Cloud ends the session. |
| Robot cut off from the Cloud > TTL | Cloud: TTL lease expires. Robot: watchdog timeout | Cloud: OFFLINE + stop Player. Robot: disconnect the P2P session and stops. |
| Robot reconnects, but Cloud already removed the session | Robot: comparing `RegisterRobotAck.session_id` with new session id | robot disconnect the stale P2P session. |
| Command delayed by TCP retransmission (after recover from outage) | Robot: `ts_ns` older than `MAX_COMMAND_AGE_S`| reject the commands |
| Cloud crashes | Everyone: lost grpc liveness check | Registry is in memory: all sessions end, robots re-register when returns. |

## 6. Security
- User + Robot Identity: every gRPC call carries `authorization: Bearer <token>`, checked by the Cloud `Authenticator`. `MockAuth` now use the token as the caller id (mocked), and a robot may only register as itself.
- Session token: `ConnectToRobot` returns a random `session_token`. The robot rejects commands without it. It is redacted from logs.
- Spawn token: each Player gets a one-time token by environment variable, so no one else can register as that session Player.
- gRPC and Zenoh are in plaintext. Anyone on the network path can read or steal the session token. We need to add TLS to gRPC and Zenoh.

## 7. Deployment
- Docker Compose on one bridge network. Players are child processes of the Cloud, so they share its container limits (`mem_limit 512m`, `cpus 1`, `pids_limit 4096`).

## 8. Future
- Scale out: one Kubernetes Pod per Player. Registry has to be in distributed KV storage.
- Large payloads / video: Zenoh can carry it as encoded frames need a separate topics.

## Message Spec
| Topic | Publisher | Subscriber(s) | Payload (logged as JSON) |
| :--- | :--- | :--- | :--- |
| `robot/{id}/sensor` | Robot | Player, User | `SensorData {"state": 25.5, "ts_ns": "..."}` |
| `robot/{id}/command` | User | Robot | `Command {"command": "forward", "speed": 0.5, "session_token": "<redacted>", "ts_ns": "..."}`. `command` is `forward`, `backward`, `left`, `right` or `stop`. The token is redacted only in logs. |
| `robot/{id}/processed` | Player | User | `ProcessedData {"state": 30.7, "status": "warning", "ts_ns": "..."}`. `status` is `normal` or `warning`. `ts_ns` is copied from the sensor message. |
| `robot/{id}/status` | Any | All | `StatusEvent {"source": "robot", "type": "command_ack", "detail": "forward", "ts_ns": "..."}`, types below. A node never receives its own messages (Zenoh `Locality.REMOTE`). |

`ts_ns` is UTC nanoseconds (`int64`, which Protobuf prints as a string in JSON).

`status` events:
| source | type | detail | When |
|---|---|---|---|
| robot | `command_ack` | command, e.g. `forward` | command accepted |
| robot | `command_rejected` | reason: `invalid session token`, `stale command`, `invalid speed x`, `unknown command 'x'` | command refused |
| player | `stats` | `processed=42` | every 7s (`PLAYER_STATUS_PERIOD_S`) |
| user | `data` | free text | CLI `send <text>` |
