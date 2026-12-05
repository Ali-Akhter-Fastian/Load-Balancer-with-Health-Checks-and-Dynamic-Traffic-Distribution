"""Active health checking.

Every ``interval`` seconds the load balancer opens a new TCP connection to
each backend and sends ``GET /health``. A check passes when a 2xx/3xx
response arrives within ``timeout`` seconds.

State machine per backend (same semantics as HAProxy's ``fall``/``rise``):

    UP   --(fall consecutive failed checks)-->  DOWN   (removed from traffic)
    DOWN --(rise consecutive passed checks)-->  UP     (re-admitted)

With interval=1s and fall=3 a dead backend is detected roughly 2-4 seconds
after it fails (the first failing check can come up to one interval late,
and each failing check can take up to ``timeout`` seconds).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable, Sequence

from .backends import DOWN, UP, Backend
from .http11 import parse_response_head, read_body, read_head, response_framing

log = logging.getLogger("lb.health")

TransitionCallback = Callable[[Backend, str, str, str], None]


class HealthChecker:
    def __init__(
        self,
        backends: Sequence[Backend],
        *,
        interval: float = 1.0,
        timeout: float = 0.8,
        fall: int = 3,
        rise: int = 2,
        path: str = "/health",
        on_transition: TransitionCallback | None = None,
    ):
        if interval <= 0 or timeout <= 0 or fall < 1 or rise < 1:
            raise ValueError("interval/timeout must be > 0 and fall/rise >= 1")
        self.backends = list(backends)
        self.interval = interval
        self.timeout = timeout
        self.fall = fall
        self.rise = rise
        self.path = path
        self.on_transition = on_transition
        self._tasks: list[asyncio.Task] = []

    # -- lifecycle ------------------------------------------------------------

    def start(self) -> None:
        for backend in self.backends:
            self._tasks.append(asyncio.create_task(self._loop(backend), name=f"health-{backend.name}"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    async def _loop(self, backend: Backend) -> None:
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        while True:
            ok, latency_ms, error = await self.check_once(backend)
            self.record(backend, ok, latency_ms, error)
            # Fixed-rate schedule: one check per interval, measured start-to-start.
            next_at += self.interval
            delay = next_at - loop.time()
            if delay < 0:
                next_at, delay = loop.time(), 0
            await asyncio.sleep(delay)

    # -- one probe --------------------------------------------------------------

    async def check_once(self, backend: Backend) -> tuple[bool, float, str | None]:
        """Run a single HTTP health check. Returns (passed, latency_ms, error)."""
        started = time.perf_counter()
        writer = None
        try:
            async with asyncio.timeout(self.timeout):
                reader, writer = await asyncio.open_connection(backend.host, backend.port)
                writer.write(
                    (
                        f"GET {self.path} HTTP/1.1\r\n"
                        f"Host: {backend.host}:{backend.port}\r\n"
                        "User-Agent: cnlb-healthcheck/1.0\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("latin-1")
                )
                await writer.drain()
                head = await read_head(reader)
                if head is None:
                    raise ConnectionError("connection closed without a response")
                response = parse_response_head(head)
                # Read the (small) body so the connection ends with a clean FIN
                # instead of a RST - this keeps Wireshark captures readable.
                kind, length = response_framing("GET", response)
                await read_body(reader, kind, length, max_size=64 * 1024)
            ok = 200 <= response.status < 400
            error = None if ok else f"HTTP {response.status}"
        except TimeoutError:
            ok, error = False, f"timeout after {self.timeout:g}s"
        except Exception as exc:  # refused, unreachable, reset, malformed reply ...
            ok, error = False, f"{type(exc).__name__}: {exc}".rstrip(": ")
        finally:
            if writer is not None:
                writer.close()
        return ok, (time.perf_counter() - started) * 1000.0, error

    # -- state machine ------------------------------------------------------------

    def record(self, backend: Backend, ok: bool, latency_ms: float, error: str | None) -> None:
        """Apply one check result to the backend's fall/rise state machine."""
        backend.checks_total += 1
        backend.last_check_at = time.time()
        backend.last_check_ok = ok
        backend.last_check_ms = round(latency_ms, 2)
        backend.last_check_error = error
        if ok:
            backend.consecutive_ok += 1
            backend.consecutive_fail = 0
            if backend.state == DOWN and backend.consecutive_ok >= self.rise:
                self._transition(backend, UP, f"{self.rise} consecutive checks passed")
        else:
            backend.checks_failed += 1
            backend.consecutive_fail += 1
            backend.consecutive_ok = 0
            if backend.state == UP and backend.consecutive_fail >= self.fall:
                self._transition(backend, DOWN, f"{self.fall} consecutive checks failed ({error})")

    def _transition(self, backend: Backend, new_state: str, reason: str) -> None:
        old_state = backend.state
        backend.state = new_state
        backend.last_change_at = time.time()
        if new_state == DOWN:
            backend.close_idle()  # pooled connections to a dead server are useless
            log.warning("backend %s (%s) is DOWN: %s", backend.name, backend.address, reason)
        else:
            log.warning("backend %s (%s) is UP again: %s", backend.name, backend.address, reason)
        if self.on_transition is not None:
            self.on_transition(backend, old_state, new_state, reason)
