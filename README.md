# Three Data Channel Communication

## Architectural Design
### Network
- Control plane (register, heartbeat, list, connect) uses gRPC over TCP: ordered, reliable, with deadlines.
- Data plane (`sensor`, `command`, `processed`, `status`) uses a Zenoh peer-to-peer mesh with direct Robot-Player-User links. Commands are reliable; telemetry drops stale samples under congestion.
- Large payloads such as video are out of scope (future: WebRTC).

### Assumptions:
#### Concurrency Control
- One session per robot at a time: one Player and one User (operator) holding the `session_token`
- Multiple read-only viewers per robot are future work
#### Lifecycle
- A player is created dynamically by the cloud when a user requests to connect to an online Robot
- A player process is destroyed when the robot goes offline, the user disconnects, or the user's liveliness token drops

### Local Test
- 3 Nodes run on a single host with Docker Compose and we simulate network latency with `tc netem` on the Docker bridge network (requires `cap_add: NET_ADMIN`)

## Additional Lists:
- Clock Synchronization
- Simulate dropped network
