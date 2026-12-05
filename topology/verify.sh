#!/usr/bin/env bash
# Show addresses, routing tables and a traceroute across the two-router topology,
# then check that HTTP traffic flows client -> load balancer -> backend.
set -uo pipefail
source "$(dirname "$0")/common.sh"
require_running

step "Interfaces and routing tables"
for node in client lb r1 r2 b1; do
    echo "${c_bold}[$node]${c_off}"
    docker exec "cnlb-$node" ip -br -4 addr show | grep -v '^lo' | sed 's/^/  addr   /'
    docker exec "cnlb-$node" ip route | sed 's/^/  route  /'
done

step "traceroute client (10.5.1.10) -> b1 (10.5.3.11): expect R1, R2, b1"
docker exec cnlb-client traceroute -n -q 1 -w 2 10.5.3.11
echo
step "traceroute lb (10.5.1.20) -> b3 (10.5.3.13)"
docker exec cnlb-lb traceroute -n -q 1 -w 2 10.5.3.13

step "ping across the routed path (TTL 64 - 2 routers = 62)"
docker exec cnlb-client ping -c 2 -n 10.5.3.12 | grep -E 'ttl|rtt'

step "HTTP through the Python load balancer (client -> 10.5.1.20:8080)"
for _ in 1 2 3 4 5 6; do
    docker exec cnlb-client curl -s -m 3 -D - -o /dev/null http://10.5.1.20:8080/ | grep -i '^x-backend' | sed 's/^/  /'
done
step "HTTP through HAProxy (client -> 10.5.1.21:8080)"
for _ in 1 2 3; do
    docker exec cnlb-client curl -s -m 3 -D - -o /dev/null http://10.5.1.21:8080/ | grep -i '^x-backend' | sed 's/^/  /'
done

step "Isolation check: the host has no address on the lab subnets"
if ip -4 addr | grep -q ' 10\.5\.'; then fail "host has a 10.5.x address"; else ok "no 10.5.x address on the host"; fi
