#!/usr/bin/env bash
# Take the report's screenshots of the live dashboard and the HAProxy stats page (headless Chrome).
# Run from the repository root right after a fresh ./topology/up.sh, so the dashboard's event log and
# 60 s chart show only this sequence (takes about 3 minutes):
#
#   ./topology/up.sh && ./report/tools/screenshots.sh      # -> report/screenshots/*.png
set -uo pipefail
cd "$(dirname "$0")/../.."
OUT=report/screenshots
mkdir -p "$OUT"
CHROME="$(command -v google-chrome || command -v google-chrome-stable || command -v chromium)"
W="${W:-1400}"

shot() {  # URL NAME [HEIGHT]
    local prof; prof="$(mktemp -d)"
    "$CHROME" --headless=new --disable-gpu --no-first-run --hide-scrollbars --user-data-dir="$prof" \
        --force-device-scale-factor=2 --window-size="$W,${3:-870}" --virtual-time-budget=4000 \
        --screenshot="$OUT/$2.png" "$1" >/dev/null 2>&1
    rm -rf "$prof"
    echo "  $(date +%T)  $OUT/$2.png"
}

docker start cnlb-b2 >/dev/null 2>&1
./scripts/demo.sh netem 0 >/dev/null
for b in b1 b2 b3; do ./scripts/demo.sh delay "$b" 10 >/dev/null; done
./scripts/demo.sh algo rr >/dev/null
sleep 3

# load through both load balancers for the whole sequence; wait until the 60 s chart is full
docker exec -d cnlb-client python -m loadgen http://10.5.1.20:8080/ -c 30 -d 175 --quiet
docker exec -d cnlb-client python -m loadgen http://10.5.1.21:8080/ -c 10 -d 175 --quiet
sleep 62
shot http://127.0.0.1:8081/ dashboard-rr

docker kill cnlb-b2 >/dev/null; echo "  $(date +%T)  b2 killed"
sleep 8
shot http://127.0.0.1:8081/ dashboard-down
# headless Chrome does not finish on the live HAProxy page, so save it and render the copy
mkdir -p report/build/raw
curl -s --max-time 5 http://127.0.0.1:8404/stats > report/build/raw/haproxy-stats.html
W=1050 shot "file://$PWD/report/build/raw/haproxy-stats.html" haproxy-stats 500

docker start cnlb-b2 >/dev/null; echo "  $(date +%T)  b2 started"
sleep 6
./scripts/demo.sh delay b3 50 >/dev/null
./scripts/demo.sh algo lc >/dev/null; echo "  $(date +%T)  b3 = 50 ms, Least Connections"
sleep 45
shot http://127.0.0.1:8081/ dashboard-lc

sleep 50   # let the load finish, then restore the default state
./scripts/demo.sh delay b3 10 >/dev/null
./scripts/demo.sh algo rr >/dev/null
echo done
