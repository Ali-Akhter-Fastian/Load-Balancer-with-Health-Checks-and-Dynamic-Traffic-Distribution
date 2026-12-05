#!/usr/bin/env bash
# Fallback demo WITHOUT Docker: three backends and the load balancer on this machine.
#   ./scripts/run_local.sh            then open http://localhost:9081/  (Ctrl+C stops everything)
# Ports: backends 9001-9003, proxy 9080, dashboard 9081 (different from the Docker topology).
set -euo pipefail
cd "$(dirname "$0")/.."

DELAY_B3="${DELAY_B3:-10}"
pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; echo; echo "stopped"; }
trap cleanup EXIT INT TERM

python3 -m backend --name b1 --host 127.0.0.1 --port 9001 --delay-ms 10 & pids+=($!)
python3 -m backend --name b2 --host 127.0.0.1 --port 9002 --delay-ms 10 & pids+=($!)
python3 -m backend --name b3 --host 127.0.0.1 --port 9003 --delay-ms "$DELAY_B3" & pids+=($!)
sleep 0.5
python3 -m lb --listen 127.0.0.1:9080 --admin 127.0.0.1:9081 \
    --backend b1=127.0.0.1:9001 --backend b2=127.0.0.1:9002 --backend b3=127.0.0.1:9003 &
pids+=($!)
sleep 1
cat <<EOF

Local mode running (no Docker, no routers - use it only as a fallback).
  Dashboard     http://localhost:9081/
  Proxy         http://localhost:9080/      (refresh in a browser to see b1, b2, b3 rotate)
  Load          python3 -m loadgen http://127.0.0.1:9080/ -c 30 -d 20
  Kill a server kill ${pids[1]}   (that is b2)
Press Ctrl+C to stop.
EOF
wait
