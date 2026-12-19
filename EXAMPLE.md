# Demo

Demo scenario: A robot drives along a track with a hill. Once a second, its sensor reads the ground height (`state`). The Player marks each reading `normal`, or `warning` if it is above 30. The operator sees the warning and backs the robot down the hill.

| Step | Connection Sequences |
|---|---|
| `connect r1` | The Cloud starts a Player, then robot, Player and User link directly to each other |
| Every second | Robot -> Player and User: sensor reading. Player -> User: the same reading with its status |
| `send hello player` | User -> Player and robot: data |
| `forward`, `stop`, `backward` | User -> robot: commands. The robot moves and replies with `command_ack` |
| `disconnect` | The Player exits and the robot is free (`ONLINE`) again |

The robot, the hill and the Player's check are mocks in `examples/terrain.py`.

Every node logs each message it receives as `<node>[<id>] recv <topic> <message>`.

There are two ways to run it:
- [A. Scripted](#a-scripted-demo-one-terminal): one command, all logs in one terminal
- [B. Interactive](#b-interactive-demo-docker-need-five-terminals): manual User CLI input, in Docker

## A. Scripted demo (one terminal)

Follow README (Sec. "Running each part separately") for environment setup. Then:
```bash
make proto cloud && scripts/demo.sh
```

It starts the Cloud and robot `r1`, then the operator's commands are automatically replayed from the scripts (about 25s). `>>> operator:` marks each command.
```text
>>> operator: connect r1
session dd28... started for robot r1 by user user_1
player[r1] user joined, peers=['b275...', 'e90b...']
player[r1] recv robot/r1/sensor {"state": 25.5}
user[user_1] recv robot/r1/sensor {"state": 25.5}
user[user_1] recv robot/r1/processed {"state": 25.5, "status": "normal"}
```

#### Send data. `robot/{robot_id}/status`
```text
>>> operator: send hello player
player[r1] recv robot/r1/status {"source": "user", "type": "data", "detail": "hello player"}
robot[r1] recv robot/r1/status {"source": "user", "type": "data", "detail": "hello player"}
```

#### Drive up the hill:
```text
>>> operator: forward 0.5
robot[r1] recv robot/r1/command {"command": "forward", "speed": 0.5, "session_token": "<redacted>"}
robot[r1] motor speed changed: (0.00, 0.00) -> (0.50, 0.50)
user[user_1] recv robot/r1/status {"source": "robot", "type": "command_ack", "detail": "forward"}
user[user_1] recv robot/r1/processed {"state": 28.59, "status": "normal"}
user[user_1] recv robot/r1/processed {"state": 30.85, "status": "warning"}
```

#### Player -> User in `robot/{robot_id}/processed` to tell it to back down:
```text
>>> operator: stop
>>> operator: backward 0.5
user[user_1] recv robot/r1/processed {"state": 31.87, "status": "warning"}
user[user_1] recv robot/r1/processed {"state": 29.75, "status": "normal"}
```

#### Disconnect. When Player exits, robot leaves the session:
```text
>>> operator: disconnect
session dd28... for robot r1 ended: user disconnected
player[r1] exiting: SIGTERM
robot[r1] left mesh for session dd28...: user disconnected
```

## B. Interactive demo (Docker, need five terminals)

Open five terminals in the repo root and start them in this order:

```bash
# 1. Cloud log
docker compose up -d --build cloud && docker compose logs -f cloud | grep --line-buffered -v "player\["

# 2. Player log
docker compose logs -f cloud | grep --line-buffered "player\["

# 3. Robot log
docker compose up --build robot

# 4. User prompt: CLI input
mkdir -p logs && docker compose run --rm -T user --user-id user_1 2> logs/user_1.log

# 5. User log
tail -f logs/user_1.log
```

### B1. Connect
```text
> list
r1	ONLINE	last heartbeat 0.5s ago
> connect r1
connected to r1 (session b511...)
```

### B2. Send data to the Player
```text
> send hello player
```
- **Player log** and **Robot log:** `recv robot/r1/status {"source": "user", "type": "data", "detail": "hello player"}`

### B3. Drive up the hill, then react to the warning
```text
> forward 0.5
```
- **Robot log:** `recv robot/r1/command {"command": "forward", "speed": 0.5, ...}`, then `motor speed changed: (0.00, 0.00) -> (0.50, 0.50)`
- **Player log** and **User log:** the robot's reply, `"type": "command_ack"`
- **User log:** `state` rises each second, and `status` changes to `warning` above 30

When you see the warning, stop and drive back down:
```text
> stop
> backward 0.5
> stop
```
- **User log:** `status` is `normal` again once `state` is below 30

Every `PLAYER_STATUS_PERIOD_S`, the Robot log and User log also show the Player's message count: `"type": "stats", "detail": "processed=14"`.

### B4. Disconnect
```text
> peers
['a11d...', '87e0...']
> disconnect
> list
r1	ONLINE	last heartbeat 0.7s ago
```
- `peers` lists two ids, the Player and the robot, so the User is linked to both directly
- **Cloud log:** `session b511... for robot r1 ended: user disconnected`
- **Player log:** `exiting: SIGTERM`
- **Robot log:** `left mesh for session b511...: user disconnected`

## C. Failure handling

Continue with the terminals from B:

| Failure | Try this | What happens |
|---|---|---|
| Robot not found | `connect r9` | User prompt: `error: NOT_FOUND: robot not found or offline` |
| Robot already in use | While user_1 is connected, in a new terminal: `docker compose run --rm user --user-id user_2`, then `connect r1` | `error: FAILED_PRECONDITION: robot is busy with another session` |
| Duplicate robot | In a new terminal: `docker compose run --rm robot` | `registration rejected: robot already registered by a live instance` |
| User crashes | `connect r1`, `forward 0.5`, then in a new terminal: `docker kill $(docker ps -qf name=user-run)` | Within 3s, Robot log: `lost the user, stopping robot`. Player log: `exiting: user left`. Start terminal 4 again to continue |
| Robot shuts down | `connect r1`, then Ctrl-C in the Robot log | User prompt: `session ended by the cloud`, and `list` shows `OFFLINE` |

We can simulate network drop to cuts the robot's network while in session, then prints what each node logged:
```bash
scripts/outage.sh 1   # short: the session continues
scripts/outage.sh 8   # long: the robot stops by itself, the Cloud ends the session, and the robot has to register again
```

## Clean up

Type `quit` in the User prompt, then:
```bash
docker compose down
rm logs/user_1.log
```
