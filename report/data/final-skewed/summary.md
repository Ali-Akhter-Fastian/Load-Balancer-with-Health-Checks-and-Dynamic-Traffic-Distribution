# Results: final-skewed

### Throughput (steady state) (req/s)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 2079 ± 39 | 1156 ± 11 | 683 ± 4 |
| Python LB - Least Conn | 2419 ± 67 | 1206 ± 4 | 696 ± 2 |
| HAProxy - Round Robin | 2315 ± 14 | 1197 ± 1 | 694 ± 0 |
| HAProxy - Least Conn | 3160 ± 7 | 1314 ± 2 | 718 ± 0 |

### p50 latency (steady state) (ms)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 14.7 ± 0.6 | 33.5 ± 0.4 | 63.4 ± 0.4 |
| Python LB - Least Conn | 15.5 ± 0.5 | 35.2 ± 0.3 | 64.1 ± 0.2 |
| HAProxy - Round Robin | 11.8 ± 0.1 | 32.0 ± 0.0 | 62.2 ± 0.0 |
| HAProxy - Least Conn | 12.0 ± 0.0 | 31.9 ± 0.0 | 62.2 ± 0.0 |

### p95 latency (steady state) (ms)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 46.8 ± 0.8 | 64.4 ± 0.7 | 94.5 ± 0.9 |
| Python LB - Least Conn | 48.0 ± 0.6 | 65.8 ± 0.1 | 95.3 ± 0.3 |
| HAProxy - Round Robin | 42.0 ± 0.1 | 62.2 ± 0.0 | 92.5 ± 0.0 |
| HAProxy - Least Conn | 41.9 ± 0.1 | 62.1 ± 0.0 | 92.4 ± 0.0 |

### Failed requests per run (requests)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| Python LB - Least Conn | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| HAProxy - Round Robin | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| HAProxy - Least Conn | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |

### p95 latency while backend down (ms)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 47.9 ± 0.9 | 66.2 ± 1.7 | 98.2 ± 1.5 |
| Python LB - Least Conn | 47.7 ± 1.0 | 69.1 ± 0.7 | 98.0 ± 0.7 |
| HAProxy - Round Robin | 42.3 ± 0.0 | 62.6 ± 0.1 | 93.7 ± 0.6 |
| HAProxy - Least Conn | 42.7 ± 0.0 | 62.7 ± 0.0 | 92.9 ± 0.0 |

### Throughput while backend down (req/s)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 1356 ± 52 | 826 ± 6 | 504 ± 12 |
| Python LB - Least Conn | 2094 ± 74 | 996 ± 7 | 598 ± 10 |
| HAProxy - Round Robin | 1213 ± 2 | 673 ± 4 | 435 ± 2 |
| HAProxy - Least Conn | 2269 ± 7 | 1019 ± 0 | 579 ± 0 |

### Max latency while backend down (ms)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 1069.1 ± 9.9 | 1079.8 ± 3.7 | 1158.7 ± 5.4 |
| Python LB - Least Conn | 1070.2 ± 7.6 | 1079.0 ± 3.2 | 1220.5 ± 7.2 |
| HAProxy - Round Robin | 1044.6 ± 0.3 | 1084.2 ± 1.1 | 1111.3 ± 27.4 |
| HAProxy - Least Conn | 1048.3 ± 6.2 | 1077.0 ± 10.9 | 1144.2 ± 1.0 |

### Failure detection time (s)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 3.37 ± 0.34 | 3.40 ± 0.11 | 3.52 ± 0.35 |
| Python LB - Least Conn | 3.36 ± 0.47 | 3.54 ± 0.06 | 3.29 ± 0.21 |
| HAProxy - Round Robin | 5.47 ± 0.04 | 5.90 ± 0.05 | 5.71 ± 0.01 |
| HAProxy - Least Conn | 5.50 ± 0.03 | 5.88 ± 0.06 | 5.70 ± 0.03 |

### Re-admission time after restart (s)

| Load balancer | +0 ms RTT | +20 ms RTT | +50 ms RTT |
|---|---|---|---|
| Python LB - Round Robin | 2.57 ± 0.29 | 2.64 ± 0.07 | 2.47 ± 0.39 |
| Python LB - Least Conn | 2.55 ± 0.55 | 2.80 ± 0.04 | 2.58 ± 0.24 |
| HAProxy - Round Robin | 2.50 ± 0.02 | 2.98 ± 0.06 | 2.94 ± 0.01 |
| HAProxy - Least Conn | 2.50 ± 0.03 | 2.96 ± 0.01 | 2.93 ± 0.04 |

### Requests received by each backend (steady state, share of successful requests)

| Load balancer | RTT | b1 | b2 | b3 |
|---|---|---|---|---|
| Python LB - Round Robin | +0 ms | 33.3% | 33.3% | 33.3% |
| Python LB - Least Conn | +0 ms | 42.9% | 42.9% | 14.2% |
| HAProxy - Round Robin | +0 ms | 33.3% | 33.3% | 33.3% |
| HAProxy - Least Conn | +0 ms | 43.7% | 43.6% | 12.7% |
| Python LB - Round Robin | +20 ms | 33.3% | 33.3% | 33.3% |
| Python LB - Least Conn | +20 ms | 39.3% | 39.3% | 21.4% |
| HAProxy - Round Robin | +20 ms | 33.3% | 33.3% | 33.3% |
| HAProxy - Least Conn | +20 ms | 39.7% | 39.7% | 20.6% |
| Python LB - Round Robin | +50 ms | 33.3% | 33.3% | 33.3% |
| Python LB - Least Conn | +50 ms | 37.2% | 37.3% | 25.5% |
| HAProxy - Round Robin | +50 ms | 33.3% | 33.3% | 33.3% |
| HAProxy - Least Conn | +50 ms | 37.3% | 37.3% | 25.3% |
