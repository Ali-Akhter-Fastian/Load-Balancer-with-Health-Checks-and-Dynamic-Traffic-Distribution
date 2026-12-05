"""Turn `tcpdump -tt -n -v [-A] -r FILE` output into the short listings used in the report.

    python3 report/tools/fmt_pcap.py http S1.txt S3.txt           # one request on both subnets
    python3 report/tools/fmt_pcap.py fail FAIL.txt KILL_T START_T  # check SYNs / ARP around a crash
"""
from __future__ import annotations

import re
import sys

HEAD = re.compile(r"^(\d+\.\d+) (IP|ARP)(.*)$")
FLAGS = {"S": "SYN", "S.": "SYN, ACK", ".": "ACK", "P.": "PSH, ACK", "F.": "FIN, ACK", "R": "RST", "R.": "RST, ACK"}
SKIP_HEADERS = re.compile(r"(Date|Server|Content-Type|Accept|User-Agent)\b", re.I)
WHO = {"10.5.1.20": "our LB ", "10.5.1.21": "HAProxy", "10.5.3.12": "b2     ", "10.5.3.1": "R2     "}


def packets(path: str):
    cur = None
    for line in open(path, errors="replace").read().splitlines():
        m = HEAD.match(line)
        if m:
            if cur:
                yield cur
            cur = {"t": float(m.group(1)), "kind": m.group(2), "head": m.group(3), "body": []}
        elif cur is not None:
            cur["body"].append(line)
    if cur:
        yield cur


def parse_ip(p: dict) -> dict:
    ttl = re.search(r"ttl (\d+)", p["head"])
    p["ttl"] = int(ttl.group(1)) if ttl else None
    first = p["body"][0].strip() if p["body"] else ""
    m = re.match(r"([\d.]+)\.(\d+) > ([\d.]+)\.(\d+): Flags \[([^\]]*)\].*?length (\d+)", first)
    if m:
        p.update(proto="tcp", src=f"{m.group(1)}:{m.group(2)}", dst=f"{m.group(3)}:{m.group(4)}",
                 src_ip=m.group(1), flags=m.group(5), length=int(m.group(6)))
    else:
        m = re.match(r"([\d.]+) > ([\d.]+): (.*)", first)
        p.update(proto="other", src=m.group(1) if m else "?", dst=m.group(2) if m else "?",
                 src_ip=m.group(1) if m else "?", flags="", length=0, info=m.group(3) if m else first)
    # tcpdump -A prints the raw packet; the HTTP text starts at the method or the status line
    hm = re.search(r"(GET|POST|HEAD|PUT|DELETE|HTTP/1\.[01]) .*", "\n".join(p["body"][1:]), re.S)
    p["http"] = hm.group(0).split("\n") if hm else []
    return p


def http_listing(path: str, label: str) -> str:
    pk = [parse_ip(p) for p in packets(path) if p["kind"] == "IP"]
    streams: dict[tuple, list] = {}
    for p in pk:
        if p["proto"] == "tcp":
            streams.setdefault(tuple(sorted((p["src"], p["dst"]))), []).append(p)
    keep = [ps for ps in streams.values()
            if any(x["http"] for x in ps) and not any("/health" in " ".join(x["http"]) for x in ps)]
    if not keep:
        return f"{label}\n(no matching request in the capture)"
    ps = keep[0]
    t0 = ps[0]["t"]
    out = [label]
    for p in ps:
        line = f"{p['t'] - t0:8.4f}  {p['src']:>17} > {p['dst']:<17} TTL {p['ttl']:<3} [{FLAGS.get(p['flags'], p['flags'])}]"
        if p["length"]:
            line += f" len={p['length']}"
        out.append(line)
        for h in p["http"]:
            h = h.strip()
            if not h:
                break
            if not SKIP_HEADERS.match(h):
                out.append(f"{'':10}| {h}")
    return "\n".join(out)


def fail_listing(path: str, kill: float, start: float) -> list[str]:
    out, last_syn = [], {}
    markers = [(kill, "docker kill cnlb-b2"), (start, "docker start cnlb-b2")]
    for p in packets(path):
        while markers and p["t"] >= markers[0][0]:
            when, what = markers.pop(0)
            out.append(f"t = {when - kill:+7.3f} s  ---- {what} ----")
        tag = f"t = {p['t'] - kill:+7.3f} s"
        if p["kind"] == "ARP":
            out.append(f"{tag}  ARP     {p['head'].split(',', 1)[-1].strip()}")
            continue
        p = parse_ip(p)
        who = WHO.get(p["src_ip"], p["src_ip"])
        if p["proto"] == "tcp":
            extra = ""
            if p["flags"] == "S":
                if p["src_ip"] in last_syn:
                    extra = f"   +{p['t'] - last_syn[p['src_ip']]:.2f} s"
                last_syn[p["src_ip"]] = p["t"]
            out.append(f"{tag}  {who} {p['src']:>17} > {p['dst']:<16} [{FLAGS.get(p['flags'], p['flags'])}]{extra}")
        else:
            out.append(f"{tag}  {who} {p['src']} > {p['dst']}  {p.get('info', '')}")
    return out


if __name__ == "__main__":
    if sys.argv[1] == "http":
        print(http_listing(sys.argv[2], "S1: client 10.5.1.10 -> load balancer 10.5.1.20:8080 (captured on the LB's s1 interface)"))
        print()
        print(http_listing(sys.argv[3], "S3: the same request forwarded by the LB to a backend (captured on R2's s3 interface)"))
    else:
        print("\n".join(fail_listing(sys.argv[2], float(sys.argv[3]), float(sys.argv[4]))))
