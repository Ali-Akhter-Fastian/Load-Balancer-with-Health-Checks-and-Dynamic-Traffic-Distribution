"""The reverse proxy: accepts client connections and forwards each HTTP request
to a backend chosen by the active algorithm.

Request life cycle
------------------
1. Read the request head from the client and buffer the (small) body.
2. Ask the algorithm for an *available* backend (healthy + enabled).
3. Take a pooled keep-alive TCP connection to that backend (or open one).
4. Forward the request with hop-by-hop headers removed and
   X-Forwarded-For / X-Forwarded-Host / Via added.
5. Read the response head, then stream the body back to the client.
6. Return the backend connection to the pool if it can be reused.

If connecting to the chosen backend fails (refused, unreachable, timeout) the
request is retried on a *different* backend (``retries`` times), like
HAProxy's ``retries`` + ``option redispatch``. Nothing has been sent to that
backend yet, so the retry is always safe.
"""

from __future__ import annotations

import asyncio
import logging
import time

from .algorithms import Algorithm, canonical_name, make_algorithm
from .backends import Backend, BackendConnection
from .http11 import (
    CHUNKED,
    CLOSE,
    IDEMPOTENT_METHODS,
    IncompleteMessage,
    ProtocolError,
    RequestHead,
    build_response,
    parse_request_head,
    parse_response_head,
    read_body,
    read_head,
    relay_body,
    request_framing,
    response_framing,
    serialize_request,
    serialize_response_head,
    strip_hop_by_hop,
    wants_keep_alive,
)
from .stats import Stats

log = logging.getLogger("lb.proxy")
access_log = logging.getLogger("lb.access")


class BackendFailure(Exception):
    """The backend could not produce a response head."""

    def __init__(self, status: int, message: str, retryable: bool):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class LoadBalancer:
    def __init__(
        self,
        backends: list[Backend],
        *,
        algorithm: str = "roundrobin",
        retries: int = 1,
        connect_timeout: float = 1.0,
        response_timeout: float = 30.0,
        client_idle_timeout: float = 60.0,
        max_body: int = 10 * 1024 * 1024,
        stats: Stats | None = None,
        access_log_enabled: bool = False,
    ):
        if not backends:
            raise ValueError("at least one backend is required")
        names = [b.name for b in backends]
        if len(set(names)) != len(names):
            raise ValueError("backend names must be unique")
        self.backends = backends
        self.algorithm: Algorithm = make_algorithm(algorithm)
        self.retries = retries
        self.connect_timeout = connect_timeout
        self.response_timeout = response_timeout
        self.client_idle_timeout = client_idle_timeout
        self.max_body = max_body
        self.stats = stats or Stats()
        self.access_log_enabled = access_log_enabled
        self.server: asyncio.base_events.Server | None = None
        self._client_writers: set[asyncio.StreamWriter] = set()

    # -- configuration that can change at runtime ---------------------------

    def set_algorithm(self, name: str) -> str:
        name = canonical_name(name)
        if name != self.algorithm.name:
            old = self.algorithm.name
            self.algorithm = make_algorithm(name)
            log.warning("algorithm changed: %s -> %s", old, name)
            self.stats.record_event("algorithm", f"algorithm changed from {old} to {name}")
        return name

    def get_backend(self, name: str) -> Backend | None:
        return next((b for b in self.backends if b.name == name), None)

    def set_enabled(self, name: str, enabled: bool) -> Backend:
        backend = self.get_backend(name)
        if backend is None:
            raise KeyError(name)
        if backend.enabled != enabled:
            backend.enabled = enabled
            if not enabled:
                backend.close_idle()
            word = "enabled" if enabled else "disabled (maintenance)"
            log.warning("backend %s %s by admin", name, word)
            self.stats.record_event("admin", f"{name} {word} by admin", backend=name)
        return backend

    # -- server lifecycle ----------------------------------------------------------

    async def start(self, host: str, port: int) -> "LoadBalancer":
        self.server = await asyncio.start_server(self._handle_client, host, port, backlog=2048)
        return self

    @property
    def port(self) -> int:
        assert self.server is not None
        return self.server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()
            for writer in list(self._client_writers):
                writer.close()
            await self.server.wait_closed()
        for backend in self.backends:
            backend.close_idle()

    # -- client side -----------------------------------------------------------------

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._client_writers.add(writer)
        self.stats.client_connections_total += 1
        self.stats.client_connections_open += 1
        peer = writer.get_extra_info("peername") or ("unknown", 0)
        try:
            while True:  # one iteration per request on this persistent connection
                try:
                    data = await asyncio.wait_for(read_head(reader), self.client_idle_timeout)
                except asyncio.TimeoutError:
                    break  # idle keep-alive connection: close it
                if data is None:
                    break  # client closed the connection
                if not await self._handle_request(data, reader, writer, peer[0]):
                    break
        except ProtocolError as exc:
            await self._send_error(writer, exc.status, str(exc), keep_alive=False)
        except (ConnectionError, IncompleteMessage, asyncio.IncompleteReadError):
            pass
        except Exception:
            log.exception("unexpected error on client connection from %s", peer[0])
        finally:
            self.stats.client_connections_open -= 1
            self._client_writers.discard(writer)
            writer.close()

    async def _send_error(self, writer: asyncio.StreamWriter, status: int, message: str, keep_alive: bool) -> None:
        try:
            writer.write(build_response(status, f"{status} {message}\n".encode(), keep_alive=keep_alive,
                                        headers=[("Server", "cnlb")]))
            await writer.drain()
        except ConnectionError:
            pass

    async def _handle_request(self, data: bytes, reader, writer, client_ip: str) -> bool:
        """Proxy one request. Returns True if the client connection stays open."""
        started = time.perf_counter()
        try:
            head = parse_request_head(data)
            kind, length = request_framing(head)
            if "100-continue" in head.headers.tokens("expect"):
                # Answer the interim response ourselves so the client sends its body.
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await writer.drain()
            body = await read_body(reader, kind, length, self.max_body)
        except ProtocolError as exc:
            self.stats.record_request(None, exc.status, time.perf_counter() - started, lb_error=True)
            await self._send_error(writer, exc.status, str(exc), keep_alive=False)
            return False

        keep_alive = wants_keep_alive(head.version, head.headers)
        outgoing = self._build_backend_request(head, body, client_ip)

        tried: set[Backend] = set()
        attempt = 0
        while True:
            backend = self.algorithm.select(self.backends, tried)
            if backend is None:
                status = 503
                message = "no healthy backend available" if not tried else "all backends failed"
                self.stats.record_request(None, status, time.perf_counter() - started, lb_error=True)
                self._log_access(client_ip, head, status, None, started)
                await self._send_error(writer, status, message, keep_alive)
                return keep_alive
            tried.add(backend)
            backend.active += 1  # Least Connections counts this immediately
            backend.requests_total += 1
            try:
                try:
                    conn, response = await self._exchange(backend, head.method, outgoing)
                except BackendFailure as exc:
                    backend.failures_total += 1
                    if exc.retryable and attempt < self.retries:
                        attempt += 1
                        self.stats.retries_total += 1
                        log.info("retrying %s %s: %s failed (%s)", head.method, head.target, backend.name, exc)
                        continue
                    self.stats.record_request(backend.name, exc.status, time.perf_counter() - started,
                                              lb_error=True)
                    self._log_access(client_ip, head, exc.status, backend, started)
                    await self._send_error(writer, exc.status, f"{backend.name}: {exc}", keep_alive)
                    return keep_alive
                return await self._send_response(head, response, conn, backend, writer, keep_alive,
                                                 client_ip, started)
            finally:
                backend.active -= 1

    def _build_backend_request(self, head: RequestHead, body: bytes, client_ip: str) -> bytes:
        headers = strip_hop_by_hop(head.headers)
        headers.remove("expect")
        headers.remove("content-length")
        previous = headers.get("x-forwarded-for")
        headers.set("X-Forwarded-For", f"{previous}, {client_ip}" if previous else client_ip)
        if "host" in headers and "x-forwarded-host" not in headers:
            headers.set("X-Forwarded-Host", headers.get("host"))
        headers.set("X-Forwarded-Proto", "http")
        headers.add("Via", f"{head.version[5:]} cnlb")
        if body or head.method in ("POST", "PUT", "PATCH"):
            headers.set("Content-Length", str(len(body)))
        headers.set("Connection", "keep-alive")
        return serialize_request(head.method, head.target, headers) + body

    async def _exchange(self, backend: Backend, method: str, outgoing: bytes):
        """Send the request and read the response head (handles stale pooled connections)."""
        # Non-idempotent requests always use a fresh connection, so a request is
        # never sent twice by accident if a pooled connection was half-closed.
        fresh = method not in IDEMPOTENT_METHODS
        for _ in range(2):
            try:
                conn = await backend.acquire(self.connect_timeout, fresh=fresh)
            except asyncio.TimeoutError:
                raise BackendFailure(504, f"connect timeout after {self.connect_timeout:g}s", retryable=True)
            except OSError as exc:
                raise BackendFailure(502, f"connect failed: {exc.strerror or exc}", retryable=True)
            try:
                conn.writer.write(outgoing)
                await conn.writer.drain()
                data = await asyncio.wait_for(read_head(conn.reader), self.response_timeout)
                if data is None:
                    raise IncompleteMessage("backend closed the connection")
                response = parse_response_head(data)
                while 100 <= response.status < 200 and response.status != 101:
                    data = await asyncio.wait_for(read_head(conn.reader), self.response_timeout)
                    if data is None:
                        raise IncompleteMessage("backend closed the connection")
                    response = parse_response_head(data)
                return conn, response
            except asyncio.TimeoutError:
                conn.close()
                raise BackendFailure(504, f"no response within {self.response_timeout:g}s", retryable=False)
            except ProtocolError as exc:
                conn.close()
                raise BackendFailure(502, f"invalid response: {exc}", retryable=False)
            except (ConnectionError, IncompleteMessage, asyncio.IncompleteReadError, OSError) as exc:
                conn.close()
                if conn.reused:
                    # The pooled connection had been closed by the backend while idle.
                    # The request never reached the application: retry on a new connection.
                    fresh = True
                    continue
                raise BackendFailure(502, f"connection lost: {exc}", retryable=False)
        raise BackendFailure(502, "backend keeps closing connections", retryable=False)

    async def _send_response(self, head: RequestHead, response, conn: BackendConnection, backend: Backend,
                             writer: asyncio.StreamWriter, keep_alive: bool, client_ip: str,
                             started: float) -> bool:
        kind, length = response_framing(head.method, response)
        backend_reusable = kind != CLOSE and wants_keep_alive(response.version, response.headers)
        if kind == CLOSE:
            keep_alive = False  # the body ends when the connection closes

        headers = strip_hop_by_hop(response.headers)
        if kind == CHUNKED:
            headers.add("Transfer-Encoding", "chunked")
        headers.set("Connection", "keep-alive" if keep_alive else "close")
        try:
            writer.write(serialize_response_head(response.status, headers, response.reason))
            await relay_body(conn.reader, writer, kind, length)
            await writer.drain()
        except (IncompleteMessage, ProtocolError, asyncio.IncompleteReadError) as exc:
            # The backend died half-way through the body. The status line is already
            # gone to the client, so the only honest signal left is closing the socket.
            backend.failures_total += 1
            conn.close()
            log.warning("backend %s broke off a response: %s", backend.name, exc)
            self.stats.record_request(backend.name, 502, time.perf_counter() - started, lb_error=True)
            return False
        except ConnectionError:
            conn.close()  # the client went away; the backend connection is in an unknown state
            return False
        backend.release(conn, backend_reusable)
        self.stats.record_request(backend.name, response.status, time.perf_counter() - started)
        self._log_access(client_ip, head, response.status, backend, started)
        return keep_alive

    def _log_access(self, client_ip: str, head: RequestHead, status: int, backend: Backend | None,
                    started: float) -> None:
        if self.access_log_enabled:
            access_log.info('%s "%s %s %s" %d -> %s %.1fms', client_ip, head.method, head.target, head.version,
                            status, backend.name if backend else "-", (time.perf_counter() - started) * 1000)
