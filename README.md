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

User CLI commands:
| Command | Description |
|---|---|
| `list` |  Robots in the Cloud registry: `ONLINE`, `CONNECTING`, `IN_SESSION` or `OFFLINE`, with the last heartbeat |
| `connect <robot_id>` | Starts a session: the Cloud spawns a Player, then the User joins the robot and the Player |
| `forward\|backward\|left\|right [speed]` | Send command to the robot. Robot replies with a `command_ack` or `command_rejected` status |
| `stop` | Stop the robots |
| `send <text>` | Mock text send to the Player and the robot on the `status` topic |
| `peers` | Zenoh ids this node links to directly. |
| `disconnect` | Ends the session. Player stops and the robot disconnect from the triangle |
| `quit` | Disconnects then exits |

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

Command results go to stdout; every message a node receives is logged to stderr as JSON, e.g.
```text
recv robot/r1/command {"command": "forward", "speed": 0.5, "session_token": "...", "ts_ns": "..."}
```

To type commands without the log stream in the way, send stderr to a file and follow it in another terminal:
```bash
# launch terminal to type in command with:
python3 -m user.cli --user-id alice 2> user.log
# or in docker:
docker compose run --rm -T user 2> user.log
# Then in another terminal check player communication log from
tail -f user.log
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

`--advertise-host` is the address other nodes dial to reach this one. To run on separate machines, set it to each machine's reachable IP.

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

- Only one user can connect to a given robot at a time, forming the triangle with a Player spawned by the Cloud. Multiple read-only viewers are not supported yet.
- Player process should exist only with active sessions so it is not leaking. A Player is spawned when a User connects to an `ONLINE` robot, and ends automatically when the User disconnects, the User's Zenoh liveliness drops, or the Robot went `OFFLINE`.
- Multi-host deployments assume clocks are already synced via NTP. Heartbeat leases and liveliness timeouts use local timers, but message timestamps (`ts_ns`), and rejecting stale commands, compare clocks across machines.
