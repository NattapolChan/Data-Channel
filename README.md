# Three Data Channel Communication

A real-time, 3-node P2P data channel between:
1. **Robot** (edge simulator)
2. **Player** (cloud worker spawned per session)
3. **User** (operator CLI).

Managed by a Go **Cloud Service** (control plane).

Architecture diagram:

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

## Mechanism

1. When robot starts, it registers with the Cloud, then sends a heartbeat every `HeartbeatInterval`. The Cloud keeps the connection open and tracks the robot's status: `ONLINE`, `CONNECTING`, `IN_SESSION`, or `OFFLINE` after `HeartbeatTTL` without a heartbeat.
2. User connected to Cloud can `list` to show the robots, and `connect <robot_id>` to request the Cloud for a connection session to the robots.
3. The Cloud then spawns a Player for the session. Player opens its own pub/sub server (a Zenoh peer) and reports its address to the Cloud.
4. The robot and the User join the pub/sub p2p mesh. The Cloud sends the Player's address to the robot, which opens its own pub/sub server and connects to the Player. The User then gets both addresses, opens its own, and connects to both.
5. Each one publishes and subscribes directly to the peers. This data never passes through the Go Cloud.

Topics and payloads are in the [message spec](ARCH.md#message-spec), and the full design is in [ARCH.md](ARCH.md).

## Quick start (Docker)
```bash
# 1. Cloud Service + one simulated robot (robot r1 setup together with the same docker)
docker compose up --build cloud robot

# 2. In another terminal: the interactive User CLI
docker compose run --rm user --user-id user_1
```

**Demos** ([EXAMPLE.md](EXAMPLE.md)):
We have two example demos:
- A. Scripted: one terminal, no input needed, `make proto cloud && scripts/demo.sh`
- B. Interactive: manual User CLI input, with five terminals (Cloud, Player, robot, user prompt, user log) through docker. See [EXAMPLE.md](EXAMPLE.md) for step-by-step.

Both use the mock robot and Player logic in `examples/terrain.py`. The core knows only the robot interface defined in `pkg/plugin.py`.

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

To type commands without the log stream in the way, we can send the log to a file and `tail -f` it in another terminal (see [EXAMPLE.md](EXAMPLE.md)):
```bash
mkdir logs
docker compose run --rm -T user --user-id user_1 2> logs/user_1.log   # or: python3 -m user.cli --user-id user_1 2> logs/user_1.log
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
scripts/outage.sh 1   # the session continues
scripts/outage.sh 8   # the session ends, and the robot registers again

# Data-plane latency. Tested with both local and through emulated link. 
make bench

# Concurrent test, N robots + N users connecting at the same time
python3 -m bench.scale --sessions 10,50,100
python3 -m bench.scale --sessions 150 --at-once 50   # more sessions, connecting 50 at a time

# Control plane only: thousands of heartbeating robots against one Cloud
python3 -m bench.control_load --robots 1000,5000,10000
```

## Latency benchmark (Data Plane side)

Benchmark with `make bench`. The reported number is one way latency, following [Zenoh paper](https://arxiv.org/pdf/2303.09419). We compare:
- TCP: the network and Python
- bare Zenoh: the same Zenoh config as our nodes
- our e2e implementation: PubSub interface + Protobuf + logging message

Each cell is the median p50 / p99.
Local:

| payload | raw TCP | bare Zenoh | ours, log off | ours |
|---|---|---|---|---|
| 64 B | 13 / 97 us | 106 / 518 us | 116  / 167 us | 146 / 230 us |
| 1 KiB | 14 / 47 us | 116 / 697 us | 119 / 247 us | 155 / 762 us |
| 64 KiB | 62 / 107 us | 151 / 318 us | 233 / 409 us | 417 / 703 us |
| 1 MiB | 575 / 1577 us | 1.1 / 2.2 ms | 3.6 / 11.1 ms | 6.9 / 10.3 ms |

Emulated link (~4G Wifi) (`tc netem`, each way: 25 ms with 5 ms jitter, 20 Mbit/s):

| payload | raw TCP | bare Zenoh | ours, log off | ours |
|---|---|---|---|---|
| 64 B | 25.8 / 30.1 ms | 26.6 / 31.8 ms | 27.5  / 32.0 ms | 27.4 / 32.6 ms |
| 1 KiB | 26.6 / 44.6 ms | 27.0 / 40.8 ms | 27.3 / 33.7 ms | 27.1 / 32.8 ms |
| 64 KiB | 56.0  ms | 56.4  ms | 56.4 ms | 57.2 ms |
| 1 MiB | 733.4 ms | 739.9  ms | 733.5 ms | 755.6  ms |

With added emulated network link, the additional latency from the implementation is small compared to the network delay limit itself.

## Scalability

- Each robot has its own topics (`robot/{id}/...`), and each session has its own Player and its own triangle, so sessions don't share traffic. The Go Cloud only carries control messages.
- For scaling up, we need to run each Player in its own Kubernetes Pod, and move the registry to a shared store (e.g., etcd) so there can be more than one Cloud ([ARCH.md](ARCH.md#8-future)).

## Error handling and resource management

- Failed connect: every step has a timeout. If the Player or the robot fails, the User gets an error, the Player is stopped, and the robot is free again.
- Crashes: the robot stops its motors by itself when it loses the User. The Cloud ends the session and stops the Player, so no process is left leaking resource.
- Network drops: a session survives a short drop (1s in our Docker tests). A longer one ends it, and the robot registers again when the network is back. Move commands that arrive late are rejected.
- Cleanup: Player gets `SIGTERM`, then `SIGKILL` after `StopTimeout`.

All cases are in the [failure table](ARCH.md#5-failure-handling). To try them, see [EXAMPLE.md](EXAMPLE.md#c-failure-handling).

## Security

- Every gRPC call needs a bearer token, and a robot can only register as itself. The token check now is a mock (`MockAuth`) behind the `Authenticator` interface.
- Each one has a token, and the robot rejects commands without it. Each Player registers with its own one-time token.
- Right now gRPC and Zenoh are not encrypted, so this needs a trusted network. We need to add TLS on both gRPC and Zenoh.

More in [ARCH.md](ARCH.md#6-security).

## Repository layout

```text
.
├── cloud_service/   # Go control plane (gRPC server, registry, PlayerManager) + player.py process
├── robot/           # robot edge process: control stream, session (token, stale check, deadman)
├── examples/        # stand-in robot (JetBot-style API) and Player model; swap here for real ones
├── user/            # operator CLI
├── pkg/             # shared logic: PubSub interface, config, auth
├── proto/           # control.proto (gRPC) and messages.proto (data plane)
├── scripts/
├── bench/
├── tests/           # unit/, integration/, e2e/ (Go tests sit next to the Go code)
└── docker-compose.yaml
```

Only `examples/` and `MockAuth` are mocks, and the core never imports `examples/`. How the parts are kept separate: [ARCH.md](ARCH.md#code-separation).

## Assumptions

- One user per robot at a time: only that user gets the `session_token`, so only it can command the robot, and it forms the triangle with a Player spawned by the Cloud. A second user `connect` to the same robot is refused (`FAILED_PRECONDITION`).
- Player process should exist only with active sessions so it is not leaking. A Player is spawned when a User connects to an `ONLINE` robot, and the session ends automatically when the User disconnects, the User's Zenoh liveliness drops, the Player can't reach the Robot for `ROBOT_LOSS_GRACE_S`, or the Robot went `OFFLINE`.
- Since the network can drop, a session is not ended right away. It stays open until the robot's heartbeat lease (`HeartbeatTTL`) runs out.
- Multi-host deployments assume clocks are already synced via NTP. Heartbeat leases and liveliness timeouts use local timers, but message timestamps (`ts_ns`) and rejecting stale commands, have to compare with clocks across machines.
- Messages are small. Large streaming data, such as images frames, would need their own separate topic.
