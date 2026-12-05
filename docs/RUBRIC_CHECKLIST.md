# Rubric checklist

This file maps every item in the course rubric (*CS3001 Project Evaluation Rubric, Fall 2026*)
and every commitment in our proposal to the place in this repository that satisfies it. Use it
before submitting and while preparing the demo.

## What to submit

| Item | File | How to produce it |
|---|---|---|
| Project code (ZIP), named after the project title | `Software-Load-Balancer-with-Health-Checks-and-Dynamic-Traffic-Distribution.zip` | see "Building the ZIP" below |
| Technical report (PDF) | [`report/Technical_Report.pdf`](../report/Technical_Report.pdf) | `python3 report/build_report.py` |

### Building the ZIP

From a clean checkout of `main` (only committed files are packed, without `results/` or
`__pycache__`):

```bash
mkdir -p submission
git archive --format=zip \
  --prefix=Software-Load-Balancer-with-Health-Checks-and-Dynamic-Traffic-Distribution/ \
  -o submission/Software-Load-Balancer-with-Health-Checks-and-Dynamic-Traffic-Distribution.zip HEAD
cp report/Technical_Report.pdf submission/
```

## Marks breakdown

| Criterion | Marks | Evidence |
|---|---|---|
| Project proposal | 1 | Already submitted. Every proposal item is implemented (table below). |
| Technical report | 2 | [`report/Technical_Report.pdf`](../report/Technical_Report.pdf), sections listed below |
| Working demonstration | 7 | Live POC with the steps in [PRESENTATION_GUIDE.md](PRESENTATION_GUIDE.md) §3 and §3a |

## Technical report: required sections

| Rubric requirement | Report section |
|---|---|
| Abstract | §1 (page 1) |
| Introduction and project objectives | §2, with an objectives → section table |
| Network architecture / topology diagram | §3: topology figure, addressing table, §3.1 networking concepts (isolated bridges, static routes, netem), §3.2 routing tables and traceroute |
| Implementation details | §4.1–4.4: startup, request flow, dashboard (screenshot), RR/LC code, health checks, HAProxy equivalence table, modules, tests |
| Experimental evaluation | §5: workflow figure, design table (workloads, RTTs, runs, failure schedule) and metric definitions |
| Results and performance metrics | §6.1–6.6: throughput/latency tables and charts, distribution per backend, failure detection and failed requests, comparison with HAProxy, wrk cross-check, packet analysis |
| Screenshots of the working demo | §7: demo-step table, RR curl output, dashboard with b2 DOWN, HAProxy stats page, dashboard with LC, failover output, `make test` (normal dashboard in §4.2) |
| Conclusion and key findings | §8, with limitations and future work |
| (extra) | References, Appendix A reproduction commands, Appendix B contributions and AI-use disclosure |

"Concise" means no padding. Every table and chart in §6 is generated from the measured data in
`report/data/`, so the text and numbers cannot drift apart.

## Working demonstration (7 marks)

| Rubric point | What we show | Where |
|---|---|---|
| Working functionality and correctness of the core POC | Live traffic through the routed topology; RR then LC; kill b2 → DOWN in ≈3 s, 0 failed requests, traffic moves to b1/b3; restart → UP after 2 checks; same with HAProxy | [PRESENTATION_GUIDE.md](PRESENTATION_GUIDE.md) §3 steps 1–11; `make test` (62 tests) |
| CN concepts, protocols, architecture and configuration | 2 routers, 3 subnets, static routes, traceroute, TTL 64 → 62, tc netem RTT, TCP handshake, HTTP/1.1 keep-alive and framing, X-Forwarded-For/Via, health checks on the wire, gratuitous ARP on restart | `./topology/verify.sh`, [WIRESHARK.md](WIRESHARK.md), [packet-tracer/](../packet-tracer/), report §3 and §6.6 |
| Main code files, module interactions, code flow from input to output | File map, interaction diagram, one request traced through 14 steps with line numbers, health-check loop, dashboard, load generator, experiment runner | [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md); guide §3a |
| Experiments, results and project-specific metrics | `make experiment-live` (≈1 min live run: kill/restart with detection time), `./scripts/demo.sh wrk`, then results tables/charts from the report | guide §3 steps 13–14; report §6 |

## Proposal commitments (the "official project document" we follow)

### Core POC (proposal §6)

| # | Proposal item | Implemented in | Verified by |
|---|---|---|---|
| 1 | Three backend HTTP services, configurable delay, `/health` | [`backend/server.py`](../backend/server.py) | the integration tests start real backends ([`tests/support.py`](../tests/support.py)); `./scripts/demo.sh delay b3 50` |
| 2 | Python asyncio reverse proxy on TCP 8080 | [`lb/proxy.py`](../lb/proxy.py), [`lb/http11.py`](../lb/http11.py) | `tests/test_proxy.py`, `tests/test_http11.py` |
| 3 | Round Robin and Least Connections | [`lb/algorithms.py`](../lb/algorithms.py) | `tests/test_algorithms.py`; report §6.2 |
| 4 | Health check every 1 s, DOWN after 3 failures | [`lb/health.py`](../lb/health.py) (`interval 1.0`, `fall 3`, `rise 2`) | `tests/test_health.py`; report §6.3 (detection time per run) |
| 5 | Remove unhealthy backend, re-admit after recovery | `Backend.available` + health state machine | report §6.3 timelines; live kill/start |
| 6 | Same workload on HAProxy, equivalent settings | [`topology/haproxy.cfg`](../topology/haproxy.cfg) | report §4.3 Table 4, §6.4 |
| 7 | Wireshark: TCP, HTTP/1.1, health checks, failure/recovery | [`topology/capture.sh`](../topology/capture.sh), [WIRESHARK.md](WIRESHARK.md) | report §6.6 decoded captures |

### Architecture, addressing, protocols (proposal §3–5)

| Proposal item | Implemented in |
|---|---|
| Two routers, three subnets, not localhost only | [`topology/up.sh`](../topology/up.sh): isolated `--internal` bridges, R1/R2 containers with IP forwarding |
| Exact addressing plan (10.5.1.0/24, 10.5.2.0/30, 10.5.3.0/24, hosts .10/.20/.11–.13) | `topology/up.sh`; report Table 2; Packet Tracer model |
| Static routing; show routing tables and one traceroute | `./topology/verify.sh`; report §3.2 |
| TCP, HTTP/1.1, asyncio, Docker, HAProxy, wrk, Wireshark/tcpdump, tc netem | all used: see report §4 and §6 |

### Experiments and metrics (proposal §7–8)

| Proposal item | Where |
|---|---|
| ≥ 3 network conditions (RTT via tc netem on the routed link) | +0, +20, +50 ms ([`topology/netem.sh`](../topology/netem.sh)) |
| ≥ 3 runs per condition | 3 runs × 4 configurations × 3 RTTs = 36 runs ([`experiments/run.py`](../experiments/run.py)) |
| Backend killed at ≈ t = 30 s | b2 killed at 30 s, restarted at 45 s, in every run |
| Mean and standard deviation | every table in report §6 is mean ± sample std |
| Requests per second | report §6.1 |
| p50 and p95 latency | report §6.1 (and p95 during the failure window, §6.3) |
| Requests per backend | report §6.2 |
| Failure-detection time | report §6.3 |
| Failed requests during failure | report §6.3 |
| Custom LB vs HAProxy | report §6.4 |
| RR vs LC under varying workloads | skewed (b3 slower) and uniform workloads, report §6.2 |
| Packet traces: TCP establishment, HTTP/1.1, health checks, failure/recovery | report §6.6 |

### Team responsibilities and AI use (proposal §9–10)

| Proposal item | Where |
|---|---|
| Ali Akhter: backends, HAProxy, workload generation, experiment automation | his parts of the talk in [PRESENTATION_GUIDE.md](PRESENTATION_GUIDE.md) §4; report Appendix B |
| Ali Ahmed Burney: asyncio LB, RR/LC, health checks | same |
| AI-use disclosure | README "AI-use disclosure"; report Appendix B |

## Known gaps (be ready to answer honestly)

* The proposal lists netem "delay and loss". The measured conditions vary **delay** (RTT) only.
  `./topology/netem.sh` also accepts a loss percentage (`./topology/netem.sh 20 1` = +20 ms, 1 %
  loss), so loss can be shown live, but it is not part of the measured results.
* Routing is done by Linux routers in containers with static routes, not FRRouting (the proposal
  lists "network namespaces / FRRouting"; static routing is what §5 of the proposal chose).
* The Packet Tracer file is a model of the same addressing and routing for the slides. The
  measurements come from the Docker topology.
