#!/usr/bin/env bash
# Build and start the routed topology from the project proposal on one laptop:
#
#   Subnet S1 10.5.1.0/24        Transit 10.5.2.0/30          Subnet S3 10.5.3.0/24
#   client   10.5.1.10                                         b1 10.5.3.11:5001
#   lb       10.5.1.20:8080   R1 ------------------------ R2   b2 10.5.3.12:5002
#   haproxy  10.5.1.21:8080   .1 (S1)  .1  (transit)  .2  .1 (S3)  b3 10.5.3.13:5003
#
# Every node is a Docker container; the three subnets are Docker bridge networks
# without a host gateway, so the ONLY path between S1 and S3 is through R1 and R2.
#
# Environment overrides: ALGORITHM=leastconn  HAPROXY_BALANCE=leastconn  BACKEND_DELAY_MS=10
set -euo pipefail
source "$(dirname "$0")/common.sh"

ALGORITHM="${ALGORITHM:-roundrobin}"
HAPROXY_BALANCE="${HAPROXY_BALANCE:-roundrobin}"
BACKEND_DELAY_MS="${BACKEND_DELAY_MS:-10}"

step "Building image $IMAGE"
docker build -q -t "$IMAGE" -f "$TOPO_DIR/Dockerfile" "$REPO_ROOT" >/dev/null 2> >(grep -v -i -E 'deprecated|buildx|BuildKit|^\s*$' >&2 || true)
ok "image ready"

"$TOPO_DIR/down.sh" --quiet

step "Creating networks (no host gateway: routers are the only path)"
isolated=(-o com.docker.network.bridge.gateway_mode_ipv4=isolated --internal --label "$LABEL")
docker network create "${isolated[@]}" --subnet 10.5.1.0/24 -o com.docker.network.bridge.name=br-cnlb-s1 cnlb-s1 >/dev/null
docker network create "${isolated[@]}" --subnet 10.5.2.0/30 -o com.docker.network.bridge.name=br-cnlb-s2 cnlb-s2 >/dev/null
docker network create "${isolated[@]}" --subnet 10.5.3.0/24 -o com.docker.network.bridge.name=br-cnlb-s3 cnlb-s3 >/dev/null
# Management network: only used so the browser on this laptop can reach the dashboards.
docker network create --label "$LABEL" -o com.docker.network.bridge.name=br-cnlb-mgmt cnlb-mgmt >/dev/null
ok "S1 10.5.1.0/24 (br-cnlb-s1), transit 10.5.2.0/30 (br-cnlb-s2), S3 10.5.3.0/24 (br-cnlb-s3)"

common=(-d --init --label "$LABEL" --cap-add NET_ADMIN)

step "Starting routers R1 and R2 (static routing)"
docker run "${common[@]}" --name cnlb-r1 --hostname r1 --sysctl net.ipv4.ip_forward=1 \
    --network "$(attach cnlb-s1 10.5.1.1 s1)" --network "$(attach cnlb-s2 10.5.2.1 transit)" \
    -e ROUTES="10.5.3.0/24 via 10.5.2.2" "$IMAGE" sleep infinity >/dev/null
docker run "${common[@]}" --name cnlb-r2 --hostname r2 --sysctl net.ipv4.ip_forward=1 \
    --network "$(attach cnlb-s2 10.5.2.2 transit)" --network "$(attach cnlb-s3 10.5.3.1 s3)" \
    -e ROUTES="10.5.1.0/24 via 10.5.2.1" "$IMAGE" sleep infinity >/dev/null
ok "R1 10.5.1.1 / 10.5.2.1    R2 10.5.2.2 / 10.5.3.1"

step "Starting backends B1-B3 (delay ${BACKEND_DELAY_MS} ms)"
for i in 1 2 3; do
    docker run "${common[@]}" --name "cnlb-b$i" --hostname "b$i" \
        --network "$(attach cnlb-s3 "10.5.3.1$i" s3)" \
        -e ROUTES="10.5.1.0/24 via 10.5.3.1;10.5.2.0/30 via 10.5.3.1" \
        "$IMAGE" python -m backend --name "b$i" --port "500$i" --delay-ms "$BACKEND_DELAY_MS" >/dev/null
    ok "b$i 10.5.3.1$i:500$i"
done

s1_routes="10.5.3.0/24 via 10.5.1.1;10.5.2.0/30 via 10.5.1.1"

step "Starting the Python load balancer (algorithm $ALGORITHM)"
docker run "${common[@]}" --name cnlb-lb --hostname lb \
    --network "$(attach cnlb-s1 10.5.1.20 s1)" --network "name=cnlb-mgmt,driver-opt=com.docker.network.endpoint.ifname=mgmt" \
    -p "127.0.0.1:$LB_PORT:8080" -p "127.0.0.1:$LB_ADMIN_PORT:8081" \
    -e ROUTES="$s1_routes" "$IMAGE" \
    python -m lb --listen 0.0.0.0:8080 --admin 0.0.0.0:8081 --algorithm "$ALGORITHM" \
        --backend b1=10.5.3.11:5001 --backend b2=10.5.3.12:5002 --backend b3=10.5.3.13:5003 >/dev/null
ok "lb 10.5.1.20:8080"

step "Starting HAProxy reference load balancer (balance $HAPROXY_BALANCE)"
"$TOPO_DIR/start-haproxy.sh" "$HAPROXY_BALANCE"

step "Starting the client (load generator host)"
docker run "${common[@]}" --name cnlb-client --hostname client \
    --network "$(attach cnlb-s1 10.5.1.10 s1)" -e ROUTES="$s1_routes" "$IMAGE" sleep infinity >/dev/null
ok "client 10.5.1.10"

step "Waiting for health checks to mark all backends UP"
for _ in $(seq 1 40); do
    lb_up=$(curl -s -m 1 "http://127.0.0.1:$LB_ADMIN_PORT/api/stats" 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["healthy_backends"])' 2>/dev/null || echo 0)
    ha_up=$(curl -s -m 1 "http://127.0.0.1:$HAPROXY_STATS_PORT/stats;csv" 2>/dev/null \
        | awk -F, '$1=="be_servers" && $2 ~ /^b[0-9]/ && $18 ~ /^UP/' | wc -l || echo 0)
    if [ "$lb_up" = "3" ] && [ "$ha_up" = "3" ]; then break; fi
    sleep 0.5
done
if [ "$lb_up" = "3" ] && [ "$ha_up" = "3" ]; then
    ok "Python LB: 3/3 backends UP    HAProxy: 3/3 backends UP"
else
    fail "backends UP - Python LB: ${lb_up:-0}/3, HAProxy: ${ha_up:-0}/3 (check: docker logs cnlb-lb)"
    exit 1
fi

cat <<EOF

${c_bold}Topology is up.${c_off}
  Dashboard (Python LB)   http://localhost:$LB_ADMIN_PORT/
  Python LB from laptop   http://localhost:$LB_PORT/
  HAProxy stats page      http://localhost:$HAPROXY_STATS_PORT/stats
  HAProxy from laptop     http://localhost:$HAPROXY_PORT/

  Verify routing          ./topology/verify.sh
  Demo helper             ./scripts/demo.sh help
  Wireshark interfaces    br-cnlb-s1 (client/LB), br-cnlb-s2 (transit), br-cnlb-s3 (backends)
  Tear down               ./topology/down.sh
EOF
