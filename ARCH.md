# Real-Time Robot Data Channel - Architecture

## Design Rules
1. No shared Cloud lock during network I/O
2. Every wait is bounded: Player start and triangle mesh setup have timeouts. A stream must register within `RegisterTimeout`.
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

Every node in data-plane connects only to the endpoints Cloud assigns. We assume that this connection is not blocked / is discoverable.

We use Go for the control-plane (better concurrency control, strict type), Python for the data-plane (official Zenoh bindings).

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
3. Player: opens Zenoh listener on port 0 (OS picks a free port), and uses the port from OS in `player_ep = tcp/<advertise_host>:<port>` on `PlayerStream`.
4. Cloud -> Robot: `StartMesh(session_id, session_token, player_ep)`.
5. Robot: opens its own listener on port 0, connect to `player_ep`, and replies `MeshReadyAck(ok, robot_ep)`.
6. Cloud: IN_SESSION, returns `(session_id, session_token, player_ep, robot_ep)`.
7. User: reach to both `player_ep` and `robot_ep` and wait for both liveliness token

Any failure during connection revert everything back and delete the session

Why `PlayerStream` instead of just watching the child process: the Cloud does see a local Player exit, but the stream also carries the Player's endpoint, proves it is the Player this session spawned (spawn token), and lets the Player notice the Cloud dying and exit. Most importantly it works unchanged when Players run on other machines (Kubernetes Pods), where there is no child process to watch.

**Watchers.** `WatchRobot(robot_id)` returns the running session's `player_ep` and `robot_ep`, but no `session_token`. A watcher joins the same topics, so every subscriber gets every message, but the robot rejects any command from it. It declares no `alive/user` token, so it coming or going never stops the robot or the Player, and it leaves when the Player's token drops.

## 5. Failure Handlings (some examples)
| Cases | Detection | Recovery / Response / Protection |
|---|---|---|
| User crashes | Robot and Player: `alive/user` drops | Robot stops. Player exits -> `PlayerStream` ends -> Cloud ends the session -> robot leaves the P2P session, state changes from IN_SESSION -> ONLINE. |
| Player crashes | Cloud: `PlayerStream` ends | Cloud ends the session. User sees `alive/player` drop and leaves the session |
| Robot disconnects / loses power | Cloud: TTL lease expires | robot state in the Cloud's registry -> OFFLINE, Player stop, User sees Robot and Player liveness drop. |
| Robot cut off from the Cloud > TTL | Cloud: TTL lease expires. Robot: watchdog timeout | Cloud: OFFLINE + stop Player. Robot: disconnect the P2P session and stops. |
| Robot reconnects, but Cloud already removed the session | Robot: comparing `RegisterRobotAck.session_id` with new session id | robot disconnect the stale P2P session. |
| Command delayed by TCP retransmission (after recover from outage) | Robot: `ts_ns` older than `MAX_COMMAND_AGE_S`| reject the commands |
| Cloud crashes | Everyone: lost grpc liveness check | Registry is in memory: all sessions end, robots re-register when returns. |

## 6. Security
- User + Robot Identity: every gRPC call carries `authorization: Bearer <token>`, checked by the Cloud `Authenticator`. `MockAuth` now use the token as the caller id (mocked), and a robot may only register as itself.
- Session token: `ConnectToRobot` returns a random `session_token`. The robot rejects commands without it. It is redacted from logs.
- Watchers get no token, but with no Zenoh access control a malicious watcher could subscribe to `command` and read it. Zenoh ACLs per session would close this.
- Spawn token: each Player gets a one-time token by environment variable, so no one else can register as that session Player.
- gRPC and Zenoh are in plaintext. Anyone on the network path can read or steal the session token. We need to add TLS to gRPC and Zenoh.

## 7. Deployment
- Docker Compose on one bridge network. Players are child processes of the Cloud, so they share its container limits (`mem_limit 512m`, `cpus 1`, `pids_limit 4096`).
- Each node binds port 0 and advertises `ADVERTISE_HOST:port`; the Cloud only relays endpoints.

## 8. Future
- Scale out: one Kubernetes Pod per Player. Registry has to be in distributed KV storage.
- Large payloads / video: Zenoh can carry it as encoded frames need a separate topics.
- Last-value cache for `status`, so a watcher joining mid-session sees the current state at once.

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
