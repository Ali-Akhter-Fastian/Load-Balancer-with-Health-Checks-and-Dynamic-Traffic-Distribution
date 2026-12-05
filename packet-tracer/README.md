# Cisco Packet Tracer model of the topology

[`Software_Load_Balancer_Topology.pkt`](Software_Load_Balancer_Topology.pkt) is the project's
routed topology as a Cisco Packet Tracer file. It was saved in the **Packet Tracer 9.0.1** format,
so open it with Packet Tracer 9.0 or newer (older versions refuse newer files).

It models the **network layer** of the project: the two routers, the three subnets, the
addressing plan and the static routes from the proposal. Packet Tracer cannot run our Python
load balancer or HAProxy, so the load balancer, HAProxy and the backends are plain
Packet Tracer servers here. Load balancing, health checks and the experiments run in the
Docker implementation (`./topology/up.sh`), which uses exactly the same addresses.

## What is in it

| Device | Model | Interface | Address | Gateway |
|---|---|---|---|---|
| Client 10.5.1.10 | PC-PT | Fa0 → SW-S1 Fa0/1 | 10.5.1.10/24 | 10.5.1.1 |
| LB 10.5.1.20 | Server-PT | Fa0 → SW-S1 Fa0/2 | 10.5.1.20/24 | 10.5.1.1 |
| HAProxy 10.5.1.21 | Server-PT | Fa0 → SW-S1 Fa0/3 | 10.5.1.21/24 | 10.5.1.1 |
| SW-S1 | 2960-24TT | Fa0/24 → R1 Fa0/0 | (switch for S1) | |
| R1 | Router-PT | Fa0/0 | 10.5.1.1/24 (S1) | |
| | | Fa1/0 → R2 Fa1/0 (cross-over) | 10.5.2.1/30 (transit) | |
| R2 | Router-PT | Fa1/0 | 10.5.2.2/30 (transit) | |
| | | Fa0/0 → SW-S3 Fa0/24 | 10.5.3.1/24 (S3) | |
| SW-S3 | 2960-24TT | | (switch for S3) | |
| B1 10.5.3.11 | Server-PT | Fa0 → SW-S3 Fa0/1 | 10.5.3.11/24 | 10.5.3.1 |
| B2 10.5.3.12 | Server-PT | Fa0 → SW-S3 Fa0/2 | 10.5.3.12/24 | 10.5.3.1 |
| B3 10.5.3.13 | Server-PT | Fa0 → SW-S3 Fa0/3 | 10.5.3.13/24 | 10.5.3.1 |

Each server's web page (HTTP service, port 80) says which node it is and what it runs in the
real project. The addressing plan is also in the file's network description (the **i** button
at the bottom right of the logical workspace).

## Things to show with it

1. **Routing tables**: click R1 → CLI → `show ip route`. You see `C 10.5.1.0/24`,
   `C 10.5.2.0/30` and `S 10.5.3.0/24 [1/0] via 10.5.2.2`. On R2 the static route is
   `S 10.5.1.0/24 via 10.5.2.1`.
2. **Traceroute across both routers**: Client → Desktop → Command Prompt →
   `tracert 10.5.3.11`. The hops are 10.5.1.1 (R1), 10.5.2.2 (R2), then 10.5.3.11.
   The first ping or traceroute probe can time out while ARP is resolved. That is normal, so
   run it again.
3. **HTTP across the routed path**: Client → Desktop → Web Browser → `http://10.5.3.12`
   shows B2's page.
4. **Simulation mode** (bottom right): filter on ARP, ICMP, TCP and HTTP and step through a
   web request. You see ARP on each subnet, the TCP three-way handshake and the HTTP
   GET/response crossing R1 and R2, with the TTL decreasing at each router.

## Router configurations

R1:
```
hostname R1
interface FastEthernet0/0
 description S1 10.5.1.0/24 - client and load balancers
 ip address 10.5.1.1 255.255.255.0
interface FastEthernet1/0
 description transit 10.5.2.0/30 to R2
 ip address 10.5.2.1 255.255.255.252
ip route 10.5.3.0 255.255.255.0 10.5.2.2
```

R2:
```
hostname R2
interface FastEthernet1/0
 description transit 10.5.2.0/30 to R1
 ip address 10.5.2.2 255.255.255.252
interface FastEthernet0/0
 description S3 10.5.3.0/24 - backend servers
 ip address 10.5.3.1 255.255.255.0
ip route 10.5.1.0 255.255.255.0 10.5.2.1
```

## If you need to rebuild it by hand

If your Packet Tracer version cannot open the file, building it takes about 15 minutes:

1. Place 2 × Router-PT (R1, R2), 2 × 2960 switches (SW-S1, SW-S3), 1 × PC (Client) and
   5 × Server (LB, HAProxy, B1, B2, B3).
2. Cable them as in the table. Use copper straight-through cables, except R1 Fa1/0 ↔ R2 Fa1/0,
   which needs a **copper cross-over** cable.
3. On each router, open CLI and enter `enable`, `configure terminal`, then the configuration
   above. Add `no shutdown` under each interface, then `end` and `write memory`.
4. On each PC and server, go to Desktop → IP Configuration and set the address, the mask
   255.255.255.0 and the gateway from the table.
