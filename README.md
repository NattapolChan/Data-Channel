# Three Data Channel Communication

A real-time, 3-node P2P data channel between:
1. **Robot** (edge simulator)
2. **Player** (cloud worker spawned per session)
3. **User** (operator CLI).
Managed by a Go **Cloud Service** (control plane).

Architecture Diagrams is as follow:

```text
            gRPC (control plane)               gRPC (control plane)
   Robot ─────────────────────────> Go Cloud <───────────────────────── User
   RobotStream                       │  ^     ListRobots / Connect / Disconnect
   (Bearer <robot_id>)               │  │     (Bearer <user_id>)
                     spawn (process) │  │ PlayerStream (register w/ <spawn_token>)
                                     v  │
   Robot <───────── Zenoh ─────────> Player <───────── Zenoh ─────────> User
          <────────────────────────── Zenoh ──────────────────────────>
                  (data-plane triangle, Protobuf over Zenoh)
```

See [ARCH.md](ARCH.md) for the full design

## Quick start (Docker)
```bash
# 1. Cloud Service + one simulated robot (r1)
docker compose up --build cloud robot

# 2. In another terminal: the interactive User CLI
docker compose run --rm user
```

Example of the commands in CLI:
```text
> list
r1      ONLINE  last heartbeat 0.4s ago
> connect r1
connected to r1 (session 3f2a...)
> forward 0.5
> stop
> send hello player
> disconnect
> quit
```

Every node logs out the msg it receives:
```text
# E.g.,
recv robot/r1/command {"command": "forward", "speed": 0.5, "session_token": "...", "ts_ns": "..."}
```

## Running each part separately (no Docker)
Requires python >= 3.11
```bash
python3 -m pip install -r requirements.txt
make proto cloud
```

Each in its own terminal, from the repo root:
```bash
# Cloud Server / PlayerManager
./bin/cloud --listen :50051 --advertise-host 127.0.0.1

# Robot
python3 -m robot.agent --robot-id r1 --cloud 127.0.0.1:50051 --advertise-host 127.0.0.1

# User
python3 -m user.cli --user-id alice --cloud 127.0.0.1:50051
```

`--advertise-host` also supports process on different machine than where robot/user are at.

## Tests

```bash
make test        # both
make test-go     # Control Plane: registry, server, PlayerManager (with -race)
make test-py     # Data Plane: robot/player/user logic, Player process, Zenoh triangle, and e2e
```

## Failure and performance scripts

```bash
# Simulate Network Drop (uses tc netem in the robot container)
scripts/outage.sh 2.5

# Data-plane latency benchmark
make bench

# Concurrent test, N robots + N users connecting at the same time
python3 -m bench.scale --sessions 5,10,25,50

# Control plane only: thousands of heartbeating robots against one Cloud
python3 -m bench.control_load --robots 1000,5000,10000
```

## Repository layout

```text
.
├── cloud_service/   # Go control plane (gRPC server, registry, PlayerManager) + player.py process
├── robot/           # robot simulator + edge process
├── user/            # operator CLI
├── pkg/             # shared logic: PubSub interface, config, auth
├── proto/           # control.proto (gRPC) and messages.proto (data plane)
├── scripts/
├── bench/
├── tests/
└── docker-compose.yaml
```

## Assumptions

- One one user can connect to a given robot at a time, and form the triangle mesh session with Player (spawned from cloud). We do not support multiple read-only Player viewers for now.
- Player process should exist only with active sessions so it is not leaking. A Player is spawned when a User connects to an `ONLINE` robot, and ends automatically when the User disconnects, the User's Zenoh liveliness drops, or the Robot went `OFFLINE`.
- Multi-host deployments assume clocks are already synced via NTP. Heartbeat leases and liveliness timeouts use local timers, but message timestamps (`ts_ns`) and rejecting stale commands require cross machine timers.
