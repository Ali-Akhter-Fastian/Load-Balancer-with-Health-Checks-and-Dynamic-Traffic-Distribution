# Code walkthrough: files, module interactions and execution flow

The rubric's demo marks include "explanation of the main code files, what each file does, how
modules interact, and the complete code/execution flow from input to output". This file is the
script for that part. Every step names the function and line, so you can open it in the
editor while you explain.

Both members should be able to explain **every** flow below. The table says who presents what.

---

## 1. File map

| File | Lines | Owner | What it does |
|---|---|---|---|
| [lb/\_\_main\_\_.py](../lb/__main__.py) | 169 | Burney | Command line, reads settings, starts the proxy, health checker and dashboard |
| [lb/proxy.py](../lb/proxy.py) | 322 | Burney | **The reverse proxy**: accepts clients, picks a backend, forwards, retries, relays the response |
| [lb/http11.py](../lb/http11.py) | 480 | Burney | HTTP/1.1 parsing and writing: request/response heads, body framing, keep-alive rules |
| [lb/algorithms.py](../lb/algorithms.py) | 100 | Burney | Round Robin and Least Connections |
| [lb/backends.py](../lb/backends.py) | 143 | Burney | One object per backend: UP/DOWN state, in-flight count, keep-alive connection pool |
| [lb/health.py](../lb/health.py) | 148 | Burney | Active health checks (`GET /health` every 1 s, fall 3 / rise 2) |
| [lb/stats.py](../lb/stats.py) | 102 | Burney | Counters, per-second history, latency percentiles, event log |
| [lb/admin.py](../lb/admin.py) | 85 | Burney | Dashboard and JSON API (`/api/stats`, change algorithm, enable/disable) |
| [lb/dashboard.html](../lb/dashboard.html) | 264 | Burney | The live dashboard page (JavaScript polls `/api/stats` every second) |
| [lb/simple_server.py](../lb/simple_server.py) | 145 | Burney | Tiny asyncio HTTP server, used by the admin API and by the backends |
| [backend/server.py](../backend/server.py) | 164 | Akhter | Backend web server: `/health`, configurable delay, `X-Backend` header, admin controls |
| [backend/\_\_main\_\_.py](../backend/__main__.py) | 46 | Akhter | Backend command line (`--name --port --delay-ms`) |
| [loadgen/core.py](../loadgen/core.py) | 278 | Akhter | Load generator: many keep-alive connections, records every request, computes metrics |
| [loadgen/\_\_main\_\_.py](../loadgen/__main__.py) | 56 | Akhter | Load generator command line |
| [experiments/run.py](../experiments/run.py) | 314 | Akhter | Runs the experiment matrix: netem RTT × load balancer × runs, with a backend crash |
| [experiments/analyze.py](../experiments/analyze.py) | 301 | Akhter | Mean ± std tables, CSV and the HTML report |
| [experiments/charts.py](../experiments/charts.py) | 144 | Akhter | SVG bar, timeline and share charts (no libraries) |
| [topology/up.sh](../topology/up.sh) | 102 | Akhter (shared) | Builds the image and starts routers, backends, both load balancers and the client |
| [topology/haproxy.cfg](../topology/haproxy.cfg) | 46 | Akhter | HAProxy configuration with settings equivalent to ours |
| [topology/node-entrypoint.sh](../topology/node-entrypoint.sh) | 13 | shared | Applies each container's static routes at start-up |
| [topology/netem.sh](../topology/netem.sh) | 30 | Akhter | Adds RTT (and loss) on the R1–R2 link with `tc netem` |
| [topology/verify.sh](../topology/verify.sh), [capture.sh](../topology/capture.sh) | 34, 28 | shared | Routing tables + traceroute; tcpdump captures for Wireshark |
| [scripts/demo.sh](../scripts/demo.sh) | ~120 | shared | One-word commands for the live demo |
| [tests/](../tests) | ~890 | shared | 62 automated tests (unit + end-to-end on localhost) |

---

## 2. How the modules interact

```
                         ┌─────────────────────────── lb (Python LB process, 10.5.1.20) ───────────────────────────┐
 client 10.5.1.10        │                                                                                          │
 loadgen/core.py ──HTTP──┼─► proxy.LoadBalancer ──uses──► http11 (parse / frame / serialize)                       │
 (or curl / browser)     │        │  │                                                                             │
                         │        │  └─select()──► algorithms.RoundRobin / LeastConnections                       │
                         │        │                     reads Backend.available / Backend.active                │
                         │        ├─acquire()/release()──► backends.Backend (state, counters, connection pool) ◄─┐│
                         │        └─record_request()───► stats.Stats ◄──record_event()──┐                       ││
                         │                                   ▲                          │                       ││
                         │ admin.AdminAPI (simple_server) ───┘ snapshot()      health.HealthChecker ─sets state─┘│
                         │   ▲ GET /api/stats every 1 s                         │  GET /health every 1 s         │
                         └───┼──────────────────────────────────────────────────┼───────────────────────────────┘
                 browser: dashboard.html                                         │
                                         R1 ── R2 (static routes, tc netem)      ▼
                                 HTTP ──────────────────────────────► backend/server.BackendApp × 3
                                                                      (b1 .11:5001, b2 .12:5002, b3 .13:5003)

 experiments/run.py ─docker exec─► loadgen in the client container; ─docker kill/start─► b2;
                    ─netem.sh─► tc on R1/R2; polls /api/stats or HAProxy's stats CSV every 100 ms
                    └─► analyze.py ─► charts.py ─► results/<name>/report.html
```

The key idea: **`Backend` objects are the shared state**. The health checker writes their
`state`. The algorithm reads `state` (through `available`) and `active`. The proxy changes
`active` and uses their connection pool. The dashboard only reads them.

---

## 3. Flow A: start-up

1. `python -m lb --backend b1=10.5.3.11:5001 ...` → `main()` →
   [`run()`](../lb/__main__.py:85)
2. One [`Backend`](../lb/backends.py:32) per `--backend` (via `parse_backend_spec`), plus a
   [`Stats`](../lb/stats.py:21) object.
3. [`LoadBalancer(...)`](../lb/proxy.py:63) gets the backends, the algorithm, retries and
   timeouts. [`HealthChecker(...)`](../lb/health.py:32) gets the same backend list.
4. `lb.start()` calls `asyncio.start_server` on 0.0.0.0:8080. The admin API starts on :8081 and
   `checker.start()` creates one check task per backend.
5. The process then waits for SIGINT/SIGTERM. All the work happens in callbacks and tasks on
   one asyncio event loop.

In Docker, [topology/up.sh](../topology/up.sh) starts this command in the `cnlb-lb` container,
after [node-entrypoint.sh](../topology/node-entrypoint.sh) has added the static routes
(10.5.3.0/24 via 10.5.1.1).

## 4. Flow B: one HTTP request, from input to output

Input: the client sends `GET / HTTP/1.1` to 10.5.1.20:8080. Output: the client receives a
backend's response with an `X-Backend: b2` header.

| # | What happens | Where |
|---|---|---|
| 1 | TCP handshake. asyncio accepts the connection and starts one coroutine for this client. It loops once per request, because HTTP/1.1 connections are persistent. | [`_handle_client`](../lb/proxy.py:143) |
| 2 | Read the request head up to the blank line (`\r\n\r\n`), with a size limit (431 if too large). | [`read_head`](../lb/http11.py:213) |
| 3 | Parse the method, target and version, and validate the headers: exactly one `Host` for HTTP/1.1, no obsolete line folding, 505 for unsupported versions. | [`parse_request_head`](../lb/http11.py:184) |
| 4 | Work out how the body is framed (`Content-Length`, chunked or none) and read it. Sending both headers is rejected as a request-smuggling attempt. The body is buffered so the request can be retried safely. | [`request_framing`](../lb/http11.py:267), [`read_body`](../lb/http11.py:358) |
| 5 | Decide keep-alive for the client side (HTTP/1.1 default on, `Connection: close` off). | [`wants_keep_alive`](../lb/http11.py:299) |
| 6 | Build the request for the backend: remove hop-by-hop headers, add `X-Forwarded-For: 10.5.1.10`, `X-Forwarded-Host/Proto` and `Via: 1.1 cnlb`, and set `Connection: keep-alive`. | [`_build_backend_request`](../lb/proxy.py:230), [`strip_hop_by_hop`](../lb/http11.py:127) |
| 7 | **Choose a backend.** Only `available` backends (state UP and not disabled) are considered, and ones already tried for this request are skipped. RR takes the next one in turn; LC takes the fewest in-flight requests. | [`_handle_request`](../lb/proxy.py:196), [`RoundRobin.select`](../lb/algorithms.py:39), [`LeastConnections.select`](../lb/algorithms.py:64), [`available`](../lb/backends.py:69) |
| 8 | `backend.active += 1` happens right after `select()`, with no `await` in between. In asyncio no other coroutine can run there, so Least Connections always sees correct counts without locks. | [proxy.py:208](../lb/proxy.py:208) |
| 9 | Get a connection: reuse an idle pooled keep-alive connection (LIFO), or open a new TCP connection with a 1 s timeout. This connection crosses R1 and R2. | [`Backend.acquire`](../lb/backends.py:75) |
| 10 | Send the request and read the response head (30 s timeout, `1xx` skipped). If a *reused* connection turns out to be closed, retry once on a fresh connection. POST etc. always use a fresh one. | [`_exchange`](../lb/proxy.py:245) |
| 11 | **If the connect fails** (refused, unreachable, 1 s timeout): `BackendFailure(retryable=True)`, so the loop picks *another* backend (`--retries 1`). This is why a crash causes delay but no failed requests. | [proxy.py:213–219](../lb/proxy.py:213) |
| 12 | Send the response to the client: status line, filtered headers, and the body streamed with the same framing (length, chunked or until close). | [`_send_response`](../lb/proxy.py:286), [`response_framing`](../lb/http11.py:283), [`relay_body`](../lb/http11.py:391) |
| 13 | Put the backend connection back into the pool, record status, latency and backend in `Stats`, then `finally: backend.active -= 1`. | [`Backend.release`](../lb/backends.py:89), [`Stats.record_request`](../lb/stats.py:42) |
| 14 | Back to step 2 for the next request on the same client connection, or close it. | [proxy.py:149](../lb/proxy.py:149) |

On the backend side, [`BackendApp.handle`](../backend/server.py:59) receives the forwarded
request through [`SimpleHTTPServer`](../lb/simple_server.py:77). It waits the configured
delay ([`_serve`](../backend/server.py:79)) and answers with JSON naming itself, its IP, the
client IP it saw (the LB's) and `X-Forwarded-For` (the real client).

## 5. Flow C: health checking and failover

| # | What happens | Where |
|---|---|---|
| 1 | One task per backend runs a loop on a **fixed-rate** schedule: a check starts every 1.0 s, measured start to start, even when checks are failing. | [`_loop`](../lb/health.py:67) |
| 2 | Each check opens a new TCP connection and sends `GET /health HTTP/1.1` with `Connection: close`. It reads the response and the small body, so the connection ends with a clean FIN. Everything must finish within 0.8 s. A 200–399 status passes. | [`check_once`](../lb/health.py:82) |
| 3 | The result updates counters: 3 consecutive failures → DOWN, 2 consecutive passes → UP. | [`record`](../lb/health.py:119) |
| 4 | On a change of state: set `backend.state`, close the pooled idle connections to a DOWN server, log a warning and add an event (shown on the dashboard). | [`_transition`](../lb/health.py:138), [lb/\_\_main\_\_.py:101](../lb/__main__.py:101) |
| 5 | From then on `backend.available` is false, so both algorithms skip it (step 7 of flow B). Re-admission is the same in reverse. | [`available`](../lb/backends.py:69) |

**Timeline when b2 is killed at t = 0:** the next check starts at 0–1 s and times out 0.8 s
later. The 2nd and 3rd follow 1 s apart, so b2 is DOWN at 2.8–3.8 s (we measured 3.1–3.7 s).
Until then, requests sent to b2 wait for the 1 s connect timeout and are retried on b1 or b3
(flow B, step 11).

## 6. Flow D: dashboard and admin API

1. The browser opens `http://localhost:8081/`. [`AdminAPI.handle`](../lb/admin.py:53) returns
   `dashboard.html`.
2. The page's JavaScript calls `GET /api/stats` every second. That response is
   [`AdminAPI.snapshot`](../lb/admin.py:39): the LB settings, every `Backend.snapshot()`, and
   `Stats.snapshot()` (rps, latency percentiles, 60 s per-backend history, events).
3. The Round Robin / Least Connections buttons → `POST /api/algorithm` →
   [`LoadBalancer.set_algorithm`](../lb/proxy.py:96). The switch takes effect for the very
   next request, with no restart.
4. Disable / Enable → `POST /api/backends/b2/disable` →
   [`set_enabled`](../lb/proxy.py:108) (maintenance mode).

## 7. Flow E: load generator

1. `python -m loadgen http://10.5.1.20:8080/ -c 50 -d 60 -p 2` → [`run_load`](../loadgen/core.py:156)
   starts 2 worker processes (so the client is not limited to one CPU core).
2. Each worker runs N [`_client`](../loadgen/core.py:68) coroutines. Each one keeps one
   keep-alive connection and sends the next request as soon as the previous response arrives
   (closed loop), or at a fixed rate with `--rate` (open loop).
3. Every request is recorded as (send time, latency, status, `X-Backend`, error).
   [`analyse`](../loadgen/core.py:213) / [`summarise`](../loadgen/core.py:183) compute
   throughput, p50/p95/p99, failures, per-backend counts and per-second timelines.

## 8. Flow F: one experiment run

[`experiments/run.py`](../experiments/run.py) [`main`](../experiments/run.py:241) loops over
RTT → run number → LB configuration (interleaved, so slow drift affects all configurations
equally). For each run, [`run_once`](../experiments/run.py:181):

1. [`set_rtt`](../experiments/run.py:145) → `topology/netem.sh` puts `tc netem delay RTT/2`
   on R1's and R2's transit interfaces.
2. [`reset_backends`](../experiments/run.py:149): all three running and healthy, with the
   workload's delays (b3 = 40 ms in the skewed workload).
3. [`select_lb`](../experiments/run.py:169): API call for our LB, or restart HAProxy with
   `BALANCE=roundrobin|leastconn`.
4. Start a [`StatePoller`](../experiments/run.py:113) thread that reads the victim's state
   every 100 ms.
5. `docker exec cnlb-client python -m loadgen ... --start-at T`. At T+30 s `docker kill cnlb-b2`,
   at T+45 s `docker start cnlb-b2`.
6. Detection time = first DOWN after the kill − kill time. Re-admission = first UP after the
   restart − restart time. Everything is saved to `results/<name>/runs/*.json`.

Then [`analyse_dir`](../experiments/analyze.py:284) → [`aggregate`](../experiments/analyze.py:80)
groups runs by (RTT, LB) → [`describe`](../experiments/analyze.py:63) computes mean, sample std,
min and max → CSV, Markdown tables and `report.html` with the [charts](../experiments/charts.py).

## 9. Network configuration files

* [topology/up.sh](../topology/up.sh) creates three Docker bridge networks with
  `gateway_mode_ipv4=isolated` and `--internal`. The host has no address on them, so the
  **only path between subnets is through R1 and R2**. Containers get fixed IPs and named
  interfaces (`s1`, `transit`, `s3`). The routers run with `net.ipv4.ip_forward=1`.
* Static routes (applied by `node-entrypoint.sh` from the `ROUTES` variable):

  | Node | Route |
  |---|---|
  | R1 | 10.5.3.0/24 via 10.5.2.2 |
  | R2 | 10.5.1.0/24 via 10.5.2.1 |
  | client, LB, HAProxy | 10.5.3.0/24 and 10.5.2.0/30 via 10.5.1.1 |
  | b1–b3 | 10.5.1.0/24 and 10.5.2.0/30 via 10.5.3.1 |

* [topology/haproxy.cfg](../topology/haproxy.cfg): `option httpchk` + `http-check send meth GET
  uri /health`, `inter 1s fall 3 rise 2`, `timeout connect 1s`, `retries 1`, `option redispatch`.
  The same settings as ours, so the comparison is fair.
* The same network is also available as a Cisco Packet Tracer model:
  [packet-tracer/](../packet-tracer/README.md).

## 10. Who explains what in the demo

| Part | Presenter | Open these files |
|---|---|---|
| Flow A (start-up), Flow B steps 1–8 | Ali Ahmed Burney | `lb/__main__.py`, `lb/proxy.py`, `lb/http11.py`, `lb/algorithms.py` |
| Flow B steps 9–14, Flow C (health checks) | Ali Ahmed Burney | `lb/backends.py`, `lb/proxy.py`, `lb/health.py` |
| Flow D (dashboard) | Ali Ahmed Burney | `lb/admin.py`, `lb/dashboard.html` |
| Backend server, Flow E (load generator) | Ali Akhter | `backend/server.py`, `loadgen/core.py` |
| Flow F (experiments), HAProxy config | Ali Akhter | `experiments/run.py`, `experiments/analyze.py`, `topology/haproxy.cfg` |
| Section 9 (network configuration) | both | `topology/up.sh`, `node-entrypoint.sh`, `netem.sh`, then `./topology/verify.sh` live |

**Tip:** explain one request end to end (Flow B) while it actually runs. Run
`./scripts/demo.sh curl 3` and point at steps 1 → 14 in the code. Then kill b2 and walk through
Flow C while the dashboard turns red.
