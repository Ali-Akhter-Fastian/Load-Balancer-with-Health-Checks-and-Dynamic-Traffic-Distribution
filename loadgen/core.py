"""HTTP/1.1 load generator (closed-loop like ``wrk``, or open-loop with --rate).

Each simulated client keeps one persistent TCP connection and sends requests
back-to-back. Every request is recorded with its start time, latency, status
and the backend that answered (``X-Backend`` header), so we can report:

* throughput (successful requests per second)
* p50 / p95 / p99 latency
* requests received by each backend
* failed requests (connection errors, timeouts, HTTP 5xx) and *when* they
  happened, via a per-second timeline - needed for the failure experiments.

Several worker processes can be used (``--processes``) so the generator is not
the bottleneck when testing a fast load balancer such as HAProxy.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from lb.http11 import (
    IncompleteMessage,
    ProtocolError,
    parse_response_head,
    read_body,
    read_head,
    response_framing,
    wants_keep_alive,
)
from lb.stats import percentile


@dataclass
class LoadConfig:
    url: str
    connections: int = 50
    duration: float = 30.0
    processes: int = 1
    timeout: float = 5.0
    rate: float = 0.0  # total requests/s across all connections; 0 = closed loop (as fast as possible)
    keepalive: bool = True
    start_at: float = 0.0  # wall-clock epoch when every worker starts sending
    windows: dict[str, tuple[float, float]] = field(default_factory=dict)


# Per-request record: (start offset s, latency s, status (0 = transport error), backend, error kind)
Record = tuple[float, float, int, str, str]


def _target(url: str) -> tuple[str, int, str, str]:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError(f"only http:// URLs are supported, got {url!r}")
    port = parts.port or 80
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    host_header = parts.hostname if port == 80 else f"{parts.hostname}:{port}"
    return parts.hostname, port, path, host_header


async def _client(host: str, port: int, request: bytes, cfg: LoadConfig, end_wall: float, interval: float,
                  first_send: float, records: list[Record]) -> None:
    reader = writer = None
    next_send = first_send
    while True:
        if interval:
            now = time.time()
            if next_send >= end_wall:
                break
            if next_send > now:
                await asyncio.sleep(next_send - now)
            next_send += interval
        elif time.time() >= end_wall:
            break

        start_wall = time.time()
        t0 = time.perf_counter()
        status, backend, error = 0, "", ""
        try:
            async with asyncio.timeout(cfg.timeout):
                if writer is None:
                    reader, writer = await asyncio.open_connection(host, port)
                writer.write(request)
                await writer.drain()
                data = await read_head(reader)
                if data is None:
                    raise IncompleteMessage("server closed the connection")
                head = parse_response_head(data)
                kind, length = response_framing("GET", head)
                await read_body(reader, kind, length)
            status = head.status
            backend = head.headers.get("x-backend", "") or ""
            if not (cfg.keepalive and wants_keep_alive(head.version, head.headers)):
                writer.close()
                reader = writer = None
        except TimeoutError:
            error = "timeout"
        except ConnectionRefusedError:
            error = "connect_refused"
        except (ConnectionResetError, BrokenPipeError):
            error = "connection_reset"
        except (IncompleteMessage, asyncio.IncompleteReadError):
            error = "connection_closed"
        except ProtocolError:
            error = "bad_response"
        except OSError as exc:
            error = f"os_error_{exc.errno}"
        latency = time.perf_counter() - t0
        records.append((start_wall - cfg.start_at, latency, status, backend, error))
        if error:
            if writer is not None:
                writer.close()
            reader = writer = None
            await asyncio.sleep(0.01)  # small back-off so a dead target is not hammered in a tight loop
    if writer is not None:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def _run_worker(cfg: LoadConfig, connections: int) -> list[Record]:
    host, port, path, host_header = _target(cfg.url)
    request = (
        f"GET {path} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: cnlb-loadgen/1.0\r\n"
        f"Accept: */*\r\nConnection: {'keep-alive' if cfg.keepalive else 'close'}\r\n\r\n"
    ).encode("latin-1")
    delay = cfg.start_at - time.time()
    if delay > 0:
        await asyncio.sleep(delay)
    end_wall = cfg.start_at + cfg.duration
    records: list[Record] = []
    per_conn_interval = (cfg.connections / cfg.rate) if cfg.rate > 0 else 0.0
    tasks = []
    for i in range(connections):
        # Spread the first sends evenly in open-loop mode so requests do not arrive in bursts.
        first = cfg.start_at + (per_conn_interval * i / max(connections, 1) if per_conn_interval else 0)
        tasks.append(_client(host, port, request, cfg, end_wall, per_conn_interval, first, records))
    await asyncio.gather(*tasks)
    return records


def _worker_entry(cfg_dict: dict, connections: int) -> list[Record]:
    cfg = LoadConfig(**cfg_dict)
    return asyncio.run(_run_worker(cfg, connections))


def run_load(cfg: LoadConfig) -> dict:
    """Run the load test and return the analysed result (see ``analyse``)."""
    _target(cfg.url)  # validate early
    processes = max(1, min(cfg.processes, cfg.connections))
    if not cfg.start_at:
        cfg.start_at = time.time() + (1.0 if processes > 1 else 0.2)
    shares = [cfg.connections // processes + (1 if i < cfg.connections % processes else 0) for i in range(processes)]
    if processes == 1:
        records = asyncio.run(_run_worker(cfg, cfg.connections))
    else:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=processes, mp_context=ctx) as pool:
            futures = [pool.submit(_worker_entry, asdict(cfg), n) for n in shares]
            records = [r for f in futures for r in f.result()]
    records.sort(key=lambda r: r[0])
    return analyse(records, cfg)


# ----------------------------------------------------------------------------
# Analysis
# ----------------------------------------------------------------------------


def is_failure(record: Record) -> bool:
    return record[2] == 0 or record[2] >= 500


def summarise(records: list[Record], duration: float) -> dict:
    ok = [r for r in records if not is_failure(r)]
    latencies = sorted(r[1] * 1000.0 for r in ok)
    per_backend = Counter(r[3] or "?" for r in ok)
    errors = Counter(r[4] if r[2] == 0 else f"http_{r[2]}" for r in records if is_failure(r))
    total_ok = len(ok)
    return {
        "requests": len(records),
        "ok": total_ok,
        "failed": len(records) - total_ok,
        "duration_s": round(duration, 3),
        "throughput_rps": round(total_ok / duration, 2) if duration > 0 else 0.0,
        "latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
            "min": round(latencies[0], 3) if latencies else None,
            "p50": _round(percentile(latencies, 50)),
            "p95": _round(percentile(latencies, 95)),
            "p99": _round(percentile(latencies, 99)),
            "max": round(latencies[-1], 3) if latencies else None,
        },
        "per_backend": dict(sorted(per_backend.items())),
        "per_backend_share": {k: round(v / total_ok, 4) for k, v in sorted(per_backend.items())} if total_ok else {},
        "errors": dict(errors),
    }


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def analyse(records: list[Record], cfg: LoadConfig) -> dict:
    duration = cfg.duration
    result = {
        "config": {k: v for k, v in asdict(cfg).items() if k != "windows"},
        "summary": summarise(records, duration),
        "windows": {},
        "timeline": [],
    }
    for name, (start, end) in cfg.windows.items():
        subset = [r for r in records if start <= r[0] < end]
        result["windows"][name] = summarise(subset, max(0.0, min(end, duration) - start)) | {
            "start_s": start, "end_s": end}
    seconds = int(duration + 0.999)
    buckets: list[list[Record]] = [[] for _ in range(seconds)]
    for r in records:
        index = int(r[0])
        if 0 <= index < seconds:
            buckets[index].append(r)
    for second, bucket in enumerate(buckets):
        lat = sorted(r[1] * 1000.0 for r in bucket if not is_failure(r))
        result["timeline"].append({
            "t": second,
            "requests": len(bucket),
            "ok": len(lat),
            "failed": len(bucket) - len(lat),
            "p50_ms": _round(percentile(lat, 50)),
            "p95_ms": _round(percentile(lat, 95)),
            "per_backend": dict(Counter(r[3] or "?" for r in bucket if not is_failure(r))),
        })
    return result


def format_timeline(result: dict) -> str:
    """Per-second table: successful requests per backend and failures."""
    backends = sorted({b for row in result["timeline"] for b in row["per_backend"]})
    header = f"{'t(s)':>5} {'ok':>6} {'failed':>6} " + " ".join(f"{b:>6}" for b in backends) + f" {'p95 ms':>8}"
    lines = [header, "-" * len(header)]
    for row in result["timeline"]:
        p95 = "-" if row["p95_ms"] is None else f"{row['p95_ms']:.1f}"
        lines.append(f"{row['t']:>5} {row['ok']:>6} {row['failed']:>6} "
                     + " ".join(f"{row['per_backend'].get(b, 0):>6}" for b in backends) + f" {p95:>8}")
    return "\n".join(lines)


def format_report(result: dict) -> str:
    cfg, s = result["config"], result["summary"]
    lat = s["latency_ms"]
    fmt = lambda v: "-" if v is None else f"{v:.2f}"  # noqa: E731
    lines = [
        f"Target       {cfg['url']}",
        f"Load         {cfg['connections']} connections, {cfg['duration']:g}s, "
        f"{'closed loop' if not cfg['rate'] else str(cfg['rate']) + ' req/s'}, {cfg['processes']} process(es)",
        f"Requests     {s['requests']} total, {s['ok']} ok, {s['failed']} failed",
        f"Throughput   {s['throughput_rps']:.1f} req/s",
        f"Latency ms   mean {fmt(lat['mean'])}  p50 {fmt(lat['p50'])}  p95 {fmt(lat['p95'])}  "
        f"p99 {fmt(lat['p99'])}  max {fmt(lat['max'])}",
        "Per backend  " + "  ".join(f"{k}: {v} ({s['per_backend_share'].get(k, 0) * 100:.1f}%)"
                                    for k, v in s["per_backend"].items()),
    ]
    if s["errors"]:
        lines.append("Errors       " + ", ".join(f"{k}: {v}" for k, v in s["errors"].items()))
    for name, w in result["windows"].items():
        lines.append(f"Window {name:<8} [{w['start_s']:g}s, {w['end_s']:g}s): {w['throughput_rps']:.1f} req/s, "
                     f"p50 {fmt(w['latency_ms']['p50'])} ms, p95 {fmt(w['latency_ms']['p95'])} ms, "
                     f"failed {w['failed']}, per backend {w['per_backend']}")
    return "\n".join(lines)
