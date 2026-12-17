#!/bin/sh
# Shape one container's outgoing traffic.
#   scripts/netem.sh robot delay 100ms 20ms loss 5%
#   scripts/netem.sh robot loss 100%      # blip: TCP connections stay open, packets vanish
#   scripts/netem.sh robot blip 2.5       # loss 100% for exactly 2.5s, in one exec
#   scripts/netem.sh robot clear
set -eu
svc=$1
shift
if [ "${1:-}" = clear ]; then
    docker compose exec "$svc" tc qdisc del dev eth0 root
elif [ "${1:-}" = blip ]; then
    docker compose exec "$svc" sh -c "tc qdisc replace dev eth0 root netem loss 100% && sleep $2 && tc qdisc del dev eth0 root"
else
    docker compose exec "$svc" tc qdisc replace dev eth0 root netem "$@"
fi
