import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path

from experiments.analyze import aggregate, analyse_dir
from loadgen.core import LoadConfig, analyse, run_load
from tests.support import Farm


class LoadgenTests(unittest.TestCase):
    """The load generator runs its own event loop, so the farm runs in a background thread."""

    @classmethod
    def setUpClass(cls):
        cls.loop = asyncio.new_event_loop()
        cls.thread = threading.Thread(target=cls.loop.run_forever, daemon=True)
        cls.thread.start()
        cls.farm = asyncio.run_coroutine_threadsafe(Farm(delays=(2, 2, 2)).start(), cls.loop).result(5)

    @classmethod
    def tearDownClass(cls):
        asyncio.run_coroutine_threadsafe(cls.farm.stop(), cls.loop).result(5)
        cls.loop.call_soon_threadsafe(cls.loop.stop)
        cls.thread.join(5)
        cls.loop.close()

    def test_closed_loop_run(self):
        cfg = LoadConfig(url=f"http://127.0.0.1:{self.farm.port}/", connections=6, duration=1.0,
                         windows={"first": (0, 0.5)})
        result = run_load(cfg)
        s = result["summary"]
        self.assertGreater(s["ok"], 10)
        self.assertEqual(s["failed"], 0)
        self.assertEqual(sum(s["per_backend"].values()), s["ok"])
        self.assertEqual(set(s["per_backend"]), {"b1", "b2", "b3"})
        self.assertIsNotNone(s["latency_ms"]["p95"])
        self.assertEqual(len(result["timeline"]), 1)
        self.assertLess(result["windows"]["first"]["requests"], s["requests"])

    def test_open_loop_rate(self):
        cfg = LoadConfig(url=f"http://127.0.0.1:{self.farm.port}/", connections=4, duration=1.0, rate=100)
        s = run_load(cfg)["summary"]
        self.assertTrue(80 <= s["requests"] <= 110, s["requests"])

    def test_unreachable_target_counts_failures(self):
        cfg = LoadConfig(url="http://127.0.0.1:1/", connections=2, duration=0.3)
        s = run_load(cfg)["summary"]
        self.assertEqual(s["ok"], 0)
        self.assertGreater(s["failed"], 0)
        self.assertIn("connect_refused", s["errors"])


class AnalysisTests(unittest.TestCase):
    def fake_run(self, lb, rtt, run, rps, failed):
        records = [(i / rps, 0.01 + (i % 10) / 1000, 200, f"b{i % 3 + 1}", "") for i in range(int(rps * 10))]
        records += [(5.0, 1.0, 0, "", "timeout")] * failed
        cfg = LoadConfig(url="http://x/", duration=10, windows={"steady": (0, 5), "failure": (5, 8)})
        return {"lb": lb, "implementation": lb.split("-")[0], "algorithm": "roundrobin", "rtt_ms": rtt,
                "run": run, "victim": "b2", "kill_offset_s": 5.0, "restart_offset_s": 8.0,
                "detection_s": 3.0 + run / 10, "readmission_s": 1.5, "loadgen": analyse(sorted(records), cfg)}

    def test_report_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "runs").mkdir()
            for rtt in (0, 20):
                for lb in ("custom-rr", "haproxy-rr"):
                    for run in (1, 2, 3):
                        rec = self.fake_run(lb, rtt, run, 100 + run * 10, failed=run - 1)
                        (out / "runs" / f"{lb}{rtt}{run}.json").write_text(json.dumps(rec))
            analyse_dir(out)
            for name in ("summary.csv", "summary.md", "report.html"):
                self.assertTrue((out / name).stat().st_size > 200, name)
            csv_lines = (out / "summary.csv").read_text().strip().splitlines()
            self.assertEqual(len(csv_lines), 1 + 4)
            self.assertIn("±", (out / "summary.md").read_text())
            self.assertIn("<svg", (out / "report.html").read_text())

    def test_mean_and_std(self):
        runs = [self.fake_run("custom-rr", 0, r, 100, failed=r) for r in (1, 2, 3)]
        row = aggregate(runs)[(0, "custom-rr")]
        self.assertEqual(row["failed_requests"]["mean"], 2)
        self.assertAlmostEqual(row["failed_requests"]["std"], 1.0)
        self.assertEqual(row["detection_s"]["n"], 3)


if __name__ == "__main__":
    unittest.main()
