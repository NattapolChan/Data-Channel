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
docker compose run --rm user --user-id user_1
```

**Demos** ([EXAMPLE.md](EXAMPLE.md)):
- A. Interactive: five terminals (Cloud, Player, robot, operator, log), each through docker
- B. No-Input closed loop: `make cloud && scripts/demo.sh`

The robot and Player logic in `examples/terrain.py` is a stand-in (terrain height under a robot on a track, a threshold "model"); the system is the data channel around it.

User CLI commands:
| Command | Description |
|---|---|
| `list` |  Robots in the Cloud registry: `ONLINE`, `CONNECTING`, `IN_SESSION` or `OFFLINE`, with the last heartbeat |
| `connect <robot_id>` | Starts a session as the controlling user: the Cloud spawns a Player, then the User joins the robot and the Player |
| `forward\|backward\|left\|right [speed]` | Send command to the robot, speed 0-1 (default 1). Robot replies with a `command_ack` or `command_rejected` status |
| `stop` | Stop the robot |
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

To type commands without the log stream in the way, send stderr to a file and `tail -f` it in another terminal (see [EXAMPLE.md](EXAMPLE.md)):
```bash
docker compose run --rm -T user --user-id user_1 2> user_1.log   # or: python3 -m user.cli --user-id user_1 2> user_1.log
```

## Running each part separately (no Docker)
Requires Python >= 3.11, Go >= 1.26 and `protoc`:
```bash
python3 -m pip install -r requirements.txt
go install google.golang.org/protobuf/cmd/protoc-gen-go@v1.36.12
go install google.golang.org/grpc/cmd/protoc-gen-go-grpc@v1.6.2
make proto cloud
```

Each in its own terminal, from the repo root:
```bash
# Cloud Server / PlayerManager
./bin/cloud --listen :50051 --advertise-host 127.0.0.1

# Robot
python3 -m robot.agent --robot-id r1 --cloud 127.0.0.1:50051 --advertise-host 127.0.0.1

# User
python3 -m user.cli --user-id user_1 --cloud 127.0.0.1:50051
```

`--advertise-host` is the address other nodes dial to reach this one. To run on separate machines, set it to each machine's reachable IP.

## Tests

```bash
make test        # both
make test-go     # Go control plane
make test-py     # all Python tests

python3 -m pytest tests/unit          # robot and Player logic on an in-memory bus (no network)
python3 -m pytest tests/integration   # real Zenoh triangle and a real Player process, with a fake cloud
python3 -m pytest tests/e2e           # real Go cloud + robot + CLI processes: full session, duplicate robot, user crash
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
├── robot/           # robot edge process: control stream, session (token, stale check, deadman)
├── examples/        # stand-in robot (JetBot-style API) and Player model; swap for real ones
├── user/            # operator CLI
├── pkg/             # shared logic: PubSub interface, config, auth
├── proto/           # control.proto (gRPC) and messages.proto (data plane)
├── scripts/
├── bench/
├── tests/           # unit/, integration/, e2e/ (Go tests sit next to the Go code)
└── docker-compose.yaml
```

## Assumptions

- One user per robot at a time: only that user gets the `session_token`, so only it can command the robot, and it forms the triangle with a Player spawned by the Cloud. A second `connect` to the same robot is refused (`FAILED_PRECONDITION`).
- Player process should exist only with active sessions so it is not leaking. A Player is spawned when a User connects to an `ONLINE` robot, and ends automatically when the User disconnects, the User's Zenoh liveliness drops, the Player can't reach the Robot for `ROBOT_LOSS_GRACE_S`, or the Robot went `OFFLINE`.
- Multi-host deployments assume clocks are already synced via NTP. Heartbeat leases and liveliness timeouts use local timers, but message timestamps (`ts_ns`) and rejecting stale commands, have to compare with clocks across machines.
