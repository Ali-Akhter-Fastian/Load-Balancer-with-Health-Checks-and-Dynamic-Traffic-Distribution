"""A tiny asyncio HTTP/1.1 server with persistent-connection support.

Used for the backend servers and for the load balancer's admin/dashboard
API. Handlers are ``async def handler(request) -> Response``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable
from urllib.parse import parse_qs

from .http11 import (
    IncompleteMessage,
    ProtocolError,
    RequestHead,
    build_response,
    parse_request_head,
    read_body,
    read_head,
    request_framing,
    wants_keep_alive,
)

log = logging.getLogger("http.server")


@dataclass
class Request:
    head: RequestHead
    body: bytes
    peer: tuple[str, int]

    @property
    def method(self) -> str:
        return self.head.method

    @property
    def path(self) -> str:
        return self.head.path

    @property
    def headers(self):
        return self.head.headers

    def query(self, name: str, default: str | None = None) -> str | None:
        values = parse_qs(self.head.query).get(name)
        return values[0] if values else default

    def json(self):
        return json.loads(self.body.decode("utf-8")) if self.body else {}


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    content_type: str = "text/plain; charset=utf-8"
    headers: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def json(cls, data, status: int = 200, headers: list[tuple[str, str]] | None = None) -> "Response":
        body = json.dumps(data, indent=2).encode("utf-8") + b"\n"
        return cls(status, body, "application/json", headers or [])

    @classmethod
    def text(cls, text: str, status: int = 200, headers: list[tuple[str, str]] | None = None) -> "Response":
        return cls(status, text.encode("utf-8"), "text/plain; charset=utf-8", headers or [])


Handler = Callable[[Request], Awaitable[Response]]


class SimpleHTTPServer:
    def __init__(self, handler: Handler, *, idle_timeout: float = 60.0, max_body: int = 10 * 1024 * 1024,
                 server_name: str = "cnlb"):
        self.handler = handler
        self.idle_timeout = idle_timeout
        self.max_body = max_body
        self.server_name = server_name
        self.server: asyncio.base_events.Server | None = None
        self._connections: set[asyncio.StreamWriter] = set()

    async def start(self, host: str, port: int) -> "SimpleHTTPServer":
        self.server = await asyncio.start_server(self._handle_connection, host, port, backlog=1024)
        return self

    @property
    def port(self) -> int:
        assert self.server is not None
        return self.server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self.server is not None:
            self.server.close()
            for writer in list(self._connections):
                writer.close()
            await self.server.wait_closed()

    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._connections.add(writer)
        peer = writer.get_extra_info("peername") or ("?", 0)
        try:
            while True:
                try:
                    data = await asyncio.wait_for(read_head(reader), self.idle_timeout)
                    if data is None:
                        break
                    head = parse_request_head(data)
                    kind, length = request_framing(head)
                    if "100-continue" in head.headers.tokens("expect"):
                        writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                    body = await read_body(reader, kind, length, self.max_body)
                except ProtocolError as exc:
                    writer.write(build_response(exc.status, f"{exc}\n".encode(), keep_alive=False))
                    await writer.drain()
                    break
                keep_alive = wants_keep_alive(head.version, head.headers)
                request = Request(head, body, peer)
                try:
                    response = await self.handler(request)
                except Exception:
                    log.exception("handler failed for %s %s", head.method, head.target)
                    response = Response.text("internal server error\n", 500)
                writer.write(
                    build_response(
                        response.status,
                        response.body,
                        content_type=response.content_type,
                        headers=[("Server", self.server_name), *response.headers],
                        keep_alive=keep_alive,
                        head_only=head.method == "HEAD",
                    )
                )
                await writer.drain()
                if not keep_alive:
                    break
        except (asyncio.TimeoutError, ConnectionError, IncompleteMessage, asyncio.IncompleteReadError):
            pass
        finally:
            self._connections.discard(writer)
            writer.close()
