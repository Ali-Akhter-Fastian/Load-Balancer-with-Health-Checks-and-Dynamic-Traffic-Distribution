# Packet capture and analysis guide

There are two ways to capture. Neither needs `sudo`.

**A. Live in Wireshark on the laptop.** Every subnet is a Linux bridge on the host:

| Wireshark interface | Subnet | What you see |
|---|---|---|
| `br-cnlb-s1` | S1 10.5.1.0/24 | client ↔ load balancer traffic, plus LB → R1 |
| `br-cnlb-s2` | transit 10.5.2.0/30 | everything crossing R1 ↔ R2 (with netem delay) |
| `br-cnlb-s3` | S3 10.5.3.0/24 | R2 ↔ backends: proxied requests and health checks |

If the bridges are missing from the list, start the topology first (`./topology/up.sh`). If
Wireshark shows no interfaces at all, add yourself to the `wireshark` group
(`sudo usermod -aG wireshark $USER`, then log in again).

**B. From inside a node with tcpdump** (saved to `results/pcaps/`):

```bash
./topology/capture.sh lb s1 20                 # LB's interface on S1, 20 seconds
./topology/capture.sh r2 s3 20 "port 5002"     # only traffic to/from b2
./topology/capture.sh r1 transit 15            # the routed link
```

Under full load a capture grows by millions of packets. For readable screenshots, capture
while sending a few requests with `./scripts/demo.sh curl 6`, or with light load
(`./scripts/demo.sh traffic-bg 30 2`).

---

## What to capture and which display filters to use

### 1. TCP connection establishment (3-way handshake)
Capture on `br-cnlb-s1` and run `./scripts/demo.sh curl 3`.
* Filter: `tcp.flags.syn == 1`
* You will see SYN, SYN-ACK and ACK between 10.5.1.10 and 10.5.1.20:8080. Use
  **Statistics → Flow Graph** for a slide-ready picture.

### 2. HTTP/1.1 request distribution and headers
* Filter: `http.request || http.response`
* Open a response from the LB: `X-Backend: b1` / `b2` / `b3` rotates (Round Robin).
* Open the **forwarded** request on `br-cnlb-s3`: the LB added `X-Forwarded-For: 10.5.1.10`
  and `Via: 1.1 cnlb`, and set `Connection: keep-alive`.

### 3. Persistent connections (keep-alive) and connection reuse
* Right-click a packet → **Follow → TCP Stream**: one TCP connection carries many requests.
* On `br-cnlb-s3`, **Statistics → Conversations → TCP** shows only a few long-lived
  LB → backend connections, which means the pool reuses them instead of opening one per request.

### 4. Routing across two routers
* Filter `ip.src == 10.5.1.20 && tcp.dstport == 5001`, then compare the **TTL** field:
  64 on `br-cnlb-s1` and **62** on `br-cnlb-s3` (decremented once by R1 and once by R2).
* On `br-cnlb-s2` only the two router addresses appear as MAC endpoints, while the IP
  addresses are still the end hosts': routing changes L2 hops, not L3 endpoints.

### 5. Health checks
* Filter: `http.request.uri == "/health"`
* Each backend receives one check per second from 10.5.1.20 (the Python LB) and one from
  10.5.1.21 (HAProxy). Each check is a **new** TCP connection: SYN, GET, 200 OK, FIN.
  Use `http.request.uri == "/health" && ip.src == 10.5.1.20` to keep only ours.
* With `./scripts/demo.sh fail b2`, the response becomes `503 Service Unavailable`; after the
  third one the dashboard marks b2 DOWN.

### 6. Failure: a backend crashes
Capture on `br-cnlb-s3`, then run `./scripts/demo.sh kill b2`.
* Filter: `ip.dst == 10.5.3.12 && tcp.flags.syn == 1`
* After the kill, b2's container (and its MAC address) is gone, but R2 still has
  10.5.3.12 in its ARP cache (an entry stays *REACHABLE* for roughly 15–45 s). So R2 keeps
  forwarding packets to a MAC address that no longer exists: you see **SYNs that never get a
  SYN-ACK**. There are no retransmissions, because our 0.8 s check timeout and 1 s connect
  timeout expire before TCP's first retransmission at 1 s.
* The two load balancers schedule checks differently. Ours (10.5.1.20) sends a check SYN
  **every 1.0 s** even while they fail. HAProxy (10.5.1.21) sends one **every 2.0 s** while
  failing: 1 s connect timeout + 1 s `inter`. So ours marks b2 DOWN after ≈3.5 s and
  HAProxy after ≈5.3 s. Add the column *Source* and look at the SYN times to show this.
* Only if b2 stays down longer than the ARP cache lifetime does R2 start asking
  `Who has 10.5.3.12?` (filter `arp`), and then reply with ICMP `Destination unreachable
  (Host unreachable)` (filter `icmp`).

### 7. Recovery
Keep capturing and run `./scripts/demo.sh start b2`.
* Filter: `ip.addr == 10.5.3.12 || arp`
* The restarted container announces itself with a **gratuitous ARP**
  (`Who has 10.5.3.12? Tell 10.5.3.12`) and resolves its gateway 10.5.3.1. Then the check SYNs
  get SYN-ACKs, `GET /health` returns `200 OK`, and after **two** successful checks normal
  proxied requests to 10.5.3.12:5002 resume.

### Side observation: how health-check connections end
* Filter `tcp.port == 5002 && (tcp.flags.fin == 1 || tcp.flags.reset == 1)`. Our checker reads
  the whole response and closes with **FIN**. HAProxy aborts its check connections with
  **RST**, which avoids keeping sockets in TIME_WAIT.

### 8. Effect of RTT (tc netem)
Capture on `br-cnlb-s2` with `./scripts/demo.sh netem 50` active.
* Select a request and its response: **the time between them grows by ≈50 ms**. In
  **Statistics → TCP Stream Graphs → Round Trip Time** the RTT jumps to ≈50 ms.
* `./scripts/demo.sh netem 0` removes the delay.

---

## Useful extras
* **Statistics → I/O Graph** with a 100 ms interval during `./scripts/demo.sh failover` shows
  the traffic to b2 stopping and returning.
* `tcp.flags.syn == 1 && tcp.flags.ack == 0 && ip.dst == 10.5.3.12` lists every connection
  attempt to b2. During the outage none of them is followed by a SYN-ACK.
* Save screenshots of each item above for the report, and note the capture interface and
  filter under each figure.
