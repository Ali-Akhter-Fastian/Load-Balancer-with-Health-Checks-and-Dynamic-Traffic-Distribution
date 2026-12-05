"""Aggregate experiment runs into tables (mean, standard deviation, range) and charts.

    python3 -m experiments.analyze results/<name>

Writes, next to the runs/ folder:
    summary.csv   one row per (RTT, load balancer) with mean/std/min/max of every metric
    summary.md    the same as Markdown tables, ready to paste into the report
    report.html   charts + tables (open in a browser, print to PDF if needed)
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from datetime import datetime
from html import escape
from pathlib import Path

from experiments import charts

LB_ORDER = ["custom-rr", "custom-lc", "haproxy-rr", "haproxy-lc"]
SHORT_LABELS = {"custom-rr": "Python RR", "custom-lc": "Python LC", "haproxy-rr": "HAProxy RR",
                "haproxy-lc": "HAProxy LC"}
LB_LABELS = {
    "custom-rr": "Python LB - Round Robin",
    "custom-lc": "Python LB - Least Conn",
    "haproxy-rr": "HAProxy - Round Robin",
    "haproxy-lc": "HAProxy - Least Conn",
}

# metric key -> (label, unit, extractor(run) -> float | None)
METRICS = {
    "throughput_rps": ("Throughput (steady state)", "req/s", lambda r: _steady(r)["throughput_rps"]),
    "p50_ms": ("p50 latency (steady state)", "ms", lambda r: _steady(r)["latency_ms"]["p50"]),
    "p95_ms": ("p95 latency (steady state)", "ms", lambda r: _steady(r)["latency_ms"]["p95"]),
    "failed_requests": ("Failed requests per run", "requests", lambda r: r["loadgen"]["summary"]["failed"]),
    "failure_window_p95_ms": ("p95 latency while backend down", "ms",
                              lambda r: _window(r, "failure", "latency_ms", "p95")),
    "failure_window_rps": ("Throughput while backend down", "req/s",
                           lambda r: _window(r, "failure", "throughput_rps")),
    "failure_window_max_ms": ("Max latency while backend down", "ms",
                              lambda r: _window(r, "failure", "latency_ms", "max")),
    "detection_s": ("Failure detection time", "s", lambda r: r.get("detection_s")),
    "readmission_s": ("Re-admission time after restart", "s", lambda r: r.get("readmission_s")),
}


def _steady(run: dict) -> dict:
    return run["loadgen"]["windows"].get("steady") or run["loadgen"]["summary"]


def _window(run: dict, name: str, *keys: str):
    node = run["loadgen"]["windows"].get(name)
    for key in keys:
        if node is None:
            return None
        node = node.get(key)
    return node


def describe(values: list[float]) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {"mean": None, "std": None, "min": None, "max": None, "n": 0}
    return {
        "mean": statistics.fmean(values),
        "std": statistics.stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
        "n": len(values),
    }


def load_runs(out_dir: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((out_dir / "runs").glob("*.json"))]


def aggregate(runs: list[dict]) -> dict:
    groups: dict[tuple[float, str], list[dict]] = {}
    for run in runs:
        groups.setdefault((run["rtt_ms"], run["lb"]), []).append(run)
    table = {}
    for key, members in groups.items():
        row = {m: describe([fn(r) for r in members]) for m, (_, _, fn) in METRICS.items()}
        shares: dict[str, list[float]] = {}
        for r in members:
            for b, s in _steady(r)["per_backend_share"].items():
                shares.setdefault(b, []).append(s)
        row["share"] = {b: statistics.fmean(v) for b, v in sorted(shares.items())}
        row["runs"] = len(members)
        table[key] = row
    return table


def _f(v, digits=1) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


def _cell(stat: dict, digits: int = 1) -> str:
    if stat["mean"] is None:
        return "-"
    if stat["n"] > 1:
        return f"{stat['mean']:.{digits}f} ± {stat['std']:.{digits}f}"
    return f"{stat['mean']:.{digits}f}"


def write_csv(table: dict, path: Path) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        header = ["rtt_ms", "lb", "runs"]
        for m in METRICS:
            header += [f"{m}_mean", f"{m}_std", f"{m}_min", f"{m}_max"]
        header += ["share_b1", "share_b2", "share_b3"]
        w.writerow(header)
        for (rtt, lb), row in sorted(table.items(), key=lambda kv: (kv[0][0], _lb_rank(kv[0][1]))):
            line = [rtt, lb, row["runs"]]
            for m in METRICS:
                s = row[m]
                line += [_round(s["mean"]), _round(s["std"]), _round(s["min"]), _round(s["max"])]
            line += [_round(row["share"].get(b)) for b in ("b1", "b2", "b3")]
            w.writerow(line)


def _round(v):
    return None if v is None else round(v, 4)


def _lb_rank(lb: str) -> int:
    return LB_ORDER.index(lb) if lb in LB_ORDER else len(LB_ORDER)


def markdown_tables(table: dict, rtts: list[float], lbs: list[str]) -> str:
    out = []
    for m, (label, unit, _) in METRICS.items():
        digits = 0 if unit == "req/s" else (2 if unit == "s" else 1)
        out.append(f"### {label} ({unit})\n")
        out.append("| Load balancer | " + " | ".join(f"+{r:g} ms RTT" for r in rtts) + " |")
        out.append("|---|" + "---|" * len(rtts))
        for lb in lbs:
            cells = [_cell(table[(r, lb)][m], digits) if (r, lb) in table else "-" for r in rtts]
            out.append(f"| {LB_LABELS.get(lb, lb)} | " + " | ".join(cells) + " |")
        out.append("")
    out.append("### Requests received by each backend (steady state, share of successful requests)\n")
    out.append("| Load balancer | RTT | b1 | b2 | b3 |")
    out.append("|---|---|---|---|---|")
    for r in rtts:
        for lb in lbs:
            if (r, lb) in table:
                s = table[(r, lb)]["share"]
                out.append(f"| {LB_LABELS.get(lb, lb)} | +{r:g} ms | "
                           + " | ".join(f"{s.get(b, 0) * 100:.1f}%" for b in ("b1", "b2", "b3")) + " |")
    out.append("")
    return "\n".join(out)


def build_report(out_dir: Path, runs: list[dict], table: dict, rtts: list[float], lbs: list[str]) -> str:
    meta_path = out_dir / "experiment.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    groups = [f"+{r:g} ms" for r in rtts]
    series = [LB_LABELS.get(lb, lb) for lb in lbs]

    def chart(metric: str) -> str:
        label, unit, _ = METRICS[metric]
        values, errors = {}, {}
        for r, g in zip(rtts, groups):
            for lb, s in zip(lbs, series):
                stat = table.get((r, lb), {}).get(metric)
                if stat and stat["mean"] is not None:
                    values[(g, s)] = stat["mean"]
                    errors[(g, s)] = stat["std"]
        return charts.grouped_bars(f"{label} vs extra RTT", groups, series, values, errors, unit)

    sections = [chart(m) for m in METRICS if any(table[k][m]["mean"] is not None for k in table)]

    share_rows = []
    for r in rtts:
        for lb in lbs:
            if (r, lb) in table:
                share_rows.append((f"{SHORT_LABELS.get(lb, lb)} +{r:g} ms", table[(r, lb)]["share"]))
    sections.append(charts.stacked_share("Requests received by each backend (steady state)", share_rows,
                                         ["b1", "b2", "b3"]))

    timelines = []
    for lb in lbs:
        candidates = [r for r in runs if r["lb"] == lb and r["rtt_ms"] == rtts[0] and r["run"] == 1]
        if not candidates:
            continue
        run = candidates[0]
        markers = []
        if run.get("kill_offset_s") is not None:
            markers.append((run["kill_offset_s"], f"{run['victim']} killed"))
            if run.get("detection_s") is not None:
                markers.append((run["kill_offset_s"] + run["detection_s"], "DOWN"))
        if run.get("restart_offset_s") is not None:
            markers.append((run["restart_offset_s"], "restarted"))
            if run.get("readmission_s") is not None:
                markers.append((run["restart_offset_s"] + run["readmission_s"], "UP"))
        timelines.append(charts.timeline(f"{LB_LABELS.get(lb, lb)} - requests per second per backend "
                                         f"(+{rtts[0]:g} ms RTT, run 1)", run["loadgen"]["timeline"],
                                         ["b1", "b2", "b3"], markers))

    md_tables = markdown_tables(table, rtts, lbs)
    html_tables = _markdown_tables_to_html(md_tables)
    delays = meta.get("backend_delays_ms", {})
    setup = (f"{len(runs)} runs · extra RTT {', '.join(groups)} on the R1–R2 link (tc netem) · "
             f"{meta.get('connections', '?')} keep-alive connections · {meta.get('duration', '?')} s per run · "
             f"backend delays {', '.join(f'{k}={v} ms' for k, v in delays.items())}")
    if meta.get("no_failure") is False:
        setup += (f" · {meta.get('victim')} killed at t={meta.get('kill_at')} s and restarted at "
                  f"t={meta.get('restart_at')} s")
    return REPORT_TEMPLATE.format(
        title=f"Load balancer experiments – {escape(out_dir.name)}",
        setup=escape(setup),
        generated=datetime.now().strftime("%Y-%m-%d %H:%M"),
        charts="".join(f'<figure class="panel">{s}</figure>' for s in sections),
        timelines="".join(f'<figure class="panel">{s}</figure>' for s in timelines),
        tables=html_tables,
    )


def _markdown_tables_to_html(md: str) -> str:
    html, in_table = [], False
    for line in md.splitlines():
        if line.startswith("### "):
            html.append(f"<h3>{escape(line[4:])}</h3>")
        elif line.startswith("|---"):
            continue
        elif line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not in_table:
                html.append('<div class="tw"><table><thead><tr>'
                            + "".join(f"<th>{escape(c)}</th>" for c in cells) + "</tr></thead><tbody>")
                in_table = True
            else:
                html.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>")
        elif in_table:
            html.append("</tbody></table></div>")
            in_table = False
    if in_table:
        html.append("</tbody></table></div>")
    return "\n".join(html)


REPORT_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ --bg:#f5f6f8; --panel:#fff; --text:#1d2230; --muted:#687085; --line:#e2e5eb; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#12151c; --panel:#1b1f29; --text:#e6e8ee; --muted:#9aa2b4; --line:#2b3140; }} }}
body {{ margin:0; background:var(--bg); color:var(--text); font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }}
main {{ max-width:1000px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:22px; margin:0 0 4px; }} h2 {{ font-size:17px; margin:32px 0 12px; }} h3 {{ font-size:14px; margin:22px 0 8px; }}
.muted {{ color:var(--muted); }}
.panel {{ background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px; margin:0 0 14px; }}
svg {{ width:100%; height:auto; display:block; }}
svg .ttl {{ font-size:14px; font-weight:600; fill:var(--text); }}
svg .lbl {{ font-size:12px; fill:var(--text); }}
svg .tick {{ font-size:11px; fill:var(--muted); }}
svg .inbar {{ font-size:11px; fill:#fff; font-weight:600; }}
svg .grid {{ stroke:var(--line); stroke-width:1; }}
svg .err {{ stroke:var(--text); stroke-width:1.2; }}
svg .mark {{ stroke:var(--muted); stroke-width:1; stroke-dasharray:3 3; }}
.tw {{ overflow-x:auto; }}
table {{ border-collapse:collapse; width:100%; background:var(--panel); font-variant-numeric:tabular-nums; }}
th, td {{ border:1px solid var(--line); padding:6px 10px; text-align:left; white-space:nowrap; }}
th {{ color:var(--muted); font-weight:500; }}
</style></head>
<body><main>
<h1>{title}</h1>
<p class="muted">{setup}<br>Values are mean ± standard deviation over runs. Generated {generated}.</p>
<h2>Metrics by network condition</h2>
{charts}
<h2>Failure and recovery timelines</h2>
<p class="muted">Successful requests per second for each backend; the dashed red line counts failed requests.</p>
{timelines}
<h2>Tables</h2>
{tables}
</main></body></html>
"""


def analyse_dir(out_dir: Path) -> None:
    runs = load_runs(out_dir)
    if not runs:
        raise SystemExit(f"no runs found in {out_dir / 'runs'}")
    table = aggregate(runs)
    rtts = sorted({r["rtt_ms"] for r in runs})
    lbs = sorted({r["lb"] for r in runs}, key=_lb_rank)
    write_csv(table, out_dir / "summary.csv")
    (out_dir / "summary.md").write_text(f"# Results: {out_dir.name}\n\n" + markdown_tables(table, rtts, lbs))
    (out_dir / "report.html").write_text(build_report(out_dir, runs, table, rtts, lbs))


def main() -> None:
    p = argparse.ArgumentParser(description="Summarise experiment runs")
    p.add_argument("results_dir", type=Path)
    args = p.parse_args()
    analyse_dir(args.results_dir)
    print(f"wrote {args.results_dir}/summary.csv, summary.md and report.html")


if __name__ == "__main__":
    main()
