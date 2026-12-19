#!/bin/bash
# No-input demo on this machine: Cloud, robot r1 and a scripted operator, all logs in one timeline.
#   make proto cloud && scripts/demo.sh        (PYTHON=... to pick the interpreter)
set -u
cd "$(dirname "$0")/.."
py=${PYTHON:-python3}
addr=127.0.0.1:50061

bin/cloud --listen "$addr" --python "$py" &
cloud=$!
sleep 1
$py -m robot.agent --robot-id r1 --cloud "$addr" --advertise-host 127.0.0.1 &
robot=$!
trap 'kill $robot $cloud 2>/dev/null; wait' EXIT
sleep 2

step() { echo ">>> operator: $1" >&2; echo "$1"; sleep "$2"; }
{
    step "list" 1
    step "connect r1" 4
    step "send hello player" 2
    step "forward 0.5" 5      # terrain rises past 30: the Player flags "warning"
    step "stop" 2
    step "backward 0.5" 4     # back down: "normal" again
    step "stop" 1
    step "disconnect" 2
    step "list" 1
    step "quit" 0
} | $py -m user.cli --user-id user_1 --cloud "$addr"
