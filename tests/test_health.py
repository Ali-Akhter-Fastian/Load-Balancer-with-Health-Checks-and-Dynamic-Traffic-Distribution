import asyncio
import unittest

from backend.server import BackendApp
from lb.backends import DOWN, UP, Backend
from lb.health import HealthChecker


class StateMachineTests(unittest.TestCase):
    def setUp(self):
        self.backend = Backend("b1", "127.0.0.1", 1)
        self.events = []
        self.checker = HealthChecker([self.backend], fall=3, rise=2,
                                     on_transition=lambda b, old, new, why: self.events.append((old, new)))

    def test_down_only_after_fall_consecutive_failures(self):
        rec = self.checker.record
        rec(self.backend, False, 1, "x")
        rec(self.backend, False, 1, "x")
        self.assertEqual(self.backend.state, UP)
        rec(self.backend, True, 1, None)  # a success resets the failure counter
        rec(self.backend, False, 1, "x")
        rec(self.backend, False, 1, "x")
        self.assertEqual(self.backend.state, UP)
        rec(self.backend, False, 1, "x")
        self.assertEqual(self.backend.state, DOWN)
        self.assertEqual(self.events, [(UP, DOWN)])
        self.assertEqual(self.backend.checks_failed, 5)

    def test_up_again_after_rise_consecutive_passes(self):
        for _ in range(3):
            self.checker.record(self.backend, False, 1, "x")
        self.checker.record(self.backend, True, 1, None)
        self.assertEqual(self.backend.state, DOWN)
        self.checker.record(self.backend, True, 1, None)
        self.assertEqual(self.backend.state, UP)
        self.assertEqual(self.events, [(UP, DOWN), (DOWN, UP)])

    def test_invalid_settings(self):
        with self.assertRaises(ValueError):
            HealthChecker([], fall=0)


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = await BackendApp("b1").start("127.0.0.1", 0)
        self.backend = Backend("b1", "127.0.0.1", self.app.port)
        self.checker = HealthChecker([self.backend], timeout=0.3)

    async def asyncTearDown(self):
        await self.app.close()

    async def test_healthy_backend_passes(self):
        ok, ms, err = await self.checker.check_once(self.backend)
        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(self.app.health_checks, 1)

    async def test_unhealthy_endpoint_fails_with_status(self):
        self.app.healthy = False
        ok, _, err = await self.checker.check_once(self.backend)
        self.assertFalse(ok)
        self.assertEqual(err, "HTTP 503")

    async def test_refused_connection_fails(self):
        await self.app.close()
        ok, _, err = await self.checker.check_once(self.backend)
        self.assertFalse(ok)
        self.assertIn("Refused", err)

    async def test_silent_server_times_out(self):
        async def silent(reader, writer):
            await asyncio.sleep(5)

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        backend = Backend("slow", "127.0.0.1", server.sockets[0].getsockname()[1])
        ok, ms, err = await self.checker.check_once(backend)
        server.close()
        self.assertFalse(ok)
        self.assertIn("timeout", err)
        self.assertGreaterEqual(ms, 290)
        self.assertLess(ms, 1000)

    async def test_periodic_checks_detect_failure_and_recovery(self):
        checker = HealthChecker([self.backend], interval=0.1, timeout=1.0, fall=3, rise=2)

        async def wait_for(state):
            for _ in range(250):
                if self.backend.state == state:
                    return
                await asyncio.sleep(0.02)
            self.fail(f"backend never became {state}")

        checker.start()
        try:
            await asyncio.sleep(0.25)
            self.assertEqual(self.backend.state, UP)
            self.assertGreaterEqual(self.backend.checks_total, 2)
            self.app.healthy = False
            await wait_for(DOWN)
            self.assertGreaterEqual(self.backend.checks_failed, 3)  # needed 3 failures, not 1
            self.app.healthy = True
            await wait_for(UP)
            self.assertGreaterEqual(self.backend.consecutive_ok, 2)
        finally:
            await checker.stop()


if __name__ == "__main__":
    unittest.main()
