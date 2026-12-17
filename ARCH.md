# Real-Time Robot Data Channel - Architecture

## Design Rules
1. No lock during network I/O
2. Timeout on every network wait: Every RPC, stream handshake and Player start has a timeout.
3. Leases for in-flight session: Robot liveness and session are TTL leases, so a crash session will eventually get cleaned up.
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

Every node in data-plane connects only to the endpoints Cloud assings. We assume that this connection is not blocked / is discoverable.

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

- TTL and leases exact numbers are in `cloud_service/config.go`
- The robot holds one `RobotStream` each and sends a heartbeat every `HeartbeatInterval` seconds.
- The Cloud lease is `HeartbeatTTL`. A sweeper marks robots OFFLINE every `SweepInterval`.
- A clean close marks the robot OFFLINE immediately without waiting for the TTL.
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
3. Player: binds Zenoh on port 0 (dynamically discovered), and registers its endpoint on `PlayerStream`.
4. Cloud -> Robot: `StartMesh(session_id, session_token, player_ep)`.
5. Robot: binds Zenoh on port 0 and send the acknowledgement `MeshReadyAck(ok, robot_ep)`.
6. Cloud: IN_SESSION, returns `(session_id, session_token, player_ep, robot_ep)`.
7. User: check the Player and the robot, waits for both liveliness tokens.

Any failure during connection rolls everything back: stop the Player, `StopMesh`, and send an error code to User.

## 5. Failure Handlings (some examples)
| Cases | Detection | Recovery / Response |
|---|---|---|
| User crashes | Robot and Player: `alive/user` drops | Robot stops. Player exits -> `PlayerStream` ends -> Cloud ends the session -> robot leaves the P2P session, state changes from IN_SESSION -> ONLINE. |
| Player crashes | Cloud: `PlayerStream` ends immediately | Cloud ends the session. User sees `alive/player` drop and leaves the session |
| Robot disconnects / loses power | Cloud: lease expires | robot -> OFFLINE, Player stopped, User sees robot and Player drop. |
| Robot cut off from the Cloud > TTL | Both sides by timer, no message needed. Cloud: lease expires. Robot: watchdog fires | Cloud: OFFLINE + stop Player. Robot: leaves the P2P session and stops. |
| Robot reconnects, but the Cloud already ended its session (`StopMesh` lost, or the lease expired before the watchdog fired) | Robot, from `RegisterRobotAck.session_id` | Ack's `session_id` != the robot's session -> robot leaves the stale P2P session. |
| Command delayed by retransmits | Robot: `ts_ns` older | Rejected as "stale"; `stop` is always accepted. |
| Cloud crashes | Everyone | Registry is in memory: all sessions end, robots re-register when it returns. |

## 6. Security
- User + Robot Identity: every gRPC call carries `authorization: Bearer <token>`, checked by the Cloud `Authenticator`. `MockAuth` now use the token as the caller id (mocked), and a robot may only register as itself.
- Session token: `ConnectToRobot` returns a random `session_token`. The robot rejects commands without it.
- Spawn token: each Player gets a one-time token by environment variable, so no one else can register as that session Player.
- gRPC and Zenoh are in plaintext. Anyone on the network path can read or steal the session token. We need to add TLS to gRPC and Zenoh.

## 7. Deployment
- Docker Compose on one bridge network. Players are child processes of the Cloud, so they share its container limits (`mem_limit 512m`, `cpus 1`, `pids_limit 4096`).
- Each node binds port 0 and advertises `ADVERTISE_HOST:port`; the Cloud only relays endpoints.

## 8. Future
- Scale out: one Kubernetes Pod per Player (the `Players` interface and `PlayerStream` already allow it; the Player dials the Cloud wherever it runs). Registry in etcd, whose leases map to our heartbeat TTL, so Cloud replicas can restart without losing sessions.
- NAT: robots on cellular can't accept inbound links. Add a Zenoh router or a TURN-style relay.
- Large payloads / video: Zenoh can carry it as encoded frames (e.g. H.264) on its own `robot/{id}/video` topic with `DROP`, plus Zenoh priorities so commands go ahead of frames and a UDP/QUIC link to avoid TCP head-of-line blocking. WebRTC/RTP only if we need browser clients, adaptive bitrate or NAT traversal built in.
- Observers: read-only sessions and last-value cache for `status`.

## Message Spec
| Topic | Publisher | Subscriber(s) | Payload (logged as JSON) |
| :--- | :--- | :--- | :--- |
| `robot/{id}/sensor` | Robot | Player, User | `SensorData {"state": 25.5, "ts_ns": ...}` |
| `robot/{id}/command` | User | Robot | `Command {"command": "forward" or "stop", "speed": 0.5, "session_token": "...", "ts_ns": ...}` |
| `robot/{id}/processed` | Player | User | `ProcessedData {"state": 25.5, "status": "normal" or "warning", "ts_ns": ...}` |
| `robot/{id}/status` | Any | All | `StatusEvent {"source": ..., "type": ..., "detail": ..., "ts_ns": ...}`, types below. A node never receives its own messages (Zenoh `Locality.REMOTE`). |

`status` events:
| source | type | detail | When |
|---|---|---|---|
| robot | `command_ack` | command, e.g. `forward` | command accepted |
| robot | `command_rejected` | reason: `invalid session token`, `stale command`, `unknown command 'x'` | command refused |
| player | `ready` | | Player sees the User join |
| user | `data` | free text | CLI `send <text>` |
