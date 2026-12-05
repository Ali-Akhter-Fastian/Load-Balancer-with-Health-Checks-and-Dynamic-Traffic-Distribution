"""Command-line entry point:  python3 -m lb --backend b1=10.5.3.11:5001 ...

Example (local, no Docker):
    python3 -m lb --listen 127.0.0.1:8080 --admin 127.0.0.1:8081 \\
        --backend b1=127.0.0.1:5001 --backend b2=127.0.0.1:5002 --backend b3=127.0.0.1:5003
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal

from .admin import AdminAPI
from .algorithms import canonical_name
from .backends import parse_backend_spec
from .health import HealthChecker
from .proxy import LoadBalancer
from .stats import Stats

log = logging.getLogger("lb")


def split_hostport(value: str) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep or not port.isdigit():
        raise argparse.ArgumentTypeError(f"expected host:port, got {value!r}")
    return host or "0.0.0.0", int(port)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m lb", description="Python asyncio HTTP/1.1 software load balancer")
    p.add_argument("--config", help="JSON file with the same keys as the long options (CLI flags win)")
    p.add_argument("--listen", default=None, help="proxy address (default 0.0.0.0:8080)")
    p.add_argument("--admin", default=None, help="dashboard/admin API address (default 0.0.0.0:8081, 'off' to disable)")
    p.add_argument("--backend", action="append", default=None, metavar="NAME=HOST:PORT",
                   help="backend server (repeat for each backend)")
    p.add_argument("--algorithm", default=None, help="roundrobin (rr) or leastconn (lc); default roundrobin")
    p.add_argument("--retries", type=int, default=None, help="retry a failed connect on another backend N times (default 1)")
    p.add_argument("--connect-timeout", type=float, default=None, help="backend connect timeout seconds (default 1.0)")
    p.add_argument("--response-timeout", type=float, default=None, help="backend response timeout seconds (default 30)")
    p.add_argument("--client-timeout", type=float, default=None, help="idle client keep-alive timeout seconds (default 60)")
    p.add_argument("--hc-interval", type=float, default=None, help="health check interval seconds (default 1.0)")
    p.add_argument("--hc-timeout", type=float, default=None, help="health check timeout seconds (default 0.8)")
    p.add_argument("--hc-fall", type=int, default=None, help="failed checks before marking DOWN (default 3)")
    p.add_argument("--hc-rise", type=int, default=None, help="passed checks before marking UP again (default 2)")
    p.add_argument("--hc-path", default=None, help="health check path (default /health)")
    p.add_argument("--access-log", action="store_true", default=None, help="log every proxied request")
    p.add_argument("--log-level", default=None, help="DEBUG, INFO, WARNING (default INFO)")
    return p


DEFAULTS = {
    "listen": "0.0.0.0:8080",
    "admin": "0.0.0.0:8081",
    "backend": [],
    "algorithm": "roundrobin",
    "retries": 1,
    "connect_timeout": 1.0,
    "response_timeout": 30.0,
    "client_timeout": 60.0,
    "hc_interval": 1.0,
    "hc_timeout": 0.8,
    "hc_fall": 3,
    "hc_rise": 2,
    "hc_path": "/health",
    "access_log": False,
    "log_level": "INFO",
}


def resolve_settings(args: argparse.Namespace) -> dict:
    settings = dict(DEFAULTS)
    if args.config:
        with open(args.config, encoding="utf-8") as fh:
            settings.update({k.replace("-", "_"): v for k, v in json.load(fh).items()})
    for key, value in vars(args).items():
        if key != "config" and value is not None:
            settings[key] = value
    return settings


async def run(settings: dict) -> None:
    backends = [parse_backend_spec(spec, i + 1) for i, spec in enumerate(settings["backend"])]
    if not backends:
        raise SystemExit("error: give at least one --backend NAME=HOST:PORT")
    stats = Stats()
    lb = LoadBalancer(
        backends,
        algorithm=settings["algorithm"],
        retries=settings["retries"],
        connect_timeout=settings["connect_timeout"],
        response_timeout=settings["response_timeout"],
        client_idle_timeout=settings["client_timeout"],
        stats=stats,
        access_log_enabled=settings["access_log"],
    )

    def on_transition(backend, old, new, reason):
        stats.record_event("health", f"{backend.name} {old} -> {new}: {reason}", backend=backend.name,
                           old_state=old, new_state=new)

    health_settings = {
        "interval_s": settings["hc_interval"],
        "timeout_s": settings["hc_timeout"],
        "fall": settings["hc_fall"],
        "rise": settings["hc_rise"],
        "path": settings["hc_path"],
    }
    checker = HealthChecker(
        backends,
        interval=settings["hc_interval"],
        timeout=settings["hc_timeout"],
        fall=settings["hc_fall"],
        rise=settings["hc_rise"],
        path=settings["hc_path"],
        on_transition=on_transition,
    )

    host, port = split_hostport(settings["listen"])
    await lb.start(host, port)
    admin = None
    if str(settings["admin"]).lower() not in ("off", "none", ""):
        ahost, aport = split_hostport(settings["admin"])
        admin = await AdminAPI(lb, health_settings, settings["listen"]).start(ahost, aport)
    checker.start()

    log.info("load balancer listening on %s (algorithm=%s, retries=%d)", settings["listen"], lb.algorithm.name,
             lb.retries)
    for b in backends:
        log.info("  backend %-4s %s", b.name, b.address)
    log.info("health checks: GET %s every %ss, timeout %ss, fall=%d, rise=%d", settings["hc_path"],
             settings["hc_interval"], settings["hc_timeout"], settings["hc_fall"], settings["hc_rise"])
    if admin:
        log.info("dashboard: http://%s/", settings["admin"].replace("0.0.0.0", "localhost"))
    stats.record_event("start", f"load balancer started with {len(backends)} backends, algorithm {lb.algorithm.name}")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover (Windows)
            pass
    await stop.wait()
    log.info("shutting down")
    await checker.stop()
    if admin:
        await admin.close()
    await lb.close()


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = resolve_settings(args)
    try:
        settings["algorithm"] = canonical_name(settings["algorithm"])
    except ValueError as exc:
        raise SystemExit(f"error: {exc}")
    logging.basicConfig(level=getattr(logging, str(settings["log_level"]).upper(), logging.INFO),
                        format="%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
