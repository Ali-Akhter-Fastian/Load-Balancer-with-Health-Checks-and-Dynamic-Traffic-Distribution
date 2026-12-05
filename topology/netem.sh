#!/usr/bin/env bash
# Add delay (and optionally loss) on the routed transit link R1 <-> R2 with tc netem.
#
#   ./topology/netem.sh 50          # RTT +50 ms (25 ms each direction)
#   ./topology/netem.sh 50 1        # RTT +50 ms and 1% loss in each direction
#   ./topology/netem.sh 0           # remove the impairment
#   ./topology/netem.sh show
set -euo pipefail
source "$(dirname "$0")/common.sh"
require_running

if [ "${1:-show}" = "show" ]; then
    for r in r1 r2; do echo "$r: $(docker exec "cnlb-$r" tc qdisc show dev transit | head -1)"; done
    exit 0
fi

rtt="$1"
loss="${2:-0}"
one_way=$(awk -v r="$rtt" 'BEGIN { printf "%.3f", r / 2 }')

for r in r1 r2; do
    if awk -v r="$rtt" -v l="$loss" 'BEGIN { exit !(r == 0 && l == 0) }'; then
        docker exec "cnlb-$r" tc qdisc del dev transit root 2>/dev/null || true
    else
        args=(delay "${one_way}ms")
        if awk -v l="$loss" 'BEGIN { exit !(l > 0) }'; then args+=(loss "${loss}%"); fi
        docker exec "cnlb-$r" tc qdisc replace dev transit root netem "${args[@]}"
    fi
    echo "$r transit: $(docker exec "cnlb-$r" tc qdisc show dev transit | head -1)"
done
