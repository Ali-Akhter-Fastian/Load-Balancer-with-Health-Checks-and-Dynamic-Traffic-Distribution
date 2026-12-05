"""End-to-end tests of the reverse proxy with real backends on localhost."""

import asyncio
import json
import unittest
from collections import Counter

from lb.backends import Backend
from lb.proxy import LoadBalancer
from tests.support import Client, Farm, get


class ProxyBasicsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.farm = await Farm().start()

    async def asyncTearDown(self):
        await self.farm.stop()

    async def test_round_robin_distribution_is_exact(self):
        order = [(await get(self.farm.port)).backend for _ in range(9)]
        self.assertEqual(order, ["b1", "b2", "b3"] * 3)

    async def test_persistent_client_connection(self):
        client = Client(self.farm.port)
        backends = [(await client.request()).backend for _ in range(6)]
        await client.close()
        self.assertEqual(Counter(backends), {"b1": 2, "b2": 2, "b3": 2})
        self.assertEqual(self.farm.lb.stats.client_connections_total, 1)

    async def test_backend_connections_are_reused(self):
        client = Client(self.farm.port)
        for _ in range(30):
            await client.request()
        await client.close()
        opened = sum(b.connections_opened for b in self.farm.backends)
        self.assertLessEqual(opened, 3)  # one pooled connection per backend

    async def test_forwarding_headers(self):
        reply = await get(self.farm.port, "/info?x=1", headers={"X-Forwarded-For": "203.0.113.9"})
        data = reply.json()
        self.assertEqual(data["path"], "/info?x=1")
        self.assertEqual(data["x_forwarded_for"], "203.0.113.9, 127.0.0.1")
        self.assertEqual(reply.headers.get("connection"), "keep-alive")

    async def test_post_body_is_forwarded(self):
        client = Client(self.farm.port)
        reply = await client.request("POST", "/echo", body=b"hello world",
                                     headers={"Content-Type": "text/plain"})
        self.assertEqual((reply.status, reply.body), (200, b"hello world"))
        chunked = b"5\r\nhello\r\n1\r\n!\r\n0\r\n\r\n"
        reply = await client.request("POST", "/echo", body=chunked, headers={"Transfer-Encoding": "chunked"})
        self.assertEqual(reply.body, b"hello!")
        await client.close()

    async def test_expect_100_continue(self):
        client = Client(self.farm.port)
        await client.request("GET", "/")  # open the connection
        client.writer.write(b"POST /echo HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\nExpect: 100-continue\r\n\r\n")
        line = await asyncio.wait_for(client.reader.readuntil(b"\r\n\r\n"), 2)
        self.assertTrue(line.startswith(b"HTTP/1.1 100"))
        client.writer.write(b"data")
        reply = await client.request("GET", "/", raw=b"")
        self.assertEqual(reply.body, b"data")
        await client.close()

    async def test_head_and_large_response(self):
        client = Client(self.farm.port)
        head = await client.request("HEAD", "/")
        self.assertEqual((head.status, head.body), (200, b""))
        big = await client.request("GET", "/?size=300000")
        self.assertGreater(len(big.body), 290000)
        self.assertEqual(int(big.headers.get("content-length")), len(big.body))
        await client.close()

    async def test_http10_client_gets_connection_close(self):
        client = Client(self.farm.port)
        reply = await client.request(raw=b"GET / HTTP/1.0\r\n\r\n")
        self.assertEqual(reply.headers.get("connection"), "close")
        self.assertTrue(await client.is_closed_by_server())
        await client.close()

    async def test_malformed_request_gets_400_and_close(self):
        client = Client(self.farm.port)
        reply = await client.request(raw=b"GARBAGE\r\n\r\n")
        self.assertEqual(reply.status, 400)
        self.assertTrue(await client.is_closed_by_server())
        await client.close()

    async def test_smuggling_attempt_rejected(self):
        client = Client(self.farm.port)
        reply = await client.request(
            raw=b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        self.assertEqual(reply.status, 400)
        await client.close()

    async def test_503_when_no_backend_available(self):
        for b in self.farm.backends:
            self.farm.lb.set_enabled(b.name, False)
        reply = await get(self.farm.port)
        self.assertEqual(reply.status, 503)
        self.assertEqual(self.farm.lb.stats.lb_errors[503], 1)
        self.farm.lb.set_enabled("b2", True)
        self.assertEqual((await get(self.farm.port)).backend, "b2")


class FailoverTests(unittest.IsolatedAsyncioTestCase):
    async def test_killed_backend_is_detected_and_traffic_moves(self):
        farm = await Farm(fall=2).start(health=False)
        try:
            await farm.kill("b2")
            # Before the health checker notices, the retry hides the failure.
            replies = [await get(farm.port) for _ in range(6)]
            self.assertTrue(all(r.status == 200 for r in replies))
            self.assertNotIn("b2", {r.backend for r in replies})
            self.assertGreater(farm.lb.stats.retries_total, 0)
            farm.checker.start()
            await farm.wait_state("b2", "DOWN")
            replies = [await get(farm.port) for _ in range(6)]
            self.assertEqual(Counter(r.backend for r in replies), {"b1": 3, "b3": 3})
            await farm.revive("b2")
            await farm.wait_state("b2", "UP")
            replies = [await get(farm.port) for _ in range(6)]
            self.assertEqual(Counter(r.backend for r in replies), {"b1": 2, "b2": 2, "b3": 2})
        finally:
            await farm.stop()

    async def test_unhealthy_but_running_backend_is_removed(self):
        farm = await Farm(fall=2).start()
        try:
            farm.apps["b3"].healthy = False  # /health returns 503, server still answers
            await farm.wait_state("b3", "DOWN")
            self.assertNotIn("b3", {(await get(farm.port)).backend for _ in range(6)})
        finally:
            await farm.stop()

    async def test_without_retries_the_client_sees_502(self):
        farm = await Farm(retries=0).start(health=False)
        try:
            await farm.kill("b1")
            statuses = [(await get(farm.port)).status for _ in range(3)]
            self.assertEqual(sorted(statuses), [200, 200, 502])
        finally:
            await farm.stop()

    async def test_backend_crash_mid_request_on_pooled_connection_is_retried(self):
        farm = await Farm().start(health=False)
        try:
            client = Client(farm.port)
            for _ in range(3):
                await client.request()  # warm up pooled connections to every backend
            await farm.kill("b1")
            await farm.revive("b1")  # pooled connection to b1 is now stale
            replies = [await client.request() for _ in range(6)]
            self.assertTrue(all(r.status == 200 for r in replies))
            await client.close()
        finally:
            await farm.stop()

    async def test_slow_backend_gives_504(self):
        farm = await Farm(response_timeout=0.3).start(health=False)
        try:
            reply = await get(farm.port, "/?delay=1000")
            self.assertEqual(reply.status, 504)
        finally:
            await farm.stop()


class LeastConnectionsBehaviourTests(unittest.IsolatedAsyncioTestCase):
    async def run_load(self, algorithm: str) -> Counter:
        farm = await Farm(delays=(5, 5, 100), algorithm=algorithm).start()
        counts: Counter = Counter()

        async def worker():
            client = Client(farm.port)
            for _ in range(20):
                counts[(await client.request()).backend] += 1
            await client.close()

        try:
            await asyncio.gather(*(worker() for _ in range(12)))
        finally:
            await farm.stop()
        return counts

    async def test_least_connections_sends_less_to_slow_backend(self):
        rr = await self.run_load("roundrobin")
        lc = await self.run_load("leastconn")
        # Round Robin ignores speed: the slow b3 still gets exactly a third of the requests.
        self.assertAlmostEqual(rr["b3"] / sum(rr.values()), 1 / 3, delta=0.02)
        # Least Connections notices b3's requests stay open longer (typically 5-10% share).
        self.assertLess(lc["b3"] / sum(lc.values()), 0.22)


class OddBackendResponsesTests(unittest.IsolatedAsyncioTestCase):
    async def raw_backend(self, payload: bytes, close: bool):
        async def handle(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(payload)
            await writer.drain()
            if close:
                writer.close()
            else:
                await asyncio.sleep(1)

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        lb = await LoadBalancer([Backend("raw", "127.0.0.1", server.sockets[0].getsockname()[1])]).start(
            "127.0.0.1", 0)
        return server, lb

    async def test_close_delimited_response(self):
        server, lb = await self.raw_backend(b"HTTP/1.1 200 OK\r\nX-Backend: raw\r\n\r\nbody until close", True)
        try:
            client = Client(lb.port)
            reply = await client.request()
            self.assertEqual(reply.body, b"body until close")
            self.assertEqual(reply.headers.get("connection"), "close")
            await client.close()
        finally:
            await lb.close()
            server.close()

    async def test_chunked_response_passes_through(self):
        server, lb = await self.raw_backend(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nabcd\r\n2\r\nef\r\n0\r\n\r\n", False)
        try:
            reply = await get(lb.port)
            self.assertEqual(reply.body, b"abcdef")
            self.assertEqual(reply.headers.get("transfer-encoding"), "chunked")
        finally:
            await lb.close()
            server.close()

    async def test_garbage_response_is_502(self):
        server, lb = await self.raw_backend(b"NOT HTTP AT ALL\r\n\r\n", True)
        try:
            self.assertEqual((await get(lb.port)).status, 502)
        finally:
            await lb.close()
            server.close()


class AdminApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from lb.admin import AdminAPI
        self.farm = await Farm().start()
        self.admin = await AdminAPI(self.farm.lb, {"interval_s": 0.1}, "test").start("127.0.0.1", 0)
        self.port = self.admin.server.port

    async def asyncTearDown(self):
        await self.admin.close()
        await self.farm.stop()

    async def test_stats_and_dashboard(self):
        await get(self.farm.port)
        stats = (await get(self.port, "/api/stats")).json()
        self.assertEqual(stats["algorithm"], "roundrobin")
        self.assertEqual(len(stats["backends"]), 3)
        self.assertEqual(stats["traffic"]["requests_total"], 1)
        page = await get(self.port, "/")
        self.assertIn(b"Load Balancer", page.body)
        self.assertEqual((await get(self.port, "/nope")).status, 404)

    async def test_switch_algorithm_and_disable_backend(self):
        client = Client(self.port)
        reply = await client.request("POST", "/api/algorithm", body=json.dumps({"algorithm": "lc"}).encode())
        self.assertEqual(reply.json(), {"algorithm": "leastconn"})
        self.assertEqual(self.farm.lb.algorithm.name, "leastconn")
        self.assertEqual((await client.request("POST", "/api/algorithm?name=bogus")).status, 400)
        reply = await client.request("POST", "/api/backends/b1/disable")
        self.assertFalse(reply.json()["enabled"])
        self.assertNotIn("b1", {(await get(self.farm.port)).backend for _ in range(6)})
        await client.request("POST", "/api/backends/b1/enable")
        self.assertEqual((await client.request("POST", "/api/backends/zz/enable")).status, 404)
        kinds = [e["kind"] for e in self.farm.lb.stats.events]
        self.assertIn("algorithm", kinds)
        self.assertIn("admin", kinds)
        await client.close()


if __name__ == "__main__":
    unittest.main()
