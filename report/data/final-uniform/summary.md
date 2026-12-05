# Results: final-uniform

### Throughput (steady state) (req/s)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | 2570 ± 286 |
| Python LB - Least Conn | 2640 ± 150 |
| HAProxy - Round Robin | 3858 ± 230 |
| HAProxy - Least Conn | 3888 ± 81 |

### p50 latency (steady state) (ms)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | 18.1 ± 2.0 |
| Python LB - Least Conn | 17.7 ± 1.0 |
| HAProxy - Round Robin | 12.3 ± 0.5 |
| HAProxy - Least Conn | 12.4 ± 0.2 |

### p95 latency (steady state) (ms)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | 30.4 ± 5.1 |
| Python LB - Least Conn | 28.7 ± 2.2 |
| HAProxy - Round Robin | 16.9 ± 2.2 |
| HAProxy - Least Conn | 16.0 ± 0.6 |

### Failed requests per run (requests)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | 0.0 ± 0.0 |
| Python LB - Least Conn | 0.0 ± 0.0 |
| HAProxy - Round Robin | 0.0 ± 0.0 |
| HAProxy - Least Conn | 0.0 ± 0.0 |

### p95 latency while backend down (ms)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | - |
| Python LB - Least Conn | - |
| HAProxy - Round Robin | - |
| HAProxy - Least Conn | - |

### Throughput while backend down (req/s)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | - |
| Python LB - Least Conn | - |
| HAProxy - Round Robin | - |
| HAProxy - Least Conn | - |

### Max latency while backend down (ms)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | - |
| Python LB - Least Conn | - |
| HAProxy - Round Robin | - |
| HAProxy - Least Conn | - |

### Failure detection time (s)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | - |
| Python LB - Least Conn | - |
| HAProxy - Round Robin | - |
| HAProxy - Least Conn | - |

### Re-admission time after restart (s)

| Load balancer | +0 ms RTT |
|---|---|
| Python LB - Round Robin | - |
| Python LB - Least Conn | - |
| HAProxy - Round Robin | - |
| HAProxy - Least Conn | - |

### Requests received by each backend (steady state, share of successful requests)

| Load balancer | RTT | b1 | b2 | b3 |
|---|---|---|---|---|
| Python LB - Round Robin | +0 ms | 33.3% | 33.3% | 33.3% |
| Python LB - Least Conn | +0 ms | 33.4% | 33.3% | 33.4% |
| HAProxy - Round Robin | +0 ms | 33.3% | 33.3% | 33.3% |
| HAProxy - Least Conn | +0 ms | 33.5% | 33.3% | 33.2% |
