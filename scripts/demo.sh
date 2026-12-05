#!/usr/bin/env bash
# Helper commands for the live demonstration (the topology must be up: ./topology/up.sh).
# Run "./scripts/demo.sh help" for the list.
set -uo pipefail
source "$(dirname "$0")/../topology/common.sh"

LB_URL="http://10.5.1.20:8080/"
HAPROXY_URL="http://10.5.1.21:8080/"
declare -A BACKEND_ADDR=([b1]=10.5.3.11:5001 [b2]=10.5.3.12:5002 [b3]=10.5.3.13:5003)

usage() {
    cat <<'EOF'
Usage: ./scripts/demo.sh <command> [args]

  status                     backend states as seen by the Python LB and by HAProxy
  curl [N] [lb|haproxy]      send N requests from the client (10.5.1.10), show who answered
  traffic [SECS] [CONNS] [lb|haproxy]
                             run load from the client and print the summary
  wrk [SECS] [CONNS] [lb|haproxy]
                             the same load measured with wrk (independent cross-check)
  traffic-bg [SECS] [CONNS]  same, in the background (watch the dashboard meanwhile)
  failover [lb|haproxy]      30 s of load; b2 is killed at t=10 s and restarted at t=20 s;
                             prints a per-second table showing traffic leaving and returning
  kill bN | start bN         crash a backend container / start it again
  fail bN | recover bN       make bN's /health return 503 / 200 (server keeps running)
  delay bN MS                set bN's processing delay (e.g. delay b3 50 for an uneven farm)
  algo rr|lc                 switch the Python LB's algorithm at runtime
  disable bN | enable bN     put bN in / out of maintenance on the Python LB
  netem RTT_MS [LOSS%]       add delay (and loss) on the R1-R2 link; netem 0 removes it
  logs lb|haproxy|bN         follow a node's log
EOF
}

backend_arg() {
    local b="${1:-}"
    if [ -z "${BACKEND_ADDR[$b]:-}" ]; then fail "unknown backend '$b' (use b1, b2 or b3)"; exit 1; fi
}

target_url() { [ "${1:-lb}" = "haproxy" ] && echo "$HAPROXY_URL" || echo "$LB_URL"; }

admin_post() { curl -s -X POST "http://127.0.0.1:$LB_ADMIN_PORT$1"; echo; }

backend_admin() {
    docker exec cnlb-client curl -s -m 3 "http://${BACKEND_ADDR[$1]}/admin/$2"
}

cmd="${1:-help}"
shift || true
[ "$cmd" = "help" ] || [ "$cmd" = "-h" ] || [ "$cmd" = "--help" ] && { usage; exit 0; }
require_running

case "$cmd" in
status)
    step "Python LB (http://localhost:$LB_ADMIN_PORT/)"
    python3 "$REPO_ROOT/scripts/lb_status.py" "http://127.0.0.1:$LB_ADMIN_PORT/api/stats"
    step "HAProxy (http://localhost:$HAPROXY_STATS_PORT/stats)"
    curl -s "http://127.0.0.1:$HAPROXY_STATS_PORT/stats;csv" | awk -F, '$1=="be_servers" && $2 ~ /^b[0-9]/ {printf "  %-3s %-5s current sessions %-3s total %s\n", $2, $18, $5, $8}'
    ;;
curl)
    n="${1:-6}"; url="$(target_url "${2:-lb}")"
    step "$n requests from client 10.5.1.10 to $url"
    for _ in $(seq 1 "$n"); do
        docker exec cnlb-client curl -s -m 3 -o /dev/null -w '  HTTP %{http_code}  %{time_total}s  ' -D /dev/stderr "$url" 2>&1 \
            | tr -d '\r' | grep -i -E 'x-backend|HTTP [0-9]' | tr '\n' ' '
        echo
    done
    ;;
traffic)
    secs="${1:-15}"; conns="${2:-50}"; url="$(target_url "${3:-lb}")"
    step "Load from the client: $conns connections for ${secs}s -> $url"
    docker exec cnlb-client python -m loadgen "$url" -c "$conns" -d "$secs" -p 2
    ;;
wrk)
    secs="${1:-15}"; conns="${2:-50}"; url="$(target_url "${3:-lb}")"
    step "wrk from the client: $conns connections, 2 threads, ${secs}s -> $url"
    docker exec cnlb-client wrk -t2 -c"$conns" -d"${secs}s" --latency "$url"
    ;;
traffic-bg)
    secs="${1:-60}"; conns="${2:-30}"
    docker exec -d cnlb-client python -m loadgen "$LB_URL" -c "$conns" -d "$secs" --quiet
    ok "background load started for ${secs}s - watch http://localhost:$LB_ADMIN_PORT/"
    ;;
failover)
    url="$(target_url "${1:-lb}")"
    docker start cnlb-b2 >/dev/null 2>&1
    sleep 2
    step "30 s of load against $url - b2 is killed at t=10 s and restarted at t=20 s"
    start_at=$(python3 -c 'import time; print(f"{time.time() + 2:.3f}")')
    (
        sleep "$(python3 -c "import time; print(max(0, $start_at + 10 - time.time()))")"
        docker kill cnlb-b2 >/dev/null && echo "  >>> t=10s  b2 killed (docker kill)" >&2
        sleep "$(python3 -c "import time; print(max(0, $start_at + 20 - time.time()))")"
        docker start cnlb-b2 >/dev/null && echo "  >>> t=20s  b2 restarted (docker start)" >&2
    ) &
    docker exec cnlb-client python -m loadgen "$url" -c 30 -d 30 --start-at "$start_at" --timeline \
        --window before=0:10 --window b2-down=10:20 --window after=20:30
    wait
    ;;
kill)  backend_arg "${1:-}"; docker kill "cnlb-$1" >/dev/null && ok "$1 killed - the health checks should mark it DOWN in ~3 s" ;;
start) backend_arg "${1:-}"; docker start "cnlb-$1" >/dev/null && ok "$1 started - it is re-admitted after 2 passed checks" ;;
fail)    backend_arg "${1:-}"; backend_admin "$1" fail >/dev/null && ok "$1 /health now returns 503" ;;
recover) backend_arg "${1:-}"; backend_admin "$1" recover >/dev/null && ok "$1 /health returns 200 again" ;;
delay)
    backend_arg "${1:-}"; ms="${2:?delay in ms}"
    backend_admin "$1" "delay?ms=$ms" >/dev/null && ok "$1 now takes ${ms} ms per request"
    ;;
algo)
    case "${1:-}" in rr|roundrobin) a=roundrobin ;; lc|leastconn) a=leastconn ;; *) fail "use rr or lc"; exit 1 ;; esac
    admin_post "/api/algorithm?name=$a"
    ;;
disable|enable) backend_arg "${1:-}"; admin_post "/api/backends/$1/$cmd" | head -8 ;;
netem) "$TOPO_DIR/netem.sh" "${1:?RTT in ms}" "${2:-0}" ;;
logs)
    node="${1:-lb}"
    docker logs -f --tail 30 "cnlb-$node"
    ;;
*)
    usage
    exit 1
    ;;
esac
