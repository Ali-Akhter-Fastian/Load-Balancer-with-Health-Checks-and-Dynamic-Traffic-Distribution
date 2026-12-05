"""Backend HTTP/1.1 server used behind the load balancer.

Routes
------
GET  /health                 200 "OK" (or 503 after /admin/fail) - used by health checks
GET  /admin/fail             make /health return 503 (simulate a sick server that is still up)
GET  /admin/recover          make /health healthy again
GET  /admin/delay?ms=N       change the artificial response delay
GET  /admin/stats            JSON counters
POST /echo                   echoes the request body back
GET  /<anything>             JSON (or HTML for browsers) saying which backend answered

Query parameters on normal requests: ``?delay=MS`` (override delay for this
request) and ``?size=BYTES`` (pad the response to roughly this size).
Every response carries ``X-Backend: <name>`` so clients can see who answered.
"""

from __future__ import annotations

import asyncio
import json
import random
import socket
import time

from lb.simple_server import Request, Response, SimpleHTTPServer

PALETTE = {"b1": "#2f6fde", "b2": "#e07a1f", "b3": "#1d9a6c"}


class BackendApp:
    def __init__(self, name: str, *, delay_ms: float = 0.0, jitter_ms: float = 0.0, max_concurrency: int = 0):
        self.name = name
        self.delay_ms = delay_ms
        self.jitter_ms = jitter_ms
        self.healthy = True
        self.started_at = time.time()
        self.requests = 0
        self.health_checks = 0
        self.in_flight = 0
        self.ip = _local_ip()
        self._limit = asyncio.Semaphore(max_concurrency) if max_concurrency > 0 else None
        self.server = SimpleHTTPServer(self.handle, server_name=f"cnlb-backend/{name}")

    async def start(self, host: str, port: int) -> "BackendApp":
        await self.server.start(host, port)
        return self

    @property
    def port(self) -> int:
        return self.server.port

    async def close(self) -> None:
        await self.server.close()

    def _headers(self) -> list[tuple[str, str]]:
        return [("X-Backend", self.name)]

    async def handle(self, req: Request) -> Response:
        path = req.path
        if path == "/health":
            self.health_checks += 1
            if self.healthy:
                return Response.text("OK\n", headers=self._headers())
            return Response.text("UNHEALTHY\n", 503, headers=self._headers())
        if path.startswith("/admin/"):
            return self._admin(req)

        self.requests += 1
        self.in_flight += 1
        try:
            if self._limit is not None:
                async with self._limit:
                    return await self._serve(req)
            return await self._serve(req)
        finally:
            self.in_flight -= 1

    async def _serve(self, req: Request) -> Response:
        delay = _float(req.query("delay"), self.delay_ms)
        if self.jitter_ms:
            delay += random.uniform(0, self.jitter_ms)
        if delay > 0:
            await asyncio.sleep(delay / 1000.0)

        if req.path == "/echo":
            return Response(200, req.body, req.headers.get("content-type") or "application/octet-stream",
                            self._headers())

        info = {
            "backend": self.name,
            "backend_ip": self.ip,
            "method": req.method,
            "path": req.head.target,
            "client_ip": req.peer[0],
            "x_forwarded_for": req.headers.get("x-forwarded-for"),
            "delay_ms": round(delay, 2),
            "served": self.requests,
            "time": round(time.time(), 3),
        }
        size = int(_float(req.query("size"), 0))
        if "text/html" in (req.headers.get("accept") or ""):
            return Response(200, self._html(info).encode(), "text/html; charset=utf-8", self._headers())
        if size > 0:
            info["padding"] = "x" * max(0, size - 300)
        return Response.json(info, headers=self._headers())

    def _admin(self, req: Request) -> Response:
        action = req.path[len("/admin/"):]
        if action == "fail":
            self.healthy = False
        elif action == "recover":
            self.healthy = True
        elif action == "delay":
            self.delay_ms = _float(req.query("ms"), self.delay_ms)
            if req.query("jitter") is not None:
                self.jitter_ms = _float(req.query("jitter"), self.jitter_ms)
        elif action != "stats":
            return Response.json({"error": f"unknown admin action {action!r}"}, 404)
        return Response.json(self.status(), headers=self._headers())

    def status(self) -> dict:
        return {
            "backend": self.name,
            "ip": self.ip,
            "healthy": self.healthy,
            "delay_ms": self.delay_ms,
            "jitter_ms": self.jitter_ms,
            "requests": self.requests,
            "health_checks": self.health_checks,
            "in_flight": self.in_flight,
            "uptime_s": round(time.time() - self.started_at, 1),
        }

    def _html(self, info: dict) -> str:
        color = PALETTE.get(self.name, "#7a4cc2")
        rows = "".join(
            f"<tr><td>{k}</td><td>{_escape(str(v))}</td></tr>" for k, v in info.items() if k != "padding"
        )
        return f"""<!doctype html><html><head><meta charset="utf-8"><title>{self.name}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:15px system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;background:#f4f5f7}}
.card{{background:#fff;border-radius:12px;padding:28px 34px;box-shadow:0 2px 12px #0002;border-top:8px solid {color}}}
h1{{margin:0 0 4px;color:{color};font-size:40px}} td{{padding:3px 12px 3px 0}} td:first-child{{color:#667}}</style></head>
<body><div class="card"><h1>Served by {self.name.upper()}</h1><p>Refresh the page to see the load balancer pick the next backend.</p>
<table>{rows}</table></div></body></html>"""


def _float(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _local_ip() -> str:
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"
