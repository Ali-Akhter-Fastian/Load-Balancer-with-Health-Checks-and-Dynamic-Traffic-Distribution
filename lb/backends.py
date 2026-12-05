"""Backend servers (the "server farm") and their keep-alive connection pools."""

from __future__ import annotations

import asyncio
import time
from collections import deque

UP = "UP"
DOWN = "DOWN"


class BackendConnection:
    """One TCP connection from the load balancer to a backend."""

    __slots__ = ("reader", "writer", "reused", "last_used")

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.reused = False  # True once it has carried at least one request
        self.last_used = time.monotonic()

    def usable(self) -> bool:
        return not self.writer.is_closing() and not self.reader.at_eof()

    def close(self) -> None:
        if not self.writer.is_closing():
            self.writer.close()


class Backend:
    """A backend server plus everything the load balancer knows about it."""

    def __init__(self, name: str, host: str, port: int, *, max_idle: int = 256, idle_timeout: float = 15.0):
        self.name = name
        self.host = host
        self.port = port

        # Health state, driven by the active health checker.
        self.state = UP
        self.enabled = True  # administrative switch (maintenance / drain)
        self.consecutive_ok = 0
        self.consecutive_fail = 0
        self.checks_total = 0
        self.checks_failed = 0
        self.last_check_at: float | None = None
        self.last_check_ok: bool | None = None
        self.last_check_ms: float | None = None
        self.last_check_error: str | None = None
        self.last_change_at = time.time()

        # Traffic counters.
        self.active = 0  # requests currently in flight (used by Least Connections)
        self.requests_total = 0
        self.failures_total = 0  # connect errors / timeouts / bad responses
        self.connections_opened = 0

        # Pool of idle persistent connections to this backend.
        self._idle: deque[BackendConnection] = deque()
        self._max_idle = max_idle
        self._idle_timeout = idle_timeout

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def available(self) -> bool:
        """May the load balancer send new requests here?"""
        return self.state == UP and self.enabled

    # -- connection pool ----------------------------------------------------

    async def acquire(self, connect_timeout: float, *, fresh: bool = False) -> BackendConnection:
        """Return an idle pooled connection, or open a new TCP connection."""
        now = time.monotonic()
        while self._idle and not fresh:
            conn = self._idle.pop()  # most recently used first (LIFO)
            if conn.usable() and now - conn.last_used < self._idle_timeout:
                return conn
            conn.close()
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=connect_timeout
        )
        self.connections_opened += 1
        return BackendConnection(reader, writer)

    def release(self, conn: BackendConnection, reusable: bool) -> None:
        """Give a connection back after a request finished."""
        conn.reused = True
        conn.last_used = time.monotonic()
        if reusable and conn.usable() and len(self._idle) < self._max_idle and self.state == UP:
            self._idle.append(conn)
        else:
            conn.close()

    def close_idle(self) -> None:
        while self._idle:
            self._idle.pop().close()

    @property
    def idle_connections(self) -> int:
        return len(self._idle)

    def snapshot(self) -> dict:
        return {
            "name": self.name,
            "address": self.address,
            "state": self.state,
            "enabled": self.enabled,
            "available": self.available,
            "active": self.active,
            "requests_total": self.requests_total,
            "failures_total": self.failures_total,
            "connections_opened": self.connections_opened,
            "idle_connections": self.idle_connections,
            "health": {
                "consecutive_ok": self.consecutive_ok,
                "consecutive_fail": self.consecutive_fail,
                "checks_total": self.checks_total,
                "checks_failed": self.checks_failed,
                "last_check_at": self.last_check_at,
                "last_check_ok": self.last_check_ok,
                "last_check_ms": self.last_check_ms,
                "last_check_error": self.last_check_error,
                "last_change_at": self.last_change_at,
            },
        }

    def __repr__(self) -> str:
        return f"Backend({self.name}, {self.address}, {self.state})"


def parse_backend_spec(spec: str, index: int) -> Backend:
    """Parse ``name=host:port`` or ``host:port`` (name defaults to b<index>)."""
    name, sep, address = spec.partition("=")
    if not sep:
        name, address = f"b{index}", spec
    host, sep, port = address.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ValueError(f"invalid backend {spec!r}; expected name=host:port")
    return Backend(name.strip(), host.strip(), int(port))
