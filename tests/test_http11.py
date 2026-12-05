import asyncio
import unittest

from lb import http11
from lb.http11 import (
    CHUNKED,
    CLOSE,
    LENGTH,
    NONE,
    Headers,
    IncompleteMessage,
    ProtocolError,
    parse_request_head,
    parse_response_head,
    read_body,
    read_head,
    relay_body,
    request_framing,
    response_framing,
    strip_hop_by_hop,
    wants_keep_alive,
)


def reader_with(data: bytes, limit: int = 2 ** 16) -> asyncio.StreamReader:
    reader = asyncio.StreamReader(limit=limit)
    reader.feed_data(data)
    reader.feed_eof()
    return reader


class FakeTransport:
    def get_write_buffer_size(self):
        return 0


class FakeWriter:
    def __init__(self):
        self.data = bytearray()
        self.transport = FakeTransport()

    def write(self, chunk):
        self.data += chunk

    async def drain(self):
        pass


class ParsingTests(unittest.TestCase):
    def test_parse_request(self):
        head = parse_request_head(b"GET /a/b?x=1 HTTP/1.1\r\nHost: example\r\nX-Test:  value \r\n\r\n")
        self.assertEqual((head.method, head.target, head.version), ("GET", "/a/b?x=1", "HTTP/1.1"))
        self.assertEqual(head.path, "/a/b")
        self.assertEqual(head.query, "x=1")
        self.assertEqual(head.headers.get("x-test"), "value")  # case-insensitive, trimmed

    def test_http11_requires_exactly_one_host(self):
        with self.assertRaises(ProtocolError):
            parse_request_head(b"GET / HTTP/1.1\r\n\r\n")
        with self.assertRaises(ProtocolError):
            parse_request_head(b"GET / HTTP/1.1\r\nHost: a\r\nHost: b\r\n\r\n")
        parse_request_head(b"GET / HTTP/1.0\r\n\r\n")  # HTTP/1.0 may omit Host

    def test_bad_request_lines(self):
        for raw in (b"GET /\r\n\r\n", b"GET  / HTTP/1.1\r\nHost: a\r\n\r\n", b"G(T / HTTP/1.1\r\nHost: a\r\n\r\n"):
            with self.assertRaises(ProtocolError, msg=raw):
                parse_request_head(raw)

    def test_unsupported_version_is_505(self):
        with self.assertRaises(ProtocolError) as ctx:
            parse_request_head(b"GET / HTTP/2.0\r\nHost: a\r\n\r\n")
        self.assertEqual(ctx.exception.status, 505)

    def test_header_folding_and_bad_names_rejected(self):
        with self.assertRaises(ProtocolError):
            parse_request_head(b"GET / HTTP/1.1\r\nHost: a\r\n folded\r\n\r\n")
        with self.assertRaises(ProtocolError):
            parse_request_head(b"GET / HTTP/1.1\r\nHost: a\r\nBad Name: x\r\n\r\n")

    def test_parse_response(self):
        head = parse_response_head(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        self.assertEqual((head.status, head.reason), (404, "Not Found"))
        with self.assertRaises(ProtocolError):
            parse_response_head(b"HTTP/1.1 OK\r\n\r\n")

    def test_headers_helpers(self):
        h = Headers([("Connection", "keep-alive, X-Secret"), ("X-Secret", "1"), ("Keep-Alive", "timeout=5"),
                     ("Content-Type", "text/plain")])
        self.assertEqual(h.tokens("connection"), {"keep-alive", "x-secret"})
        stripped = strip_hop_by_hop(h)
        self.assertEqual(stripped.items(), [("Content-Type", "text/plain")])
        h.set("content-type", "application/json")
        self.assertEqual(h.get_all("Content-Type"), ["application/json"])


class FramingTests(unittest.TestCase):
    def req(self, headers: str):
        return parse_request_head(f"POST / HTTP/1.1\r\nHost: a\r\n{headers}\r\n".encode())

    def resp(self, status: int, headers: str = ""):
        return parse_response_head(f"HTTP/1.1 {status} X\r\n{headers}\r\n".encode())

    def test_request_framing(self):
        self.assertEqual(request_framing(self.req("")), (LENGTH, 0))
        self.assertEqual(request_framing(self.req("Content-Length: 12\r\n")), (LENGTH, 12))
        self.assertEqual(request_framing(self.req("Content-Length: 7, 7\r\n")), (LENGTH, 7))
        self.assertEqual(request_framing(self.req("Transfer-Encoding: chunked\r\n")), (CHUNKED, 0))

    def test_request_framing_rejects_smuggling_vectors(self):
        for headers in ("Content-Length: 5\r\nTransfer-Encoding: chunked\r\n",
                        "Content-Length: 5\r\nContent-Length: 6\r\n",
                        "Content-Length: -1\r\n", "Content-Length: ¹\r\n",
                        "Transfer-Encoding: gzip\r\n"):
            with self.assertRaises(ProtocolError, msg=headers):
                request_framing(self.req(headers))

    def test_response_framing(self):
        self.assertEqual(response_framing("HEAD", self.resp(200, "Content-Length: 10\r\n")), (NONE, 0))
        self.assertEqual(response_framing("GET", self.resp(204)), (NONE, 0))
        self.assertEqual(response_framing("GET", self.resp(304)), (NONE, 0))
        self.assertEqual(response_framing("GET", self.resp(200, "Content-Length: 10\r\n")), (LENGTH, 10))
        self.assertEqual(response_framing("GET", self.resp(200, "Transfer-Encoding: chunked\r\n")), (CHUNKED, 0))
        self.assertEqual(response_framing("GET", self.resp(200)), (CLOSE, 0))

    def test_keep_alive_rules(self):
        self.assertTrue(wants_keep_alive("HTTP/1.1", Headers()))
        self.assertFalse(wants_keep_alive("HTTP/1.1", Headers([("Connection", "close")])))
        self.assertFalse(wants_keep_alive("HTTP/1.0", Headers()))
        self.assertTrue(wants_keep_alive("HTTP/1.0", Headers([("Connection", "Keep-Alive")])))


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_head_variants(self):
        self.assertIsNone(await read_head(reader_with(b"")))
        self.assertIsNone(await read_head(reader_with(b"\r\n")))
        data = await read_head(reader_with(b"\r\n\r\nGET / HTTP/1.1\r\nHost: a\r\n\r\nrest"))
        self.assertTrue(data.startswith(b"GET / HTTP/1.1"))
        with self.assertRaises(IncompleteMessage):
            await read_head(reader_with(b"GET / HTTP/1.1\r\nHost:"))

    async def test_oversized_head_is_431(self):
        with self.assertRaises(ProtocolError) as ctx:
            await read_head(reader_with(b"GET / HTTP/1.1\r\nX: " + b"a" * 5000, limit=1024))
        self.assertEqual(ctx.exception.status, 431)

    async def test_read_chunked_body_with_extensions_and_trailers(self):
        raw = b"5;ext=1\r\nhello\r\n6\r\n world\r\n0\r\nTrailer: x\r\n\r\n"
        self.assertEqual(await read_body(reader_with(raw), CHUNKED, 0), b"hello world")

    async def test_read_body_limits(self):
        with self.assertRaises(ProtocolError) as ctx:
            await read_body(reader_with(b"x" * 10), LENGTH, 10, max_size=5)
        self.assertEqual(ctx.exception.status, 413)
        with self.assertRaises(IncompleteMessage):
            await read_body(reader_with(b"abc"), LENGTH, 10)
        with self.assertRaises(ProtocolError):
            await read_body(reader_with(b"zz\r\n"), CHUNKED, 0)

    async def test_relay_preserves_chunked_bytes(self):
        raw = b"3\r\nabc\r\n0\r\n\r\n"
        writer = FakeWriter()
        await relay_body(reader_with(raw + b"NEXT"), writer, CHUNKED, 0)
        self.assertEqual(bytes(writer.data), raw)

    async def test_relay_length_and_close(self):
        writer = FakeWriter()
        self.assertEqual(await relay_body(reader_with(b"0123456789extra"), writer, LENGTH, 10), 10)
        self.assertEqual(bytes(writer.data), b"0123456789")
        writer = FakeWriter()
        await relay_body(reader_with(b"until close"), writer, CLOSE, 0)
        self.assertEqual(bytes(writer.data), b"until close")

    def test_build_response(self):
        raw = http11.build_response(200, b"hi", keep_alive=False)
        self.assertIn(b"Content-Length: 2\r\n", raw)
        self.assertIn(b"Connection: close\r\n", raw)
        self.assertTrue(raw.endswith(b"\r\n\r\nhi"))
        self.assertFalse(http11.build_response(200, b"hi", head_only=True).endswith(b"hi"))


if __name__ == "__main__":
    unittest.main()
