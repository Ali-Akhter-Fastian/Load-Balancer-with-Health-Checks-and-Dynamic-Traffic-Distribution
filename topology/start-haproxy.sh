#!/usr/bin/env bash
# (Re)start the HAProxy container with a given balance algorithm.
# HAProxy cannot change "balance" at runtime, so switching means restarting it.
#   ./topology/start-haproxy.sh leastconn
set -euo pipefail
source "$(dirname "$0")/common.sh"

balance="${1:-roundrobin}"
case "$balance" in
    rr|roundrobin) balance=roundrobin ;;
    lc|leastconn) balance=leastconn ;;
    *) fail "unknown balance '$balance' (use roundrobin or leastconn)"; exit 1 ;;
esac

docker rm -f cnlb-haproxy >/dev/null 2>&1 || true
docker run -d --init --label "$LABEL" --cap-add NET_ADMIN --name cnlb-haproxy --hostname haproxy \
    --network "$(attach cnlb-s1 10.5.1.21 s1)" --network "name=cnlb-mgmt,driver-opt=com.docker.network.endpoint.ifname=mgmt" \
    -p "127.0.0.1:$HAPROXY_PORT:8080" -p "127.0.0.1:$HAPROXY_STATS_PORT:8404" \
    -e ROUTES="10.5.3.0/24 via 10.5.1.1;10.5.2.0/30 via 10.5.1.1" -e BALANCE="$balance" "$IMAGE" \
    haproxy -W -db -f /etc/haproxy/haproxy.cfg >/dev/null
ok "haproxy 10.5.1.21:8080 (balance $balance)"
