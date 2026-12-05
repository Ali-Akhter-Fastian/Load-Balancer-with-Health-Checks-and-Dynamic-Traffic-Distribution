"""Automated experiments on the Docker topology (run on the host, topology must be up).

For every network condition (extra RTT on the R1-R2 link via tc netem), every
load-balancer configuration and every repetition, this script:

1. resets the backends (all running, configured delays, healthy),
2. selects the algorithm (API call for the Python LB, restart for HAProxy),
3. starts the load generator inside the client container (10.5.1.10),
4. kills backend b2 at ``--kill-at`` seconds and restarts it at ``--restart-at``,
5. polls the load balancer every 100 ms to time failure detection and re-admission,
6. saves everything to ``results/<name>/runs/*.json``.

Then ``experiments/analyze.py`` turns the run files into tables and charts.

    python3 -m experiments.run --preset quick          # ~5 minutes, 1 run per condition
    python3 -m experiments.run --preset full           # ~40 minutes, 3 runs per condition
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOPO = REPO / "topology"

LB_CONFIGS = {
    # key: (implementation, algorithm, URL inside the topology)
    "custom-rr": ("custom", "roundrobin", "http://10.5.1.20:8080/"),
    "custom-lc": ("custom", "leastconn", "http://10.5.1.20:8080/"),
    "haproxy-rr": ("haproxy", "roundrobin", "http://10.5.1.21:8080/"),
    "haproxy-lc": ("haproxy", "leastconn", "http://10.5.1.21:8080/"),
}

BACKENDS = {"b1": "10.5.3.11:5001", "b2": "10.5.3.12:5002", "b3": "10.5.3.13:5003"}

WORKLOADS = {
    # backend -> artificial processing delay in ms
    "uniform": {"b1": 10, "b2": 10, "b3": 10},
    "skewed": {"b1": 10, "b2": 10, "b3": 40},
}

PRESETS = {
    "quick": {"rtts": "0,20,50", "runs": 1, "duration": 20, "kill_at": 8, "restart_at": 14},
    "full": {"rtts": "0,20,50", "runs": 3, "duration": 60, "kill_at": 30, "restart_at": 45},
}

# Host ports published by topology/up.sh (override with the same environment variables).
CUSTOM_ADMIN = f"http://127.0.0.1:{os.environ.get('LB_ADMIN_PORT', '8081')}"
HAPROXY_STATS = f"http://127.0.0.1:{os.environ.get('HAPROXY_STATS_PORT', '8404')}/stats;csv"


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def sh(*cmd: str, check: bool = True, timeout: float = 60) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr.strip()}")
    return proc.stdout


def http(url: str, method: str = "GET", timeout: float = 1.0) -> bytes:
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# -- reading backend state from either load balancer -----------------------------


def backend_states(kind: str) -> dict[str, str]:
    """Map backend name -> 'UP' / 'DOWN' as currently seen by the load balancer."""
    if kind == "custom":
        data = json.loads(http(f"{CUSTOM_ADMIN}/api/stats"))
        return {b["name"]: ("UP" if b["available"] else "DOWN") for b in data["backends"]}
    text = http(HAPROXY_STATS).decode()
    rows = list(csv.reader(io.StringIO(text.lstrip("# "))))
    header = rows[0]
    i_px, i_sv, i_status = header.index("pxname"), header.index("svname"), header.index("status")
    states = {}
    for row in rows[1:]:
        if len(row) > i_status and row[i_px] == "be_servers" and row[i_sv] in BACKENDS:
            # HAProxy shows transitional states like "UP 1/3" (still up, failing) and "DOWN 1/2".
            states[row[i_sv]] = "UP" if row[i_status].startswith("UP") else "DOWN"
    return states


def wait_all_up(kind: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            states = backend_states(kind)
            if len(states) == len(BACKENDS) and all(s == "UP" for s in states.values()):
                return
        except OSError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"{kind}: backends not all UP after {timeout}s")


class StatePoller(threading.Thread):
    """Samples the victim backend's state every 100 ms and records transitions."""

    def __init__(self, kind: str, victim: str, interval: float = 0.1):
        super().__init__(daemon=True)
        self.kind, self.victim, self.interval = kind, victim, interval
        self.transitions: list[tuple[float, str]] = []
        self._halt = threading.Event()

    def run(self) -> None:
        last = None
        while not self._halt.is_set():
            try:
                state = backend_states(self.kind).get(self.victim)
                if state and state != last:
                    self.transitions.append((time.time(), state))
                    last = state
            except OSError:
                pass
            self._halt.wait(self.interval)

    def stop(self) -> None:
        self._halt.set()
        self.join(2)

    def first(self, state: str, after: float) -> float | None:
        return next((t for t, s in self.transitions if s == state and t >= after), None)


# -- topology control -----------------------------------------------------------------


def set_rtt(rtt_ms: float) -> None:
    sh(str(TOPO / "netem.sh"), str(rtt_ms))


def reset_backends(workload: dict[str, float]) -> None:
    for name in BACKENDS:
        running = sh("docker", "inspect", "-f", "{{.State.Running}}", f"cnlb-{name}").strip()
        if running != "true":
            sh("docker", "start", f"cnlb-{name}")
    time.sleep(0.5)
    for name, address in BACKENDS.items():
        for _ in range(20):
            proc = subprocess.run(
                ["docker", "exec", "cnlb-client", "curl", "-sf", "-m", "2",
                 f"http://{address}/admin/delay?ms={workload[name]}&jitter=0"],
                capture_output=True, text=True)
            if proc.returncode == 0:
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(f"cannot configure backend {name}")
        sh("docker", "exec", "cnlb-client", "curl", "-sf", "-m", "2", f"http://{address}/admin/recover")


def select_lb(kind: str, algorithm: str, current: dict) -> None:
    if kind == "custom":
        http(f"{CUSTOM_ADMIN}/api/algorithm?name={algorithm}", method="POST")
    elif current.get("haproxy") != algorithm:
        sh(str(TOPO / "start-haproxy.sh"), algorithm)
        current["haproxy"] = algorithm
        time.sleep(1.0)


# -- one run -------------------------------------------------------------------------------


def run_once(lb_key: str, rtt: float, run_no: int, args, workload: dict, current: dict) -> dict:
    kind, algorithm, url = LB_CONFIGS[lb_key]
    reset_backends(workload)
    select_lb(kind, algorithm, current)
    wait_all_up(kind)
    time.sleep(1.0)  # let pooled connections settle

    failure = not args.no_failure
    start_at = time.time() + 3.0  # docker exec + worker processes need a moment to start
    cmd = ["docker", "exec", "cnlb-client", "python", "-m", "loadgen", url,
           "-c", str(args.connections), "-d", str(args.duration), "-p", str(args.processes),
           "--start-at", f"{start_at:.3f}", "--json", "-", "--quiet"]
    if failure:
        cmd += ["--window", f"steady=2:{args.kill_at}", "--window", f"failure={args.kill_at}:{args.restart_at}",
                "--window", f"recovery={args.restart_at}:{args.duration}"]
    else:
        cmd += ["--window", f"steady=2:{args.duration}"]

    poller = StatePoller(kind, args.victim)
    poller.start()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t_kill = t_restart = None
    try:
        if failure:
            time.sleep(max(0.0, start_at + args.kill_at - time.time()))
            t_kill = time.time()
            sh("docker", "kill", f"cnlb-{args.victim}")
            time.sleep(max(0.0, start_at + args.restart_at - time.time()))
            t_restart = time.time()
            sh("docker", "start", f"cnlb-{args.victim}")
        out, err = proc.communicate(timeout=args.duration + 120)
    finally:
        if proc.poll() is None:
            proc.kill()
        poller.stop()
    if proc.returncode != 0:
        raise RuntimeError(f"load generator failed: {err.strip()}")
    result = json.loads(out)

    t_down = poller.first("DOWN", t_kill) if t_kill else None
    t_up = poller.first("UP", t_restart) if t_restart else None
    return {
        "lb": lb_key,
        "implementation": kind,
        "algorithm": algorithm,
        "rtt_ms": rtt,
        "run": run_no,
        "workload": args.workload,
        "backend_delays_ms": workload,
        "victim": args.victim if failure else None,
        "start_at": start_at,
        "kill_offset_s": round(t_kill - start_at, 3) if t_kill else None,
        "restart_offset_s": round(t_restart - start_at, 3) if t_restart else None,
        "detection_s": round(t_down - t_kill, 3) if t_down and t_kill else None,
        "readmission_s": round(t_up - t_restart, 3) if t_up and t_restart else None,
        "victim_transitions": [(round(t - start_at, 3), s) for t, s in poller.transitions],
        "loadgen": result,
    }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--preset", choices=PRESETS, default="quick")
    p.add_argument("--rtts", help="comma-separated extra RTT values in ms (e.g. 0,20,50)")
    p.add_argument("--runs", type=int, help="repetitions per condition")
    p.add_argument("--duration", type=float, help="seconds per run")
    p.add_argument("--kill-at", type=float, help="seconds into the run to kill the victim backend")
    p.add_argument("--restart-at", type=float, help="seconds into the run to restart it")
    p.add_argument("--no-failure", action="store_true", help="do not kill any backend")
    p.add_argument("--victim", default="b2", choices=BACKENDS)
    p.add_argument("--lbs", default=",".join(LB_CONFIGS), help="subset of: " + ", ".join(LB_CONFIGS))
    p.add_argument("--workload", default="skewed", choices=WORKLOADS)
    p.add_argument("-c", "--connections", type=int, default=50)
    p.add_argument("-p", "--processes", type=int, default=2)
    p.add_argument("--name", help="results folder name (default: timestamp)")
    p.add_argument("--resume", action="store_true",
                   help="continue an interrupted experiment: skip runs whose result file already exists in --name")
    args = p.parse_args(argv)
    if args.resume and not args.name:
        p.error("--resume needs the --name of the experiment to continue")
    for key, value in PRESETS[args.preset].items():
        if getattr(args, key) is None:
            setattr(args, key, value)
    if not args.no_failure and not (0 < args.kill_at < args.restart_at < args.duration):
        p.error("need 0 < kill-at < restart-at < duration")
    rtts = [float(x) for x in str(args.rtts).split(",")]
    lbs = [x.strip() for x in args.lbs.split(",") if x.strip()]
    unknown = [x for x in lbs if x not in LB_CONFIGS]
    if unknown:
        p.error(f"unknown load balancer config(s): {unknown}")

    try:
        wait_all_up("custom", timeout=5)
    except Exception:
        sys.exit("The topology is not running (or not healthy). Start it with ./topology/up.sh")

    name = args.name or datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = REPO / "results" / name
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    meta = {k: v for k, v in vars(args).items() if k != "resume"}
    meta.update({"rtts": rtts, "lbs": lbs, "started": datetime.now().isoformat(timespec="seconds"),
                 "backend_delays_ms": WORKLOADS[args.workload]})
    meta_path = out_dir / "experiment.json"
    if args.resume and meta_path.exists():
        meta["started"] = json.loads(meta_path.read_text()).get("started", meta["started"])
    meta_path.write_text(json.dumps(meta, indent=2))

    def run_path(rtt: float, lb_key: str, run_no: int) -> Path:
        return runs_dir / f"rtt{rtt:g}_{lb_key}_run{run_no}.json"

    total = len(rtts) * len(lbs) * args.runs
    existing = sum(run_path(r, lb, n).exists() for r in rtts for lb in lbs for n in range(1, args.runs + 1))
    todo = total - existing if args.resume else total
    est = todo * (args.duration + 8) / 60
    log(f"{total} runs ({len(rtts)} RTT x {len(lbs)} LB configs x {args.runs} runs), about {est:.0f} min")
    if args.resume:
        log(f"resuming: {existing} runs already done, {todo} to go")
    log(f"results -> {out_dir.relative_to(REPO)}")
    current: dict = {}
    workload = WORKLOADS[args.workload]
    done = 0
    try:
        for rtt in rtts:
            pending = [(n, lb) for n in range(1, args.runs + 1) for lb in lbs
                       if not (args.resume and run_path(rtt, lb, n).exists())]
            done += len(lbs) * args.runs - len(pending)
            if not pending:
                continue
            set_rtt(rtt)
            log(f"network condition: +{rtt:g} ms RTT on the R1-R2 link")
            # run 1 of every configuration, then run 2, ...: interleaved so slow drift affects all equally
            for run_no, lb_key in pending:
                done += 1
                record = run_once(lb_key, rtt, run_no, args, workload, current)
                path = run_path(rtt, lb_key, run_no)
                path.write_text(json.dumps(record))
                s = record["loadgen"]["windows"].get("steady", record["loadgen"]["summary"])
                log(f"  [{done}/{total}] {lb_key:<10} run {run_no}: {s['throughput_rps']:.0f} req/s, "
                    f"p50 {s['latency_ms']['p50']} ms, p95 {s['latency_ms']['p95']} ms, "
                    f"failed {record['loadgen']['summary']['failed']}, "
                    f"detect {record['detection_s']} s, re-admit {record['readmission_s']} s")
    finally:
        set_rtt(0)
        reset_backends(WORKLOADS["uniform"])
    log("analysing ...")
    from experiments.analyze import analyse_dir
    analyse_dir(out_dir)
    log(f"done: open {out_dir.relative_to(REPO)}/report.html")


if __name__ == "__main__":
    main()
