"""Admin / monitoring API and the live web dashboard (separate port from the proxy).

    GET  /                          live dashboard (HTML)
    GET  /api/stats                 full JSON snapshot (backends, health, traffic)
    GET  /api/events                health transitions and admin actions
    POST /api/algorithm             body {"algorithm": "leastconn"} or ?name=rr
    POST /api/backends/<name>/disable   take a backend out of rotation (maintenance)
    POST /api/backends/<name>/enable    put it back
"""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from .proxy import LoadBalancer
from .simple_server import Request, Response, SimpleHTTPServer

DASHBOARD_FILE = Path(__file__).with_name("dashboard.html")


class AdminAPI:
    def __init__(self, lb: LoadBalancer, health_settings: dict, listen: str):
        self.lb = lb
        self.health_settings = health_settings
        self.listen = listen
        self.hostname = socket.gethostname()
        self.server = SimpleHTTPServer(self.handle, server_name="cnlb-admin")

    async def start(self, host: str, port: int) -> "AdminAPI":
        await self.server.start(host, port)
        return self

    async def close(self) -> None:
        await self.server.close()

    def snapshot(self) -> dict:
        return {
            "time": time.time(),
            "hostname": self.hostname,
            "listen": self.listen,
            "algorithm": self.lb.algorithm.name,
            "retries": self.lb.retries,
            "health_check": self.health_settings,
            "backends": [b.snapshot() for b in self.lb.backends],
            "healthy_backends": sum(1 for b in self.lb.backends if b.available),
            "traffic": self.lb.stats.snapshot(),
            "events": list(self.lb.stats.events)[-50:],
        }

    async def handle(self, request: Request) -> Response:
        path = request.path.rstrip("/") or "/"
        method = request.method
        if method in ("GET", "HEAD"):
            if path in ("/", "/dashboard"):
                return Response(200, DASHBOARD_FILE.read_bytes(), "text/html; charset=utf-8",
                                [("Cache-Control", "no-store")])
            if path == "/api/stats":
                return Response.json(self.snapshot(), headers=[("Cache-Control", "no-store")])
            if path == "/api/events":
                return Response.json(list(self.lb.stats.events))
            if path == "/api/health":
                return Response.text("OK\n")
            return Response.json({"error": "not found"}, 404)

        if method == "POST":
            if path == "/api/algorithm":
                try:
                    name = request.query("name") or request.json().get("algorithm", "")
                    algorithm = self.lb.set_algorithm(name)
                except (ValueError, json.JSONDecodeError, AttributeError) as exc:
                    return Response.json({"error": str(exc)}, 400)
                return Response.json({"algorithm": algorithm})
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "backends"] and parts[3] in ("enable", "disable"):
                try:
                    backend = self.lb.set_enabled(parts[2], parts[3] == "enable")
                except KeyError:
                    return Response.json({"error": f"unknown backend {parts[2]!r}"}, 404)
                return Response.json(backend.snapshot())
            return Response.json({"error": "not found"}, 404)

        return Response.json({"error": "method not allowed"}, 405, [("Allow", "GET, HEAD, POST")])
