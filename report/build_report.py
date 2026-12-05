"""Build the technical report PDF from the experiment data, screenshots and traces.

    python3 report/build_report.py --import results/final-skewed results/final-uniform   # copy data
    python3 report/build_report.py                                                       # build PDF

The report text is report/report_template.html. Placeholders in it are filled here:
  {{chart:METRIC}}        grouped bar chart (mean, error bar = std) for the skewed experiment
  {{share:NAME}}          per-backend share chart for data set NAME (skewed / uniform)
  {{timeline:LB}}         per-second requests per backend for one run of LB (+0 ms, run 1)
  {{table:perf}}, {{table:failure}}, {{table:uniform}}   result tables (mean ± std)
  {{trace:FILE}}          contents of report/traces/FILE.txt in a terminal-style block
  {{svg:FILE}}            report/figures/FILE.svg inlined
  {{fig:FILE}}            report/figures/FILE.png (diagrams)
  {{img:FILE}}            report/screenshots/FILE.png (screenshots of the running prototype)
The page style uses the Carlito font from report/fonts/ (SIL Open Font License).
Output: report/build/Technical_Report.html and report/Technical_Report.pdf (headless Chrome).
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

REPORT = Path(__file__).resolve().parent
REPO = REPORT.parent
sys.path.insert(0, str(REPO))

from experiments import charts  # noqa: E402
from experiments.analyze import LB_LABELS, LB_ORDER, METRICS, SHORT_LABELS, aggregate  # noqa: E402

DATA = REPORT / "data"
DATASETS = {"skewed": "final-skewed", "uniform": "final-uniform"}


def import_results(dirs: list[str]) -> None:
    for d in dirs:
        src = Path(d)
        dst = DATA / src.name
        if dst.exists():
            shutil.rmtree(dst)
        (dst / "runs").mkdir(parents=True)
        for name in ("experiment.json", "summary.csv", "summary.md"):
            if (src / name).exists():
                shutil.copy2(src / name, dst / name)
        for run in sorted((src / "runs").glob("*.json")):
            shutil.copy2(run, dst / "runs" / run.name)
        print(f"imported {src} -> {dst.relative_to(REPO)}")


def load(name: str) -> tuple[list[dict], dict, list[float], list[str]]:
    d = DATA / DATASETS[name]
    runs = [json.loads(p.read_text()) for p in sorted((d / "runs").glob("*.json"))]
    table = aggregate(runs)
    rtts = sorted({r["rtt_ms"] for r in runs})
    lbs = sorted({r["lb"] for r in runs}, key=LB_ORDER.index)
    return runs, table, rtts, lbs


def cell(stat: dict, digits: int) -> str:
    if not stat or stat["mean"] is None:
        return "–"
    if stat["n"] > 1:
        return f"{stat['mean']:.{digits}f} <span class='pm'>± {stat['std']:.{digits}f}</span>"
    return f"{stat['mean']:.{digits}f}"


def results_table(table: dict, rtts: list[float], lbs: list[str], metrics: list[tuple[str, str, int]]) -> str:
    head = "".join(f"<th>{escape(label)}</th>" for _, label, _ in metrics)
    rows = []
    for r in rtts:
        for i, lb in enumerate(lbs):
            row = table.get((r, lb))
            if row is None:
                continue
            rtt_cell = f"<td rowspan='{len(lbs)}' class='rtt'>+{r:g} ms</td>" if i == 0 else ""
            cells = "".join(f"<td>{cell(row[m], d)}</td>" for m, _, d in metrics)
            rows.append(f"<tr class='{'grp' if i == 0 else ''}'>{rtt_cell}<td class='lb'>"
                        f"{escape(LB_LABELS[lb])}</td>{cells}</tr>")
    return (f"<table class='res'><thead><tr><th>Extra RTT</th><th>Load balancer</th>{head}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>")


def share_table(table: dict, rtts: list[float], lbs: list[str]) -> str:
    rows = []
    for r in rtts:
        for lb in lbs:
            row = table.get((r, lb))
            if row is None:
                continue
            s = row["share"]
            tp = row["throughput_rps"]
            p95 = row["p95_ms"]
            rows.append(f"<tr><td>+{r:g} ms</td><td class='lb'>{escape(LB_LABELS[lb])}</td>"
                        + "".join(f"<td>{s.get(b, 0) * 100:.1f}%</td>" for b in ("b1", "b2", "b3"))
                        + f"<td>{cell(tp, 0)}</td><td>{cell(p95, 1)}</td></tr>")
    return ("<table class='res'><thead><tr><th>Extra RTT</th><th>Load balancer</th><th>b1</th><th>b2</th>"
            "<th>b3</th><th>Throughput (req/s)</th><th>p95 (ms)</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>")


def bar_chart(table, rtts, lbs, metric: str, title: str | None = None) -> str:
    label, unit, _ = METRICS[metric]
    groups = [f"+{r:g} ms RTT" for r in rtts]
    series = [LB_LABELS[lb] for lb in lbs]
    values, errors = {}, {}
    for r, g in zip(rtts, groups):
        for lb, s in zip(lbs, series):
            stat = table.get((r, lb), {}).get(metric)
            if stat and stat["mean"] is not None:
                values[(g, s)] = stat["mean"]
                errors[(g, s)] = stat["std"]
    return charts.grouped_bars(title or f"{label} (mean ± std)", groups, series, values, errors, unit)


def share_chart(table, rtts, lbs, title: str) -> str:
    rows = [(f"{SHORT_LABELS[lb]} +{r:g} ms", table[(r, lb)]["share"]) for r in rtts for lb in lbs
            if (r, lb) in table]
    return charts.stacked_share(title, rows, ["b1", "b2", "b3"])


def timeline_chart(runs: list[dict], lb: str, rtt: float = 0.0, run_no: int = 1) -> str:
    run = next(r for r in runs if r["lb"] == lb and r["rtt_ms"] == rtt and r["run"] == run_no)
    markers = [(run["kill_offset_s"], "b2 killed")]
    if run.get("detection_s") is not None:
        markers.append((run["kill_offset_s"] + run["detection_s"], "DOWN"))
    markers.append((run["restart_offset_s"], "restarted"))
    if run.get("readmission_s") is not None:
        markers.append((run["restart_offset_s"] + run["readmission_s"], "UP"))
    return charts.timeline(f"{LB_LABELS[lb]}: requests per second per backend (+{rtt:g} ms, run {run_no})",
                           run["loadgen"]["timeline"], ["b1", "b2", "b3"], markers)


def build_html() -> str:
    template = (REPORT / "report_template.html").read_text()
    data = {name: load(name) for name in DATASETS if (DATA / DATASETS[name]).exists()}
    runs, table, rtts, lbs = data["skewed"]

    def repl(m: re.Match) -> str:
        kind, arg = m.group(1), m.group(2)
        if kind == "chart":
            return f"<figure class='chart'>{bar_chart(table, rtts, lbs, arg)}</figure>"
        if kind == "share":
            t = data[arg]
            title = {"skewed": "Skewed workload (b3 = 40 ms): share of requests per backend",
                     "uniform": "Uniform workload (all 10 ms): share of requests per backend"}[arg]
            return f"<figure class='chart'>{share_chart(t[1], t[2], t[3], title)}</figure>"
        if kind == "timeline":
            return f"<figure class='chart'>{timeline_chart(runs, arg)}</figure>"
        if kind == "table":
            if arg == "perf":
                return results_table(table, rtts, lbs, [("throughput_rps", "Throughput (req/s)", 0),
                                                        ("p50_ms", "p50 (ms)", 1), ("p95_ms", "p95 (ms)", 1)])
            if arg == "failure":
                return results_table(table, rtts, lbs, [("failed_requests", "Failed req.", 0),
                                                        ("detection_s", "Detection (s)", 2),
                                                        ("readmission_s", "Re-admission (s)", 2),
                                                        ("failure_window_rps", "Throughput 30–45 s (req/s)", 0),
                                                        ("failure_window_p95_ms", "p95 30–45 s (ms)", 0),
                                                        ("failure_window_max_ms", "Max 30–45 s (ms)", 0)])
            if arg == "share":
                return share_table(table, rtts, lbs)
            if arg == "uniform":
                t = data["uniform"]
                return share_table(t[1], t[2], t[3])
        if kind == "trace":
            text = (REPORT / "traces" / f"{arg}.txt").read_text().rstrip()
            return f"<pre class='term'>{escape(text)}</pre>"
        if kind == "svg":
            svg = (REPORT / "figures" / f"{arg}.svg").read_text()
            return re.sub(r"<\?xml[^>]*\?>", "", svg)
        if kind in ("img", "fig"):
            folder, cls = ("screenshots", "shot") if kind == "img" else ("figures", "diagram")
            raw = (REPORT / folder / f"{arg}.png").read_bytes()
            return (f"<img class='{cls}' src='data:image/png;base64,{base64.b64encode(raw).decode()}' "
                    f"alt='{escape(arg)}'>")
        raise KeyError(m.group(0))

    def safe(m: re.Match) -> str:
        try:
            return repl(m)
        except (FileNotFoundError, KeyError) as exc:  # draft builds: show what is missing instead of failing
            print(f"warning: {m.group(0)} not filled ({exc})", file=sys.stderr)
            return f"<p class='missing'>[missing: {escape(m.group(0))}]</p>"

    html = re.sub(r"\{\{(\w+):([\w.-]+)\}\}", safe, template)
    for marker in sorted(set(re.findall(r"\[\[[A-Z_]+\]\]", html))):
        print(f"warning: text marker {marker} is not filled", file=sys.stderr)
    return html


def find_chrome() -> str:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    raise SystemExit("Chrome/Chromium is needed to print the PDF")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--import", dest="imports", nargs="+", metavar="RESULTS_DIR", help="copy result folders first")
    p.add_argument("--html-only", action="store_true")
    args = p.parse_args()
    if args.imports:
        import_results(args.imports)
    out_dir = REPORT / "build"
    out_dir.mkdir(exist_ok=True)
    html_path = out_dir / "Technical_Report.html"
    html_path.write_text(build_html())
    print(f"wrote {html_path.relative_to(REPO)}")
    if args.html_only:
        return
    pdf = REPORT / "Technical_Report.pdf"
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([find_chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                        "--no-pdf-header-footer", f"--print-to-pdf={pdf}", html_path.as_uri()],
                       check=True, capture_output=True, timeout=120)
    print(f"wrote {pdf.relative_to(REPO)}")


if __name__ == "__main__":
    main()
