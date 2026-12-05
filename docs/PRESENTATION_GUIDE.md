# Presentation Guide – Project 5: Software Load Balancer

This guide covers how to prepare, run the live demo, and split the talk between the two members
according to the responsibilities in the proposal (Section 9). Plan for **15–20 minutes plus
questions**.

**Marking (rubric):** proposal 1, technical report 2, **working demo 7**. The demo marks cover
four things, and this guide has a part for each:

| Demo criterion (rubric) | Where in this guide |
|---|---|
| Working POC and correctness | §3 live demo steps 1–10 |
| CN concepts, protocols, network architecture and configuration | §3 steps 1, 11; §4 questions; Packet Tracer model (step 12) |
| Code files, module interactions, code flow from input to output | §3a, using [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md) |
| Experiments, results and performance metrics | §3 steps 13–14 + the results section of the technical report |

[RUBRIC_CHECKLIST.md](RUBRIC_CHECKLIST.md) maps every rubric and proposal item to the file that
satisfies it, and lists what to submit (ZIP + PDF).

---

## 1. Before the presentation day

Do these **at least one day before**, on the laptop you will present from.

1. **Get the code and check it works**
   ```bash
   git clone https://github.com/Ali-Akhter-Fastian/Software-Load-Balancer-with-Health-Checks-and-Dynamic-Traffic-Distribution.git
   cd Software-Load-Balancer-with-Health-Checks-and-Dynamic-Traffic-Distribution
   make test                 # must end with "OK"
   ./topology/up.sh          # must end with "3/3 backends UP" for both load balancers
   ./topology/verify.sh      # traceroute must show 10.5.1.1 -> 10.5.2.2 -> backend
   ```
   The first `up.sh` downloads the Python base image and Debian packages, so you need internet
   once. After that everything works offline.

2. **Know the results.** The full experiment set (3 RTTs × 4 configurations × 3 runs) and a
   uniform-workload run have already been measured on this laptop. They are in `report/data/`,
   and the tables and charts are in [`report/Technical_Report.pdf`](../report/Technical_Report.pdf).
   Read §5 of the report until you can explain every number. If you change code and want fresh
   numbers, run `make experiments-full` (about 45 minutes, laptop plugged in) and rebuild the
   report with `python3 report/build_report.py --import results/<name> results/final-uniform`.

3. **Practise Wireshark live** (shared, see [WIRESHARK.md](WIRESHARK.md)). The report already
   contains decoded captures. In the demo, open Wireshark on `br-cnlb-s3` and show: the TCP
   3-way handshake, a keep-alive connection carrying several requests, a `/health` check, the
   failure (SYNs to 10.5.3.12 that never get a SYN-ACK, with ours every 1 s and
   HAProxy's every 2 s) and the recovery (gratuitous ARP, then `200 OK` checks).

4. **Prepare slides** (8–10 slides is enough):
   1. Title, members, roll numbers
   2. Problem statement and objectives
   3. Topology diagram + addressing table (Figure 1 and Table 2 of the report, or a screenshot of the Packet Tracer model)
   4. Load balancer architecture (request life cycle)
   5. Round Robin vs Least Connections
   6. Health checks: state machine `UP --3 fails--> DOWN --2 passes--> UP`
   7. Experimental method: RTT conditions, 3 runs each, backend killed mid-run, metrics
   8. Results: throughput, p50/p95, failed requests, detection time (charts and tables from §5 of
      `report/Technical_Report.pdf`)
   9. Custom LB vs HAProxy: what was better and why
   10. Conclusions, limitations, future work

5. **Have a fallback.** Keep screenshots of the dashboard and the failover table on the slides
   in case Docker misbehaves (§6 of the report has them). `./scripts/run_local.sh` also runs a no-Docker version of the LB.

6. **Rehearse the demo twice** with the exact commands in Section 3. It takes about 6 minutes.

---

## 2. Talk structure and who speaks

| Time | Part | Speaker |
|---|---|---|
| 0:00–1:30 | Problem, objectives, why load balancers matter | Ali Ahmed Burney |
| 1:30–4:00 | Topology: subnets, routers, Docker networks, static routes (live `verify.sh`) | Ali Akhter (Docker side) → Ali Ahmed Burney (routing/traceroute) |
| 4:00–7:00 | **Live demo** part 1: dashboard, RR vs LC, failure and recovery | Ali Ahmed Burney drives, Ali Akhter runs the load commands |
| 7:00–11:00 | **Code walkthrough** (§3a): files, module interactions, one request from input to output, health checks | Ali Ahmed Burney (lb/), Ali Akhter (backend/, loadgen/, experiments/) |
| 11:00–12:30 | Backends, HAProxy configuration, workload generator, experiment automation | Ali Akhter |
| 12:30–16:00 | **Experiments live** (`make experiment-live`) + results from the report, comparison with HAProxy | Ali Akhter (numbers), Ali Ahmed Burney (interpretation of algorithm/health results) |
| 16:00–17:30 | Wireshark analysis | Ali Ahmed Burney (health checks, failure) + Ali Akhter (handshake, keep-alive, RTT) |
| 17:30–18:30 | Conclusions and limitations | both |

---

## 3. Live demo script (about 6 minutes)

Open three things before you start: **terminal 1** (commands), **terminal 2** (`docker logs -f cnlb-lb`)
and the **browser** at <http://localhost:8081/>. Start the topology before the presentation.

| # | Command (terminal 1) | Say | Teacher should notice |
|---|---|---|---|
| 1 | `./topology/verify.sh` | "Each node is a container. The subnets have no host gateway, so packets must go through R1 and R2." | routing tables; traceroute `10.5.1.1 → 10.5.2.2 → 10.5.3.11`; TTL 62 |
| 2 | `./scripts/demo.sh curl 6` | "Round Robin: b1, b2, b3, b1, b2, b3." | the `X-Backend` header rotates |
| 3 | `./scripts/demo.sh traffic-bg 240 30` | "The client at 10.5.1.10 now sends continuous load." | dashboard: ~33% share each, lines rising |
| 4 | `./scripts/demo.sh delay b3 40` | "b3 is now a slow server. Round Robin still gives it a third of the requests." | b3 in-flight bar grows, p95 rises |
| 5 | click **Least Connections** (or `./scripts/demo.sh algo lc`) | "Least Connections sends new requests to the server with the fewest open requests." | b3's share drops well below a third (about 15–25% in our rehearsal), and the in-flight bars of all three even out |
| 6 | `./scripts/demo.sh kill b2` | "I crash b2. Health checks run every second, and 3 failures mark it DOWN." | b2 red DOWN after ~3 s; event log entry; errors tile stays 0 |
| 7 | `./scripts/demo.sh start b2` | "After 2 successful checks it is put back automatically." | b2 green UP, traffic returns |
| 8 | `./scripts/demo.sh fail b2` then `recover b2` | "The server is running but reports itself unhealthy, so it is removed anyway." | DOWN with reason `HTTP 503` |
| 9 | `./scripts/demo.sh netem 50` then `netem 0` | "tc netem adds 50 ms RTT on the R1–R2 link." | p50/p95 jump by ~50 ms, throughput drops |
| 10 | `./scripts/demo.sh failover` | "A scripted run: b2 dies at 10 s and comes back at 20 s." | per-second table: b2 column goes to 0 then returns; **0 failed**; latency spike during detection |
| 11 | open <http://localhost:8404/stats> | "HAProxy runs the same backends with equivalent settings." | HAProxy's own health view |
| 12 | *(optional)* open `packet-tracer/Software_Load_Balancer_Topology.pkt`, R1 → CLI → `show ip route`, Client → `tracert 10.5.3.11` | "The same addressing and static routing, modelled in Packet Tracer." | `S 10.5.3.0/24 via 10.5.2.2`; hops R1, R2 |
| 13 | `./scripts/demo.sh wrk 10 50` | "An independent tool, wrk, measures the same path, as a cross-check of our load generator." | requests/s and latency distribution |
| 14 | `make experiment-live` (≈1 min) | "This is how every data point was produced: netem sets +20 ms, then for our LB and HAProxy the runner starts the load, kills b2 at 8 s, restarts it at 14 s and times detection." | two result lines: req/s, p50/p95, **failed 0**, detect ≈3.5 s (ours) vs ≈5.5 s (HAProxy) |

Reset after the demo: `./scripts/demo.sh delay b3 10 && ./scripts/demo.sh algo rr`.

**Important point to explain in step 10:** no request failed, because a failed connect is
retried on another backend. But in the 3–4 seconds before the health checker marks b2 DOWN,
every request sent to b2 first waits for the 1 s connect timeout, so latency spikes and
throughput drops. Health checks decide how long that window is. Retries hide errors but cost
latency.

---

## 3a. Explaining the code (rubric: files, module interactions, code flow)

Use [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md) as the script, with the editor open next to the
terminal:

1. **File map** (§1 of the walkthrough): one sentence per file. Who owns it is in the table.
2. **Module interactions** (§2): show the diagram and say the key sentence: "`Backend` objects
   are the shared state. The health checker writes their state, the algorithm reads it, the
   proxy updates the in-flight counters, and the dashboard only reads."
3. **One request from input to output** (§4): run `./scripts/demo.sh curl 1` and follow steps
   1 → 14 through `proxy.py`, `http11.py`, `algorithms.py` and `backends.py`.
4. **Health checks** (§5): kill b2 and follow `_loop` → `check_once` → `record` → `_transition`
   while the dashboard turns red.
5. **Backend, load generator and experiment runner** (§7–8): Ali Akhter, same style.

---

## 4. What each member presents, and how

Each member should be able to explain **every** part, because the teacher may ask either of
you anything. The split below decides who *leads* each part.

### Ali Ahmed Burney – Python asyncio load balancer, RR/LC, health checks

**What to present**
1. **Architecture of the proxy** ([`lb/proxy.py`](../lb/proxy.py)): open the file and walk through
   `_handle_client` (one loop per persistent connection) → `_handle_request` (choose backend,
   retry loop) → `_exchange` (pooled connection, send, read response head) → `_send_response`
   (stream body, return connection to the pool).
2. **HTTP/1.1 handling** ([`lb/http11.py`](../lb/http11.py)): how the end of a message is found
   (`Content-Length`, `chunked`, or connection close), why hop-by-hop headers are removed, and
   when a connection can be reused (`wants_keep_alive`).
3. **Algorithms** ([`lb/algorithms.py`](../lb/algorithms.py)): both classes are ~15 lines each.
   Explain that `select()` and `active += 1` run without an `await` in between, so they are
   atomic in asyncio and need no locks.
4. **Health checks** ([`lb/health.py`](../lb/health.py)): the `record()` state machine
   (fall = 3, rise = 2), fixed-rate scheduling, and why the expected detection time is
   2.8–3.8 s (first failing check 0–1 s after the crash, then 2 more seconds, then the 0.8 s
   timeout). We measured 2.93–3.87 s (mean 3.42 s), while HAProxy needed 5.45–5.95 s (mean
   5.69 s); see report §6.3 and the note at the end of `docs/EXPERIMENTS.md`).
5. **Live demo** steps 2–8 and 10 on the dashboard.
6. **Wireshark**: health-check packets every second, and what the failure looks like on the
   wire: SYNs to 10.5.3.12 with no SYN-ACK, ours every 1 s and HAProxy's every 2 s.

**How to present it:** start from a diagram of the request life cycle (client → LB → backend
and back), then show the matching function in the code. Keep each code view under a minute and
point at only 5–10 lines. Then show it working on the dashboard.

**Questions to be ready for**
* Why asyncio instead of threads? *One thread handles thousands of connections. A connection
  waiting for the network costs almost nothing, and there are no locks because only one
  coroutine runs at a time.*
* What happens to a request that was sent to b2 just as it crashed? *If no response byte
  arrived, the connection breaks and the request is retried on another backend (GET is
  idempotent). POST uses fresh connections, so it is never sent twice by accident.*
* Why 3 failures and not 1? *A single lost packet or slow response should not remove a healthy
  server. That is a trade-off between false alarms and detection time.*
* Why does Least Connections help with a slow server? *Its requests stay in flight longer, so
  its active count is higher and new requests go elsewhere.*
* Why did throughput collapse with RR before b2 was marked DOWN, but not with LC? *Requests
  stuck on the dead b2 (waiting for the 1 s connect timeout) count as active, so LC stops
  choosing b2 even before the health checker marks it DOWN (55–65 % of throughput remains). RR
  keeps sending every third request there, so all 50 connections end up waiting: about 140 req/s,
  6–19 % of normal (report §6.3, Figure 11).*
* Why does HAProxy detect the failure later with the same settings? *Its next check starts 1 s
  after the previous one finishes, and a failing check takes the whole 1 s connect timeout, so
  failing checks are 2 s apart. Ours start every second regardless. The capture shows it.*
* When is Least Connections *worse*? *Before detection, a dead server that refuses connections
  instantly has 0 active requests, so LC keeps picking it ("black hole"). Our retry hides it,
  but it is a known weakness.*

### Ali Akhter – Docker backends, HAProxy, workload generation, experiment automation

**What to present**
1. **Topology build** ([`topology/up.sh`](../topology/up.sh)): Docker networks without a host
   gateway, containers with fixed IPs and named interfaces (`s1`, `transit`, `s3`), static
   routes installed by [`node-entrypoint.sh`](../topology/node-entrypoint.sh), and IP forwarding
   on R1/R2.
2. **Backends** ([`backend/server.py`](../backend/server.py)): `/health`, configurable delay,
   `/admin/fail`, and the `X-Backend` header used to count requests per backend.
3. **HAProxy configuration** ([`topology/haproxy.cfg`](../topology/haproxy.cfg)): show that it
   matches the Python LB (same check interval, fall/rise, timeouts, 1 retry with redispatch,
   keep-alive). Mention that HAProxy cannot change the algorithm at runtime, so the runner
   restarts it ([`start-haproxy.sh`](../topology/start-haproxy.sh)).
4. **Workload generator** ([`loadgen/core.py`](../loadgen/core.py)): closed-loop keep-alive
   clients like `wrk`, recording latency, status and backend for every request; p50/p95 and the
   per-second timeline. It was cross-checked against `wrk` (included in the image).
5. **Experiment automation** ([`experiments/run.py`](../experiments/run.py)): loop over RTT ×
   LB config × runs, kill b2 at t = 30 s and restart it at t = 45 s, poll the LB every 100 ms to
   time detection, then [`analyze.py`](../experiments/analyze.py) computes mean ± std.
6. **Results and the HAProxy comparison**, from your own `report.html`.
7. **Wireshark**: TCP handshake, several HTTP requests on one connection (keep-alive), and the
   added RTT visible in timestamps when netem is on.

**How to present it:** show the topology diagram, then run `./topology/verify.sh` live. For
results, show one chart per point (throughput, p95, failed requests, detection time) and say
the conclusion first ("without added delay HAProxy is 11–31 % faster because…"), then the numbers.

**Questions to be ready for**
* Why /30 for the transit link? *A point-to-point link needs exactly 2 host addresses; /30 gives
  4 addresses: network, R1, R2, broadcast.*
* How do you know traffic really goes through the routers? *The host has no address on the lab
  subnets, traceroute shows both routers, and the TTL drops from 64 to 62.*
* How is detection time measured? *The runner records the moment it runs `docker kill`, polls
  the LB's status every 100 ms (HAProxy's stats CSV, or our `/api/stats`), and subtracts. The
  resolution is about ±0.1 s.*
* Why is HAProxy faster? *It is written in C, uses several threads and is highly optimised.
  Our proxy runs Python on a single core, so it becomes CPU-bound at about 2,100 (RR) and 2,400
  (LC) req/s. HAProxy reached 2,300 and 3,200 req/s; there the limit was the 50 client connections
  waiting for the backends. At +20 and +50 ms the network dominates and the gap is only 2–8 %.*
* Why does throughput drop when RTT increases? *Each client waits for the response before
  sending the next request (closed loop), so throughput ≈ connections ÷ response time.*
* Why mean ± std over 3 runs? *To show the variation between runs. One run could be affected
  by background activity on the laptop.*

### Shared parts

| Shared item | Split |
|---|---|
| Topology | Akhter: how Docker builds it. Burney: routing tables and traceroute. |
| Testing | Burney: `make test` (62 tests) and what they cover. Akhter: end-to-end experiment runs. |
| Wireshark | Burney: health checks + failure/recovery. Akhter: handshake, keep-alive, RTT. |
| Report | write it together; each member writes the sections of their own component |

---

## 5. Showing both members' work on GitHub

The commit history should show who did what, honestly. Each member makes commits **from
their own account** for the work they actually do, on their own branches, and merges them via
pull requests:

```bash
# Ali Akhter, on his laptop, e.g. after adding his Wireshark screenshots and slides:
git checkout main && git pull
git checkout -b docs/wireshark-screenshots
git add docs/ slides/ && git commit -m "Add Wireshark screenshots of the handshake and keep-alive"
git push -u origin docs/wireshark-screenshots        # then open a pull request on GitHub
```

Good candidates for each member's own commits: slides, Wireshark GUI screenshots, edits to
the report sections of their own component, a re-run of the experiments, and any changes made
while studying the code (comments, an extra test, a tweak to the HAProxy config).

---

## 6. If something goes wrong during the demo

| Symptom | Quick fix |
|---|---|
| Dashboard "offline" | `docker ps` – if `cnlb-lb` is not running: `./topology/up.sh` (≈20 s) |
| A backend stays DOWN | `./scripts/demo.sh start b2` and `./scripts/demo.sh recover b2` |
| Everything slow | `./scripts/demo.sh netem 0` (an RTT may still be active) |
| Docker broken entirely | `./scripts/run_local.sh` → dashboard on <http://localhost:9081/>; then the slides/screenshots |

---

## 7. Honesty points

* The proposal says AI tools may be used and that their use will be disclosed. The technical
  report (Appendix B) and the README both contain the disclosure. Keep them.
* Only present numbers that were measured. All numbers in the report come from
  `report/data/`, and you can re-run any of them live with `make experiment-live`.
* Each of you should be able to explain every file you present. Read the code together before
  the presentation. It is heavily commented. The whole LB package is about 1,700 lines including
  comments, and the core files to know well are `proxy.py`, `algorithms.py` and `health.py`.
