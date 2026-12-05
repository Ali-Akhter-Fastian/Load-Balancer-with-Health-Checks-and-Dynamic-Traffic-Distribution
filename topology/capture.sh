#!/usr/bin/env bash
# Capture packets inside a node with tcpdump and copy the .pcap to results/pcaps/.
#
#   ./topology/capture.sh lb s1 20                 # LB's client-side interface for 20 s
#   ./topology/capture.sh lb s1 20 "port 5002"     # optional BPF filter
#   ./topology/capture.sh r1 transit 15            # the routed link
#
# Open the file in Wireshark afterwards. (You can also capture live from the host:
# open Wireshark and choose interface br-cnlb-s1, br-cnlb-s2 or br-cnlb-s3.)
set -euo pipefail
source "$(dirname "$0")/common.sh"
require_running

node="${1:?usage: capture.sh NODE IFACE SECONDS [FILTER]}"
iface="${2:?interface, e.g. s1, s3, transit, mgmt}"
seconds="${3:-15}"
filter="${4:-}"

out_dir="$REPO_ROOT/results/pcaps"
mkdir -p "$out_dir"
name="${node}-${iface}-$(date +%Y%m%d-%H%M%S).pcap"

step "Capturing on $node:$iface for ${seconds}s ${filter:+(filter: $filter)}"
# shellcheck disable=SC2086
docker exec "cnlb-$node" timeout "$seconds" tcpdump -i "$iface" -s 0 -U -w /tmp/capture.pcap $filter 2>&1 \
    | grep -v -E '^tcpdump: listening' || true
docker cp -q "cnlb-$node:/tmp/capture.pcap" "$out_dir/$name"
ok "saved $out_dir/$name"
