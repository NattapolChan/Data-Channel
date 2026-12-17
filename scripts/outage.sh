#!/bin/bash
# Cut the robot's network for <seconds> mid-session and print what each entity did.
#   scripts/outage.sh 2.5
# Runs its own compose project, so it does not touch a stack you already have up.
set -u
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME=outage
secs=$1
logs=$(mktemp -d)
fifo=$logs/user.fifo
mkfifo "$fifo"

docker rm -f outage-user >/dev/null 2>&1
docker compose down -t 5 >/dev/null 2>&1
docker compose up -d --build cloud robot >/dev/null 2>&1
sleep 2

sleep 1000 >"$fifo" &   # holds the fifo open so the CLI does not see EOF between commands
keep=$!
docker compose run -T --rm --name outage-user user <"$fifo" >"$logs/user.out" 2>"$logs/user.log" &
user=$!
sleep 2
echo "connect r1" >"$fifo"; sleep 3
echo "forward 0.5" >"$fifo"; sleep 2

echo "--- robot loses its network for ${secs}s at $(date -u +%T)"
scripts/netem.sh robot blip "$secs"
sleep 6
echo "list" >"$fifo"; sleep 1.5
echo "forward 0.3" >"$fifo"; sleep 2

telemetry="recv robot/r1/(sensor|processed)"
echo "== cloud";  docker compose logs cloud --no-log-prefix | grep -Ev "$telemetry"
echo "== robot";  docker compose logs robot --no-log-prefix | grep -Ev "$telemetry"
echo "== user";   grep -Ev "$telemetry| Container " "$logs/user.log"; grep -v "^commands" "$logs/user.out"

echo quit >"$fifo"; sleep 1
kill "$keep" 2>/dev/null; wait "$user" 2>/dev/null
docker compose down -t 5 >/dev/null 2>&1
rm -rf "$logs"
