"""Helpers shared by the tests: start backends + load balancer in-process on free ports."""

from __future__ import annotations

import asyncio
import json

from backend.server import BackendApp
from lb.backends import Backend
from lb.health import HealthChecker
from lb.http11 import parse_response_head, read_body, read_head, response_framing
from lb.proxy import LoadBalancer


class Reply:
    def __init__(self, status: int, headers, body: bytes):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def backend(self) -> str | None:
        return self.headers.get("x-backend")

    def json(self):
        return json.loads(self.body)


class Client:
    """A minimal persistent-connection HTTP/1.1 client for tests."""

    def __init__(self, port: int, host: str = "127.0.0.1"):
        self.host, self.port = host, port
        self.reader = self.writer = None

    async def request(self, method: str = "GET", path: str = "/", headers: dict | None = None,
                      body: bytes = b"", raw: bytes | None = None, timeout: float = 5.0) -> Reply:
        if self.writer is None:
            self.reader, self.writer = await asyncio.open_connection(self.host, self.port)
        if raw is None:
            hdrs = {"Host": f"{self.host}:{self.port}", **(headers or {})}
            if body and "Transfer-Encoding" not in hdrs:
                hdrs["Content-Length"] = str(len(body))
            raw = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
                   + "\r\n").encode() + body
        self.writer.write(raw)
        await self.writer.drain()
        async with asyncio.timeout(timeout):
            data = await read_head(self.reader)
            if data is None:
                raise ConnectionError("server closed the connection")
            head = parse_response_head(data)
            kind, length = response_framing(method, head)
            payload = await read_body(self.reader, kind, length)
        return Reply(head.status, head.headers, payload)

    async def is_closed_by_server(self, timeout: float = 1.0) -> bool:
        try:
            data = await asyncio.wait_for(self.reader.read(1), timeout)
        except (asyncio.TimeoutError, ConnectionError):
            return False
        return data == b""

    async def close(self) -> None:
        if self.writer is not None:
            self.writer.close()
            self.writer = None


async def get(port: int, path: str = "/", **kw) -> Reply:
    client = Client(port)
    try:
        return await client.request("GET", path, **kw)
    finally:
        await client.close()


class Farm:
    """Three backends + load balancer + health checker, all on 127.0.0.1."""

    def __init__(self, delays=(0, 0, 0), algorithm="roundrobin", retries=1, hc_interval=0.1, fall=2, rise=1,
                 response_timeout=5.0):
        self.delays = delays
        self.algorithm = algorithm
        self.retries = retries
        self.hc_interval = hc_interval
        self.fall, self.rise = fall, rise
        self.response_timeout = response_timeout
        self.apps: dict[str, BackendApp] = {}
        self.ports: dict[str, int] = {}

    async def start(self, health: bool = True) -> "Farm":
        for i, delay in enumerate(self.delays, start=1):
            name = f"b{i}"
            app = await BackendApp(name, delay_ms=delay).start("127.0.0.1", 0)
            self.apps[name] = app
            self.ports[name] = app.port
        self.backends = [Backend(n, "127.0.0.1", p) for n, p in self.ports.items()]
        self.lb = await LoadBalancer(self.backends, algorithm=self.algorithm, retries=self.retries,
                                     connect_timeout=0.5, response_timeout=self.response_timeout
                                     ).start("127.0.0.1", 0)
        self.checker = HealthChecker(self.backends, interval=self.hc_interval, timeout=1.0, fall=self.fall,
                                     rise=self.rise)
        if health:
            self.checker.start()
        return self

    @property
    def port(self) -> int:
        return self.lb.port

    def backend(self, name: str) -> Backend:
        return next(b for b in self.backends if b.name == name)

    async def kill(self, name: str) -> None:
        await self.apps[name].close()

    async def revive(self, name: str) -> None:
        self.apps[name] = await BackendApp(name, delay_ms=self.delays[int(name[1:]) - 1]).start(
            "127.0.0.1", self.ports[name])

    async def wait_state(self, name: str, state: str, timeout: float = 3.0) -> float:
        loop = asyncio.get_running_loop()
        start = loop.time()
        while self.backend(name).state != state:
            if loop.time() - start > timeout:
                raise AssertionError(f"{name} did not become {state} within {timeout}s")
            await asyncio.sleep(0.02)
        return loop.time() - start

    async def stop(self) -> None:
        await self.checker.stop()
        await self.lb.close()
        for app in self.apps.values():
            await app.close()
