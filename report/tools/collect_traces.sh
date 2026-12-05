#!/usr/bin/env bash
# Collect the raw terminal output and packet captures used in the technical report.
# Run from the repository root with the topology up and idle (no experiment running):
#
#   ./report/tools/collect_traces.sh        # -> report/build/raw/ (then curate into report/traces/)
#
# It sets netem 0, all backends to 10 ms and Round Robin, and leaves them that way.
set -uo pipefail
cd "$(dirname "$0")/../.."
TOOLS=report/tools
RAW=report/build/raw
mkdir -p "$RAW"
strip() { sed -r 's/\x1b\[[0-9;]*m//g'; }
now() { python3 -c 'import time; print(f"{time.time():.6f}")'; }

docker start cnlb-b2 >/dev/null 2>&1
./scripts/demo.sh netem 0 >/dev/null
for b in b1 b2 b3; do ./scripts/demo.sh delay "$b" 10 >/dev/null; done
./scripts/demo.sh algo rr >/dev/null
sleep 4

echo "== routing (verify.sh)"
./topology/verify.sh 2>&1 | strip > "$RAW/verify.txt"

echo "== loadgen vs wrk (uniform backends, +0 ms, 50 connections, 15 s each)"
for target in lb haproxy; do
    ./scripts/demo.sh traffic 15 50 "$target" 2>&1 | strip > "$RAW/loadgen-$target.txt"; sleep 3
    ./scripts/demo.sh wrk 15 50 "$target" 2>&1 | strip > "$RAW/wrk-$target.txt"; sleep 3
done

echo "== one HTTP request on both subnets"
# warm the LB's keep-alive pool to every backend first, so the forwarded request reuses a connection
for _ in 1 2 3; do docker exec cnlb-client curl -s -o /dev/null http://10.5.1.20:8080/; done
docker exec -d cnlb-lb sh -c 'timeout 5 tcpdump -i s1 -n -s0 -U -w /tmp/s1.pcap "tcp port 8080" 2>/dev/null'
docker exec -d cnlb-r2 sh -c 'timeout 5 tcpdump -i s3 -n -s0 -U -w /tmp/s3.pcap "tcp and host 10.5.1.20" 2>/dev/null'
sleep 1.5
docker exec cnlb-client curl -s -o /dev/null http://10.5.1.20:8080/
sleep 4.5
docker cp -q cnlb-lb:/tmp/s1.pcap "$RAW/s1.pcap"
docker cp -q cnlb-r2:/tmp/s3.pcap "$RAW/s3.pcap"
tcpdump -tt -n -v -A -r "$RAW/s1.pcap" > "$RAW/s1.txt" 2>/dev/null
tcpdump -tt -n -v -A -r "$RAW/s3.pcap" > "$RAW/s3.txt" 2>/dev/null
python3 "$TOOLS/fmt_pcap.py" http "$RAW/s1.txt" "$RAW/s3.txt" > "$RAW/http.txt"

echo "== b2 killed and restarted, captured on R2 (no client load, health checks only)"
sleep 2
docker exec -d cnlb-r2 sh -c 'timeout 24 tcpdump -i s3 -n -s0 -U -w /tmp/fail.pcap "arp or (host 10.5.3.12 and (icmp or tcp[tcpflags] & (tcp-syn|tcp-rst) != 0))" 2>/dev/null'
sleep 2
kill_t=$(now); docker kill cnlb-b2 >/dev/null
sleep 10
start_t=$(now); docker start cnlb-b2 >/dev/null
sleep 12
docker cp -q cnlb-r2:/tmp/fail.pcap "$RAW/fail.pcap"
tcpdump -tt -n -v -r "$RAW/fail.pcap" > "$RAW/fail.txt" 2>/dev/null
echo "$kill_t $start_t" > "$RAW/fail-times.txt"
python3 "$TOOLS/fmt_pcap.py" fail "$RAW/fail.txt" "$kill_t" "$start_t" > "$RAW/failure.txt"
curl -s "http://127.0.0.1:8081/api/events" > "$RAW/events.json"

echo "== scripted failover demo"
sleep 3
./scripts/demo.sh failover 2>&1 | strip > "$RAW/failover.txt"
echo "done: $RAW"
