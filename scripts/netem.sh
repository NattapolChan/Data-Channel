#!/bin/bash
#   scripts/netem.sh robot delay 100ms 20ms loss 5%   # shape outgoing traffic
#   scripts/netem.sh robot down                       # cut both directions; TCP connections stay open
#   scripts/netem.sh robot up                         # restore
#   scripts/netem.sh robot blip 2.5                   # down for exactly 2.5s, in one exec
#   scripts/netem.sh robot clear                      # remove all shaping
set -eu
svc=$1
shift
# netem only shapes egress, so ingress needs its own drop filter
down="tc qdisc replace dev eth0 root netem loss 100% && tc qdisc replace dev eth0 ingress && tc filter add dev eth0 parent ffff: matchall action drop"
up="tc qdisc del dev eth0 root; tc qdisc del dev eth0 ingress; true"
case "${1:-}" in
    down) docker compose exec "$svc" sh -c "$down" ;;
    up | clear) docker compose exec "$svc" sh -c "$up" 2>/dev/null ;;
    blip) docker compose exec "$svc" sh -c "$down && sleep $2; $up" 2>/dev/null ;;
    *) docker compose exec "$svc" tc qdisc replace dev eth0 root netem "$@" ;;
esac
