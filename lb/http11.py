"""Minimal HTTP/1.1 message handling on top of asyncio streams.

This module is shared by the load balancer, the backend servers, the health
checker and the load generator. It implements just enough of RFC 9112
(HTTP/1.1 message syntax) to proxy real traffic correctly:

* reading and parsing request/response heads (start line + header fields)
* working out how the message body is delimited ("framing"):
  Content-Length, chunked Transfer-Encoding, or read-until-close
* reading a whole body into memory, or relaying it as a stream
* deciding whether a TCP connection may be reused (persistent connections)

Only the Python standard library is used.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from http import HTTPStatus
from typing import AsyncIterator, Iterable, Iterator

CRLF = b"\r\n"
HEAD_END = b"\r\n\r\n"
READ_SIZE = 64 * 1024

# Headers that describe a single TCP connection (hop) rather than the
# end-to-end message. A proxy must not forward them (RFC 9110 section 7.6.1).
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)

IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"})

_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HEX_RE = re.compile(rb"^[0-9A-Fa-f]+$")


class ProtocolError(Exception):
    """The peer sent a malformed or unsupported HTTP message.

    ``status`` is the HTTP status a server should answer with.
    """

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class IncompleteMessage(ConnectionError):
    """The connection closed before a complete message was received."""


# --------------------------------------------------------------------------
# Header container
# --------------------------------------------------------------------------


class Headers:
    """An ordered, case-insensitive multi-map of header fields."""

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[tuple[str, str]] | None = None):
        self._items: list[tuple[str, str]] = list(items or [])

    def get(self, name: str, default: str | None = None) -> str | None:
        lname = name.lower()
        for key, value in self._items:
            if key.lower() == lname:
                return value
        return default

    def get_all(self, name: str) -> list[str]:
        lname = name.lower()
        return [value for key, value in self._items if key.lower() == lname]

    def tokens(self, name: str) -> set[str]:
        """Comma-separated tokens of a list-valued header, lower-cased."""
        result: set[str] = set()
        for value in self.get_all(name):
            for part in value.split(","):
                part = part.strip().lower()
                if part:
                    result.add(part)
        return result

    def add(self, name: str, value: str) -> None:
        self._items.append((name, value))

    def set(self, name: str, value: str) -> None:
        self.remove(name)
        self._items.append((name, value))

    def remove(self, name: str) -> None:
        lname = name.lower()
        self._items = [(k, v) for k, v in self._items if k.lower() != lname]

    def copy(self) -> "Headers":
        return Headers(self._items)

    def items(self) -> list[tuple[str, str]]:
        return list(self._items)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and self.get(name) is not None

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"Headers({self._items!r})"


def strip_hop_by_hop(headers: Headers) -> Headers:
    """Return a copy without hop-by-hop headers (including those named in Connection)."""
    drop = set(HOP_BY_HOP) | headers.tokens("connection")
    return Headers((k, v) for k, v in headers if k.lower() not in drop)


# --------------------------------------------------------------------------
# Message heads
# --------------------------------------------------------------------------


@dataclass
class RequestHead:
    method: str
    target: str
    version: str
    headers: Headers

    @property
    def path(self) -> str:
        return self.target.split("?", 1)[0]

    @property
    def query(self) -> str:
        return self.target.split("?", 1)[1] if "?" in self.target else ""


@dataclass
class ResponseHead:
    version: str
    status: int
    reason: str
    headers: Headers


def _parse_header_lines(lines: list[str]) -> Headers:
    headers = Headers()
    for line in lines:
        if line[:1] in (" ", "\t"):
            raise ProtocolError("obsolete header line folding is not allowed")
        name, sep, value = line.partition(":")
        if not sep or not _TOKEN_RE.match(name):
            raise ProtocolError(f"malformed header line: {line[:80]!r}")
        headers.add(name, value.strip(" \t"))
    return headers


def _split_head(data: bytes) -> list[str]:
    text = data.decode("latin-1")
    if text.endswith("\r\n\r\n"):
        text = text[:-4]
    lines = text.split("\r\n")
    if not lines or not lines[0]:
        raise ProtocolError("empty message head")
    return lines


def parse_request_head(data: bytes) -> RequestHead:
    lines = _split_head(data)
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise ProtocolError(f"malformed request line: {lines[0][:80]!r}")
    method, target, version = parts
    if not _TOKEN_RE.match(method):
        raise ProtocolError(f"invalid method: {method[:20]!r}")
    if not target:
        raise ProtocolError("empty request target")
    if version not in ("HTTP/1.1", "HTTP/1.0"):
        if version.startswith("HTTP/"):
            raise ProtocolError(f"unsupported HTTP version {version}", 505)
        raise ProtocolError(f"malformed HTTP version: {version[:20]!r}")
    headers = _parse_header_lines(lines[1:])
    if version == "HTTP/1.1" and len(headers.get_all("host")) != 1:
        raise ProtocolError("HTTP/1.1 request needs exactly one Host header")
    return RequestHead(method, target, version, headers)


def parse_response_head(data: bytes) -> ResponseHead:
    lines = _split_head(data)
    version, _, rest = lines[0].partition(" ")
    status_text, _, reason = rest.partition(" ")
    if not version.startswith("HTTP/1.") or len(status_text) != 3 or not status_text.isdigit():
        raise ProtocolError(f"malformed status line: {lines[0][:80]!r}", 502)
    return ResponseHead(version, int(status_text), reason, _parse_header_lines(lines[1:]))


async def read_head(reader: asyncio.StreamReader) -> bytes | None:
    """Read one message head (start line + headers, up to the blank line).

    Returns ``None`` if the peer closed the connection cleanly before sending
    anything, which is the normal end of a persistent connection.
    """
    while True:
        try:
            data = await reader.readuntil(HEAD_END)
        except asyncio.IncompleteReadError as exc:
            if not exc.partial.strip():
                return None
            raise IncompleteMessage("connection closed in the middle of a message head") from None
        except asyncio.LimitOverrunError:
            raise ProtocolError("message head too large", 431) from None
        # RFC 9112 section 2.2: ignore empty lines received before a request line.
        data = data.lstrip(b"\r\n")
        if data:
            return data if data.endswith(HEAD_END) else data + CRLF


# --------------------------------------------------------------------------
# Body framing
# --------------------------------------------------------------------------

# Framing kinds
NONE = "none"  # no body at all
LENGTH = "length"  # Content-Length bytes follow
CHUNKED = "chunked"  # chunked transfer coding
CLOSE = "close"  # body runs until the server closes the connection


def _parse_content_length(values: list[str]) -> int:
    lengths = set()
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if not (part.isascii() and part.isdigit()):
                raise ProtocolError(f"invalid Content-Length: {value[:30]!r}")
            lengths.add(int(part))
    if len(lengths) != 1:
        raise ProtocolError("conflicting Content-Length values")
    return lengths.pop()


def _transfer_codings(headers: Headers) -> list[str]:
    return [
        part.strip().lower()
        for value in headers.get_all("transfer-encoding")
        for part in value.split(",")
        if part.strip()
    ]


def request_framing(head: RequestHead) -> tuple[str, int]:
    """How the body of a request is delimited (RFC 9112 section 6.3)."""
    codings = _transfer_codings(head.headers)
    lengths = head.headers.get_all("content-length")
    if codings:
        if lengths:
            # Both present is a classic request-smuggling vector: reject.
            raise ProtocolError("request has both Content-Length and Transfer-Encoding")
        if codings != ["chunked"]:
            raise ProtocolError("unsupported transfer coding", 501)
        return CHUNKED, 0
    if lengths:
        return LENGTH, _parse_content_length(lengths)
    return LENGTH, 0


def response_framing(request_method: str, head: ResponseHead) -> tuple[str, int]:
    """How the body of a response is delimited (RFC 9112 section 6.3)."""
    if request_method == "HEAD" or 100 <= head.status < 200 or head.status in (204, 304):
        return NONE, 0
    codings = _transfer_codings(head.headers)
    if codings:
        return (CHUNKED, 0) if codings[-1] == "chunked" else (CLOSE, 0)
    lengths = head.headers.get_all("content-length")
    if lengths:
        try:
            return LENGTH, _parse_content_length(lengths)
        except ProtocolError as exc:
            raise ProtocolError(str(exc), 502) from None
    return CLOSE, 0


def wants_keep_alive(version: str, headers: Headers) -> bool:
    """Persistent-connection rule: HTTP/1.1 defaults to keep-alive, 1.0 to close."""
    tokens = headers.tokens("connection")
    if version == "HTTP/1.1":
        return "close" not in tokens
    return "keep-alive" in tokens


# --------------------------------------------------------------------------
# Body reading / relaying
# --------------------------------------------------------------------------


async def _read_chunk_size(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    try:
        line = await reader.readuntil(CRLF)
    except asyncio.IncompleteReadError:
        raise IncompleteMessage("connection closed inside chunked body") from None
    except asyncio.LimitOverrunError:
        raise ProtocolError("chunk size line too long") from None
    size_text = line[:-2].split(b";", 1)[0].strip()
    if not _HEX_RE.match(size_text) or len(size_text) > 16:
        raise ProtocolError("invalid chunk size")
    return int(size_text, 16), line


async def _read_exact(reader: asyncio.StreamReader, n: int) -> bytes:
    try:
        return await reader.readexactly(n)
    except asyncio.IncompleteReadError:
        raise IncompleteMessage("connection closed before the body was complete") from None


async def iter_chunked_raw(reader: asyncio.StreamReader) -> AsyncIterator[bytes]:
    """Yield the raw bytes of a chunked body (sizes, data, trailers) unchanged."""
    while True:
        size, line = await _read_chunk_size(reader)
        yield line
        if size == 0:
            while True:  # optional trailer fields, terminated by an empty line
                try:
                    trailer = await reader.readuntil(CRLF)
                except asyncio.IncompleteReadError:
                    raise IncompleteMessage("connection closed inside chunk trailers") from None
                yield trailer
                if trailer == CRLF:
                    return
        remaining = size
        while remaining:
            data = await reader.read(min(remaining, READ_SIZE))
            if not data:
                raise IncompleteMessage("connection closed inside a chunk")
            remaining -= len(data)
            yield data
        if await _read_exact(reader, 2) != CRLF:
            raise ProtocolError("chunk data not followed by CRLF")
        yield CRLF


async def read_body(
    reader: asyncio.StreamReader, kind: str, length: int, max_size: int | None = None
) -> bytes:
    """Read a complete body into memory, decoding chunked transfer coding."""
    if kind == NONE:
        return b""
    if kind == LENGTH:
        if max_size is not None and length > max_size:
            raise ProtocolError("body too large", 413)
        return await _read_exact(reader, length) if length else b""
    if kind == CHUNKED:
        parts: list[bytes] = []
        total = 0
        while True:
            size, _ = await _read_chunk_size(reader)
            if size == 0:
                while (await reader.readuntil(CRLF)) != CRLF:
                    pass  # discard trailers
                return b"".join(parts)
            total += size
            if max_size is not None and total > max_size:
                raise ProtocolError("body too large", 413)
            parts.append(await _read_exact(reader, size))
            if await _read_exact(reader, 2) != CRLF:
                raise ProtocolError("chunk data not followed by CRLF")
    if kind == CLOSE:
        data = await reader.read(-1)
        if max_size is not None and len(data) > max_size:
            raise ProtocolError("body too large", 413)
        return data
    raise ValueError(f"unknown framing {kind!r}")


async def relay_body(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, kind: str, length: int
) -> int:
    """Stream a body from ``reader`` to ``writer`` without buffering it all.

    The original framing is preserved (chunked stays chunked). Returns the
    number of bytes written.
    """
    written = 0
    if kind == NONE:
        return 0
    if kind == LENGTH:
        remaining = length
        while remaining > 0:
            data = await reader.read(min(remaining, READ_SIZE))
            if not data:
                raise IncompleteMessage("backend closed before the body was complete")
            writer.write(data)
            await writer.drain()
            remaining -= len(data)
            written += len(data)
    elif kind == CHUNKED:
        async for block in iter_chunked_raw(reader):
            writer.write(block)
            written += len(block)
            if writer.transport.get_write_buffer_size() > READ_SIZE:
                await writer.drain()
        await writer.drain()
    elif kind == CLOSE:
        while True:
            data = await reader.read(READ_SIZE)
            if not data:
                break
            writer.write(data)
            await writer.drain()
            written += len(data)
    else:
        raise ValueError(f"unknown framing {kind!r}")
    return written


# --------------------------------------------------------------------------
# Serialisation
# --------------------------------------------------------------------------


def reason_phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Unknown"


def _encode_headers(headers: Iterable[tuple[str, str]]) -> str:
    out = []
    for name, value in headers:
        if "\r" in value or "\n" in value:
            raise ValueError("header value contains a line break")
        out.append(f"{name}: {value}\r\n")
    return "".join(out)


def serialize_request(method: str, target: str, headers: Iterable[tuple[str, str]]) -> bytes:
    return (f"{method} {target} HTTP/1.1\r\n" + _encode_headers(headers) + "\r\n").encode("latin-1")


def serialize_response_head(
    status: int, headers: Iterable[tuple[str, str]], reason: str | None = None
) -> bytes:
    reason = reason if reason is not None else reason_phrase(status)
    return (f"HTTP/1.1 {status} {reason}\r\n" + _encode_headers(headers) + "\r\n").encode("latin-1")


def build_response(
    status: int,
    body: bytes = b"",
    *,
    content_type: str = "text/plain; charset=utf-8",
    headers: Iterable[tuple[str, str]] = (),
    keep_alive: bool = True,
    head_only: bool = False,
) -> bytes:
    """A complete response with a Content-Length body."""
    all_headers = list(headers)
    if body or content_type:
        all_headers.append(("Content-Type", content_type))
    all_headers.append(("Content-Length", str(len(body))))
    all_headers.append(("Connection", "keep-alive" if keep_alive else "close"))
    head = serialize_response_head(status, all_headers)
    return head if head_only else head + body
