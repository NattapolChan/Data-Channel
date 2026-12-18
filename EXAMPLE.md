# Demo
# A. Interactive demo (Docker, five terminals)

| Terminal | Shows |
|---|---|
| 1 Cloud | control plane: registrations, sessions |
| 2 Player | what the Player receives (Players run inside the Cloud's container, so this filters its log) |
| 3 Robot `r1` | what the robot receives, and its motors |
| 4 User `user_1` | the prompt: what you type and the replies |
| 5 user_1's log | what user_1 receives |

## A1. Start the Cloud, the Player view and the robot

```bash
# Terminal 1
docker compose up -d --build cloud && docker compose logs -f cloud | grep --line-buffered -v "player\["
# Terminal 2
docker compose logs -f cloud | grep --line-buffered "player\["
# Terminal 3
docker compose up robot
```
Terminal 3: `robot[r1] registered with cloud (instance 103b...), heartbeat 1.0s, ttl 3.0s`. Terminal 1: `robot r1 registered`.

## A2. Start the operator

```bash
# Terminal 4: -T keeps the message log (stderr) out of the prompt
mkdir logs
docker compose run --rm -T user --user-id user_1 2> logs/user_1.log
# Terminal 5
tail -f logs/user_1.log
```

## A3. Connect

Terminal 4:
```text
> list
r1	ONLINE	last heartbeat 0.9s ago
> connect r1
connected to r1 (session d216...)
```
The Cloud started a Player, the robot dialed it, and user_1 dialed both.
- Terminal 1: `session d216... started for robot r1 by user user_1`
- Terminal 2: `player[r1] user joined, peers=[<robot>, <user_1>]`, then every second `recv robot/r1/sensor {"state": 25.5, ...}`
- Terminal 5, every second, the raw reading and the Player's verdict on it:
  ```text
  user[user_1] recv robot/r1/sensor {"state": 25.5, ...} latency=1.01ms
  user[user_1] recv robot/r1/processed {"state": 25.5, "status": "normal", ...} latency=1.11ms
  ```

## A4. User sends data, the Player receives it

Terminal 4: `> send hello player`
- Terminals 2 and 3: `recv robot/r1/status {"source": "user", "type": "data", "detail": "hello player", ...}`

## A5. Drive into steep terrain, react to the warning

Terminal 4: `> forward 0.5`
- Terminal 3: `recv robot/r1/command {"command": "forward", "speed": 0.5, "session_token": "<redacted>", ...}`, then `motor speed changed: (0.00, 0.00) -> (0.50, 0.50)`
- Terminals 2 and 5: the robot's `command_ack`
- Terminal 5, as the terrain rises:
  ```text
  recv robot/r1/processed {"state": 28.42, "status": "normal", ...}
  recv robot/r1/processed {"state": 30.7, "status": "warning", ...}
  recv robot/r1/processed {"state": 32.66, "status": "warning", ...}
  ```

Terminal 4: `> stop`, then `> backward 0.5`. Terminal 5 counts back down, `32.0 warning`, then `29.91 normal`. Terminal 4: `> stop`.

Also on `status`, every 7s, all terminals get the Player's `{"source": "player", "type": "stats", "detail": "processed=14"}`.

## A6. Disconnect

Terminal 4:
```text
> peers
['f2a8...', 'ca11...']
> disconnect
> list
r1	ONLINE	last heartbeat 0.8s ago
```
`peers` showed 2 ids, the robot and the Player: user_1 linked to both directly.
- Terminal 1: `session d216... for robot r1 ended: user disconnected`
- Terminal 2: `player[r1] exiting: SIGTERM`
- Terminal 3: `left mesh for session d216...: user disconnected`

## A7. Check failure handling

- User crash: `connect r1`, `forward 0.5`, then `docker kill $(docker ps -qf name=user-run)`. Within ~3s terminal 3 logs `lost the user, stopping robot` and terminal 2 `exiting: user left`.
- Robot shuts down: Ctrl-c in terminal 3. The Cloud marks it `OFFLINE` at once and stops the Player, and user_1 sees `session ended by the cloud`.
- Network outage: `scripts/outage.sh 2.5` cuts the robot's network for 2.5s mid-session and prints what each entity did.

## A8. Clean up

```bash
docker compose down
rm user_1.log
```

The example scenario environment is in (`examples/terrain.py`, mock): the robot sits on a 1D track and the sensor reads the terrain height, then publish in `robot/{robot_id}/sensor` with `state = 25.5 + 10·sin(x)`. Player check if status is above 30 as `warning`. Then, Player publish in `robot/{robot_id}/processed` for a note to Player to avoid the terrain.

# B. Scripted demo (one terminal)

```bash
make cloud && scripts/demo.sh
```
It starts the Cloud and robot `r1` on this machine, then plays the operator. Every entity logs to the same terminal, so you read one timeline; `>>> operator:` marks each command. Trimmed:
```text
>>> operator: connect r1
session d216... started for robot r1 by user user_1
player[r1] user joined, peers=[...]
user[user_1] recv robot/r1/processed {"state": 25.5, "status": "normal"}
>>> operator: send hello player
player[r1] recv robot/r1/status {"source": "user", "type": "data", "detail": "hello player"}
>>> operator: forward 0.5
robot[r1] recv robot/r1/command {"command": "forward", "speed": 0.5, "session_token": "<redacted>"}
robot[r1] motor speed changed: (0.00, 0.00) -> (0.50, 0.50)
user[user_1] recv robot/r1/processed {"state": 28.42, "status": "normal"}
user[user_1] recv robot/r1/processed {"state": 30.7, "status": "warning"}
>>> operator: stop
>>> operator: backward 0.5
user[user_1] recv robot/r1/processed {"state": 29.91, "status": "normal"}
>>> operator: disconnect
player[r1] exiting: SIGTERM
robot[r1] left mesh for session d216...: user disconnected
```

