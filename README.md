# Three Data Channel Communication

## Architectural Design
### Network
- The commands to robots, e.g., `stop`, `run`, requires ordered and reliable communication, so we use TCP-based (gRPC)
- For telemetry or video that have higher size and does not require ordering or delivery guarantee, we will use WebRTC
  - Check if webRTC really using UDP or use TCP as fallbacks.

### Assumptions:
#### Concurrency Control
- One robot can be connected to one player at a time
- Multiple users can subscribe to the same robot's sensor/streams
#### Lifecycle
- A player is created dynamically by the cloud when a user requests to connect to an online Robot
- A player process will be destroyed when robots disconnect OR all users disconnect (through configurable timeout)

### Local Test
- 3 Nodes run on a single host with Docker Compose and we simulate network latency with Docker bridge network
- 

## Additional Lists:
- Clock Synchronization
- Simulate dropped network

