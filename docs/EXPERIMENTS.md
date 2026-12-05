# Experimental methodology

This implements Section 7 of the proposal: at least **three network conditions**, at least
**three runs per condition**, a backend **terminated at t ≈ 30 s**, and mean ± standard
deviation for every metric.

## Running

```bash
./topology/up.sh                 # topology must be running and healthy
make experiments-full            # = python3 -m experiments.run --preset full    (~45 min)
make experiments-quick           # = python3 -m experiments.run --preset quick   (~6 min rehearsal)
```

Results go to `results/<timestamp>/`:

| File | Content |
|---|---|
| `experiment.json` | the exact settings used |
| `runs/rtt<R>_<lb>_run<N>.json` | everything about one run: per-second timeline, windows, kill/restart times, state transitions |
| `summary.csv` | one row per (RTT, LB): mean/std/min/max of every metric and per-backend shares |
| `summary.md` | the same as Markdown tables for the report |
| `report.html` | charts (grouped bars with ±std error bars, failure timelines) and tables |

To rebuild the report from existing runs: `python3 -m experiments.analyze results/<timestamp>`.

Useful options: `--rtts 0,20,50,100`, `--runs 5`, `--lbs custom-rr,haproxy-rr`,
`--workload uniform|skewed`, `--no-failure`, `-c 100` (connections), `--duration 60
--kill-at 30 --restart-at 45`.

## Design

| Factor | Values (`full` preset) |
|---|---|
| Network condition (controlled variable) | extra RTT on the R1–R2 link via `tc netem`: **+0, +20, +50 ms** (half the delay applied in each direction) |
| Load balancer | Python LB Round Robin, Python LB Least Connections, HAProxy roundrobin, HAProxy leastconn |
| Repetitions | 3 per (RTT, LB), interleaved so slow drift on the laptop affects all configurations equally |
| Workload | 50 keep-alive connections from the client (10.5.1.10), closed loop, 60 s per run |
| Backend service times | `skewed`: b1 = 10 ms, b2 = 10 ms, b3 = 40 ms (shows the RR vs LC difference); `uniform`: all 10 ms |
| Failure injection | `docker kill cnlb-b2` at **t = 30 s**, `docker start cnlb-b2` at **t = 45 s** |

Before every run the runner restarts any stopped backend, resets the delays, clears the
`/health` failure flag, selects the algorithm (an API call for the Python LB, a container
restart for HAProxy) and waits until the load balancer reports all three backends UP. The load
generator processes start at an agreed wall-clock time, so the kill happens at a known offset.

## Metrics

| Metric | Definition |
|---|---|
| Throughput | successful responses per second in the **steady window** [2 s, kill) |
| p50 / p95 latency | percentiles of successful-request latency in the steady window, measured by the client |
| Requests per backend | share of successful requests answered by b1/b2/b3 (from the `X-Backend` response header) |
| Failed requests | connection errors + timeouts + HTTP 5xx over the whole run |
| p95 while backend down | p95 latency in the window [kill, restart) |
| Throughput while backend down | successful responses per second in [kill, restart): shows how hard the detection period hits |
| Max latency while backend down | slowest successful request in [kill, restart): ≈ connect timeout + retry when requests hit the dead backend |
| Failure-detection time | (first time the LB reports b2 DOWN) − (time of `docker kill`); status polled every 100 ms |
| Re-admission time | (first time the LB reports b2 UP) − (time of `docker start`); includes the container start (≈0.5 s) |

Mean and sample standard deviation are computed over the runs of each (RTT, LB) pair. Min/max
are also in `summary.csv`, so ranges can be reported where appropriate.

## Making the comparison fair (equivalent settings)

| Setting | Python LB | HAProxy (`topology/haproxy.cfg`) |
|---|---|---|
| Health check | `GET /health` every 1 s | `option httpchk` + `http-check send meth GET uri /health`, `inter 1s` |
| Check timeout | 0.8 s | `timeout check 800ms` (connect part bounded by `timeout connect 1s`) |
| Mark down / up | fall 3 / rise 2 | `fall 3 rise 2` |
| Backend connect timeout | 1 s | `timeout connect 1s` |
| Retry on another server | 1 (`--retries 1`) | `retries 1` + `option redispatch` |
| Retry when a reused connection dies before the response | yes (idempotent requests) | `retry-on conn-failure empty-response` |
| Keep-alive client and server side | yes, pooled | `option http-keep-alive` |
| Network position | 10.5.1.20 on S1 | 10.5.1.21 on S1 (same path through R1, R2) |

Without `retry-on … empty-response`, HAProxy returns errors for the few requests that are in
flight on b2 at the moment it is killed. Our test runs measured 12–18 failed requests per run in
that case, versus 0 with the setting. That is a nice point for the discussion.

## Things to discuss in the report

The numbers below are from the final run in the technical report (`report/data/final-skewed`:
36 runs, 2.92 million requests). Your own runs will differ a little.

* **Throughput vs RTT.** With a closed loop, throughput ≈ connections ÷ mean response time, so it
  falls as RTT rises (our RR: 2,079 → 1,156 → 683 req/s at +0/+20/+50 ms; 50 ÷ 73 ms ≈ 685). The gap
  between the load balancers shrinks because the network, not the proxy's CPU, becomes the
  bottleneck: HAProxy is 11 % (RR) / 31 % (LC) faster at +0 ms, but only 2–8 % at +20/+50 ms.
* **Round Robin vs Least Connections.** With b3 slower, RR still sends it a third of the
  requests, so p95 is set by b3. LC sends it 14.2 % (ours) / 12.7 % (HAProxy) at +0 ms, which raises
  throughput by 16 % / 37 %. LC equalises in-flight requests, so by Little's law each backend's rate
  is ∝ 1 / response time: (1/44) ÷ (2/14 + 1/44) = 13.7 % for b3 at +0 ms, 21.0 % at +20 ms and
  25.4 % at +50 ms (measured 21.4 % and 25.5 %). As RTT grows, b3's extra 30 ms matters less and the
  share moves back toward a third.
* **Detection time.** With checks every 1 s and fall 3, the first failing check starts 0–1 s
  after the kill and the third one times out 2 s + 0.8 s later. So the expected time is
  2.8–3.8 s; we measured 2.93–3.87 s (mean 3.42 s, 18 runs). HAProxy took 5.45–5.95 s (mean 5.69 s)
  with the same `inter 1s fall 3`. The note at the end of this file explains why, using a packet capture.
* **Failure window.** A killed container's IP disappears, so connects to it wait for the 1 s
  connect timeout before the retry. No request fails, but with RR every third request waits, all
  50 connections are soon stuck, and throughput collapses to 125–140 req/s (6–19 % of normal) until
  the backend is marked DOWN: 50 × 3 requests ÷ ≈1.05 s ≈ 143 req/s. The slowest requests take
  1.05–1.2 s. **LC avoids most of this by itself**: requests stuck on b2 keep its active count high,
  so LC keeps sending to b1/b3 and holds 55–65 % of normal throughput. The window p95 hides all of
  this (it barely moves), so look at the per-second timeline and the window throughput. Passive
  health checking (marking a backend DOWN after a failed connect) would shorten the window for RR.
* **Python vs C.** The Python LB is single-threaded and CPU-bound at about 2,100 (RR) and 2,400 (LC)
  req/s on our laptop. HAProxy (multi-threaded C) was limited by the closed loop itself: with RR,
  b3's 40 ms is in every third request, so HAProxy RR reaches only ≈2,300 req/s and HAProxy LC ≈3,200.

## Caveats

Everything runs on one laptop, so the load generator, both load balancers and the backends
share CPU cores. The idle load balancer still sends its health checks during the other's runs
(2 small requests per second per backend). Results are therefore relative comparisons under
identical conditions, not absolute capacity numbers.

## Note: why HAProxy detects a dead backend later (packet capture)

We captured on R2 while b2 was killed and restarted, with both load balancers checking it
(`./topology/capture.sh r2 s3 25 "host 10.5.3.12 or arp"`, then filter
`ip.dst == 10.5.3.12 && tcp.flags.syn == 1` in Wireshark, as in `docs/WIRESHARK.md` §6):

| | Python LB (10.5.1.20) | HAProxy (10.5.1.21) |
|---|---|---|
| Check SYNs while b2 is down | every **1.0 s** | every **2.0 s** |
| Why | fixed-rate schedule: a new check starts every second, each one gives up after 0.8 s | the next check is scheduled `inter` (1 s) after the previous one *finishes*, and a failing check only finishes when its 1 s connect timeout expires |
| b2 marked DOWN after the kill | ≈3.5 s | ≈5.3 s |
| Check connection closed with | FIN | RST |

So both use "every 1 s, down after 3", but they mean different things by "every 1 s" once
checks start timing out. HAProxy's `fastinter` and `downinter` settings, or a shorter
`timeout connect`, would bring its detection time closer to ours. We kept the defaults so
that both configurations read the same.

The capture also shows what the network does during a short outage. R2 still has b2's MAC in
its ARP cache (an entry stays REACHABLE for about 15–45 s), so it keeps forwarding SYNs that
are never answered. There is no ARP request and no ICMP "host unreachable" during a 9 s
outage. When b2 restarts, it sends a gratuitous ARP and the next check succeeds.
