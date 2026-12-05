import unittest

from lb.algorithms import LeastConnections, RoundRobin, canonical_name, make_algorithm
from lb.backends import DOWN, Backend


def farm(n=3):
    return [Backend(f"b{i}", "127.0.0.1", 5000 + i) for i in range(1, n + 1)]


def picks(algorithm, backends, count, exclude=()):
    return [algorithm.select(backends, exclude).name for _ in range(count)]


class RoundRobinTests(unittest.TestCase):
    def test_rotates_in_order(self):
        self.assertEqual(picks(RoundRobin(), farm(), 7), ["b1", "b2", "b3", "b1", "b2", "b3", "b1"])

    def test_skips_down_and_disabled_backends(self):
        backends = farm()
        backends[1].state = DOWN
        self.assertEqual(picks(RoundRobin(), backends, 4), ["b1", "b3", "b1", "b3"])
        backends[1].state = "UP"
        backends[0].enabled = False
        self.assertEqual(set(picks(RoundRobin(), backends, 4)), {"b2", "b3"})

    def test_rejoining_backend_gets_traffic_again(self):
        backends, rr = farm(), RoundRobin()
        backends[1].state = DOWN
        picks(rr, backends, 3)
        backends[1].state = "UP"
        self.assertIn("b2", picks(rr, backends, 3))

    def test_exclude_and_empty(self):
        backends = farm()
        self.assertEqual(RoundRobin().select(backends, exclude={backends[0]}).name, "b2")
        for b in backends:
            b.state = DOWN
        self.assertIsNone(RoundRobin().select(backends))
        self.assertIsNone(RoundRobin().select([]))


class LeastConnectionsTests(unittest.TestCase):
    def test_picks_fewest_active(self):
        backends = farm()
        backends[0].active, backends[1].active, backends[2].active = 5, 1, 3
        self.assertEqual(LeastConnections().select(backends).name, "b2")

    def test_ties_are_round_robin(self):
        # With nothing in flight every backend is tied, so traffic still spreads out.
        self.assertEqual(picks(LeastConnections(), farm(), 6), ["b1", "b2", "b3", "b1", "b2", "b3"])

    def test_slow_backend_gets_fewer_requests(self):
        # Simulate: a request on b3 stays in flight much longer than on b1/b2.
        backends, lc = farm(), LeastConnections()
        counts = {"b1": 0, "b2": 0, "b3": 0}
        for _ in range(300):
            chosen = lc.select(backends)
            counts[chosen.name] += 1
            chosen.active += 1
            for b in backends:  # b1/b2 finish immediately, b3 keeps 4 requests open
                if b.name != "b3":
                    b.active = 0
            backends[2].active = min(backends[2].active, 4)
        self.assertLess(counts["b3"], counts["b1"] / 10)

    def test_respects_availability_and_exclude(self):
        backends = farm()
        backends[1].active = 0
        backends[0].active = backends[2].active = 9
        backends[1].state = DOWN
        self.assertIn(LeastConnections().select(backends).name, {"b1", "b3"})
        self.assertEqual(LeastConnections().select(backends, exclude={backends[0]}).name, "b3")


class FactoryTests(unittest.TestCase):
    def test_aliases(self):
        for alias in ("rr", "RoundRobin", "round-robin"):
            self.assertEqual(canonical_name(alias), "roundrobin")
        for alias in ("lc", "leastconn", "least-connections"):
            self.assertEqual(canonical_name(alias), "leastconn")
        self.assertIsInstance(make_algorithm("lc"), LeastConnections)
        with self.assertRaises(ValueError):
            make_algorithm("random")


if __name__ == "__main__":
    unittest.main()
